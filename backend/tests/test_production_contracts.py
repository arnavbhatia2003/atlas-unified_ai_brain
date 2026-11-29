"""Failure-oriented checks for source custody, claim evidence, jobs and deployment."""
import asyncio
import json
import math
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.config import Settings, get_settings
from app.services.documents import DocChunk, ParsedDocument, _extract_chunks_and_outline, parsed_from_dict, parsed_to_dict
from app.services.evidence import chunk_metadata, index_version, normalized_quote, text_hash
from app.workflows.chat import _validate_claims
from evaluate_components import label_coverage, load_component_cases, map_labels, retrieval_metrics


def test_native_upload_progress_does_not_advertise_disabled_ocr(monkeypatch):
    from app import db
    from app.services.document_ingest import ingest_documents_events
    import base64
    async def scenario():
        pool = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=5)
        monkeypatch.setattr(db, 'get_pool', lambda: pool)
        monkeypatch.setenv('DOCLING_ENABLED', 'false')
        system = '__test_native_progress__' + uuid4().hex
        data = (Path(__file__).parent/'fixtures/manual_exam/controlled/site-register.pdf').read_bytes() + b'\n% ' + system.encode()
        try:
            events = [event async for event in ingest_documents_events([(system, 'source.pdf', data)])]
            progress = [event['message'] for event in events if event['step'] in ('parse', 'saved', 'searchable')]
            assert progress and all('Layout/OCR disabled' in message for message in progress)
            assert all('then Docling' not in message and 'may still be running' not in message for message in progress)
            assert events[-1]['step'] == 'done'
            async with pool.acquire() as conn:
                row = await conn.fetchrow('select id,status,parsed from document_parses where system=$1', system)
                assert row['status'] == 'processed'
                parsed = json.loads(row['parsed'])
                assert bytes(await conn.fetchval('select bytes from document_originals where document_id=$1', row['id'])) == data and parsed['chunks']
        finally:
            async with pool.acquire() as conn:
                await conn.execute('delete from document_parses where system=$1', system)
                await conn.execute('delete from connectors where name=$1', system)
            await pool.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('failure',['empty','malformed','truncated','timeout','outage','configuration','database','missing_model','vision'])
def test_http_answer_failures_are_terminal_safe_and_keep_uploaded_original(monkeypatch,failure):
    from app.main import app
    from app.workflows import chat
    from time import monotonic
    import hashlib
    monkeypatch.setenv('DOCLING_ENABLED','false')
    filename='failure-'+uuid4().hex+'.pdf'
    original=(Path(__file__).parent/'fixtures/manual_exam/controlled/site-register.pdf').read_bytes()+b'\n% '+filename.encode()
    expected_hash=hashlib.sha256(original).hexdigest()
    calls=[]
    class MissingModel(Exception): code=404
    async def topic(*args,**kwargs): return {'scope':'in_scope','intent':'ask','clarify':''}
    class Model:
        async def ainvoke(self,*args,**kwargs):
            calls.append('inference')
            if failure=='timeout': raise TimeoutError('PRIVATE_PROVIDER_CANARY')
            if failure=='outage': raise ConnectionError('PRIVATE_PROVIDER_CANARY')
            if failure=='missing_model': raise MissingModel('PRIVATE_PROVIDER_CANARY')
            return SimpleNamespace(content='{' if failure=='malformed' else '',response_metadata={'finish_reason':'length' if failure=='truncated' else 'stop'})
    def model():
        if failure=='configuration': raise ValueError('PRIVATE_CONFIGURATION_CANARY')
        return Model()
    monkeypatch.setattr(chat,'_triage',topic)
    monkeypatch.setattr(chat,'get_answer_model',model)
    with TestClient(app,base_url='http://127.0.0.1',client=('127.0.0.1',12345)) as client:
        response=client.post('/api/documents/ingest',files={'files':(filename,original,'application/pdf')},params={'extract_assets':'false'})
        assert response.status_code==200
        events=[json.loads(line[5:]) for line in client.get('/api/documents/jobs/'+response.json()['job_id']+'/stream').text.splitlines() if line.startswith('data:')]
        assert events[-1]['status']=='done'
        document=next(d for d in client.get('/api/documents').json() if d['sha256']==expected_hash)
        if failure=='database':
            class Unavailable:
                def acquire(self): raise ConnectionError('PRIVATE_DATABASE_CANARY')
            monkeypatch.setattr(chat,'get_pool',lambda:Unavailable())
        if failure=='vision':
            # No verified visual member remains: the gate must stop before any call.
            config=get_settings().model_copy(update={'chat_visual_models':''})
            monkeypatch.setattr(chat,'get_settings',lambda:config)
        started=monotonic()
        payload={'message':'Which installed serial is listed?','document_id':document['id']}
        if failure=='vision': payload['visual_pages']=[{'document_id':document['id'],'page':1}]
        result=client.post('/api/chat',json=payload)
        assert monotonic()-started<10
        assert result.status_code==200 and 'PRIVATE_' not in result.text
        events=[json.loads(line[5:]) for line in result.text.splitlines() if line.startswith('data:')]
        assert events[0]['step']=='start'
        if failure in ('database','vision'):
            assert events[-1]['step']=='error' and calls==[]
            if failure=='vision': assert events[-1]['error_type']=='visual_model_unavailable'
        else:
            assert events[-1]['step']=='complete' and events[-1]['result']['answer_mode']=='source_excerpts'
            assert len(calls)<=2
        source=client.get(f"/api/documents/{document['id']}/file",params={'sha256':expected_hash})
        assert source.status_code==200 and source.content==original
    async def cleanup():
        conn=await asyncpg.connect(get_settings().database_url)
        try:
            await conn.execute('delete from document_parses where sha256=$1',expected_hash)
            await conn.execute('delete from connectors where name=$1',document['system'])
        finally: await conn.close()
    asyncio.run(cleanup())


def test_same_name_revision_upload_keeps_both_revisions_distinct(monkeypatch):
    """A later upload with the same filename must not replace or outrank the earlier revision."""
    from app.main import app
    from app.workflows.retrieval import document_search
    import hashlib
    monkeypatch.setenv('DOCLING_ENABLED','false')
    filename='revision-'+uuid4().hex+'.pdf'
    folder=Path(__file__).parent/'fixtures/manual_exam/controlled'
    sources={rev:(folder/f'maintenance-rev-{rev}.pdf').read_bytes()+b'\n% '+filename.encode() for rev in 'ab'}
    digests={rev:hashlib.sha256(data).hexdigest() for rev,data in sources.items()}
    with TestClient(app,base_url='http://127.0.0.1',client=('127.0.0.1',12345)) as client:
        for rev in 'ab':  # Revision B arrives later under the same name.
            job=client.post('/api/documents/ingest',files={'files':(filename,sources[rev],'application/pdf')},params={'extract_assets':'false'})
            assert job.status_code==200
            events=[json.loads(line[5:]) for line in client.get('/api/documents/jobs/'+job.json()['job_id']+'/stream').text.splitlines() if line.startswith('data:')]
            assert events[-1]['status']=='done'
        docs={d['sha256']:d for d in client.get('/api/documents').json() if d['filename']==filename}
        assert set(docs)==set(digests.values())
        a,b=(docs[digests[rev]]['id'] for rev in 'ab')
        assert a!=b
        stale=client.get(f'/api/documents/{a}/file',params={'sha256':digests['b']})
        assert stale.status_code==409
        assert client.get(f'/api/documents/{a}/file',params={'sha256':digests['a']}).content==sources['a']
        async def search():
            conn=await asyncpg.connect(get_settings().database_url)
            try:
                both=await document_search(conn,'draft inspection interval',document_ids=[a,b])
                only_a=await document_search(conn,'draft inspection interval',a)
            finally:
                await conn.close()
            return both,only_a
        both,only_a=asyncio.run(search())
        by_doc={r.raw['document_id']:r for r in both}
        assert set(by_doc)=={a,b}
        assert {by_doc[a].raw['source_sha256'],by_doc[b].raw['source_sha256']}==set(digests.values())
        assert '90 days' in by_doc[a].text and '120 days' in by_doc[b].text
        assert only_a and {r.raw['document_id'] for r in only_a}=={a}
    async def cleanup():
        conn=await asyncpg.connect(get_settings().database_url)
        try:
            await conn.execute('delete from document_parses where sha256=any($1::text[])',list(digests.values()))
            await conn.execute('delete from connectors where name=$1',docs[digests['a']]['system'])
        finally: await conn.close()
    asyncio.run(cleanup())


@pytest.mark.parametrize('filename,data,admitted',[
    ('invalid.pdf',b'not a PDF',False),('invalid.png',b'not a PNG',False),
    ('unsupported.txt',b'%PDF-1.7\n',False),('broken.pdf',b'%PDF-1.7\nnot a valid PDF',True),
])
def test_http_invalid_upload_is_rejected_or_retained_for_retry(monkeypatch,filename,data,admitted):
    from app.main import app
    monkeypatch.setenv('DOCLING_ENABLED','false')
    with TestClient(app,base_url='http://127.0.0.1',client=('127.0.0.1',12345)) as client:
        before=client.get('/api/documents/jobs').json()['jobs']
        response=client.post('/api/documents/ingest',files={'files':(filename,data,'application/octet-stream')},params={'extract_assets':'false'})
        if not admitted:
            assert response.status_code==415
            assert client.get('/api/documents/jobs').json()['jobs']==before
        else:
            assert response.status_code==200
            job=response.json()['job_id']
            events=[json.loads(line[5:]) for line in client.get(f'/api/documents/jobs/{job}/stream').text.splitlines() if line.startswith('data:')]
            assert events[-1]['status']=='error' and any(e['step']=='doc_error' for e in events)
            retained=next(j for j in client.get('/api/documents/jobs').json()['jobs'] if j['id']==job)
            assert retained['retryable']
    if admitted:
        async def inspect():
            import base64
            conn=await asyncpg.connect(get_settings().database_url)
            try:
                inputs=json.loads(await conn.fetchval('select inputs from runs where id=$1',job))
                assert base64.b64decode(inputs[0]['data'],validate=True)==data
            finally: await conn.close()
        asyncio.run(inspect())


def test_http_unavailable_upload_worker_returns_503_without_queuing(monkeypatch):
    from app.main import app
    from app.services.document_jobs import RunRegistry
    monkeypatch.setenv('DOCLING_ENABLED','false')
    with TestClient(app,base_url='http://127.0.0.1',client=('127.0.0.1',12345)) as client:
        before=client.get('/api/documents/jobs').json()['jobs']
        monkeypatch.setattr(RunRegistry,'healthy',property(lambda self:False))
        response=client.post('/api/documents/ingest',files={'files':('source.pdf',b'%PDF-1.7\nsource','application/pdf')})
        assert response.status_code==503 and 'worker is unavailable' in response.json()['detail']
        assert client.post('/api/documents/jobs/not-admitted/retry').status_code==503
        assert client.get('/api/documents/jobs').json()['jobs']==before


def test_health_alerts_on_failed_jobs_provider_cooldown_and_quota_pressure(monkeypatch):
    from app.main import app
    from app.services import chat_budget
    monkeypatch.setenv('DOCLING_ENABLED','false')
    model,job='alert-'+uuid4().hex,'alert-'+uuid4().hex
    monkeypatch.setattr(chat_budget,'get_settings',lambda:SimpleNamespace(chat_model=model,chat_fast_model='fast-'+model,gemini_max_rpd=20,gemini_fast_max_rpd=500))
    async def database(sql,*args):
        conn=await asyncpg.connect(get_settings().database_url)
        try: await conn.execute(sql,*args)
        finally: await conn.close()
    with TestClient(app,base_url='http://127.0.0.1',client=('127.0.0.1',12345)) as client:
        assert not any(a.get('model')==model for a in client.get('/api/health').json()['checks']['alerts'].get('items',[]))
        from app.main import settings as running
        assert client.get('/api/health').json()['checks']['api']['turn_limits']=={'max_model_calls':running.chat_max_model_calls,'timeout_seconds':running.chat_timeout_seconds}
        # Unreadable model lists are a visible readiness warning, not a startup failure.
        models=client.get('/api/health').json()['checks']['models']
        assert models['checked'] and not models['ok'] and set(models['unchecked'])=={'nvidia','google_genai'}
        try:
            asyncio.run(database("insert into runs(id,kind,label,status,inputs,finished_at) values($1,'document_ingest','Alert case','error','[]',now())",job))
            asyncio.run(database("""insert into chat_model_attempts(run_id,model,status,reserved_tokens,provider_status,provider)
                select $1,$2,case when n=1 then 'failed' else 'succeeded' end,10,case when n=1 then 429 end,'google_genai' from generate_series(1,16) n""",job,model))
            response=client.get('/api/health')
            assert response.status_code==200
            alerts=response.json()['checks']['alerts']
            assert alerts['ok'] is False
            mine=[a for a in alerts['items'] if a.get('model')==model]
            assert {a['kind'] for a in mine}=={'provider_cooldown','provider_failures','quota_pressure'}
            assert next(a for a in mine if a['kind']=='quota_pressure')=={'kind':'quota_pressure','provider':'google_genai','model':model,'daily_attempts':16,'daily_limit':20}
            assert {'kind':'upload_failed','count':alerts['items'][0]['count'],'latest_job_id':job}==alerts['items'][0]
            async def broken(conn): raise RuntimeError('Controlled alert failure')
            monkeypatch.setattr(chat_budget,'operational_alerts',broken)
            response=client.get('/api/health')
            assert response.status_code==200 and response.json()['checks']['alerts']=={'ok':False,'error_type':'RuntimeError'}
        finally:
            asyncio.run(database('delete from chat_model_attempts where model=$1',model))
            asyncio.run(database('delete from runs where id=$1',job))


@pytest.mark.parametrize('character',['\x00','\x17','\x1b','\x7f'])
def test_generated_claim_rejects_control_characters_without_rewriting_source(character):
    source='Rating '+character+'±2500 V.'
    payload={'answerable':True,'claims':[{'text':source,'support':[{'citation':'p1','quote':source}]}]}
    with pytest.raises(ValueError,match='control character'):
        _validate_claims(payload,{'p1':source})
    assert payload['claims'][0]['text']==source and payload['claims'][0]['support'][0]['quote']==source


def test_generated_claim_keeps_unicode_units_and_normal_whitespace():
    source='Rating ±2500 V.\nTemperature\t−40 °C.'
    payload={'answerable':True,'claims':[{'text':source,'support':[{'citation':'p1','quote':source}]}]}
    answer,claims=_validate_claims(payload,{'p1':source})
    assert claims[0]['text']==source and answer.startswith(source)


@pytest.mark.parametrize('covered',[True,False])
def test_source_check_cannot_mark_an_empty_answer_as_covering_required_facts(monkeypatch,covered):
    from app.workflows import chat
    from app.services.evidence import evidence_spans
    passages={'p1':'Disconnect the main supply before servicing.'}
    span=next(iter(evidence_spans(passages)))
    monkeypatch.setattr(chat,'get_fast_chat_model',lambda:object())
    async def check(requests,reserved=None):
        assert len(requests)==1
        assert json.loads(requests[0][1][-1].content)['claims']==[]
        return [{'requirements':[{'fact':'Disconnect the main supply before servicing.','evidence':[span],'covered':covered}]}]
    monkeypatch.setattr(chat,'_run_source_requests',check)
    issues=asyncio.run(chat._check_claim_support([],passages,'What must happen before servicing?'))
    assert issues and 'Missing required fact' in issues[0]['error']


def test_native_control_glyphs_are_retained_and_warned_without_local_ocr(monkeypatch):
    from app.services import documents
    import pypdfium2
    source='Rating \x17±2500 V.'
    class Page:
        def get_objects(self,**kwargs): return []
        def get_textpage(self): return self
        def get_text_range(self): return source
        def close(self): pass
    class Pdf:
        def __len__(self): return 1
        def __getitem__(self,index): return Page()
        def close(self): pass
    monkeypatch.setattr(pypdfium2,'PdfDocument',lambda data:Pdf())
    monkeypatch.setenv('DOCLING_ENABLED','false')
    parsed=asyncio.run(documents.parse_pdf(b'%PDF-test','source.pdf'))
    assert parsed.chunks[0].text==source and parsed.raw['text_quality_pages']==[1]
    assert any('control' in warning for warning in parsed.raw['parse_warnings'])


def test_native_only_image_failure_explains_remote_or_visual_recovery_and_keeps_original(monkeypatch):
    from app.main import app
    from io import BytesIO
    from PIL import Image
    import hashlib
    monkeypatch.setenv('DOCLING_ENABLED','false')
    buffer=BytesIO()
    Image.new('RGB',(2,2),'white').save(buffer,format='PNG')
    data=buffer.getvalue()
    digest=hashlib.sha256(data).hexdigest()
    with TestClient(app,base_url='http://127.0.0.1',client=('127.0.0.1',12345)) as client:
        response=client.post('/api/documents/ingest',files={'files':('image-'+uuid4().hex+'.png',data,'image/png')},params={'extract_assets':'false'})
        assert response.status_code==200
        events=[json.loads(line[5:]) for line in client.get('/api/documents/jobs/'+response.json()['job_id']+'/stream').text.splitlines() if line.startswith('data:')]
        errors=' '.join(event.get('message','') for event in events if event['step']=='doc_error')
        assert events[-1]['status']=='error' and 'original-page' in errors and 'remote OCR' in errors
        assert 'enable Docling' not in errors
        document=next(doc for doc in client.get('/api/documents').json() if doc['sha256']==digest)
        original=client.get(f"/api/documents/{document['id']}/file",params={'sha256':digest})
        assert original.status_code==200 and original.content==data and original.headers['content-type']=='image/png'
    async def cleanup():
        conn=await asyncpg.connect(get_settings().database_url)
        try:
            await conn.execute('delete from document_parses where sha256=$1',digest)
            await conn.execute('delete from connectors where name=$1',document['system'])
        finally: await conn.close()
    asyncio.run(cleanup())


def test_evidence_version_changes_with_structure_but_source_identity_stays():
    parsed = ParsedDocument('arbitrary.pdf', 'b'*64, 'test', 2, '', '', [], chunks=[DocChunk(0, 'Pressure limit is 12 bar.', 2, 'Limits')])
    first = index_version(parsed)
    parsed.raw['index_version'] = first
    metadata = chunk_metadata(parsed, parsed.chunks[0])
    assert metadata['source_sha256'] == 'b'*64
    assert metadata['text_sha256'] == text_hash(parsed.chunks[0].text)
    parsed.chunks[0].section = 'Model B limits'
    assert index_version(parsed) != first
    assert normalized_quote('12 bar') != normalized_quote('17 bar')
    assert parsed_from_dict(parsed_to_dict(parsed)) == parsed


def test_heading_and_warning_keep_their_physical_pages():
    def item(text, page, label):
        return SimpleNamespace(text=text, label=label, prov=[SimpleNamespace(page_no=page)])
    chunks, _ = _extract_chunks_and_outline(SimpleNamespace(texts=[item('Recovery', 1, 'section_header'), item('Disconnect power first.', 1, 'text'), item('Reconnect after step 3.', 2, 'text')]))
    assert [(c.page, c.text) for c in chunks] == [(1, 'Recovery\nDisconnect power first.'), (2, 'Reconnect after step 3.')]
    assert chunks[0].provenance[0]['page_no'] == 1


def test_claim_support_is_local_and_rejects_unsupported_inline_citations():
    a, b = 'PDF:3:p1:c0', 'PDF:3:p2:c1'
    claim = {'answerable': True, 'claims': [{'text': 'Inspect every 12 days.', 'support': [{'citation': a, 'quote': 'Inspect every 12 days.'}]}]}
    answer, claims = _validate_claims(claim, {a: 'Inspect every 12 days.', b: 'Disconnect power before service.'})
    assert answer.endswith(f'[{a}]') and claims[0]['support'][0]['quote'] == 'Inspect every 12 days.'
    claim['claims'][0]['support'][0]['citation'] = b
    with pytest.raises(ValueError, match='source validation'): _validate_claims(claim, {a: 'Inspect every 12 days.', b: 'Disconnect power before service.'})
    claim['claims'][0]['support'][0]['citation'] = a
    claim['claims'][0]['text'] += f' [{b}]'
    with pytest.raises(ValueError, match='unsupported'): _validate_claims(claim, {a: 'Inspect every 12 days.', b: 'Disconnect power before service.'})


@pytest.mark.parametrize('payload', [
    {'answerable': True, 'claims': []},
    {'answerable': True, 'claims': [{'text': 'A guess', 'support': []}]},
    {'answerable': False, 'claims': [{'text': 'A guess', 'support': [{'citation': 'x', 'quote': 'Arbitrary text.'}]}]},
])
def test_unquoted_claims_and_disguised_abstentions_fail(payload):
    with pytest.raises(ValueError): _validate_claims(payload, {'x': 'Arbitrary text.'})


def test_component_metrics_count_missing_positions_and_do_not_reward_duplicates():
    metrics = retrieval_metrics(['a', 'a', 'irrelevant', 'b'], {'a': 3, 'b': 1, 'c': 1}, 4)
    assert metrics['recall_at_k'] == 2/3
    assert metrics['precision_at_k'] == 0.5
    assert metrics['reciprocal_rank'] == 1
    assert 0 < metrics['ndcg_at_k'] < 1
    assert metrics['returned_count'] == 3
    absent = retrieval_metrics([], {}, 3)
    assert absent['recall_at_k'] is None and absent['ndcg_at_k'] is None
    assert absent['precision_at_k'] == 0 and absent['reciprocal_rank'] == 0


def test_labels_require_the_right_source_version_page_and_complete_support_set():
    labels = [{'id': 'condition', 'source_sha256': 'a'*64, 'page': 3, 'text': 'Disconnect power'},
              {'id': 'step', 'source_sha256': 'a'*64, 'page': 4, 'text': 'Press recovery'}]
    passages = [{'citation': 'p3', 'source_sha256': 'a'*64, 'page': 3, 'text': 'Disconnect power before opening.'},
                {'citation': 'wrong-page', 'source_sha256': 'a'*64, 'page': 2, 'text': 'Press recovery'},
                {'citation': 'wrong-version', 'source_sha256': 'b'*64, 'page': 4, 'text': 'Press recovery'}]
    mapping = map_labels(labels, passages)
    assert mapping == {'condition': ['p3'], 'step': []}
    assert label_coverage(mapping, ['p3'], [['condition', 'step']])['complete_support'] is False
    assert label_coverage(mapping, ['p3'], [['condition']])['complete_support'] is True


def test_component_labels_cannot_silently_use_unknown_support_or_missing_hash():
    case = {'id': 'case', 'question': 'What is required?', 'expected': 'answer', 'evidence_labels': [
        {'id': 'fact', 'source_sha256': 'a'*64, 'page': 1, 'text': 'Disconnect power'}], 'support_sets': [['fact']]}
    assert load_component_cases(json.dumps([case])) == [case]
    with pytest.raises(ValueError): load_component_cases(json.dumps([{**case, 'support_sets': [['missing']]}]))
    case['evidence_labels'][0]['source_sha256'] = 'unknown'
    with pytest.raises(ValueError): load_component_cases(json.dumps([case]))


def test_gateway_needs_a_secret_and_remote_local_requests_cannot_spoof_loopback(monkeypatch):
    with pytest.raises(ValidationError): Settings(DATABASE_URL='postgresql://local', ATLAS_ACCESS_MODE='gateway', ATLAS_GATEWAY_TOKEN='', _env_file=None)
    from app import main
    monkeypatch.setattr(main, 'settings', SimpleNamespace(access_mode='local'))
    client = TestClient(main.app, client=('198.51.100.9', 1234))
    assert client.get('/', headers={'X-Forwarded-For': '127.0.0.1'}).status_code == 403
    monkeypatch.setattr(main, 'settings', SimpleNamespace(access_mode='gateway', gateway_token=SecretStr('x'*40)))
    assert client.get('/').status_code == 403
    assert client.get('/', headers={'X-Atlas-Gateway-Token': 'wrong'}).status_code == 403
    assert client.get('/', headers={'X-Atlas-Gateway-Token': 'x'*40}).status_code == 200


def test_hosted_deployment_keeps_login_token_and_env_files_server_side():
    import re
    root = Path(__file__).resolve().parents[2]
    caddy = (root/'deploy/Caddyfile').read_text()
    compose = (root/'deploy/docker-compose.yml').read_text()
    # Caddy requires its login for every path and replaces any client-supplied gateway token.
    assert caddy.index('basic_auth') < caddy.index('handle /api/*') < caddy.index('header_up X-Atlas-Gateway-Token {$ATLAS_GATEWAY_TOKEN}')
    # Only Caddy publishes ports; the backend is reachable on the internal network alone.
    backend = compose.split('\n  caddy:')[0]
    assert 'ports:' not in backend and 'ATLAS_ACCESS_MODE=gateway' in backend
    # Neither image build context can copy local env files, and the browser bundle reads only its API URL.
    ignored = (root/'.dockerignore').read_text().split()
    assert {'**/.env', '**/.env.*'} <= set(ignored)
    browser_vars = {m for p in (root/'frontend/src').rglob('*.ts*') for m in re.findall(r'VITE_[A-Z0-9_]+', p.read_text(encoding='utf-8'))}
    assert browser_vars == {'VITE_API_URL'}


def test_hosted_server_path_ingestion_is_disabled(monkeypatch):
    from fastapi import HTTPException
    from app import config
    from app.api.routes import documents_ingest_path, IngestPathRequest
    monkeypatch.setattr(config, 'get_settings', lambda: SimpleNamespace(access_mode='gateway'))
    with pytest.raises(HTTPException) as error: asyncio.run(documents_ingest_path(IngestPathRequest(path='.')))
    assert error.value.status_code == 403


def test_durable_job_restart_cancellation_and_single_worker(monkeypatch):
    from app.services import document_ingest
    from app.services.document_jobs import RunRegistry
    async def scenario():
        pool = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=5, timeout=5)
        first, recovered, competing = RunRegistry(), RunRegistry(), RunRegistry()
        seen = asyncio.Event()
        calls = []
        async def ingest(items, **options):
            calls.append(items)
            yield {'step': 'saved', 'message': 'Custody retained'}
            seen.set()
            if len(calls) == 1:
                await asyncio.Event().wait()
            yield {'step': 'done', 'message': 'Finished'}
        monkeypatch.setattr(document_ingest, 'ingest_documents_events', ingest)
        jid = None
        try:
            await first.initialize(pool)
            with pytest.raises(RuntimeError, match='Another'): await competing.initialize(pool)
            job = await first.start('document_ingest', 'Test document', [('test', 'test.pdf', b'original bytes')])
            jid = job['job_id']
            await asyncio.wait_for(seen.wait(), 5)
            # A second upload while one runs is queued, not refused (U04).
            queued = await first.start('document_ingest', 'Concurrent', [('test', 'other.pdf', b'other')])
            assert queued['status'] == 'queued' and (await first.get(queued['job_id']))['status'] == 'queued'
            await first.close()
            await recovered.initialize(pool)
            events = await asyncio.wait_for(_events(recovered.stream(jid)), 8)
            assert events[-1]['status'] == 'done'
            assert any(e['step'] == 'recovered' for e in events)
            assert (await asyncio.wait_for(_events(recovered.stream(queued['job_id'])), 8))[-1]['status'] == 'done'
            assert calls == [[('test', 'test.pdf', b'original bytes')]]*2 + [[('test', 'other.pdf', b'other')]]
            async with pool.acquire() as conn:
                assert await conn.fetchval('select inputs is null from runs where id=$1', jid)
            seen.clear()
            async def blocked(items, **options):
                yield {'step': 'saved', 'message': 'Saved'}
                seen.set()
                await asyncio.Event().wait()
            monkeypatch.setattr(document_ingest, 'ingest_documents_events', blocked)
            cancelled = await recovered.start('document_ingest', 'Cancelled', [('test', 'cancel.pdf', b'cancel')])
            await asyncio.wait_for(seen.wait(), 5)
            assert await recovered.cancel(cancelled['job_id'])
            assert (await recovered.get(cancelled['job_id']))['status'] == 'cancelled'
            events = await _events(recovered.stream(cancelled['job_id']))
            assert events[-1]['status'] == 'cancelled'
        finally:
            await recovered.close()
            if first._owner: await first.close()
            async with pool.acquire() as conn:
                await conn.execute("delete from runs where label in ('Test document','Concurrent','Cancelled')")
            await pool.close()
    asyncio.run(scenario())


async def _events(stream):
    return [event async for event in stream]


def test_graph_publication_failure_preserves_previous_projection_and_saved_source(monkeypatch):
    from contextlib import asynccontextmanager
    from app.services import pipeline
    from app.workflows import retrieval
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        transaction = conn.transaction()
        await transaction.start()
        uid, system = 'ua-'+uuid4().hex, '__publish_'+uuid4().hex
        class Pool:
            @asynccontextmanager
            async def acquire(self):
                yield conn
        async def failed_bundle(*args):
            raise RuntimeError('Injected publication failure')
        monkeypatch.setattr(pipeline, 'get_pool', lambda: Pool())
        monkeypatch.setattr(retrieval, 'materialize_okf_bundles', failed_bundle)
        try:
            await conn.execute("insert into unified_assets(unified_id,asset_name) values($1,'Previous asset')", uid)
            before = await conn.fetch('select unified_id,asset_name from unified_assets order by unified_id')
            events = [event async for event in pipeline.ingest_records({system: [{'record_id': 'one', 'serial_number': 'SN-123456', 'description': 'Installed test unit'}]})]
            assert events[-1]['step'] == 'error'
            assert 'previous graph retained' in events[-1]['message']
            assert await conn.fetch('select unified_id,asset_name from unified_assets order by unified_id') == before
            assert await conn.fetchval('select count(*) from source_records where system=$1', system) == 1
        finally:
            await transaction.rollback()
            await conn.close()
    asyncio.run(scenario())


def test_derived_context_never_masquerades_as_source_text():
    from app.workflows.chat import _sources_block
    from app.workflows.retrieval import RetrievedRecord
    source = RetrievedRecord(citation='real:1', system='register', text='Source fact', raw={'retrieval_context': 'Generated search terms'})
    derived = RetrievedRecord(citation='okf:1', system='OKF', text='Derived summary', raw={'derived': True})
    block = _sources_block([source, derived], None)
    data = json.loads(block)
    assert data['sources'][0]['citation'] == 'real:1'
    assert 'source_text' not in data['sources'][0]
    assert data['sources'][1]['citation'] is None and 'source_text' not in data['sources'][1]
    assert data['sources'][1]['retrieval_context_not_quotable'] == 'Derived summary'


def test_browser_cannot_start_work_from_an_untrusted_origin(monkeypatch):
    from app import main
    monkeypatch.setattr(main, 'settings', SimpleNamespace(access_mode='local', allowed_origins=['http://localhost:5173']))
    client = TestClient(main.app, client=('127.0.0.1', 4321))
    assert client.post('/api/documents/ingest', headers={'Origin': 'https://attacker.example'}).status_code == 403
    # A trusted origin reaches request validation; this is not an authentication bypass.
    assert client.post('/api/documents/ingest', headers={'Origin': 'http://localhost:5173'}).status_code == 422


def test_span_catalogue_preserves_exact_offsets_values_and_source_identity():
    from app.services.evidence import evidence_spans
    source = 'Header | Pressure: 12 bar\nWarning: isolate power before opening. ' + 'A long source sentence. '*25
    passages = {'PDF:1:p2:c0': source, 'PDF:1:p3:c1': source}
    spans = evidence_spans(passages)
    assert spans
    assert {s['citation'] for s in spans.values()} == set(passages)
    for span in spans.values():
        original = passages[span['citation']]
        assert span['quote'] == original[span['start']:span['end']]
        assert 1 <= len(span['quote']) <= 160
        assert span['text_sha256'] == text_hash(original)
    changed = evidence_spans({'PDF:1:p2:c0': source.replace('12 bar', '14 bar')})
    assert not set(changed).intersection(spans)


@pytest.mark.parametrize('source', [
    '0', 'SN-0001', 'V', '  \r\n  ',
    'A' * 149 + ' Modified: 30/10/2026',
    'Temperature condition ' * 8 + 'TMAX in',
])
def test_span_catalogue_keeps_short_values_and_trailing_qualifiers(source):
    from app.services.evidence import evidence_spans
    spans = evidence_spans({'PDF:1:p1:c0': source})
    covered = set()
    for span in spans.values():
        assert 1 <= len(span['quote']) <= 160
        assert span['quote'] == source[span['start']:span['end']]
        covered.update(range(span['start'], span['end']))
    assert all(i in covered for i, character in enumerate(source) if not character.isspace())


def test_span_catalogue_does_not_glue_a_condition_tail_onto_the_next_sentence():
    # Regression (14 Nov live run): a wrapped prerequisite's tail opened the next prohibition's span, and the answer dropped it.
    from app.services.evidence import evidence_spans
    source = ('Read the steps below before servicing the unit.\r\nWARNING: To avoid damage, start the service only when the unit is '
              'fed from the\r\nisolated mains supply.\r\nDo not start the service while the unit runs on its spare cell, a portable '
              'generator or any\r\nother source.\r\n2. Open the cover.')
    quotes = [s['quote'] for s in evidence_spans({'p': source}).values()]
    assert any(q.endswith('isolated mains supply.') for q in quotes)
    assert any(q.startswith('Do not start the service') for q in quotes)
    assert not any(q.endswith('2.') for q in quotes)


def test_short_source_value_resolves_through_the_answer_contract():
    from app.services.evidence import evidence_spans
    from app.workflows.chat import _ReferencedAnswer, _resolve_answer_references
    citation = 'PDF:1:p1:c0'
    passages = {citation: 'SN-0001'}
    spans = evidence_spans(passages)
    references = _ReferencedAnswer.model_validate({'answerable': True, 'claims': [
        {'text': 'The recorded identifier is SN-0001.', 'evidence': list(spans)}]})
    answer, claims = _resolve_answer_references(references, spans, passages, {})
    assert 'SN-0001' in answer
    assert claims[0]['support'][0]['quote'] == 'SN-0001'
    assert claims[0]['support'][0]['start'] == 0
    assert claims[0]['support'][0]['end'] == 7


def test_blank_support_cannot_match_every_passage():
    from app.workflows.chat import _EvidenceValidationError, _validate_claims
    with pytest.raises(_EvidenceValidationError):
        _validate_claims({'answerable': True, 'claims': [
            {'text': 'The recorded identifier is SN-0001.',
             'support': [{'citation': 'p1', 'quote': ' \t\r\n '}]}]}, {'p1': 'SN-0001'})


def test_graph_fingerprint_detects_unpublished_source_changes():
    from app.services.persistence import graph_is_current, source_fingerprint
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        tx = conn.transaction(); await tx.start()
        try:
            system = '__snapshot_'+uuid4().hex
            await conn.execute("insert into source_records(system,record_id,raw_json) values($1,$2,'{\"value\":1}')", system, system+':1')
            rows = await conn.fetch('select record_id,raw_json from source_records')
            await conn.execute('insert into graph_publication(id,source_sha256) values(1,$1) on conflict(id) do update set source_sha256=excluded.source_sha256', source_fingerprint(rows))
            assert await graph_is_current(conn)
            await conn.execute("update source_records set raw_json='{\"value\":2}' where system=$1",system)
            assert not await graph_is_current(conn)
        finally:
            await tx.rollback(); await conn.close()
    asyncio.run(scenario())


def test_topic_guard_still_precedes_stale_graph_guard(monkeypatch):
    from app.workflows import chat
    async def off_topic(*args,**kwargs): return {'scope':'off_topic','intent':'ask','clarify':''}
    monkeypatch.setattr(chat,'_triage',off_topic)
    result=asyncio.run(chat.build_chat_graph().ainvoke({'conn':object(),'message':'An unrelated task','graph_current':False}))['result']
    assert result['intent']=='off_topic'


def test_unavailable_upload_worker_cannot_accept_a_job_that_will_never_run():
    from app.services.document_jobs import RunRegistry, JobUnavailable
    with pytest.raises(JobUnavailable):
        asyncio.run(RunRegistry().start('document_ingest','Not admitted',[('test','test.pdf',b'bytes')]))


def test_eight_document_batch_is_admitted_without_loading_a_parser(monkeypatch):
    from io import BytesIO
    from fastapi import UploadFile, HTTPException
    from app.api import routes
    class Registry:
        async def running(self): return None
        async def start(self, kind, label, items, **options):
            assert len(items) == 8 and all(item[2] == b'%PDF-1.7 test' for item in items)
            return {'job_id': 'queued-batch', 'status': 'queued'}
    monkeypatch.setattr(routes, 'job_registry', Registry())
    def files(n): return [UploadFile(BytesIO(b'%PDF-1.7 test'), filename=f'manual-{i}.pdf') for i in range(n)]
    assert asyncio.run(routes.documents_ingest(files(8), False))['status'] == 'queued'
    with pytest.raises(HTTPException) as error:
        asyncio.run(routes.documents_ingest(files(9), False))
    assert error.value.status_code == 400


def test_failed_upload_retry_retains_old_job_and_replays_saved_inputs(monkeypatch):
    from app.services import document_ingest
    from app.services.document_jobs import RunRegistry, JobBusy
    async def scenario():
        pool = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=5, timeout=5)
        registry, ids, calls = RunRegistry(), [], []
        async def ingest(items, **options):
            calls.append((items, options))
            yield {'step': 'doc_error' if len(calls) == 1 else 'done', 'message': 'Controlled failure' if len(calls) == 1 else 'Finished'}
        monkeypatch.setattr(document_ingest, 'ingest_documents_events', ingest)
        try:
            await registry.initialize(pool)
            first = await registry.start('document_ingest', 'Retry test', [('test', 'source.pdf', b'original bytes')])
            ids.append(first['job_id'])
            assert (await _events(registry.stream(ids[0])))[-1]['status'] == 'error'
            second = await registry.retry(ids[0])
            ids.append(second['job_id'])
            assert ids[0] != ids[1]
            assert (await _events(registry.stream(ids[1])))[-1]['status'] == 'done'
            # The retry replays the same input and options; only its run ID (for stage cursors) is new.
            assert [(items, {k: v for k, v in options.items() if k != 'run_id'}) for items, options in calls[:1]] == \
                   [(items, {k: v for k, v in options.items() if k != 'run_id'}) for items, options in calls[1:]]
            assert [options['run_id'] for _, options in calls] == ids
            assert (await registry.get(ids[0]))['status'] == 'error'
            with pytest.raises(JobBusy): await registry.retry(ids[1])
            assert await registry.retry('missing-job') is None
            async with pool.acquire() as conn:
                assert await conn.fetchval('select inputs is not null from runs where id=$1', ids[0])
                assert await conn.fetchval('select inputs is null from runs where id=$1', ids[1])
        finally:
            await registry.close()
            async with pool.acquire() as conn: await conn.execute('delete from runs where id=any($1::text[])', ids)
            await pool.close()
    asyncio.run(scenario())




def test_overview_contract_reserves_separate_evidence_for_topic_groups(monkeypatch):
    from app.workflows import chat
    async def checked(*args,**kwargs): return []
    monkeypatch.setattr(chat,'_check_claim_support',checked)
    async def grounded(references,*args,**kwargs): return references
    monkeypatch.setattr(chat,'_ground_overview_points',grounded)
    class Model:
        async def ainvoke(self,messages,**kwargs):
            schema=kwargs['response_format']['json_schema']['schema']
            assert set(schema['required']) == {'answerable','purpose','requirements','topics'}
            span=schema['$defs']['_OverviewClaim']['properties']['evidence']['items']['enum'][0]
            return SimpleNamespace(content=json.dumps({'answerable':True,'purpose':{'text':'A calibration manual.','evidence':[span]},'requirements':None,'topics':[{'text':'Covers calibration checks.','evidence':[span]}]}))
    monkeypatch.setattr(chat,'get_answer_model',lambda:Model())
    monkeypatch.setattr(chat,'get_fast_chat_model',lambda:Model())
    monkeypatch.setattr(chat,'emit',lambda *args,**kwargs:None)
    answer=asyncio.run(chat._stream_grounded_answer('','Explain this',{'PDF:1:p1:c0':'Manual describes calibration checks.'},overview=True))
    assert 'A calibration manual.' in answer and 'Covers calibration checks.' in answer


def test_connector_removal_cannot_report_success_after_publication_failure(monkeypatch):
    from fastapi import HTTPException
    from app.api import routes
    async def failure(*args): yield {'step':'error','message':'Publication failed'}
    monkeypatch.setattr(routes.connectors,'delete_connector',failure)
    with pytest.raises(HTTPException) as error: asyncio.run(routes.remove_connector(1))
    assert error.value.status_code == 503


def test_document_hard_delete_removes_only_that_version_then_its_source(monkeypatch):
    from app import db
    from app.services import connectors
    async def republish(systems): yield {'step':'complete'}
    monkeypatch.setattr(connectors.pipeline,'ingest_records',republish)
    async def scenario():
        pool=await db.init_pool();system=f'delete-{uuid4().hex[:8]}';a,b=uuid4().hex*2,uuid4().hex*2
        try:
            async with pool.acquire() as conn:
                await conn.execute("insert into connectors(name,kind) values($1,'document')",system)
                ids=[await conn.fetchval("insert into document_parses(system,filename,sha256,parsed) values($1,'m.pdf',$2,'{}') returning id",system,s) for s in (a,b)]
                await conn.execute("insert into document_chunks(document_id,chunk_index,text) values($1,0,'x')",ids[0])
                await conn.executemany("insert into source_records(system,record_id,raw_json) values($1,$2,'{}')",[(system,f'{system}:m.pdf#{s[:16]}#p1#c0#0') for s in (a,b)])
            assert [e['step'] async for e in connectors.delete_document(ids[0])][-1]=='complete'
            async with pool.acquire() as conn:
                assert await conn.fetchval("select count(*) from document_chunks where document_id=$1",ids[0])==0
                assert [r['record_id'] for r in await conn.fetch("select record_id from source_records where system=$1",system)]==[f'{system}:m.pdf#{b[:16]}#p1#c0#0']
                assert await conn.fetchval("select count(*) from connectors where name=$1",system)==1
            [e async for e in connectors.delete_document(ids[1])]
            async with pool.acquire() as conn:
                assert await conn.fetchval("select count(*) from source_records where system=$1",system)==0
                assert await conn.fetchval("select count(*) from connectors where name=$1",system)==0
            assert [e['message'] async for e in connectors.delete_document(ids[1])]==['Document not found']
        finally:
            async with pool.acquire() as conn:
                await conn.execute("delete from source_records where system=$1",system)
                await conn.execute("delete from document_parses where system=$1",system)
                await conn.execute("delete from connectors where name=$1",system)
            await db.close_pool()
    asyncio.run(scenario())


def test_an_asset_hint_by_tag_resolves_through_its_source_records():
    """Tags are weak identifiers and never stored in asset_identifiers; "PV-201" must still find the asset."""
    from app import db
    from app.workflows.resolve_mention import resolve_mention
    async def scenario():
        pool = await db.init_pool(); system = f'tags-{uuid4().hex[:8]}'; uid = f'ua-{uuid4().hex[:12]}'
        tag = f'PV-{uuid4().hex[:6]}'
        try:
            async with pool.acquire() as conn:
                await conn.execute("insert into unified_assets(unified_id,asset_name) values($1,'Air receiver')", uid)
                rec = await conn.fetchval("insert into source_records(system,record_id,raw_json) values($1,$2,$3::jsonb) returning id",
                                          system, f'{system}:R1', json.dumps({'record_id': 'R1', 'asset_tag': tag, 'status': 'open'}))
                await conn.execute("insert into asset_source_records(unified_id,source_record_id,confidence,method) values($1,$2,1,'anchor')", uid, rec)
                await conn.executemany("insert into discovered_fields(system,field_name,detected_concept,role) values($1,$2,$3,$4)",
                                       [(system, 'asset_tag', 'asset_tag', 'probable_anchor'), (system, 'status', 'alphanumeric_id', 'descriptive')])
                found = await resolve_mention(conn, tag.lower())
                assert found.resolved and found.asset.unified_id == uid and found.matches[0].matched_on.startswith('asset_tag=')
                assert not (await resolve_mention(conn, 'open')).resolved  # Descriptive fields are not identifiers.
        finally:
            async with pool.acquire() as conn:
                await conn.execute("delete from discovered_fields where system=$1", system)
                await conn.execute("delete from source_records where system=$1", system)
                await conn.execute("delete from unified_assets where unified_id=$1", uid)
            await db.close_pool()
    asyncio.run(scenario())


def test_repeatedly_interrupted_job_is_terminal_instead_of_a_restart_loop():
    from app.services.document_jobs import RunRegistry, RUN_SQL
    async def scenario():
        pool=await asyncpg.create_pool(get_settings().database_url,min_size=1,max_size=5,timeout=5)
        registry=RunRegistry();jid=uuid4().hex
        try:
            async with pool.acquire() as conn:
                await conn.execute(RUN_SQL)
                await conn.execute("insert into runs(id,kind,label,status,inputs,attempts) values($1,'document_ingest','Restart limit','running','[]',3)",jid)
            await registry.initialize(pool)
            assert (await registry.get(jid))['status']=='error'
            events=await _events(registry.stream(jid))
            assert any('limit reached' in event.get('message','') for event in events)
            async with pool.acquire() as conn:
                assert await conn.fetchval('select inputs is not null from runs where id=$1',jid)
        finally:
            await registry.close()
            async with pool.acquire() as conn: await conn.execute('delete from runs where id=$1',jid)
            await pool.close()
    asyncio.run(scenario())


def test_review_failure_retains_decision_and_blocks_old_projection(monkeypatch):
    from contextlib import asynccontextmanager
    from fastapi import HTTPException
    from app.api import routes
    from app.services.persistence import source_fingerprint, graph_is_current
    async def scenario():
        conn=await asyncpg.connect(get_settings().database_url,timeout=5)
        tx=conn.transaction();await tx.start()
        name='__review_'+uuid4().hex
        class Pool:
            @asynccontextmanager
            async def acquire(self): yield conn
        async def failed(*args): yield {'step':'error','message':'Injected publication failure'}
        monkeypatch.setattr(routes,'get_pool',lambda:Pool())
        monkeypatch.setattr(routes.pipeline,'ingest_records',failed)
        try:
            ids=[name+':a',name+':b']
            for rid in ids: await conn.execute("insert into source_records(system,record_id,raw_json) values($1,$2,'{}')",name,rid)
            rows=await conn.fetch('select record_id,raw_json from source_records')
            await conn.execute('insert into graph_publication(id,source_sha256) values(1,$1) on conflict(id) do update set source_sha256=excluded.source_sha256',source_fingerprint(rows))
            item=await conn.fetchval("insert into review_queue(kind,payload,reason) values('manual',$1::jsonb,'test') returning id",json.dumps({'records':ids}))
            with pytest.raises(HTTPException) as error: await routes.resolve_review(item,routes.ReviewAction(action='merge'))
            assert error.value.status_code==503
            assert await conn.fetchval('select count(*) from manual_decisions where record_a=$1 and record_b=$2',*sorted(ids))==1
            assert not await graph_is_current(conn)
        finally: await tx.rollback();await conn.close()
    asyncio.run(scenario())


def test_claim_checker_requires_every_index_and_reports_unsupported_facts(monkeypatch):
    from app.workflows import chat
    class Model:
        async def ainvoke(self,messages,**kwargs):
            assert kwargs['response_format']['json_schema']['name']=='ClaimSupport'
            return SimpleNamespace(content=json.dumps({'verdicts':[{'index':0,'supported':False,'reason':'A row number is not a total.'}]}))
    monkeypatch.setattr(chat,'get_fast_chat_model',lambda:Model())
    monkeypatch.setattr(chat,'emit',lambda *args,**kwargs:None)
    claim={'text':'There are nine rows.','support':[{'citation':'p1','quote':'9 | Reproducible code'}]}
    issues=asyncio.run(chat._check_claim_support([claim],{'p1':'9 | Reproducible code'}))
    assert issues[0]['claim']==0
    with pytest.raises(ValueError,match='omitted or duplicated'):
        asyncio.run(chat._check_claim_support([claim,claim],{'p1':'9 | Reproducible code'}))


def test_support_check_failure_cannot_emit_a_model_answer(monkeypatch):
    from app.workflows import chat
    class Model:
        async def ainvoke(self,messages,**kwargs):
            span=kwargs['response_format']['json_schema']['schema']['$defs']['_ClaimReferences']['properties']['evidence']['items']['enum'][0]
            return SimpleNamespace(content=json.dumps({'answerable':True,'claims':[{'text':'Unsupported conclusion.','evidence':[span]}]}))
    async def rejected(*args): return [{'claim':0,'error':'Unsupported conclusion.'}]
    events=[]
    monkeypatch.setattr(chat,'get_answer_model',lambda:Model())
    monkeypatch.setattr(chat,'_check_claim_support',rejected)
    monkeypatch.setattr(chat,'emit',lambda step,*args,**kwargs:events.append(step))
    assert asyncio.run(chat._stream_grounded_answer('','Question',{'p1':'A source passage with a different fact.'}))==''
    assert 'token' not in events


def test_asset_payload_fields_cannot_override_retrieval_or_citation_metadata():
    from app.workflows.retrieval import hybrid_search
    class Conn:
        async def fetch(self,query,*args):
            return [{'record_id':'source:1','system':'source','semantic_text':'Pressure is 12 bar.','raw_json':json.dumps({'id':'forged','derived':True,'parse_warnings':None}), 'unified_id':None}] if 'ts_rank(' in query else []
    records=asyncio.run(hybrid_search(Conn(),'pressure'))
    assert records[0].citation=='source:1'
    assert records[0].raw['source_record']['id']=='forged'
    assert 'derived' not in records[0].raw and 'id' not in records[0].raw and 'parse_warnings' not in records[0].raw
