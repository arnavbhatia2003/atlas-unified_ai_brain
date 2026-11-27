"""WP-06 step 6 page-image case: the frozen diagram-direction question on a one-page image-only PDF, sent through the
application's page path (document_visuals renders the page PNG, visual_content packs it, provider_messages
translates it for the provider). One attempt, no retry, compare_models client and timing. Prints no settings or secrets.
Usage: page_image_probe.py <model> <output.json>"""
import asyncio, hashlib, io, json, os, sys, time
from datetime import datetime, timezone
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.update(LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")
from dotenv import load_dotenv  # noqa: E402
from PIL import Image  # noqa: E402
from langchain_core.messages import HumanMessage  # noqa: E402
import compare_models as compare  # noqa: E402
from app.config import ENV_FILE  # noqa: E402
from app.services import llm  # noqa: E402
from app.services.document_visuals import _packet, _pdf_pages, visual_content  # noqa: E402
load_dotenv(ENV_FILE)  # The application's credential loader; values are never read here.
model, out = sys.argv[1], Path(sys.argv[2])
if out.exists():
    raise SystemExit("Refusing to overwrite a retained probe")
case = compare.load_suite(HERE / "vision-cases.json")[0]
buffer = io.BytesIO()
with Image.open(HERE / case.image) as image:
    image.convert("RGB").save(buffer, format="PDF", resolution=100)
pdf = buffer.getvalue()
provider = compare.provider_of(model)


async def main():
    rendered = (await _pdf_pages(pdf, [1]))[0]
    packet = _packet(0, hashlib.sha256(pdf).hexdigest(), 1, pdf, "application/pdf", rendered["estimated_tokens"], rendered.get("image"))
    prepared, kwargs, _ = compare.prepare(case, HERE, provider)
    messages = llm.provider_messages(provider, [prepared[0], HumanMessage(content=[{"type": "text", "text": case.question}, *visual_content([packet])])])
    item = {"model": model, "case_id": "page-image-diagram-direction", "provider": provider,
            "delivery": "one-page image-only PDF through document_visuals page rendering and provider_messages",
            "pdf_sha256": hashlib.sha256(pdf).hexdigest(), "started_utc": datetime.now(timezone.utc).isoformat(),
            "sent_block_types": [b.get("type") for b in messages[1].content], "attempts_sent": 1, "timeout_seconds": 240}
    client = compare.make_model(model, 240, 4096)
    started = time.perf_counter()
    try:
        response = await compare.invoke(client, messages, kwargs, 240, item)
        item.update(status="completed", **compare.score(case, llm.response_text(response), [], {}))
    except Exception as error:
        status = getattr(getattr(client, "_async_client", None), "last_response", None)
        item.update(status="error", error_type=type(error).__name__, http_status=getattr(status, "status", None) or llm.provider_error_metadata(error)["provider_status"])
    item["seconds"] = round(time.perf_counter() - started, 3)
    item.pop("content", None)
    out.write_text(json.dumps(item, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: item.get(k) for k in ("status", "answer", "automatic_checks_pass", "http_status", "seconds")}))

asyncio.run(main())
