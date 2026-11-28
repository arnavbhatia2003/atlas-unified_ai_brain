"""WP-09 gate step 1: reprocess the development documents with scans, handwriting or tables through the app's API
(one durable run at a time) and count every dispatched attempt in calls.json. A watcher stops the backend at a cap
or on any HTTP 429. Prints no keys, URLs or document text.
Usage: reingest.py <window start UTC> <backend pid> <hydrogen calls since Pacific midnight>"""
import asyncio, json, subprocess, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path
import asyncpg, httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings  # noqa: E402

since, backend_pid, hydrogen_today = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
STARTED = dict(a.split("=", 1) for a in sys.argv[4:])  # key=run_id already started
LEDGER = HERE / "calls.json"
FAST, HYDROGEN = "gemini-3.5-flash-lite", "gemini-4-hydrogen"
CAPS = {"nvidia": 320, FAST: 30, HYDROGEN: min(10, max(0, 20 - hydrogen_today))}  # NVIDIA cap raised by the user for this gate
KEYS = ["coop-sample-forms-1980", "ws-form-b91", "nwsm-10-1315", "fmh1-1995"]  # smallest first
OUT = HERE / "reingest.json"
if OUT.exists() or LEDGER.exists():
    raise SystemExit("Refusing to overwrite retained evidence")
settings = get_settings()
sources = {d["key"]: d for d in json.loads((ROOT / "evaluation-results/practice-holdout-20261123/sources.json").read_text(encoding="utf-8"))["documents"]}


async def rows():
    conn = await asyncpg.connect(settings.database_url, timeout=10)
    try:
        return [dict(r) for r in await conn.fetch("""select id,run_id,provider,model,kind,status,provider_status,started_at,item
            from chat_model_attempts where started_at >= $1::text::timestamptz and not pending order by id""", since)]
    finally:
        await conn.close()


def used(found):
    out = {k: 0 for k in CAPS}
    for r in found:
        key = "nvidia" if r["provider"] == "nvidia" else r["model"]
        out[key] = out.get(key, 0) + 1
    return out


stop = {"reason": None}
def watcher(done):
    while not done.is_set():
        try:
            found = asyncio.run(rows())
        except Exception:
            time.sleep(2); continue
        u = used(found)
        reason = next((f"cap_reached:{k}" for k, cap in CAPS.items() if u.get(k, 0) >= cap), None) \
            or next((f"http_429:{r['provider']}:{r['model']}" for r in found if r["provider_status"] == 429), None) \
            or next((f"other_gemini_model:{k}" for k in u if k not in CAPS), None)
        if reason:
            stop["reason"] = reason
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(backend_pid)], capture_output=True)
            return
        time.sleep(1)


async def document_ids():
    conn = await asyncpg.connect(settings.database_url, timeout=10)
    try:
        return {r["sha256"]: r["id"] for r in await conn.fetch("select id,sha256 from document_parses where sha256=any($1::text[])",
                                                              [sources[k]["sha256"] for k in KEYS])}
    finally:
        await conn.close()


async def summary(document_id):
    conn = await asyncpg.connect(settings.database_url, timeout=10)
    try:
        r = await conn.fetchrow("""select status,parser,page_count,parsed->'raw'->'parse_warnings' w,parsed->'raw'->'extractions' x,
            parsed->'raw'->'ocr_layer_disagreements' d,parsed->'raw'->'unreadable_pages' u,parsed->'raw'->>'semantic_index' s
            from document_parses where id=$1""", document_id)
        kinds = await conn.fetch("""select coalesce(evidence->>'source_kind','native') k,count(*) n,count(embedding) e
            from document_chunks where document_id=$1 group by 1 order by 1""", document_id)
    finally:
        await conn.close()
    loads = lambda v: json.loads(v) if isinstance(v, str) else v
    extractions = loads(r["x"]) or {}
    readers = {}
    for found in extractions.values():
        for e in found:
            readers[e["extractor"]] = readers.get(e["extractor"], 0) + 1
    return {"status": r["status"], "parser": r["parser"], "pages": r["page_count"], "semantic_index": r["s"],
            "readings_by_extractor": readers, "pages_read": len(extractions), "unreadable_pages": loads(r["u"]),
            "ocr_layer_disagreements": loads(r["d"]), "parse_warnings": loads(r["w"]),
            "chunks_by_source_kind": {k["k"]: {"passages": k["n"], "embedded": k["e"]} for k in kinds}}


report = {"started_utc": datetime.now(timezone.utc).isoformat(), "caps": CAPS, "hydrogen_since_pacific_midnight": hydrogen_today,
          "window_start_utc": since, "documents": []}
done = threading.Event()
threading.Thread(target=watcher, args=(done,), daemon=True).start()
ids = asyncio.run(document_ids())
with httpx.Client(base_url="http://127.0.0.1:8001", timeout=60) as client:
    for key in KEYS:
        if stop["reason"]:
            report["documents"].append({"key": key, "not_run": stop["reason"]}); continue
        document_id = ids[sources[key]["sha256"]]
        before = {r["id"] for r in asyncio.run(rows())}
        started = time.perf_counter()
        if key in STARTED:  # Started by the first launch, which crashed on the response key; attach instead of resubmitting.
            run = {"id": STARTED[key]}
            before = {r["id"] for r in asyncio.run(rows()) if str(r["started_at"]) < "0"}  # count all its attempts since the window
        else:
            started_run = client.post(f"/api/documents/{document_id}/reprocess", json={"extract_assets": False}).json()
            run = {"id": started_run["job_id"]}
        status = None
        while not stop["reason"]:
            try:
                status = client.get(f"/api/runs/{run['id']}").json()
            except httpx.HTTPError:
                time.sleep(5); continue
            if status["status"] in ("done", "error", "cancelled", "waiting", "paused"):
                break
            time.sleep(5)
        time.sleep(2)
        new = [r for r in asyncio.run(rows()) if r["id"] not in before]
        by_kind = {}
        for r in new:
            k = f"{r['provider']}:{r['model']}:{r['kind']}:{r['status']}" + (f":http{r['provider_status']}" if r["provider_status"] else "")
            by_kind[k] = by_kind.get(k, 0) + 1
        item = {"key": key, "document_id": document_id, "run_id": run.get("id"), "run_status": (status or {}).get("status"),
                "run_error": (status or {}).get("error"), "seconds": round(time.perf_counter() - started, 1),
                "calls": used(new), "attempts_by_model_kind": by_kind, "stopped": stop["reason"]}
        try:
            item.update(asyncio.run(summary(document_id)))
        except Exception as exc:
            item["summary_error"] = type(exc).__name__
        report["documents"].append(item)
        OUT.write_text(json.dumps(report, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
        print(key, item["run_status"], item["seconds"], "s", item["calls"], flush=True)
done.set()
final = asyncio.run(rows())
report.update({"finished_utc": datetime.now(timezone.utc).isoformat(), "used": used(final), "stop_reason": stop["reason"],
               "http_status_rows": [{k: r[k] for k in ("id", "model", "kind", "status", "provider_status")} for r in final if r["provider_status"]]})
OUT.write_text(json.dumps(report, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
LEDGER.write_text(json.dumps({"caps": CAPS, "used": report["used"], "status_counts": {"http_429": 0, "http_503": 0, "http_410": 0},
                              "attempts": [{"part": "reingest", "model": r["model"], "provider": r["provider"], "kind": r["kind"],
                                            "utc": str(r["started_at"]), "status": r["status"], "http": r["provider_status"], "ledger_id": r["id"]}
                                           for r in final]}, indent=1, default=str), encoding="utf-8")
for r in final:
    if r["provider_status"] in (429, 503, 410):
        book = json.loads(LEDGER.read_text()); book["status_counts"][f"http_{r['provider_status']}"] += 1; LEDGER.write_text(json.dumps(book, indent=1, default=str))
print(json.dumps({"used": report["used"], "stop_reason": stop["reason"]}))
