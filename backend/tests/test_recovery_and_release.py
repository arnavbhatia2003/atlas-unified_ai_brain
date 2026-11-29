"""Restart recovery for the run kinds without one elsewhere, checkpoint pruning and the release record (WP-21). Offline."""
import asyncio
import json
import subprocess
from uuid import uuid4

import asyncpg
import pytest

from app.config import get_settings


async def _wait(pool, run_id, seconds=20):
    async with asyncio.timeout(seconds):
        while (status := await pool.fetchval('select status from runs where id=$1', run_id)) not in ('done', 'error'):
            await asyncio.sleep(0.05)
    return status


async def _restart_during(start, entered):
    """Start a run, stop the process once `entered` is set, start a new worker and wait for the run to finish."""
    from app import db
    from app.services.document_jobs import RunRegistry
    pool = await db.init_pool()
    registry, recovered, run_id = RunRegistry(), RunRegistry(), None
    try:
        await registry.initialize(pool)
        run_id = await start(registry)
        await asyncio.wait_for(entered.wait(), 10)
        registry._worker.cancel()
        await registry.close()
        assert await pool.fetchval('select status from runs where id=$1', run_id) == 'running'
        await recovered.initialize(pool)
        status = await _wait(pool, run_id)
        steps = [json.loads(e['event'])['step'] for e in await pool.fetch('select event from run_events where job_id=$1 order by id', run_id)]
        return status, steps, pool
    finally:
        await recovered.close()
        if run_id:
            await pool.execute('delete from runs where id=$1', run_id)


def _blocking_once(calls, entered):
    """Record each call's arguments; the first call blocks until the process stops."""
    async def block(*args, **kwargs):
        calls.append((args, kwargs))
        if len(calls) == 1:
            entered.set()
            await asyncio.Event().wait()
    return block


def test_restart_during_records_import_publication_completes(monkeypatch):
    from app import db
    from app.services import pipeline
    calls, entered = [], asyncio.Event()
    block = _blocking_once(calls, entered)
    async def publish(systems, run_id=None):
        yield {'step': 'start', 'message': 'Ingesting'}
        await block(systems)
        yield {'step': 'complete', 'message': 'Ingestion complete', 'summary': {'new': 1}}
    monkeypatch.setattr(pipeline, 'ingest_records', publish)
    async def scenario():
        try:
            start = lambda r: r.start('records_import', 'WP-21 import ' + uuid4().hex, [], request={'systems': ['__wp21_import']})
            status, steps, _ = await _restart_during(lambda r: _job(start(r)), entered)
            assert status == 'done' and 'recovered' in steps and steps.count('complete') == 1
            assert [c[0] for c in calls] == [(['__wp21_import'],)] * 2
        finally:
            await db.close_pool()
    asyncio.run(scenario())


async def _job(started):
    return (await started)['job_id']


def test_restart_during_document_reprocess_keeps_the_reprocess_request(monkeypatch):
    from app import db
    from app.services import document_ingest
    calls, entered = [], asyncio.Event()
    block = _blocking_once(calls, entered)
    async def ingest(items, **options):
        yield {'step': 'saved', 'message': 'Custody retained'}
        await block(items, **options)
        yield {'step': 'done', 'message': 'Finished'}
    monkeypatch.setattr(document_ingest, 'ingest_documents_events', ingest)
    async def scenario():
        try:
            start = lambda r: r.start('document_reprocess', 'WP-21 reprocess ' + uuid4().hex, [('__wp21', 'm.pdf', b'original bytes')], force=True)
            status, steps, _ = await _restart_during(lambda r: _job(start(r)), entered)
            assert status == 'done' and 'recovered' in steps
            assert len(calls) == 2 and all(c[0][0] == [('__wp21', 'm.pdf', b'original bytes')] and c[1]['force'] is True for c in calls)
        finally:
            await db.close_pool()
    asyncio.run(scenario())


def test_restart_during_asset_extraction_reuses_the_stored_readings(monkeypatch):
    from app import db
    from app.services import pipeline
    from app.services.document_ingest import stored_json
    from test_asset_extraction import _Model, _fake, _parsed
    entered = asyncio.Event()
    class Blocking(_Model):
        async def ainvoke(self, messages, **kwargs):
            if len(self.calls) == 12 and not entered.is_set():  # The process stops while reading the 13th passage.
                self.calls.append(messages[-1].content)
                entered.set()
                await asyncio.Event().wait()
            return await super().ainvoke(messages, **kwargs)
    model = Blocking()
    _fake(monkeypatch, model)
    async def publish(systems, run_id=None):
        yield {'step': 'complete', 'message': 'Ingestion complete'}
    monkeypatch.setattr(pipeline, 'ingest_records', publish)
    async def scenario():
        pool = await db.init_pool()
        tag = uuid4().hex[:10]
        system, parsed = f'__wp21_{tag}', _parsed(30, tag)
        parsed.raw['asset_extraction'] = {'status': 'not_requested'}
        document_id = await pool.fetchval("""insert into document_parses(system,filename,sha256,parser,page_count,title,parsed,status)
            values($1,$2,$3,'test',3,'Log',$4::jsonb,'processed') returning id""", system, parsed.filename, parsed.sha256, stored_json(parsed))
        try:
            start = lambda r: r.start('asset_extraction', f'WP-21 assets {tag}', [], request={'document_id': document_id})
            status, steps, _ = await _restart_during(lambda r: _job(start(r)), entered)
            assert status == 'done' and 'recovered' in steps
            # 12 stored readings reused; the interrupted passage and the remaining 17 are read, plus one document-type call.
            assert len(model.calls) == 13 + 18 + 1
            raw = json.loads(await pool.fetchval('select parsed from document_parses where id=$1', document_id))['raw']['asset_extraction']
            assert raw['status'] == 'complete' and raw['read_passages'] == 30
        finally:
            await pool.execute("delete from source_records where system=$1", system)
            await pool.execute("delete from document_parses where id=$1", document_id)
            await pool.execute("delete from connectors where name=$1", system)
            await db.close_pool()
    asyncio.run(scenario())


def test_prune_checkpoints_removes_only_threads_of_runs_finished_before_the_cutoff():
    from app.services.checkpoints import prune_checkpoints
    tag = uuid4().hex[:10]
    runs = {'old': "now()-interval '31 days'", 'recent': "now()-interval '1 day'", 'running': 'null'}
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        threads = {name: f'wp21-{name}-{tag}' for name in (*runs, 'orphan')}
        try:
            for name, finished in runs.items():
                await conn.execute(f"""insert into runs(id,kind,label,status,finished_at)
                    values($1,'chat_turn',$2,$3,{finished})""", threads[name], f'WP-21 {tag}', 'running' if name == 'running' else 'done')
            for thread in threads.values():
                await conn.execute("""insert into checkpoints(thread_id,checkpoint_ns,checkpoint_id,checkpoint,metadata)
                    values($1,'','c1','{}'::jsonb,'{}'::jsonb)""", thread)
                await conn.execute("""insert into checkpoint_writes(thread_id,checkpoint_ns,checkpoint_id,task_id,idx,channel,blob)
                    values($1,'','c1','t',0,'x','\\x00'::bytea)""", thread)
                await conn.execute("""insert into checkpoint_blobs(thread_id,checkpoint_ns,channel,version,type)
                    values($1,'','x','1','empty')""", thread)
            assert await prune_checkpoints(conn, 30) >= 2
            for table in ('checkpoints', 'checkpoint_writes', 'checkpoint_blobs'):
                left = {r['thread_id'] for r in await conn.fetch(f'select thread_id from {table} where thread_id like $1', f'%{tag}')}
                assert left == {threads['recent'], threads['running']}, table
            assert await conn.fetchval('select count(*) from runs where label=$1', f'WP-21 {tag}') == 3  # Run rows stay.
        finally:
            for table in ('checkpoint_writes', 'checkpoint_blobs', 'checkpoints'):
                await conn.execute(f'delete from {table} where thread_id like $1', f'%{tag}')
            await conn.execute('delete from runs where label=$1', f'WP-21 {tag}')
            await conn.close()
    asyncio.run(scenario())


def test_release_record_names_the_revision_versions_chains_and_evidence(tmp_path):
    import manage
    from app.services.documents import PARSER_VERSION
    from app.workflows.rubrics import PROMPT_VERSIONS
    record = json.loads(manage.release_record(get_settings(), tmp_path).read_text(encoding='utf-8'))
    assert record['git_sha'] == subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=manage.ROOT, capture_output=True, text=True).stdout.strip()
    assert record['prompt_versions'] == PROMPT_VERSIONS and record['parser_version'] == PARSER_VERSION
    assert record['model_chains']['answer'] and record['model_chains']['fast']
    assert record['chunking_version'] == get_settings().chunking_version and record['cache']['enabled'] is get_settings().cache_enabled
    wps = [row['wp'] for row in record['evaluation_evidence']]
    assert ('01' in wps) == (manage.ROOT / 'docs/IMPLEMENTATION_PLAN.md').exists() and all(row['evidence'].startswith('evaluation-results/') for row in record['evaluation_evidence'])
    assert all(not limit.split(': ', 1)[1].startswith('Done') for limit in record['known_limits'])
    assert not any(key in json.dumps(record).lower() for key in ('api_key', 'nvapi-', 'aiza', 'password'))
