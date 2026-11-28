"""WP-08 extraction bake-off on the labelled page set (gold.json). Usage: bakeoff.py <stage>
Stages: pageset | check | parse | ocr | handwriting | docling | score
Keys load through the app loader (load_dotenv(ENV_FILE)); they are never printed or saved. Caps are checked before every
dispatch and every attempt is recorded in calls.json. A reading is saved per page and reader and never re-requested.
Retry rule (the app's designed fallback): one retry after HTTP 503 or a timeout; a second failure, or any HTTP 429, stops
that provider for the rest of the run."""
import asyncio, base64, hashlib, io, json, os, re, statistics, sys, time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "evaluation-results/remaining-fixes-20261125/ocr"))
import httpx  # noqa: E402
import pypdfium2 as pdfium  # noqa: E402
from PIL import Image  # noqa: E402

GOLD = json.loads((HERE / "gold.json").read_text(encoding="utf-8"))
PAGES = GOLD["pages"]
CAPS = {"nvidia": 120, "gemini-3.5-flash-lite": 60, "gemini-4-hydrogen": 15}
LEDGER, READ = HERE / "calls.json", HERE / "readings"
NV, CV, GM = "https://integrate.api.nvidia.com/v1", "https://ai.api.nvidia.com/v1", "https://generativelanguage.googleapis.com/v1beta/models"
SUPER_VL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
RENDER = {"dpi": 150, "max_side": 2200, "format": "PNG"}
PARSE_OPTIONS = {"decoding": {"max_output_tokens": 9000}}
FORM_PROMPT = ("Transcribe this handwritten monthly weather observation form exactly as written. The page may be rotated. "
               "Return JSON only: {\"header\": {\"station\", \"month\", \"year\", \"temperature_observation_time\", "
               "\"precipitation_observation_time\", \"standard_time\", \"observer\"}, \"rows\": [{\"date\", \"max\", \"min\", \"at_obsn\", "
               "\"rain_melted\", \"snowfall\", \"snow_on_ground\", \"x_marks\": [names of weather columns marked X], "
               "\"time_of_obsn_if_different\"}] for every date row, \"remarks\": [each remark as written]}. Copy values exactly "
               "(keep leading dots, minus signs and letters such as T). Use \"\" for a blank cell and \"?\" when unreadable.")
PAGE_PROMPT = ("Transcribe all text on this page exactly as written, including handwriting. The page may be rotated. "
               "Write every table as a Markdown table that keeps its header rows. Return the transcription only.")
TURNED = " The later images are the same page turned 90 degrees clockwise and counterclockwise; read the upright one."
DOCS = {k: ROOT / v["path"] for k, v in GOLD["documents"].items()}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def book():
    return json.loads(LEDGER.read_text()) if LEDGER.exists() else {"caps": CAPS, "used": {k: 0 for k in CAPS}, "stopped": {}, "attempts": []}


def save_book(data):
    LEDGER.write_text(json.dumps(data, indent=1))


def render(page, rotate=0):
    document = pdfium.PdfDocument(DOCS[page["doc"]])
    try:
        image = document[page["page"] - 1].render(scale=RENDER["dpi"] / 72).to_pil().convert("RGB")
    finally:
        document.close()
    if max(image.size) > RENDER["max_side"]:
        image.thumbnail((RENDER["max_side"], RENDER["max_side"]))
    if rotate:
        image = image.rotate(rotate, expand=True)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def small_jpeg(png, limit=170_000):
    """OCR v2 takes an inline data URL; keep it under about 180,000 base64 characters (5A, WP-09 step 1)."""
    image = Image.open(io.BytesIO(png)).convert("RGB")
    for side, quality in ((2000, 80), (1800, 70), (1600, 65), (1400, 60), (1200, 55), (1000, 50)):
        copy = image.copy()
        copy.thumbnail((side, side))
        out = io.BytesIO()
        copy.save(out, format="JPEG", quality=quality)
        if len(base64.b64encode(out.getvalue())) <= limit:
            break
    return out.getvalue()


def b64(data):
    return base64.b64encode(data).decode()


client = httpx.Client()


def call(provider, label, send):
    """One capped, recorded attempt. Returns (status, body, seconds) or None when capped or stopped."""
    data = book()
    if provider in data["stopped"]:
        print(f"STOPPED {provider} ({data['stopped'][provider]}); {label} not sent")
        return None
    if data["used"][provider] + 1 > CAPS[provider]:
        print(f"CAP {provider} reached; {label} not sent")
        return None
    data["used"][provider] += 1
    save_book(data)
    started = time.perf_counter()
    try:
        response = send()
        if response.status_code == 202 and response.headers.get("NVCF-REQID"):  # hosted job still running: poll the same attempt
            rid = response.headers["NVCF-REQID"]
            while response.status_code == 202 and time.perf_counter() - started < 240:
                time.sleep(3)
                response = client.get(f"https://api.nvcf.nvidia.com/v2/nvcf/pexec/status/{rid}", headers=NVH, timeout=60)
        status = response.status_code
        try:
            body = response.json()
        except ValueError:
            body = {"text": response.text[:400]}
    except httpx.TimeoutException:
        status, body = "timeout", {}
    except httpx.HTTPError as error:
        status, body = "conn_error", {"error": type(error).__name__}
    seconds = round(time.perf_counter() - started, 2)
    data = book()
    data["attempts"].append({"utc": now(), "provider": provider, "label": label, "status": status, "seconds": seconds})
    if status == 429:
        data["stopped"][provider] = f"HTTP 429 at {label}"
    save_book(data)
    return status, body, seconds


def attempt(provider, label, send, extract):
    """The designed fallback: one retry on 503 or timeout; a second failure stops the provider."""
    tries = []
    for n in (1, 2):
        result = call(provider, f"{label} #{n}", send)
        if result is None:
            return {"status": "not_sent", "attempts": tries}
        status, body, seconds = result
        tries.append({"status": status, "seconds": seconds})
        if status == 200:
            return {"status": 200, "seconds": seconds, "attempts": tries, **extract(body)}
        if status not in (503, "timeout") or n == 2:
            if status in (503, "timeout"):
                data = book()
                data["stopped"].setdefault(provider, f"second {status} at {label}")
                save_book(data)
            return {"status": status, "attempts": tries, "error": json.dumps(body)[:300]}
        time.sleep(5)


def store(reader, page_id, payload):
    folder = READ / reader
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{page_id}.json").write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")


def done(reader, page_id):
    path = READ / reader / f"{page_id}.json"
    return path.exists() and json.loads(path.read_text(encoding="utf-8")).get("status") == 200


def texts(node):
    if isinstance(node, dict):
        return [s for k, v in node.items() for s in ([v] if k == "text" and isinstance(v, str) else texts(v))]
    if isinstance(node, list):
        return [s for item in node for s in texts(item)]
    return []


def parse_reader(page, label):
    png = render(page)
    files = lambda: {"document": ("page.png", png, "image/png"), "options": (None, json.dumps(PARSE_OPTIONS), "application/json")}
    return attempt("nvidia", label, lambda: client.post(f"{CV}/retrieval/nvidia/nemotron-3.5-parse/parse", headers=NVH, files=files(), timeout=180),
                   lambda b: {"text": b.get("content") or "", "finish_reason": b.get("finish_reason"), "usage": b.get("usage")})


def ocr_reader(page, label):
    jpeg = small_jpeg(render(page))
    body = {"input": [{"type": "image_url", "url": f"data:image/jpeg;base64,{b64(jpeg)}"}]}
    return attempt("nvidia", label, lambda: client.post(f"{CV}/cv/nvidia/nemotron-ocr-v2", headers=NVH, json=body, timeout=180),
                   lambda b: {"text": "\n".join(texts(b))})


def super_vl(page, prompt, label):
    images = [render(page), render(page, rotate=-90), render(page, rotate=90)]
    content = [{"type": "text", "text": prompt + TURNED}] + [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64(i)}"}} for i in images]
    body = {"model": SUPER_VL, "messages": [{"role": "user", "content": content}], "max_tokens": 8192, "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False}}  # the app's flag for nemotron-3* models (llm._build)
    return attempt("nvidia", label, lambda: client.post(f"{NV}/chat/completions", headers=NVH, json=body, timeout=240),
                   lambda b: {"text": ((b.get("choices") or [{}])[0].get("message") or {}).get("content") or "",
                              "finish_reason": (b.get("choices") or [{}])[0].get("finish_reason"), "usage": b.get("usage")})


def gemini(model, page, prompt, label):
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}, {"inline_data": {"mime_type": "image/png", "data": b64(render(page))}}]}],
            "generationConfig": {"maxOutputTokens": 8192}}

    def extract(b):
        cand = (b.get("candidates") or [{}])[0]
        return {"text": "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []) if not p.get("thought")),
                "finish_reason": cand.get("finishReason"), "usage": b.get("usageMetadata")}
    return attempt(model, label, lambda: client.post(f"{GM}/{model}:generateContent", headers=GMH, json=body, timeout=240), extract)


def run(reader, pages, fn):
    for page in pages:
        if done(reader, page["id"]):
            continue
        result = fn(page)
        if result["status"] == "not_sent" and not result["attempts"]:
            print(reader, page["id"], "not sent")
            continue
        store(reader, page["id"], {"reader": reader, "page": page["id"], "utc": now(), **result})
        print(reader, page["id"], result["status"], result.get("seconds"), len(result.get("text") or ""))
        time.sleep(3)


def of(*sets):
    return [p for p in PAGES if p["set"] in sets]


HANDWRITING = [p for p in PAGES if "handwriting" in (p["set"], p.get("also"))]


def prompt_for(page):
    return FORM_PROMPT if page.get("scorer") == "coop_form" else PAGE_PROMPT


def stage_pageset():
    from app.services.documents import classify_page, page_signals
    rows = []
    for page in PAGES:
        path = DOCS[page["doc"]]
        document = pdfium.PdfDocument(path)
        try:
            pg = document[page["page"] - 1]
            tp = pg.get_textpage()
            text = (tp.get_text_range() or "").strip()
            tp.close()
            signals = page_signals(pg, text)
        finally:
            document.close()
        png = render(page)
        rows.append({"id": page["id"], "set": page["set"], "expected_class": page["expected_class"], "class": classify_page(signals),
                     "signals": signals, "pdf_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "page": page["page"],
                     "page_image_sha256": hashlib.sha256(png).hexdigest(), "render": RENDER})
        store("native", page["id"], {"reader": "native", "page": page["id"], "status": 200, "seconds": 0, "text": text})
    (HERE / "pageset.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    hits = sum(r["class"] == r["expected_class"] for r in rows)
    print(f"classifier {hits}/{len(rows)}")
    for r in rows:
        if r["class"] != r["expected_class"]:
            print("  mismatch", r["id"], r["expected_class"], "->", r["class"])


def stage_check():
    # One Parse call before the run (WP-08 step 3): the catalogue changes quickly.
    page = next(p for p in PAGES if p["id"] == "fmh1-p54")
    run("parse", [page], lambda p: parse_reader(p, f"parse {p['id']}"))


def stage_parse():
    run("parse", of("typed_scan", "table", "ocr_layer", "figure", "handwriting"), lambda p: parse_reader(p, f"parse {p['id']}"))


def stage_ocr():
    run("ocr_v2", of("typed_scan", "table", "ocr_layer"), lambda p: ocr_reader(p, f"ocr_v2 {p['id']}"))


def stage_handwriting():
    run("hydrogen", HANDWRITING, lambda p: gemini("gemini-4-hydrogen", p, prompt_for(p), f"hydrogen {p['id']}"))
    run("flash_lite", HANDWRITING, lambda p: gemini("gemini-3.5-flash-lite", p, prompt_for(p), f"flash_lite {p['id']}"))
    run("super_vl_turned", HANDWRITING, lambda p: super_vl(p, prompt_for(p), f"super_vl_turned {p['id']}"))


def stage_hydrogen_32k():
    """Hydrogen spent the whole 8,192-token budget on thinking for NWSM p72 (finishReason MAX_TOKENS, 3 text tokens).
    One rerun of that page with a 32,768-token budget, kept as a separate reader so both settings stay measured."""
    page = next(p for p in PAGES if p["id"] == "nwsm-p72")
    body_tokens = 32768

    def send(p):
        body = {"contents": [{"role": "user", "parts": [{"text": prompt_for(p)}, {"inline_data": {"mime_type": "image/png", "data": b64(render(p))}}]}],
                "generationConfig": {"maxOutputTokens": body_tokens}}
        def extract(b):
            cand = (b.get("candidates") or [{}])[0]
            return {"text": "".join(x.get("text", "") for x in (cand.get("content") or {}).get("parts", []) if not x.get("thought")),
                    "finish_reason": cand.get("finishReason"), "usage": b.get("usageMetadata"), "max_output_tokens": body_tokens}
        return attempt("gemini-4-hydrogen", f"hydrogen_32k {p['id']}",
                       lambda: client.post(f"{GM}/gemini-4-hydrogen:generateContent", headers=GMH, json=body, timeout=300), extract)
    run("hydrogen_32k", [page], send)


REFINE = {"max_w": 1664, "max_h": 2048, "max_scale": 4.0, "pad": 0.01}  # model card: recommended maximum input 1664 x 2048
REGION = re.compile(r"<x_([\d.]+)><y_([\d.]+)>((?:(?!<x_).)*?)<x_([\d.]+)><y_([\d.]+)><class_(Table|Chart)>", re.S)


def crop_png(page, box):
    """The region of a full-page Parse reading, rendered from the PDF at the largest scale that fits the recommended input."""
    x1, y1, x2, y2 = (max(0.0, box[0] - REFINE["pad"]), max(0.0, box[1] - REFINE["pad"]),
                      min(1.0, box[2] + REFINE["pad"]), min(1.0, box[3] + REFINE["pad"]))
    document = pdfium.PdfDocument(DOCS[page["doc"]])
    try:
        pg = document[page["page"] - 1]
        w, h = pg.get_width() * (x2 - x1), pg.get_height() * (y2 - y1)
        scale = min(REFINE["max_w"] / w, REFINE["max_h"] / h, REFINE["max_scale"])
        image = pg.render(scale=scale).to_pil().convert("RGB")
    finally:
        document.close()
    W, H = image.size
    out = io.BytesIO()
    image.crop((round(x1 * W), round(y1 * H), round(x2 * W), round(y2 * H))).save(out, format="PNG")
    return out.getvalue(), round(scale * 72)


def stage_parse_refine():
    """Focused fix attempt on the failed parsing stage: NVIDIA's documented 'Double' pipeline (full-page parse, then each
    predicted Table/Chart crop parsed again). Region boxes come from the retained full-page readings, so no full page is
    re-requested. Kept as a separate reader (parse_refined); the crop texts are appended to the full-page text."""
    for page in of("typed_scan", "table"):
        if done("parse_refined", page["id"]):
            continue
        base = json.loads((READ / "parse" / f"{page['id']}.json").read_text(encoding="utf-8"))
        crops = []
        for x1, y1, _, x2, y2, kind in REGION.findall(base.get("text") or ""):
            png, dpi = crop_png(page, tuple(map(float, (x1, y1, x2, y2))))
            files = lambda png=png: {"document": ("crop.png", png, "image/png"), "options": (None, json.dumps(PARSE_OPTIONS), "application/json")}
            result = attempt("nvidia", f"parse_refined {page['id']} {kind} {x1},{y1}",
                             lambda files=files: client.post(f"{CV}/retrieval/nvidia/nemotron-3.5-parse/parse", headers=NVH, files=files(), timeout=180),
                             lambda b: {"text": b.get("content") or "", "finish_reason": b.get("finish_reason"), "usage": b.get("usage")})
            crops.append({"class": kind, "box": [x1, y1, x2, y2], "dpi": dpi, **result})
            print("parse_refined", page["id"], kind, result["status"], result.get("seconds"), len(result.get("text") or ""))
            time.sleep(3)
        if any(c["status"] == "not_sent" for c in crops):
            print("parse_refined", page["id"], "incomplete; not stored")
            continue
        text = "\n\n".join([base.get("text") or ""] + [c.get("text") or "" for c in crops if c["status"] == 200])
        store("parse_refined", page["id"], {"reader": "parse_refined", "page": page["id"], "utc": now(), "status": base.get("status"),
                                            "seconds": round((base.get("seconds") or 0) + sum(c.get("seconds") or 0 for c in crops), 2),
                                            "attempts": (base.get("attempts") or []) + [a for c in crops for a in c["attempts"]],
                                            "settings": REFINE, "crops": crops, "text": text})


def stage_docling():
    """Docling baseline in the user's Codespace through the app's own transport; typed scans first, one batch at a time."""
    from app.services import remote_parser
    os.environ["REMOTE_PARSER_CODESPACE"] = sys.argv[2]
    budget = float(sys.argv[3]) if len(sys.argv) > 3 else 1500
    pages = of("typed_scan") + of("table") + of("ocr_layer")
    pages = [p for p in pages if not done("docling", p["id"])]
    size = int(sys.argv[4]) if len(sys.argv) > 4 else 10  # smaller batches after a memory_limit failure
    started = time.monotonic()
    for start in range(0, len(pages), size):
        batch = pages[start:start + size]
        if time.monotonic() - started > budget:
            for p in batch:
                print("docling not run (time cap)", p["id"])
            continue
        merged = pdfium.PdfDocument.new()
        for page in batch:
            source = pdfium.PdfDocument(DOCS[page["doc"]])
            merged.import_pages(source, [page["page"] - 1])
            source.close()
        out = io.BytesIO()
        merged.save(out)
        merged.close()
        t0 = time.perf_counter()
        try:
            result = asyncio.run(remote_parser.parse_remote(out.getvalue(), list(range(1, len(batch) + 1))))
        except Exception as exc:  # keep the failure as a measurement
            for page in batch:
                store("docling", page["id"], {"reader": "docling", "page": page["id"], "utc": now(), "status": "failed",
                                              "error": f"{type(exc).__name__}: {str(exc)[:300]}", "seconds": round(time.perf_counter() - t0, 1)})
            print("docling batch failed", type(exc).__name__, str(exc)[:200])
            continue
        seconds = round(time.perf_counter() - t0, 1)
        job = (result.get("jobs") or [{}])[0]
        for n, page in enumerate(batch, 1):
            text = "\n".join(c["text"] for c in result["chunks"] if c.get("page") == n)
            tables = [[list(t.get("columns") or [])] + [[str(r.get(c, "")) for c in (t.get("columns") or [])] for r in t.get("rows") or []]
                      for t in result["tables"] if t.get("page") == n]
            store("docling", page["id"], {"reader": "docling", "page": page["id"], "utc": now(), "status": 200, "text": text,
                                          "tables": tables, "seconds": round(seconds / len(batch), 1), "batch_seconds": seconds,
                                          "job_seconds": job.get("seconds"), "peak_rss_mib": job.get("peak_rss_mib"),
                                          "versions": job.get("versions"), "pipeline_options": job.get("pipeline_options"),
                                          "warnings": result.get("warnings")})
        print("docling batch", len(batch), "pages", seconds, "s", "peak_rss_mib", job.get("peak_rss_mib"))


# ---------------------------------------------------------------- scoring (offline)
DASHES = str.maketrans({"\u2013": "-", "\u2014": "-", "\u2212": "-", "\u2010": "-", "\u2011": "-", "\u201c": '"', "\u201d": '"', "\u2033": '"',
                        "\u2018": "'", "\u2019": "'", "\u00ba": "\u00b0", "\u03bc": "\u00b5"})
LATEX = [(r"\\pm", "\u00b1"), (r"\^\{?\\circ\}?", "\u00b0"), (r"\\circ", "\u00b0"), (r"\\textdegree", "\u00b0"), (r"\\mu", "\u00b5"),
         (r"\\le(q)?", "\u2264"), (r"\\ge(q)?", "\u2265"), (r"\\times", "x"), (r"\\%", "%"), (r"\\&", "&"), (r"\\_", "_"), (r"\\#", "#")]


def clean(text):
    text = re.sub(r"<x_[\d.]+>|<y_[\d.]+>|<class_[^>]*>", " ", text or "")
    text = re.sub(r"<sup>\s*o\s*</sup>|\^\{?o\}?(?=\s*[CF])", "\u00b0", text)  # degree written as a superscript o
    for pattern, repl in LATEX:
        text = re.sub(pattern, repl, text)
    text = re.sub(r"\\(?:textbf|textit|thead|text|mathrm|mbox|underline|emph)\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("**", "").replace("__", "").replace("$", "").replace("\\", "")
    return text.translate(DASHES)


def norm(text):
    return re.sub(r"\s+", "", clean(text)).lower()


def alnum(text):
    return re.sub(r"[^0-9a-z]", "", clean(text).lower())


def best_cer(gold, text):
    """Lowest edit distance of gold against any substring of text, over len(gold) (Sellers)."""
    if not gold:
        return 0.0
    prev = [0] * (len(text) + 1)
    for i, g in enumerate(gold, 1):
        cur = [i] + [0] * len(text)
        for j, t in enumerate(text, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (g != t))
        prev = cur
    return min(1.0, min(prev) / len(gold))


def split_cells(row):
    cells = []
    for cell in re.split(r"(?<!\\)&", row):
        span = re.match(r"\s*\\multicolumn\{(\d+)\}\{[^}]*\}\{(.*)\}\s*$", cell, re.S)
        cell = span.group(2) if span else cell
        cell = re.sub(r"\\multirow\{[^}]*\}\{[^}]*\}\{(.*)\}", r"\1", cell, flags=re.S)
        cells += [cell] + [""] * ((int(span.group(1)) - 1) if span else 0)
    return [re.sub(r"\\(hline|cline\{[^}]*\})", "", c).strip() for c in cells]


def grids(text):
    """Tables in a reading: LaTeX tabular (Parse), Markdown pipes and HTML tables."""
    out = []
    for body in re.findall(r"\\begin\{tabular\}(?:\{[^}]*\})?(.*?)\\end\{tabular\}", text or "", re.S):
        out.append([split_cells(r) for r in re.split(r"\\\\", body) if r.strip()])
    block = []
    for line in (text or "").splitlines() + [""]:
        if line.strip().startswith("|"):
            if not re.fullmatch(r"\s*\|?[\s:|-]+\|?\s*", line):
                block.append([c.strip() for c in line.strip().strip("|").split("|")])
        elif block:
            out.append(block)
            block = []
    for table in re.findall(r"<table.*?</table>", text or "", re.S | re.I):
        rows = []
        for tr in re.findall(r"<tr.*?</tr>", table, re.S | re.I):
            row = []
            for attrs, cell in re.findall(r"<t[hd]([^>]*)>(.*?)</t[hd]>", tr, re.S | re.I):
                span = re.search(r"colspan=\"?(\d+)", attrs)
                row += [cell] + [""] * ((int(span.group(1)) - 1) if span else 0)
            rows.append(row)
        out.append(rows)
    return out


def value_match(gold, cell):
    g, c = norm(gold).replace('"', ""), norm(cell).replace('"', "")
    if g and g in c:
        return True
    try:
        return float(g) == float(c)
    except ValueError:
        return False


def cell_found(cell, tables):
    """Row key: a cell in the row starts with it. Column key: contained in that column's first three rows. Any matching row counts."""
    row_key, col_key, value = alnum(cell[0]), alnum(cell[1]), cell[2]
    for grid in tables:
        width = max((len(r) for r in grid), default=0)
        for c in range(width):
            header = "".join(alnum(r[c]) for r in grid[:3] if c < len(r))
            if col_key not in header:
                continue
            for row in grid:
                if c < len(row) and any(alnum(x).startswith(row_key) for x in row if alnum(x)) and value_match(value, row[c]):
                    return True
    return False


def score_page(page, reading):
    import score as coop  # the retained 32-field scorer
    ok = reading and reading.get("status") == 200
    text = (reading or {}).get("text") or ""
    if page.get("scorer") == "coop_form":
        result = (coop.score_p2(text) if reading.get("reader") in ("hydrogen", "flash_lite", "super_vl_turned") else coop.score_ocr_text_p2(text)) if ok else None
        fields = [{"field": d["field"], "gold": d["gold"], "exact": d["exact"], "cer": round(1 - d["char"], 3), "numeric": bool(re.search(r"\d", str(d["gold"])))}
                  for d in (result or {}).get("detail", [])] or [{"field": "all", "gold": "", "exact": False, "cer": 1.0, "numeric": False}] * 32
        return {"fields": fields, "cells": []}
    flat = norm(text)
    fields = []
    for gold in page.get("fields", []):
        g = norm(gold)
        hit = ok and g in flat
        fields.append({"gold": gold, "exact": hit, "cer": 0.0 if hit else (best_cer(g, flat) if ok and flat else 1.0), "numeric": bool(re.search(r"\d", gold))})
    tables = (grids(text) + [[[str(c) for c in r] for r in t] for t in (reading or {}).get("tables") or []]) if ok else []
    cells = [{"cell": c, "found": bool(ok and cell_found(c, tables))} for c in page.get("cells", [])]
    return {"fields": fields, "cells": cells, "tables_seen": len(tables)}


def stage_score():
    readers = sorted(p.name for p in READ.iterdir() if p.is_dir())
    pageset = {r["id"]: r for r in json.loads((HERE / "pageset.json").read_text(encoding="utf-8"))}
    detail, summary = {}, {}
    for reader in readers:
        for page in PAGES:
            path = READ / reader / f"{page['id']}.json"
            if not path.exists() or page["set"] == "classifier_only":
                continue
            reading = json.loads(path.read_text(encoding="utf-8"))
            detail.setdefault(reader, {})[page["id"]] = {"status": reading.get("status"), "seconds": reading.get("seconds"),
                                                         "attempts": len(reading.get("attempts") or []), **score_page(page, reading)}
    for set_name in ("typed_scan", "table", "ocr_layer", "figure", "handwriting"):
        pages = [p for p in PAGES if set_name in (p["set"], p.get("also"))]
        for reader, rows in detail.items():
            got = [rows[p["id"]] for p in pages if p["id"] in rows]
            if not got:
                continue
            f = [x for r in got for x in r["fields"]]
            c = [x for r in got for x in r["cells"]]
            num = [x for x in f if x["numeric"]]
            secs = [r["seconds"] for r in got if r["status"] == 200 and r["seconds"] is not None]
            summary.setdefault(set_name, {})[reader] = {
                "pages_run": len(got), "pages_in_set": len(pages), "pages_ok": sum(r["status"] == 200 for r in got),
                "field_accuracy": round(sum(x["exact"] for x in f) / len(f), 3) if f else None, "fields": len(f),
                "cell_with_header_accuracy": round(sum(x["found"] for x in c) / len(c), 3) if c else None, "cells": len(c),
                "mean_field_cer": round(sum(x["cer"] for x in f) / len(f), 3) if f else None,
                "numeric_field_accuracy": round(sum(x["exact"] for x in num) / len(num), 3) if num else None,
                "median_seconds": round(statistics.median(secs), 1) if secs else None,
                "failures": sum(r["status"] != 200 for r in got), "attempts": sum(r["attempts"] for r in got)}
    (HERE / "scores.json").write_text(json.dumps({"summary": summary, "detail": detail}, indent=1, ensure_ascii=False), encoding="utf-8")
    classifier = {"hits": sum(r["class"] == r["expected_class"] for r in pageset.values()), "pages": len(pageset),
                  "mismatches": {k: [r["expected_class"], r["class"]] for k, r in pageset.items() if r["class"] != r["expected_class"]}}
    (HERE / "classifier.json").write_text(json.dumps(classifier, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    print(json.dumps(classifier))


if __name__ == "__main__":
    if sys.argv[1] in ("check", "parse", "ocr", "handwriting", "hydrogen_32k", "parse_refine"):
        from dotenv import load_dotenv
        from app.config import ENV_FILE
        load_dotenv(ENV_FILE)
        NVH = {"Authorization": f"Bearer {os.environ['NVIDIA_API_KEY']}", "Accept": "application/json"}
        from app.config import get_settings
        GMH = {"x-goog-api-key": get_settings().gemini_api_key.get_secret_value()}
    globals()[f"stage_{sys.argv[1]}"]()
