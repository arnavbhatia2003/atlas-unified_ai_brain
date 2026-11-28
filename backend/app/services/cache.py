"""Exact-key caches of successful results (D-08, WP-14). A cache failure is a miss; it never fails the work.

Keys hash every input that can change the result: document revisions, model chains, prompts and settings.
Provider failures are never stored. A request with fresh=true reads nothing for its whole run, but still stores.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import db
from app.config import get_settings

logger = logging.getLogger(__name__)

TTL = {'query_embedding': timedelta(days=30), 'rerank': timedelta(days=30), 'topic': timedelta(days=7),
       'claim_verdict': timedelta(days=30), 'answer': timedelta(days=7)}
NAMESPACES = (*TTL, 'page_render')
PAGE_DIR = Path(__file__).resolve().parents[2] / '.cache' / 'pages'


def key(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def messages_key(messages) -> list:
    """LangChain messages as (type, content); content keeps page bytes, so a changed page changes the key."""
    return [(getattr(m, 'type', ''), getattr(m, 'content', m)) for m in messages]


def _active() -> bool:
    from app.services.chat_budget import _current
    budget = _current.get()
    return get_settings().cache_enabled and not (budget and budget.get('cache_off'))


def bypass_for_run() -> None:
    """fresh=true: this operation's caches are read-free. The flag lives on the run's budget, shared by its tasks."""
    from app.services.chat_budget import _current
    if (budget := _current.get()) is not None:
        budget['cache_off'] = True


async def _record(namespace, hit):
    from app.services.chat_budget import _current
    from app.services.telemetry import _insert
    if (budget := _current.get()) is not None:
        now = datetime.now(timezone.utc)
        await _insert(budget['run_id'], 'chat', 'cache', namespace, 'cached' if hit else 'succeeded', None, now, now, 0, cache_hit=hit)


async def get(namespace: str, key_hash: str):
    if not _active():
        return None
    try:
        async with asyncio.timeout(5), db.get_pool().acquire() as conn:
            value = await conn.fetchval("""update cache_entries set hits=hits+1, last_hit_at=now()
                where namespace=$1 and key_hash=$2 and expires_at>now() returning value""", namespace, key_hash)
    except Exception as error:
        logger.warning('Cache read unavailable (%s)', type(error).__name__)
        return None
    await _record(namespace, value is not None)
    return json.loads(value) if isinstance(value, str) else value


async def put(namespace: str, key_hash: str, value, meta=None) -> None:
    if not get_settings().cache_enabled:
        return
    try:
        async with asyncio.timeout(5), db.get_pool().acquire() as conn:
            await conn.execute("""insert into cache_entries(namespace,key_hash,value,expires_at,meta)
                values($1,$2,$3::jsonb,now()+$4::interval,$5::jsonb)
                on conflict(namespace,key_hash) do update set value=excluded.value, created_at=now(),
                    expires_at=excluded.expires_at, hits=0, last_hit_at=null, meta=excluded.meta""",
                namespace, key_hash, json.dumps(value, default=str), TTL[namespace], json.dumps(meta or {}))
    except Exception as error:
        logger.warning('Cache write unavailable (%s)', type(error).__name__)


async def revision(conn, document_ids=None) -> str:
    """The answer cache's corpus key: each document's hash, parser, index version, status and processing time,
    plus the published graph and, for unscoped questions, the current records. None (no answer cache) if unreadable."""
    from app.services.persistence import source_fingerprint
    if not get_settings().cache_enabled:
        return None
    try:
        async with conn.transaction():  # A savepoint: a failed read cannot abort the caller's transaction.
            documents = await conn.fetchval("""select coalesce(string_agg(concat_ws(':',id,sha256,status,parser,
                    parsed->'raw'->>'index_version',processed_at),',' order by id),'') || '|' ||
                    coalesce((select source_sha256 from graph_publication where id=1),'')
                from document_parses where $1::bigint[] is null or id=any($1)""", document_ids or None)
            if document_ids:
                return documents
            return documents + '|' + source_fingerprint(await conn.fetch('select record_id,raw_json from source_records order by record_id'))
    except Exception as error:
        logger.warning('Answer cache revision unavailable (%s)', type(error).__name__)
        return None


# Page renders: files under backend/.cache/pages, least recently used first out above PAGE_CACHE_MAX_MB.
def page_cache_bytes() -> int:
    return sum(p.stat().st_size for p in PAGE_DIR.glob('*.json')) if PAGE_DIR.exists() else 0


async def page_get(key_hash: str):
    if not _active():
        return None
    path = PAGE_DIR / f'{key_hash}.json'
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        os.utime(path)  # The modification time is the recency order for eviction.
    except (OSError, ValueError):
        value = None
    await _record('page_render', value is not None)
    return value


def page_put(key_hash: str, value) -> None:
    if not get_settings().cache_enabled:
        return
    try:
        PAGE_DIR.mkdir(parents=True, exist_ok=True)
        temporary = PAGE_DIR / f'{key_hash}.tmp'
        temporary.write_text(json.dumps(value), encoding='utf-8')
        temporary.replace(PAGE_DIR / f'{key_hash}.json')
        files = sorted(PAGE_DIR.glob('*.json'), key=lambda p: p.stat().st_mtime)
        total, cap = sum(p.stat().st_size for p in files), get_settings().page_cache_max_mb * 1024**2
        for path in files:
            if total <= cap:
                break
            total -= path.stat().st_size
            path.unlink(missing_ok=True)
    except OSError as error:
        logger.warning('Page cache write unavailable (%s)', type(error).__name__)


async def stats(conn) -> list[dict]:
    rows = {r['namespace']: dict(r) for r in await conn.fetch("""select namespace, count(*) as entries,
        count(*) filter (where expires_at<=now()) as expired, coalesce(sum(hits),0) as hits,
        coalesce(sum(pg_column_size(value)),0) as bytes from cache_entries group by namespace""")}
    files = list(PAGE_DIR.glob('*.json')) if PAGE_DIR.exists() else []
    rows['page_render'] = {'namespace': 'page_render', 'entries': len(files), 'expired': 0, 'hits': None, 'bytes': page_cache_bytes()}
    return [rows.get(n, {'namespace': n, 'entries': 0, 'expired': 0, 'hits': 0, 'bytes': 0}) for n in NAMESPACES]


async def clear(conn, namespace=None) -> int:
    removed = 0
    if namespace in (None, 'page_render') and PAGE_DIR.exists():
        for path in PAGE_DIR.glob('*.json'):
            path.unlink(missing_ok=True)
            removed += 1
    if namespace != 'page_render':
        removed += int((await conn.execute('delete from cache_entries where $1::text is null or namespace=$1', namespace)).split()[-1])
    return removed
