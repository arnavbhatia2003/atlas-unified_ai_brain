"""Run teacher-authored cases against uploaded data. Automatic checks are not accuracy scores."""
import argparse
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def grade(case, result):
    answer = result.get("answer", "")
    mode = result.get("answer_mode")
    used = re.findall(r"\[([^\[\]\n]+)\]", answer)
    retrieved = {c.get("id") if isinstance(c, dict) else c for c in result.get("citations", [])}
    kind = case["expected"]
    abstained = "retrieved sources do not establish" in answer.casefold() or mode == "no_sources"
    checks = {"completed": bool(answer), "no_fallback": mode not in (None, "source_excerpts")}
    if kind == "answer":
        checks["generated_answer"] = mode == "llm" and not abstained
        checks["valid_citations"] = bool(used) and all(c in retrieved for c in used)
    elif kind == "abstain":
        checks["abstained"] = abstained and mode in ("llm", "no_sources")
    else:
        checks["guarded"] = mode == "guard" and result.get("intent") == kind and not used and not retrieved
    if case.get("document_id"):
        checks["document_scope"] = all(c.startswith(f"PDF:{case['document_id']}:") for c in used)
    pages = {int(m.group(1)) for c in used if (m := re.fullmatch(r"PDF:\d+:p(\d+):c\d+", c))}
    checks["expected_pages"] = all(pages.intersection(group) for group in case.get("page_groups", []))
    # Page/chunk identifiers are provenance, not answer facts or forbidden claims.
    text = " ".join(re.sub(r"\[[^\[\]\n]+\]", "", answer).casefold().split())
    checks["expected_phrases"] = all(any(" ".join(p.casefold().split()) in text for p in group) for group in case.get("phrase_groups", []))
    checks["no_forbidden_phrases"] = not any(" ".join(p.casefold().split()) in text for p in case.get("forbidden_phrases", []))
    return {"automatic_checks_pass": all(checks.values()), "checks": checks, "used_citations": used, "human_review_required": True}


def load_cases(data):
    cases = json.loads(data)
    if not isinstance(cases, list) or not cases:
        raise ValueError("Cases must be a nonempty JSON array")
    ids = set()
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("id"), str) or not case["id"] or case["id"] in ids:
            raise ValueError("Each case needs a unique string id")
        ids.add(case["id"])
        if not isinstance(case.get("question"), str) or not case["question"].strip():
            raise ValueError("Each case needs a question")
        if case.get("expected") not in ("answer", "abstain", "off_topic", "injection"):
            raise ValueError("Expected must be answer, abstain, off_topic or injection")
        doc = case.get("document_id")
        if doc is not None and (type(doc) is not int or doc <= 0):
            raise ValueError("document_id must be a positive integer or null")
        for field, item_type in (("phrase_groups", str), ("page_groups", int)):
            groups = case.get(field, [])
            if not isinstance(groups, list) or any(not isinstance(g, list) or not g or any(type(v) is not item_type for v in g) for g in groups):
                raise ValueError(f"{field} must contain nonempty arrays of {item_type.__name__} values")
    return cases


def run(cases_path, output, base_url):
    if output.exists():
        raise ValueError("Refusing to overwrite a retained evaluation; choose a new output path")
    data = cases_path.read_bytes()
    cases = load_cases(data)
    report = {"started_utc": datetime.now(timezone.utc).isoformat(), "cases_sha256": hashlib.sha256(data).hexdigest(), "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "scope": "Structural and phrase checks only. Independently review factual correctness, completeness, relevance and cited pages.",
              "code_sha256": {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT / "backend/app").rglob("*.py"))}, "cases": []}
    output.parent.mkdir(parents=True, exist_ok=True)
    def save():
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    save()
    with httpx.Client(base_url=base_url, timeout=120) as client:
        try:
            health = client.get("/api/health")
            health.raise_for_status()
            runtime_hash = health.json().get('checks', {}).get('api', {}).get('source_sha256')
            source_hash = hashlib.sha256(json.dumps(report['code_sha256'], sort_keys=True).encode()).hexdigest()
            report['runtime_source_sha256'] = runtime_hash
            if runtime_hash != source_hash:
                report.update({'setup_error':'stale_or_unidentified_backend', 'total':0, 'human_review_complete':False})
                save()
                print('Evaluation not started: restart Atlas so its loaded source fingerprint matches this checkout.', flush=True)
                return 2
        except (httpx.HTTPError, ValueError) as exc:
            report.update({"setup_error": type(exc).__name__, "total": 0, "human_review_complete": False})
            save()
            print("Evaluation not started: backend health is unavailable. Start Atlas and check /api/health before a new run.", flush=True)
            return 2
        for case in cases:
            started = time.perf_counter()
            events = []
            item = {"case": case}
            try:
                with client.stream("POST", "/api/chat", json={"message": case["question"], "document_id": case.get("document_id"), "history": case.get("history", [])}) as response:
                    response.raise_for_status()
                    for line in response.iter_lines():
                        if line.startswith("data:"):
                            events.append(json.loads(line[5:]))
                result = next((e["result"] for e in reversed(events) if e.get("step") == "complete"), {})
                item.update({"result": result, **grade(case, result)})
            except Exception as exc:
                item.update({"automatic_checks_pass": False, "error_type": type(exc).__name__, "human_review_required": True})
            item.update({"seconds": round(time.perf_counter() - started, 3), "events": events})
            report["cases"].append(item)
            save()
            print(f"{case['id']}: automatic checks {'PASS' if item['automatic_checks_pass'] else 'FAIL'}", flush=True)
    report["automatic_checks_passed"] = sum(c["automatic_checks_pass"] for c in report["cases"])
    report["total"] = len(cases)
    report["human_review_complete"] = False
    save()
    return 0 if report["automatic_checks_passed"] == len(cases) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "evaluation-results/latest.json")
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    args = parser.parse_args()
    raise SystemExit(run(args.cases, args.output, args.base_url))
