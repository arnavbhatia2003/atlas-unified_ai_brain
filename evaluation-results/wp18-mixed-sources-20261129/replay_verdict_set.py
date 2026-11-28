"""WP-18 fix round, offline: replay the WP-13 120-claim verdict set through the current deterministic gate and the
retained Super VL isolated verdicts, and through the completeness v2 abstention rule. No model call.
Run from backend/: .venv/Scripts/python.exe ../evaluation-results/wp18-mixed-sources-20261129/replay_verdict_set.py
"""
import json
from pathlib import Path
from app.services.evidence import evidence_spans
from app.workflows import chat
WP13 = Path(__file__).resolve().parents[1] / "wp13-verifier-20261128"
data = json.loads((WP13 / "verdict-set.json").read_text(encoding="utf-8"))
rows = [json.loads(l) for l in (WP13 / "results/nemotron-3.5-super-vl-120b-a12b-isolated.jsonl").read_text(encoding="utf-8").splitlines()]
model = {i: bool(r.get("verdicts", {}).get(i, {}).get("supported", False)) for r in rows for i in r["items"]}
changed, false_accepts, accepted_wrong_before, exemptions = [], [], [], []
for item in data["items"]:
    support = [{"citation": key, "quote": ""} for key in item["passages"]]
    claim = {"text": item["claim"], "support": support}
    gate = chat._arithmetic_issue(claim, item["question"]) or chat._literal_issue(claim, item["question"], None, item["passages"])
    if bool(gate) != bool(item["deterministic_gate"]):
        changed.append(item["id"])
    accepted = not gate and model.get(item["id"], False)
    accepted_before = not item["deterministic_gate"] and model.get(item["id"], False)
    if accepted and not item["label_supported"]:
        false_accepts.append(item["id"])
    if accepted_before and not item["label_supported"]:
        accepted_wrong_before.append(item["id"])
    # The v2 rule can only drop a requirement of an empty answer whose evidence is all record fields; offer it this
    # claim's passage as evidence for an empty answer and count any requirement it would drop.
    spans = evidence_spans(item["passages"])
    if chat._absent_record_identifier(item["claim"], list(spans)[:4], item["question"], spans):
        exemptions.append(item["id"])
report = {"items": len(data["items"]), "gate_changed": changed, "pipeline_false_accepts_now": false_accepts,
          "pipeline_false_accepts_wp13": accepted_wrong_before, "new_false_accepts": sorted(set(false_accepts) - set(accepted_wrong_before)),
          "completeness_v2_exemptions_on_document_evidence": exemptions,
          "claim_check_prompt": chat.PROMPT_VERSIONS["claim_check"], "completeness_prompt": chat.PROMPT_VERSIONS["completeness"]}
out = Path(__file__).with_name("verdict-set-replay.json")
out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
print(json.dumps(report, indent=1))
