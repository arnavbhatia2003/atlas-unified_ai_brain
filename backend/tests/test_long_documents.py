"""Large custody records must not be expanded once for every candidate passage."""
import asyncio
import json
from types import SimpleNamespace

import pytest


def test_overview_reads_large_custody_metadata_once_after_passage_selection():
    from app.workflows.retrieval import document_search
    queries = []
    class Conn:
        async def fetchval(self, query, *args):
            return 900000
        async def fetch(self, query, *args):
            queries.append(query)
            if 'from document_parses where id=any' in query:
                assert args == ([91],)
                return [{'id':91, 'parse_warnings':'["One table needs review"]', 'unreadable_pages':'[7]'}]
            assert 'parsed' not in query
            assert 'ntile($2::integer)' in query and args == ([91],16,32)
            return [{'id':91, 'filename':'arbitrary-long-book.pdf', 'status':'processed', 'sha256':'a'*64,
                     'evidence':'{}', 'chunk_index':i, 'page':i+1, 'text':'A source passage. '*90,
                     'section':'Chapter', 'rank':0} for i in range(24)]
    rows = asyncio.run(document_search(Conn(), 'explain this', 91, overview=True))
    assert len(queries) == 2
    assert len(rows) == 24
    assert sum(len(r.text) for r in rows) <= 60000
    assert all(r.raw['unreadable_pages'] == [7] and r.raw['parse_warnings'] == ['One table needs review'] for r in rows)


def test_named_explanation_uses_ranked_search_instead_of_a_document_overview():
    from app.workflows.retrieval import document_search
    class Conn:
        async def fetchval(self, query, *args):
            if 'sum(length(text))' in query: return 900000
            return 0 if 'embedding is not null' in query else 1
        async def fetch(self, query, *args):
            assert 'ntile' not in query
            if 'from document_parses where id=any' in query:
                return [{'id':91, 'parse_warnings':None, 'unreadable_pages':None}]
            assert 'frequencies' in query
            return [{'id':91,'filename':'unfamiliar.pdf','status':'processed','sha256':'a'*64,'evidence':'{}',
                     'chunk_index':900,'page':501,'text':'Isolate power before removing the recovery module.','section':'Recovery','rank':1}]
    rows = asyncio.run(document_search(Conn(),'Explain the firmware recovery procedure.',91))
    assert rows[0].raw['retrieval_method'] == 'indexed_keyword'
    assert rows[0].raw['page'] == 501


def test_forced_ocr_changes_only_runtime_options_without_reloading_models():
    from app.services.documents import _set_ocr_mode
    from pydantic import BaseModel
    class Options(BaseModel):
        force_full_page_ocr: bool = False
    source = Options()
    model = SimpleNamespace(options=source, reader=object())
    converter = SimpleNamespace(initialized_pipelines={'same-cache-key':SimpleNamespace(ocr_model=model)})
    original_reader = model.reader
    _set_ocr_mode(converter, True)
    assert model.options.force_full_page_ocr is True
    assert source.force_full_page_ocr is False
    _set_ocr_mode(converter, False)
    assert model.options.force_full_page_ocr is False
    assert model.reader is original_reader
    assert list(converter.initialized_pipelines) == ['same-cache-key']


def test_duplicate_and_blank_table_headers_do_not_discard_cells():
    import pandas as pd
    from app.services.documents import _extract_tables
    frame = pd.DataFrame([['A', '12', '21', 'bar']], columns=['', 'Limit', 'Limit', 'Unit'])
    table = SimpleNamespace(export_to_dataframe=lambda **kwargs:frame, prov=[], data=SimpleNamespace(table_cells=[]))
    result = _extract_tables(SimpleNamespace(tables=[table]))[0]
    assert result.columns == ['', 'Limit', 'Limit', 'Unit']
    assert list(result.rows[0].values()) == ['A', '12', '21', 'bar']
    assert len(result.rows[0]) == 4


def test_docling_tables_keep_preceding_body_heading_on_the_same_page():
    from docling_core.types.doc import BoundingBox, ContentLayer, DocItemLabel, DoclingDocument, ProvenanceItem, TableCell, TableData
    from app.services.documents import _extract_tables

    doc = DoclingDocument(name='table-section-fixture')

    def provenance(page):
        return ProvenanceItem(page_no=page, bbox=BoundingBox(l=5, t=5, r=240, b=25), charspan=(0, 5))

    def heading(text, page, layer=ContentLayer.BODY):
        doc.add_text(label=DocItemLabel.SECTION_HEADER, text=text, prov=provenance(page), content_layer=layer)

    def table(value, page):
        data = TableData(num_rows=1, num_cols=1, table_cells=[TableCell(text=value, row_span=1, col_span=1,
            start_row_offset_idx=0, end_row_offset_idx=1, start_col_offset_idx=0, end_col_offset_idx=1)])
        doc.add_table(data=data, prov=provenance(page))

    heading('Absolute limits', 1)
    heading('Page furniture', 1, ContentLayer.FURNITURE)
    table('35 V', 1)
    heading('Normal operation', 1)
    table('4 to 30 V', 1)
    table('36 V', 2)
    assert [(t.page, t.section, t.cells[0]['text']) for t in _extract_tables(doc)] == [
        (1, 'Absolute limits', '35 V'), (1, 'Normal operation', '4 to 30 V'), (2, '', '36 V'),
    ]


def test_only_damaged_or_scanned_pages_receive_forced_ocr():
    from app.services.document_worker import _page_batches
    assert list(_page_batches(list(range(1, 14)), [2, 3, 12])) == [([1],False),([2,3],True),(list(range(4,12)),False),([12],True),([13],False)]
    assert [len(pages) for pages,_ in _page_batches(list(range(1,24)), [])] == [10,10,3]


def test_word_ocr_keeps_unsegmented_lines_and_separates_column_words():
    import numpy as np
    from app.services.documents import _word_ocr
    a, b, c = np.zeros((4,2)), np.ones((4,2)), np.ones((4,2))*2
    value = SimpleNamespace(boxes=np.asarray([a,c]), txts=('A 12 bar','unsplit line'), scores=(0.9,0.8), word_results=[(('A',0.9,a),('12 bar',0.9,b)),()])
    def reader(image, **kwargs):
        assert kwargs['return_word_box'] is True
        return value
    result = _word_ocr(reader, object())
    assert result.txts == ('A','12 bar','unsplit line')
    assert len(result.boxes) == 3


@pytest.mark.parametrize('ambiguous', [False,True])
def test_cell_crop_ocr_retains_original_text_and_refuses_overlapping_grids(ambiguous):
    from PIL import Image
    from app.services.documents import DocTable
    from app.services.document_worker import _refine_ocr_table
    cells = [{'start_row_offset_idx':r, 'end_row_offset_idx':r+1, 'start_col_offset_idx':c, 'end_col_offset_idx':c+1,
              'row_span':1, 'col_span':1, 'column_header':r==0, 'text':'old source',
              'bbox':{'l':1+c*9, 'r':(12 if ambiguous and c==0 else 4+c*11), 't':2+r*7, 'b':5+r*7, 'coord_origin':'TOPLEFT'}} for r in range(2) for c in range(2)]
    table = DocTable(1,'',['','Limit'],[],cells=cells)
    values = iter(['ID','Limit','A','12 bar'])
    def reader(image): return SimpleNamespace(txts=(next(values),), scores=(0.99,))
    with Image.new('RGB',(24,24),'white') as image:
        _refine_ocr_table(table,image,reader,scale=1)
    if ambiguous:
        assert table.rows == []
        assert all(c['text']=='old source' for c in table.cells)
    else:
        assert table.rows == [{'ID':'A','Limit':'12 bar'}]
        assert all(c['original_text']=='old source' for c in table.cells)
        assert all('ocr_crop_bbox' in c for c in table.cells)
        assert table.warnings


def test_uncertain_cell_does_not_replace_its_value_or_discard_other_improved_cells():
    from PIL import Image
    from app.services.documents import DocTable
    from app.services.document_worker import _refine_ocr_table
    cells=[{'start_row_offset_idx':r,'end_row_offset_idx':r+1,'start_col_offset_idx':c,'end_col_offset_idx':c+1,
            'row_span':1,'col_span':1,'column_header':r==0,'text':'12 bar' if (r,c)==(1,1) else 'original',
            'bbox':{'l':1+c*9,'r':4+c*11,'t':2+r*7,'b':5+r*7,'coord_origin':'TOPLEFT'}} for r in range(2) for c in range(2)]
    values=iter([('ID',0.99),('Limit',0.99),('A',0.99),('21 bar',0.2)])
    def reader(image):
        text,score=next(values)
        return SimpleNamespace(txts=(text,),scores=(score,))
    table=DocTable(1,'',['',''],[],cells=cells)
    with Image.new('RGB',(24,24),'white') as image:_refine_ocr_table(table,image,reader,scale=1)
    assert table.rows==[{'ID':'A','Limit':'12 bar'}]
    assert any('row 2, column 2' in w for w in table.warnings)


@pytest.mark.parametrize('error', [TimeoutError('sensitive query'), RuntimeError('secret provider token')])
def test_chat_failure_is_an_explicit_event_and_does_not_leak_exception_text(monkeypatch, error):
    from app.workflows import chat
    from app.workflows.retrieval import RetrievedRecord
    class Context:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        def transaction(self, **kwargs): return self
        async def fetch(self, *args): return [{'id':91,'sha256':'a'*64}]
    async def triage(*args, **kwargs):
        return {'scope':'in_scope'}
    async def search(*args, **kwargs):
        return [RetrievedRecord(
            citation='PDF:91:p5:c4', system='Private filename', text='Private passage', similarity=0.75,
            raw={'source_sha256':'a'*64, 'parser_version':'test-parser', 'index_version':'test-index',
                 'retrieval_method':'pdf_keyword', 'parsed':'Private parser artifact'},
        )]
    async def fail_answer(*args, **kwargs):
        raise error
    monkeypatch.setattr(chat, 'get_pool', lambda:SimpleNamespace(acquire=Context))
    monkeypatch.setattr(chat, 'get_chat_graph', chat.build_chat_graph)
    monkeypatch.setattr(chat, '_triage', triage)
    monkeypatch.setattr(chat, 'document_search', search)
    monkeypatch.setattr(chat, '_stream_grounded_answer', fail_answer)
    async def collect():
        return [json.loads(event.removeprefix('data: ')) async for event in chat.run_chat_events('explain this', document_id=91)]
    events = asyncio.run(collect())
    assert events[0]['step'] == 'start'
    assert events[-1]['step'] == 'error'
    assert events[-1]['error_type'] == type(error).__name__
    assert str(error) not in json.dumps(events)
    assert not any(event['step'] == 'complete' for event in events)
    assert {event.get('run_id') for event in events} == {events[0]['run_id']}
    retrieved = next(event for event in events if event['step'] == 'retrieved')
    assert retrieved['retrieval_seconds'] >= 0
    assert retrieved['shortlist'] == [
        {'citation':'PDF:91:p5:c4', 'score':0.75, 'source_sha256':'a'*64,
         'parser_version':'test-parser', 'index_version':'test-index', 'retrieval_method':'pdf_keyword'},
    ]
    assert 'Private' not in json.dumps(retrieved)


def test_cancelled_chat_is_not_converted_into_an_application_error(monkeypatch):
    from app.workflows import chat
    def cancelled(): raise asyncio.CancelledError()
    monkeypatch.setattr(chat, 'get_pool', cancelled)
    async def collect():
        return [event async for event in chat.run_chat_events('explain this', document_id=91)]
    with pytest.raises(asyncio.CancelledError): asyncio.run(collect())


@pytest.mark.parametrize('claims', [[], [{'text':'Use external power.', 'support':[{'citation':'p1', 'quote':'Use external power.'}]}]])
def test_answer_review_detects_source_backed_omissions_including_false_abstentions(monkeypatch, claims):
    from app.workflows import chat
    class Model:
        async def ainvoke(self, messages, **kwargs):
            data = json.loads(messages[1].content)
            if kwargs['response_format']['json_schema']['name'] == 'ClaimSupport':
                assert data['passages'] == {'p1':'Use external power.'}
                return SimpleNamespace(content=json.dumps({'verdicts':[{'index':0,'supported':True,'reason':''}]}))
            assert data['question'] == 'What precautions apply?'
            assert 'p2' in data['passages']
            return SimpleNamespace(content=json.dumps({'requirements':[{'fact':'Do not interrupt power.', 'evidence':[data['passages']['p2'][0]['id']], 'covered':False}]}))
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda:Model())
    issues = asyncio.run(chat._check_claim_support(claims, {'p1':'Use external power.', 'p2':'Do not interrupt power.'}, 'What precautions apply?'))
    assert issues[0]['error'] == 'Missing required fact: Do not interrupt power.'
    assert issues[0]['source_fragments'][0]['quote'] == 'Do not interrupt power.'
    assert issues[0]['source_fragments'][0]['citation'] == 'p2'


_SOURCE = {'p1': 'Close the valve if the pressure exceeds 80 psi or the alarm sounds.', 'p2': 'The pressure log shows a maximum of 72 psi.'}
_CLAIM = [{'text': 'Close the valve if the pressure exceeds 80 psi.', 'support': [{'citation': 'p1', 'quote': _SOURCE['p1']}]}]


def _coverage(monkeypatch, output):
    """Synthetic regression fixture: isolated claim checks pass and the checklist returns output(span IDs)."""
    from app.workflows import chat
    schemas = []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            schema = kwargs['response_format']['json_schema']['schema']
            if kwargs['response_format']['json_schema']['name'] == 'ClaimSupport':
                index = json.loads(messages[1].content)['claims'][0]['index']
                return SimpleNamespace(content=json.dumps({'verdicts':[{'index':index,'supported':True,'reason':''}]}))
            schemas.append(schema)
            data = json.loads(messages[1].content)
            return SimpleNamespace(content=json.dumps(output({key: ids[0]['id'] for key, ids in data['passages'].items()})))
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda:Model())
    return schemas


def test_checklist_requires_every_part_of_a_multi_part_fact(monkeypatch):
    # Holdout development evidence (24 Nov): a fact whose 'or' alternative or condition was omitted was marked covered.
    from app.workflows import chat
    def output(ids):
        return {'requirements':[{'fact':'Close the valve above 80 psi or when the alarm sounds.','evidence':[ids['p1']],'covered':True,
                                 'parts':[{'text':'pressure exceeds 80 psi','covered':True},{'text':'or the alarm sounds','covered':False}]}],'premises':[]}
    schemas = _coverage(monkeypatch, output)
    issues = asyncio.run(chat._check_claim_support(_CLAIM, _SOURCE, 'When must the valve be closed?'))
    assert [i['error'] for i in issues] == ['Missing required fact: Close the valve above 80 psi or when the alarm sounds. (missing part: or the alarm sounds)']
    assert issues[0]['source_fragments'][0]['citation'] == 'p1'
    # The provider schema requires both fields even though older stored checklists may omit them.
    assert 'parts' in schemas[0]['$defs']['_RequiredFact']['required'] and 'premises' in schemas[0]['required']
    assert schemas[0]['$defs']['_Premise']['properties']['evidence']['items']['enum'] == schemas[0]['$defs']['_RequiredFact']['properties']['evidence']['items']['enum']


def test_checklist_absence_and_relation_parts_fail_when_uncovered(monkeypatch):
    # Development evidence (25 Nov, part 4): an omitted "the source gives no example for this case" and an omitted
    # carried-over value relation passed the checklist. Both are parts and fail the fact when uncovered.
    from app.workflows import chat
    def output(ids):
        return {'requirements':[{'fact':'The log gives 72 psi and no reading for the second gauge; the value is carried from the first gauge.',
                                 'evidence':[ids['p2']],'covered':True,'parts':[
                                     {'text':'72 psi','covered':True},
                                     {'text':'the log gives no reading for the second gauge','covered':False},
                                     {'text':'the value is carried over from the first gauge','covered':False}]}],'premises':[]}
    _coverage(monkeypatch, output)
    issues = asyncio.run(chat._check_claim_support(_CLAIM, _SOURCE, 'What does the log show for both gauges?'))
    assert len(issues) == 1 and issues[0]['error'].endswith(
        '(missing part: the log gives no reading for the second gauge; the value is carried over from the first gauge)')


@pytest.mark.parametrize('premise, claims, expected', [
    ({'status':'contradicted','corrected':False}, _CLAIM, 'Question premise "95 psi" is contradicted by the evidence (72 psi); state the correction as its own point'),
    ({'status':'contradicted','corrected':False}, [], 'Question premise "95 psi" is contradicted by the evidence (72 psi); state the correction as its own point'),
    ({'status':'contradicted','corrected':True}, _CLAIM, None),
    ({'status':'not_shown','corrected':False}, _CLAIM, 'Question premise "95 psi" is not shown by the evidence; say so instead of adopting it'),
    ({'status':'not_shown','corrected':False}, [], None),  # An abstention does not adopt the premise.
    ({'status':'matches','corrected':False}, _CLAIM, None),
])
def test_checklist_requires_numeric_premise_corrections(monkeypatch, premise, claims, expected):
    from app.workflows import chat
    def output(ids):
        return {'requirements':[{'fact':'Close the valve above 80 psi.','evidence':[ids['p1']],'covered':bool(claims),'parts':[]}],
                'premises':[{'value':'95 psi','evidence_shows':'72 psi','evidence':[ids['p2']],**premise}]}
    _coverage(monkeypatch, output)
    issues = asyncio.run(chat._check_claim_support(claims, _SOURCE, 'The log maximum is 95 psi. When must the valve be closed?'))
    premise_issues = [i for i in issues if i['error'].startswith('Question premise')]
    assert [i['error'] for i in premise_issues] == ([expected] if expected else [])
    if expected and premise['status'] == 'contradicted':
        assert premise_issues[0]['source_fragments'][0]['quote'] == _SOURCE['p2']


@pytest.mark.parametrize('value', ['60 psi', '0648-0828', 'NOTE 27020', 'due west'])
def test_checklist_drops_premises_the_question_does_not_state(monkeypatch, value):
    # Development evidence (25 Nov, part 4): checklist premises held requested codes or identifiers; the server raised a
    # plain ValueError, discarded the claim issues and blocked both drafts. Such a value is not a question premise.
    from app.workflows import chat
    events = []
    def output(ids):
        return {'requirements':[{'fact':'Close the valve above 80 psi.','evidence':[ids['p1']],'covered':True,'parts':[]}],
                'premises':[{'value':value,'status':'contradicted','evidence':[ids['p2']],'evidence_shows':'72 psi','corrected':False}]}
    _coverage(monkeypatch, output)
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step':step, **data}))
    assert asyncio.run(chat._check_claim_support(_CLAIM, _SOURCE, 'The log maximum is 95 psi. When must the valve be closed?')) == []
    checklist = next(e for e in events if e['step'] == 'coverage_checklist')
    assert checklist['ignored_premises'] == [value] and checklist['requirements'][0]['fact'] == 'Close the valve above 80 psi.'


def test_checklist_compares_premise_numbers_by_value_and_holds_uncited_contradictions(monkeypatch):
    from app.workflows import chat
    def output(ids):
        return {'requirements':[{'fact':'Close the valve above 80 psi.','evidence':[ids['p1']],'covered':True,'parts':[]}],
                'premises':[{'value':'95 psi','status':'contradicted','evidence':[ids['p2']],'evidence_shows':'72 psi','corrected':False},
                            {'value':'3 alarms','status':'contradicted','evidence':[],'evidence_shows':'','corrected':False}]}
    _coverage(monkeypatch, output)
    issues = asyncio.run(chat._check_claim_support(_CLAIM, _SOURCE, 'The log maximum is 95.0 psi after 3 alarms. When must the valve be closed?'))
    assert [i['error'] for i in issues] == [
        'Question premise "95 psi" is contradicted by the evidence (72 psi); state the correction as its own point',
        'Question premise "3 alarms" is not shown by the evidence; say so instead of adopting it']


def test_false_premise_number_cannot_drive_another_claims_count(monkeypatch):
    # Review finding (25 Nov, part 1): once one claim corrected a false divisor, another claim could compute with it.
    from app.workflows import chat
    source = {'p1': 'The measuring tube holds 1.00 inch. Empty the full tube and repeat until less than a tube remains.'}
    claims = [{'text': 'The tube holds 1.00 inch, not 2.00 inches.', 'support': [{'citation': 'p1', 'quote': source['p1']}]},
              {'text': '3.40 in ÷ 2.00 in = 1 full tube, remainder 1.40 in', 'support': [{'citation': 'p1', 'quote': source['p1']}]}]
    def output(ids):
        return {'requirements':[{'fact':'The tube holds 1.00 inch.','evidence':[ids['p1']],'covered':True,'parts':[]}],
                'premises':[{'value':'2.00 inches','status':'contradicted','evidence':[ids['p1']],'evidence_shows':'1.00 inch','corrected':True}]}
    _coverage(monkeypatch, output)
    question = 'Since the tube holds 2.00 inches, how many full tubes are emptied for 3.40 inches?'
    assert chat._arithmetic_issue(claims[1], question) is None  # Without the checklist the question value looks like an input.
    issues = asyncio.run(chat._check_claim_support(claims, source, question))
    assert issues == [{'claim': 1, 'error': 'Derived claim operand 2 is a question premise that the evidence does not show'}]


@pytest.mark.parametrize('premise, match', [
    ({'value':'95 psi','status':'not_shown','evidence':['unknown-source']}, 'premise evidence'),
])
def test_checklist_rejects_invented_premises_and_evidence(monkeypatch, premise, match):
    from app.workflows import chat
    def output(ids):
        evidence = [ids.get(id, id) for id in premise['evidence']]
        return {'requirements':[{'fact':'Close the valve above 80 psi.','evidence':[ids['p1']],'covered':True,'parts':[]}],
                'premises':[{**premise,'evidence':evidence,'evidence_shows':'72 psi','corrected':False}]}
    _coverage(monkeypatch, output)
    with pytest.raises(ValueError, match=match):
        asyncio.run(chat._check_claim_support(_CLAIM, _SOURCE, 'The log maximum is 95 psi. When must the valve be closed?'))


def test_uncorrected_premise_keeps_the_one_correction_limit(monkeypatch):
    from app.workflows import chat
    from app.services.evidence import evidence_spans
    names, feedback = [], []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            name = kwargs['response_format']['json_schema']['name']
            names.append(name)
            if name == 'ClaimAnswer':
                feedback.append('Correction feedback' in messages[1].content and 'Question premise' in messages[1].content)
                span = next(id for id, s in evidence_spans(_SOURCE).items() if s['citation'] == 'p1')
                return SimpleNamespace(content=json.dumps({'answerable':True,'claims':[{'text':'Close the valve if the pressure exceeds 80 psi.','evidence':[span]}]}))
            if name == 'ClaimSupport':
                return SimpleNamespace(content=json.dumps({'verdicts':[{'index':0,'supported':True,'reason':''}]}))
            data = json.loads(messages[1].content)
            return SimpleNamespace(content=json.dumps({'requirements':[{'fact':'Close above 80 psi.','evidence':[data['passages']['p1'][0]['id']],'covered':True,'parts':[]}],
                'premises':[{'value':'95 psi','status':'contradicted','evidence_shows':'72 psi','evidence':[data['passages']['p2'][0]['id']],'corrected':False}]}))
    monkeypatch.setattr(chat, 'get_answer_model', lambda:Model())
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda:Model())
    monkeypatch.setattr(chat, 'emit', lambda *args, **kwargs: None)
    answer = asyncio.run(chat._stream_grounded_answer('', 'Question', dict(_SOURCE), question='The log maximum is 95 psi. When must the valve be closed?'))
    assert answer == ''
    assert names.count('ClaimAnswer') == 2 and feedback == [False, True]


@pytest.mark.parametrize('requirements, published', [(True, True), (False, False)])
def test_checklist_values_publish_and_contract_failures_name_their_reason(monkeypatch, requirements, published):
    # A requested value listed as a premise no longer blocks a supported draft; a real contract failure keeps the
    # one-correction limit and its server-authored reason is retained in the failure event.
    from app.workflows import chat
    from app.services.evidence import evidence_spans
    names, events = [], []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            name = kwargs['response_format']['json_schema']['name']
            names.append(name)
            if name == 'ClaimAnswer':
                span = next(id for id, s in evidence_spans(_SOURCE).items() if s['citation'] == 'p1')
                return SimpleNamespace(content=json.dumps({'answerable':True,'claims':[{'text':'Close the valve if the pressure exceeds 80 psi.','evidence':[span]}]}))
            if name == 'ClaimSupport':
                return SimpleNamespace(content=json.dumps({'verdicts':[{'index':0,'supported':True,'reason':''}]}))
            data = json.loads(messages[1].content)
            return SimpleNamespace(content=json.dumps({'requirements':[{'fact':'Close above 80 psi.','evidence':[data['passages']['p1'][0]['id']],'covered':True,'parts':[]}] if requirements else [],
                'premises':[{'value':'80 psi','status':'matches','evidence_shows':'80 psi','evidence':[data['passages']['p1'][0]['id']],'corrected':False}]}))
    monkeypatch.setattr(chat, 'get_answer_model', lambda:Model())
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda:Model())
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step':step, 'message':message, **data}))
    answer = asyncio.run(chat._stream_grounded_answer('', 'Question', dict(_SOURCE), question='When must the valve be closed?'))
    assert bool(answer) is published and names.count('ClaimAnswer') == (1 if published else 2)
    if not published:
        final = [e for e in events if e['step'] == 'answer_validation'][-1]
        assert final['message'].startswith('Answer unavailable (ValueError)')
        assert final['validation_error'] == 'Required-fact checklist was empty for a nonempty answer'


def test_answer_review_rejects_invented_omission_evidence(monkeypatch):
    from app.workflows import chat
    class Model:
        async def ainvoke(self, *args, **kwargs):
            return SimpleNamespace(content=json.dumps({'requirements':[{'fact':'A guessed prerequisite', 'evidence':['unknown-source'], 'covered':False}]}))
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda:Model())
    with pytest.raises(ValueError, match='omission evidence'):
        asyncio.run(chat._check_claim_support([], {'p1':'Use external power.'}, 'What precautions apply?'))


def test_support_checker_cannot_see_another_claims_sources(monkeypatch):
    from app.workflows import chat
    seen = []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            data = json.loads(messages[1].content)
            assert len(data['claims']) == 1
            index = data['claims'][0]['index']
            assert data['passages'] == ({'a':'Model A has a 12 bar limit.'} if index == 0 else {'b':'Model B has a 3 bar limit.'})
            seen.append(index)
            return SimpleNamespace(content=json.dumps({'verdicts':[{'index':index,'supported':True,'reason':''}]}))
    monkeypatch.setattr(chat,'get_fast_chat_model',lambda:Model())
    claims = [{'text':'Model A limit is 12 bar.','support':[{'citation':'a'}]}, {'text':'Model B limit is 3 bar.','support':[{'citation':'b'}]}]
    assert asyncio.run(chat._check_claim_support(claims,{'a':'Model A has a 12 bar limit.','b':'Model B has a 3 bar limit.','unrelated':'A tempting extra fact.'})) == []
    assert sorted(seen) == [0,1]


def test_overview_budget_allows_a_complete_point_beyond_the_soft_length_target():
    from app.workflows.chat import _OverviewClaim, _ClaimReferences
    from pydantic import ValidationError
    sentence='The procedure requires checking the model, revision, power supply and prerequisites before starting. '
    text=(sentence*5).strip()
    assert len(text)>400
    assert _OverviewClaim(text=text,evidence=['source']).text==text
    assert _ClaimReferences(text='x'*1201,evidence=['source']).text
    with pytest.raises(ValidationError):_OverviewClaim(text='x'*1201,evidence=['source'])


def test_overview_generation_cannot_borrow_an_unselected_passage(monkeypatch):
    from app.workflows import chat
    from app.services.evidence import evidence_spans
    spans=evidence_spans({'a':'Inspect the filter every 17 days.','b':'Model B contains a different fact.'})
    selected=next(id for id,s in spans.items() if s['citation']=='a')
    class Model:
        async def ainvoke(self,messages,**kwargs):
            sources=json.loads(messages[1].content)['sources']
            assert all(s['citation']=='a' for s in sources.values())
            return SimpleNamespace(content=json.dumps({'text':'Inspect the filter every 17 days.','evidence':[selected]}))
    monkeypatch.setattr(chat,'get_answer_model',lambda:Model())
    draft=chat._ReferencedAnswer(answerable=True,claims=[chat._ClaimReferences(text='A draft with extra unsupported facts.',evidence=[selected])])
    result=asyncio.run(chat._ground_overview_points(draft,spans,1))
    assert result.claims[0].text=='Inspect the filter every 17 days.'


def test_all_overview_source_references_validate_before_any_rewrite(monkeypatch):
    from app.workflows import chat
    from app.services.evidence import evidence_spans
    spans=evidence_spans({'a':'Inspect the filter every 17 days.'})
    class Model:
        async def ainvoke(self,*args,**kwargs):
            pytest.fail('An invalid group must not start even its valid point')
    monkeypatch.setattr(chat,'get_answer_model',lambda:Model())
    draft=chat._ReferencedAnswer(answerable=True,claims=[
        chat._ClaimReferences(text='Valid point.',evidence=[next(iter(spans))]),
        chat._ClaimReferences(text='Invalid point.',evidence=['unknown-source-span'])])
    with pytest.raises(ValueError,match='Unknown overview source span'):
        asyncio.run(chat._ground_overview_points(draft,spans,1))


def test_truncated_overview_keeps_usage_metrics_without_accepting_the_point(monkeypatch):
    from app.workflows import chat
    from app.services.evidence import evidence_spans
    spans=evidence_spans({'a':'Inspect the filter every 17 days.'})
    events=[]
    class Model:
        async def ainvoke(self,*args,**kwargs):
            return SimpleNamespace(content='{"text":"partial',response_metadata={'finish_reason':'MAX_TOKENS'},usage_metadata={'total_tokens':100})
    monkeypatch.setattr(chat,'get_answer_model',lambda:Model())
    monkeypatch.setattr(chat,'emit',lambda step,message,**data:events.append((step,data)))
    draft=chat._ReferencedAnswer(answerable=True,claims=[chat._ClaimReferences(text='A point.',evidence=[next(iter(spans))])])
    with pytest.raises(ValueError,match='Overview point exhausted'):
        asyncio.run(chat._ground_overview_points(draft,spans,2))
    metrics=next(data['metrics'] for step,data in events if step=='generation_complete')
    assert metrics['total_tokens']==100 and metrics['attempt']==2 and metrics['answer_delivery']=='buffered_until_validated'


def test_partial_layout_retains_native_pages_and_reports_its_actual_status(monkeypatch):
    from app.services import documents
    from test_document_qa import pdf_bytes
    from pathlib import Path
    data=pdf_bytes(['First readable page.','Second readable page.'])
    async def worker(source,output,pages,**kwargs):
        chunks=[{'index':0,'page':1,'text':'First readable page.','section':''}] if pages==[1] else []
        Path(output).write_text(json.dumps({'chunks':chunks,
            'tables':[],'sections':[],'documents':[{'physical_pages':pages,'status':'partial_success','document':{}}]}),encoding='utf-8')
    monkeypatch.setattr(documents,'_docling_pages',worker)
    monkeypatch.setattr(documents,'_docling_enabled',lambda:True)
    parsed=asyncio.run(documents.parse_pdf(data,'unfamiliar.pdf'))
    assert parsed.sha256==documents.sha256_of(data)
    assert any(c.page==2 and 'Second readable page.' in c.text for c in parsed.chunks)
    assert any('partially completed' in w for w in parsed.raw['parse_warnings'])
    assert parsed.raw['unreadable_pages']==[2]


def test_small_table_keeps_an_atomic_source_passage_and_individual_rows(monkeypatch,tmp_path):
    from app.services import document_worker as worker
    from app.services.documents import DocTable
    from test_document_qa import pdf_bytes
    source=tmp_path/'unfamiliar.pdf';source.write_bytes(pdf_bytes(['A source table.']))
    output=tmp_path/'parsed.json'
    document=SimpleNamespace(export_to_dict=lambda:{})
    converter=SimpleNamespace(convert=lambda path:SimpleNamespace(status=SimpleNamespace(value='success'),document=document))
    table=DocTable(1,'',['Model','Limit'],[{'Model':'A','Limit':'12 bar'},{'Model':'B','Limit':'3 bar'}])
    monkeypatch.setattr(worker,'_get_converter',lambda *args,**kwargs:converter)
    monkeypatch.setattr(worker,'_extract_tables',lambda doc:[table])
    monkeypatch.setattr(worker,'_extract_chunks_and_outline',lambda doc:([],[]))
    worker.convert_pages(str(source),str(output),[1])
    chunks=json.loads(output.read_text(encoding='utf-8'))['chunks']
    assert len(chunks)==3
    assert 'Model: A' in chunks[0]['text'] and 'Model: B' in chunks[0]['text']
    assert chunks[1]['text']=='Model: A | Limit: 12 bar'
    assert chunks[2]['text']=='Model: B | Limit: 3 bar'
    assert {c['page'] for c in chunks}=={1}


def test_split_section_keeps_each_chunks_physical_page_after_batch_mapping(monkeypatch,tmp_path):
    # 22 Nov Apollo re-check: windows of one long section shared provenance dicts, so batch mapping ran twice on them.
    from app.services import document_worker as worker
    from app.services.documents import _CHUNK_CHARS
    from test_document_qa import pdf_bytes
    source=tmp_path/'unfamiliar.pdf';source.write_bytes(pdf_bytes(['One.','Two.','Three.']))
    output=tmp_path/'parsed.json'
    item=SimpleNamespace(text='word '*_CHUNK_CHARS,label='text',prov=[SimpleNamespace(page_no=1)])
    document=SimpleNamespace(texts=[item],export_to_dict=lambda:{})
    converter=SimpleNamespace(convert=lambda path:SimpleNamespace(status=SimpleNamespace(value='success'),document=document))
    monkeypatch.setattr(worker,'_get_converter',lambda *args,**kwargs:converter)
    monkeypatch.setattr(worker,'_extract_tables',lambda doc:[])
    worker.convert_pages(str(source),str(output),[2,3])
    chunks=json.loads(output.read_text(encoding='utf-8'))['chunks']
    assert len(chunks)>1
    assert [(c['page'],[p['page_no'] for p in c['provenance']]) for c in chunks]==[(2,[2])]*len(chunks)


def test_live_evaluation_rejects_an_old_backend_before_sending_questions(monkeypatch, tmp_path):
    import evaluate
    class Client:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, route): return SimpleNamespace(raise_for_status=lambda:None, json=lambda:{'checks':{'api':{'source_sha256':'old-build'}}})
        def stream(self, *args, **kwargs): raise AssertionError('Do not evaluate a stale backend')
    cases = tmp_path/'cases.json'
    cases.write_text(json.dumps([{'id':'unseen-document', 'question':'Explain this', 'expected':'answer'}]))
    report = tmp_path/'report.json'
    monkeypatch.setattr(evaluate.httpx, 'Client', Client)
    assert evaluate.run(cases,report,'http://localhost') == 2
    assert json.loads(report.read_text())['setup_error'] == 'stale_or_unidentified_backend'
    with pytest.raises(ValueError, match='overwrite'):
        evaluate.run(cases,report,'http://localhost')


@pytest.mark.parametrize('total_limit', [False,True])
def test_upload_size_boundary_rejects_before_job_creation(monkeypatch,total_limit):
    from app.api import routes
    from fastapi import HTTPException
    async def idle(): return None
    class File:
        filename='unfamiliar.pdf'
        async def read(self,limit):
            assert limit == 51
            return b'%PDF-' + b'x'*(35 if total_limit else 46)
    async def start(*args,**kwargs): raise AssertionError('Oversized input must not start a job')
    monkeypatch.setattr(routes.job_registry,'running',idle)
    monkeypatch.setattr(routes,'_DOCUMENT_FILE_LIMIT',50)
    monkeypatch.setattr(routes,'_DOCUMENT_BATCH_LIMIT',70)
    monkeypatch.setattr(routes,'_start_document_job',start)
    with pytest.raises(HTTPException) as error:
        asyncio.run(routes.documents_ingest([File(),File()] if total_limit else [File()]))
    assert error.value.status_code == 413


def test_rule_split_across_a_page_keeps_both_halves_within_the_passage_budget():
    """A rule that starts at a page end is returned with its continuation; lower-ranked passages yield the slot."""
    from app.workflows.retrieval import _with_continuations
    def row(index, page, text):
        return {'id': 7, 'chunk_index': index, 'page': page, 'text': text, 'filename': 'manual.pdf', 'status': 'processed',
                'sha256': 'a'*64, 'evidence': '{}', 'section': '', 'rank': 0.0}
    stored = {
        3: row(3, 48, 'HEADER\r\nToday\'s maximum must be at least as high as the higher of today\'s or yesterday\'s\r\n37'),
        4: row(4, 49, 'HEADER\r\nmaximum temperature is displayed as 62, raise it to 64.'),
        9: row(9, 60, 'An unrelated complete sentence.'),
        12: row(12, 70, 'Another complete sentence.'),
    }
    requested = []
    class Conn:
        async def fetch(self, query, ids, indexes):
            requested.append(list(zip(ids, indexes)))
            return [stored[i] for d, i in zip(ids, indexes) if d == 7 and i in stored]
    ranked = [stored[4], stored[9], stored[12]]
    result = asyncio.run(_with_continuations(Conn(), ranked, 12))
    # The missing first half is placed before its continuation; no ranked passage is displaced.
    assert [r['chunk_index'] for r in result] == [3, 4, 9, 12]
    assert requested == [[(7, 3)]]
    # Complete passages need no extra lookup.
    assert asyncio.run(_with_continuations(Conn(), [stored[9], stored[12]], 12)) == [stored[9], stored[12]]
    # A passage ending without a sentence end pulls the next stored chunk after it.
    assert [r['chunk_index'] for r in asyncio.run(_with_continuations(Conn(), [stored[3], stored[9]], 12))] == [3, 4, 9]
    # Same-page windows already overlap, so a same-page neighbour is not added.
    stored[2] = row(2, 48, 'Earlier text on the same page.')
    stored[3] = {**stored[3], 'text': 'continues on this page.'}
    assert [r['chunk_index'] for r in asyncio.run(_with_continuations(Conn(), [stored[3]], 12))] == [3]
    # At most k//4 neighbours are added.
    many = {i: row(i, i, f'part {i} continues') for i in range(20)}
    class Many:
        async def fetch(self, query, ids, indexes):
            return [many[i] for i in indexes if i in many]
    assert len(asyncio.run(_with_continuations(Many(), [many[i] for i in range(1, 20, 3)][:4], 4))) == 5

def _structure2(monkeypatch):
    from app.services import documents
    monkeypatch.setattr(documents, "_chunking", lambda: "structure-2")
    return documents


def test_page_window_1_stays_the_default_passage_unit():
    """WP-10: the candidate is opt-in; default windows are 1,400 characters with 150 overlap and no structure pass."""
    from app.services import documents
    text = "x" * 3000
    assert documents._chunking() == "page-window-1"
    assert documents._page_spans(text) == [(0, 1400, "text"), (1250, 2650, "text"), (2500, 3000, "text")]
    chunk = documents.DocChunk(index=0, text="INTRO\nBody.", page=1, section="", provenance=[{"page_no": 1, "charspan": [0, 11], "origin": "native_text"}])
    parsed = documents.ParsedDocument("m.pdf", "a" * 64, "text", 1, "", "", [], chunks=[chunk])
    documents.structure_document(parsed)
    assert chunk.section == "" and "chunking_version" not in parsed.raw


def test_structure_2_units_are_exact_sentence_aligned_slices(monkeypatch):
    documents = _structure2(monkeypatch)
    body = " ".join(f"Sentence number {i} explains one step of the procedure in plain words." for i in range(60))
    text = f"1.2 Starting the pump\n{body}\n1.3 Stopping the pump\n{body}"
    spans = documents._page_spans(text)
    assert len(spans) > 4 and all(kind == "text" for _, _, kind in spans)
    # No text is lost or repeated, and every unit is an exact slice within the size limit.
    assert " ".join(text[a:b] for a, b, _ in spans).split() == text.split()
    assert all(text[a:b] == text[a:b].strip() for a, b, _ in spans)
    # Units keep the size band (a short page tail joins the unit before it); none is a fragment.
    assert all(documents._UNIT_MIN // 3 <= b - a <= documents._CHUNK_CHARS + documents._UNIT_MIN // 3 for a, b, _ in spans)
    # A unit ends at a sentence end, and a heading stays with the text after it.
    assert all(text[a:b].endswith(".") for a, b, _ in spans)
    assert sum("1.3 Stopping the pump\nSentence number 0" in text[a:b] for a, b, _ in spans) == 1
    # Header-like lines inside a small block do not each open a unit.
    block = "\n".join(["6.3 Operating Conditions", "MIN MAX UNIT", "TMAX", "Supply voltage 4 30 V."] * 6)
    assert len(documents._page_spans(block)) == 1
    # A numbered step is body text, not a heading.
    assert not documents._is_heading("3. Close the valve.") and documents._is_heading("SAFETY WARNINGS")


def test_structure_2_keeps_a_table_whole_or_splits_it_at_row_ends(monkeypatch):
    documents = _structure2(monkeypatch)
    def table(rows):
        lines = "".join(rf"M{i} & {i * 10} Nm & {i} mm \\" + "\n" for i in range(rows))
        return "\\begin{tabular}{lll}\n" + r"\thead{Bolt} & \thead{Torque} & \thead{Size} \\" + "\n" + lines + r"\end{tabular}"
    small = f"Tighten the bolts as listed.\n{table(5)}\nTable 4 Bolt torque\nCheck the seal afterwards."
    spans = documents._page_spans(small)
    assert [kind for _, _, kind in spans] == ["text", "table", "text"]
    a, b, _ = spans[1]
    assert small[a:b].startswith(r"\begin{tabular}") and small[a:b].endswith("Table 4 Bolt torque")
    large = table(300)
    groups = documents._page_spans(large)
    assert len(groups) > 2 and all(kind == "table" for _, _, kind in groups)
    assert " ".join(large[a:b] for a, b, _ in groups).split() == large.split()
    assert all(large[a:b].endswith((r"\\", r"\end{tabular}")) for a, b, _ in groups)
    # Row groups after the first repeat the header as retrieval context, never as quotable text.
    chunks = [documents.DocChunk(index=i, text=large[a:b], page=1, section="", kind="table",
                                 provenance=[{"page_no": 1, "charspan": [a, b], "origin": "native_text"}]) for i, (a, b, _) in enumerate(groups)]
    parsed = documents.ParsedDocument("m.pdf", "a" * 64, "text", 1, "", large, [], chunks=chunks)
    documents.structure_document(parsed)
    assert all(r"\thead{Torque}" in c.section for c in chunks) and r"\thead" not in chunks[1].text
    assert parsed.raw["chunking_version"] == "structure-2"


def test_structure_2_records_heading_paths_and_a_sentence_continued_on_the_next_page(monkeypatch):
    documents = _structure2(monkeypatch)
    def chunk(index, page, text):
        return documents.DocChunk(index=index, text=text, page=page, section="",
                                  provenance=[{"page_no": page, "charspan": [0, len(text)], "origin": "native_text"}])
    first = chunk(0, 1, "# Maintenance\n## Lubrication\nGrease the bearing every 500 hours and then check that the")
    second = chunk(1, 2, "seal is dry. Replace a worn seal at once.")
    parsed = documents.ParsedDocument("m.pdf", "a" * 64, "text", 2, "", "", [], chunks=[first, second])
    documents.structure_document(parsed)
    assert first.section == second.section == "Maintenance > Lubrication"
    assert first.text.endswith("check that the\nseal is dry.") and second.text.startswith("seal is dry.")
    assert [(p["page_no"], p["charspan"]) for p in first.provenance] == [(1, [0, len(first.text) - 13]), (2, [0, 12])]
    # A second pass changes nothing.
    before = (first.text, list(first.provenance), second.text)
    documents.structure_document(parsed)
    assert (first.text, first.provenance, second.text) == before


def test_structure_2_unit_takes_a_same_section_neighbour_as_its_parent_window():
    from app.workflows.retrieval import _with_continuations
    def row(index, section, version):
        return {'id': 7, 'chunk_index': index, 'page': 5, 'text': 'A complete sentence.', 'filename': 'manual.pdf', 'status': 'processed',
                'sha256': 'a'*64, 'evidence': json.dumps({'chunking_version': version}), 'section': section, 'rank': 0.0}
    stored = {1: row(1, 'Other', 'structure-2'), 2: row(2, 'Pump > Start', 'structure-2'), 3: row(3, 'Pump > Start', 'structure-2')}
    class Conn:
        async def fetch(self, query, ids, indexes):
            return [stored[i] for i in indexes if i in stored]
    assert [r['chunk_index'] for r in asyncio.run(_with_continuations(Conn(), [stored[2]], 12))] == [2, 3]
    # page-window-1 passages keep the page-boundary rule only.
    stored = {i: row(i, 'Pump > Start', 'page-window-1') for i in (1, 2, 3)}
    assert [r['chunk_index'] for r in asyncio.run(_with_continuations(Conn(), [stored[2]], 12))] == [2]


def test_vector_queries_order_by_the_indexed_halfvec_expression():
    """WP-11 (D-07): a nearest-neighbour query uses the HNSW index only when it orders by the indexed expression."""
    import re
    from pathlib import Path
    from app.workflows import retrieval
    source = Path(retrieval.__file__).read_text(encoding="utf-8")
    orders = re.findall(r"order by [^\n]*<=>[^\n]*", source)
    assert len(orders) == 4 and all("embedding::halfvec(2048) <=> $1::vector::halfvec(2048)" in order for order in orders)
    schema = (Path(retrieval.__file__).parents[1] / "db/schema.sql").read_text(encoding="utf-8")
    for table in ("document_chunks", "source_records", "okf_documents"):
        assert f"on {table} using hnsw ((embedding::halfvec(2048)) halfvec_cosine_ops)" in schema
    assert source.count("await _knn(conn,") == 4  # Each of them is planned per call.


def test_nearest_neighbour_fetch_forces_a_per_call_plan():
    """WP-11: the cached generic plan ignored the HNSW index, and the default search width missed the recall gate."""
    from contextlib import asynccontextmanager
    from app.workflows.retrieval import _knn
    calls = []
    class Conn:
        @asynccontextmanager
        async def transaction(self):
            calls.append("begin")
            yield
            calls.append("end")
        async def execute(self, sql):
            calls.append(sql)
        async def fetch(self, sql, *args):
            calls.append((sql, args))
            return ["row"]
    assert asyncio.run(_knn(Conn(), "select 1", 2)) == ["row"]
    assert calls == ["begin", "set local plan_cache_mode=force_custom_plan", "set local hnsw.ef_search=100", ("select 1", (2,)), "end"]
    class Pool:
        async def fetch(self, sql, *args):
            return ["pooled"]
    assert asyncio.run(_knn(Pool(), "select 1")) == ["pooled"]
