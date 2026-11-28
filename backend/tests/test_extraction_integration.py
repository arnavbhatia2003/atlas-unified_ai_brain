"""Extraction integration and visual evidence (WP-09): hosted page readers with fake transports, no hosted calls."""
import asyncio
import json
import math
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import httpx
import pytest

from app.config import get_settings
from app.services import chat_budget as budget
from app.services import documents
from app.services import page_extraction as px
from test_page_router import FULL_IMAGE, HIDDEN, PART_IMAGE, RULES, TEXT, fixture_pdf

TAGGED = "<x_0.1><y_0.1>Wind 112KT gust<x_0.9><y_0.2><class_Text><x_0.1><y_0.3>Table: torque 5 Nm<x_0.9><y_0.6><class_Table>"
SCAN = FULL_IMAGE + PART_IMAGE  # Image only, and renders differently from FULL_IMAGE pages.
MIXED = [(TEXT, ""), (SCAN, ""), (FULL_IMAGE + HIDDEN, ""), (TEXT + RULES, ""), (TEXT + PART_IMAGE, "")]


class Transport:
    """Fake provider HTTP: answers by URL and by the page whose image was sent (None for crops and OCR v2)."""

    def __init__(self, pages):
        self.page_of = pages  # page image sha256 -> page number
        self.calls, self.plan = [], {}

    async def __call__(self, method, url, **kwargs):
        image = kwargs["files"]["document"][1] if "files" in kwargs else None
        page = self.page_of.get(px.sha256(image)) if image else None
        kind = "parse" if url == px.PARSE_URL else "ocr" if url == px.OCR_URL else "gemini"
        self.calls.append((kind, page))
        status, body = self.plan.get((kind, page), self.plan.get((kind, None), (200, None)))
        if body is None:
            body = ({"content": TAGGED if page else "<x_0><y_0>Row A 5<x_1><y_1><class_Table>", "finish_reason": "stop"} if kind == "parse"
                    else {"data": [{"text_detections": [{"text_prediction": {"text": "OCR line 7"}}]}]} if kind == "ocr"
                    else {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": "Handwritten 42"}]}}],
                          "usageMetadata": {"totalTokenCount": 900}})
        return httpx.Response(status, json=body, request=httpx.Request(method, url))


@pytest.fixture
def hosted(monkeypatch):
    """Extraction on, a fake transport, a test pool and cleanup of the page images a test renders."""
    from app import db
    from app.services import rate_limit
    monkeypatch.setenv("DOCUMENT_EXTRACTION_ENABLED", "true")
    monkeypatch.setenv("NVIDIA_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    get_settings.cache_clear()
    gate = SimpleNamespace(aacquire=lambda **k: asyncio.sleep(0), acquire=lambda **k: True)
    monkeypatch.setattr(rate_limit, "get_rate_limiter", lambda: gate)
    monkeypatch.setattr(rate_limit, "get_gemini_rate_limiter", lambda model: gate)

    @asynccontextmanager
    async def environment(pages):
        data = fixture_pdf(pages)
        shas = {px.sha256(px.render(data, n)): n for n in range(1, len(pages) + 1)}
        assert len(shas) == len(pages), "fixture pages must render differently"
        pool = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=4)
        monkeypatch.setattr(db, "get_pool", lambda: pool)
        monkeypatch.setattr(budget, "get_pool", lambda: pool)
        transport = Transport(shas)
        monkeypatch.setattr(px, "_http", transport)
        await pool.execute("delete from page_extractions where page_image_sha256=any($1::text[])", list(shas))
        try:
            yield SimpleNamespace(data=data, pool=pool, transport=transport, shas=shas)
        finally:
            await pool.execute("delete from page_extractions where page_image_sha256=any($1::text[])", list(shas))
            await pool.close()

    yield environment
    get_settings.cache_clear()


def test_page_classes_route_to_their_chains_and_fall_back_on_availability(hosted):
    async def scenario():
        async with hosted(MIXED) as env:
            env.transport.plan[("parse", 2)] = (503, {})  # Twice: the same-model retry also fails, so OCR v2 reads page 2.
            parsed = await documents.parse_pdf(env.data, "mixed.pdf")
            calls = env.transport.calls
            assert not any(page == 1 for _, page in calls)  # Native text needs no reader.
            assert calls.count(("parse", 2)) == 2 and calls.count(("ocr", None)) == 1
            assert calls.count(("parse", None)) == 1  # Page 4's Table region was re-read once as a crop (two-pass).
            by_page = {p: [c for c in parsed.chunks if c.page == p] for p in range(1, 6)}
            assert [c.source_kind for c in by_page[1]] == ["native"]
            assert [c.source_kind for c in by_page[2]] == ["ocr"] and by_page[2][0].text == "OCR line 7"
            # The OCR layer is replaced by the preferred machine reading; table and figure pages keep native text too.
            assert [c.source_kind for c in by_page[3]] == ["ocr"] and "112KT" in by_page[3][0].text
            assert [c.source_kind for c in by_page[4]] == ["native", "table"] and "Row A 5" in by_page[4][1].text
            assert [c.source_kind for c in by_page[5]] == ["native", "ocr"]
            assert {p: [r["extractor"] for r in v] for p, v in parsed.raw["extractions"].items()} == {
                "2": ["ocr_v2"], "3": ["parse"], "4": ["parse_two_pass"], "5": ["parse"]}
            assert parsed.raw["ocr_pages"] == [2, 3] and parsed.raw["unreadable_pages"] == []
    asyncio.run(scenario())


def test_a_retired_reader_is_skipped_until_restart(hosted):
    async def scenario():
        async with hosted([(FULL_IMAGE, ""), (SCAN, "")]) as env:
            env.transport.plan[("parse", 1)] = (410, {})
            parsed = await documents.parse_pdf(env.data, "two-scans.pdf")
            assert env.transport.calls.count(("parse", 1)) == 1 and ("parse", 2) not in env.transport.calls
            assert [c.text for c in parsed.chunks] == ["OCR line 7", "OCR line 7"]
    asyncio.run(scenario())


def test_quotes_are_exact_slices_of_stored_extraction_text_without_layout_tags(hosted):
    async def scenario():
        async with hosted([(FULL_IMAGE + HIDDEN, "")]) as env:
            parsed = await documents.parse_pdf(env.data, "layer.pdf")
            image = next(iter(env.shas))
            row = await env.pool.fetchrow("select * from page_extractions where page_image_sha256=$1 and extractor='parse'", image)
            assert row["text"] == "Wind 112KT gust\n\nTable: torque 5 Nm"
            assert [r["class"] for r in json.loads(row["layout"])] == ["Text", "Table"]
            chunk = parsed.chunks[0]
            start, end = chunk.provenance[0]["charspan"]
            assert chunk.provenance[0]["extraction_id"] == row["id"] and row["text"][start:end].strip() == chunk.text
            # Both readings are kept: the existing OCR layer is stored beside the preferred machine reading.
            layer = await env.pool.fetchval("select text from page_extractions where page_image_sha256=$1 and extractor='ocr_layer'", image)
            assert layer == "Scanned words in a hidden OCR layer."
            from app.services.evidence import chunk_metadata, index_version
            parsed.raw["index_version"] = index_version(parsed)
            meta = chunk_metadata(parsed, chunk)
            assert (meta["source_kind"], meta["page_class"]) == ("ocr", "ocr_layer")
    asyncio.run(scenario())


def test_reprocessing_reuses_stored_readings(hosted):
    async def scenario():
        async with hosted(MIXED) as env:
            first = await documents.parse_pdf(env.data, "mixed.pdf")
            sent = len(env.transport.calls)
            again = await documents.parse_pdf(env.data, "mixed.pdf")
            assert len(env.transport.calls) == sent  # No provider request on reprocess.
            assert all(r["reused"] for v in again.raw["extractions"].values() for r in v)
            assert [c.text for c in again.chunks] == [c.text for c in first.chunks]
    asyncio.run(scenario())


def test_upload_warnings_name_unread_visual_truncated_and_disagreeing_pages(hosted):
    async def scenario():
        async with hosted(MIXED + [(FULL_IMAGE, "/Rotate 90")]) as env:
            env.transport.plan[("parse", 2)] = (200, {"content": "<x_0><y_0>Cut off<x_1><y_1><class_Text>", "finish_reason": "length"})
            parsed = await documents.parse_pdf(env.data, "mixed.pdf")
            warnings = parsed.raw["parse_warnings"]
            assert "Page 2: Parse output reached its 9,000-token limit; the reading may be truncated" in warnings
            assert "Page(s) 2-3, 6: machine-read text, check the page image" in warnings
            assert "Page(s) 5: figure content is visual; answers attach the page image" in warnings
            assert "Page(s) 2, 6: handwriting, if any, is not transcribed and stays visual evidence" in warnings
            assert any(w.startswith("Page(s) 3: the existing OCR layer and the machine reading disagree") for w in warnings)
            assert parsed.raw["ocr_layer_disagreements"] == {"3": ["112KT", "5"]}
            assert any(w.startswith("Page(s) 6 are rotated in the PDF") for w in warnings)
    asyncio.run(scenario())


def test_an_unavailable_reader_makes_a_durable_run_wait_and_others_warn(hosted):
    from app.services.document_jobs import RunWaiting

    async def scenario():
        async with hosted([(TEXT, ""), (FULL_IMAGE, "")]) as env:
            env.transport.plan[("parse", 2)] = (503, {})
            env.transport.plan[("ocr", None)] = (503, {})
            with budget.chat_budget("wp09-" + uuid4().hex, lambda *a, **k: None, max_wait=0, max_tokens=math.inf, timeout=60):
                with pytest.raises(RunWaiting, match="page\\(s\\) 2 wait for the page reader"):
                    await documents.parse_pdf(env.data, "scan.pdf")
            parsed = await documents.parse_pdf(env.data, "scan.pdf")  # No durable run: native text and a warning.
            assert [c.page for c in parsed.chunks] == [1] and parsed.raw["unreadable_pages"] == [2]
            assert "Page(s) 2 were not fully read: the page reader was unavailable; reprocess to retry" in parsed.raw["parse_warnings"]
    asyncio.run(scenario())


def test_offline_codespace_falls_back_to_hosted_readers_or_waits_without_them(hosted, monkeypatch):
    from app.services import remote_parser
    from app.services.document_jobs import RunWaiting

    async def offline(*args, **kwargs):
        raise remote_parser.RemoteParserUnavailable("Codespace atlas-parser is Shutdown")

    async def scenario():
        async with hosted([(TEXT, ""), (FULL_IMAGE, "")]) as env:
            monkeypatch.setenv("REMOTE_PARSER_CODESPACE", "atlas-parser")
            monkeypatch.setattr(remote_parser, "parse_remote", offline)
            parsed = await documents.parse_pdf(env.data, "scan.pdf")
            assert [c.source_kind for c in parsed.chunks] == ["native", "ocr"]
            assert any(w.startswith("Remote Docling unavailable (Codespace atlas-parser is Shutdown)") for w in parsed.raw["parse_warnings"])
            monkeypatch.setenv("DOCUMENT_EXTRACTION_ENABLED", "false")
            get_settings.cache_clear()
            with budget.chat_budget("wp09-" + uuid4().hex, lambda *a, **k: None, max_wait=0, max_tokens=math.inf, timeout=60):
                with pytest.raises(RunWaiting, match="Remote parser offline"):
                    await documents.parse_pdf(env.data, "scan.pdf")
    asyncio.run(scenario())


def test_ledger_kinds_and_transcription_shares_the_gemini_daily_cap(hosted, monkeypatch):
    run_id = "wp09-" + uuid4().hex
    monkeypatch.setenv("DOCUMENT_TRANSCRIPTION_ENABLED", "true")
    monkeypatch.setenv("GEMINI_MAX_RPD", "2")

    async def scenario():
        async with hosted([(FULL_IMAGE, "")]) as env:
            env.transport.plan[("parse", 1)] = (200, {"content": "<x_0><y_0>Typed header<x_1><y_1><class_Text>", "finish_reason": "stop"})
            # Two chat calls to Hydrogen today fill its local daily cap, so transcription falls back to Flash-Lite.
            await env.pool.execute("""insert into chat_model_attempts(run_id,model,reserved_tokens,provider,kind,status) values
                ($1,'gemini-4-hydrogen',0,'google_genai','chat','succeeded'),($1,'gemini-4-hydrogen',0,'google_genai','chat','succeeded')""", run_id)
            try:
                with budget.chat_budget(run_id, lambda *a, **k: None, max_calls=20, max_tokens=math.inf, timeout=60):
                    parsed = await documents.parse_pdf(env.data, "handwritten.pdf")
                rows = await env.pool.fetch("select model,kind,status from chat_model_attempts where run_id=$1 and kind!='chat' order by id", run_id)
                assert [(r["model"], r["kind"], r["status"]) for r in rows] == [
                    (px.PARSE_MODEL, "parse", "succeeded"), ("gemini-3.5-flash-lite", "transcription", "succeeded")]
                assert ("gemini", None) in env.transport.calls and len(env.transport.calls) == 2  # Hydrogen was never sent.
                assert [c.source_kind for c in parsed.chunks] == ["ocr", "transcription"] and parsed.chunks[1].text == "Handwritten 42"
                assert [r["model"] for r in parsed.raw["extractions"]["1"]] == [px.PARSE_MODEL, "gemini-3.5-flash-lite"]
            finally:
                await env.pool.execute("delete from chat_model_attempts where run_id=$1", run_id)
    asyncio.run(scenario())


def _record(page, kind="ocr", page_class="scanned", document=7):
    from app.workflows.retrieval import RetrievedRecord
    return RetrievedRecord(citation=f"PDF:{document}:p{page}:c{page}", system="manual.pdf", text=f"page {page}",
                           raw={"document_id": document, "page": page, "source_kind": kind, "page_class": page_class})


def test_auto_attach_ranks_scanned_and_figure_pages_within_the_four_page_bound(monkeypatch):
    from app.services.document_visuals import _packet
    from app.workflows import chat
    asked = []

    async def prepare(conn, selections, allowed):
        asked.append([(s["document_id"], s["page"]) for s in selections])
        packets = [_packet(s["document_id"], "a" * 64, s["page"], b"%PDF-page", "application/pdf") for s in selections]
        return {p["id"]: p for p in packets}

    monkeypatch.setattr(chat, "prepare_visual_pages", prepare)
    monkeypatch.setattr(chat, "get_fast_chat_model", lambda: object())
    user = _packet(7, "a" * 64, 9, b"%PDF-user", "application/pdf")
    records = [_record(1, "native", "native_text"), _record(3), _record(2, "native", "native_figures"), _record(3),
               _record(8, "native", "table_heavy"), _record(5, "table", "table_heavy"), _record(4), _record(6)]
    visuals = asyncio.run(chat._auto_visuals(None, records, {user["id"]: user}))
    # Retrieval order, distinct pages, 4 minus the user's page; a Parse table reading is derived, native table text is not.
    assert asked == [[(7, 3), (7, 2), (7, 5)]]
    auto = [p for p in visuals.values() if p.get("auto_attached")]
    assert [p["cited_by"] for p in auto] == [["PDF:7:p3:c3", "PDF:7:p3:c3"], ["PDF:7:p2:c2"], ["PDF:7:p5:c5"]]
    # A claim's check gets the page images of the passages it cites, and only those.
    cites_three = {"text": "A reading.", "support": [{"citation": "PDF:7:p3:c3"}]}
    cites_one = {"text": "Native.", "support": [{"citation": "PDF:7:p1:c1"}]}
    assert [p["physical_page"] for p in chat._claim_visuals(cites_three, visuals)] == [3]
    assert chat._claim_visuals(cites_one, visuals) == []
    requests, _ = chat._prepare_claim_checks([cites_three, cites_one], {"PDF:7:p3:c3": "page 3", "PDF:7:p1:c1": "page 1"}, "", visuals)
    schemas = [r[2]["response_format"]["json_schema"]["schema"]["$defs"]["_ClaimVerdict"]["properties"] for r in requests]
    assert "difference" in schemas[0] and "difference" not in schemas[1]
    assert isinstance(requests[0][1][-1].content, list) and isinstance(requests[1][1][-1].content, str)


def test_a_user_selected_page_goes_to_checks_of_claims_citing_its_derived_text(monkeypatch):
    """WP-09 gate: a claim cited a transcription of a user-selected page, and its check did not receive that page."""
    from app.services.document_visuals import _packet
    from app.workflows import chat
    monkeypatch.setattr(chat, "get_fast_chat_model", lambda: object())
    user = _packet(7, "a" * 64, 2, b"%PDF-user", "application/pdf")
    visuals = asyncio.run(chat._auto_visuals(None, [_record(2, "transcription")], {user["id"]: user}))
    claim = {"text": "X marks on the 2nd.", "support": [{"citation": "PDF:7:p2:c2"}]}
    assert [p["physical_page"] for p in chat._claim_visuals(claim, visuals)] == [2]
    requests, _ = chat._prepare_claim_checks([claim], {"PDF:7:p2:c2": "page 2"}, "", visuals)
    assert isinstance(requests[0][1][-1].content, list)
    assert "difference" in requests[0][2]["response_format"]["json_schema"]["schema"]["$defs"]["_ClaimVerdict"]["properties"]


def test_auto_attach_is_skipped_without_a_visual_answer_model(monkeypatch):
    from app.workflows import chat
    monkeypatch.setenv("CHAT_VISUAL_MODELS", "none")
    get_settings.cache_clear()
    try:
        assert asyncio.run(chat._auto_visuals(None, [_record(3)], {})) == {}
    finally:
        get_settings.cache_clear()
