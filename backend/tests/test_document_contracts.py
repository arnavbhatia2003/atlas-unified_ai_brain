"""Regressions for real manuals, instance identity, and changed source records."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from app.engine.resolution import SourceRecord, resolve
from app.services.doc_extract import _ie_chunk, _mention_to_record, _records_from_tables
from app.services.documents import DocChunk, DocTable, ParsedDocument, _extract_chunks_and_outline


@pytest.fixture(autouse=True)
def isolate_source_span_unit_checks(monkeypatch):
    # Literal-source tests isolate the separate, fallible semantic checker.
    from app.workflows import chat
    async def checked(*args, **kwargs): return []
    monkeypatch.setattr(chat, "_check_claim_support", checked)


def claim_response(payload, messages):
    from app.services.evidence import normalized_quote
    catalogue = json.loads(messages[1].content.split("Evidence catalogue (source data):\n", 1)[1].split("\n\nCorrection feedback", 1)[0])
    selected = []
    for support in payload.get("support", []):
        span_id = next((key for key, span in catalogue.items() if span["citation"] == support["citation"] and normalized_quote(support["quote"]) in normalized_quote(span["text"])), "unknown-span")
        selected.append(span_id)
    return json.dumps({"answerable": payload["answerable"], "claims": [{"text": payload["answer"], "evidence": selected}] if payload["answerable"] else []})


def parsed(sha="a" * 64):
    return ParsedDocument("manual.pdf", sha, "test", 2, "Manual", "", [])


def test_identifier_table_extracts_without_crashing_and_versions_keep_distinct_mentions():
    a, b = parsed(), parsed("b" * 64)
    for p in (a, b):
        p.tables = [DocTable(2, "Equipment", ["serial_number"], [{"serial_number": "SN-123456"}])]
    ra, rb = _records_from_tables(a), _records_from_tables(b)
    assert ra[0]["serial_number"] == "SN-123456"
    assert ra[0]["_page"] == 2
    assert ra[0]["record_id"] != rb[0]["record_id"]


def test_repeated_literal_document_serials_keep_identity_evidence():
    from app.services.pipeline import normalize_records
    from app.engine.schema_discovery import discover_schema
    records = [{"record_id":str(i),"_source":"document","serial_number":"SN-123456","description":"Installed pump"} for i in range(4)]
    normalized = normalize_records("document",records,discover_schema(records))
    assert all(r.identifiers.get("serial_number") == ["SN-123456"] for r in normalized)


def test_pinout_and_reference_tables_do_not_create_installed_assets():
    p = parsed()
    p.tables = [DocTable(2, "Pinout", ["Pin", "Function"], [{"Pin": "11", "Function": "MOSI"}])]
    assert _records_from_tables(p) == []
    p.chunks = [DocChunk(0, "Arduino UNO R3 is a product model.", 1, "")]
    assert _mention_to_record(p, p.chunks[0], 0, {"asset": "Arduino UNO R3", "entity_kind": "equipment_model"}) is None
    assert _mention_to_record(p, p.chunks[0], 0, {"asset": "invented pump", "entity_kind": "physical_instance"}) is None


def test_docling_blank_items_and_page_changes_keep_provenance():
    def item(text, page):
        return SimpleNamespace(text=text, label="text", prov=[SimpleNamespace(page_no=page)])
    chunks, _ = _extract_chunks_and_outline(SimpleNamespace(texts=[item("", 1), item("First page fact.", 1), item("Second page fact.", 2)]))
    assert [(c.page,c.text) for c in chunks] == [(1,"First page fact."),(2,"Second page fact.")]


def test_docling_picture_children_retain_ocr_without_generated_descriptions():
    from docling_core.types.doc import BoundingBox, ContentLayer, DocItemLabel, DoclingDocument, ProvenanceItem
    from docling_core.types.doc.common.annotations import DescriptionAnnotation
    doc = DoclingDocument(name='synthetic-picture-source')
    def provenance():
        return ProvenanceItem(page_no=2, bbox=BoundingBox(l=10, t=10, r=200, b=40), charspan=(0, 10))
    picture = doc.add_picture(prov=provenance(), annotations=[
        DescriptionAnnotation(text='GENERATED_DESCRIPTION_MUST_NOT_BECOME_A_QUOTE', provenance='test-model')])
    label = doc.add_text(label=DocItemLabel.TEXT, text='INLET-0042', parent=picture, prov=provenance())
    doc.add_text(label=DocItemLabel.TEXT, text='Rated pressure: 35 bar', parent=picture, prov=provenance())
    doc.add_text(label=DocItemLabel.TEXT, text='HIDDEN_NOTE', parent=picture,
                 content_layer=ContentLayer.NOTES, prov=provenance())
    before = doc.export_to_dict()
    assert label.self_ref not in {item.self_ref for item, _ in doc.iterate_items()}
    chunks, _ = _extract_chunks_and_outline(doc)
    text = '\n'.join(c.text for c in chunks)
    assert 'INLET-0042' in text and 'Rated pressure: 35 bar' in text
    assert 'GENERATED_DESCRIPTION' not in text and 'HIDDEN_NOTE' not in text
    assert {c.page for c in chunks} == {2}
    assert any(p['item'] == label.self_ref and p['page_no'] == 2 for c in chunks for p in c.provenance)
    assert doc.export_to_dict() == before


def test_docling_furniture_retains_revision_pages_without_changing_body_headings():
    from docling_core.types.doc import BoundingBox, ContentLayer, DocItemLabel, DoclingDocument, ProvenanceItem
    doc=DoclingDocument(name="synthetic-source-layers")
    def add(text,label,page,layer=ContentLayer.BODY):
        return doc.add_text(label=label,text=text,content_layer=layer,
            prov=ProvenanceItem(page_no=page,bbox=BoundingBox(l=5,t=5,r=240,b=25),charspan=(0,len(text))))
    header=add("Manual AB-007 Revision C",DocItemLabel.PAGE_HEADER,1,ContentLayer.FURNITURE)
    add("Procedure",DocItemLabel.SECTION_HEADER,1)
    add("Isolate supply before removing the cover.",DocItemLabel.TEXT,1)
    footer=add("Revised 2025-09-17",DocItemLabel.PAGE_FOOTER,1,ContentLayer.FURNITURE)
    add("Do not reconnect until the cover is secured.",DocItemLabel.TEXT,2)
    add("Unreviewed speaker note",DocItemLabel.TEXT,2,ContentLayer.NOTES)
    add("Invisible overlay",DocItemLabel.TEXT,2,ContentLayer.INVISIBLE)
    before=doc.export_to_dict()
    assert header.self_ref not in {item.self_ref for item,_ in doc.iterate_items()}
    chunks,outline=_extract_chunks_and_outline(doc)
    metadata=[c for c in chunks if c.kind=="document_metadata"]
    assert [(c.page,c.text,c.section) for c in metadata]==[(1,header.text,""),(1,footer.text,"")]
    assert [c.provenance[0]["item"] for c in metadata]==[header.self_ref,footer.self_ref]
    assert all(c.provenance[0]["bbox"] and c.provenance[0]["page_no"]==1 for c in metadata)
    assert outline==["Procedure"] and all(c.section=="Procedure" for c in chunks if c.kind=="text")
    assert [c.page for c in chunks if c.kind=="text"]==[1,2]
    assert "speaker note" not in " ".join(c.text for c in chunks) and "Invisible overlay" not in " ".join(c.text for c in chunks)
    assert [c.index for c in chunks]==list(range(len(chunks))) and doc.export_to_dict()==before


@pytest.mark.parametrize("response", ['not json', '{"mentions": null}', '{"mentions":["bad"]}'])
def test_invalid_extraction_is_an_error_not_a_cached_zero(response):
    class Model:
        async def ainvoke(self, messages, **kwargs): return SimpleNamespace(content=response)
    with pytest.raises(ValueError): asyncio.run(_ie_chunk(Model(), "A passage"))


def test_extraction_provider_outage_propagates():
    class Model:
        async def ainvoke(self, messages, **kwargs): raise ConnectionError("Unavailable")
    with pytest.raises(ConnectionError): asyncio.run(_ie_chunk(Model(), "A passage"))


@pytest.mark.parametrize("field,values", [("entity_kind", ["physical_instance","functional_position"]),("identity_namespace",["plant-a","plant-b"])])
def test_shared_serial_cannot_override_explicit_identity_scope(field, values):
    records = [SourceRecord(record_id=str(i),system="test",identifiers={"serial_number":["SN-123456"]},**{field:v}) for i,v in enumerate(values)]
    result = resolve(records)
    assert len(result.clusters) == 2
    assert result.review_items[0].kind == "identity_scope"


def test_scope_guard_survives_an_unspecified_transitive_bridge():
    records = [SourceRecord(record_id=str(i),system="test",identity_namespace=v,identifiers={"serial_number":["SN-123456"]}) for i,v in enumerate(["plant-a","","plant-b"])]
    result = resolve(records)
    assert not any({"0","2"}.issubset(c.members) for c in result.clusters)


def test_manual_counts_are_not_asset_inventory_questions():
    from app.workflows.chat import _OVERVIEW_PAT
    assert not _OVERVIEW_PAT.search("How many digital pins does the UNO R3 have?")
    assert _OVERVIEW_PAT.search("How many assets do we have?")


@pytest.mark.parametrize("model", ["nvidia/nemotron-3-super-120b-a12b", "nvidia/nemotron-3.5-super-vl-120b-a12b"])
def test_nemotron_3_disables_reasoning_with_request_parameter(monkeypatch, model):
    from app.services import llm
    monkeypatch.setattr(llm, "ChatNVIDIA", lambda **kwargs: kwargs)
    monkeypatch.setattr(llm, "get_rate_limiter", lambda: None)
    payload = llm._build(model, 0)
    assert payload["model_kwargs"]["chat_template_kwargs"]["enable_thinking"] is False


def test_truncated_json_answer_is_not_accepted(monkeypatch):
    from app.workflows import chat
    class Model:
        async def ainvoke(self, messages, **kwargs):
            assert kwargs["response_format"]["type"] == "json_schema"
            return SimpleNamespace(content='{"answerable":true,"answer":"Incomplete","citations":["PDF:1:p1:c0"]}',response_metadata={"finish_reason":"length"})
    monkeypatch.setattr(chat,"get_answer_model",lambda:Model())
    monkeypatch.setattr(chat,"resilient",lambda m:m)
    monkeypatch.setattr(chat,"emit",lambda *args,**kwargs:None)
    assert asyncio.run(chat._stream_grounded_answer("","",{"PDF:1:p1:c0":"Inspection interval is 17 days."})) == ""


def test_changed_records_keep_previous_payload_and_clear_stale_enrichment():
    from app.config import get_settings
    from app.services.pipeline import store_source_delta
    import asyncpg
    from pydantic import ValidationError
    async def scenario():
        try:
            conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        except (OSError, ValidationError):
            pytest.skip("Local Postgres unavailable")
        transaction = conn.transaction()
        await transaction.start()
        try:
            system = "__test_revision_contract__"
            old = {"record_id":"r1","description":"Before"}
            new = {**old,"description":"After"}
            assert (await store_source_delta(conn,{system:[old]}))["new"] == 1
            await conn.execute("insert into operational_extractions(record_id,payload) values($1,'{}')",system+":r1")
            assert (await store_source_delta(conn,{system:[new]}))["updated"] == 1
            assert (await store_source_delta(conn,{system:[new]}))["skipped"] == 1
            previous = await conn.fetchval("select r.raw_json from source_record_revisions r join source_records s on s.id=r.source_record_id where s.system=$1",system)
            assert json.loads(previous)["description"] == "Before"
            assert not await conn.fetchval("select exists(select 1 from operational_extractions where record_id=$1)",system+":r1")
        finally:
            await transaction.rollback()
            await conn.close()
    asyncio.run(scenario())


def test_document_embeddings_do_not_write_into_a_reindexed_passage(monkeypatch):
    import threading
    import asyncpg
    from app import config
    from app.services import document_index, embeddings

    db_url = config.get_settings().database_url
    monkeypatch.setattr(config, 'get_settings', lambda: SimpleNamespace(embeddings_enabled=True, embedding_model='fixture'))
    started, release = threading.Event(), threading.Event()
    supplied = []

    def embed(inputs):
        supplied.extend(inputs)
        started.set()
        assert release.wait(5)
        return [[0.5] * 2048]

    monkeypatch.setattr(embeddings, 'get_embedding_client', lambda: SimpleNamespace(embed=embed))

    async def scenario():
        async with asyncpg.create_pool(db_url, min_size=1, max_size=2) as pool:
            async with pool.acquire() as conn:
                doc = await conn.fetchval("insert into document_parses(system,filename,sha256,parsed) values('fixture','changed.pdf',$1,'{}') returning id", '7' * 64)
                await conn.execute("insert into document_chunks(document_id,chunk_index,page,section,text,evidence) values($1,0,1,'Old heading','Limit is 4 V',$2::jsonb)", doc, json.dumps({'index_version': 'old'}))
            task = asyncio.create_task(document_index.index_document_embeddings(pool, doc))
            try:
                assert await asyncio.to_thread(started.wait, 5)
                async with pool.acquire() as conn:
                    await conn.execute("update document_chunks set section='New heading', evidence=$2::jsonb where document_id=$1", doc, json.dumps({'index_version': 'new'}))
                release.set()
                assert await task == 'incomplete'
                async with pool.acquire() as conn:
                    assert await conn.fetchval('select embedding is null from document_chunks where document_id=$1', doc)
                assert await document_index.index_document_embeddings(pool, doc) == 'ready'
                assert supplied == ['Section: Old heading\nLimit is 4 V', 'Section: New heading\nLimit is 4 V']
            finally:
                release.set()
                if not task.done():
                    await task
                async with pool.acquire() as conn:
                    await conn.execute('delete from document_parses where id=$1', doc)

    asyncio.run(scenario())


def test_rejected_embedding_input_is_isolated_recorded_and_not_resent(monkeypatch):
    import asyncpg
    from app import config
    from app.services import document_index, embeddings

    db_url = config.get_settings().database_url
    monkeypatch.setattr(config, 'get_settings', lambda: SimpleNamespace(embeddings_enabled=True, embedding_model='fixture'))
    calls = []
    outage = []

    def embed(inputs):
        calls.append(len(inputs))
        if outage and len(inputs) == 2:
            return None
        if any('screened' in text for text in inputs):
            raise embeddings.EmbeddingRejected('rejected')
        return [[0.5] * 2048 for _ in inputs]

    monkeypatch.setattr(embeddings, 'get_embedding_client', lambda: SimpleNamespace(embed=embed))

    async def scenario():
        async with asyncpg.create_pool(db_url, min_size=1, max_size=2) as pool:
            async with pool.acquire() as conn:
                doc = await conn.fetchval("""insert into document_parses(system,filename,sha256,parsed)
                    values('fixture','screened.pdf',$1,'{"raw":{"parse_warnings":["Native text only"]}}') returning id""", '6' * 64)
                await conn.executemany("insert into document_chunks(document_id,chunk_index,page,text) values($1,$2,$3,$4)",
                    [(doc, i, 1 + i // 2, 'screened text' if i == 5 else f'Passage {i}') for i in range(8)])
            try:
                # A service failure inside the isolation keeps the half that already embedded.
                outage.append(True)
                assert await document_index.index_document_embeddings(pool, doc) == 'incomplete'
                assert calls == [8, 4, 2]
                async with pool.acquire() as conn:
                    assert await conn.fetchval("select count(*) from document_chunks where document_id=$1 and embedding is not null", doc) == 4
                    assert await conn.fetchval("select parsed->'raw'->>'semantic_index' from document_parses where id=$1", doc) == 'incomplete'
                outage.clear()
                calls.clear()
                assert await document_index.index_document_embeddings(pool, doc) == 'ready_except_rejected'
                # The rerun sends only 4-7; passage 4 succeeds, so 5 is inferred rejected without a call.
                assert calls == [4, 2, 1, 2]
                async with pool.acquire() as conn:
                    rows = await conn.fetch("select chunk_index, embedding is not null as v, evidence->>'embedding_rejected' as r from document_chunks where document_id=$1 order by 1", doc)
                    warnings = json.loads(await conn.fetchval("select parsed->'raw'->'parse_warnings' from document_parses where id=$1", doc))
                assert [(r['v'], r['r']) for r in rows] == [(i != 5, 'fixture' if i == 5 else None) for i in range(8)]
                assert warnings == ['Native text only', 'Semantic index: 1 passage(s) on page(s) 3 were rejected by the embedding provider (HTTP 422, fixture); they are searchable by keyword only']
                # A rerun neither resends the rejected passage nor duplicates the warning.
                calls.clear()
                assert await document_index.index_document_embeddings(pool, doc) == 'ready_except_rejected' and calls == []
                async with pool.acquire() as conn:
                    assert len(json.loads(await conn.fetchval("select parsed->'raw'->'parse_warnings' from document_parses where id=$1", doc))) == 2
                    # A re-embed outside upload replaces the stale stored label.
                    assert await conn.fetchval("select parsed->'raw'->>'semantic_index' from document_parses where id=$1", doc) == 'ready_except_rejected'
            finally:
                async with pool.acquire() as conn:
                    await conn.execute('delete from document_parses where id=$1', doc)

    asyncio.run(scenario())


def test_partial_sync_reports_retained_records_it_did_not_receive():
    from app.config import get_settings
    from app.services.pipeline import store_source_delta
    import asyncpg
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        transaction = conn.transaction()
        await transaction.start()
        try:
            system, other = "__test_partial_sync__", "__test_partial_sync_other__"
            await store_source_delta(conn,{system:[{"record_id":"r1"},{"record_id":"r2"}],other:[{"record_id":"r9"}]})
            counts = await store_source_delta(conn,{system:[{"record_id":"r1"}]})
            # r2 stays stored (sync is accumulative) but must be reported, not silently treated as current.
            assert counts == {"new":0,"updated":0,"skipped":1,"absent":1}
            assert await conn.fetchval("select count(*) from source_records where system=$1",system) == 2
        finally:
            await transaction.rollback()
            await conn.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("records", [[{"name":"missing id"}], [{"record_id":"x"},{"record_id":"x"}], [{"record_id":True}]])
def test_invalid_source_identity_is_rejected_before_any_database_write(records):
    from app.services.pipeline import store_source_delta
    with pytest.raises(ValueError):
        asyncio.run(store_source_delta(object(), {"test":records}))


@pytest.mark.parametrize("payload", ['invalid json', [None], {"records":[1]}])
def test_connector_invalid_data_cannot_succeed_as_zero_records(payload):
    from app.services.connectors import _coerce_records
    with pytest.raises(ValueError): _coerce_records(payload)


def test_failed_operational_extraction_remains_retryable(monkeypatch):
    from app.workflows import extract_ops
    class Conn:
        async def fetchval(self, *args): return None
        async def execute(self, *args): raise AssertionError("Failed model output must not be cached")
    async def unavailable(*args): raise ConnectionError("Unavailable")
    monkeypatch.setattr(extract_ops,"_extract_one",unavailable)
    result = asyncio.run(extract_ops._load_or_extract(Conn(),"r1","Pump vibration alarm",{}))
    assert result["extraction_mode"] == "deterministic_fallback"
    assert result["extraction_error"] == "ConnectionError"
    assert result["confidence"] == 0


@pytest.mark.parametrize("workflow", ["rca", "compliance"])
@pytest.mark.parametrize("failure", ["configuration", "outage", "malformed", "truncated"])
def test_workflow_failure_cannot_masquerade_as_model_analysis(monkeypatch, workflow, failure):
    from importlib import import_module
    module = import_module("app.workflows." + workflow)
    class Model:
        async def ainvoke(self, *args, **kwargs):
            if failure == "outage": raise ConnectionError("Unavailable")
            return SimpleNamespace(content='{}', response_metadata={"finish_reason":"length" if failure=="truncated" else "stop"})
    def model():
        if failure == "configuration": raise ValueError("API key not configured")
        return Model()
    monkeypatch.setattr(module, "get_answer_model", model)
    monkeypatch.setattr(module, "resilient", lambda m: m)
    evidence = {"obligations":[{"id":"O1", "sentence":"test R1: never completed."}], "observed_failures":[{"citation":"INC-1", "detail":"Alarm"}]}
    result = asyncio.run(module._default_reason("Analyze", evidence))
    assert result["generation_mode"] == "manual_evidence"
    if workflow == "rca": assert result["hypotheses"] == []
    else: assert result["claims"] == []


def test_dead_ocr_worker_cannot_report_model_readiness(monkeypatch):
    from app.services import documents
    monkeypatch.setenv('DOCLING_ENABLED','true')
    monkeypatch.setattr(documents, "_ocr_worker", SimpleNamespace(returncode=1, pid=123))
    monkeypatch.setattr(documents, "_ocr_ready", True)
    monkeypatch.setattr(documents, "_ocr_error", "BrokenPipeError")
    assert documents.docling_status()["state"] == "failed"
    assert documents.docling_status()["ok"] is False


def test_ocr_worker_uses_backend_directory_when_api_starts_elsewhere(monkeypatch):
    from pathlib import Path
    from app.services import documents

    launched = {}
    async def ready():
        return b"ATLAS_DOCLING_READY\n"
    worker = SimpleNamespace(returncode=None, stdout=SimpleNamespace(readline=ready))
    async def create_worker(*args, **kwargs):
        launched.update(kwargs)
        return worker
    monkeypatch.setattr(documents.asyncio, "create_subprocess_exec", create_worker)
    monkeypatch.setattr(documents, "_ocr_worker", None)
    monkeypatch.setattr(documents, "_ocr_ready", False)
    monkeypatch.setattr(documents, "_ocr_error", None)

    asyncio.run(documents._start_docling_worker())

    assert Path(launched["cwd"]) == Path(documents.__file__).resolve().parents[2]
    assert documents._ocr_ready is True


def test_rca_cannot_accept_a_fabricated_model_citation(monkeypatch):
    from app.workflows import rca
    class Model:
        async def ainvoke(self, *args, **kwargs):
            allowed = kwargs["response_format"]["json_schema"]["schema"]["$defs"]["RCAClaim"]["properties"]["evidence"]["items"]["enum"]
            assert len(allowed) == 1 and allowed[0].startswith("E")  # The one span of INC-1's text.
            return SimpleNamespace(content=json.dumps({"hypotheses":[{"cause":"Imbalance", "claims":[{"text":"Alarm", "evidence":["FAKE-1"]}], "confidence":0.6}]}))
    monkeypatch.setattr(rca, "get_answer_model", lambda:Model())
    monkeypatch.setattr(rca, "resilient", lambda m:m)
    result=asyncio.run(rca._default_reason("Analyze", {"observed_failures":[{"citation":"INC-1", "detail":"Alarm"}]}))
    assert result["generation_mode"] == "manual_evidence"
    assert result["hypotheses"] == []


def test_operational_projection_keeps_obligation_period(monkeypatch):
    from app.workflows import extract_ops
    from app.engine.resolution import SourceRecord
    class Conn:
        def __init__(self): self.edges=[]
        async def execute(self, query, *args):
            if query.startswith("insert into edges"):
                self.edges.append({"relation":args[1], "metadata":json.loads(args[3])})
    async def extracted(*args):
        return {"rule_id":"R1", "sensors":[], "extraction_mode":"model"}
    monkeypatch.setattr(extract_ops, "_load_or_extract", extracted)
    conn=Conn()
    rec=SourceRecord(record_id="r1", system="test")
    asyncio.run(extract_ops.rebuild_operational_edges(conn,[rec],{"r1":"ua-test"},{},{"r1":{"_event_kind":"rule", "period":"2026"}}))
    obligation=next(e for e in conn.edges if e["relation"]=="SUBJECT_TO")
    assert obligation["metadata"]["period"] == "2026"


@pytest.mark.parametrize("quote,accepted", [("Inspection interval is 17 days.",True),("Inspection interval is 3 days.",False)])
def test_citation_requires_verbatim_support_in_that_passage(monkeypatch,quote,accepted):
    from app.workflows import chat
    handle="PDF:1:p2:c1"
    class Model:
        async def ainvoke(self,messages,**kwargs):
            assert "claims" in kwargs["response_format"]["json_schema"]["schema"]["required"]
            return SimpleNamespace(content=claim_response({"answerable":True,"answer":"17 days","citations":[handle],"support":[{"citation":handle,"quote":quote}]}, messages))
    monkeypatch.setattr(chat,"get_answer_model",lambda:Model())
    monkeypatch.setattr(chat,"resilient",lambda m:m)
    monkeypatch.setattr(chat,"emit",lambda *args,**kwargs:None)
    result=asyncio.run(chat._stream_grounded_answer("","",{handle:"Inspection interval is 17 days."}))
    assert bool(result) is accepted


def test_quote_retry_keeps_unverified_draft_but_requires_correct_source(monkeypatch):
    from app.workflows import chat
    wrong, correct = "PDF:1:p1:c0", "PDF:1:p2:c1"
    calls = []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            calls.append(messages)
            handle = wrong if len(calls) == 1 else correct
            if len(calls) == 2:
                assert '"unverified_draft"' in messages[1].content
                assert "17 days" in messages[1].content
            return SimpleNamespace(content=claim_response({"answerable": True, "answer": f"17 days [{handle}]", "citations": [handle], "support": [{"citation": handle, "quote": "Inspection interval is 17 days."}]}, messages))
    monkeypatch.setattr(chat, "get_answer_model", lambda: Model())
    monkeypatch.setattr(chat, "resilient", lambda model: model)
    monkeypatch.setattr(chat, "emit", lambda *args, **kwargs: None)
    answer = asyncio.run(chat._stream_grounded_answer("", "What is the interval?", {wrong: "This page describes a different model.", correct: "Inspection interval is 17 days."}))
    assert correct in answer and wrong not in answer
    assert len(calls) == 2


def test_rare_query_terms_outweigh_repeated_common_words_in_long_documents():
    import asyncpg
    from uuid import uuid4
    from pydantic import ValidationError
    from app.config import get_settings
    from app.workflows.retrieval import document_search
    async def scenario():
        try: conn=await asyncpg.connect(get_settings().database_url,timeout=5)
        except (OSError,ValidationError): pytest.skip("Local Postgres unavailable")
        tx=conn.transaction();await tx.start()
        try:
            doc=await conn.fetchval("insert into document_parses(system,filename,sha256,parsed) values('test','test.pdf',$1,'{}') returning id",uuid4().hex*2)
            rows=[(doc,i,i+1,"EEPROM write "*220) for i in range(30)]
            rows.append((doc,30,31,"Flash and EEPROM endurance is 10000 and 100000 write/erase cycles."))
            await conn.executemany("insert into document_chunks(document_id,chunk_index,page,text) values($1,$2,$3,$4)",rows)
            results=await document_search(conn,"What write endurance is specified for flash and EEPROM?",doc,k=1)
            assert results[0].raw["page"] == 31
            assert results[0].raw["retrieval_method"] == "indexed_keyword"
        finally: await tx.rollback();await conn.close()
    asyncio.run(scenario())


def test_quote_from_another_page_cannot_validate_the_cited_page(monkeypatch):
    from app.workflows import chat
    wrong,correct="PDF:1:p1:c0","PDF:1:p2:c1"
    class Model:
        async def ainvoke(self,*args,**kwargs):
            return SimpleNamespace(content=claim_response({"answerable":True,"answer":f"17 days [{wrong}]","citations":[wrong],"support":[{"citation":wrong,"quote":"Inspection interval is 17 days."}]}, args[0]))
    monkeypatch.setattr(chat,"get_answer_model",lambda:Model())
    monkeypatch.setattr(chat,"resilient",lambda m:m)
    monkeypatch.setattr(chat,"emit",lambda *args,**kwargs:None)
    result=asyncio.run(chat._stream_grounded_answer("","",{wrong:"A different fact.",correct:"Inspection interval is 17 days."}))
    assert result == ""


def test_model_ttft_measured_without_publishing_unvalidated_json(monkeypatch):
    from app.workflows import chat
    from langchain_core.messages import AIMessageChunk
    handle='PDF:1:p2:c1'
    events=[]
    class Model:
        async def astream(self,*args,**kwargs):
            payload=claim_response({'answerable':True,'answer':'17 days','citations':[handle],'support':[{'citation':handle,'quote':'Inspection interval is 17 days.'}]}, args[0])
            assert kwargs["response_format"]["type"] == "json_schema"
            yield AIMessageChunk(content=payload[:30])
            assert not any(e[0]=='token' for e in events)
            yield AIMessageChunk(content=payload[30:],usage_metadata={'input_tokens':20,'output_tokens':40,'total_tokens':60})
    monkeypatch.setattr(chat,'get_answer_model',lambda:Model())
    monkeypatch.setattr(chat,'resilient',lambda m:m)
    monkeypatch.setattr(chat,'emit',lambda step,message,**extra:events.append((step,extra)))
    result=asyncio.run(chat._stream_grounded_answer('','',{handle:'Inspection interval is 17 days.'}))
    assert '17 days' in result
    metrics=next(e[1]['metrics'] for e in events if e[0]=='generation_complete')
    assert metrics['output_tokens']==40
    assert metrics['model_ttft_seconds'] is not None
    assert metrics['tokens_per_second'] is None
    assert events[-1][0]=='token'


def test_png_normalization_preserves_original_source_bytes():
    from PIL import Image
    import io,base64
    from app.services.documents import parse_pdf_fast,sha256_of
    stream=io.BytesIO();Image.new('RGB',(40,40),'white').save(stream,format='PNG')
    data=stream.getvalue();parsed=asyncio.run(parse_pdf_fast(data,'note.png'))
    assert parsed.sha256==sha256_of(data)
    assert base64.b64decode(parsed.raw['original_image_b64'])==data
    assert base64.b64decode(parsed.raw['original_pdf_b64']).startswith(b'%PDF')
    assert parsed.raw['source_mime']=='image/png'
    assert parsed.raw['image_pages']==[1]


def test_phone_photo_orientation_is_applied_before_ocr():
    import io
    from PIL import Image
    import pypdfium2 as pdfium
    from app.services.documents import _source_pdf
    image=Image.new('RGB',(40,20),'white');exif=image.getexif();exif[274]=6
    stream=io.BytesIO();image.save(stream,format='JPEG',exif=exif)
    data,source=_source_pdf(stream.getvalue())
    with pdfium.PdfDocument(data) as document:
        page=document[0]
        assert page.get_height() > page.get_width()
        page.close()
    assert source['source_mime']=='image/jpeg'
