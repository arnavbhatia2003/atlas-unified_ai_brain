"""Stage timeline rows, the failure taxonomy, metrics SQL and the offline upload/chat timeline gate."""
import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest

from app import db
from app.config import get_settings
from app.services import chat_budget as budget
from app.services import telemetry


@pytest.fixture
def pool(monkeypatch):
    """A test pool for telemetry writes; deletes the rows each test creates."""
    state = {}
    async def open():
        state['pool'] = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=5)
        monkeypatch.setattr(db, 'get_pool', lambda: state['pool'])
        return state['pool']
    async def close(*run_ids):
        async with state['pool'].acquire() as conn:
            await conn.execute('delete from run_stages where run_id=any($1::text[])', list(run_ids))
        await state['pool'].close()
    return SimpleNamespace(open=open, close=close)


async def _rows(pool, run_id):
    return [dict(r) for r in await pool.fetch('select * from run_stages where run_id=$1 order by id', run_id)]


def _complete(rows):
    """Every started row has exactly one end row that names it."""
    starts = {r['id'] for r in rows if r['status'] == 'started'}
    ends = [json.loads(r['meta'])['start_id'] for r in rows if r['status'] != 'started']
    return bool(starts) and sorted(ends) == sorted(starts)


def test_stage_rows_for_success_failure_and_cancellation(pool):
    run_id = 'stage-' + uuid4().hex
    async def scenario():
        conn = await pool.open()
        try:
            async with telemetry.stage(run_id, 'chat', 'ok', 1, prompt='abc') as record:
                record['cache_hit'] = True
            with pytest.raises(ValueError):
                async with telemetry.stage(run_id, 'chat', 'bad'):
                    raise ValueError('contract')
            async def slow():
                async with telemetry.stage(run_id, 'chat', 'slow'):
                    await asyncio.sleep(10)
            task = asyncio.create_task(slow())
            await asyncio.sleep(0.2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            rows = await _rows(conn, run_id)
            assert _complete(rows)
            ends = {r['stage']: r for r in rows if r['status'] != 'started'}
            assert (ends['ok']['status'], ends['ok']['item'], ends['ok']['cache_hit'], json.loads(ends['ok']['meta'])['prompt']) == ('succeeded', '1', True, 'abc')
            assert (ends['bad']['status'], ends['bad']['error_class']) == ('failed', 'contract_invalid')
            assert (ends['slow']['status'], ends['slow']['error_class']) == ('failed', 'cancelled')
            assert all(r['ended_at'] is not None and r['duration_ms'] >= 0 for r in ends.values())
        finally:
            await pool.close(run_id)
    asyncio.run(scenario())


def test_failing_telemetry_write_never_changes_the_work(monkeypatch):
    def unavailable():
        raise RuntimeError('Database pool is not initialized')
    monkeypatch.setattr(db, 'get_pool', unavailable)
    async def scenario():
        async with telemetry.stage('run', 'chat', 'ok') as record:
            result = 'done'
        assert result == 'done' and record['status'] == 'succeeded'
        with pytest.raises(KeyError):
            async with telemetry.stage('run', 'chat', 'bad'):
                raise KeyError('original')
    asyncio.run(scenario())


def test_stage_without_a_run_writes_nothing(monkeypatch):
    monkeypatch.setattr(db, 'get_pool', lambda: pytest.fail('no run, no write'))
    async def scenario():
        async with telemetry.stage(None, 'chat', 'ok'):
            pass
    asyncio.run(scenario())


def test_stage_counts_budget_calls_and_uses_its_run_id(pool):
    run_id = 'budget-' + uuid4().hex
    async def scenario():
        conn = await pool.open()
        try:
            with budget.chat_budget(run_id, lambda *a, **k: None) as state:
                async with telemetry.stage(None, 'upload', 'embed'):
                    state['calls'] += 2
                    state['tokens'] += 300
            end = [r for r in await _rows(conn, run_id) if r['status'] != 'started']
            assert [(r['stage'], r['calls'], r['tokens']) for r in end] == [('embed', 2, 300)]
        finally:
            await pool.close(run_id)
    asyncio.run(scenario())


class _Status(Exception):
    def __init__(self, code):
        super().__init__('PRIVATE_PROVIDER_BODY')
        self.status_code = code


def test_taxonomy_maps_each_raised_exception_type():
    from app.services.chat_budget import ChatBudgetExceeded, ModelUnavailable
    from app.services.document_jobs import JobBusy
    from app.services.document_visuals import VisualEvidenceError
    from app.services.embeddings import EmbeddingRejected
    from app.services.llm import ModelsRetired, ModelUnavailableForInput
    from app.services.model_preflight import ModelRoleMissing
    from app.services.remote_parser import RemoteParserUnavailable
    from app.workflows.chat import _EvidenceValidationError
    cases = [
        (asyncio.CancelledError(), None, 'cancelled'), (TimeoutError(), None, 'deadline_exceeded'),
        (ModelsRetired(), None, 'model_retired'), (ModelRoleMissing(), None, 'model_retired'),
        (ModelUnavailable('cooling'), None, 'provider_rate_limited'), (ChatBudgetExceeded('cap'), None, 'budget_exhausted'),
        (ModelUnavailableForInput(), None, 'provider_unavailable'), (RemoteParserUnavailable('off'), None, 'extraction_unavailable'),
        (VisualEvidenceError('page'), None, 'request_invalid'), (JobBusy('busy'), None, 'request_invalid'),
        (EmbeddingRejected('422'), None, 'retrieval_degraded'), (_EvidenceValidationError([]), None, 'claim_rejected'),
        (_Status(429), None, 'provider_rate_limited'), (_Status(401), None, 'credential_rejected'), (_Status(403), None, 'credential_rejected'),
        (_Status(404), None, 'model_retired'), (_Status(410), None, 'model_retired'), (_Status(503), None, 'provider_unavailable'),
        (_Status(400), None, 'request_invalid'), (ConnectionError(), None, 'provider_unavailable'),
        (ValueError(), None, 'contract_invalid'), (ValueError(), 'parse', 'parse_failed'), (ValueError(), 'page_extraction', 'parse_failed'),
        (RuntimeError(), None, 'internal_error'),
    ]
    for exc, stage, expected in cases:
        assert telemetry.error_class(exc, stage) == expected, (type(exc).__name__, stage)
    assert {expected for *_, expected in cases} <= set(telemetry.ERROR_CLASSES)


def test_prompt_version_is_the_first_12_hex_of_sha256():
    assert telemetry.prompt_version('template') == hashlib.sha256(b'template').hexdigest()[:12]


def test_metrics_endpoint_aggregates_fixture_rows(pool, monkeypatch):
    from app.api import routes
    tag = uuid4().hex
    runs = [f'metrics-{tag}-{i}' for i in range(3)]
    kind, model = 'fixture-' + tag, 'metrics-model-' + tag
    async def scenario():
        conn = await pool.open()
        try:
            rows = [(runs[0], 'parse', 'succeeded', None, 100, False), (runs[0], 'parse', 'succeeded', None, 300, True),
                    (runs[1], 'parse', 'failed', 'parse_failed', 200, False), (runs[1], 'embed', 'started', None, None, False)]
            for run_id, name, status, error, ms, hit in rows:
                await conn.execute("""insert into run_stages(run_id,kind,stage,status,error_class,started_at,ended_at,duration_ms,cache_hit)
                    values($1,$2,$3,$4,$5,now(),case when $4='started' then null else now() end,$6,$7)""", run_id, kind, f'{name}-{tag}', status, error, ms, hit)
            await conn.execute("""insert into chat_model_attempts(run_id,model,reserved_tokens,actual_tokens,status,provider_status,provider)
                values($1,$2,10,50,'succeeded',null,'nvidia'),($1,$2,10,null,'failed',503,'nvidia'),($3,$2,20,null,'failed',503,'nvidia')""", runs[0], model, runs[1])
            monkeypatch.setattr(routes, 'get_pool', lambda: conn)
            summary = await routes.metrics_summary(hours=1)
            stages = {s['stage']: s for s in summary['stages']}
            assert (stages[f'parse-{tag}']['ended'], stages[f'parse-{tag}']['p50_ms'], stages[f'parse-{tag}']['p95_ms']) == (3, 200, 290)
            assert f'embed-{tag}' not in stages  # An open stage has no duration yet.
            statuses = {(s['stage'], s['status'], s['error_class']): s['count'] for s in summary['statuses'] if s['stage'].endswith(tag)}
            assert statuses == {(f'parse-{tag}', 'succeeded', None): 2, (f'parse-{tag}', 'failed', 'parse_failed'): 1, (f'embed-{tag}', 'started', None): 1}
            assert [(e['provider_status'], e['count']) for e in summary['provider_errors'] if e['model'] == model] == [(503, 2)]
            assert [(r['runs'], r['calls'], r['tokens']) for r in summary['runs'] if r['kind'] == kind] == [(2, 3, 80)]
            assert summary['cache_hit_rate'] is not None and 0 < summary['cache_hit_rate'] <= 1
        finally:
            async with conn.acquire() as c:
                await c.execute('delete from chat_model_attempts where model=$1', model)
            await pool.close(*runs)
    asyncio.run(scenario())


def test_offline_upload_produces_a_complete_timeline(pool, monkeypatch):
    from app.services.document_ingest import ingest_documents_events
    monkeypatch.setenv('DOCLING_ENABLED', 'false')
    job_id = 'upload-' + uuid4().hex
    system = '__test_timeline__' + uuid4().hex
    data = (Path(__file__).parent / 'fixtures/manual_exam/controlled/site-register.pdf').read_bytes() + b'\n% ' + system.encode()
    async def scenario():
        conn = await pool.open()
        try:
            with budget.chat_budget(job_id, lambda *a, **k: None):
                events = [e async for e in ingest_documents_events([(system, 'source.pdf', data)])]
            assert events[-1]['step'] == 'done'
            rows = await _rows(conn, job_id)
            assert _complete(rows)
            assert {r['stage'] for r in rows} == {'parse', 'save', 'chunk', 'page_extraction'}
            assert {r['kind'] for r in rows} == {'upload'} and all(r['status'] in ('started', 'succeeded') for r in rows)
            timeline = await telemetry.run_timeline(conn, job_id)
            assert timeline['first_failed_stage'] is None and len(timeline['stages']) == len(rows)
        finally:
            await conn.execute('delete from document_parses where system=$1', system)
            await conn.execute('delete from connectors where name=$1', system)
            await pool.close(job_id)
    asyncio.run(scenario())


def test_offline_chat_turn_produces_a_complete_timeline_and_metrics(pool, monkeypatch):
    from unittest.mock import AsyncMock
    from app.api import routes
    from app.services import llm, persistence
    from app.workflows import chat
    model = 'timeline-' + uuid4().hex
    config = SimpleNamespace(chat_provider='google_genai', chat_model=model, chat_fast_model=model, gemini_max_rpd=20, gemini_fast_max_rpd=500,
                             chat_max_model_calls=24, chat_max_estimated_tokens=400000, gemini_max_estimated_tpm=200000, gemini_max_rpm=120,
                             gemini_fast_max_rpm=120, nvidia_max_rpm=35, chat_generation_timeout_seconds=90, chat_timeout_seconds=360, chat_thinking_level=None)
    claim = 'Inspect the pump every 90 days.'

    class Model:
        max_output_tokens = 4096
        async def ainvoke(self, messages, **kwargs):
            id = await budget.admit_google_call(model, messages, {**kwargs, 'max_retries': 0}, 4096)
            schema = kwargs['response_format']['json_schema']['schema']
            if 'claims' in schema['properties']:
                spans = schema['$defs']['_ClaimReferences']['properties']['evidence']['items']['enum']
                data = {'answerable': True, 'claims': [{'text': claim, 'evidence': [spans[0]]}]}
            elif 'verdicts' in schema['properties']:
                index = schema['$defs']['_ClaimVerdict']['properties']['index']['enum'][0]
                data = {'verdicts': [{'index': index, 'supported': True, 'reason': 'Controlled source'}]}
            else:
                span = schema['$defs']['_RequiredFact']['properties']['evidence']['items']['enum'][0]
                data = {'requirements': [{'fact': claim, 'evidence': [span], 'covered': True}]}
            await budget.finish_google_call(id, status='succeeded', usage={'total_tokens': 100})
            return SimpleNamespace(content=json.dumps(data))

    async def triage(*args, **kwargs):
        return {'scope': 'in_scope', 'intent': 'ask', 'clarify': ''}

    async def scenario():
        conn = await pool.open()
        for module in (budget, chat, llm):
            monkeypatch.setattr(module, 'get_settings', lambda: config)
        monkeypatch.setattr(budget, 'get_pool', lambda: conn)
        monkeypatch.setattr(chat, 'get_pool', lambda: conn)
        monkeypatch.setattr(routes, 'get_pool', lambda: conn)
        monkeypatch.setattr(chat, 'get_chat_graph', chat.build_chat_graph)
        monkeypatch.setattr(chat, '_triage', triage)
        monkeypatch.setattr(persistence, 'graph_is_current', AsyncMock(return_value=True))
        monkeypatch.setattr(chat, 'get_answer_model', Model)
        monkeypatch.setattr(chat, 'get_fast_chat_model', Model)
        doc = await conn.fetchval("insert into document_parses(system,filename,sha256,parsed,status) values('timeline','manual.pdf',$1,'{\"raw\":{}}','processed') returning id", uuid4().hex * 2)
        await conn.execute("insert into document_chunks(document_id,chunk_index,page,text,evidence) values($1,0,3,$2,'{}'::jsonb)", doc, claim)
        run_id = None
        try:
            events = [json.loads(e.removeprefix('data: ')) async for e in chat.run_chat_events('How often is the pump inspected?', document_id=doc)]
            run_id = events[0]['run_id']
            assert next(e['result'] for e in events if e['step'] == 'complete')['answer_mode'] == 'llm'
            rows = await _rows(conn, run_id)
            assert _complete(rows)
            assert {'scope', 'route', 'guard', 'topic', 'ask', 'retrieve', 'draft', 'quote_copy', 'arithmetic', 'claim_check',
                    'completeness', 'claim_verdicts', 'completeness_verdict', 'publish'} <= {r['stage'] for r in rows}
            assert not [r for r in rows if r['status'] == 'failed']
            draft = next(r for r in rows if r['stage'] == 'draft' and r['status'] == 'succeeded')
            assert draft['calls'] == 1 and len(json.loads(draft['meta'])['prompt']) == 12
            summary = await routes.metrics_summary(hours=1)
            assert {'draft', 'claim_check', 'completeness'} <= {s['stage'] for s in summary['stages']}
            assert any(r['kind'] == 'chat' and r['calls'] >= 3 for r in summary['runs'])
        finally:
            await conn.execute('delete from document_parses where id=$1', doc)
            await conn.execute('delete from chat_model_attempts where model=$1', model)
            await pool.close(*([run_id] if run_id else []))
    asyncio.run(scenario())


def test_evaluate_records_the_backend_first_failed_stage(monkeypatch, tmp_path):
    import httpx
    import evaluate
    def handle(request):
        if request.url.path == '/api/health':
            hashes = {p.relative_to(evaluate.ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((evaluate.ROOT/'backend/app').rglob('*.py'))}
            return httpx.Response(200, json={'checks': {'api': {'source_sha256': hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()}}})
        if request.url.path == '/api/runs/run-7/stages':
            return httpx.Response(200, json={'run_id': 'run-7', 'stages': [], 'first_failed_stage': {'stage': 'claim_verdicts', 'item': None, 'error_class': 'claim_rejected'}})
        events = [{'step': 'start', 'run_id': 'run-7'}, {'step': 'complete', 'result': {'answer': '', 'answer_mode': 'source_excerpts'}}]
        return httpx.Response(200, text=''.join(f'data: {json.dumps(e)}\n\n' for e in events))
    client = httpx.Client
    monkeypatch.setattr(evaluate.httpx, 'Client', lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs))
    cases = tmp_path / 'cases.json'
    cases.write_text(json.dumps([{'id': 'case', 'question': 'Stated?', 'expected': 'answer'}]))
    output = tmp_path / 'report.json'
    evaluate.run(cases, output, 'http://localhost')
    case = json.loads(output.read_text(encoding='utf-8'))['cases'][0]
    assert (case['first_failed_stage'], case['failure_class']) == ('claim_verdicts', 'claim_rejected')
