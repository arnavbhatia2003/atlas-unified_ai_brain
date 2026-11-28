"""Short grading aid: per case the answer mode, a bounded answer, citation source kinds, auto-attached pages and the
validation or failure messages. Reads dev-run.json only; no model calls."""
import json, sys
from pathlib import Path
run = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
KEEP = ("draft_rejected", "validation", "correction", "claim", "failed", "error", "visual", "budget", "coverage_checklist", "generation_failed")
for item in run["cases"]:
    r = item.get("result") or {}
    print("=====", item["case"]["id"], "|", r.get("answer_mode"), "|", item["seconds"], "s", item["calls"])
    print("FACTS:", json.dumps(item["case"].get("required_facts"), ensure_ascii=False)[:600])
    if r.get("answer_mode") == "llm":
        print("ANSWER:", (r.get("answer") or "")[:1500].replace("\n", " / "))
    kinds = {}
    for c in r.get("citations") or []:
        k = "auto_visual" if c.get("auto_attached") else c.get("source_kind") or ("visual" if c.get("payload_sha256") else "?")
        kinds[k] = kinds.get(k, 0) + 1
    print("CITATION KINDS:", kinds)
    for e in item.get("events") or []:
        step = e.get("step", "")
        if any(k in step for k in KEEP):
            extra = {k: v for k, v in e.items() if k in ("issues", "error_type", "requirements")}
            print("  EV", step, "|", str(e.get("message"))[:300], "|", json.dumps(extra, ensure_ascii=False)[:900])
