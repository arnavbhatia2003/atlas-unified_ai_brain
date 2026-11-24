"""Part 2 step 1: one tiny Super VL call and one tiny Flash-Lite call through the app's _build clients.
Standalone calls have no chat-budget state, so they are not in the ledger; count them from this file.
One attempt each (no Google server-error retry). 60 s timeout per call. Prints no settings or secrets.
Usage: health_probe.py <output.json> [nvidia|google|both]"""
import asyncio, json, sys, time
from datetime import datetime, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings  # noqa: E402
from app.services import llm  # noqa: E402

out, which = Path(sys.argv[1]), (sys.argv[2] if len(sys.argv) > 2 else "both")
if out.exists():
    raise SystemExit("Refusing to overwrite a retained probe")
PROBES = [("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b"), ("google_genai", "gemini-3.5-flash-lite")]
PROMPT = "Reply with the single word OK."


async def probe(provider, model):
    item = {"provider": provider, "model": model, "started_utc": datetime.now(timezone.utc).isoformat()}
    level = get_settings().chat_fast_thinking_level if provider == "google_genai" else None
    client = llm._build(model, 0.0, 64, thinking_level=level, provider=provider)
    token = llm._single_attempt.set(True)
    t = time.perf_counter()
    try:
        raw = await asyncio.wait_for(client.ainvoke(PROMPT), timeout=60)
        text = llm.response_text(raw)
        item.update({"ok": bool(text.strip()), "reply": text.strip()[:20], "usage": getattr(raw, "usage_metadata", None)})
    except asyncio.TimeoutError:
        item.update({"ok": False, "error_type": "TimeoutError", "provider_status": None})
    except Exception as error:
        item.update({"ok": False, "error_type": type(error).__name__, **llm.provider_error_metadata(error)})
    finally:
        llm._single_attempt.reset(token)
    item["seconds"] = round(time.perf_counter() - t, 3)
    return item


async def main():
    chosen = [p for p in PROBES if which == "both" or p[0].startswith(which)]
    return [await probe(*p) for p in chosen]

results = asyncio.run(main())
report = {"checked_utc": datetime.now(timezone.utc).isoformat(), "attempts_sent": len(results), "results": results}
out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
print(json.dumps(report, indent=2, default=str))
