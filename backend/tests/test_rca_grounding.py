"""RCA grounding (WP-19): claims bound to record or manual spans, checked, and labelled inference when unsupported.
Offline: test database in a rolled-back transaction, fake model clients, no hosted call."""
import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest

from app.config import get_settings
from app.engine.graph.model import Edge, GraphLayer, RelationType, asset_node, failure_node
from app.engine.graph.store import GraphStore
from app.workflows import chat, rca

MANUAL = "Leaks at the shaft indicate seal wear. Replace the {model} seal kit when a leak is found."


async def _seed(conn, *, failure=True):
    """One asset with a register record and, optionally, an incident record and its failure edge; one manual naming
    the asset's model and one manual that does not."""
    n = uuid4().hex[:6]
    uid, model, system = f"ua-wp19-{n}", f"PX-{n.upper()}Q", f"__wp19_{n}"
    await conn.execute("insert into unified_assets(unified_id,asset_name) values($1,$2)", uid, f"Pump P-{n}")
    await conn.execute("insert into asset_identifiers(unified_id,concept,value,is_primary) values($1,'serial_number',$2,true)", uid, f"SN-{n}")
    await conn.execute("insert into source_systems(name) values($1)", system)
    rows = {"reg": {"record_id": "reg", "asset_tag": f"P-{n}", "model": model}}
    if failure:
        rows["inc"] = {"record_id": "inc", "description": "Seal leak observed at the pump shaft during the night shift"}
    ids = {}
    for rid, raw in rows.items():
        ids[rid] = f"{system}:{rid}"
        sid = await conn.fetchval("insert into source_records(system,record_id,raw_json,semantic_text) values($1,$2,$3::jsonb,$4) returning id",
                                  system, ids[rid], json.dumps(raw), " ".join(raw.values()))
        await conn.execute("insert into asset_source_records(unified_id,source_record_id,confidence,method) values($1,$2,1,'anchor')", uid, sid)
    if failure:
        await GraphStore().write_edges(conn, [Edge(source_id=asset_node(uid), relation_type=RelationType.HAS_FAILURE, target_id=failure_node(f"leak{n}"),
                                                   layer=GraphLayer.OPERATIONAL, metadata={"citation": ids["inc"], "component": "seal",
                                                   "observation": "seal leak", "detail": "Seal leak observed at the pump shaft during the night shift"})])
    docs = {}
    for name, text in (("linked", MANUAL.format(model=model)), ("other", "Leaks at the shaft indicate seal wear on other pumps.")):
        docs[name] = await conn.fetchval("insert into document_parses(system,filename,sha256,parsed) values($1,$2,$3,'{}') returning id",
                                         f"wp19-{name}-{n}", f"wp19-{name}-{n}.pdf", uuid4().hex * 2)
        await conn.execute("insert into document_chunks(document_id,chunk_index,page,text) values($1,0,2,$2)", docs[name], text)
    return {"uid": uid, "serial": f"SN-{n}", "ids": ids, "docs": docs}


def _run(setup, body):
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        transaction = conn.transaction()
        await transaction.start()
        try:
            return await body(conn, await setup(conn))
        finally:
            await transaction.rollback()
            await conn.close()
    return asyncio.run(scenario())


def _invoke(conn, mention, question="Why is the pump leaking?"):
    return rca.build_rca_graph().ainvoke({"conn": conn, "question": question, "asset_hint": mention, "stages": []})


class _Draft:
    """Answer model: four claims chosen by the spans' sources; the fifth call never happens."""
    def __init__(self, calls):
        self.calls = calls

    async def ainvoke(self, messages, **kwargs):
        self.calls.append("draft")
        spans = json.loads(messages[-1].content.split("Evidence spans (claims cite only these IDs):\n", 1)[1].split("\n\nTask:", 1)[0])
        inc = next(s["id"] for s in spans if s["source"].endswith(":inc#description"))
        doc = next(s["id"] for s in spans if s["source"].startswith("PDF:"))
        claims = [{"text": "The incident record reports a seal leak at the pump shaft.", "evidence": [inc]},
                  {"text": "The manual says leaks at the shaft indicate seal wear.", "evidence": [doc]},
                  {"text": "The seal failed after 5000 hours.", "evidence": [doc]},  # A number no span states.
                  {"text": "The recorded leak is seal wear as the manual describes.", "evidence": [inc, doc]}]
        return SimpleNamespace(content=json.dumps({"hypotheses": [{"cause": "Seal wear", "claims": claims, "confidence": 0.9}]}),
                               response_metadata={"finish_reason": "stop"})


class _Check:
    def __init__(self, calls, fail=False):
        self.calls, self.fail = calls, fail

    async def ainvoke(self, messages, **kwargs):
        self.calls.append("check")
        if self.fail:
            raise ConnectionError("provider down")
        index = kwargs["response_format"]["json_schema"]["schema"]["$defs"]["_ClaimVerdict"]["properties"]["index"]["enum"][0]
        return SimpleNamespace(content=json.dumps({"verdicts": [{"index": index, "supported": True, "reason": "stated"}]}),
                               response_metadata={"finish_reason": "stop"})


def _models(monkeypatch, calls, fail=False):
    monkeypatch.setattr(rca, "get_answer_model", lambda: _Draft(calls))
    monkeypatch.setattr(rca, "resilient", lambda m: m)
    monkeypatch.setattr(chat, "get_fast_chat_model", lambda: _Check(calls, fail))


def test_claims_bind_spans_are_checked_and_unsupported_ones_are_labelled_inference(monkeypatch):
    calls = []
    _models(monkeypatch, calls)

    async def body(conn, seeded):
        state = await _invoke(conn, seeded["serial"])
        return seeded, state
    seeded, state = _run(_seed, body)
    report = state["result"]["report"]
    assert report["generation_mode"] == "llm" and calls == ["draft", "check", "check"]  # The gate and the mix rule spend no call.
    claims = report["hypotheses"][0]["claims"]
    assert [c["status"] for c in claims] == ["supported", "supported", "inference", "inference"]
    assert "5000" in claims[2]["reason"] and "inference" in claims[3]["reason"]
    linked = f"PDF:{seeded['docs']['linked']}:p2:c0"
    assert report["hypotheses"][0]["evidence"] == sorted([seeded["ids"]["inc"], linked])
    # Only the manual naming the asset's model is searched; every citation resolves to its literal source text.
    assert not any(k.startswith(f"PDF:{seeded['docs']['other']}:") for k in state["passages"])
    for claim in claims:
        for support in claim["support"]:
            assert support["quote"] in report["sources"][support["citation"]] == state["passages"][support["citation"]]
    assert report["hypotheses"][0]["confidence"] <= 0.75 and "not a diagnosis" in report["summary"]


def test_no_failure_evidence_makes_no_model_call_or_search(monkeypatch):
    async def forbidden(*args, **kwargs):
        raise AssertionError("no search or model call without failure evidence")
    monkeypatch.setattr(rca, "document_search", forbidden)
    monkeypatch.setattr(rca, "get_answer_model", forbidden)
    monkeypatch.setattr(chat, "get_fast_chat_model", forbidden)

    async def body(conn, seeded):
        return await _invoke(conn, seeded["serial"])
    state = _run(lambda conn: _seed(conn, failure=False), body)
    assert state["result"]["report"]["generation_mode"] == "no_evidence" and state["passages"] == {}


def test_provider_down_during_checks_shows_the_recorded_evidence_not_unchecked_claims(monkeypatch):
    calls = []
    _models(monkeypatch, calls, fail=True)

    async def body(conn, seeded):
        return seeded, await _invoke(conn, seeded["serial"])
    seeded, state = _run(_seed, body)
    report = state["result"]["report"]
    assert report["generation_mode"] == "manual_evidence" and report["hypotheses"] == []
    assert any(seeded["ids"]["inc"] in item for item in report["unresolved"]) and state["result"]["causal_chain"]


@pytest.mark.parametrize("mention,expected", [("Pump P-", "Candidates:"), ("no-such-asset-wp19", "Check the tag")])
def test_unresolved_asset_asks_to_clarify_and_lists_candidates(mention, expected):
    async def two(conn):
        await _seed(conn, failure=False)
        return await _seed(conn, failure=False)

    async def body(conn, seeded):
        return await _invoke(conn, mention)
    state = _run(two, body)
    assert state["stages"] == ["resolve_asset", "assemble"] and expected in state["result"]["message"]
