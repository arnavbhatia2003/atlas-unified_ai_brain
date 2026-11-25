"""Part 4 grading aid (copied from holdout-last-20261124/case_digest.py, plus attempts and step messages): per-case digest of the cases that ran (question, gold, answer, citations, checks, chain events, status
rows). Reads only report["cases"], so the gold of the not-run cases is never opened. No model calls.
Usage: case_digest.py <sealed-run.json> <output.txt>"""
import json, sys
from pathlib import Path

run = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
lines = []
for n, item in enumerate(run["cases"], 1):
    case, result = item["case"], item.get("result") or {}
    lines += [f"===== {n}. {case['id']} [{case['category']}] {item['seconds']} s calls={item['calls']} service_failure={item['service_failure']}",
              "QUESTION: " + case["question"], "EXPECTED: " + json.dumps(case.get("expected"), ensure_ascii=False),
              "REQUIRED_FACTS: " + json.dumps(case.get("required_facts"), ensure_ascii=False),
              "LITERAL_GROUPS: " + json.dumps(case.get("literal_groups"), ensure_ascii=False),
              "PHRASE_GROUPS: " + json.dumps(case.get("phrase_groups"), ensure_ascii=False),
              "SOURCE_PAGE_GROUPS: " + json.dumps(case.get("source_page_groups")), "VISUAL_PAGES: " + json.dumps(case.get("visual_pages")),
              f"ANSWER_MODE: {result.get('answer_mode')} answerable={result.get('answerable')} confidence={result.get('confidence')} intent={result.get('intent')}",
              "ANSWER:\n" + str(result.get("answer")),
              "CITATIONS: " + json.dumps([(c.get("document_id"), c.get("page"), c.get("chunk_index")) for c in result.get("citations") or []]),
              "CLAIMS: " + json.dumps([{k: c.get(k) for k in ("text", "supported", "status", "verdict", "citations", "pages")} for c in result.get("claims") or []], ensure_ascii=False, default=str)[:3000],
              "WARNINGS: " + json.dumps({k: result.get(k) for k in ("coverage_warning", "parsing_warnings", "retrieval_warnings", "contradictions")}, ensure_ascii=False, default=str)[:1500],
              "CHECKS: " + json.dumps(item.get("checks"), ensure_ascii=False, default=str),
              "GENERATIONS: " + json.dumps((result.get("metrics") or {}).get("generations"), default=str),
              "CHAIN_EVENTS: " + json.dumps(item.get("chain_events"), ensure_ascii=False, default=str),
              "STATUS_ROWS: " + json.dumps([(r["id"], r["model"], r["kind"], r["status"], r["provider_status"]) for r in item["new_status_rows"]]),
              "ATTEMPTS: " + json.dumps([(r["id"], r["model"].split("/")[-1], r["kind"], r["status"], r["provider_status"]) for r in item["attempts"]]),
              "STEP_MESSAGES: " + json.dumps([(e.get("step"), e.get("message")) for e in item.get("events") or [] if e.get("step") != "token" and e.get("message")], ensure_ascii=False)[:4000], ""]
Path(sys.argv[2]).write_text("\n".join(lines), encoding="utf-8")

