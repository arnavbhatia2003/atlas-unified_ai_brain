"""Stage timeline rows and one failure taxonomy. Telemetry never raises into, or changes, the work it records."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from app import db

logger = logging.getLogger(__name__)

# Shared by the runtime, evaluate.py grading and the metrics API.
ERROR_CLASSES = (
    'request_invalid', 'guard_refused', 'topic_unavailable', 'scope_unavailable', 'retrieval_empty',
    'retrieval_degraded', 'parse_failed', 'extraction_unavailable', 'provider_unavailable',
    'provider_rate_limited', 'model_retired', 'credential_rejected', 'budget_exhausted',
    'deadline_exceeded', 'contract_invalid', 'claim_rejected', 'completeness_rejected', 'cancelled',
    'internal_error',
)
_PARSE_STAGES = {'parse', 'page_extraction'}


def prompt_version(template: str) -> str:
    return hashlib.sha256(template.encode()).hexdigest()[:12]


def error_class(exc: BaseException, stage: str | None = None) -> str:
    from app.services.chat_budget import ChatBudgetExceeded, ModelUnavailable
    from app.services.document_jobs import JobBusy
    from app.services.document_visuals import VisualEvidenceError
    from app.services.embeddings import EmbeddingRejected
    from app.services.llm import ModelsRetired, ModelUnavailableForInput, provider_error_metadata
    from app.services.model_preflight import ModelRoleMissing
    from app.services.remote_parser import RemoteParserUnavailable
    if isinstance(exc, asyncio.CancelledError):
        return 'cancelled'
    if isinstance(exc, TimeoutError):
        return 'deadline_exceeded'
    if isinstance(exc, (ModelsRetired, ModelRoleMissing)):
        return 'model_retired'
    if isinstance(exc, ModelUnavailable):
        return 'provider_rate_limited'
    if isinstance(exc, ChatBudgetExceeded):
        return 'budget_exhausted'
    if isinstance(exc, ModelUnavailableForInput):
        return 'provider_unavailable'
    if isinstance(exc, RemoteParserUnavailable):
        return 'extraction_unavailable'
    if isinstance(exc, (VisualEvidenceError, JobBusy)):
        return 'request_invalid'
    if isinstance(exc, EmbeddingRejected):
        return 'retrieval_degraded'
    if type(exc).__name__ == '_EvidenceValidationError':  # chat.py's claim rejection; imported lazily there.
        return 'claim_rejected'
    status = provider_error_metadata(exc)['provider_status'] if isinstance(exc, Exception) else None
    if status == 429:
        return 'provider_rate_limited'
    if status in (401, 403):
        return 'credential_rejected'
    if status in (404, 410):
        return 'model_retired'
    if status is not None and status >= 500:
        return 'provider_unavailable'
    if status is not None:
        return 'request_invalid'
    if isinstance(exc, (ConnectionError, OSError)):
        return 'provider_unavailable'
    if isinstance(exc, (ValueError, TypeError)):
        return 'parse_failed' if stage in _PARSE_STAGES else 'contract_invalid'
    return 'internal_error'


async def _insert(run_id, kind, name, item, status, error_class, started_at, ended_at=None, duration_ms=None,
                  calls=None, tokens=None, cache_hit=False, meta=None):
    try:
        async with asyncio.timeout(5), db.get_pool().acquire() as conn:
            return await conn.fetchval(
                """insert into run_stages(run_id,kind,stage,item,status,error_class,started_at,ended_at,duration_ms,calls,tokens,cache_hit,meta)
                   values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13::jsonb) returning id""",
                run_id, kind, name, item, status, error_class, started_at, ended_at, duration_ms, calls, tokens,
                cache_hit, json.dumps(meta or {}, default=str))
    except Exception as error:
        logger.warning('Stage telemetry unavailable (%s)', type(error).__name__)
        return None


@asynccontextmanager
async def stage(run_id, kind, name, item=None, **meta):
    """Write a start row and an end row. The body may set status, error_class, cache_hit and meta on the yielded dict.

    run_id=None uses the active operation budget's run ID; without either, nothing is written.
    calls and tokens are the budget's change during the stage, so nested stages include their children.
    """
    from app.services.chat_budget import _current
    budget = _current.get()
    run_id = run_id or (budget['run_id'] if budget else None)
    record = {'status': 'succeeded', 'error_class': None, 'cache_hit': False, 'meta': dict(meta)}
    if not run_id:
        yield record
        return
    item = None if item is None else str(item)
    before = (budget['calls'], budget['tokens']) if budget else None
    started_at, clock = datetime.now(timezone.utc), time.perf_counter()
    start_id = await _insert(run_id, kind, name, item, 'started', None, started_at, meta=record['meta'])
    try:
        yield record
    except BaseException as exc:
        from app.services.document_jobs import RunWaiting
        if isinstance(exc, RunWaiting):
            record['status'] = 'waiting'
        else:
            record['status'], record['error_class'] = 'failed', error_class(exc, name)
        raise
    finally:
        calls = tokens = None
        if before:
            calls, tokens = max(0, budget['calls'] - before[0]), max(0, budget['tokens'] - before[1])
        await _insert(run_id, kind, name, item, record['status'], record['error_class'], started_at,
                      datetime.now(timezone.utc), round((time.perf_counter() - clock) * 1000), calls, tokens,
                      bool(record['cache_hit']), {**record['meta'], 'start_id': start_id})


def staged_node(kind, name, node):
    """A LangGraph node whose run is one stage."""
    async def run(state):
        async with stage(None, kind, name):
            return await node(state)
    return run


async def corpus_fingerprint(conn, document_ids=None):
    """First 12 hex of the selected documents' hashes plus the published graph; None when unavailable."""
    try:
        async with conn.transaction():  # A savepoint: a failed read cannot abort the caller's transaction.
            return await conn.fetchval("""
            select left(encode(sha256(convert_to(coalesce(string_agg(id::text||':'||sha256, ',' order by id),'')
                || '|' || coalesce((select source_sha256 from graph_publication where id=1),''),'UTF8')),'hex'),12)
            from document_parses where $1::bigint[] is null or id=any($1)""", document_ids or None)
    except Exception:
        return None


async def run_timeline(conn, run_id):
    rows = [dict(r) for r in await conn.fetch(
        "select id,kind,stage,item,status,error_class,started_at,ended_at,duration_ms,calls,tokens,cache_hit,meta from run_stages where run_id=$1 order by id",
        run_id)]
    for row in rows:
        row['meta'] = json.loads(row['meta']) if isinstance(row['meta'], str) else row['meta']
    failed = [r for r in rows if r['status'] == 'failed']
    first = min(failed, key=lambda r: (r['ended_at'], r['id'])) if failed else None
    return {'run_id': run_id, 'stages': rows,
            'first_failed_stage': {'stage': first['stage'], 'item': first['item'], 'error_class': first['error_class']} if first else None}


async def metrics_summary(conn, hours=24):
    """Read-only aggregates over run_stages and chat_model_attempts."""
    window = "started_at > now() - make_interval(hours => $1)"
    stages = await conn.fetch(f"""
        select stage, count(*) as ended,
               percentile_cont(0.5) within group (order by duration_ms) as p50_ms,
               percentile_cont(0.95) within group (order by duration_ms) as p95_ms
        from run_stages where {window} and status <> 'started' group by stage order by stage""", hours)
    statuses = await conn.fetch(f"""
        select stage, status, error_class, count(*) as count from run_stages where {window}
        group by stage, status, error_class order by stage, status, error_class nulls first""", hours)
    provider_errors = await conn.fetch(f"""
        select provider, model, provider_status, count(*) as count from chat_model_attempts
        where {window} and status = 'failed' group by provider, model, provider_status order by provider, model, provider_status nulls first""", hours)
    # A run's kind is its first stage's kind; nested work (such as graph publication inside an upload) stays with it.
    runs = await conn.fetch(f"""
        with k as (select distinct on (run_id) run_id, kind from run_stages where {window} order by run_id, started_at, id)
        select k.kind, count(distinct k.run_id) as runs, count(a.id) as calls,
               coalesce(sum(coalesce(a.actual_tokens, a.reserved_tokens)), 0) as tokens
        from k left join chat_model_attempts a on a.run_id = k.run_id and (a.status <> 'cancelled' or a.actual_tokens is distinct from 0)
        group by k.kind order by k.kind""", hours)
    cache = await conn.fetchrow(f"""
        select count(*) filter (where cache_hit) as hits, count(*) as total
        from run_stages where {window} and status <> 'started'""", hours)
    lookups = await conn.fetch(f"""
        select item as namespace, count(*) as lookups, count(*) filter (where cache_hit) as hits
        from run_stages where {window} and stage = 'cache' group by item order by item""", hours)
    return {
        'hours': hours,
        'stages': [dict(r) for r in stages],
        'statuses': [dict(r) for r in statuses],
        'provider_errors': [dict(r) for r in provider_errors],
        'runs': [{**dict(r), 'tokens': int(r['tokens'])} for r in runs],
        'cache_hit_rate': cache['hits'] / cache['total'] if cache['total'] else None,
        # D-08 lookups per cache namespace (WP-14).
        'cache': [{**dict(r), 'hit_rate': r['hits'] / r['lookups']} for r in lookups],
    }
