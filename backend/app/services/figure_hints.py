"""Find figure pages in source passages and operator-selected Codespace output."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .document_validation import read_json

FIGURE_NUMBER = r"[0-9]{1,4}(?:[.-][0-9]{1,4}){0,2}"
_CAPTION_START = r"^[ \t]*fig(?:ure)?\.?[ \t]+"
_NUMBER_END = r"(?![\w-]|\.[0-9])"
_FIGURE_LABEL = re.compile(rf"{_CAPTION_START}({FIGURE_NUMBER}){_NUMBER_END}", re.I | re.M)
_Page = Annotated[int, Field(ge=1, le=1000)]


class _WorkerModel(BaseModel):
    model_config = ConfigDict(strict=True)


class _Validation(_WorkerModel):
    errors: Literal[0]


class _Manifest(_WorkerModel):
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    artifact_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    physical_pages: list[_Page] = Field(min_length=1, max_length=10)
    exit_code: Literal[0]
    failure: Literal[None]
    output_present: Literal[True]
    validation: _Validation


class _Batch(_WorkerModel):
    status: Literal['success']
    physical_pages: list[_Page] = Field(min_length=1, max_length=10)


class _Chunk(_WorkerModel):
    page: _Page
    text: str = Field(max_length=64 * 1024)


class _WorkerOutput(_WorkerModel):
    documents: list[_Batch] = Field(min_length=1, max_length=10)
    chunks: list[_Chunk] = Field(min_length=1, max_length=4000)


def read_figure_hints(directory: Path) -> tuple[str, dict[int, dict]]:
    """Import only figure labels. Raw OCR remains unverified navigation data."""
    directory = directory.resolve()
    manifest_path, original, result = ((directory / name).resolve() for name in ('manifest.json', 'source.pdf', 'document.json'))
    if any(path.parent != directory or not path.is_file() for path in (manifest_path, original, result)):
        raise ValueError('The job directory must contain its own manifest, source PDF and parser output.')
    manifest = _Manifest.model_validate(read_json(manifest_path, 32 * 1024))
    if original.stat().st_size > 50 * 1024**2:
        raise ValueError('The job source exceeds the document size limit.')
    with original.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != manifest.source_sha256:
            raise ValueError('The job source hash does not match its manifest.')
    limit = 16 * 1024**2
    with result.open('rb') as artifact:
        data = artifact.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Parser output exceeds 16 MiB. Run a smaller page batch.')
    digest = hashlib.sha256(data).hexdigest()
    if manifest.artifact_sha256 is not None and manifest.artifact_sha256 != digest:
        raise ValueError('The parser output hash does not match its job manifest.')
    parsed = _WorkerOutput.model_validate_json(data)
    pages = sorted(page for batch in parsed.documents for page in batch.physical_pages)
    if len(set(pages)) != len(pages) or pages != sorted(manifest.physical_pages) or set(pages) != {c.page for c in parsed.chunks}:
        raise ValueError('The parser output does not match the completed physical pages.')
    hints = {page: set() for page in pages}
    for chunk in parsed.chunks:
        hints[chunk.page].update(_FIGURE_LABEL.findall(chunk.text))
    if any(len(labels) > 64 for labels in hints.values()):
        raise ValueError('Too many figure labels on a single page. Inspect the parser output.')
    return manifest.source_sha256, {page: {'figures': sorted(labels), 'artifact_sha256': digest} for page, labels in hints.items()}


async def store_figure_hints(conn, document_id: int, source_sha256: str, hints: dict[int, dict]) -> bool:
    async with conn.transaction():
        saved = await conn.fetchval("""
            select id from document_parses
            where id=$1 and sha256=$2 and page_count >= $3 and exists(select 1 from document_originals o where o.document_id=document_parses.id)
            for update
        """, document_id, source_sha256, max(hints))
        if saved is None:
            return False
        await conn.executemany("""
            insert into document_figure_hints(document_id,page,source_sha256,artifact_sha256,figures)
            values($1,$2,$3,$4,$5)
            on conflict(document_id,page) do update set source_sha256=excluded.source_sha256,
                artifact_sha256=excluded.artifact_sha256, figures=excluded.figures
        """, [(document_id, page, source_sha256, hint['artifact_sha256'], hint['figures']) for page, hint in hints.items()])
        return True


async def find_figure_pages(conn, document_ids: list[int], figure: str) -> list[dict]:
    caption = rf"(?n){_CAPTION_START}{re.escape(figure)}{_NUMBER_END}"
    rows = await conn.fetch("""
        select d.id as document_id, d.filename, d.sha256, pages.page
        from (
            select document_id, source_sha256, page
            from document_figure_hints
            where document_id=any($1::bigint[]) and $2=any(figures)
            union
            select document_id, evidence->>'source_sha256', page
            from document_chunks
            where document_id=any($1::bigint[]) and page between 1 and 1000
              and tsv @@ to_tsquery('simple', 'figure | fig') and text ~* $3
        ) pages join document_parses d on d.id=pages.document_id and d.sha256=pages.source_sha256
        where pages.page<=d.page_count
        order by d.id, pages.page limit 21
    """, document_ids, figure, caption)
    return [dict(row) for row in rows]
