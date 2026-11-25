"""Part 1(c) PDF-page variant of the frozen diagram-direction probe, through the application's Gemini page path.
flow.png is wrapped into an image-only one-page PDF (no text layer), packed with document_visuals._packet and
visual_content, translated by llm.provider_messages and sent once with the app's _build client (no retry).
The question names only FILTER-27, so PUMP-13 can only come from the image; TANK-42 would be the reversed direction.
Standalone: not in the app ledger; count the attempt from this file. Prints no settings or secrets.
Usage: pdf_page_probe.py <model> <output.json>"""
import asyncio, hashlib, io, json, sys, time
from datetime import datetime, timezone
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from PIL import Image  # noqa: E402
from langchain_core.messages import HumanMessage  # noqa: E402
import compare_models as compare  # noqa: E402
from app.services import llm  # noqa: E402
from app.services.document_visuals import _packet, visual_content  # noqa: E402

model, out = sys.argv[1], Path(sys.argv[2])
if out.exists():
    raise SystemExit("Refusing to overwrite a retained probe")
case = compare.load_suite(HERE / "cases.json")[0]
buffer = io.BytesIO()
with Image.open(HERE / case.image) as image:
    image.convert("RGB").save(buffer, format="PDF", resolution=100)
pdf = buffer.getvalue()
messages, kwargs, _ = compare.prepare(case, HERE, "google_genai")
packet = _packet(0, hashlib.sha256(pdf).hexdigest(), 1, pdf, "application/pdf")
messages = llm.provider_messages("google_genai", [messages[0], HumanMessage(content=[{"type": "text", "text": case.question}, *visual_content([packet])])])
sent_blocks = [{k: v for k, v in b.items() if k != "base64"} | ({"base64_sha256": hashlib.sha256(b["base64"].encode()).hexdigest()} if "base64" in b else {})
               for b in messages[1].content]


async def main():
    item = {"model": model, "case_id": case.id, "delivery": "application/pdf one-page image-only PDF via visual_content",
            "pdf_sha256": hashlib.sha256(pdf).hexdigest(), "pdf_bytes": len(pdf), "sent_blocks": sent_blocks,
            "started_utc": datetime.now(timezone.utc).isoformat()}
    client = llm._build(model, 0.0, 1024, provider="google_genai")
    token = llm._single_attempt.set(True)
    started = time.perf_counter()
    try:
        raw = await asyncio.wait_for(client.ainvoke(messages, **kwargs), timeout=120)
        item.update(status="completed", **compare.score(case, llm.response_text(raw), [], {}))
        item["usage"] = getattr(raw, "usage_metadata", None)
    except asyncio.TimeoutError:
        item.update(status="error", error_type="TimeoutError", http_status=None)
    except Exception as error:
        item.update(status="error", error_type=type(error).__name__, http_status=llm.provider_error_metadata(error)["provider_status"])
    finally:
        llm._single_attempt.reset(token)
    item["seconds"] = round(time.perf_counter() - started, 3)
    item["attempts_sent"] = 1
    out.write_text(json.dumps(item, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: item.get(k) for k in ("status", "answer", "automatic_checks_pass", "http_status", "seconds")}))


asyncio.run(main())
