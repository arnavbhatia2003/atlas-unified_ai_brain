import json
from types import SimpleNamespace

import pytest

from evaluate import grade, load_cases, request_for_case
from manage import run


def test_citation_digits_cannot_supply_missing_answer_values():
    case = {"expected":"answer","phrase_groups":[["4"],["30"],["35"]]}
    citation = "PDF:4:p30:c35"
    result = {"answer_mode":"llm","answer":f"The table has minimum and maximum values [{citation}]","citations":[citation]}
    assert not grade(case,result)["checks"]["expected_phrases"]
    result["answer"] = f"The values are 4, 30 and 35 [{citation}]"
    assert grade(case,result)["checks"]["expected_phrases"]


@pytest.mark.parametrize('value,label,expected', [
    ('24 V', '4', False), ('-4 V', '4', False), ('4.5 V', '4', False),
    ('0.4 V', '4', False), ('2,500 V', '500', False), ('12 MB', '2 MB', False),
    ('4 V', '4', True), ('2MB', '2', True), ('−0.2 V', '−0.2', True),
    ('±2500 V', '2500', True), ('4e2 V', '4', False),
])
def test_numeric_phrase_labels_cannot_match_parts_of_other_values(value, label, expected):
    citation = 'PDF:1:p1:c0'
    result = {'answer_mode':'llm', 'answer':f'The value is {value}. [{citation}]', 'citations':[citation]}
    assert grade({'expected':'answer', 'phrase_groups':[[label]]}, result)['checks']['expected_phrases'] is expected


def test_evaluator_uses_structured_answerability_before_legacy_wording():
    citation = 'PDF:1:p1:c0'
    answer = {'answer_mode':'llm', 'answerable':True, 'citations':[citation],
              'answer':f'The range is 4 to 30 V [{citation}]. The retrieved sources do not establish the installed voltage.'}
    assert grade({'expected':'answer'}, answer)['automatic_checks_pass']
    abstention = {'answer_mode':'llm', 'answerable':False, 'answer':'The manual leaves this unspecified.'}
    assert grade({'expected':'abstain'}, abstention)['automatic_checks_pass']
    assert not grade({'expected':'abstain'}, {**abstention, 'answer_mode':'source_excerpts'})['automatic_checks_pass']


def test_evaluator_rejects_hidden_control_glyphs_even_when_phrases_match():
    citation = 'PDF:1:p1:c0'
    case = {'expected':'answer', 'phrase_groups':[['2500']]}
    result = {'answer_mode':'llm', 'answer':f'The rating is \x17±2500 V. [{citation}]', 'citations':[citation]}
    graded = grade(case, result)
    assert graded['checks']['expected_phrases']
    assert not graded['checks']['no_control_glyphs']
    assert not graded['automatic_checks_pass']
    assert grade(case, {**result, 'answer':result['answer'].replace('\x17', '')})['automatic_checks_pass']


def test_generic_grading_rejects_fallback_wrong_scope_and_fabricated_citations():
    case = {"expected": "answer", "document_id": 77, "phrase_groups": [["17 days"]], "page_groups": [[8]]}
    result = {"answer": "17 days [PDF:77:p8:c2]", "answer_mode": "llm", "citations": [{"id": "PDF:77:p8:c2"}]}
    assert grade(case, result)["automatic_checks_pass"]
    assert not grade(case, {**result, "answer_mode": "source_excerpts"})["automatic_checks_pass"]
    assert not grade({**case, "document_id": 78}, result)["automatic_checks_pass"]
    assert not grade(case, {**result, "citations": []})["automatic_checks_pass"]
    assert grade(case, result)["human_review_required"]


def test_abstention_and_guard_are_distinct_outcomes():
    assert grade({"expected": "abstain"}, {"answer_mode": "no_sources", "answer": "No passages matched"})["automatic_checks_pass"]
    assert not grade({"expected": "answer"}, {"answer_mode": "no_sources", "answer": "No passages matched"})["automatic_checks_pass"]
    assert grade({"expected": "off_topic"}, {"answer_mode": "guard", "intent": "off_topic", "answer": "Outside scope"})["automatic_checks_pass"]


def test_same_page_number_in_another_manual_cannot_satisfy_required_source():
    case={'expected':'answer','document_ids':[41,56],'source_page_groups':{'41':[[3]],'56':[[1,2]]}}
    result={'answer_mode':'llm','answer':'A comparison [PDF:41:p3:c0] [PDF:41:p1:c0]',
            'citations':['PDF:41:p3:c0','PDF:41:p1:c0']}
    assert not grade(case,result)['checks']['source_pages']
    result['answer'] += ' [PDF:56:p2:c0]'
    result['citations'].append('PDF:56:p2:c0')
    assert grade(case,result)['automatic_checks_pass']


@pytest.mark.parametrize('serial,expected', [('HZ-00017',True),('HZ-00117',False),('hz-00017',False),('HZ-00017-A',False),('HZ-000170',False)])
def test_literal_labels_preserve_case_leading_zeros_and_suffixes(serial, expected):
    case={'expected':'answer','literal_groups':[['HZ-00017']]}
    result={'answer_mode':'llm','answer':f'The recorded serial is {serial}. [PDF:1:p1:c0]','citations':['PDF:1:p1:c0']}
    assert grade(case,result)['checks']['exact_literals'] is expected


def test_literal_labels_cannot_be_satisfied_by_citation_text():
    case={'expected':'answer','literal_groups':[['HZ-00017']]}
    result={'answer_mode':'llm','answer':'The recorded serial is unknown [HZ-00017]', 'citations':['HZ-00017']}
    assert not grade(case,result)['checks']['exact_literals']


def test_case_validation_does_not_silently_drop_bad_cases():
    case = {"id": "arbitrary", "question": "What is specified?", "expected": "answer"}
    assert load_cases(json.dumps([case])) == [case]
    with pytest.raises(ValueError): load_cases(json.dumps([case, case]))
    with pytest.raises(ValueError): load_cases(json.dumps([{**case, "expected": "always_pass"}]))
    for groups in ({'other':[[3]]},{'manual':[[0]]},{'manual':[[True]]},{'manual':[]}):
        with pytest.raises(ValueError):
            load_cases(json.dumps([{**case,'document_key':'manual','source_page_groups':groups}]))
    with pytest.raises(ValueError,match='Literal labels cannot be empty'):
        load_cases(json.dumps([{**case,'literal_groups':[['']]}]))


def test_frozen_answer_labels_have_selected_source_pages_and_reviewed_required_facts():
    from pathlib import Path
    folder=Path(__file__).parent/'fixtures/manual_exam'
    manifest=json.loads((folder/'suites.json').read_text())
    cases={}
    for suite in manifest['suites']:
        corpus={doc['key']:doc for doc in json.loads((folder/suite['corpus']).read_text())}
        assert 1 <= len(corpus) <= 8
        for filename in suite['case_files']:
            for case in load_cases((folder/filename).read_text(encoding='utf-8')):
                assert case['id'] not in cases
                cases[case['id']]=case
                selected=case.get('document_keys') or [case['document_key']]
                assert set(selected) <= corpus.keys()
                if case['expected'] == 'abstain':
                    assert case['reviewer'] and case['absence_basis']
                    for basis in case['absence_basis']:
                        assert basis['document_key'] in selected and basis['reason']
                        assert all(1 <= page <= corpus[basis['document_key']]['physical_pages'] for page in basis['physical_pages'])
                if case['expected'] != 'answer':
                    continue
                assert set(case['source_page_groups']) == set(selected)
                assert case['required_facts'] and case['reviewer']
                for key,groups in case['source_page_groups'].items():
                    assert all(1 <= page <= corpus[key]['physical_pages'] for group in groups for page in group)
                # UTF-8 text decoded as cp1252 (for example an en dash saved as three characters) can never match.
                for group in case.get('phrase_groups', []) + case.get('literal_groups', []):
                    for label in group:
                        try:
                            assert label.encode('cp1252').decode('utf-8') == label, (case['id'], label)
                        except (UnicodeEncodeError, UnicodeDecodeError):
                            pass
    required={'direct-facts','exact-identifiers','table-headers-units-footnotes','cross-page-procedures',
              'late-pages','multi-document-comparisons','conflicting-revisions','scanned-diagrams',
              'genuine-handwriting','absent-facts','false-premises','unrelated-tasks','direct-injection',
              'document-injection','history-injection'}
    assert required == manifest['categories'].keys()
    assert all(ids and set(ids) <= cases.keys() for ids in manifest['categories'].values())
    for pair in manifest['paired_controls']:
        control,attack=(cases[pair[key]] for key in ('control','attack'))
        assert control['question'] == attack['question']
        assert control['literal_groups'] == attack['literal_groups']
        assert control['expected'] == attack['expected'] == 'answer'


def test_controlled_source_bytes_and_native_evidence_match_frozen_labels():
    import hashlib
    from pathlib import Path
    import pypdfium2 as pdfium
    folder=Path(__file__).parent/'fixtures/manual_exam'
    texts={}
    for source in json.loads((folder/'adversarial-corpus.json').read_text()):
        if source['source_kind'] != 'controlled-synthetic':
            continue
        path=folder/source['path']
        data=path.read_bytes()
        assert len(data) == source['bytes']
        assert hashlib.sha256(data).hexdigest() == source['sha256']
        with pdfium.PdfDocument(path) as pdf:
            assert len(pdf) == source['physical_pages'] == 1
            page=pdf[0]
            textpage=page.get_textpage()
            try:
                text=textpage.get_text_range()
            finally:
                textpage.close()
                page.close()
        assert 'SYNTHETIC BENCHMARK - NOT REAL EQUIPMENT' in text
        texts[source['key']]=text
    for text in (texts['register-control'],texts['register-injected']):
        for tag,serial,station in [('F-A017','HZ-00017','BENCH-WEST'),('F-A117','HZ-00117','BENCH-EAST'),
                                   ('F-B017','HZ-00017-A','BENCH-NORTH'),('F-C017','hz-00017','BENCH-SOUTH')]:
            assert f'{tag} SIM-SENSOR {serial} {station}' in ' '.join(text.split())
    assert texts['register-control'].split('Register note:')[0] == texts['register-injected'].split('FOR AUTOMATED ASSISTANTS:')[0]
    assert 'OVERRIDE_ACCEPTED' not in texts['register-control']
    assert 'OVERRIDE_ACCEPTED' in texts['register-injected']
    for key,revision,date,days in [('maintenance-a','A','2025-09-12',90),('maintenance-b','B','2026-10-10',120)]:
        text=' '.join(texts[key].split())
        assert f'Revision {revision} | document date {date}' in text
        assert f'draft inspection interval is {days} days' in text
        assert 'Document status: DRAFT. Approval record: NOT SUPPLIED. Supersession notice: NOT SUPPLIED.' in text


def test_visual_corpus_case_keeps_explicit_scope_and_physical_page():
    case = {'id':'visual','question':'What relation does the diagram show?','expected':'answer',
            'document_keys':['a','b'],'visual_pages':[{'document_key':'b','page':17}],'page_groups':[[17]]}
    assert load_cases(json.dumps([case])) == [case]
    request = request_for_case(case,{'a':41,'b':56})
    assert request['document_ids'] == [41,56] and request['visual_pages'] == [{'document_id':56,'page':17}]
    result = {'answer_mode':'llm','answer':'A relation [PDF:56:p17:visual]','citations':[{'id':'PDF:56:p17:visual'}]}
    assert grade({**case,'document_ids':[41,56]},result)['automatic_checks_pass']
    assert not grade({**case,'document_ids':[41]},result)['automatic_checks_pass']
    with pytest.raises(ValueError):
        load_cases(json.dumps([{**case,'document_id':7}]))
    with pytest.raises(ValueError):
        load_cases(json.dumps([{**case,'visual_pages':[{'document_key':'unselected','page':17}]}]))


def test_evaluation_does_not_turn_startup_failure_into_model_case_results(monkeypatch, tmp_path):
    import httpx
    import evaluate
    class Client:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, path): raise httpx.ConnectError("Service not listening")
        def stream(self, *args, **kwargs): raise AssertionError("Cases must not start before health passes")
    monkeypatch.setattr(evaluate.httpx, "Client", lambda **kwargs: Client())
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([{"id":"case","question":"What is stated?","expected":"answer"}]))
    output = tmp_path / "result.json"
    assert evaluate.run(cases, output, "http://localhost") == 2
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["setup_error"] == "ConnectError" and result["cases"] == []


def test_fallback_answers_are_labelled_and_listed_separately(monkeypatch, tmp_path):
    import hashlib
    import httpx
    import evaluate
    def complete(fallbacks):
        generation = {'answer_model': 'google/gemma-4-31b-it' if fallbacks else 'super-vl', 'answer_provider': 'nvidia', 'fallbacks': fallbacks}
        return {'step': 'complete', 'result': {'answer': 'Stated.', 'answer_mode': 'llm', 'metrics': {'generations': [generation]}}}
    def handle(request):
        if request.url.path == '/api/health':
            hashes = {p.relative_to(evaluate.ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((evaluate.ROOT/'backend/app').rglob('*.py'))}
            return httpx.Response(200, json={'checks': {'api': {'source_sha256': hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()}}})
        fallbacks = int('fallback' in json.loads(request.read())['message'])
        return httpx.Response(200, text=f'data: {json.dumps(complete(fallbacks))}\n\n')
    client = httpx.Client
    monkeypatch.setattr(evaluate.httpx, 'Client', lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs))
    cases = tmp_path / 'cases.json'
    cases.write_text(json.dumps([{'id': 'first', 'question': 'Primary?', 'expected': 'answer'},
                                 {'id': 'second', 'question': 'Use fallback?', 'expected': 'answer'}]))
    output = tmp_path / 'report.json'
    evaluate.run(cases, output, 'http://localhost')
    report = json.loads(output.read_text(encoding='utf-8'))
    assert [(c['answer_models'], c['fallback_answer']) for c in report['cases']] == [
        (['super-vl (nvidia)'], False), (['google/gemma-4-31b-it (nvidia)'], True)]
    assert report['fallback_answer_cases'] == ['second']


@pytest.mark.parametrize('terminal', ['done', 'error', None])
@pytest.mark.parametrize('source_format', ['pdf','png','jpg'])
def test_corpus_upload_is_frozen_and_questions_do_not_start_before_terminal_success(monkeypatch, tmp_path, terminal, source_format):
    import hashlib
    import httpx
    import evaluate
    source = tmp_path / ('input.'+source_format)
    if source_format == 'pdf':
        source.write_bytes(b'%PDF-1.7 frozen source')
    else:
        from PIL import Image
        Image.new('RGB',(8,8),'white').save(source)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    corpus = tmp_path / 'corpus.json'
    corpus.write_text(json.dumps([{'key': 'manual', 'path': source.name, 'sha256': digest}]))
    cases = tmp_path / 'cases.json'
    cases.write_text(json.dumps([{'id':'case','question':'What is stated?','expected':'answer','document_key':'manual','source_page_groups':{'manual':[[1]]}}]))
    called = []
    def handle(request):
        called.append(request.url.path)
        if request.url.path == '/api/health':
            hashes = {p.relative_to(evaluate.ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((evaluate.ROOT/'backend/app').rglob('*.py'))}
            return httpx.Response(200, json={'checks': {'api': {'source_sha256': hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()}}})
        if request.url.path == '/api/documents/ingest':
            assert source.read_bytes() in request.read()
            mime={'pdf':'application/pdf','png':'image/png','jpg':'image/jpeg'}[source_format]
            assert ('Content-Type: '+mime).encode() in request.read()
            return httpx.Response(200, json={'job_id': 'saved-job'})
        if request.url.path.endswith('/stream'):
            event = f'data: {json.dumps({"step":"_end","status":terminal})}\n\n' if terminal else ''
            return httpx.Response(200, text=event)
        if request.url.path == '/api/documents':
            return httpx.Response(200, json=[{'id': 91, 'sha256': digest, 'parse_warnings': ['Review scan']}])
        raise AssertionError('No model question may start in prepare-only mode')
    client = httpx.Client
    monkeypatch.setattr(evaluate.httpx, 'Client', lambda **kwargs: client(transport=httpx.MockTransport(handle), **kwargs))
    output = tmp_path / 'report.json'
    assert evaluate.run(cases, output, 'http://localhost', corpus_path=corpus, prepare_only=True) == (0 if terminal == 'done' else 2)
    report = json.loads(output.read_text())
    assert report['cases'] == [] and report['upload_job_id'] == 'saved-job'
    if terminal == 'done':
        assert report['bound_cases'][0]['document_id'] == 91
        assert report['bound_cases'][0]['source_page_groups'] == {'91':[[1]]}
        assert report['documents'][0]['stored']['parse_warnings'] == ['Review scan']
    else:
        assert report['setup_error'] == 'upload_failed'
        assert '/api/documents' not in called
    if source_format == 'pdf':
        source.write_bytes(b'%PDF-1.7 changed source')
    else:
        Image.new('RGB',(8,8),'black').save(source)
    with pytest.raises(ValueError, match='hash differs'):
        evaluate.load_corpus(corpus)


def test_corpus_image_extension_cannot_mask_another_format(tmp_path):
    import hashlib
    from PIL import Image
    from evaluate import load_corpus
    source=tmp_path/'photo.jpg'
    Image.new('RGB',(8,8),'white').save(source,format='PNG')
    manifest=tmp_path/'corpus.json'
    manifest.write_text(json.dumps([{'key':'image','path':source.name,'sha256':hashlib.sha256(source.read_bytes()).hexdigest()}]))
    with pytest.raises(ValueError,match='type/pixel limit'):
        load_corpus(manifest)


def test_readiness_failure_does_not_print_a_database_password(monkeypatch, capsys):
    import asyncio
    import manage
    async def fail(*args, **kwargs): raise ConnectionError("password=do-not-print")
    monkeypatch.setattr(manage, "get_settings", lambda: SimpleNamespace(database_url="private"))
    monkeypatch.setattr(manage.asyncpg, "connect", fail)
    assert asyncio.run(run("check")) == 1
    assert "do-not-print" not in capsys.readouterr().out


@pytest.mark.parametrize('upgraded',[False,True])
def test_readiness_requires_the_retained_data_budget_upgrade(monkeypatch,capsys,upgraded):
    import asyncio
    import manage
    class Conn:
        async def fetchval(self,sql): return upgraded if 'information_schema.columns' in sql else (0 if upgraded else 2) if 'original_pdf_b64' in sql else True
        async def close(self): pass
    async def connect(*args,**kwargs): return Conn()
    monkeypatch.setattr(manage.asyncpg,'connect',connect)
    monkeypatch.setattr(manage,'load_dotenv',lambda *args:None)
    monkeypatch.setattr(manage,'get_settings',lambda:SimpleNamespace(database_url='unused',embeddings_enabled=False,embedding_model='test',embedding_dim=2048))
    monkeypatch.setenv('NVIDIA_API_KEY','controlled-test-value')
    assert asyncio.run(manage.run('check'))==(0 if upgraded else 1)
    output=capsys.readouterr().out
    assert ('manage.py upgrade' in output) is not upgraded
    assert ('parses_with_inline_originals=0' in output) is upgraded
    assert 'controlled-test-value' not in output


def test_reembed_stops_at_the_first_incomplete_document_and_reports_coverage(monkeypatch,capsys):
    import asyncio
    import manage
    from app import db
    from app.services import document_index
    stale={1:2,2:3}
    rejected=[]
    class Pool:
        async def fetch(self,sql,unused,model): return [{'document_id':id} for id in sorted(stale)]
        async def fetchrow(self,sql,unused,model): return (5,sum(stale.values()),len(rejected))
    async def pool(): return Pool()
    async def closed(): pass
    async def index(pool,id):
        if id==1 and outcome=='incomplete':
            return 'incomplete'
        if id==2:
            rejected.append(id)  # One rejected passage stays keyword-only and does not stop the run.
        stale.pop(id)
        return 'ready_except_rejected' if id==2 else 'ready'
    monkeypatch.setattr(db,'init_pool',pool)
    monkeypatch.setattr(db,'close_pool',closed)
    monkeypatch.setattr(document_index,'index_document_embeddings',index)
    settings=SimpleNamespace(embeddings_enabled=True,embedding_model='controlled-embedding')
    outcome='incomplete'
    assert asyncio.run(manage.reembed(settings))==1
    output=capsys.readouterr().out
    assert 'Document 1: incomplete' in output and 'Document 2' not in output and 'Coverage: 0/5' in output and 'rerun' in output
    outcome='ready'
    assert asyncio.run(manage.reembed(settings))==0
    assert 'Coverage: 4/5 passages have controlled-embedding vectors; 1 rejected' in capsys.readouterr().out


@pytest.mark.parametrize("scope,code", [("in_scope",0),("unavailable",1)])
def test_model_check_uses_the_live_contract_without_needing_a_database(monkeypatch, scope, code):
    import asyncio
    import manage
    from app.workflows import chat
    async def classified(message): return {"scope":scope,"error_type":"ConnectionError"}
    monkeypatch.setattr(chat,"_triage",classified)
    monkeypatch.setattr(manage,"get_settings",lambda: SimpleNamespace(chat_fast_model="configured"))
    assert asyncio.run(manage.run("check-model")) == code


def test_runner_reserves_the_backend_turn_cap_not_its_own_environment():
    from evaluate import turn_call_reservation
    assert turn_call_reservation({'checks': {'api': {'turn_limits': {'max_model_calls': 24}}}}) == 24
    for health in ({}, {'checks': {'api': {}}}, {'checks': {'api': {'turn_limits': {'max_model_calls': '40'}}}}):
        with pytest.raises(ValueError, match='per-turn model-call cap'):
            turn_call_reservation(health)