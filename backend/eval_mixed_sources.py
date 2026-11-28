"""Live WP-18 gate: All-sources answers over records and documents together. Spends NVIDIA (and fallback Gemini) calls.
The labelled records are ingested inside one transaction on the configured database and always rolled back, so
only the durable attempt ledger and stage telemetry rows remain. Uploaded documents are read, never changed.
  python eval_mixed_sources.py --out report.json [--max-nvidia 60] [--max-gemini 20]
"""
from __future__ import annotations
import argparse
import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

os.environ["LANGSMITH_TRACING"] = os.environ["LANGCHAIN_TRACING_V2"] = "false"
import asyncpg
from app import db
from app.config import get_settings
from app.services import pipeline
from app.services.chat_budget import chat_budget
from app.services.telemetry import run_timeline
from app.workflows.chat import build_chat_graph
from evaluate import grade

CASES = Path(__file__).parent / "tests/fixtures/mixed_sources/cases.json"
TABLES = ("source_records", "unified_assets", "asset_identifiers", "edges", "okf_documents", "document_parses", "document_chunks")


async def _usage(prefix):
    async with db.get_pool().acquire() as c:
        rows = await c.fetch("select provider, status, provider_status, count(*) n from chat_model_attempts where run_id like $1 "
                             "group by 1,2,3", prefix + "%")
    return [dict(r) for r in rows]


def _calls(usage, provider):
    return sum(r["n"] for r in usage if r["provider"] == provider)


async def main(out: Path, max_nvidia: int, max_gemini: int):
    data = json.loads(CASES.read_text(encoding="utf-8"))
    prefix = f"eval-mixed-{uuid4().hex[:8]}"
    await db.init_pool()
    conn = await asyncpg.connect(get_settings().database_url)
    database = await conn.fetchval("select current_database()")
    test_database = os.environ.get("ATLAS_TEST_DATABASE_URL", "").rsplit("/", 1)[-1].split("?")[0]
    if os.environ.get("DATABASE_URL") or database == test_database:  # The manuals live in the application database.
        await conn.close()
        await db.close_pool()
        raise SystemExit(f"Refusing to run on database {database!r}: unset DATABASE_URL so backend/.env selects the application database")
    baseline = {t: await conn.fetchval(f"select count(*) from {t}") for t in TABLES}
    documents = {r["filename"]: r["id"] for r in await conn.fetch("select id, filename from document_parses")}
    report = {"scope": "WP-18 development cases (synthetic records, public manual); automatic checks need human review",
              "run_prefix": prefix, "database": database, "caps": {"nvidia": max_nvidia, "google_genai": max_gemini}, "cases": []}
    transaction = conn.transaction()
    await transaction.start()
    original_pool = pipeline.get_pool

    class TransactionPool:
        @asynccontextmanager
        async def acquire(self):
            yield conn
    pipeline.get_pool = lambda: TransactionPool()
    try:
        with chat_budget(f"{prefix}-ingest", lambda *a, **k: None, max_calls=max_nvidia, max_tokens=float("inf"), timeout=900):
            events = [e async for e in pipeline.ingest_records(data["systems"])]
        report["ingest"] = {"final": events[-1], "warnings": events[-1].get("warnings")}
        graph = build_chat_graph()
        for case in data["cases"]:
            usage = await _usage(prefix)
            if any(r["provider_status"] == 429 for r in usage):
                report["stopped"] = "HTTP 429"
                break
            left = max_nvidia - _calls(usage, "nvidia")
            if left <= 0 or _calls(usage, "google_genai") >= max_gemini:
                report["stopped"] = "call cap reached"
                break
            run_id, events, started = f"{prefix}-{case['id']}", [], time.perf_counter()
            with chat_budget(run_id, lambda *a, **k: None, max_calls=left, max_tokens=float("inf"), timeout=600):
                try:
                    async for event in graph.astream({"conn": conn, "message": case["question"], "stages": []}, stream_mode="custom"):
                        events.append(event)
                except Exception as exc:
                    events.append({"step": "error", "message": f"{type(exc).__name__}: {str(exc)[:200]}"})
            result = next((e["result"] for e in reversed(events) if e.get("step") == "complete" and e.get("result")), {})
            graded_case = {**case, **({"source_page_groups": {str(documents[name]): groups for name, groups in case["source_page_groups"].items()}}
                                      if case.get("source_page_groups") else {})}
            async with db.get_pool().acquire() as c:
                timeline = await run_timeline(c, run_id)
            after = await _usage(run_id)
            report["cases"].append({
                "id": case["id"], "scenario": case["scenario"], "question": case["question"], "seconds": round(time.perf_counter() - started, 1),
                "grade": grade(graded_case, result), "first_failed_stage": timeline["first_failed_stage"],
                "calls": {"nvidia": _calls(after, "nvidia"), "google_genai": _calls(after, "google_genai")},
                "answer": result.get("answer"), "answer_mode": result.get("answer_mode"), "intent": result.get("intent"),
                "searched": result.get("searched"), "claims": result.get("claims"),
                "citations": [c.get("id") if isinstance(c, dict) else c for c in result.get("citations", [])],
                "events": [{k: v for k, v in e.items() if k not in ("result", "text")} for e in events if e.get("step") != "token"]})
            print(case["id"], "PASS" if report["cases"][-1]["grade"]["automatic_checks_pass"] else "FAIL", flush=True)
    finally:
        pipeline.get_pool = original_pool
        await transaction.rollback()
        report["database_preserved"] = baseline == {t: await conn.fetchval(f"select count(*) from {t}") for t in TABLES}
        usage = await _usage(prefix)
        report["calls"] = {"nvidia": _calls(usage, "nvidia"), "google_genai": _calls(usage, "google_genai"), "ledger": usage}
        report["passed"] = sum(c["grade"]["automatic_checks_pass"] for c in report["cases"])
        out.write_text(json.dumps(report, indent=1, default=str, ensure_ascii=False) + "\n", encoding="utf-8")
        await conn.close()
        await db.close_pool()
    print(json.dumps({k: report[k] for k in ("passed", "calls", "database_preserved")}, default=str))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--max-nvidia", type=int, default=60)
    parser.add_argument("--max-gemini", type=int, default=20)
    args = parser.parse_args()
    if args.out.exists():
        raise SystemExit("Report exists; choose a new file")
    asyncio.run(main(args.out, args.max_nvidia, args.max_gemini))
