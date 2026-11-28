"""Record import and connector sync as durable ingest runs (WP-16). Offline; no hosted calls."""
import asyncio
import json
from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg

from app.config import get_settings


@asynccontextmanager
async def _environment(kind='manual', payload=None, endpoint=None):
    from app import db
    from app.services.document_jobs import RunRegistry
    tag = uuid4().hex[:10]
    pool = await db.init_pool()
    registry = RunRegistry()
    await registry.initialize(pool)
    cid = await pool.fetchval("insert into connectors(name,kind,endpoint,payload) values($1,$2,$3,$4::jsonb) returning id",
                              f'__sync_{tag}', kind, endpoint, None if payload is None else json.dumps(payload))
    state = {'registry': registry}
    try:
        yield state, pool, cid, tag
    finally:
        await state['registry'].close()
        await pool.execute("delete from runs where label like $1", f'%{tag}%')
        await pool.execute("delete from connectors where id=$1", cid)
        await db.close_pool()


async def _start(registry, cid, tag):
    return (await registry.start('connector_sync', f'Sync {tag}', [], request={'connector_id': cid, 'payload': None}))['job_id']


async def _wait(pool, run_id, statuses, seconds=10):
    async with asyncio.timeout(seconds):
        while (status := await pool.fetchval('select status from runs where id=$1', run_id)) not in statuses:
            await asyncio.sleep(0.05)
    return status


async def _steps(pool, run_id):
    return [json.loads(r['event']) for r in await pool.fetch('select event from run_events where job_id=$1 order by id', run_id)]


def _summary(**counts):
    return {'new': 0, 'updated': 0, 'skipped': 0, 'absent': 0, 'schema_changes': {}, **counts}


def test_interrupted_sync_resumes_from_the_fetched_rows(monkeypatch):
    from app.services import connectors, pipeline
    from app.services.document_jobs import RunRegistry
    records = [{'record_id': 'a', 'serial_number': 'SN-1'}, {'record_id': 'b', 'serial_number': 'SN-2'}]
    fetches, published, entered = [], [], asyncio.Event()
    def fetch(url):
        fetches.append(url)
        return records
    async def publish(systems, run_id=None):
        published.append(systems)
        yield {'step': 'start', 'message': 'Ingesting'}
        if len(published) == 1:
            entered.set()
            await asyncio.Event().wait()  # The process stops during publication.
        yield {'step': 'complete', 'message': 'Ingestion complete', 'summary': _summary(new=2)}
    monkeypatch.setattr(connectors, '_http_get_json', fetch)
    monkeypatch.setattr(pipeline, 'ingest_records', publish)
    async def scenario():
        async with _environment('api', endpoint='https://example.invalid/records') as (state, pool, cid, tag):
            run_id = await _start(state['registry'], cid, tag)
            await asyncio.wait_for(entered.wait(), 10)
            state['registry']._worker.cancel()
            await state['registry'].close()
            state['registry'] = RunRegistry()
            await state['registry'].initialize(pool)
            assert await _wait(pool, run_id, ('done', 'error')) == 'done'
            assert len(fetches) == 1 and published[0] == published[1]  # The restart reused the fetched rows.
            steps = await _steps(pool, run_id)
            assert 'recovered' in [s['step'] for s in steps]
            assert any('Reusing 2 record(s)' in s['message'] for s in steps)
            source = await pool.fetchrow('select status,last_result from connectors where id=$1', cid)
            assert source['status'] == 'idle' and json.loads(source['last_result'])['new'] == 2
    asyncio.run(scenario())


def test_source_outage_waits_then_resumes(monkeypatch):
    from app.services import connectors, pipeline
    calls = []
    def fetch(url):
        calls.append(url)
        if len(calls) <= connectors.FETCH_ATTEMPTS:
            raise ConnectionRefusedError('source down')
        return [{'record_id': 'a'}]
    async def publish(systems, run_id=None):
        yield {'step': 'complete', 'message': 'Ingestion complete', 'summary': _summary(new=1)}
    monkeypatch.setattr(connectors, '_http_get_json', fetch)
    monkeypatch.setattr(connectors, 'FETCH_BACKOFF', 0)
    monkeypatch.setattr(pipeline, 'ingest_records', publish)
    async def scenario():
        async with _environment('api', endpoint='https://example.invalid/records') as (state, pool, cid, tag):
            run_id = await _start(state['registry'], cid, tag)
            assert await _wait(pool, run_id, ('waiting', 'done', 'error')) == 'waiting'
            assert len(calls) == connectors.FETCH_ATTEMPTS
            assert await pool.fetchval('select status from connectors where id=$1', cid) == 'waiting'
            waiting = [s for s in await _steps(pool, run_id) if s['step'] == 'waiting']
            assert waiting and 'unavailable' in waiting[0]['message'] and 'unchanged' in waiting[0]['message']
            assert await pool.fetchval("select status from run_stages where run_id=$1 and stage='fetch' and status<>'started'", run_id) == 'waiting'
            await pool.execute('update runs set resume_at=now() where id=$1', run_id)  # The source is back.
            state['registry']._wake.set()
            assert await _wait(pool, run_id, ('done', 'error')) == 'done'
            assert len(calls) == connectors.FETCH_ATTEMPTS + 1
            assert await pool.fetchval('select status from connectors where id=$1', cid) == 'idle'
    asyncio.run(scenario())


def test_partial_sync_reports_rejected_and_absent_rows(monkeypatch):
    from app.services import pipeline
    payload = [{'record_id': 'a'}, {'record_id': 'a'}, {'name': 'no id'}, {'record_id': True}, {'record_id': 'b', 'site': 'North'}]
    published = []
    async def publish(systems, run_id=None):
        published.append(systems)
        yield {'step': 'complete', 'message': 'Ingestion complete', 'summary': _summary(new=1, absent=2)}
    monkeypatch.setattr(pipeline, 'ingest_records', publish)
    async def scenario():
        async with _environment('manual', payload=payload) as (state, pool, cid, tag):
            run_id = await _start(state['registry'], cid, tag)
            assert await _wait(pool, run_id, ('done', 'error')) == 'done'
            assert list(published[0].values()) == [[{'record_id': 'b', 'site': 'North'}]]
            report = json.loads(await pool.fetchval('select last_result from connectors where id=$1', cid))
            assert report['rejected'] == 4 and report['absent'] == 2 and report['partial'] is True
            assert [r['reason'] for r in report['rejected_rows']] == ['duplicate record_id'] * 2 + ['missing or invalid record_id'] * 2
            message = next(s['message'] for s in await _steps(pool, run_id) if s['step'] == 'report')
            assert '1 new' in message and '2 absent' in message and '4 rejected' in message and 'partial sync' in message
    asyncio.run(scenario())


def test_schema_drift_creates_one_review_and_a_resumed_publication_keeps_the_stored_delta(monkeypatch):
    from app.services import pipeline
    from app.workflows import retrieval
    original_bundles = retrieval.materialize_okf_bundles
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        transaction = conn.transaction()
        await transaction.start()
        system, run_id = '__drift_' + uuid4().hex, uuid4().hex
        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield conn
        monkeypatch.setattr(pipeline, 'get_pool', lambda: Pool())
        async def failed_bundle(*args):
            raise RuntimeError('Injected publication failure')
        async def drift_items():
            return await conn.fetch("select payload,reason from review_queue where kind='schema_drift' and status='open' and payload->>'system'=$1", system)
        try:
            await conn.execute("insert into runs(id,kind,lane,label,status) values($1,'connector_sync','ingest','drift test','running')", run_id)
            first = [{'record_id': 'r1', 'serial': 'SN-100001', 'site': 'North'}, {'record_id': 'r2', 'serial': 'SN-100002', 'site': 'South'}]
            events = [e async for e in pipeline.ingest_records({system: first})]
            assert events[-1]['step'] == 'complete' and events[-1]['summary']['schema_changes'] == {}
            second = [{'record_id': 'r1', 'serial_number': 'SN-100001', 'owner': 'Ops'}, {'record_id': 'r2', 'serial_number': 'SN-100002', 'owner': 'Ops'}]
            monkeypatch.setattr(retrieval, 'materialize_okf_bundles', failed_bundle)
            events = [e async for e in pipeline.ingest_records({system: second}, run_id=run_id)]
            assert events[-1]['step'] == 'error' and 'previous graph retained' in events[-1]['message']
            expected = {system: {'added': ['owner'], 'removed': ['site'], 'renamed': [{'from': 'serial', 'to': 'serial_number'}]}}
            assert [e['schema_changes'] for e in events if e['step'] == 'schema_drift'] == [expected]
            assert len(await drift_items()) == 1  # The review item commits with the stored delta, not the failed graph.
            # A retry or new sync gets a new run ID and compares against the updated records; the review item stays.
            await conn.execute("insert into runs(id,kind,lane,label,status) values($1,'connector_sync','ingest','drift retry','running')", retry_id := uuid4().hex)
            events = [e async for e in pipeline.ingest_records({system: second}, run_id=retry_id)]
            assert events[-1]['step'] == 'error' and not any(e['step'] == 'schema_drift' for e in events)
            assert len(await drift_items()) == 1
            monkeypatch.setattr(retrieval, 'materialize_okf_bundles', original_bundles)
            for _ in range(2):  # The resumed run reuses its stored delta; a repeat adds no second review.
                events = [e async for e in pipeline.ingest_records({system: second}, run_id=run_id)]
                summary = events[-1]['summary']
                assert summary['updated'] == 2 and summary['skipped'] == 0 and summary['schema_changes'] == expected
            items = await drift_items()
            assert len(items) == 1 and 'serial to serial_number' in items[0]['reason']
            # A later rebuild keeps the open schema review (other derived reviews are rebuilt).
            events = [e async for e in pipeline.ingest_records({})]
            assert events[-1]['step'] == 'complete' and len(await drift_items()) == 1
        finally:
            await transaction.rollback()
            await conn.close()
    asyncio.run(scenario())
