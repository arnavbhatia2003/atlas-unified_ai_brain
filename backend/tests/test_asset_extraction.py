"""Document asset extraction as its own run, derived fields and the identity labelled set (WP-17). Offline."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import asyncpg

from app.config import get_settings
from app.services.documents import DocChunk, ParsedDocument

CANARY = "MODEL-WRITTEN-CANARY"


class _Model:
    """Fake extraction model: one mention per passage with model-written detail; fails at call `fail_at`."""
    def __init__(self, fail_at=None):
        self.calls, self.fail_at = [], fail_at

    async def ainvoke(self, messages, **kwargs):
        self.calls.append(messages[-1].content)
        if self.fail_at is not None and len(self.calls) == self.fail_at:
            raise ValueError("Asset extraction returned invalid JSON; retry extraction")
        if "Classify this document" in messages[0].content:
            return SimpleNamespace(content="maintenance_log", response_metadata={"finish_reason": "stop"})
        n = messages[-1].content.split("Pump unit ")[1].split(" ")[0]
        mention = {"asset": f"Pump unit {n}", "entity_kind": "physical_instance", "identifiers": [], "kind": "failure",
                   "detail": f"{CANARY} detail {n}", "is_anomaly": True, "component": f"{CANARY} seal", "symptoms": [],
                   "sensors": [], "rule_id": "", "status": ""}
        return SimpleNamespace(content=json.dumps({"mentions": [mention]}), response_metadata={"finish_reason": "stop"})


def _parsed(passages, tag):
    chunks = [DocChunk(i, f"Pump unit {i} at site {tag} reported a seal leak during the weekly round; the crew isolated it.", 1 + i // 10, "Log")
              for i in range(passages)]
    return ParsedDocument(f"log-{tag}.pdf", uuid4().hex + uuid4().hex, "test", 1 + passages // 10, "Log", "", [], chunks=chunks)


def _fake(monkeypatch, model):
    from app.services import doc_extract
    monkeypatch.setattr(doc_extract, "get_extract_model", lambda: model)
    monkeypatch.setattr(doc_extract, "resilient", lambda m: m)


def test_every_passage_is_read_and_stored_readings_are_reused(monkeypatch):
    from app.services.doc_extract import extract_document_records
    model, store = _Model(), {}
    _fake(monkeypatch, model)
    async def load(key):
        return store.get(key)
    async def save(key, mentions):
        store[key] = mentions
    parsed = _parsed(30, "a")
    records = asyncio.run(extract_document_records(parsed, load=load, save=save))
    assert len(model.calls) == 30 and len(records) == 30  # No 24-passage sample.
    assert parsed.raw["asset_extraction"]["read_passages"] == 30 == parsed.raw["asset_extraction"]["eligible_passages"]
    again = asyncio.run(extract_document_records(_parsed(30, "a"), load=load, save=save))
    assert len(model.calls) == 30 and [r["name"] for r in again] == [r["name"] for r in records]


def test_derived_fields_are_labelled_and_never_quotable():
    from app.services.doc_extract import derived_fields
    from app.workflows.retrieval import record_passage
    raw = {"record_id": "r", "name": "Pump unit 1", "description": "Pump unit 1 reported a seal leak.", "_source": "document",
           "_entity_kind": "physical_instance", "_event_kind": "failure", "_extracted_detail": f"{CANARY} detail",
           "_ext": {"component": f"{CANARY} seal"}, "_page": 3}
    passage = record_passage("Pump unit 1", raw)
    assert CANARY not in passage and "seal leak" in passage and '"_page": 3' in passage
    assert set(derived_fields(raw)) == {"_entity_kind", "_event_kind", "_extracted_detail", "_ext"}
    connector = {"record_id": "c", "_ext": "a connector's own field"}  # Only document mention records carry model fields.
    assert "a connector's own field" in record_passage("", connector) and derived_fields(connector) == {}


def test_asset_lookup_passages_exclude_model_written_fields(monkeypatch):
    from app.workflows import chat
    from app.workflows.chat import build_chat_graph
    seen = {}
    async def answer(system, human, citations, **kwargs):
        seen.update(citations)
        return ""
    monkeypatch.setattr(chat, "_stream_grounded_answer", answer)
    async def allowed(message, **context):
        return {"scope": "in_scope", "intent": "ask", "clarify": ""}
    monkeypatch.setattr(chat, "_triage", allowed)
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        transaction = conn.transaction()
        await transaction.start()
        uid, serial = "ua-wp17-" + uuid4().hex[:8], "SN-WP17-" + uuid4().hex[:6]
        try:
            await conn.execute("insert into unified_assets(unified_id,asset_name) values($1,$2)", uid, serial)
            await conn.execute("insert into asset_identifiers(unified_id,concept,value,is_primary) values($1,'serial_number',$2,true)", uid, serial)
            raw = {"record_id": "m1", "name": "Pump unit 1", "description": "Pump unit 1 reported a seal leak.", "_source": "document",
                   "_extracted_detail": f"{CANARY} detail", "_ext": {"component": f"{CANARY} seal"}}
            sid = await conn.fetchval("insert into source_records(system,record_id,raw_json,semantic_text) values($1,$2,$3::jsonb,$4) returning id",
                                      "__wp17", "__wp17:m1", json.dumps(raw), "Pump unit 1")
            await conn.execute("insert into asset_source_records(unified_id,source_record_id,confidence,method) values($1,$2,1,'anchor')", uid, sid)
            state = await build_chat_graph().ainvoke({"conn": conn, "message": f"show me {serial}", "intent": "asset_lookup", "stages": []})
            assert state["result"]["intent"] == "asset_lookup"
            assert "seal leak" in seen["__wp17:m1#description"] and not any(CANARY in text for text in seen.values())
        finally:
            await transaction.rollback()
            await conn.close()
    asyncio.run(scenario())


def test_upload_queues_asset_extraction_as_a_separate_run(monkeypatch):
    from app import db
    from app.services.document_ingest import ingest_documents_events
    model = _Model()
    _fake(monkeypatch, model)
    async def scenario():
        pool = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=5)
        monkeypatch.setattr(db, "get_pool", lambda: pool)
        monkeypatch.setenv("DOCLING_ENABLED", "false")
        system = "__wp17_upload_" + uuid4().hex
        data = (Path(__file__).parent / "fixtures/manual_exam/controlled/site-register.pdf").read_bytes() + b"\n% " + system.encode()
        try:
            events = [e async for e in ingest_documents_events([(system, "source.pdf", data)], extract_assets=True)]
            assert model.calls == [] and events[-1]["step"] == "done"  # No extraction call inside the upload.
            queued = next(e for e in events if e["step"] == "assets_queued")["runs"]
            document_id = await pool.fetchval("select id from document_parses where system=$1", system)
            run = await pool.fetchrow("select kind,lane,status,request from runs where id=$1", queued[0])
            assert (run["kind"], run["lane"], run["status"]) == ("asset_extraction", "ingest", "queued")
            assert json.loads(run["request"]) == {"document_id": document_id}
            parsed = json.loads(await pool.fetchval("select parsed from document_parses where id=$1", document_id))
            assert parsed["raw"]["asset_extraction"]["status"] == "queued"
        finally:
            await pool.execute("delete from runs where kind='asset_extraction' and request->>'document_id' in "
                               "(select id::text from document_parses where system=$1)", system)
            await pool.execute("delete from document_parses where system=$1", system)
            await pool.execute("delete from connectors where name=$1", system)
            await pool.close()
    asyncio.run(scenario())


def test_interrupted_asset_run_resumes_at_the_next_unread_passage(monkeypatch):
    from app import db
    from app.services import pipeline
    from app.services.document_ingest import stored_json
    from app.services.document_jobs import RunRegistry
    from app.workflows.retrieval import record_passage
    published = []
    async def publish(systems, run_id=None):
        published.append(systems)
        yield {"step": "complete", "message": "Ingestion complete"}
    monkeypatch.setattr(pipeline, "ingest_records", publish)
    model = _Model(fail_at=13)
    _fake(monkeypatch, model)
    async def wait(pool, run_id):
        async with asyncio.timeout(20):
            while (status := await pool.fetchval("select status from runs where id=$1", run_id)) not in ("done", "error"):
                await asyncio.sleep(0.05)
        return status
    async def scenario():
        pool = await db.init_pool()
        registry = RunRegistry()
        await registry.initialize(pool)
        tag = uuid4().hex[:10]
        system, parsed = f"__wp17_{tag}", _parsed(30, tag)
        parsed.raw["asset_extraction"] = {"status": "not_requested"}
        document_id = await pool.fetchval("""insert into document_parses(system,filename,sha256,parser,page_count,title,parsed,status)
            values($1,$2,$3,'test',3,'Log',$4::jsonb,'processed') returning id""", system, parsed.filename, parsed.sha256, stored_json(parsed))
        runs = []
        try:
            runs.append((await registry.start("asset_extraction", f"Assets {tag}", [], request={"document_id": document_id}))["job_id"])
            assert await wait(pool, runs[0]) == "error" and len(model.calls) == 13
            runs.append((await registry.retry(runs[0]))["job_id"])
            assert await wait(pool, runs[1]) == "done"
            # 12 stored readings reused; the failed passage and the remaining 17 are read, plus one document-type call.
            assert len(model.calls) == 13 + 18 + 1 and published == [{}]
            raw = json.loads(await pool.fetchval("select parsed from document_parses where id=$1", document_id))["raw"]["asset_extraction"]
            assert raw["status"] == "complete" and raw["read_passages"] == 30
            rows = await pool.fetch("select semantic_text,raw_json from source_records where system=$1", system)
            assert len(rows) == 30
            assert all(CANARY in r["raw_json"] and CANARY not in record_passage(r["semantic_text"], json.loads(r["raw_json"])) for r in rows)
            steps = [json.loads(r["event"])["step"] for r in await pool.fetch("select event from run_events where job_id=$1", runs[1])]
            assert steps.count("assets") == 30 and "extracted" in steps
        finally:
            await registry.close()
            await pool.execute("delete from runs where id=any($1)", runs)
            await pool.execute("delete from source_records where system=$1", system)
            await pool.execute("delete from document_parses where id=$1", document_id)
            await pool.execute("delete from connectors where name=$1", system)
            await db.close_pool()
    asyncio.run(scenario())


def test_identity_labelled_set_has_no_false_merge():
    from eval_identity import evaluate
    for similarity in ("none", "lexical"):
        report = evaluate(similarity)
        assert report["pairs"] >= 60 and report["false_merges"] == 0, similarity
        assert report["missed_matches"] == sum(r["error"] == "missed_match" for r in report["rows"])  # Reported, not hidden.
