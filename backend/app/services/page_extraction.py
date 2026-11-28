"""Hosted page readers for uploads (D-05, WP-09).

Chains (5A): two-pass Parse on scanned and table pages (one pass elsewhere), then OCR v2; handwriting transcription with
Hydrogen, then Flash-Lite, only when DOCUMENT_TRANSCRIPTION_ENABLED allows it (5A rule 6). Each attempt takes the shared
limiter and the durable ledger (kinds parse, ocr, transcription). A later member runs only after an availability failure.
Readings are stored per page image in page_extractions and reused for the same image, extractor, version and settings.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re

import httpx

PARSE_MODEL = "nvidia/nemotron-3.5-parse"
OCR_MODEL = "nvidia/nemotron-ocr-v2"
TRANSCRIBERS = ("gemini-4-hydrogen", "gemini-3.5-flash-lite")
PARSE_URL = "https://ai.api.nvidia.com/v1/retrieval/nvidia/nemotron-3.5-parse/parse"
OCR_URL = "https://ai.api.nvidia.com/v1/cv/nvidia/nemotron-ocr-v2"
STATUS_URL = "https://api.nvcf.nvidia.com/v2/nvcf/pexec/status/{}"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
VERSION = "atlas-extract-1"
RENDER = {"dpi": 150, "max_side": 2200, "format": "PNG"}
PARSE_OPTIONS = {"decoding": {"max_output_tokens": 9000}}  # The documented maximum.
# Second pass (WP-08 fix attempt): each Table/Chart region re-read as a crop at up to the recommended 1664 x 2048 input.
REFINE = {"max_w": 1664, "max_h": 2048, "max_scale": 4.0, "pad": 0.01, "max_crops": 4}
OCR_INLINE_LIMIT = 170_000  # Base64 characters; the inline data URL must stay under about 180,000.
TRANSCRIBE_PROMPT = ("Transcribe all text on this page exactly as written, including handwriting. The page may be rotated. "
                     "Write every table as a Markdown table that keeps its header rows. Return the transcription only.")
TRANSCRIBE_TOKENS = 32768  # Hydrogen spent 8,192 tokens on thinking for one handwritten page (WP-08).
TIMEOUT = 180.0
# Worst case per page: Parse and each crop twice, OCR v2 twice, both transcribers twice.
CALLS_PER_PAGE = 2 * (1 + REFINE["max_crops"]) + 2 + 2 * len(TRANSCRIBERS)
_TAG = re.compile(r"<x_[\d.]+>|<y_[\d.]+>|<class_[^>]*>")
_REGION = re.compile(r"<x_([\d.]+)><y_([\d.]+)>((?:(?!<x_).)*?)<x_([\d.]+)><y_([\d.]+)><class_([^>]+)>", re.S)


class Unavailable(Exception):
    """Every member failed on availability (HTTP 429/5xx/404/410, timeout, connection, local admission refusal)."""

    def __init__(self, reason, refused=False):
        super().__init__(reason)
        self.refused = refused


class Rejected(Exception):
    """The reader refused this page image (HTTP 400/413/415/422); waiting would not help."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def render(pdf: bytes, page: int, box=None) -> bytes:
    """PNG of the page as stored (only /Rotate applied), or of a padded region box (x1, y1, x2, y2 in 0..1)."""
    import pypdfium2 as pdfium
    document = pdfium.PdfDocument(pdf)
    try:
        pg = document[page - 1]
        if box is None:
            image = pg.render(scale=RENDER["dpi"] / 72).to_pil().convert("RGB")
            if max(image.size) > RENDER["max_side"]:
                image.thumbnail((RENDER["max_side"], RENDER["max_side"]))
        else:
            pad = REFINE["pad"]
            x1, y1, x2, y2 = max(0.0, box[0] - pad), max(0.0, box[1] - pad), min(1.0, box[2] + pad), min(1.0, box[3] + pad)
            w, h = max(pg.get_width() * (x2 - x1), 1.0), max(pg.get_height() * (y2 - y1), 1.0)
            image = pg.render(scale=min(REFINE["max_w"] / w, REFINE["max_h"] / h, REFINE["max_scale"])).to_pil().convert("RGB")
            width, height = image.size
            image = image.crop((round(x1 * width), round(y1 * height), round(x2 * width), round(y2 * height)))
    finally:
        document.close()
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def small_jpeg(png: bytes) -> bytes:
    from PIL import Image
    image = Image.open(io.BytesIO(png)).convert("RGB")
    for side, quality in ((2000, 80), (1800, 70), (1600, 65), (1400, 60), (1200, 55), (1000, 50)):
        copy = image.copy()
        copy.thumbnail((side, side))
        out = io.BytesIO()
        copy.save(out, format="JPEG", quality=quality)
        if len(base64.b64encode(out.getvalue())) <= OCR_INLINE_LIMIT:
            break
    return out.getvalue()


def split_layout(content: str) -> tuple[str, list[dict]]:
    """Parse text without its <x_><y_> boxes and <class_> tags; the boxes and classes go to layout."""
    layout = [{"box": [float(a), float(b), float(c), float(d)], "class": kind, "text": _TAG.sub("", body).strip()}
              for a, b, body, c, d, kind in _REGION.findall(content or "")]
    text = "\n\n".join(r["text"] for r in layout if r["text"]) if layout else _TAG.sub("", content or "").strip()
    return text, layout


def _texts(node) -> list[str]:
    if isinstance(node, dict):
        return [s for k, v in node.items() for s in ([v] if k == "text" and isinstance(v, str) else _texts(v))]
    if isinstance(node, list):
        return [s for item in node for s in _texts(item)]
    return []


async def _http(method: str, url: str, **kwargs) -> httpx.Response:
    """One provider request; a hosted 202 job is polled within the same attempt."""
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.request(method, url, **kwargs)
        deadline = asyncio.get_running_loop().time() + TIMEOUT
        while response.status_code == 202 and response.headers.get("NVCF-REQID") and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(3)
            response = await client.get(STATUS_URL.format(response.headers["NVCF-REQID"]), headers=kwargs.get("headers"))
        return response


async def _call(provider: str, model: str, kind: str, url: str, *, output_limit: int = 0, **kwargs) -> dict:
    """One admitted, ledger-recorded attempt; raises httpx.HTTPStatusError for an HTTP failure."""
    from .chat_budget import _admit_call, finish_google_call, nvidia_request
    from .llm import provider_error_metadata, retry_after_seconds
    from .rate_limit import get_gemini_rate_limiter, get_rate_limiter
    meta = {"url": url, "bytes": sum(len(v[1]) for v in (kwargs.get("files") or {}).values() if isinstance(v[1], bytes))}
    if provider == "nvidia":
        await get_rate_limiter().aacquire(blocking=True)
        async with nvidia_request(model, [], meta, kind=kind):
            response = await _http("POST", url, **kwargs)
            response.raise_for_status()
            return response.json()
    await get_gemini_rate_limiter(model).aacquire(blocking=True)
    attempt = await _admit_call(model, [], meta, output_limit, provider="google_genai", kind=kind)
    try:
        response = await _http("POST", url, **kwargs)
        response.raise_for_status()
        body = response.json()
    except BaseException as error:
        await finish_google_call(attempt, status="cancelled" if isinstance(error, asyncio.CancelledError) else "failed",
                                 provider_status=provider_error_metadata(error)["provider_status"],
                                 retry_after=retry_after_seconds(getattr(getattr(error, "response", None), "headers", None)))
        raise
    total = (body.get("usageMetadata") or {}).get("totalTokenCount")
    await finish_google_call(attempt, status="succeeded", usage={"total_tokens": total} if type(total) is int else None)
    return body


async def _member(provider: str, model: str, send):
    """The designed fallback: one same-model retry after HTTP 5xx, a timeout or a connection error; 404/410 retires."""
    from .chat_budget import ChatBudgetExceeded
    from .llm import _RETRY_BACKOFF, _retire_if_gone, _retired
    if (provider, model) in _retired:
        raise Unavailable(f"{model} is retired (HTTP {_retired[provider, model]})")
    for attempt in (1, 2):
        try:
            return await send()
        except ChatBudgetExceeded as error:  # Cooling, a daily cap or the run budget: no request was sent.
            raise Unavailable(str(error), refused=True) from None
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            _retire_if_gone(provider, model, error)
            if status in (500, 502, 503, 504) and attempt == 1:
                await asyncio.sleep(_RETRY_BACKOFF[0])
                continue
            if status in (400, 413, 415, 422):
                raise Rejected(f"{model} rejected the page image (HTTP {status})") from None
            raise Unavailable(f"{model} returned HTTP {status}") from None
        except (httpx.TimeoutException, httpx.TransportError) as error:
            if attempt == 1:
                await asyncio.sleep(_RETRY_BACKOFF[0])
                continue
            raise Unavailable(f"{model}: {type(error).__name__}") from None


def _nvidia_headers() -> dict:
    key = os.environ.get("NVIDIA_API_KEY", "")
    if not key:
        raise Unavailable("NVIDIA_API_KEY is not set")
    return {"Authorization": f"Bearer {key}", "Accept": "application/json"}


async def _parse_once(png: bytes) -> dict:
    files = {"document": ("page.png", png, "image/png"), "options": (None, json.dumps(PARSE_OPTIONS), "application/json")}
    return await _member("nvidia", PARSE_MODEL, lambda: _call("nvidia", PARSE_MODEL, "parse", PARSE_URL, headers=_nvidia_headers(), files=files))


async def read_parse(pdf: bytes, page: int, png: bytes, two_pass: bool) -> dict:
    body = await _parse_once(png)
    text, layout = split_layout(body.get("content") or "")
    warnings = ["Parse output reached its 9,000-token limit; the reading may be truncated"] if body.get("finish_reason") == "length" else []
    tables = []
    if two_pass:
        regions = [r for r in layout if r["class"] in ("Table", "Chart")]
        if len(regions) > REFINE["max_crops"]:
            warnings.append(f"{len(regions) - REFINE['max_crops']} more table or chart region(s) were read in one pass only")
        for region in regions[:REFINE["max_crops"]]:
            crop = await asyncio.to_thread(render, pdf, page, region["box"])
            reread = await _parse_once(crop)
            if reread.get("finish_reason") == "length":
                warnings.append("A table crop reading reached its 9,000-token limit and may be truncated")
            tables.append({"box": region["box"], "class": region["class"], "text": split_layout(reread.get("content") or "")[0]})
        # Both readings are kept, as measured: the crop texts follow the full-page text.
        text = "\n\n".join([text] + [t["text"] for t in tables if t["text"]])
    return {"text": text, "layout": layout, "tables": tables, "warnings": warnings}


async def read_ocr(pdf: bytes, page: int, png: bytes) -> dict:
    jpeg = small_jpeg(png)
    body = {"input": [{"type": "image_url", "url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")}]}
    result = await _member("nvidia", OCR_MODEL, lambda: _call("nvidia", OCR_MODEL, "ocr", OCR_URL, headers=_nvidia_headers(), json=body))
    return {"text": "\n".join(t.strip() for t in _texts(result) if t.strip()), "layout": [], "tables": [], "warnings": []}


def _transcriber(model):
    async def read(pdf: bytes, page: int, png: bytes) -> dict:
        from app.config import get_settings
        key = get_settings().gemini_api_key.get_secret_value()
        if not key:
            raise Unavailable("GEMINI_API_KEY is not set")
        body = {"contents": [{"role": "user", "parts": [{"text": TRANSCRIBE_PROMPT},
                                                        {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(png).decode("ascii")}}]}],
                "generationConfig": {"maxOutputTokens": TRANSCRIBE_TOKENS}}
        result = await _member("google_genai", model, lambda: _call("google_genai", model, "transcription", GEMINI_URL.format(model),
                                                                   headers={"x-goog-api-key": key}, json=body, output_limit=TRANSCRIBE_TOKENS))
        candidate = (result.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in (candidate.get("content") or {}).get("parts", []) if not p.get("thought")).strip()
        warnings = ["The transcription reached its output limit and may be truncated"] if candidate.get("finishReason") == "MAX_TOKENS" else []
        return {"text": text, "layout": [], "tables": [], "warnings": warnings}
    return read


def text_chain(two_pass: bool) -> list[tuple[str, str, object, dict]]:
    """(extractor, model, reader, settings) for page text: Parse, then OCR v2."""
    async def parse(pdf, page, png):
        return await read_parse(pdf, page, png, two_pass)
    return [("parse_two_pass" if two_pass else "parse", PARSE_MODEL, parse, {"options": PARSE_OPTIONS, **({"refine": REFINE} if two_pass else {})}),
            ("ocr_v2", OCR_MODEL, read_ocr, {"inline_limit": OCR_INLINE_LIMIT})]


def transcription_chain() -> list[tuple[str, str, object, dict]]:
    return [("transcription", model, _transcriber(model), {"prompt": TRANSCRIBE_PROMPT, "max_output_tokens": TRANSCRIBE_TOKENS})
            for model in TRANSCRIBERS]


def _settings_hash(model: str, settings: dict) -> str:
    return sha256(json.dumps({"model": model, "render": RENDER, **settings}, sort_keys=True).encode())


async def save(document_id, page: int, image_sha: str, extractor: str, model: str, settings: dict, reading: dict) -> dict:
    from app.db import get_pool
    row = await get_pool().fetchrow("""insert into page_extractions(document_id,page,page_image_sha256,extractor,model,version,settings_hash,text,layout,tables,warnings)
        values($1,$2,$3,$4,$5,$6,$7,$8,$9::jsonb,$10::jsonb,$11::jsonb)
        on conflict(page_image_sha256,extractor,version,settings_hash) do update set document_id=coalesce(page_extractions.document_id,excluded.document_id)
        returning id,extractor,model,text,layout,tables,warnings""", document_id, page, image_sha, extractor, model, VERSION,
        _settings_hash(model, settings), reading["text"], json.dumps(reading.get("layout") or []), json.dumps(reading.get("tables") or []),
        json.dumps(reading.get("warnings") or []), timeout=60)
    return {**_row(row), "reused": False}


def _row(row) -> dict:
    loads = lambda v: json.loads(v) if isinstance(v, str) else v
    return {"id": row["id"], "extractor": row["extractor"], "model": row["model"], "text": row["text"],
            "layout": loads(row["layout"]), "tables": loads(row["tables"]), "warnings": loads(row["warnings"])}


async def read(pdf: bytes, page: int, png: bytes, chain, *, document_id=None) -> dict:
    """The stored reading of the first chain member that has one, else the first member that reads the page now."""
    from app.db import get_pool
    image_sha = sha256(png)
    keys = [(extractor, _settings_hash(model, settings)) for extractor, model, _, settings in chain]
    stored = {(r["extractor"], r["settings_hash"]): r for r in await get_pool().fetch(
        """select id,extractor,model,settings_hash,text,layout,tables,warnings from page_extractions
           where page_image_sha256=$1 and version=$2 and extractor=any($3::text[])""", image_sha, VERSION, [k[0] for k in keys])}
    for key in keys:
        if key in stored:
            return {**_row(stored[key]), "reused": True}
    from .chat_budget import fallback_pending
    failures = []
    for index, (extractor, model, reader, settings) in enumerate(chain):
        try:
            # A model-scoped refusal (cooling, daily cap) skips to the next member instead of closing the run budget.
            with fallback_pending(index < len(chain) - 1):
                reading = await reader(pdf, page, png)
        except (Unavailable, Rejected) as error:
            failures.append(error)
            continue
        return await save(document_id, page, image_sha, extractor, model, settings, reading)
    unavailable = [f for f in failures if isinstance(f, Unavailable)]
    if unavailable:
        raise Unavailable("; ".join(map(str, failures)), refused=any(f.refused for f in unavailable))
    raise Rejected("; ".join(map(str, failures)))
