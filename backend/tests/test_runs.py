"""Durable run queue (WP-03): lanes, queueing, control, waiting, replay and idempotency. Offline; no hosted calls."""
import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import asyncpg
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.services import document_jobs
from app.services.document_jobs import HANDLERS, RUN_SQL, RunQueueFull, RunRegistry, RunWaiting


@pytest.fixture
def runs():
    tag = uuid4().hex[:10]
    @asynccontextmanager
    async def environment():
        pool = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=8, timeout=5)
        registry = RunRegistry()
        try:
            await registry.initialize(pool)
            yield registry, pool, tag
        finally:
            await registry.close()
            async with pool.acquire() as conn:
                await conn.execute("delete from runs where label like $1", f'%{tag}%')
            await pool.close()
    return environment


async def _until(check, timeout=5):
    async with asyncio.timeout(timeout):
        while not await check():
            await asyncio.sleep(0.05)


async def _status(pool, run_id):
    return await pool.fetchval('select status from runs where id=$1', run_id)


async def _events(registry, run_id, after=0):
    return [pair async for pair in registry.events(run_id, after)]


def test_runs_queue_per_lane_and_respect_lane_concurrency(runs, monkeypatch):
    gate = asyncio.Event()
    active, peak = {'ingest': 0, 'answer': 0}, {'ingest': 0, 'answer': 0}
    async def handler(row, emit):
        lane = HANDLERS[row['kind']][0]
        active[lane] += 1
        peak[lane] = max(peak[lane], active[lane])
        try:
            await emit({'step': 'started', 'message': row['label']})
            await gate.wait()
        finally:
            active[lane] -= 1
        return 'done'
    monkeypatch.setitem(HANDLERS, 'test_ingest', ('ingest', handler))
    monkeypatch.setitem(HANDLERS, 'test_answer', ('answer', handler))
    async def scenario():
        async with runs() as (registry, pool, tag):
            started = [await registry.start(kind, f'{kind} {i} {tag}', []) for i in range(3) for kind in ('test_ingest', 'test_answer')]
            await _until(lambda: asyncio.sleep(0, active == {'ingest': 1, 'answer': 2}))
            await asyncio.sleep(0.3)  # Another claim would happen within this window if a lane over-admitted.
            assert active == {'ingest': 1, 'answer': 2}
            statuses = [await _status(pool, run['job_id']) for run in started]
            assert statuses.count('running') == 3 and statuses.count('queued') == 3
            gate.set()
            for run in started:
                await _until(lambda: _done(pool, run['job_id']))
            assert peak == {'ingest': 1, 'answer': 2}
    asyncio.run(scenario())


async def _done(pool, run_id):
    return await _status(pool, run_id) == 'done'


def test_queue_limit_returns_queue_full(runs, monkeypatch):
    gate = asyncio.Event()
    async def handler(row, emit):
        await gate.wait()
        return 'done'
    monkeypatch.setitem(HANDLERS, 'test_ingest', ('ingest', handler))
    async def scenario():
        async with runs() as (registry, pool, tag):
            first = await registry.start('test_ingest', f'running {tag}', [])
            await _until(lambda: _is(pool, first['job_id'], 'running'))
            registry._max_queued = 1
            await registry.start('test_ingest', f'queued {tag}', [])
            with pytest.raises(RunQueueFull):
                await registry.start('test_ingest', f'refused {tag}', [])
            gate.set()
    asyncio.run(scenario())


async def _is(pool, run_id, status):
    return await _status(pool, run_id) == status


def test_restart_mid_stage_requeues_and_completes(runs, monkeypatch):
    from app.services import telemetry
    calls = []
    entered = asyncio.Event()
    async def handler(row, emit):
        calls.append(row['attempts'])
        async with telemetry.stage(row['id'], 'test', 'work'):
            await emit({'step': 'working', 'message': 'Stage started'})
            entered.set()
            if len(calls) == 1:
                await asyncio.Event().wait()
        return 'done'
    monkeypatch.setitem(HANDLERS, 'test_ingest', ('ingest', handler))
    async def scenario():
        async with runs() as (registry, pool, tag):
            run = await registry.start('test_ingest', f'restart {tag}', [])
            await asyncio.wait_for(entered.wait(), 5)
            registry._worker.cancel()  # The process stops mid-stage.
            await registry.close()
            assert await _status(pool, run['job_id']) == 'running'
            recovered = RunRegistry()
            await recovered.initialize(pool)
            try:
                events = [e for _, e in await asyncio.wait_for(_events(recovered, run['job_id']), 8)]
                assert events[-1]['status'] == 'done' and any(e['step'] == 'recovered' for e in events)
                assert calls == [1, 2]
            finally:
                await recovered.close()
            await pool.execute("delete from run_stages where run_id=$1", run['job_id'])
    asyncio.run(scenario())


def test_pause_stops_after_the_current_item_and_resume_continues_the_same_attempt(runs, monkeypatch):
    calls, step = [], asyncio.Event()
    async def handler(row, emit):
        calls.append(row['attempts'])
        for item in range(3):
            if len(calls) == 1 and item == 1:
                await step.wait()
            await emit({'step': 'item', 'message': f'Item {item}'}, pausable=item < 2)
        return 'done'
    monkeypatch.setitem(HANDLERS, 'test_ingest', ('ingest', handler))
    async def scenario():
        async with runs() as (registry, pool, tag):
            run = await registry.start('test_ingest', f'pause {tag}', [])
            async def first_item():
                return await pool.fetchval("select count(*) from run_events where job_id=$1 and event->>'step'='item'", run['job_id']) == 1
            await _until(first_item)
            assert await registry.pause(run['job_id'])
            assert await _status(pool, run['job_id']) == 'running'  # Running runs finish their current item first.
            step.set()
            await _until(lambda: _is(pool, run['job_id'], 'paused'))
            events = [e['step'] for _, e in await _events(registry, run['job_id'])]
            assert events[-2:] == ['paused', '_end'] and events.count('item') == 2
            assert await registry.resume(run['job_id'])
            await _until(lambda: _done(pool, run['job_id']))
            assert calls == [1, 1]  # Resume is not a new attempt, so it cannot use up the restart cap.
            assert not await pool.fetchval('select pause_requested from runs where id=$1', run['job_id'])
    asyncio.run(scenario())


def test_queued_runs_pause_and_cancel_without_running(runs, monkeypatch):
    gate, calls = asyncio.Event(), []
    async def handler(row, emit):
        calls.append(row['label'])
        await gate.wait()
        return 'done'
    monkeypatch.setitem(HANDLERS, 'test_ingest', ('ingest', handler))
    async def scenario():
        async with runs() as (registry, pool, tag):
            first = await registry.start('test_ingest', f'first {tag}', [])
            paused = await registry.start('test_ingest', f'paused {tag}', [])
            cancelled = await registry.start('test_ingest', f'cancelled {tag}', [])
            assert await registry.pause(paused['job_id']) and await _status(pool, paused['job_id']) == 'paused'
            assert await registry.cancel(cancelled['job_id']) and await _status(pool, cancelled['job_id']) == 'cancelled'
            assert await registry.cancel(paused['job_id']) and await _status(pool, paused['job_id']) == 'cancelled'
            assert not await registry.resume(paused['job_id'])
            gate.set()
            await _until(lambda: _done(pool, first['job_id']))
            await asyncio.sleep(0.3)
            assert calls == [f'first {tag}']
            retried = await registry.retry(cancelled['job_id'])
            assert await pool.fetchval('select parent_id from runs where id=$1', retried['job_id']) == cancelled['job_id']
            await _until(lambda: _done(pool, retried['job_id']))
    asyncio.run(scenario())


def test_waiting_run_wakes_at_resume_time_without_a_new_attempt(runs, monkeypatch):
    calls = []
    async def handler(row, emit):
        calls.append(row['attempts'])
        if len(calls) == 1:
            raise RunWaiting(datetime.now(timezone.utc) + timedelta(seconds=1), 'Provider cooling down')
        return 'done'
    monkeypatch.setitem(HANDLERS, 'test_answer', ('answer', handler))
    async def scenario():
        async with runs() as (registry, pool, tag):
            run = await registry.start('test_answer', f'wait {tag}', [])
            await _until(lambda: _is(pool, run['job_id'], 'waiting'))
            row = await pool.fetchrow('select wait_reason,resume_at from runs where id=$1', run['job_id'])
            assert row['wait_reason'] == 'Provider cooling down' and row['resume_at'] > datetime.now(timezone.utc) - timedelta(seconds=1)
            await _until(lambda: _done(pool, run['job_id']), 8)
            assert calls == [1, 1]
            events = [e for _, e in await _events(registry, run['job_id'])]
            assert any(e['step'] == 'waiting' and e['resume_at'] for e in events)
    asyncio.run(scenario())


def test_idempotency_key_returns_the_same_run(runs, monkeypatch):
    gate = asyncio.Event()
    async def handler(row, emit):
        await gate.wait()
        return 'done'
    monkeypatch.setitem(HANDLERS, 'test_ingest', ('ingest', handler))
    async def scenario():
        async with runs() as (registry, pool, tag):
            key = 'key-' + tag
            first = await registry.start('test_ingest', f'once {tag}', [], idempotency_key=key)
            again = await asyncio.gather(*[registry.start('test_ingest', f'twice {tag}', [], idempotency_key=key) for _ in range(3)])
            assert {r['job_id'] for r in again} == {first['job_id']}
            assert await pool.fetchval('select count(*) from runs where idempotency_key=$1', key) == 1
            gate.set()
    asyncio.run(scenario())


def test_upgrade_renames_the_upload_queue_and_keeps_its_rows():
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        schema = 'wp03_' + uuid4().hex[:10]
        tx = conn.transaction()
        await tx.start()
        try:
            await conn.execute(f'create schema {schema}; set local search_path to {schema}')
            await conn.execute("""
                create table document_jobs (id text primary key, kind text not null, label text not null,
                    status text not null check(status in ('queued','running','done','error','cancelled')),
                    inputs jsonb, extract_assets boolean not null default false, force boolean not null default false,
                    started_at timestamptz not null default now(), finished_at timestamptz);
                create unique index document_jobs_one_active on document_jobs((true)) where status in ('queued','running');
                create table document_job_events (id bigserial primary key, job_id text not null references document_jobs(id) on delete cascade, event jsonb not null);
                alter table document_jobs add column attempts integer not null default 0;
                insert into document_jobs(id,kind,label,status,inputs,attempts) values('old','upload','Old upload','running','[]',2),('fix','reprocess','Old reprocess','done',null,1);
                insert into document_job_events(job_id,event) values('old','{"step":"parse"}')""")
            await conn.execute(RUN_SQL)
            await conn.execute(RUN_SQL)  # Startup applies it again; it must be idempotent.
            assert await conn.fetchval("select to_regclass('document_jobs')") is None
            rows = {r['id']: dict(r) for r in await conn.fetch('select id,kind,lane,status,attempts from runs')}
            assert rows['old'] == {'id': 'old', 'kind': 'document_ingest', 'lane': 'ingest', 'status': 'running', 'attempts': 2}
            assert rows['fix']['kind'] == 'document_reprocess'
            assert json.loads(await conn.fetchval("select event from run_events where job_id='old'")) == {'step': 'parse'}
            await conn.execute("insert into runs(id,kind,label,status) values('a','x','A','queued'),('b','x','B','queued'),('c','x','C','waiting'),('d','x','D','paused')")
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute("insert into runs(id,kind,label,status) values('e','x','E','unknown')")
        finally:
            await tx.rollback()
            await conn.close()
    asyncio.run(scenario())


def _frames(text):
    """Parse SSE text into (id, event) pairs."""
    out = []
    for block in text.strip().split('\n\n'):
        lines = dict(line.split(': ', 1) for line in block.splitlines() if ': ' in line)
        out.append((int(lines['id']) if 'id' in lines else None, json.loads(lines['data'])))
    return out


def test_run_api_replays_after_an_event_id_and_keeps_document_aliases(monkeypatch):
    from app.main import app
    from app.services import document_ingest
    monkeypatch.setenv('DOCLING_ENABLED', 'false')
    tag = uuid4().hex[:10]
    async def ingest(items, **options):
        for i in range(3):
            yield {'step': 'parse', 'message': f'Step {i}'}
        yield {'step': 'done', 'message': 'Finished'}
    monkeypatch.setattr(document_ingest, 'ingest_documents_events', ingest)
    try:
        with TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 12345)) as client:
            files = {'files': (f'source-{tag}.pdf', b'%PDF-1.7\nsource', 'application/pdf')}
            first = client.post('/api/documents/ingest', files=files, headers={'Idempotency-Key': 'upload-' + tag})
            again = client.post('/api/documents/ingest', files=files, headers={'Idempotency-Key': 'upload-' + tag})
            assert first.status_code == again.status_code == 200 and first.json()['job_id'] == again.json()['job_id']
            run_id = first.json()['job_id']
            frames = _frames(client.get(f'/api/runs/{run_id}/stream').text)
            ids = [i for i, _ in frames if i]
            assert frames[-1] == (None, {'step': '_end', 'message': '', 'status': 'done'}) and ids == sorted(ids)
            replay = _frames(client.get(f'/api/runs/{run_id}/stream', headers={'Last-Event-ID': str(ids[1])}).text)
            assert [i for i, _ in replay if i] == ids[2:]
            assert [i for i, _ in _frames(client.get(f'/api/runs/{run_id}/stream?after={ids[-2]}').text) if i] == ids[-1:]
            assert client.get(f'/api/runs/{run_id}').json()['status'] == 'done'
            assert run_id in {r['id'] for r in client.get('/api/runs?lane=ingest&kind=document_ingest').json()['runs']}
            assert run_id not in {r['id'] for r in client.get('/api/runs?lane=answer').json()['runs']}
            assert client.get('/api/runs/missing-run').status_code == 404
            assert client.get(f'/api/runs/{run_id}/stream', headers={'Last-Event-ID': 'x'}).status_code == 422
            assert client.post('/api/documents/ingest', files=files, headers={'Idempotency-Key': 'bad key'}).status_code == 422
            # The document job endpoints remain aliases until the UI switches.
            assert run_id in {j['id'] for j in client.get('/api/documents/jobs').json()['jobs']}
            alias = [json.loads(line[5:]) for line in client.get(f'/api/documents/jobs/{run_id}/stream').text.splitlines() if line.startswith('data:')]
            assert alias[-1]['status'] == 'done'
            assert client.post(f'/api/runs/{run_id}/pause').json() == {'ok': False}
            assert client.post(f'/api/runs/{run_id}/cancel').json() == {'ok': False}
            assert client.post(f'/api/runs/{run_id}/retry').status_code == 409
    finally:
        async def cleanup():
            conn = await asyncpg.connect(get_settings().database_url)
            try:
                await conn.execute('delete from runs where label=$1', f'source-{tag}.pdf')
            finally:
                await conn.close()
        asyncio.run(cleanup())
