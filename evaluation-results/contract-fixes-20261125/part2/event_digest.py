"""Part 4 grading aid: per case, the answer, checks and every non-routine event with all its fields. No model calls.
Usage: event_digest.py <dev-run.json> <output.txt>"""
import json, sys
from pathlib import Path
SKIP = {"token", "model_attempt", "model_attempt_finished", "verification_complete", "generation", "answer_stage"}
run = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
lines = []
for n, item in enumerate(run["cases"], 1):
    result = item.get("result") or {}
    lines += [f"===== {n}. {item['case']['id']} mode={result.get('answer_mode')} answerable={result.get('answerable')}",
              "ANSWER:\n" + str(result.get("answer"))[:2500], "CHECKS: " + json.dumps(item.get("checks"))]
    for e in item.get("events") or []:
        if e.get("step") not in SKIP and e.get("step") != "complete":
            lines.append("EVENT " + json.dumps(e, ensure_ascii=False, default=str)[:1500])
    lines.append("ATTEMPTS: " + json.dumps([(r["id"], r["model"].split("/")[-1], r["kind"], r["status"], r["provider_status"],
                                            str(r["started_at"])[11:19], str(r["finished_at"])[11:19]) for r in item["attempts"]]))
    lines.append("")
Path(sys.argv[2]).write_text("\n".join(lines), encoding="utf-8")
