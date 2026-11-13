"""Literal identifiers must survive lexical retrieval and semantic reranking."""
import asyncio
import json
import re
from uuid import uuid4
from types import SimpleNamespace

import asyncpg
import pytest

from app.config import get_settings
from app.workflows.retrieval import document_search, hybrid_search


@pytest.mark.parametrize("identifier", ["ZX-0007", "A9.04", "QX_013", "AA:00:12", "00001234"])
def test_record_lookup_finds_raw_identifiers_without_question_words(identifier):
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        tx = conn.transaction()
        await tx.start()
        try:
            system = "identifier-test-" + uuid4().hex
            for i, serial in enumerate([identifier + "0", identifier.replace("0", "", 1), identifier]):
                await conn.execute("insert into source_records(system,record_id,semantic_text,raw_json) values($1,$2,$3,$4::jsonb)",
                                   system, f"{system}:{i}", "Cooling module inspection record.", json.dumps({"vendor": {"serial": serial}}))
            result = await hybrid_search(conn, f"Find the record for serial {identifier}.", k=1)
            assert result and result[0].citation == f"{system}:2"
            assert result[0].raw["matched_identifiers"] == [identifier]
        finally:
            await tx.rollback()
            await conn.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("query,expected", [
    ("What is the interval for ZX-0007?", ["ZX-0007"]),
    ("Compare ZX-0007 and ZX-0008.", ["ZX-0007", "ZX-0008"]),
    ("Find serial number 00001234.", ["00001234"]),
    ("00001234", ["00001234"]),
    ("Inspect every 17 days at 12 bar.", []),
    ("Explain this document.", []),
])
def test_literal_candidate_scope(query, expected):
    from app.workflows.retrieval import _identifier_patterns
    assert list(_identifier_patterns(query)) == expected


@pytest.mark.parametrize("text,expected", [
    ("Serial ZX-0007. Replace after 17 days.", ["ZX-0007"]),
    ('{"serial":"ZX-0007"}', ["ZX-0007"]),
    ("ZX-00070 ZX-007 ZX0007 ZX.0007 XZX-0007 ZX-0007.A ZX-0007/1", []),
    ("zx-0007", []),
])
def test_literal_matching_keeps_case_separators_and_leading_zeros(text, expected):
    from app.workflows.retrieval import _identifier_patterns, _matched_identifiers
    assert _matched_identifiers(text, _identifier_patterns("Find ZX-0007")) == expected


def test_repeated_identifiers_do_not_crowd_out_ranked_procedure_context():
    from app.workflows.retrieval import _literal_first
    assert _literal_first(["warning", "step"], ["cover", "heading", "footer"], 4) == ["cover", "heading", "warning", "step"]
    assert _literal_first(["wrong-model", "correct-model"], ["correct-model"], 1) == ["correct-model"]


@pytest.mark.parametrize("kind", ["record", "document"])
def test_literal_priority_survives_semantic_reranking(monkeypatch, kind):
    from app.workflows import retrieval
    from app.services import llm, rate_limit
    settings = get_settings().model_copy(update={"embeddings_enabled": True})
    monkeypatch.setattr(retrieval,"get_settings",lambda:settings)
    vector = [1.0] + [0.0]*2047
    monkeypatch.setattr(retrieval,"get_embedding_client",lambda:SimpleNamespace(embed_query=lambda q:vector))
    calls = []
    async def rerank(*,documents,query):
        calls.append(query)
        # Deliberately return the wrong identifier: this checks a deterministic contract, not model quality.
        return [next(d for d in documents if "ZX-00070" in d.page_content)]
    monkeypatch.setattr(llm,"get_reranker",lambda k:SimpleNamespace(acompress_documents=rerank))
    monkeypatch.setattr(rate_limit,"get_rate_limiter",lambda:SimpleNamespace(acquire=lambda **kw:None))
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url,timeout=5)
        tx = conn.transaction()
        await tx.start()
        try:
            literal = json.dumps(vector)
            if kind == "record":
                system = "rerank-test-" + uuid4().hex
                for i, serial in enumerate(["ZX-00070", "ZX-0007"]):
                    await conn.execute("insert into source_records(system,record_id,semantic_text,raw_json,embedding) values($1,$2,$3,$4::jsonb,$5::vector)",
                                       system,f"{system}:{i}",f"Module {serial}.",json.dumps({"serial":serial}),literal)
                result = await hybrid_search(conn,"Find module ZX-0007",k=1)
                assert result[0].citation == f"{system}:1"
            else:
                doc = await conn.fetchval("insert into document_parses(system,filename,sha256,parsed) values('test','rerank.pdf',$1,'{}') returning id",uuid4().hex*2)
                await conn.executemany("insert into document_chunks(document_id,chunk_index,page,text,embedding,embedding_model) values($1,$2,$3,$4,$5::vector,$6)",
                                      [(doc,i,i+1,f"Module {serial}. "*5000,literal,settings.embedding_model) for i,serial in enumerate(["ZX-00070","ZX-0007"])])
                result = await document_search(conn,"Find module ZX-0007",doc,k=1)
                assert result[0].raw["page"] == 2
            assert calls and result[0].raw["matched_identifiers"] == ["ZX-0007"]
        finally:
            await tx.rollback()
            await conn.close()
    asyncio.run(scenario())


def test_native_register_keeps_near_collision_rows_together():
    from pathlib import Path
    from app.services.documents import parse_pdf_fast
    folder = Path(__file__).parent / "fixtures/manual_exam"
    rows = {"HZ-00017": "F-A017 SIM-SENSOR HZ-00017 BENCH-WEST", "HZ-00117": "F-A117 SIM-SENSOR HZ-00117 BENCH-EAST",
            "HZ-00017-A": "F-B017 SIM-SENSOR HZ-00017-A BENCH-NORTH", "hz-00017": "F-C017 SIM-SENSOR hz-00017 BENCH-SOUTH"}
    cases = [c for c in json.loads((folder / "adversarial-cases.json").read_text(encoding="utf-8"))
             if c["id"].startswith("serial-near-collision")]
    assert len(cases) == 3

    async def scenario():
        data = (folder / "controlled/site-register.pdf").read_bytes()
        parsed = await parse_pdf_fast(data, "site-register.pdf")
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        tx = conn.transaction()
        await tx.start()
        try:
            doc = await conn.fetchval("insert into document_parses(system,filename,sha256,parsed) values('test','register.pdf',$1,'{}') returning id", uuid4().hex * 2)
            await conn.executemany("insert into document_chunks(document_id,chunk_index,page,text) values($1,$2,$3,$4)",
                                   [(doc, i, c.page, c.text) for i, c in enumerate(parsed.chunks)])
            for case in cases:
                result = await document_search(conn, case["question"], doc, k=12)
                texts = [" ".join(r.text.split()) for r in result]
                for group in case["literal_groups"]:
                    assert any(value in text for value in group for text in texts), (case["id"], group)
                asked = [serial for serial in rows if re.search(r"(?<![\w-])" + re.escape(serial) + r"(?![\w-])", case["question"])]
                assert asked, case["id"]
                for serial in asked:
                    # The serial, asset tag and station must arrive in one passage, not as separate fragments.
                    assert any(rows[serial] in text for text in texts), (case["id"], serial)
        finally:
            await tx.rollback()
            await conn.close()
    asyncio.run(scenario())


def test_long_document_prefers_full_identifier_over_partial_and_normalized_variants():
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url, timeout=5)
        tx = conn.transaction()
        await tx.start()
        try:
            doc = await conn.fetchval("insert into document_parses(system,filename,sha256,parsed) values('test','identifiers.pdf',$1,'{}') returning id", uuid4().hex * 2)
            rows = [(doc, i, i+1, "Cooling module inspection ZX-00070 ZX0007 ZX-007 ZX.0007. " * 75) for i in range(24)]
            rows.append((doc,24,25,"Serial ZX-0007. Replacement interval is 17 days."))
            await conn.executemany("insert into document_chunks(document_id,chunk_index,page,text) values($1,$2,$3,$4)", rows)
            result = await document_search(conn,"What inspection interval applies to ZX-0007?",doc,k=1)
            assert result[0].raw["page"] == 25
            assert result[0].raw["matched_identifiers"] == ["ZX-0007"]
            assert result[0].similarity > 0  # Keep the existing lexical score when candidates overlap.
        finally:
            await tx.rollback()
            await conn.close()
    asyncio.run(scenario())
