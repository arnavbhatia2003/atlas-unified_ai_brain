"""PDF parsing with original-byte custody and page provenance.

Selectable text is saved with PDFium before every page receives isolated
Docling layout/table processing and required OCR. Call parse_pdf asynchronously. The legacy synchronous
parse_pdf_bytes entry point remains available for native-text/demo callers.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from .docling_options import DoclingOptions, configured_options, docling_threads

# Docling fetches its layout/table models from the HuggingFace Hub, which tries
# to symlink into the cache. On Windows without Developer Mode/admin that raises
# WinError 1314; disabling symlinks makes HF copy files instead. Must be set
# before huggingface_hub is imported (i.e. before Docling loads its models).
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

# Target size for a narrative chunk (characters). Chunks respect section
# boundaries; a long section is split into several ~this-size chunks.
_CHUNK_CHARS = 1400
_CHUNK_OVERLAP = 150
# structure-2 (D-06): sentence-aligned units of about 900-1,400 characters; a table up to twice that stays whole.
_UNIT_MIN, _TABLE_MAX = 900, 2 * _CHUNK_CHARS
_SENTENCE_CUT = re.compile(r"(?<=[^\s\d][.!?])(?=\s)")
_TABLE_BLOCK = re.compile(r"\\begin\{tabular\}.*?\\end\{tabular\}", re.S)
_TABLE_ROW_END = re.compile(r"\\\\[ \t]*\r?\n")
# Markdown headings, multi-level numbered headings ("1.3 Title") and capital-letter lines; numbered steps are not headings.
_UNIT_HEADING = re.compile(r"(#{1,6}) \S.*|(\d+(?:\.\d+)+)\.? +[A-Z][A-Za-z]{2}[^.!?]{0,78}|[A-Z][A-Z0-9 ,&/()'-]{3,80}")
_UNIT_ORIGINS = {"native_text", "ocr", "table", "transcription"}

# Above this page count, skip Docling's memory-heavy image/layout pipeline and
# use the low-memory text extractor (avoids std::bad_alloc on constrained
# machines). Tables/layout are lost for these docs; narrative text is retained.
_MAX_DOCLING_PAGES = 40


def _docling_enabled() -> bool:
    """Master switch for Docling. Set DOCLING_ENABLED=false on small/constrained
    hosts (e.g. a 512 MB free tier) where torch/Docling would OOM — every PDF
    then uses the low-memory text-only extractor. Tables/layout are lost; the
    narrative text (what IE reads) is retained, so PDF ingestion still works."""
    return os.getenv("DOCLING_ENABLED", "false").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )

_converters: dict[tuple[bool, DoclingOptions], Any] = {}
PARSER_VERSION = "atlas-evidence-7"
_BAD_GLYPHS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ue000-\uf8ff\ufffd\ufffe]")


@dataclass
class DocTable:
    page: int | None
    section: str
    columns: list[str]
    rows: list[dict[str, Any]]
    provenance: list[dict[str, Any]] = field(default_factory=list)
    cells: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class DocChunk:
    index: int
    text: str
    page: int | None
    section: str  # heading path, e.g. "Findings > Root cause"
    kind: str = "text"
    provenance: list[dict[str, Any]] = field(default_factory=list)
    source_kind: str = "native"  # native, ocr, transcription or table (WP-09); derived text is labelled as derived


@dataclass
class ParsedDocument:
    filename: str
    sha256: str
    parser: str  # "docling" | "docling-no-tables" | ...
    page_count: int
    title: str
    markdown: str
    sections: list[str]  # heading outline
    tables: list[DocTable] = field(default_factory=list)
    chunks: list[DocChunk] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)  # durable Docling export

    def stats(self) -> dict[str, int]:
        return {
            "pages": self.page_count,
            "sections": len(self.sections),
            "tables": len(self.tables),
            "chunks": len(self.chunks),
            "markdown_chars": len(self.markdown),
            "ocr_pages": len(self.raw.get("ocr_pages", [])),
            "unreadable_pages": len(self.raw.get("unreadable_pages", [])),
        }


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _chunking() -> str:
    from pydantic import ValidationError
    try:
        from app.config import get_settings
        return getattr(get_settings(), "chunking_version", "page-window-1")
    except ValidationError:  # The legacy synchronous parser can run without application settings.
        return "page-window-1"


def _page_spans(text: str) -> list[tuple[int, int, str]]:
    """(start, end, kind) passage spans over one page's text; every passage is an exact slice."""
    if _chunking() == "structure-2":
        spans, position = [], 0
        for table in _TABLE_BLOCK.finditer(text):
            end = table.end()
            caption = re.match(r"[ \t]*\r?\n[ \t]*[^\n\\&]{3,160}(?=\r?\n|$)", text[end:])  # A caption line just after stays with it.
            end += caption.end() if caption else 0
            spans += _text_spans(text, position, table.start()) + _table_spans(text, table.start(), end)
            position = end
        return spans + _text_spans(text, position, len(text))
    spans, start = [], 0
    while start < len(text):
        spans.append((start, min(start + _CHUNK_CHARS, len(text)), "text"))
        if start + _CHUNK_CHARS >= len(text):
            break
        start += _CHUNK_CHARS - _CHUNK_OVERLAP
    return spans


def _is_heading(line: str) -> bool:
    line = line.strip()
    return bool(line) and len(line) <= 90 and _UNIT_HEADING.fullmatch(line) is not None


def _text_spans(text: str, a: int, b: int) -> list[tuple[int, int, str]]:
    """Sentence-aligned units; a heading starts a new unit and stays with the text after it."""
    lines = [(m.start(), m.group()) for m in re.finditer(r"[^\r\n]+", text[a:b])]
    headings = [a + s for s, line in lines if _is_heading(line)]
    sentences = [m.end() for m in _SENTENCE_CUT.finditer(text, a, b)]
    breaks = [a + m.end() for m in re.finditer(r"\n", text[a:b])]
    out, start = [], a
    while True:
        while start < b and text[start].isspace():
            start += 1
        if start >= b:
            return out
        limit = min(start + _CHUNK_CHARS, b)
        # Cut before a heading only once the unit is half the minimum size: a cut at every heading-like line (table
        # header rows match too) made most units shorter than 300 characters in the WP-10 comparison.
        forced = next((h for h in headings if start + _UNIT_MIN // 2 <= h <= limit), None)
        if forced is not None or limit == b:
            end = forced or b
        else:
            end = (max((p for p in sentences if start + _UNIT_MIN <= p <= limit), default=None)
                   or max((p for p in breaks if start + _UNIT_MIN <= p <= limit), default=None)
                   or max((p for p in sentences + breaks if start < p <= limit), default=None)
                   or (text.rfind(" ", start + 1, limit) + 1 or limit))
        end = b if b - end < _UNIT_MIN // 3 else end  # No tiny trailing unit.
        stop = end
        while stop > start and text[stop - 1].isspace():
            stop -= 1
        out.append((start, stop, "text"))
        start = end


def _table_spans(text: str, a: int, b: int) -> list[tuple[int, int, str]]:
    """A whole table, or row groups cut at row ends; structure_document repeats the header as retrieval context."""
    if b - a <= _TABLE_MAX:
        return [(a, b, "table")]
    rows = [m.end() for m in _TABLE_ROW_END.finditer(text, a, b)]
    out, start = [], a
    while start < b:
        end = max((p for p in rows if start < p <= start + _CHUNK_CHARS), default=min(start + _CHUNK_CHARS, b))
        end = b if b - end < _UNIT_MIN // 3 else end  # No tiny trailing group.
        stop = end
        while stop > start and text[stop - 1].isspace():
            stop -= 1
        out.append((start, stop, "table"))
        start = end
        while start < b and text[start].isspace():
            start += 1
    return out


def _table_context(text: str) -> str:
    rows = [r.strip() for r in text.split("\\\\") if r.strip()]
    header = [r for r in rows[:3] if "\\thead" in r or "\\multicolumn" in r]
    caption = [l.strip() for l in text.splitlines() if l.strip() and "&" not in l and "\\" not in l and l.strip() not in "{}"]
    return " | ".join(([f"Table: {caption[-1]}"] if caption else []) + ([f"Columns: {' / '.join(header)}"] if header else []))


def _opens_mid_sentence(text: str) -> bool:
    return text[:1].islower()


def _ends_mid_sentence(text: str) -> bool:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return bool(lines) and re.search(r"[.!?:;)\]\"'”’]$", lines[-1]) is None


def structure_document(parsed: "ParsedDocument") -> None:
    """structure-2 (D-06), once per parse: heading paths, repeated table headers and page continuations.

    Section paths and table headers are retrieval context, never quotable text. A unit whose sentence continues on the
    next page takes that page's text up to the first sentence end and records both pages in its provenance.
    """
    if _chunking() != "structure-2" or parsed.raw.get("chunking_version") == "structure-2":
        return
    paths: dict[str, list[str]] = {}
    tables: dict[str, str] = {}
    last: dict[str, DocChunk] = {}
    for chunk in parsed.chunks:
        prov = chunk.provenance[0] if len(chunk.provenance) == 1 else {}
        if prov.get("origin") not in _UNIT_ORIGINS or "charspan" not in prov or chunk.section:
            continue  # Docling and remote passages keep their own sections.
        stream, previous = chunk.source_kind, last.get(chunk.source_kind)
        path = paths.setdefault(stream, [])
        section = None
        for line in chunk.text.splitlines():
            if not line.strip():
                continue
            if not _is_heading(line):
                section = section if section is not None else " > ".join(path[-3:])  # The path at the unit's first body line.
                continue
            m = _UNIT_HEADING.fullmatch(line.strip())
            level = len(m.group(1)) if m.group(1) else m.group(2).count(".") + 1 if m.group(2) else max(len(path), 1)
            path[:] = path[:level - 1] + [line.strip().lstrip("#").strip()]  # A later heading applies to the units after it.
        section = section if section is not None else " > ".join(path[-3:])
        if chunk.kind == "table":
            context = _table_context(chunk.text)
            continued = previous is not None and previous.kind == "table" and previous.page in (chunk.page, (chunk.page or 0) - 1)
            if "Columns:" not in context and continued:
                context = tables.get(stream, context)  # Row groups and a table continued on the next page keep the header.
            tables[stream] = context
            section = " | ".join(s for s in (section, context) if s)
        elif (previous is not None and previous.kind == "text" and previous.page == (chunk.page or 0) - 1
              and _ends_mid_sentence(previous.text) and _opens_mid_sentence(chunk.text)):
            cut = _SENTENCE_CUT.search(chunk.text, 0, 400)
            if cut:
                start = prov["charspan"][0]
                previous.text += "\n" + chunk.text[:cut.end()]
                previous.provenance.append({**prov, "charspan": [start, start + cut.end()]})
        chunk.section = section
        last[stream] = chunk
    parsed.raw["chunking_version"] = "structure-2"


def _get_converter(ocr: bool, *, force_ocr: bool = False) -> Any:
    """Cache by the full configuration; retain the measured default pipeline."""
    settings = configured_options()
    force_ocr = force_ocr or settings.ocr_mode == "full"
    key = (ocr, settings)
    if key in _converters:
        converter = _converters[key]
        _set_ocr_mode(converter, force_ocr)
        return converter
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (
        PdfPipelineOptions,
        TableFormerMode,
        RapidOcrOptions,
    )
    from docling.datamodel.accelerator_options import AcceleratorOptions, AcceleratorDevice
    from docling.document_converter import DocumentConverter, PdfFormatOption

    opts = PdfPipelineOptions()
    # Change inference threads independently of the retained page batches and queues.
    opts.accelerator_options = AcceleratorOptions(device=AcceleratorDevice.CPU, num_threads=settings.threads)
    opts.ocr_batch_size = settings.ocr_batch_size
    opts.layout_batch_size = settings.layout_batch_size
    opts.table_batch_size = settings.table_batch_size
    opts.queue_max_size = settings.queue_max_size
    opts.do_ocr = ocr
    opts.ocr_options = RapidOcrOptions(lang=["english"], backend="onnxruntime")
    opts.document_timeout = settings.document_timeout_seconds
    opts.do_table_structure = True
    # Page previews are exported separately; do not embed images in custody JSON.
    for attr in ("generate_page_images", "generate_picture_images"):
        try:
            setattr(opts, attr, False)
        except Exception:
            pass
    try:
        opts.images_scale = 1.0
    except Exception:
        pass
    opts.table_structure_options.mode = TableFormerMode.ACCURATE if settings.table_mode == "accurate" else TableFormerMode.FAST
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
    )
    converter.initialize_pipeline(InputFormat.PDF)
    _set_ocr_mode(converter, force_ocr)
    _converters[key] = converter
    return converter


def _set_ocr_mode(converter: Any, force_ocr: bool) -> None:
    # Worker requests are serial. Copy runtime options so the converter's cache hash stays stable.
    from functools import partial
    for pipeline in converter.initialized_pipelines.values():
        pipeline.ocr_model.options = pipeline.ocr_model.options.model_copy(update={"force_full_page_ocr": force_ocr})
        if getattr(pipeline.ocr_model, "enabled", False) and not getattr(pipeline, "_atlas_word_ocr", False):
            pipeline.ocr_model.reader = partial(_word_ocr, pipeline.ocr_model.reader)
            pipeline._atlas_word_ocr = True


def _word_ocr(reader, image, **kwargs):
    """Give TableFormer word boxes so one detected line cannot merge adjacent columns."""
    import numpy as np
    result = reader(image, return_word_box=True, **kwargs)
    if result.boxes is None or len(result.word_results or ()) != len(result.boxes):
        return result
    words = []
    for i, line in enumerate(result.word_results):
        valid = [w for w in line if isinstance(w, tuple) and len(w) == 3 and w[2] is not None]
        words.extend(valid or [(result.txts[i], result.scores[i], result.boxes[i])])
    if words:
        result.boxes = np.asarray([w[2] for w in words])
        result.txts = tuple(w[0] for w in words)
        result.scores = tuple(w[1] for w in words)
    return result


def _page_of(item: Any) -> int | None:
    prov = getattr(item, "prov", None) or []
    if prov:
        p = getattr(prov[0], "page_no", None)
        if isinstance(p, int):
            return p
    return None


def _provenance(item: Any) -> list[dict[str, Any]]:
    out = []
    for p in getattr(item, "prov", []) or []:
        value = p.model_dump(mode="json") if hasattr(p, "model_dump") else {"page_no": p.page_no}
        value["item"] = str(getattr(item, "self_ref", ""))
        out.append(value)
    return out


def _extract_tables(doc: Any) -> list[DocTable]:
    tables: list[DocTable] = []
    table_items = getattr(doc, "tables", []) or []
    sections = {}
    if table_items and hasattr(doc, "iterate_items"):
        from docling_core.types.doc import ContentLayer, DocItemLabel

        headings = {}
        for item, _ in doc.iterate_items(included_content_layers={ContentLayer.BODY}):
            page = _page_of(item)
            if page is None:
                continue
            if item.label in (DocItemLabel.SECTION_HEADER, DocItemLabel.TITLE) and item.text.strip():
                headings[page] = item.text.strip()
            elif item.label == DocItemLabel.TABLE:
                sections[item.self_ref] = headings.get(page, "")
    for t in table_items:
        cols: list[str] = []
        rows: list[dict[str, Any]] = []
        try:
            df = t.export_to_dataframe(doc=doc)
            cols = [str(c) for c in df.columns]
            # A dict keyed by repeated/blank headers silently loses cells. Keep their ordinal identity.
            keys = [c if c.strip() and cols.count(c) == 1 else f"{c or 'Unlabelled'} [column {i+1}]" for i, c in enumerate(cols)]
            for values in df.itertuples(index=False, name=None):
                rows.append({k: ("" if v is None else str(v)) for k, v in zip(keys, values)})
        except Exception:
            continue
        if rows:
            cells = [c.model_dump(mode="json") for c in t.data.table_cells] if getattr(t, "data", None) else []
            tables.append(DocTable(page=_page_of(t), section=sections.get(getattr(t, "self_ref", None), ""),
                                   columns=cols, rows=rows, provenance=_provenance(t), cells=cells))
    return tables


def _extract_chunks_and_outline(doc: Any) -> tuple[list[DocChunk], list[str]]:
    """Group body text by heading; retain visible source furniture separately."""
    outline: list[str] = []
    chunks: list[DocChunk] = []
    heading_stack: list[str] = []
    buf: list[str] = []
    buf_page: int | None = None
    buf_prov: list[dict[str, Any]] = []
    idx = 0

    def section_path() -> str:
        return " > ".join(heading_stack[-3:])

    def flush(kind="text") -> None:
        nonlocal buf, buf_page, buf_prov, idx
        text = "\n".join(s.strip() for s in buf if s.strip()).strip()
        buf = []
        if not text:
            buf_page = None
            return
        # split oversized sections into overlapping ~_CHUNK_CHARS windows
        start = 0
        while start < len(text):
            piece = text[start : start + _CHUNK_CHARS]
            chunks.append(
                DocChunk(index=idx, text=piece.strip(), page=buf_page,
                         section="" if kind=="document_metadata" else section_path(), kind=kind, provenance=[dict(p) for p in buf_prov])  # Own copies: batch page mapping edits them in place.
            )
            idx += 1
            if start + _CHUNK_CHARS >= len(text):
                break
            start += _CHUNK_CHARS - _CHUNK_OVERLAP
        buf_page = None
        buf_prov = []

    if hasattr(doc,"iterate_items"):
        from docling_core.types.doc import ContentLayer
        # Defaults omit furniture and OCR text nested inside pictures.
        texts = [item for item,_ in doc.iterate_items(traverse_pictures=True, included_content_layers={ContentLayer.BODY,ContentLayer.FURNITURE})]
    else:
        texts = getattr(doc,"texts",None)
    if texts:
        for item in texts:
            label = str(getattr(item, "label", "") or "").lower()
            text = str(getattr(item, "text", "") or "").strip()
            if not text:
                continue
            if getattr(item,"content_layer",None)=="furniture":
                flush()
                buf,buf_page,buf_prov = [text],_page_of(item),_provenance(item)
                flush("document_metadata")
                continue
            is_heading = "header" in label or label in ("title", "section_header")
            if is_heading:
                flush()
                # maintain a shallow heading stack (title resets)
                if label == "title":
                    heading_stack[:] = [text]
                else:
                    if heading_stack:
                        heading_stack[-1] = text
                    else:
                        heading_stack.append(text)
                if text not in outline:
                    outline.append(text)
                # Keep headings with their following text, without crossing a physical page.
                buf = [text]
                buf_page = _page_of(item)
                buf_prov = _provenance(item)
            else:
                if buf and _page_of(item) != buf_page:
                    flush()
                if buf_page is None:
                    buf_page = _page_of(item)
                buf.append(text)
                buf_prov.extend(_provenance(item))
        flush()

    return chunks, outline


def _chunks_from_markdown(md: str) -> tuple[list[DocChunk], list[str]]:
    """Fallback chunker: split markdown on headings, then size-window."""
    outline: list[str] = []
    chunks: list[DocChunk] = []
    idx = 0
    current = ""
    section_buf: list[str] = []

    def flush() -> None:
        nonlocal section_buf, idx
        text = "\n".join(section_buf).strip()
        section_buf = []
        if not text:
            return
        start = 0
        while start < len(text):
            piece = text[start : start + _CHUNK_CHARS]
            chunks.append(DocChunk(index=idx, text=piece.strip(), page=None, section=current))
            idx += 1
            if start + _CHUNK_CHARS >= len(text):
                break
            start += _CHUNK_CHARS - _CHUNK_OVERLAP

    for line in md.splitlines():
        m = re.match(r"^#{1,6}\s+(.*)$", line)
        if m:
            flush()
            current = m.group(1).strip()
            if current and current not in outline:
                outline.append(current)
        else:
            section_buf.append(line)
    flush()
    return chunks, outline


def page_signals(page: Any, text: str) -> dict[str, Any]:
    """Native PDF signals for the page router (WP-08); no rendering."""
    import pypdfium2.raw as pdfium_c

    width, height = page.get_size()
    area = max(width * height, 1.0)
    out = {"chars": len(text), "bad_glyph_ratio": round(len(_BAD_GLYPHS.findall(text)) / max(len(text), 1), 4),
           "digit_ratio": round(sum(c.isdigit() for c in text) / max(len(text), 1), 4),
           "images": 0, "image_coverage": 0.0, "paths": 0, "text_objects": 0, "invisible_text_objects": 0,
           "rotation": page.get_rotation()}
    for obj in page.get_objects(max_depth=2):
        if obj.type == pdfium_c.FPDF_PAGEOBJ_IMAGE:
            out["images"] += 1
            left, bottom, right, top = obj.get_bounds()
            out["image_coverage"] = max(out["image_coverage"], round(min(1.0, (right - left) * (top - bottom) / area), 3))
        elif obj.type == pdfium_c.FPDF_PAGEOBJ_PATH:
            out["paths"] += 1
        elif obj.type == pdfium_c.FPDF_PAGEOBJ_TEXT:
            out["text_objects"] += 1
            if pdfium_c.FPDFTextObj_GetTextRenderMode(obj.raw) == pdfium_c.FPDF_TEXTRENDERMODE_INVISIBLE:
                out["invisible_text_objects"] += 1
    return out


def classify_page(s: dict[str, Any]) -> str:
    """Page class from native signals. Native signals cannot tell handwriting from typed scans (WP-08 page set),
    so every image-only page is `scanned`; a reader must decide."""
    if s["image_coverage"] >= 0.8 and s["invisible_text_objects"] * 2 >= max(s["text_objects"], 1) and s["chars"]:
        return "ocr_layer"
    if s["image_coverage"] >= 0.8 and s["chars"] < 20:
        return "scanned"
    if not s["chars"]:
        return "native_figures" if s["images"] or s["paths"] > 20 else "blank"
    if s["image_coverage"] >= 0.15:
        return "native_figures"
    # Ruled or shaded cells draw many paths; vector-only figures with text are not separated from tables.
    return "table_heavy" if s["paths"] >= 80 else "native_text"


def _parse_pdf_textonly(data: bytes, filename: str, *, allow_empty: bool = False) -> ParsedDocument:
    """Low-memory fallback: extract text per page with pypdfium2 (NO rasterization,
    NO layout model), so large PDFs that OOM Docling's image pipeline still yield
    usable narrative text. Loses tables/section structure — labeled accordingly."""
    import pypdfium2 as pdfium

    digest = sha256_of(data)
    chunks: list[DocChunk] = []
    md_parts: list[str] = []
    page_count = 0
    image_pages = []
    empty_pages = []
    text_quality_pages = []
    page_classes = []
    blank_pages = []
    idx = 0
    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise ValueError("The PDF is password-protected (encrypted); remove the password and upload it again") from None
        raise ValueError("The file is not a readable PDF (corrupt or truncated)") from None
    try:
        page_count = len(pdf)
        if page_count > 1000:
            raise ValueError(f"The PDF has {page_count:,} pages; the limit is 1,000 pages per PDF")
        # Native parse limit (WP-07): max(60 s, 2 s per page).
        limit = max(60, 2 * page_count)
        deadline = time.monotonic() + limit
        for pno in range(page_count):
            if time.monotonic() > deadline:
                raise ValueError(f"Native text extraction exceeded {limit} s at page {pno + 1}; the file may be damaged")
            page = pdf[pno]
            signals = None
            try:
                if any(page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])):
                    image_pages.append(pno + 1)
                tp = page.get_textpage()
                text = (tp.get_text_range() or "").strip()
                tp.close()
            except Exception:
                text = ""
            try:  # a router signal failure must not drop the page's text
                signals = page_signals(page, text)
            except Exception:
                pass
            finally:
                page.close()
            page_classes.append({"page": pno + 1, "class": classify_page(signals) if signals else "unknown", **(signals or {})})
            if page_classes[-1]["class"] == "blank":
                blank_pages.append(pno + 1)
            if not text:
                empty_pages.append(pno + 1)
                continue
            if _BAD_GLYPHS.search(text):
                text_quality_pages.append(pno + 1)
            md_parts.append(text)
            for start, end, kind in _page_spans(text):
                chunks.append(
                    DocChunk(index=idx, text=text[start:end].strip(), page=pno + 1, section="", kind=kind, provenance=[{"page_no": pno+1, "charspan": [start, end], "origin": "native_text"}])
                )
                idx += 1
    finally:
        pdf.close()

    if not chunks and not allow_empty:
        raise ValueError("No readable text found. This PDF needs OCR; use a searchable PDF for document questions.")

    return ParsedDocument(
        filename=filename,
        sha256=digest,
        parser="pypdfium2-text",
        page_count=page_count,
        title=filename or "document",
        markdown="\n\n".join(md_parts),
        sections=[],
        tables=[],
        chunks=chunks,
        # In-memory copy for the durable save; stored_json moves it to document_originals.
        raw={"parser_version": PARSER_VERSION, "parser": "pypdfium2-text", "pages": page_count, "image_pages": image_pages, "empty_pages": empty_pages, "text_quality_pages": text_quality_pages, "unreadable_pages": [p for p in empty_pages if p not in blank_pages], "blank_pages": blank_pages, "page_classes": page_classes, "original_pdf_b64": base64.b64encode(data).decode("ascii")},
    )


def parse_pdf_bytes(data: bytes, filename: str, *, ocr: bool = False) -> ParsedDocument:
    """Parse a PDF (bytes) into a structured, provenance-tagged ParsedDocument.

    Blocking + heavy (loads models). Call via `parse_pdf` to run off-thread. If
    Docling raises or returns almost no content (e.g. rasterization OOM on a huge
    report), fall back to a low-memory text-only parse so the document is never
    lost or ingested empty.
    """
    import tempfile
    from pathlib import Path

    digest = sha256_of(data)

    # Master switch: on constrained hosts Docling/torch is disabled entirely and
    # every PDF goes through the low-memory text-only extractor.
    if not _docling_enabled() or not ocr:
        return _parse_pdf_textonly(data, filename)

    # Large PDFs OOM Docling's page-rasterization pipeline — and a native
    # std::bad_alloc can hard-crash the process (it's not a catchable Python
    # exception). So for big documents we skip the image pipeline entirely and
    # use the low-memory text extractor, which still yields narrative text for IE
    # (losing only table structure). Page count is read cheaply (no rendering).
    try:
        import pypdfium2 as pdfium

        _pdf = pdfium.PdfDocument(data)
        _pages = len(_pdf)
        _pdf.close()
        if _pages > _MAX_DOCLING_PAGES:
            return _parse_pdf_textonly(data, filename)
    except Exception:
        pass

    try:
        converter = _get_converter(ocr)
        # Docling wants a path/stream; a temp file is the most version-robust input.
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / (filename or "document.pdf")
            p.write_bytes(data)
            result = converter.convert(str(p))
        doc = result.document
        try:
            markdown = doc.export_to_markdown()
        except Exception:
            markdown = ""
        try:
            raw = doc.export_to_dict()
        except Exception:
            raw = {}
        page_count = 0
        try:
            page_count = len(getattr(doc, "pages", {}) or {})
        except Exception:
            pass
        title = str(getattr(doc, "name", "") or filename or "document")
        tables = _extract_tables(doc)
        chunks, outline = _extract_chunks_and_outline(doc)
        parser = "docling"
        if not chunks:  # text-item walk yielded nothing → try markdown split
            chunks, outline = _chunks_from_markdown(markdown)
            parser = "docling-md"

        # If Docling produced almost nothing on a multi-page doc (rasterization
        # failures / std::bad_alloc leave empty pages), recover the text cheaply.
        degraded = (len(chunks) == 0 or len(markdown.strip()) < 400) and page_count > 2
        if degraded:
            fb = _parse_pdf_textonly(data, filename)
            if fb.chunks:
                return fb

        raw["original_pdf_b64"] = base64.b64encode(data).decode("ascii")
        return ParsedDocument(
            filename=filename,
            sha256=digest,
            parser=parser,
            page_count=page_count,
            title=title,
            markdown=markdown,
            sections=outline,
            tables=tables,
            chunks=chunks,
            raw=raw,
        )
    except Exception:
        # Docling failed outright (OOM, bad model, corrupt render) — never lose
        # the document; extract what text we can with near-zero memory.
        return _parse_pdf_textonly(data, filename)


_ocr_worker = None
_ocr_lock = asyncio.Lock()
_ocr_ready = False
_ocr_error = None


def docling_status() -> dict[str, Any]:
    alive = _ocr_worker is not None and _ocr_worker.returncode is None
    enabled = _docling_enabled()
    state = "disabled" if not enabled else (
        "busy" if alive and _ocr_ready and _ocr_lock.locked() else
        "ready" if alive and _ocr_ready else
        "warming" if alive else "failed" if _ocr_error else "stopped"
    )
    settings = configured_options()
    return {"enabled": enabled, "ok": alive and _ocr_ready, "state": state,
            "pid": _ocr_worker.pid if alive else None, "device": "cpu",
            "threads": settings.threads, "stage_batch_pages": max(settings.ocr_batch_size, settings.layout_batch_size, settings.table_batch_size), "queue_max_size": settings.queue_max_size,
            "pipeline_options": settings.model_dump(),
            "ocr": "RapidOCR / ONNX Runtime", "error_type": _ocr_error}


async def close_docling_worker() -> None:
    global _ocr_worker, _ocr_ready
    if _ocr_worker and _ocr_worker.returncode is None:
        _ocr_worker.kill()
        await _ocr_worker.wait()
    _ocr_worker = None
    _ocr_ready = False


async def _start_docling_worker() -> None:
    global _ocr_worker, _ocr_ready, _ocr_error
    import sys
    from pathlib import Path
    if _ocr_worker and _ocr_worker.returncode is None:
        return
    _ocr_ready = False
    _ocr_error = None
    _ocr_worker = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.services.document_worker", "--server",
        cwd=Path(__file__).resolve().parents[2],
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        ready = await asyncio.wait_for(_ocr_worker.stdout.readline(), timeout=180)
        if ready.strip() != b"ATLAS_DOCLING_READY":
            raise ValueError("Docling OCR worker could not initialize; verify full dependencies and model downloads")
        _ocr_ready = True
    except BaseException as exc:
        _ocr_error = type(exc).__name__
        await close_docling_worker()
        raise


async def warm_docling_worker() -> None:
    if _docling_enabled():
        async with _ocr_lock:
            await _start_docling_worker()


async def _docling_pages(source: str, output: str, pages: list[int], *, force_ocr_pages: list[int] | None = None) -> None:
    global _ocr_error
    import json
    async with _ocr_lock:
        try:
            await _start_docling_worker()
            _ocr_worker.stdin.write((json.dumps({"source":source,"output":output,"pages":pages,"force_ocr_pages":force_ocr_pages or []}) + "\n").encode())
            await _ocr_worker.stdin.drain()
            done = await asyncio.wait_for(_ocr_worker.stdout.readline(), timeout=300)
            if done.strip() != b"ATLAS_DOCLING_DONE":
                raise ValueError("Docling OCR worker stopped; the durable PDF remains available for retry")
        except BaseException as exc:
            _ocr_error = type(exc).__name__
            await close_docling_worker()
            raise


def _source_pdf(data: bytes) -> tuple[bytes, dict[str, Any]]:
    """Keep source image bytes; convert a validated PNG/JPEG into one OCR page."""
    if b'%PDF-' in data[:1024]:
        return data, {}
    import io
    from PIL import Image, ImageOps
    try:
        image = Image.open(io.BytesIO(data))
    except (OSError, Image.DecompressionBombError):
        raise ValueError('The file is not a readable PNG/JPEG image (corrupt, truncated or over 20 megapixels)') from None
    with image:
        if image.format not in {'PNG','JPEG'}:
            raise ValueError('Only PNG/JPEG images are supported')
        if image.width*image.height > 20_000_000:
            raise ValueError(f'The image has {image.width*image.height/1e6:.1f} megapixels; the limit is 20 megapixels')
        mime = 'image/png' if image.format == 'PNG' else 'image/jpeg'
        output = io.BytesIO()
        upright = ImageOps.exif_transpose(image).convert('RGBA')
        paper = Image.new('RGBA', upright.size, 'white')
        Image.alpha_composite(paper,upright).convert('RGB').save(output,format='PDF',resolution=150)
    return output.getvalue(), {'original_image_b64':base64.b64encode(data).decode('ascii'), 'source_mime':mime,'source_sha256':sha256_of(data)}


async def parse_pdf_fast(data: bytes, filename: str) -> ParsedDocument:
    """Native text plus original bytes, suitable for durable save before OCR."""
    pdf, source = await asyncio.to_thread(_source_pdf,data)
    parsed = await asyncio.to_thread(_parse_pdf_textonly, pdf, filename, allow_empty=True)
    if source:
        parsed.sha256 = source['source_sha256']
        parsed.raw.update(source)
    return parsed


async def _remote_scans(parsed: ParsedDocument, data: bytes, scans: list[int], progress) -> ParsedDocument:
    """Keep native pages; add Codespace Docling passages for scanned pages only."""
    from . import remote_parser
    try:
        result = await remote_parser.parse_remote(data, scans, progress=progress)
        remote = [DocChunk(**{**c, "source_kind": "ocr"}) for c in result["chunks"]]
        tables = [DocTable(**t) for t in result["tables"]]
    except (TypeError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else "Remote parser result has an unexpected structure"
        # An offline Codespace stays distinguishable, so the upload can fall back or wait (B06).
        error = remote_parser.RemoteParserUnavailable if isinstance(exc, remote_parser.RemoteParserUnavailable) else ValueError
        raise error(f"{reason}. Scanned page(s) {', '.join(map(str, scans))} were not read; the original and native text "
                    "for other pages are saved. Retry this job when the remote parser is available.") from None
    parsed.chunks = sorted(parsed.chunks + remote, key=lambda c: (c.page or 0, c.index))
    for i, chunk in enumerate(parsed.chunks):
        chunk.index = i
    parsed.tables = tables
    parsed.sections = result["sections"]
    parsed.markdown = "\n\n".join(c.text for c in parsed.chunks)
    parsed.parser = "pypdfium2+remote-docling"
    read = {c.page for c in remote}
    parsed.raw["docling_documents"] = result["documents"]
    parsed.raw["remote_parser"] = {"transport": "gh codespace", "codespace": result["codespace"], "physical_pages": scans, "jobs": result["jobs"]}
    parsed.raw["ocr_pages"] = sorted(read)
    parsed.raw["unreadable_pages"] = sorted(set(parsed.raw.get("empty_pages", [])) - read - set(parsed.raw.get("blank_pages", [])))
    parsed.raw["parse_warnings"] = ["Native text only on selectable pages; remote Docling OCR on page(s) " + ", ".join(map(str, scans))
                                    + "; verify OCR values against the original pages", *result["warnings"]]
    parsed.raw["parse_warnings"].extend(f"Page {table.page}: {warning}" for table in parsed.tables for warning in table.warnings)
    if parsed.raw["unreadable_pages"]:
        parsed.raw["parse_warnings"].append("Some pages yielded no native or OCR text; inspect the originals")
    if parsed.raw.get("text_quality_pages"):
        parsed.raw["parse_warnings"].append("Some extracted text has undecodable or control glyphs; inspect the original pages")
    _warn_blank(parsed)
    return parsed


def _warn_blank(parsed: ParsedDocument) -> None:
    if parsed.raw.get("blank_pages"):
        parsed.raw["parse_warnings"].append("Blank page(s) skipped: " + ", ".join(map(str, parsed.raw["blank_pages"])))


# Page classes the hosted readers serve (D-05), with the source_kind of their reading.
_HOSTED_CLASSES = {"scanned": "ocr", "ocr_layer": "ocr", "table_heavy": "table", "native_figures": "ocr"}
_NUMBER_TOKEN = re.compile(r"\w*\d\w*")


def _pages(pages) -> str:
    """'1-3, 7' for warnings that name many pages."""
    runs: list[list[int]] = []
    for page in sorted(set(pages)):
        if runs and page == runs[-1][1] + 1:
            runs[-1][1] = page
        else:
            runs.append([page, page])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def _reading_chunks(text: str, page: int, source_kind: str, reading: dict) -> list[DocChunk]:
    """Page-bounded windows over the stored extraction text, so every quote is an exact slice of that text."""
    out = []
    for start, end, kind in _page_spans(text):
        if text[start:end].strip():
            out.append(DocChunk(index=0, text=text[start:end].strip(), page=page, section="", kind=kind, source_kind=source_kind, provenance=[{
                "page_no": page, "charspan": [start, end], "origin": source_kind, "extraction_id": reading["id"],
                "extractor": reading["extractor"], "model": reading["model"]}]))
    return out


async def _hosted_pages(parsed: ParsedDocument, data: bytes, progress, *, document_id=None, skip=frozenset(), remote_failure=None) -> None:
    """Read scanned, table, figure and OCR-layer pages with the 5A chains; native text stays the source elsewhere.

    An unavailable reader leaves its pages pending: a durable run waits (RunWaiting) and resumes from the stored
    readings; other callers keep the native text and a warning naming the pages.
    """
    from app.config import get_settings
    from . import page_extraction as px
    from .chat_budget import capacity_resume_at, waiting_enabled
    from .telemetry import stage
    classes = {p["page"]: p for p in parsed.raw.get("page_classes", [])}
    targets = [page for page, info in classes.items() if info["class"] in _HOSTED_CLASSES and page not in skip]
    transcribe = getattr(get_settings(), "document_transcription_enabled", False)
    readings: dict[int, list[dict]] = {}
    digests: dict[int, str] = {}
    pending, rejected, refused = set(), set(), False
    for page in targets:
        kind = classes[page]["class"]
        if progress:
            progress("page_extraction", f"Reading page {page} ({kind.replace('_', ' ')}) with the hosted page reader")
        png = await asyncio.to_thread(px.render, data, page)
        digests[page] = px.sha256(png)
        chains = [px.text_chain(two_pass=kind in ("scanned", "table_heavy"))] + ([px.transcription_chain()] if transcribe and kind == "scanned" else [])
        async with stage(None, "upload", "page_extraction", page, extractor="hosted", page_class=kind) as timeline:
            for chain in chains:
                try:
                    reading = await px.read(data, page, png, chain, document_id=document_id)
                    readings.setdefault(page, []).append(reading)
                except px.Unavailable as error:
                    pending.add(page)
                    refused = refused or error.refused
                    timeline.update(status="failed", error_class="extraction_unavailable")
                    break
                except px.Rejected:
                    rejected.add(page)
                    timeline.update(status="failed", error_class="parse_failed")
            timeline["cache_hit"] = page in readings and all(r["reused"] for r in readings[page])
    if pending and waiting_enabled():
        from datetime import datetime, timedelta, timezone
        from .document_jobs import RunWaiting
        state, resume_at = await capacity_resume_at([("nvidia", px.PARSE_MODEL)])
        if state != "known":
            # A refused budget has no known reset; a transient outage retries in a minute.
            resume_at = None if refused else datetime.now(timezone.utc) + timedelta(seconds=60)
        raise RunWaiting(resume_at, f"Page extraction paused: page(s) {_pages(pending)} wait for the page reader; "
                         "native text and pages already read stay saved")
    warnings = parsed.raw.setdefault("parse_warnings", [])
    if remote_failure:
        warnings.append(f"Remote Docling unavailable ({remote_failure}); scanned pages were read by the hosted page reader")
    new_chunks, disagreements = [], {}
    for page, found in readings.items():
        kind = classes[page]["class"]
        native = "\n".join(c.text for c in parsed.chunks if c.page == page)
        for reading in found:
            source_kind = "transcription" if reading["extractor"] == "transcription" else _HOSTED_CLASSES[kind]
            new_chunks.extend(_reading_chunks(reading["text"], page, source_kind, reading))
            warnings.extend(f"Page {page}: {warning}" for warning in reading["warnings"])
        if kind == "ocr_layer" and native:
            # Both readings are kept: the existing layer is stored beside the machine reading, which is preferred (WP-08).
            await px.save(document_id, page, digests[page], "ocr_layer", "pdf-text-layer", {}, {"text": native})
            differ = set(_NUMBER_TOKEN.findall(native)) ^ set(_NUMBER_TOKEN.findall(found[0]["text"]))
            if differ:
                disagreements[page] = sorted(differ)[:10]
    # The machine reading replaces an existing OCR layer; scanned pages had no native text.
    replaced = {page for page in readings if classes[page]["class"] in ("scanned", "ocr_layer")}
    for chunk in parsed.chunks:
        if classes.get(chunk.page, {}).get("class") == "ocr_layer":
            chunk.source_kind = "ocr"  # A layer kept for an unread page is still machine-read text.
    kept = [c for c in parsed.chunks if c.page not in replaced]
    parsed.chunks = sorted(kept + new_chunks, key=lambda c: (c.page or 0, c.source_kind != "native"))
    for i, chunk in enumerate(parsed.chunks):
        chunk.index = i
    parsed.markdown = "\n\n".join(c.text for c in parsed.chunks)
    parsed.parser = parsed.parser if "remote" in parsed.parser else "pypdfium2+hosted"
    parsed.raw["extractions"] = {str(page): [{k: r[k] for k in ("id", "extractor", "model", "reused")} for r in found] for page, found in readings.items()}
    read = {page for page, found in readings.items() if found}
    parsed.raw["ocr_pages"] = sorted(set(parsed.raw.get("ocr_pages", [])) | {p for p in read if classes[p]["class"] in ("scanned", "ocr_layer")})
    parsed.raw["unreadable_pages"] = sorted(set(parsed.raw.get("unreadable_pages", [])) - read)
    parsed.raw["ocr_layer_disagreements"] = {str(p): v for p, v in disagreements.items()}
    machine = sorted(p for p in read if classes[p]["class"] in ("scanned", "ocr_layer"))
    if machine:
        warnings.append(f"Page(s) {_pages(machine)}: machine-read text, check the page image")
    if disagreements:
        warnings.append(f"Page(s) {_pages(disagreements)}: the existing OCR layer and the machine reading disagree on numbers or codes; "
                        "the machine reading is used, check the page image")
    figures = [p for p in targets if classes[p]["class"] == "native_figures"]
    if figures:
        warnings.append(f"Page(s) {_pages(figures)}: figure content is visual; answers attach the page image")
    scanned = [p for p in targets if classes[p]["class"] == "scanned"]
    if scanned and not transcribe:
        warnings.append(f"Page(s) {_pages(scanned)}: handwriting, if any, is not transcribed and stays visual evidence")
    if pending:
        warnings.append(f"Page(s) {_pages(pending)} were not fully read: the page reader was unavailable; reprocess to retry")
    if rejected:
        warnings.append(f"Page(s) {_pages(rejected)}: the page reader rejected the page image; its content is visual only")
    rotated = [p for p in targets if classes[p].get("rotation")]
    if rotated:
        warnings.append(f"Page(s) {_pages(rotated)} are rotated in the PDF and were read upright; content turned inside a scan is not detected")
    if "remote" not in parsed.parser:  # _remote_scans already added these.
        if parsed.raw.get("unreadable_pages"):
            warnings.append("Some pages yielded no native or machine-read text; inspect the originals")
        if parsed.raw.get("text_quality_pages"):
            warnings.append("Some extracted text has undecodable or control glyphs; inspect the original pages")
        _warn_blank(parsed)


async def parse_pdf(data: bytes, filename: str, *, ocr: bool = False, progress=None, document_id=None) -> ParsedDocument:
    """Parse layout and tables for every page, independently of asset extraction."""
    import json
    import tempfile
    from pathlib import Path

    original = data
    data, source = await asyncio.to_thread(_source_pdf,data)
    parsed = await asyncio.to_thread(_parse_pdf_textonly, data, filename, allow_empty=True)
    if source:
        parsed.sha256 = sha256_of(original)
        parsed.raw.update(source)
    scans = sorted(set(parsed.raw.get("image_pages", [])).intersection(parsed.raw.get("empty_pages", [])))
    from app.config import get_settings
    from .remote_parser import RemoteParserUnavailable, configured_codespace
    hosted = getattr(get_settings(), "document_extraction_enabled", False) and not _docling_enabled()  # Test doubles may omit it.
    remote_failure = None
    if not _docling_enabled() and scans and configured_codespace():
        try:
            # Optional Docling, preferred for typed scans while the user keeps the Codespace running (WP-08 decision).
            await _remote_scans(parsed, data, scans, progress)
        except RemoteParserUnavailable as exc:
            if hosted:
                remote_failure = str(exc).split(". Scanned page")[0]
            else:
                from .chat_budget import waiting_enabled
                if waiting_enabled():
                    from .document_jobs import RunWaiting
                    raise RunWaiting(None, f"Remote parser offline: {exc}") from None
                raise
        else:
            if hosted:
                await _hosted_pages(parsed, data, progress, document_id=document_id, skip=frozenset(scans))
            if not parsed.chunks:
                raise ValueError("No readable text found after remote OCR. Blank pages, handwriting or diagrams may need manual transcription.")
            return parsed
    if hosted:
        await _hosted_pages(parsed, data, progress, document_id=document_id, remote_failure=remote_failure)
        if not parsed.chunks:
            raise ValueError("No readable text found after page extraction; the page images stay available as visual evidence.")
        return parsed
    if not _docling_enabled():
        parsed.raw["parse_warnings"] = ["Layout, table structure and OCR unavailable; native text only"]
        if parsed.raw.get('text_quality_pages'):
            parsed.raw['parse_warnings'].append('Some extracted text has undecodable or control glyphs; inspect the original pages')
        _warn_blank(parsed)
        if not parsed.chunks:
            raise ValueError("No native text; layout/OCR is disabled. Use original-page input with a supported visual model or remote OCR.")
        return parsed
    if parsed.page_count:
        selected = list(range(1, parsed.page_count + 1))
        # Named files stay in this backend folder; only the isolated worker loads native ML models.
        input_path = output_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".pdf", dir=Path(__file__).parents[2], delete=False) as f:
                f.write(data); input_path = Path(f.name)
            with tempfile.NamedTemporaryFile(suffix=".json", dir=Path(__file__).parents[2], delete=False) as f:
                output_path = Path(f.name)
            enriched = {"chunks": [], "tables": [], "sections": [], "documents": []}
            for start in range(len(selected)):
                pages = selected[start:start+1]
                scans = set(parsed.raw.get("image_pages", [])).intersection(parsed.raw.get("empty_pages", []))
                damaged = sorted(set(pages).intersection(set(parsed.raw.get("text_quality_pages", [])) | scans))
                from .telemetry import stage
                async with stage(None, 'upload', 'page_extraction', pages[0], extractor='docling'):
                    await _docling_pages(str(input_path), str(output_path), pages, force_ocr_pages=damaged)
                batch = json.loads(output_path.read_text(encoding="utf-8"))
                if "error_type" in batch:
                    import logging
                    logging.getLogger("uvicorn.error").warning("Docling worker failed (%s), status=%s, pages=%s; source-free frames: %s", batch['error_type'], batch.get('conversion_status'), batch.get('physical_pages'), batch.get('error_frames', []))
                    raise ValueError(f"Docling processing failed ({batch['error_type']}); original and native text retained for retry")
                for key in enriched:
                    enriched[key].extend(batch.get(key, []))
            replacement = [DocChunk(**c) for c in enriched["chunks"]]
            native_numbers = {}
            for chunk in parsed.chunks:
                native_numbers.setdefault(chunk.page, set()).update(re.findall(r"\d+(?:\.\d+)?", chunk.text))
            replaced_pages = {c.page for c in replacement}
            parsed.chunks = [c for c in parsed.chunks if c.page not in replaced_pages] + replacement
            parsed.chunks.sort(key=lambda c: (c.page or 0, c.index))
            for i, chunk in enumerate(parsed.chunks): chunk.index = i
            parsed.tables = [DocTable(**t) for t in enriched["tables"]]
            parsed.sections = enriched["sections"]
            parsed.markdown = "\n\n".join(c.text for c in parsed.chunks)
            parsed.parser = "pypdfium2+docling"
            parsed.raw["docling_documents"] = enriched["documents"]
            parsed.raw["layout_pages"] = selected
            parsed.raw["ocr_pages"] = sorted(set(parsed.raw.get("image_pages", []) + parsed.raw.get("text_quality_pages", [])))
            for chunk in replacement:
                if chunk.page in scans or chunk.page in parsed.raw.get("text_quality_pages", []):
                    chunk.source_kind = "ocr"
            parsed.raw["unreadable_pages"] = sorted(set(selected) - replaced_pages - set(parsed.raw.get("blank_pages", [])))
            parsed.raw["text_quality_pages"] = sorted({c.page for c in parsed.chunks if _BAD_GLYPHS.search(c.text) and c.page})
            parsed.raw["parse_warnings"] = []
            parsed.raw["parse_warnings"].extend("Docling layout/OCR partially completed on pages " + ", ".join(map(str,d['physical_pages']))
                                              for d in enriched['documents'] if d.get('status', 'success') != 'success')
            if parsed.raw["unreadable_pages"]:
                parsed.raw["parse_warnings"].append("Some pages yielded no layout text; inspect the originals")
            if parsed.raw["text_quality_pages"]:
                parsed.raw["parse_warnings"].append("Some extracted text has undecodable glyphs; inspect the original pages")
            if any(not str(column).strip() or len(table.columns) != len(set(table.columns)) for table in parsed.tables for column in table.columns):
                parsed.raw["parse_warnings"].append("Some table headers are missing or repeated; verify column relationships on the original pages")
            parsed.raw["parse_warnings"].extend(f"Page {table.page}: {warning}" for table in parsed.tables for warning in table.warnings)
            extracted_numbers = {}
            for chunk in parsed.chunks:
                extracted_numbers.setdefault(chunk.page, set()).update(re.findall(r"\d+(?:\.\d+)?", chunk.text))
            parsed.raw["numeric_discrepancy_pages"] = sorted(page for page, numbers in native_numbers.items() if page and not numbers.issubset(extracted_numbers.get(page, set())))
            if parsed.raw["numeric_discrepancy_pages"]:
                parsed.raw["parse_warnings"].append("Layout/OCR omitted or changed native numeric tokens on pages " + ", ".join(map(str, parsed.raw["numeric_discrepancy_pages"])))
            _warn_blank(parsed)
        except asyncio.TimeoutError:
            raise ValueError("Docling processing exceeded five minutes; split this scan into smaller PDFs.") from None
        finally:
            for path in (input_path, output_path):
                if path: path.unlink(missing_ok=True)
    if not parsed.chunks:
        raise ValueError("No readable text found after parsing/OCR. Blank pages, handwriting or diagrams may need manual transcription.")
    return parsed


# --- (de)serialization for durable storage ---------------------------------
def parsed_to_dict(doc: ParsedDocument) -> dict[str, Any]:
    """Serialize a ParsedDocument to a JSON-safe dict (durable custody record)."""
    return {
        "filename": doc.filename,
        "sha256": doc.sha256,
        "parser": doc.parser,
        "page_count": doc.page_count,
        "title": doc.title,
        "markdown": doc.markdown,
        "sections": list(doc.sections),
        "tables": [asdict(t) for t in doc.tables],
        "chunks": [asdict(c) for c in doc.chunks],
        "raw": doc.raw,
    }


def parsed_from_dict(d: dict[str, Any]) -> ParsedDocument:
    """Reconstruct a ParsedDocument from its stored dict (recovery / reprocess)."""
    return ParsedDocument(
        filename=d.get("filename", ""),
        sha256=d.get("sha256", ""),
        parser=d.get("parser", ""),
        page_count=int(d.get("page_count", 0) or 0),
        title=d.get("title", ""),
        markdown=d.get("markdown", ""),
        sections=list(d.get("sections", []) or []),
        tables=[
            DocTable(
                page=t.get("page"),
                section=t.get("section", ""),
                columns=list(t.get("columns", []) or []),
                rows=list(t.get("rows", []) or []),
                provenance=list(t.get("provenance", []) or []),
                cells=list(t.get("cells", []) or []),
                warnings=list(t.get("warnings", []) or []),
            )
            for t in (d.get("tables") or [])
        ],
        chunks=[
            DocChunk(
                index=int(c.get("index", i)),
                text=c.get("text", ""),
                page=c.get("page"),
                section=c.get("section", ""),
                kind=c.get("kind", "text"),
                provenance=list(c.get("provenance", []) or []),
                source_kind=c.get("source_kind", "native"),
            )
            for i, c in enumerate(d.get("chunks") or [])
        ],
        raw=d.get("raw") or {},
    )
