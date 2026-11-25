"""Part 1(b): measured chat-attempt latency from the retained app ledger, by role, for the retained sealed/dev runs.
Read-only. Refuses to run unless DATABASE_URL is the loopback app DB on port 5433. Prints no URL, key or prompt.
Role per attempt comes from the run's event order: before 'route' = topic check; after 'answer' or
'answer_validation' = draft or correction; after 'claim_check'/'coverage' = check. A draft emits 'generation' on its
first streamed chunk, so a draft row without a finish time never produced a chunk before its fallback timeout.
Ledger duration = finished_at - started_at (dispatch to final response; for streamed drafts that is the whole stream).
Usage: measure_latency.py <output.json>"""
import asyncio, json, statistics, sys
from pathlib import Path
from urllib.parse import urlparse
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings  # noqa: E402
import asyncpg  # noqa: E402

RUNS = ["practice-holdout-20261123/run/holdout-run-01.json", "holdout-fixes-20261124/part2/dev-run.json",
        "holdout-fixes-20261124/part3/holdout-run.json", "holdout-final-20261124/sealed-run.json",
        "holdout-last-20261124/sealed-run.json"]
out = Path(sys.argv[1])
s = get_settings()
url = urlparse(s.database_url)
if not (url.hostname in ("127.0.0.1", "localhost") and url.port == 5433):
    raise SystemExit("DATABASE_URL is not the loopback app database on port 5433; refusing")

roles = {}
for rel in RUNS:
    data = json.loads((ROOT / "evaluation-results" / rel).read_text(encoding="utf-8"))
    for case in data.get("cases", []):
        phase = "topic"
        for event in case.get("events") or []:
            step = event.get("step")
            if step == "route":
                phase = "retrieval"
            elif step in ("answer", "answer_validation"):
                phase = "draft"
            elif step in ("claim_check", "claim_check_reused", "coverage"):
                phase = "check"
            elif step == "model_attempt" and event.get("kind") == "chat":
                roles[event["attempt_id"]] = (phase, rel.split("/")[0])


def summary(values):
    if not values:
        return None
    values = sorted(values)
    pick = lambda q: values[min(len(values) - 1, round(q * (len(values) - 1)))]
    return {"n": len(values), "min": round(values[0], 1), "p50": round(statistics.median(values), 1),
            "p90": round(pick(0.9), 1), "p95": round(pick(0.95), 1), "max": round(values[-1], 1),
            "over_seconds": {t: sum(v > t for v in values) for t in (15, 20, 25, 30)}}


async def main():
    conn = await asyncpg.connect(s.database_url, timeout=10)
    try:
        rows = await conn.fetch("select id, model, status, provider_status, actual_tokens, extract(epoch from finished_at-started_at)::float as seconds "
                                "from chat_model_attempts where kind='chat' and not pending and id=any($1::bigint[]) order by id", list(roles))
        every = await conn.fetch("select extract(epoch from finished_at-started_at)::float as seconds from chat_model_attempts "
                                 "where kind='chat' and model=$1 and status='succeeded' and not pending", "nvidia/nemotron-3.5-super-vl-120b-a12b")
    finally:
        await conn.close()
    groups = {}
    for r in rows:
        phase, _ = roles[r["id"]]
        outcome = "succeeded" if r["status"] == "succeeded" else (f"http_{r['provider_status']}" if r["provider_status"] else
                                                                    "timeout_or_cancelled")
        groups.setdefault(r["model"], {}).setdefault(phase, {}).setdefault(outcome, []).append(r["seconds"])
    report = {"source": "chat_model_attempts joined to retained run events", "runs": RUNS,
              "fallback_timeout_seconds_at_measurement": s.chat_fallback_timeout_seconds,
              "generation_timeout_seconds_at_measurement": s.chat_generation_timeout_seconds,
              "attempts_matched": len(rows), "attempts_in_events": len(roles),
              "all_ledger_super_vl_succeeded_chat": summary([r["seconds"] for r in every if r["seconds"] is not None]),
              "latency_seconds": {m: {p: {o: (summary([v for v in vals if v is not None]) or {}) | {"no_finish_time": sum(v is None for v in vals)}
                                          for o, vals in outcomes.items()} for p, outcomes in phases.items()} for m, phases in groups.items()}}
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["latency_seconds"], indent=1))


asyncio.run(main())
