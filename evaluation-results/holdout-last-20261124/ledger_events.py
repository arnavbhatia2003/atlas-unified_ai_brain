"""Per-provider attempt counts and status events since the window start (ledger rows only; no prompts, keys or URLs).
Usage: ledger_events.py <window start UTC> <output.json>"""
import asyncio, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings  # noqa: E402
import asyncpg  # noqa: E402

since, out = sys.argv[1], Path(sys.argv[2])
PROBES = {"nvidia": 3, "gemini-3.5-flash-lite": 0}
CAPS = {"nvidia": 200, "gemini-3.5-flash-lite": 40, "gemini-4-hydrogen": 15}


async def main():
    conn = await asyncpg.connect(get_settings().database_url, timeout=10)
    try:
        rows = await conn.fetch("select id, provider, model, kind, status, pending, provider_status, provider_retry_after, actual_tokens, "
                                "started_at, finished_at from chat_model_attempts where started_at >= $1::text::timestamptz order by id", since)
    finally:
        await conn.close()
    rows = [dict(r) for r in rows]
    per = {}
    for r in rows:
        if not r["pending"]:
            key = "nvidia" if r["provider"] == "nvidia" else r["model"]
            per[key] = per.get(key, 0) + 1
    report = {"window_start_utc": since, "counting": "dispatched ledger attempts (pending=false), every status, plus standalone probe attempts",
              "probe_attempts_outside_ledger": PROBES, "dispatched_ledger_attempts": per,
              "total_with_probes": {k: per.get(k, 0) + PROBES.get(k, 0) for k in CAPS}, "caps": CAPS,
              "http_429": [r for r in rows if r["provider_status"] == 429], "http_503": [r for r in rows if r["provider_status"] == 503],
              "other_failed": [r for r in rows if r["status"] == "failed" and r["provider_status"] not in (429, 503)],
              "never_dispatched_pending": [r for r in rows if r["pending"]], "rows": rows}
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("dispatched_ledger_attempts", "total_with_probes")}),
          "429:", len(report["http_429"]), "503:", [(r["id"], r["model"]) for r in report["http_503"]],
          "other_failed:", [(r["id"], r["model"], r["provider_status"]) for r in report["other_failed"]],
          "reserved/cancelled:", [(r["id"], r["model"], r["kind"], r["status"]) for r in rows if r["status"] in ("reserved", "cancelled")],
          "pending:", len(report["never_dispatched_pending"]))

asyncio.run(main())
