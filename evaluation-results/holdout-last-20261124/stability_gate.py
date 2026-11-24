"""Stability gate: 3 tiny Super VL calls through the app's _build client, 60 s apart. Pass only if all 3 reply
within 30 s. One attempt per call (no SDK retry). Standalone calls are not in the ledger; count them from this file.
Prints no settings or secrets.  Usage: stability_gate.py <output.json>"""
import asyncio, json, sys, time
from datetime import datetime, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.services import llm  # noqa: E402

out = Path(sys.argv[1])
if out.exists():
    raise SystemExit("Refusing to overwrite a retained gate")
MODEL, PROMPT, CALLS, GAP, LIMIT = "nvidia/nemotron-3.5-super-vl-120b-a12b", "Reply with the single word OK.", 3, 60, 30


async def probe():
    item = {"provider": "nvidia", "model": MODEL, "started_utc": datetime.now(timezone.utc).isoformat()}
    client = llm._build(MODEL, 0.0, 64, provider="nvidia")
    token = llm._single_attempt.set(True)
    t = time.perf_counter()
    try:
        raw = await asyncio.wait_for(client.ainvoke(PROMPT), timeout=LIMIT)
        text = llm.response_text(raw)
        item.update({"ok": bool(text.strip()), "reply": text.strip()[:20]})
    except asyncio.TimeoutError:
        item.update({"ok": False, "error_type": "TimeoutError", "provider_status": None})
    except Exception as error:
        item.update({"ok": False, "error_type": type(error).__name__, **llm.provider_error_metadata(error)})
    finally:
        llm._single_attempt.reset(token)
    item["seconds"] = round(time.perf_counter() - t, 3)
    item["within_limit"] = item["ok"] and item["seconds"] <= LIMIT
    return item


async def main():
    results = []
    for i in range(CALLS):
        if i:
            await asyncio.sleep(GAP)
        results.append(await probe())
        print(json.dumps(results[-1]), flush=True)
    return results

results = asyncio.run(main())
report = {"checked_utc": datetime.now(timezone.utc).isoformat(), "rule": f"{CALLS} calls, {GAP} s apart, each ok within {LIMIT} s",
          "attempts_sent": len(results), "passed": all(r["within_limit"] for r in results), "results": results}
out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
print(json.dumps({"passed": report["passed"], "seconds": [r["seconds"] for r in results]}))
