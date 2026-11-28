"""WP-15 development rerun (28 November 2026), one case per category. Derived from wp09 run_cases.py.
Development evidence only: these practice-holdout and smoke cases are development/regression cases now.
Changes from holdout-last: one case file (dev-cases.json, brief order), workflow caps from ../calls-used.json
(every earlier attempt counts), the Hydrogen cap also bounded by the 20/day account limit, and calls-used.json is
read before every case and updated with every dispatched attempt after it.
Stops: a cap reached (watcher kills the backend), any other Gemini model, every chain member cooling, remaining NVIDIA
below a 22-call reservation, or 3 consecutive service-failure cases. At least 20 s between cases. No retries.
Prints no settings, URLs or secrets, and no question or gold text.
Usage: run_cases.py <output.json> <window start UTC> <backend pid> <hydrogen calls since Pacific midnight>
"""
import asyncio, hashlib, json, re, subprocess, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path
import httpx, psutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import evaluate  # noqa: E402
from evaluate import grade, load_cases, request_for_case  # noqa: E402
from app.config import get_settings  # noqa: E402
import asyncpg  # noqa: E402

CASES = (HERE / "dev-cases.json", "9c729bdc7d14785dabd8bedea248df99665b0e84761e4e8243c39b82a8d2efc3")
LEDGER = HERE / "calls.json"  # WP-15 caps: NVIDIA 240 (120 doubled, approval 1), Flash-Lite 40, Hydrogen 0
PAUSE, RESERVE, SERVICE_STOP = 20, 24, 3  # reserve: one full turn (CHAT_MAX_MODEL_CALLS=24)
FAST, HYDROGEN = "gemini-3.5-flash-lite", "gemini-4-hydrogen"
output, since, backend_pid, hydrogen_today = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
if output.exists():
    raise SystemExit("Refusing to overwrite a retained run")
book = json.loads(LEDGER.read_text(encoding="utf-8"))
BASE = {k: book["used"][k] for k in ("nvidia", FAST, HYDROGEN)}
CAPS = {k: book["caps"][k] for k in ("nvidia", FAST, HYDROGEN)}
CAPS[HYDROGEN] = min(CAPS[HYDROGEN], BASE[HYDROGEN] + max(0, 20 - hydrogen_today))  # account limit 20/day
data = CASES[0].read_bytes()
if hashlib.sha256(data).hexdigest() != CASES[1]:
    raise SystemExit("dev-cases.json hash differs; not running")
cases = load_cases(data)  # kept in the brief's order
settings = get_settings()


async def counts():
    conn = await asyncpg.connect(settings.database_url, timeout=10)
    try:
        # Dispatched attempts only (pending=false), including failed and in-flight-cancelled ones.
        rows = await conn.fetch("select id, provider, model, kind, status, provider_status, provider_retry_after, started_at, finished_at "
                                "from chat_model_attempts where started_at >= $1::text::timestamptz and not pending order by id", since)
        cooling = await conn.fetch("select provider, model from chat_model_attempts where provider_status=429 "
                                   "and started_at > now() - interval '24 hours' group by 1,2")
    finally:
        await conn.close()
    used = dict(BASE)
    other_google = []
    for r in rows:
        key = "nvidia" if r["provider"] == "nvidia" else r["model"]
        if r["provider"] != "nvidia" and key not in CAPS:
            other_google.append(dict(r))
        used[key] = used.get(key, 0) + 1
    cool = {"nvidia" if r["provider"] == "nvidia" else r["model"] for r in cooling}
    return {"used": used, "other_google": other_google, "cooling": sorted(cool),
            "all_cooling": {"nvidia", FAST, HYDROGEN} <= cool, "rows": [dict(r) for r in rows],
            "status_rows": [dict(r) for r in rows if r["status"] == "failed" or r["provider_status"] is not None]}


def hard_stop(c):
    if c["other_google"]:
        return "other_gemini_model_called"
    for key, cap in CAPS.items():
        if c["used"].get(key, 0) >= cap if cap else c["used"].get(key, 0) > 0:  # a zero cap stops on its first call
            return f"cap_reached:{key}"
    if any(r["provider_status"] == 429 for r in c["rows"]):
        return "http_429"
    if c["all_cooling"]:
        return "every_provider_cooling"
    return None


def record(case_id, new_rows):
    """Add every dispatched attempt of one case to the workflow ledger."""
    b = json.loads(LEDGER.read_text(encoding="utf-8"))
    for r in new_rows:
        key = "nvidia" if r["provider"] == "nvidia" else r["model"]
        b["used"][key] = b["used"].get(key, 0) + 1
        code = r["provider_status"]
        if code in (429, 503, 410):
            b["status_counts"][f"http_{code}"] += 1
        b["attempts"].append({"part": "cases", "model": r["model"], "provider": r["provider"], "kind": r["kind"],
                              "purpose": f"development rerun {case_id}", "utc": str(r["started_at"]),
                              "status": r["status"], "http": code, "ledger_id": r["id"],
                              "file": output.name})
    LEDGER.write_text(json.dumps(b, indent=4, ensure_ascii=False), encoding="utf-8")
    return b["used"]


stop_reason, stop_where = None, None
current = {"id": None}
def kill(reason):
    global stop_reason, stop_where
    stop_reason, stop_where = reason, current["id"]
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(backend_pid)], capture_output=True)


def watcher(done):
    while not done.is_set():
        try:
            c = asyncio.run(counts())
        except Exception:
            time.sleep(2); continue
        reason = hard_stop(c)
        if reason and stop_reason is None:
            kill(reason); return
        time.sleep(1)


def service_failure(item):
    result = item.get("result") or {}
    if item.get("error_type") or not result or result.get("service_error"):
        return True
    return result.get("answer_mode") == "source_excerpts" and bool(item["new_status_rows"])


sources = json.loads((ROOT / "evaluation-results/practice-holdout-20261123/sources.json").read_text(encoding="utf-8"))
report = {"label": "DEVELOPMENT EVIDENCE: practice-holdout/smoke cases rerun as development/regression cases; not holdout accuracy",
          "started_utc": datetime.now(timezone.utc).isoformat(), "case_file": {CASES[0].name: CASES[1]},
          "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
          "evaluate_sha256": hashlib.sha256(Path(evaluate.__file__).read_bytes()).hexdigest(),
          "scope": "Structural and phrase checks only. Independently review factual correctness, completeness, relevance and cited pages.",
          "rules": {"caps": CAPS, "base_used_before_part4": BASE, "hydrogen_since_pacific_midnight_at_start": hydrogen_today,
                    "window_start_utc": since, "pause_seconds_between_cases": PAUSE, "nvidia_reserve_per_case": RESERVE,
                    "consecutive_service_failure_stop": SERVICE_STOP},
          "code_sha256": {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT / "backend/app").rglob("*.py"))},
          "cases": [], "not_run": []}
save = lambda: output.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
save()
done = threading.Event()
consecutive = 0
with httpx.Client(base_url="http://127.0.0.1:8001", timeout=httpx.Timeout(420, connect=10)) as client:
    health = client.get("/api/health"); health.raise_for_status()
    report["health"] = health.json()
    report["runtime_source_sha256"] = health.json().get("checks", {}).get("api", {}).get("source_sha256")
    report["rules"]["backend_chat_max_model_calls"] = evaluate.turn_call_reservation(health.json())
    report["fingerprint_match"] = report["runtime_source_sha256"] == hashlib.sha256(json.dumps(report["code_sha256"], sort_keys=True).encode()).hexdigest()
    if not report["fingerprint_match"]:
        report["setup_error"] = "stale_or_unidentified_backend"; save(); raise SystemExit("Backend fingerprint differs; not running")

    async def stored_ids():
        conn = await asyncpg.connect(settings.database_url, timeout=10)
        try:
            return {r["sha256"]: r["id"] for r in await conn.fetch("select id, sha256 from document_parses where sha256 = any($1::text[]) and status='processed'",
                                                                  [d["sha256"] for d in sources["documents"]])}
        finally:
            await conn.close()
    stored = asyncio.run(stored_ids())
    binding = {d["key"]: stored[d["sha256"]] for d in sources["documents"] if d["sha256"] in stored}
    report["binding"] = binding
    report["counts_before"] = {k: v for k, v in asyncio.run(counts()).items() if k != "rows"}
    save()
    threading.Thread(target=watcher, args=(done,), daemon=True).start()
    last_end = None
    for case in cases:
        before = asyncio.run(counts())
        book_used = json.loads(LEDGER.read_text(encoding="utf-8"))["used"]  # read the workflow ledger before every case
        why = (f"stopped: {stop_reason}" if stop_reason
               else f"stopped: {hard_stop(before)}" if hard_stop(before)
               else f"stopped: {SERVICE_STOP} consecutive service-failure cases" if consecutive >= SERVICE_STOP
               else f"remaining NVIDIA cap {CAPS['nvidia'] - book_used['nvidia']} < reservation {RESERVE}"
               if CAPS["nvidia"] - max(book_used["nvidia"], before["used"]["nvidia"]) < RESERVE
               else f"Gemini cap spent: {FAST if book_used[FAST] >= CAPS[FAST] else HYDROGEN}"
               if book_used[FAST] >= CAPS[FAST] or book_used[HYDROGEN] > CAPS[HYDROGEN]
               else "document not stored" if any(k not in binding for k in (case.get("document_keys") or [case.get("document_key")]))
               else None)
        if why:
            entry = lambda c: {"id": c["id"], "category": c["category"], "reason": why}
            report["not_run"].append(entry(case)); save()
            print(f"{case['id']}: NOT RUN ({why})", flush=True)
            if why.startswith("document"):
                continue
            if stop_reason is None:
                stop_where = f"before {case['id']}"
                stop_reason = why.removeprefix("stopped: ")
            report["not_run"] += [entry(rest) for rest in cases[cases.index(case) + 1:]]
            break
        if last_end is not None:
            time.sleep(max(0, PAUSE - (time.monotonic() - last_end)))
        memory_wait = time.monotonic()
        while psutil.virtual_memory().available < 512 * 2**20:  # keep at least 512 MB free
            time.sleep(10)
        case_data = {k: v for k, v in case.items() if k != "_source_file"}
        bound = {**{k: v for k, v in case_data.items() if k not in ("document_key", "document_keys")},
                 **{k: v for k, v in request_for_case(case_data, binding).items() if k in ("document_id", "document_ids", "visual_pages")}}
        if case_data.get("source_page_groups"):
            bound["source_page_groups"] = {str(binding.get(k, k)): g for k, g in case_data["source_page_groups"].items()}
        current["id"] = case["id"]
        item = {"case": bound, "source_file": case["_source_file"], "started_utc": datetime.now(timezone.utc).isoformat(),
                "memory_wait_seconds": round(time.monotonic() - memory_wait, 1),
                "available_mb_at_start": psutil.virtual_memory().available // 2**20}
        started, events = time.perf_counter(), []
        try:
            with client.stream("POST", "/api/chat", json={**request_for_case(bound), 'fresh': True}) as response:  # caches off, as evaluate.py
                response.raise_for_status()
                for line in response.iter_lines():
                    if line.startswith("data:"):
                        events.append(json.loads(line[5:]))
            result = next((e["result"] for e in reversed(events) if e.get("step") == "complete"), {})
            item.update({"result": result, **grade(bound, result)})
            generations = (result.get("metrics") or {}).get("generations") or []
            item["answer_models"] = sorted({f"{g['answer_model']} ({g.get('answer_provider')})" for g in generations if g.get("answer_model")})
            item["fallback_answer"] = any(g.get("fallbacks") for g in generations)
        except Exception as exc:
            item.update({"automatic_checks_pass": False, "error_type": type(exc).__name__, "human_review_required": True})
        item["seconds"] = round(time.perf_counter() - started, 3)
        item["finished_utc"] = datetime.now(timezone.utc).isoformat()
        item["cut_by_hard_stop"] = stop_reason
        last_end = time.monotonic()
        time.sleep(2)  # let the ledger settle finished rows
        after = asyncio.run(counts())
        seen = {r["id"] for r in before["rows"]}
        new_rows = [r for r in after["rows"] if r["id"] not in seen]
        item["events"] = events
        item["attempts"] = new_rows
        item["calls"] = {k: after["used"].get(k, 0) - before["used"].get(k, 0) for k in set(after["used"]) | set(before["used"])}
        item["workflow_used_after"] = record(case["id"], new_rows)
        item["new_status_rows"] = [r for r in new_rows if r["status"] == "failed" or r["provider_status"] is not None]
        item["chain_events"] = [{k: e.get(k) for k in ("step", "message", "provider", "model", "reason")} for e in events
                                if e.get("step") in ("model_unavailable", "model_retired", "model_fallback", "fallback", "budget_rejected")
                                or re.search(r"fallback|cool|retry|429|503|410|unavailable|retired", json.dumps({k: e.get(k) for k in ("step", "message")}), re.I)]
        item["cooling_after"] = after["cooling"]
        item["service_failure"] = service_failure(item)
        consecutive = consecutive + 1 if item["service_failure"] else 0
        report["cases"].append(item); save()
        print(f"{case['id']}: {'SERVICE FAILURE' if item['service_failure'] else 'completed'}, automatic checks "
              f"{'PASS' if item['automatic_checks_pass'] else 'FAIL'} ({item['seconds']} s, calls {item['calls']}, "
              f"models {item.get('answer_models')}, fallback_answer {item.get('fallback_answer')})", flush=True)
        if stop_reason is None and hard_stop(after):
            kill(hard_stop(after))
done.set()
# Attempts dispatched after the last per-case read (for example a killed in-flight call) are recorded too.
final = asyncio.run(counts())
recorded = {a.get("ledger_id") for a in json.loads(LEDGER.read_text(encoding="utf-8"))["attempts"]}
late = [r for r in final["rows"] if r["id"] not in recorded]
if late:
    record("late/unattributed", late)
report["late_attempts"] = late
report["counts_after"] = {k: v for k, v in final.items() if k != "rows"}
report["stop_reason"], report["stop_where"] = stop_reason, stop_where
report["automatic_checks_passed"] = sum(c["automatic_checks_pass"] for c in report["cases"])
report["fallback_answer_cases"] = [c["case"]["id"] for c in report["cases"] if c.get("fallback_answer")]
report["run"] = len(report["cases"]); report["total"] = len(cases)
report["finished_utc"] = datetime.now(timezone.utc).isoformat()
report["human_review_complete"] = False
save()
print(json.dumps({"run": report["run"], "total": report["total"], "passed": report["automatic_checks_passed"],
                  "not_run": [n["id"] for n in report["not_run"]], "stop_reason": stop_reason, "stop_where": stop_where,
                  "used": report["counts_after"]["used"], "cooling": report["counts_after"]["cooling"]}))

