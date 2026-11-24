"""Routing tests with topic classification stubbed to allow the test questions.

Guard tests verify classification failures and ordering. Live evaluation checks
real model responses. The lookup integration test rolls back its database data.
"""

from __future__ import annotations

import asyncio
import os

import asyncpg
import pytest
from dotenv import load_dotenv

from app.workflows.chat import _keyword_intent, build_chat_graph, extract_asset_hint

load_dotenv()
DSN = os.environ.get("DATABASE_URL", "")

LOOKUP_ASSET = "ua-chat-1"
LOOKUP_SERIAL = "sn-chat-1"


@pytest.fixture(autouse=True)
def allow_scoped_routing(monkeypatch):
    from app.workflows import chat
    async def allowed(message, **context):
        return {"scope": "in_scope", "intent": "ask", "clarify": ""}
    monkeypatch.setattr(chat, "_triage", allowed)


def test_keyword_routing():
    assert _keyword_intent("why did pump P-101 fail") == "rca"
    assert _keyword_intent("what is the root cause of the seizure") == "rca"
    assert _keyword_intent("which assets are at risk for compliance") == "compliance"
    assert _keyword_intent("show me the details for SN-100") == "asset_lookup"
    # a general question has no keyword -> None (falls back to nano/ask at runtime)
    assert _keyword_intent("what do we know about the feed pump") is None


def test_asset_hint_extraction():
    assert extract_asset_hint("why did pump P-101 fail") == "P-101"
    assert extract_asset_hint("look up SN-INGEST-001 please") == "SN-INGEST-001"
    assert extract_asset_hint("show the feed pump") is None


@pytest.mark.parametrize("message", ["Why is flash memory used for firmware?", "Give an overview of the firmware recovery procedure"])
def test_manual_questions_do_not_become_site_rca_or_inventory(monkeypatch, message):
    from app.workflows import chat
    class Conn:
        async def fetch(self, *args): return []
    async def empty(*args, **kwargs): return []
    monkeypatch.setattr(chat, "document_search", empty)
    monkeypatch.setattr(chat, "hybrid_search", empty)
    result = asyncio.run(build_chat_graph().ainvoke({"conn": Conn(), "message": message}))["result"]
    assert result["intent"] == "ask"
    assert result["answer_mode"] == "no_sources"


@pytest.mark.parametrize('document_id', [None,29])
def test_capability_questions_never_search_pdf(document_id):
    state=asyncio.run(build_chat_graph().ainvoke({'conn':object(),'message':'what all permissions you have what i can do with this chatbot','document_id':document_id,'stages':[]}))
    assert state['result']['answer_mode']=='conversation'
    assert 'root-cause' in state['result']['answer']
    assert 'cannot operate' in state['result']['answer']


def test_recent_incidents_use_ledger_and_do_not_invent_pdf_recency():
    class Conn:
        async def fetch(self,query):
            assert "HAS_FAILURE" in query
            return []
    state=asyncio.run(build_chat_graph().ainvoke({'conn':Conn(),'message':'What recent incidents have been logged, and which assets do they affect?','stages':[]}))
    assert state['result']['answer_mode']=='computed'
    assert 'No operational incidents' in state['result']['answer']
    assert state['result']['citations']==[]


@pytest.mark.parametrize("message, document_id", [("hi", 22), ("okay", 22), (" Hello!! ", None), ("thank you", None)])
def test_conversation_does_not_search_documents_or_call_model(message, document_id):
    state = asyncio.run(build_chat_graph().ainvoke({"conn": object(), "message": message, "document_id": document_id, "stages": []}))
    assert state["stages"] == ["route", "guard"]
    assert state["result"]["intent"] == "conversation"
    assert state["result"]["answer_mode"] == "conversation"
    assert "couldn't find" not in state["result"]["answer"]


@pytest.mark.parametrize("mode", ["llm", "source_excerpts", "no_sources"])
def test_pdf_chat_distinguishes_model_answer_and_fallback(monkeypatch, mode):
    from app.workflows import chat
    from app.workflows.retrieval import RetrievedRecord
    calls = []
    class Connection:
        async def fetch(self, *args): return []
        async def fetchval(self, query, ids):
            assert ids == [22]
            return False
    async def search(conn, message, document_id):
        assert document_id == 22
        return [] if mode == "no_sources" else [RetrievedRecord(citation="PDF:22:p3:c6", system="test.pdf", text="Inspection interval: 3 days.", raw={"document_status":"processed","parse_warnings":["A table header is missing"]})]
    async def answer(system, human, citations, **kwargs):
        calls.append(citations)
        return "3 days [PDF:22:p3:c6]" if mode == "llm" else ""
    monkeypatch.setattr(chat, "document_search", search)
    monkeypatch.setattr(chat, "_stream_grounded_answer", answer)
    state = asyncio.run(build_chat_graph().ainvoke({"conn": Connection(), "message": "What is the inspection interval?", "document_id": 22, "stages": []}))
    assert state["result"]["answer_mode"] == mode
    assert len(calls) == (0 if mode == "no_sources" else 1)
    if mode == "llm": assert "3 days" in state["result"]["answer"]
    if mode == "source_excerpts": assert "not a generated answer" in state["result"]["answer"]
    if mode != "no_sources":
        assert state["result"]["coverage_warning"]
        assert "A table header is missing" in state["result"]["answer"]
        assert "processing is incomplete" not in state["result"]["answer"]


def test_processed_pdf_with_unreadable_pages_names_them_instead_of_incomplete_processing(monkeypatch):
    from app.workflows import chat
    from app.workflows.retrieval import RetrievedRecord
    class Connection:
        async def fetch(self, *args): return []
    async def search(conn, message, document_id):
        return [RetrievedRecord(citation="PDF:22:p3:c6", system="test.pdf", text="Interval: 3 days.", raw={"document_status":"processed","unreadable_pages":[85,86],"filename":"test.pdf","page":3})]
    async def answer(system, human, citations, **kwargs):
        assert kwargs['documents'] == {"PDF:22:p3:c6": {"document": "test.pdf", "physical_page": 3}}
        return "3 days [PDF:22:p3:c6]"
    monkeypatch.setattr(chat, "document_search", search)
    monkeypatch.setattr(chat, "_stream_grounded_answer", answer)
    state = asyncio.run(build_chat_graph().ainvoke({"conn": Connection(), "message": "What is the interval?", "document_id": 22, "stages": []}))
    result = state["result"]["answer"]
    assert "processing is incomplete" not in result and "test.pdf (pages 85, 86)" in result and state["result"]["coverage_warning"]


def test_chat_asset_lookup_path_is_grounded_without_llm(monkeypatch):
    from app.workflows import chat
    monkeypatch.setattr(chat,'get_fast_chat_model',lambda: (_ for _ in ()).throw(AssertionError('A source-less lookup must not call a model')))
    async def scenario():
        conn = await asyncpg.connect(dsn=DSN, timeout=5)
        tr = conn.transaction()
        await tr.start()
        try:
            await conn.execute(
                "insert into unified_assets (unified_id, asset_name) values ($1,$2)",
                LOOKUP_ASSET, LOOKUP_SERIAL,
            )
            await conn.execute(
                "insert into asset_identifiers (unified_id, concept, value, is_primary) "
                "values ($1,'serial_number',$2,true)",
                LOOKUP_ASSET, LOOKUP_SERIAL,
            )
            graph = build_chat_graph()
            state = await graph.ainvoke(
                {"conn": conn, "message": f"show me {LOOKUP_SERIAL}",
                 "intent": "asset_lookup", "stages": []}
            )
            assert state["stages"] == ["route", "asset_lookup"]
            result = state["result"]
            assert result["intent"] == "asset_lookup"
            assert result['answer_mode']=='computed'
            # grounded to the canonical asset, with its source records as citations
            assert result["facts"]["unified_id"] == LOOKUP_ASSET
            assert result["confidence"] is None
            assert result["evidence_from"] == "index"
        finally:
            await tr.rollback()
            await conn.close()

    try:
        asyncio.run(scenario())
    except AssertionError:
        raise
    except (OSError, asyncpg.CannotConnectNowError) as e:
        pytest.skip(f"Postgres not reachable: {e}")
