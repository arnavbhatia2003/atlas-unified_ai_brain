"""WP-15 gate report: each rerun case with its category, automatic checks, answer mode and first failed stage.
The first failed stage is telemetry.run_timeline over the retained run_stages rows (read-only, app database).
Also writes the grading aid (question, gold and answer) for review. No model calls; prints no settings or URLs.
Usage (from the repository root): stage_digest.py <dev-run.json> <stages.json> <case-digest.txt>"""
import asyncio, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
import asyncpg  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.services.telemetry import run_timeline  # noqa: E402
run = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))


async def main():
    conn = await asyncpg.connect(get_settings().database_url, timeout=10)
    try:
        rows = []
        for item in run["cases"]:
            result = item.get("result") or {}
            timeline = await run_timeline(conn, result["run_id"]) if result.get("run_id") else None
            rows.append({"id": item["case"]["id"], "category": item["case"]["category"],
                         "automatic_checks_pass": item["automatic_checks_pass"], "answer_mode": result.get("answer_mode"),
                         "calls": item["calls"], "seconds": item["seconds"], "service_failure": item["service_failure"],
                         "first_failed_stage": timeline and timeline["first_failed_stage"],
                         "failed_stages": timeline and [(s["stage"], s["item"], s["error_class"]) for s in timeline["stages"] if s["status"] == "failed"]})
        return rows
    finally:
        await conn.close()


rows = asyncio.run(main())
Path(sys.argv[2]).write_text(json.dumps({"cases": rows, "not_run": run["not_run"], "stop_reason": run.get("stop_reason"),
                                         "used": (run.get("counts_after") or {}).get("used")}, indent=1, default=str), encoding="utf-8")
lines = []
for item in run["cases"]:
    case, result = item["case"], item.get("result") or {}
    lines += [f"===== {case['id']} [{case['category']}] pass={item['automatic_checks_pass']} calls={item['calls']}",
              "QUESTION: " + case["question"], "EXPECTED: " + json.dumps(case.get("expected"), ensure_ascii=False),
              "REQUIRED_FACTS: " + json.dumps(case.get("required_facts"), ensure_ascii=False),
              f"ANSWER_MODE: {result.get('answer_mode')}", "ANSWER:\n" + str(result.get("answer")),
              "CHECKS: " + json.dumps(item.get("checks"), ensure_ascii=False, default=str), ""]
Path(sys.argv[3]).write_text("\n".join(lines), encoding="utf-8")
print(json.dumps([[r["id"], r["category"], r["automatic_checks_pass"], r["answer_mode"], r["first_failed_stage"]] for r in rows], default=str))
