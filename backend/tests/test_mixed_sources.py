"""Answers over records and documents together (WP-18). Offline: test database, no hosted model."""
import asyncio
import json
from uuid import uuid4

import asyncpg
import pytest

from app.config import get_settings
from app.workflows import chat, rubrics
from app.workflows.retrieval import RetrievedRecord, record_fields

MANUAL = RetrievedRecord(citation="PDF:7:p3:c1", system="sensor-manual.pdf", text="The TX-9 sensor is rated from 0 to 100 degrees.",
                         raw={"filename": "sensor-manual.pdf", "page": 3, "document_id": 7, "source_kind": "native"})


def _graph_run(monkeypatch, message, setup, **extra):
    seen = {}

    async def allowed(message, **context):
        return {"scope": "in_scope", "intent": "asset_lookup", "clarify": "", "overview": False}

    async def manual_search(conn, query, document_id=None, k=12, **kwargs):
        return [MANUAL]

    async def answer(system, human, citations, **kwargs):
        seen.update(system=system, human=human, citations=dict(citations))
        return ""

    monkeypatch.setattr(chat, "_triage", allowed)
    monkeypatch.setattr(chat, "document_search", manual_search)
    monkeypatch.setattr(chat, "_stream_grounded_answer", answer)

    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        transaction = conn.transaction()
        await transaction.start()
        try:
            names = await setup(conn)
            state = await chat.build_chat_graph().ainvoke({"conn": conn, "message": message(names), "stages": [], **extra})
            return names, state, seen
        finally:
            await transaction.rollback()
            await conn.close()
    return asyncio.run(scenario())


async def _asset(conn):
    """One registered asset and one linked work order that never states the asset's serial."""
    tag, serial, uid = "TAG-" + uuid4().hex[:6], "SN-" + uuid4().hex[:8], "ua-wp18-" + uuid4().hex[:8]
    system = "__wp18_" + uuid4().hex[:6]
    await conn.execute("insert into unified_assets(unified_id,asset_name) values($1,$2)", uid, tag)
    await conn.execute("insert into asset_identifiers(unified_id,concept,value,is_primary) values($1,'serial_number',$2,true)", uid, serial)
    await conn.execute("insert into source_systems(name) values($1)", system)
    rows = {"reg": {"record_id": "reg", "serial_number": serial, "model": "TX-9", "location": "Line 4"},
            "wo": {"record_id": "wo", "status": "completed", "task": "Calibration check passed"}}
    for rid, raw in rows.items():
        sid = await conn.fetchval("insert into source_records(system,record_id,raw_json,semantic_text) values($1,$2,$3::jsonb,$4) returning id",
                                  system, f"{system}:{rid}", json.dumps(raw), " ".join(map(str, raw.values())))
        await conn.execute("insert into asset_source_records(unified_id,source_record_id,confidence,method) values($1,$2,1,'anchor')", uid, sid)
    return {"serial": serial, "uid": uid, "system": system}


def test_identifier_resolves_first_and_records_join_document_passages(monkeypatch):
    names, state, seen = _graph_run(monkeypatch, lambda n: f"What range applies to the installed sensor {n['serial']}?", _asset)
    system = names["system"]
    result = state["result"]
    assert state["stages"] == ["route", "ask"]  # A named asset now gets records and documents together.
    # The work order holds no serial, so only resolution through resolve_mention can retrieve it.
    assert f"{system}:wo#task" in seen["citations"] and seen["citations"][f"{system}:wo#task"] == "task: Calibration check passed"
    assert seen["citations"][f"{system}:reg#model"] == "model: TX-9" and seen["citations"]["PDF:7:p3:c1"] == MANUAL.text
    assert result["searched"]["resolved_assets"] == [names["uid"]] and system in result["searched"]["record_systems"]
    block = json.loads(seen["human"].split("Sources:\n", 1)[1].split("\n\nPrevious conversation", 1)[0])
    sources = block["sources"]
    assert block["asset_context_not_quotable"]["unified_id"] == names["uid"]
    record = next(s for s in sources if s.get("record") == f"{system}:reg")
    assert record["kind"] == "record" and record["source_system"] == system and len(record["revision"]) == 64
    assert next(s for s in sources if s.get("citation") == "PDF:7:p3:c1")["kind"] == "document"
    assert rubrics.RECORDS_SCOPE in seen["system"]


def test_selected_manuals_search_no_records(monkeypatch):
    async def none(conn):
        return {}
    _, state, seen = _graph_run(monkeypatch, lambda n: "What range applies?", none, document_id=7)
    assert all("#" not in key for key in seen["citations"])
    assert state["result"]["searched"] == {"documents": 1, "record_systems": [], "resolved_assets": []}


def test_record_field_quotes_are_checked_against_the_stored_field():
    raw = {"record_id": "r1", "serial_number": "SN-1", "model": "TX-9", "empty": "", "_source": "document", "_ext": "model-written"}
    fields = record_fields("S:r1", raw)
    assert fields == {"S:r1#record_id": "record_id: r1", "S:r1#serial_number": "serial_number: SN-1", "S:r1#model": "model: TX-9",
                      "S:r1#_source": "_source: document"}
    claim = lambda quote: {"answerable": True, "claims": [{"text": "The record states serial SN-1.", "support": [{"citation": "S:r1#serial_number", "quote": quote}]}]}
    assert chat._validate_claims(claim("SN-1"), fields)[1]
    # A value joined from two fields, or from another field, is not in this field.
    for quote in ("SN-1 TX-9", "TX-9"):
        with pytest.raises(chat._EvidenceValidationError):
            chat._validate_claims(claim(quote), fields)


def test_a_point_cannot_mix_a_record_and_a_manual():
    passages = {"S:r1#model": "model: TX-9", "PDF:7:p3:c1": MANUAL.text}
    mixed = {"answerable": True, "claims": [{"text": "The installed TX-9 is rated from 0 to 100 degrees.",
             "support": [{"citation": "S:r1#model", "quote": "TX-9"}, {"citation": "PDF:7:p3:c1", "quote": "rated from 0 to 100 degrees"}]}]}
    with pytest.raises(chat._EvidenceValidationError) as rejected:
        chat._validate_claims(mixed, passages)
    assert [issue["claim"] for issue in rejected.value.issues] == [0] and "separate points" in rejected.value.issues[0]["error"]
    apart = {"answerable": True, "claims": [
        {"text": "The asset record says the model is TX-9.", "support": [{"citation": "S:r1#model", "quote": "TX-9"}]},
        {"text": "The TX-9 manual says it is rated from 0 to 100 degrees.", "support": [{"citation": "PDF:7:p3:c1", "quote": "rated from 0 to 100 degrees"}]}]}
    assert len(chat._validate_claims(apart, passages)[1]) == 2


def test_checks_see_the_whole_cited_record_but_not_other_records():
    passages = {**record_fields("S:r1", {"asset_tag": "TT-1", "model": "TX-9"}), **record_fields("S:r2", {"asset_tag": "TT-2"}),
                "PDF:7:p3:c1": MANUAL.text}
    claim = lambda tag: {"text": f"The record says {tag} is model TX-9.", "support": [{"citation": "S:r1#model", "quote": "model: TX-9"}]}
    assert chat._literal_issue(claim("TT-1"), passages=passages) is None  # The tag is another field of the cited record.
    assert "TT-2" in chat._literal_issue(claim("TT-2"), passages=passages)
    requests, (slot, _) = chat._prepare_claim_checks([claim("TT-1")], passages, "Which model is TT-1?", {})
    checked = json.loads(requests[0][1][-1].content)["passages"]
    assert checked == {"S:r1#asset_tag": "asset_tag: TT-1", "S:r1#model": "model: TX-9"}
    coverage = json.loads(requests[slot][1][-1].content)["passages"]
    assert sorted(coverage) == ["PDF:7:p3:c1", "S:r1", "S:r2"] and [s["text"] for s in coverage["S:r1"]] == ["asset_tag: TT-1", "model: TX-9"]


def _abstention_issues(models, question="What is the serial number of the installed LM35A sensor?", premise=True):
    """Apply a completeness verdict to an empty answer (an abstention) over records of the given models."""
    from app.services.evidence import evidence_spans
    passages = {"PDF:7:p3:c1": "The LM35A is rated from -55 to 150 degrees."}
    for n, model in enumerate(models):
        passages.update(record_fields(f"S:r{n}", {"serial_number": f"SN-{n}", "model": model}))
    spans = evidence_spans(passages)
    by = {(s["citation"]): id for id, s in spans.items()}
    record_evidence = [by["S:r0#serial_number"], by["S:r0#model"]]
    verdict = {"requirements": [{"fact": "The serial number of the installed LM35A sensor", "evidence": record_evidence,
                                 "covered": False, "parts": []}],
               "premises": [{"value": "LM35A", "status": "contradicted", "evidence_shows": "records list another model",
                             "evidence": [by["S:r0#model"]], "corrected": True}] if premise else []}
    issues = []
    chat._apply_coverage([], [verdict], (0, spans), question, {}, set(), issues)
    return issues


def test_abstention_passes_when_only_other_variants_are_recorded():
    # Completeness v2: LM35D and LM35CA records cannot demand a serial for an LM35A, nor contradict its premise.
    assert _abstention_issues(["LM35D", "LM35CA"]) == []
    assert "Atlas completeness rubric v3." in rubrics.COMPLETENESS and chat.PROMPT_VERSIONS["completeness"].startswith("completeness.v3.")


def test_abstention_still_fails_when_a_record_carries_the_named_model():
    issues = _abstention_issues(["LM35A"])
    assert any(i["error"].startswith("Missing required fact") for i in issues)
    assert any("contradicted" in i["error"] for i in issues)
    # Another record holding the exact identifier keeps the requirement too, even when the checker cites a different one.
    assert any(i["error"].startswith("Missing required fact") for i in _abstention_issues(["LM35D", "LM35A"], premise=False))


def test_document_evidence_keeps_the_requirement_for_an_abstention():
    from app.services.evidence import evidence_spans
    spans = evidence_spans({"PDF:7:p3:c1": "The LM35A is rated from -55 to 150 degrees."})
    verdict = {"requirements": [{"fact": "The LM35A rating", "evidence": list(spans), "covered": False, "parts": []}], "premises": []}
    issues = []
    chat._apply_coverage([], [verdict], (0, spans), "What is the LM35A rating?", {}, set(), issues)
    assert issues and issues[0]["error"].startswith("Missing required fact")


def test_grader_accepts_record_field_citations_of_retrieved_records():
    from evaluate import grade
    result = {"answer": "The record says TX-9. [S:r1#model] The manual says 0 to 100. [PDF:7:p3:c1]", "answer_mode": "llm",
              "answerable": True, "citations": [{"id": "S:r1"}, {"id": "PDF:7:p3:c1"}]}
    checks = grade({"expected": "answer", "citation_kinds": ["record", "document"]}, result)["checks"]
    assert checks["valid_citations"] and checks["citation_kinds"]
    assert not grade({"expected": "answer"}, {**result, "citations": [{"id": "S:r2"}, {"id": "PDF:7:p3:c1"}]})["checks"]["valid_citations"]
