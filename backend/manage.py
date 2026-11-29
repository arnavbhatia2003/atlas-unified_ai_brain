"""Explicit database setup and safe local readiness checks. Run from any folder."""
import argparse
import asyncio
import os
from pathlib import Path

import asyncpg
from dotenv import load_dotenv

from app.config import ENV_FILE, get_settings


ROOT = Path(__file__).resolve().parent.parent


def release_record(settings, out_dir=ROOT / 'evaluation-results' / 'releases'):
    """Write the versions this checkout would run with, plus the plan's evidence rows (WP-21). No secrets, no network."""
    import json
    import subprocess
    from datetime import datetime, timezone
    from app.config import chat_chain, visual_models
    from app.services.documents import PARSER_VERSION
    from app.workflows.rubrics import PROMPT_VERSIONS
    git = lambda *args: subprocess.run(('git', *args), cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    sha = git('rev-parse', 'HEAD')
    rows = []
    plan = ROOT / 'docs/IMPLEMENTATION_PLAN.md'  # A local working file; public clones do not have it.
    for line in (plan.read_text(encoding='utf-8') if plan.exists() else '').split('## Work package status', 1)[-1].splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) == 5 and cells[0].isdigit():
            rows.append(dict(zip(('wp', 'title', 'status', 'commits', 'evidence'), cells)))
    record = {
        'created_at': datetime.now(timezone.utc).isoformat(), 'git_sha': sha,
        'uncommitted_changes': bool(git('status', '--porcelain', '--untracked-files=no')),
        'prompt_versions': PROMPT_VERSIONS,
        'model_chains': {role: [f'{p}:{m}' for p, m in chat_chain(settings, role)] for role in ('answer', 'fast')},
        'visual_models': sorted(visual_models(settings)),
        'embedding_model': settings.embedding_model if settings.embeddings_enabled else None, 'rerank_model': settings.rerank_model,
        'parser_version': PARSER_VERSION, 'chunking_version': settings.chunking_version,
        'cache': {'enabled': settings.cache_enabled, 'page_cache_max_mb': settings.page_cache_max_mb},
        'evaluation_evidence': [{**r, 'present': bool(r['evidence']) and (ROOT / r['evidence']).is_dir()} for r in rows if r['evidence']],
        # Known limits: every plan row that is not plainly done, in its own recorded words.
        'known_limits': [f"WP-{r['wp']} {r['title']}: {r['status']}" for r in rows if not r['status'].startswith('Done')],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"release-{sha[:12]}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    path.write_text(json.dumps(record, indent=2), encoding='utf-8')
    return path


async def run(action, document_id=None, job_output=None, probe=False, cache_action='stats', namespace=None, older_than_days=30):
    load_dotenv(ENV_FILE)
    try:
        settings = get_settings()
        if action == 'import-figure-hints':
            from app.services.figure_hints import read_figure_hints, store_figure_hints
            try:
                source_sha256, hints = read_figure_hints(job_output)
            except (OSError, ValueError):
                print('Figure hints rejected. Check the job files, size, successful validation, source hash and physical page mapping.')
                return 1
            conn = await asyncpg.connect(settings.database_url, timeout=10)
            try:
                if not await store_figure_hints(conn, document_id, source_sha256, hints):
                    print('Figure hints rejected. The selected saved PDF does not match the source hash or page range.')
                    return 1
            except asyncpg.UndefinedTableError:
                print('Figure index unavailable. Apply the database schema upgrade with backend/manage.py init-db.')
                return 1
            finally:
                await conn.close()
            print(f'Indexed navigation hints from {len(hints)} physical page(s). Inspect the original before using a hint as evidence.')
            return 0
        if action == "check-model":
            from app.workflows.chat import _triage
            result = await _triage("How do I find firmware recovery steps in an uploaded technical manual?")
            if result["scope"] != "in_scope":
                print(f"Model check failed ({result.get('error_type', result['scope'])}). Verify model access and quota; database health is separate.")
                return 1
            print(f"Model topic check succeeded: {settings.chat_fast_model}. This does not measure answer quality.")
            return 0
        if action == 'reembed':
            return await reembed(settings)
        if action == 'preflight':
            return await preflight(probe)
        if action == 'release-record':
            print(f'Release record written: {release_record(settings)}')
            return 0
        conn = await asyncpg.connect(settings.database_url, timeout=10)
        try:
            if action == 'prune-checkpoints':
                from app.services.checkpoints import prune_checkpoints
                threads = await prune_checkpoints(conn, older_than_days)
                print(f'Removed checkpoints of {threads} finished run(s) older than {older_than_days} days. Run rows, stages and events are unchanged.')
                return 0
            if action == 'cache':
                from app.services import cache
                if cache_action == 'clear':
                    print(f"Removed {await cache.clear(conn, namespace)} cache entries ({namespace or 'all namespaces'}). Source data is unchanged.")
                    return 0
                for row in await cache.stats(conn):
                    print(f"{row['namespace']}: {row['entries']} entries, {row['expired']} expired, hits {row['hits'] if row['hits'] is not None else 'not counted'}, {row['bytes']} bytes")
                return 0
            if action == "vector-index":
                # D-07: build outside a transaction so reads and writes continue. Back up first (OPERATIONS.md).
                skipped = 0
                for table in ("document_chunks", "source_records", "okf_documents"):
                    name = f"{table}_embedding_hnsw"
                    try:
                        if await conn.fetchval("select 1 from pg_index i join pg_class c on c.oid=i.indexrelid where c.relname=$1 and not i.indisvalid", name):
                            await conn.execute(f"drop index concurrently {name}")  # An interrupted concurrent build leaves an invalid index.
                        await conn.execute(f"create index concurrently if not exists {name} on {table} using hnsw ((embedding::halfvec(2048)) halfvec_cosine_ops)")
                    except asyncpg.InsufficientPrivilegeError:
                        skipped += 1
                        print(f"{name}: not built. Another role owns {table}; run the same statement as that owner.")
                        continue
                    except asyncpg.PostgresError as exc:
                        skipped += 1
                        print(f"{name}: not built ({type(exc).__name__}). halfvec indexes need pgvector 0.7 or later.")
                        continue
                    print(f"{name}: ready ({await conn.fetchval('select pg_size_pretty(pg_relation_size($1::regclass))', name)}).")
                return int(bool(skipped))
            if action in ("init-db", "upgrade"):
                # The schema is additive; upgrade also renames the upload queue to the run queue in place.
                async with conn.transaction():
                    await conn.execute((Path(__file__).parent / "app/db/schema.sql").read_text(encoding="utf-8"))
                from app.services.checkpoints import setup_checkpoints
                await asyncio.to_thread(setup_checkpoints, settings.database_url)
                print("Database schema and graph checkpoint tables applied. Existing records retained.")
                # Back up first (OPERATIONS.md): originals move from parse JSON to document_originals, hash-checked.
                from app.services.document_ingest import migrate_originals
                moved = await migrate_originals(conn)
                print(f"Originals moved to document_originals: {moved['moved']}; hash mismatches kept in place: {moved['hash_mismatch']}.")
                return 1 if moved['hash_mismatch'] else 0
            vector = await conn.fetchval("select exists(select 1 from pg_extension where extname='vector')")
            tables = await conn.fetchval("select to_regclass('public.source_records') is not null and to_regclass('public.document_chunks') is not null and to_regclass('public.run_stages') is not null and to_regclass('public.page_extractions') is not null and to_regclass('public.asset_mentions') is not null")
            budget_schema=await conn.fetchval("select count(*)=5 from information_schema.columns where table_schema='public' and table_name='chat_model_attempts' and ((column_name='pending' and data_type='boolean') or (column_name in ('provider','kind','item') and data_type='text') or (column_name='provider_retry_after' and data_type='double precision'))")
            originals = await conn.fetchval("select to_regclass('public.document_originals') is not null")
            legacy = await conn.fetchval("select count(*) from document_parses where parsed->'raw' ?| array['original_pdf_b64','original_image_b64']") if tables else 0
            budget_schema = budget_schema and originals and not legacy
            print(f"Database reachable; pgvector={bool(vector)}; schema={bool(tables)}; chat_budget_schema={bool(budget_schema)}; parses_with_inline_originals={legacy}")
            if not budget_schema:
                print('Back up the database, apply the retained-data upgrade with backend/manage.py upgrade, then restart the backend.')
        finally:
            await conn.close()
        key = os.getenv("NVIDIA_API_KEY", "").strip()
        configured = bool(key) and not any(s in key.lower() for s in ("xxxx", "replace", "your-key"))
        print(f"NVIDIA key configured={configured} (provider access and credit not checked)")
        print(f"Embeddings enabled={settings.embeddings_enabled}; model={settings.embedding_model}; dimension={settings.embedding_dim}")
        tracing = any(os.getenv(k, "").lower() == "true" for k in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"))
        print(f"External tracing enabled={tracing}")
        return 0 if vector and tables and budget_schema and configured else 1
    except Exception as exc:
        # Connection errors can include credentials. Report the class, never the DSN.
        print(f"Readiness failed ({type(exc).__name__}). Check backend/.env and database status.")
        return 1


async def preflight(probe):
    """Free model-list check; --probe adds one tiny real call per role, recorded in the ledger."""
    import json
    from uuid import uuid4
    from app.services.model_preflight import check_models, probe_roles, summary
    try:
        await check_models()
    except Exception as exc:  # A whole missing role is reported, not raised.
        print(f'Model preflight: {type(exc).__name__}')
    print(json.dumps(summary(), indent=2))
    if not probe:
        return 0 if summary()['ok'] else 1
    from app.db import close_pool, init_pool
    from app.services.chat_budget import chat_budget
    await init_pool()
    try:
        with chat_budget(f'preflight-probe-{uuid4()}', lambda *args, **kwargs: None):
            results = await probe_roles()
    finally:
        await close_pool()
    print(json.dumps(results, indent=2))
    return 0 if all(r['ok'] for r in results) else 1


async def reembed(settings):
    """Embed every stored passage whose vector is missing or from another EMBEDDING_MODEL. Rerun to resume."""
    from uuid import uuid4
    from app.db import close_pool, init_pool
    from app.services.chat_budget import ChatBudgetExceeded, chat_budget
    from app.services.document_index import STALE_EMBEDDING, index_document_embeddings
    if not settings.embeddings_enabled:
        print('Embeddings are disabled; nothing was re-embedded.')
        return 1
    pool = await init_pool()
    model = settings.embedding_model
    try:
        # STALE_EMBEDDING binds the model as $2; $1 is an unused placeholder here.
        # Documents with rejected passages are revisited (no provider call) so their parse warning stays current.
        ids = [r['document_id'] for r in await pool.fetch(f"""select distinct document_id from document_chunks
            where $1::bigint is null and ({STALE_EMBEDDING} or evidence->>'embedding_rejected'=$2) order by 1""", None, model)]
        print(f'{len(ids)} document(s) need {model} vectors.')
        for document_id in ids:
            # One standalone budget per document, so each provider attempt is in the ledger.
            try:
                with chat_budget(f'reembed-{document_id}-{uuid4()}', lambda *args, **kwargs: None):
                    status = await index_document_embeddings(pool, document_id)
            except ChatBudgetExceeded as error:
                status = f'budget rejected ({error})'
            print(f'Document {document_id}: {status}', flush=True)
            if status not in ('ready', 'ready_except_rejected'):
                break  # Stop at the first failure; finished documents keep their vectors.
        total, missing, rejected = await pool.fetchrow(f"""select count(*), count(*) filter (where {STALE_EMBEDDING}),
            count(*) filter (where evidence->>'embedding_rejected'=$2) from document_chunks where $1::bigint is null""", None, model)
        print(f'Coverage: {total-missing-rejected}/{total} passages have {model} vectors; {rejected} rejected by the provider (keyword only, recorded as parse warnings); {missing} missing.')
        if missing:
            print('Re-embedding is incomplete. Search uses keywords for the remaining passages; rerun this command to resume.')
        return 1 if missing else 0
    finally:
        await close_pool()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "check-model", "init-db", "upgrade", "vector-index", "import-figure-hints", "reembed", "preflight", "cache", "release-record", "prune-checkpoints"))
    parser.add_argument('cache_action', nargs='?', choices=('stats', 'clear'), default='stats', help='cache: show stats or clear entries')
    parser.add_argument('--namespace', choices=('query_embedding', 'rerank', 'topic', 'claim_verdict', 'answer', 'page_render'), help='cache clear: one namespace')
    parser.add_argument('--document-id', type=int)
    parser.add_argument('--job-output', type=Path)
    parser.add_argument('--probe', action='store_true', help='preflight: one tiny real call per role (can spend quota)')
    parser.add_argument('--older-than-days', type=int, default=30, help='prune-checkpoints: finished runs older than this')
    args = parser.parse_args()
    if args.action == 'import-figure-hints' and (args.document_id is None or not 1 <= args.document_id <= 2**63 - 1 or args.job_output is None):
        parser.error('import-figure-hints requires --document-id and --job-output')
    if args.older_than_days < 1:
        parser.error('--older-than-days must be at least 1')
    raise SystemExit(asyncio.run(run(args.action, args.document_id, args.job_output, args.probe, args.cache_action, args.namespace, args.older_than_days)))
