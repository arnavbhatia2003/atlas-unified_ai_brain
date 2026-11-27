"""Original visual inputs retain custody; controlled responses are not accuracy tests."""
import asyncio
import base64
import hashlib
import io
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from PIL import Image

from app.api import routes
from app.api.routes import ChatRequest
from app.services import document_visuals as visuals
from app.workflows import chat


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Source:
    def __init__(self, data, mime='application/pdf', pages=2):
        self.data, self.mime, self.pages = data, mime, pages
        self.sha = digest(data)
        self.reads = 0

    async def fetchrow(self, *args):
        return {'sha256':self.sha, 'page_count':self.pages, 'mime':self.mime,
                'encoded_size':len(base64.b64encode(self.data)), 'original':base64.b64encode(self.data).decode()}

    async def fetchval(self, *args):
        self.reads += 1
        return base64.b64encode(self.data).decode()


@pytest.fixture(autouse=True)
def memory_available(monkeypatch):
    import psutil
    monkeypatch.setattr(psutil, 'virtual_memory', lambda: SimpleNamespace(available=2*1024**3))


@pytest.mark.parametrize('pages', [
    [{'document_id':2,'page':1}], [{'document_id':1,'page':0}],
    [{'document_id':1,'page':True}], [{'document_id':1,'page':1}]*2,
    [{'document_id':1,'page':i} for i in range(1,6)],
])
def test_visual_request_rejects_ambiguous_or_unselected_pages(pages):
    with pytest.raises(ValueError):
        ChatRequest(message='Explain the diagram.', document_ids=[1], visual_pages=pages)


def test_original_image_keeps_hash_page_and_literal_bytes():
    stream = io.BytesIO()
    Image.new('RGB',(12,12),'white').save(stream, format='PNG')
    source = Source(stream.getvalue(), 'image/png', 1)
    packets = asyncio.run(visuals.prepare_visual_pages(source, [{'document_id':7,'page':1}], [7]))
    packet = next(iter(packets.values()))
    assert packet['source_sha256'] == packet['payload_sha256'] == source.sha
    assert packet['citation'] == 'PDF:7:p1:visual'
    assert base64.b64decode(packet['data']) == source.data
    assert 'data' not in visuals.visual_description(packet)
    assert visuals.visual_content([packet])[1]['mime_type'] == 'image/png'


def test_source_hash_and_memory_checked_before_model_or_large_read(monkeypatch):
    import psutil
    source = Source(b'%PDF-not-a-real-file')
    source.sha = '0'*64
    with pytest.raises(visuals.VisualEvidenceError, match='hash changed'):
        asyncio.run(visuals.prepare_visual_pages(source, [{'document_id':1,'page':1}], [1]))
    source.reads = 0
    monkeypatch.setattr(psutil, 'virtual_memory', lambda: SimpleNamespace(available=511*1024**2))
    with pytest.raises(visuals.VisualEvidenceError, match='Insufficient memory'):
        asyncio.run(visuals.prepare_visual_pages(source, [{'document_id':1,'page':1}], [1]))
    assert source.reads == 0


def test_original_pdf_pages_are_subset_in_isolated_process():
    import pypdfium2 as pdfium
    original = pdfium.PdfDocument.new()
    for width in (123,456):
        original.new_page(width,200).close()
    stream = io.BytesIO()
    original.save(stream)
    original.close()
    source = Source(stream.getvalue())
    packets = asyncio.run(visuals.prepare_visual_pages(source, [{'document_id':9,'page':2}], [9]))
    packet = next(iter(packets.values()))
    assert packet['source_sha256'] == source.sha and packet['physical_page'] == 2
    with pdfium.PdfDocument(base64.b64decode(packet['data'])) as subset:
        assert len(subset) == 1
        page = subset[0]
        assert page.get_width() == 456
        page.close()
    # The derived PNG is transport only: custody, citation and the model-visible description stay on the PDF page.
    from PIL import Image
    with Image.open(io.BytesIO(base64.b64decode(packet['page_image']))) as image:
        assert image.format == 'PNG' and abs(image.width - 456*visuals.RENDER_DPI/72) <= 1
    assert packet['payload_sha256'] == hashlib.sha256(base64.b64decode(packet['data'])).hexdigest()
    assert 'page_image' not in visuals.visual_description(packet) and packet['page_image'] not in json.dumps(visuals.visual_description(packet))
    block = visuals.visual_content([packet])[1]
    assert block['mime_type'] == 'application/pdf' and block['extras']['atlas_page_image']['mime_type'] == 'image/png'


def _text_pdf():
    # Minimal one-page PDF with a native text layer; PDFium rebuilds the missing xref.
    content = b'BT /F1 24 Tf 20 100 Td (Gauge 12) Tj ET'
    return (b'%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n'
            b'3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>endobj\n'
            b'4 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n'
            + b'5 0 obj<</Length ' + str(len(content)).encode() + b'>>stream\n' + content + b'\nendstream endobj\ntrailer<</Root 1 0 R>>\n%EOF')


def test_scanned_page_gets_turned_copies_and_text_page_does_not():
    import pypdfium2 as pdfium
    scan = pdfium.PdfDocument.new()
    scan.new_page(300, 200).close()
    stream = io.BytesIO()
    scan.save(stream)
    scan.close()
    packet = next(iter(asyncio.run(visuals.prepare_visual_pages(Source(stream.getvalue(), pages=1), [{'document_id':3,'page':1}], [3])).values()))
    with Image.open(io.BytesIO(base64.b64decode(packet['page_image']))) as page:
        size = page.size
    for copy in packet['page_image_rotations']:
        with Image.open(io.BytesIO(base64.b64decode(copy))) as turned:
            assert turned.size == size[::-1]
    description = visuals.visual_description(packet)
    assert description['derived_rotations'] == ['cw90', 'ccw90'] and 'page_image_rotations' not in description
    assert packet['payload_sha256'] == hashlib.sha256(base64.b64decode(packet['data'])).hexdigest()
    text = next(iter(asyncio.run(visuals.prepare_visual_pages(Source(_text_pdf(), pages=1), [{'document_id':4,'page':1}], [4])).values()))
    assert 'page_image' in text and 'page_image_rotations' not in text and 'derived_rotations' not in text


def test_turned_copies_never_reject_a_selection_that_fits(monkeypatch):
    image = base64.b64encode(b'p'*(visuals.MAX_VISUAL_BYTES//2)).decode()
    async def pages(data, selected):
        return [{'physical_page': 1, 'data': base64.b64encode(b'%PDF-small').decode(), 'mime_type': 'application/pdf',
                 'estimated_tokens': 32768, 'image': image, 'rotations': [image, image]}]
    monkeypatch.setattr(visuals, '_pdf_pages', pages)
    packet = next(iter(asyncio.run(visuals.prepare_visual_pages(Source(b'%PDF-original'), [{'document_id':1,'page':1}], [1])).values()))
    assert 'page_image_rotations' not in packet and packet['derived_notice'] == visuals.ROTATIONS_OMITTED


def test_nvidia_receives_turned_copies_after_the_page_with_a_note():
    from langchain_core.messages import HumanMessage
    from app.services.llm import provider_messages
    packet = visuals._packet(1, 'a'*64, 2, b'%PDF-page', 'application/pdf', 32768, 'UA==')
    packet.update(page_image_rotations=['Q1c=', 'Q0NX'], derived_rotations=['cw90', 'ccw90'])
    blocks = provider_messages('nvidia', [HumanMessage(content=visuals.visual_content([packet]))])[0].content
    assert [b['type'] for b in blocks] == ['text', 'image_url', 'text', 'image_url', 'image_url']
    assert [b['image_url']['url'].rsplit(',', 1)[1] for b in blocks if b['type'] == 'image_url'] == ['UA==', 'Q1c=', 'Q0NX']
    assert 'cite the original page' in blocks[2]['text'] and 'Q1c=' not in blocks[0]['text']
    google = provider_messages('google_genai', [HumanMessage(content=visuals.visual_content([packet]))])[0].content
    assert [b['type'] for b in google] == ['text', 'file']


def test_rendered_page_images_share_the_size_cap(monkeypatch):
    big = base64.b64encode(b'p'*(visuals.MAX_VISUAL_BYTES+1)).decode()
    async def pages(data, selected):
        return [{'physical_page': 1, 'data': base64.b64encode(b'%PDF-small').decode(), 'mime_type': 'application/pdf', 'estimated_tokens': 32768, 'image': big}]
    monkeypatch.setattr(visuals, '_pdf_pages', pages)
    with pytest.raises(visuals.VisualEvidenceError, match='exceed 8 MiB'):
        asyncio.run(visuals.prepare_visual_pages(Source(b'%PDF-original'), [{'document_id':1,'page':1}], [1]))


def test_cancel_page_preparation_kills_and_reaps_child(monkeypatch):
    async def run():
        entered = asyncio.Event()
        class Process:
            pid, returncode = 123, None
            reaped = False
            async def communicate(self, data):
                entered.set()
                await asyncio.Event().wait()
            def kill(self):
                self.returncode = -1
            async def wait(self):
                self.reaped = True
        process = Process()
        async def create(*args, **kwargs):
            return process
        monkeypatch.setattr(asyncio, 'create_subprocess_exec', create)
        job = asyncio.create_task(visuals._pdf_pages(b'%PDF', [1]))
        await entered.wait()
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        assert process.returncode == -1 and process.reaped
    asyncio.run(run())


def test_visual_reference_cannot_invent_quote_hash_or_physical_page():
    packet = visuals._packet(8, 'a'*64, 3, b'%PDF-original', 'application/pdf')
    support = {'kind':'visual', **{key:packet[key] for key in ('citation','source_sha256','payload_sha256','physical_page')}}
    payload = {'answerable':True, 'claims':[{'text':'A diagram relation.', 'support':[support]}]}
    answer, claims = chat._validate_claims(payload, {}, {packet['id']:packet})
    assert packet['citation'] in answer and 'quote' not in claims[0]['support'][0]
    for key, value in [('physical_page',4), ('payload_sha256','b'*64), ('quote','invented text')]:
        with pytest.raises(ValueError):
            chat._validate_claims({'answerable':True, 'claims':[{'text':'A relation.', 'support':[{**support,key:value}]}]}, {}, {packet['id']:packet})


def test_visual_draft_and_isolated_reviewer_receive_original_bytes(monkeypatch):
    packet = visuals._packet(8,'a'*64,3,b'%PDF-original','application/pdf')
    calls, events = [], []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            calls.append(messages)
            file = next(block for block in messages[-1].content if block['type'] == 'file')
            assert base64.b64decode(file['base64']) == b'%PDF-original'
            schema = kwargs['response_format']['json_schema']
            if schema['name'] == 'ClaimAnswer':
                data = {'answerable':True,'claims':[{'text':'A diagram relation.','evidence':[packet['id']]}]}
            elif schema['name'] == 'ClaimSupport':
                data = {'verdicts':[{'index':0,'difference':'none','supported':True,'reason':'controlled test'}]}
            else:
                data = {'requirements':[{'fact':'A diagram relation.','evidence':[packet['id']],'covered':True}]}
            return SimpleNamespace(content=json.dumps(data))
    monkeypatch.setattr(chat,'get_answer_model',lambda:Model())
    monkeypatch.setattr(chat,'get_fast_chat_model',lambda:Model())  # Page checks are fast-role work (WP-06).
    monkeypatch.setattr(chat,'emit',lambda step,message,**data:events.append({'step':step,**data}))
    answer = asyncio.run(chat._stream_grounded_answer('','','', question='What does the arrow show?',visuals={packet['id']:packet}))
    assert answer == ''  # Invalid text-evidence type must fail before inference.
    assert not calls
    answer = asyncio.run(chat._stream_grounded_answer('','',{}, question='What does the arrow show?',visuals={packet['id']:packet}))
    assert 'A diagram relation.' in answer and len(calls) == 3
    assert 'data' not in json.dumps([e for e in events if e['step']=='answer_evidence'])


def test_visual_prompts_correct_premises_state_directions_and_judge_facts_not_wording(monkeypatch):
    # Regression (T09, 22 Nov live run): the draft accepted a false "below" premise and answered "adjacent" for a requested
    # direction; the claim check rejected correct arrow claims over label wording and the word "reverse". Prompt contract only.
    packet = visuals._packet(8,'a'*64,3,b'%PDF-original','application/pdf')
    prompts = {}
    class Model:
        async def ainvoke(self, messages, **kwargs):
            name = kwargs['response_format']['json_schema']['name']
            prompts[name] = messages[0].content
            if name == 'ClaimAnswer':
                return SimpleNamespace(content=json.dumps({'answerable':True,'claims':[{'text':'A relation.','evidence':[packet['id']]}]}))
            if name == 'ClaimSupport':
                return SimpleNamespace(content=json.dumps({'verdicts':[{'index':0,'difference':'none','supported':True,'reason':'controlled'}]}))
            return SimpleNamespace(content=json.dumps({'requirements':[{'fact':'A relation.','evidence':[packet['id']],'covered':True}]}))
    monkeypatch.setattr(chat,'get_answer_model',lambda:Model())
    monkeypatch.setattr(chat,'get_fast_chat_model',lambda:Model())
    monkeypatch.setattr(chat,'emit',lambda *args,**kwargs:None)
    asyncio.run(chat._stream_grounded_answer('','',{}, question='What is below the item?',visuals={packet['id']:packet}))
    assert 'assumes a position, value or item that the sources contradict' in prompts['ClaimAnswer']
    assert '"adjacent" or "near" does not answer it' in prompts['ClaimAnswer']
    # Holdout development evidence (24 Nov): a false numeric premise was adopted and partial facts passed the checklist.
    assert 'compare every number the question states as a fact about the sources' in prompts['ClaimAnswer']
    assert "'or' alternative" in prompts['ClaimAnswer'] and "alternative joined by 'or'" in prompts['AnswerCoverage']
    assert 'premises lists each number the question states' in prompts['AnswerCoverage']
    # Development evidence (25 Nov, part 4): the checklist accepted answers that omitted a source's missing example for
    # a named case and a carried-over value relation; the checklist reply was not retained, so the cause is unknown.
    assert 'list that absence as a part' in prompts['AnswerCoverage'] and 'Parts are not limited to what a span states' in prompts['AnswerCoverage']
    assert 'carried over from, copied from or equal to another entry, is its own part' in prompts['AnswerCoverage']
    assert 'carried over from, copied ' in prompts['ClaimAnswer'] and "'a ÷ b = n remainder r'" in prompts['ClaimAnswer']
    assert 'a value or code the question asks for, are not premises' in prompts['AnswerCoverage']
    assert 'printed numbering order' in prompts['ClaimSupport'] and 'a reversal is never a wording difference' in prompts['ClaimSupport']
    assert "'reverse', is not itself a direction" in prompts['ClaimSupport']
    # Text-only claim checks keep the strict prompt: no visual position or wording leniency.
    monkeypatch.setattr(chat,'get_fast_chat_model',lambda:Model())
    requests,_ = chat._prepare_claim_checks([{'text':'A rule.','support':[{'citation':'1','kind':'text'}]}],{'1':'A rule.'},'',{})
    text_prompt = requests[0][1][0].content
    assert 'wording_only' not in text_prompt and 'printed numbering order' not in text_prompt
    assert 'Reject a condition made unconditional' in text_prompt


@pytest.mark.parametrize('difference, supported, passes', [
    ('spatial_or_direction', True, False),  # 23 Nov live run: a reversed pin direction was accepted.
    ('wording_only', False, True),  # 23 Nov live run: correct arrow claims were rejected over label spacing.
    ('value_unit_or_condition', True, False),
    ('none', False, False),
])
def test_visual_claim_check_server_decides_from_reported_difference(monkeypatch, difference, supported, passes):
    page = visuals._packet(8, 'a'*64, 3, b'%PDF-original', 'application/pdf')
    support = {'kind': 'visual', **{key: page[key] for key in ('citation', 'source_sha256', 'payload_sha256', 'physical_page')}}
    claims = [{'text': 'Pin 2 is below pin 1.', 'support': [support]}]

    async def review(requests, **kwargs):
        verdict = requests[0][2]['response_format']['json_schema']['schema']['$defs']['_ClaimVerdict']
        assert verdict['required'] == ['index', 'difference', 'supported', 'reason']
        assert 'spatial_or_direction' in verdict['properties']['difference']['enum']
        return [{'verdicts': [{'index': 0, 'difference': difference, 'supported': supported, 'reason': 'Controlled'}]}]

    monkeypatch.setattr(chat, 'get_answer_model', object)
    monkeypatch.setattr(chat, 'get_fast_chat_model', object)
    monkeypatch.setattr(chat, '_run_source_requests', review)
    monkeypatch.setattr(chat, 'emit', lambda *args, **kwargs: None)
    issues = asyncio.run(chat._check_claim_support(claims, {}, visuals={page['id']: page}))
    assert (issues == []) is passes
    # Text-only claims keep the model's boolean and have no difference field or wording leniency.
    requests, _ = chat._prepare_claim_checks([{'text': 'A rule.', 'support': [{'citation': '1'}]}], {'1': 'A rule.'}, '', {})
    assert 'difference' not in requests[0][2]['response_format']['json_schema']['schema']['$defs']['_ClaimVerdict']['properties']


@pytest.mark.parametrize('cited', ['text', 'other_page', 'required_page'])
def test_visual_coverage_cannot_borrow_an_unreviewed_original(monkeypatch, cited):
    required = visuals._packet(8, 'a'*64, 3, b'%PDF-required', 'application/pdf')
    other = visuals._packet(8, 'a'*64, 4, b'%PDF-other', 'application/pdf')
    pages = {page['id']: page for page in (required, other)}
    support = {'citation': 'p1', 'quote': 'Connection direction'}
    if cited != 'text':
        page = required if cited == 'required_page' else other
        support = {'kind': 'visual', **{key: page[key] for key in ('citation', 'source_sha256', 'payload_sha256', 'physical_page')}}

    async def review(requests, **kwargs):
        assert [request[3] for request in requests] == ['ClaimSupport', 'AnswerCoverage']
        return [
            {'verdicts': [{'index': 0, 'supported': True, 'reason': 'Controlled verdict', **({'difference': 'none'} if cited != 'text' else {})}]},
            {'requirements': [{'fact': 'Connection direction', 'evidence': [required['id']], 'covered': True}]},
        ]

    monkeypatch.setattr(chat, 'get_answer_model', object)
    monkeypatch.setattr(chat, 'get_fast_chat_model', object)
    monkeypatch.setattr(chat, '_run_source_requests', review)
    issues = asyncio.run(chat._check_claim_support([{'text': 'Connection direction', 'support': [support]}],
        {'p1': 'Connection direction'}, 'What does the diagram show?', visuals=pages))
    if cited == 'required_page':
        assert issues == []
    else:
        assert len(issues) == 1
        assert issues[0]['source_fragments'][0]['span_id'] == required['id']
        assert 'data' not in issues[0]['source_fragments'][0]


def test_rejected_visual_claim_fails_visibly_after_one_correction(monkeypatch):
    # Controlled verdicts: this checks the pipeline, not whether a model detects a reversed arrow.
    cited = visuals._packet(8, 'a'*64, 3, b'%PDF-cited', 'application/pdf')
    other = visuals._packet(8, 'a'*64, 4, b'%PDF-other', 'application/pdf')
    pages = {page['id']: page for page in (cited, other)}
    names, events = [], []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            name = kwargs['response_format']['json_schema']['name']
            names.append(name)
            files = [base64.b64decode(b['base64']) for b in messages[-1].content if b['type'] == 'file']
            if name == 'ClaimAnswer':
                data = {'answerable':True,'claims':[{'text':'Flow runs from the tank to the pump.','evidence':[cited['id']]}]}
            elif name == 'ClaimSupport':
                assert files == [b'%PDF-cited']  # The reviewer sees only the cited original page.
                data = {'verdicts':[{'index':0,'difference':'spatial_or_direction','supported':False,'reason':'The arrow points from the pump to the tank.'}]}
            else:
                data = {'requirements':[{'fact':'Flow direction','evidence':[cited['id']],'covered':True}]}
            return SimpleNamespace(content=json.dumps(data))
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Model())
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: Model())
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step':step, 'message':message, **data}))
    answer = asyncio.run(chat._stream_grounded_answer('', '', {}, question='Which way does the arrow show flow?', visuals=pages))
    assert answer == ''
    # The unchanged second draft keeps its isolated rejection without a second check; coverage reruns.
    assert names.count('ClaimAnswer') == 2 and names.count('ClaimSupport') == 1 and names.count('AnswerCoverage') == 2
    assert not [e for e in events if e['step'] in ('answer_evidence', 'token')]
    final = [e for e in events if e['step'] == 'answer_validation'][-1]
    assert final['message'].startswith('Answer unavailable')
    assert final['validation_issues'] == [{'claim':0, 'error':'Original-page difference spatial_or_direction: The arrow points from the pump to the tank.'}]
    assert 'tank to the pump' not in json.dumps(events)


def test_original_link_rejects_stale_source_revision(monkeypatch):
    class Pool:
        def acquire(self):
            return self
        async def __aenter__(self):
            return Source(b'%PDF-original')
        async def __aexit__(self,*args):
            pass
    monkeypatch.setattr(routes,'get_pool',lambda:Pool())
    with pytest.raises(HTTPException) as error:
        asyncio.run(routes.document_file(1,'0'*64))
    assert error.value.status_code == 409


@pytest.mark.parametrize('mime', ['application/pdf','image/png','image/jpeg'])
def test_original_link_serves_same_hashed_upload_bytes(monkeypatch, mime):
    import asyncpg
    from uuid import uuid4
    from app.config import get_settings
    async def run():
        pool = await asyncpg.create_pool(get_settings().database_url,min_size=1,max_size=2)
        monkeypatch.setattr(routes,'get_pool',lambda:pool)
        data = uuid4().bytes
        sha = digest(data)
        raw = {'source_mime':mime,'original_pdf_b64':base64.b64encode(data).decode()}
        if mime.startswith('image/'):
            raw['original_image_b64'] = raw['original_pdf_b64']
            raw['original_pdf_b64'] = base64.b64encode(b'converted-view').decode()
        id = None
        try:
            async with pool.acquire() as conn:
                id = await conn.fetchval("insert into document_parses(system,filename,sha256,parsed) values('original-test','source',$1,$2) returning id",sha,json.dumps({'raw':raw}))
            response = await routes.document_file(id,sha)
            assert response.body == data and response.media_type == mime
            async with pool.acquire() as conn:
                await conn.execute("update document_parses set sha256=$2 where id=$1",id,'0'*64)
            with pytest.raises(HTTPException) as error:
                await routes.document_file(id,'0'*64)
            assert error.value.status_code == 409
        finally:
            if id:
                async with pool.acquire() as conn:
                    await conn.execute('delete from document_parses where id=$1',id)
            await pool.close()
    asyncio.run(run())
