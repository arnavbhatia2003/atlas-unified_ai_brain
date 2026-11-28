"""Version source evidence independently of retrieval descriptions and rankings."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict

from .documents import PARSER_VERSION, ParsedDocument

_SENTENCE_END = re.compile(r"(?<=[^\s\d][.!?])(?=\s)")


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalized_quote(text: str) -> str:
    # Normalise Unicode and whitespace only. Never repair values or font mappings.
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def index_version(parsed: ParsedDocument) -> str:
    content = json.dumps({"parser_version": parsed.raw.get("parser_version", PARSER_VERSION),
                          "parser": parsed.parser, "chunks": [asdict(c) for c in parsed.chunks]},
                         sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return text_hash(content)


def chunk_metadata(parsed: ParsedDocument, chunk) -> dict:
    classes = parsed.raw.get("page_classes") or []
    # page_classes lists pages in order, so a chunk's class is at page - 1.
    page_class = classes[chunk.page - 1].get("class") if chunk.page and chunk.page <= len(classes) and classes[chunk.page - 1].get("page") == chunk.page else None
    return {"source_sha256": parsed.sha256, "index_version": parsed.raw["index_version"],
            "parser_version": parsed.raw.get("parser_version", PARSER_VERSION), "parser": parsed.parser,
            "text_sha256": text_hash(chunk.text), "kind": chunk.kind, "provenance": chunk.provenance,
            "retrieval_context": chunk.section, "source_kind": getattr(chunk, "source_kind", "native"), "page_class": page_class,
            "chunking_version": parsed.raw.get("chunking_version", "page-window-1")}


def retrieval_text(text: str, context: str = "") -> str:
    return f"Section: {context}\n{text}" if context else text


def evidence_spans(passages: dict[str, str]) -> dict[str, dict]:
    """Expose exact source slices for selection, without asking a model to retype them."""
    spans = {}
    for citation, text in passages.items():
        digest = text_hash(text)
        position = 0
        while position < len(text):
            end = min(position+160, len(text))
            if end < len(text):
                # Prefer a sentence end so a condition is not severed from its label or object; list numbers ("2.") are not ends.
                sentence = [m.end() for m in _SENTENCE_END.finditer(text, position+12, end+1)]
                boundary = sentence[-1] if sentence else max(text.rfind("\n", position+12, end), text.rfind(" | ", position+12, end), text.rfind(" ", position+12, end))
                if boundary > position:
                    end = boundary
            piece = text[position:end]
            start = position + len(piece)-len(piece.lstrip())
            stop = position + len(piece.rstrip())
            quote = text[start:stop]
            if quote:
                span_id = "E"+text_hash(f"{citation}:{digest}:{start}:{stop}")[:16]
                span = {"citation": citation, "quote": quote, "start": start, "end": stop, "text_sha256": digest}
                if span_id in spans and spans[span_id] != span:
                    raise ValueError("Evidence span identity collision")
                spans[span_id] = span
            position = max(end, position+1)
    return spans
