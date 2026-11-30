"""Document ingest — the chain-of-custody boundary for PDF sources.

The whole point of this module is a single, explicit, testable ordering:

    1. parse            (may fail — nothing has been persisted yet)
    2. DURABLE SAVE     ← the chain-of-custody boundary
    3. post-save work   (extraction/resolution; may fail — the parse SURVIVES)

Invariants (safety-critical, per the testing steering — verified by tests):
  * A failure BEFORE the durable save persists NOTHING and leaves the corpus
    unchanged.
  * A failure AFTER the durable save leaves the raw parse stored and recoverable
    (status='error'), so the source is never lost and processing is re-runnable.

The datastore is an injectable Protocol so the ordering can be tested with an
in-memory fake (deterministic, no DB), while production uses `PgDocumentStore`.
Parsing and post-save work are also injectable for the same reason.
"""

from __future__ import annotations

import json
import asyncio
from contextlib import suppress
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import uuid4

from .telemetry import stage
from .documents import (
    ParsedDocument,
    _docling_enabled,
    parse_pdf,
    parse_pdf_fast,
    parsed_from_dict,
    parsed_to_dict,
    sha256_of,
)

_ORIGINAL_KEYS = ("original_image_b64", "original_pdf_b64")


def original_of(parsed: ParsedDocument) -> bytes | None:
    """The uploaded bytes carried by a fresh parse: the image itself for images, else the PDF. Hash-checked."""
    import base64
    encoded = parsed.raw.get("original_image_b64") or parsed.raw.get("original_pdf_b64")
    data = base64.b64decode(encoded, validate=True) if encoded else None
    return data if data is not None and sha256_of(data) == parsed.sha256 else None


def _mime_of(data: bytes) -> str:
    return "image/png" if data.startswith(b"\x89PNG") else "image/jpeg" if data.startswith(b"\xff\xd8\xff") else "application/pdf"


def stored_json(parsed: ParsedDocument) -> str:
    """The parse record without byte copies; originals live in document_originals (D-12)."""
    data = parsed_to_dict(parsed)
    data["raw"] = {k: v for k, v in data["raw"].items() if k not in _ORIGINAL_KEYS}
    return json.dumps(data)


# Injection points (so both failure modes are unit-testable without Docling/DB).
Parser = Callable[[bytes, str], Awaitable[ParsedDocument]]
PostSave = Callable[["DocumentStore", int, ParsedDocument], Awaitable[None]]
DocTypeInfer = Callable[[ParsedDocument], str]


class DocumentStore(Protocol):
    """Persistence surface for document parses (the custody record)."""

    async def sha_status(self, sha256: str) -> str | None:
        """Return the stored status for this content hash, or None if unseen."""

    async def save_parse(
        self, system: str, parsed: ParsedDocument, doc_type: str | None
    ) -> int:
        """DURABLY store the parse (status='parsed') and return its id.

        This is the chain-of-custody boundary: once this returns, the source is
        recoverable even if everything after it fails.
        """

    async def mark_processed(self, parse_id: int) -> None:
        ...

    async def mark_error(self, parse_id: int, error: str) -> None:
        ...

    async def load_parse(self, parse_id: int) -> ParsedDocument | None:
        """Reload a stored parse (for recovery / reprocessing)."""


@dataclass
class IngestResult:
    status: str  # 'processed' | 'error' | 'skipped'
    parse_id: int | None
    parsed: ParsedDocument | None
    error: str | None = None


async def ingest_document(
    store: DocumentStore,
    system: str,
    filename: str,
    data: bytes,
    *,
    parser: Parser = parse_pdf,
    post_save: PostSave | None = None,
    doc_type_infer: DocTypeInfer | None = None,
) -> IngestResult:
    """Parse a PDF and durably store it before any downstream processing.

    Returns an IngestResult; never raises for the two designed failure modes —
    it reports them so the caller (SSE endpoint) can surface status while the
    custody invariants above always hold.
    """
    sha = sha256_of(data)

    # Dedupe: skip only if FULLY processed. A 'parsed' (saved but interrupted)
    # or 'error' doc is reprocessed, so an ingestion cut off mid-way (e.g. the
    # browser navigated away before background jobs existed) recovers on re-run.
    existing = await store.sha_status(sha)
    if existing == "processed":
        save_original = getattr(store, "save_original", None)
        if save_original is not None:
            await save_original(sha, data)
        return IngestResult(status="skipped", parse_id=None, parsed=None)

    # --- 1. parse (PRE-durable) — a failure here persists NOTHING ----------
    try:
        parsed = await parser(data, filename)
    except Exception as exc:  # noqa: BLE001 - report, persist nothing
        return IngestResult(status="error", parse_id=None, parsed=None, error=str(exc))

    doc_type = None
    if doc_type_infer is not None:
        try:
            doc_type = doc_type_infer(parsed)
        except Exception:
            doc_type = None

    # --- 2. DURABLE SAVE (chain-of-custody boundary) -----------------------
    try:
        parse_id = await store.save_parse(system, parsed, doc_type)
    except Exception as exc:
        return IngestResult(status="error", parse_id=None, parsed=parsed, error=f"Durable save failed: {type(exc).__name__}")

    # --- 3. post-save processing — a failure here KEEPS the stored parse ---
    if post_save is not None:
        try:
            await post_save(store, parse_id, parsed)
        except Exception as exc:  # noqa: BLE001 - parse retained + recoverable
            await store.mark_error(parse_id, str(exc))
            return IngestResult(
                status="error", parse_id=parse_id, parsed=parsed, error=str(exc)
            )

    await store.mark_processed(parse_id)
    return IngestResult(status="processed", parse_id=parse_id, parsed=parsed)


class PgDocumentStore:
    """Postgres-backed DocumentStore (the `document_parses` table).

    Pool-backed with short-lived per-call connections, so a long-running parse
    never holds a pooled connection open.
    """

    def __init__(self, pool: Any, extract_assets: bool = False, force: bool = False) -> None:
        self._pool = pool
        self._extract_assets = extract_assets
        self._force = force

    async def sha_status(self, sha256: str) -> str | None:
        if self._force:
            return None
        async with self._pool.acquire() as conn:
            return await conn.fetchval("select status from document_parses where sha256 = $1", sha256)

    async def save_original(self, sha256: str, data: bytes) -> None:
        """Restore a missing original for an already processed document (same content hash)."""
        if sha256_of(data) != sha256:
            return
        async with self._pool.acquire() as conn:
            await conn.execute("""insert into document_originals(document_id,sha256,mime,size,bytes)
                select id,sha256,$2,$3,$4 from document_parses where sha256=$1 on conflict(document_id) do nothing""",
                sha256, _mime_of(data), len(data), data, timeout=60)

    async def save_parse(
        self, system: str, parsed: ParsedDocument, doc_type: str | None
    ) -> int:
        from .document_index import replace_document_chunks
        from .documents import structure_document
        from .evidence import index_version
        structure_document(parsed)
        parsed.raw["index_version"] = index_version(parsed)
        parsed.raw.setdefault("asset_extraction", {"status": "queued" if self._extract_assets else "not_requested", "coverage": "none"})
        async with stage(None, 'upload', 'save', parsed.filename), self._pool.acquire() as conn, conn.transaction():
            parse_id = await conn.fetchval(
                """
                insert into document_parses
                    (system, filename, sha256, doc_type, parser, page_count,
                     title, parsed, status)
                values ($1,$2,$3,$4,$5,$6,$7,$8::jsonb,'parsed')
                on conflict (sha256) do update set status = 'parsed', error = null, parsed = excluded.parsed, parser = excluded.parser, page_count = excluded.page_count
                returning id
                """,
                system,
                parsed.filename,
                parsed.sha256,
                doc_type,
                parsed.parser,
                parsed.page_count,
                parsed.title,
                stored_json(parsed),
                timeout=60,
            )
            original = original_of(parsed)
            if original is not None:
                # Original bytes can reach 50 MiB; keep a bounded write budget without slowing query failure.
                await conn.execute("""insert into document_originals(document_id,sha256,mime,size,bytes) values($1,$2,$3,$4,$5)
                    on conflict(document_id) do nothing""", parse_id, parsed.sha256, _mime_of(original), len(original), original, timeout=60)
            async with stage(None, 'upload', 'chunk', parsed.filename, chunks=len(parsed.chunks)):
                await replace_document_chunks(conn, parse_id, parsed)
            return parse_id

    async def mark_processed(self, parse_id: int) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                "update document_parses set status='processed', "
                "processed_at=now(), error=null where id=$1",
                parse_id,
            )

    async def mark_error(self, parse_id: int, error: str) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                "update document_parses set status='error', error=$2 where id=$1",
                parse_id,
                error[:4000],
            )

    async def load_parse(self, parse_id: int) -> ParsedDocument | None:
        async with self._pool.acquire() as conn:
            row = await conn.fetchval(
                "select parsed from document_parses where id=$1", parse_id
            )
        if row is None:
            return None
        data = json.loads(row) if isinstance(row, str) else row
        return parsed_from_dict(data)


async def _staged_parse(data: bytes, filename: str) -> ParsedDocument:
    async with stage(None, 'upload', 'parse', filename):
        return await parse_pdf_fast(data, filename)


def _clean_system_name(filename: str) -> str:
    """A stable, human-ish source name for a document (the connector name)."""
    import os

    base = os.path.splitext(os.path.basename(filename))[0]
    base = base.replace("_", " ").replace("-", " ").strip()
    return " ".join(w for w in base.split() if w)[:80] or "Document"


async def _ensure_document_connector(pool: Any, system: str, doc_type: str | None) -> None:
    """Register a `kind='document'` connector so the PDF shows up as a source."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            insert into connectors (name, description, kind, status)
            values ($1, $2, 'document', 'idle')
            on conflict (name) do nothing
            """,
            system,
            doc_type or "Document (PDF)",
        )


async def ingest_document_events(
    system: str,
    filename: str,
    data: bytes,
    *,
    post_save: PostSave | None = None,
    doc_type_infer: DocTypeInfer | None = None,
):
    """SSE-friendly document ingest: parse -> durable save -> (post-save).

    Yields dict events (parse / saved / complete / skipped / error). The heavy
    parse runs off-thread inside `ingest_document`; no pooled connection is held
    during it (PgDocumentStore acquires per call).
    """
    from app.db import get_pool

    pool = get_pool()
    store = PgDocumentStore(pool)

    mode = "Docling layout, tables and OCR" if _docling_enabled() else "native text only; Layout/OCR disabled"
    yield {"step": "parse", "message": f"Reading {filename}: {mode}", "filename": filename}
    res = await ingest_document(
        store, system, filename, data, post_save=post_save, doc_type_infer=doc_type_infer
    )

    if res.status == "skipped":
        yield {"step": "skipped", "message": f"{filename}: already ingested (identical content)", "filename": filename}
        return
    if res.status == "error":
        where = (
            "after durable save — the parse is retained and recoverable"
            if res.parse_id
            else "before durable save — nothing was persisted"
        )
        yield {
            "step": "error",
            "message": f"{filename}: {res.error} (failed {where})",
            "filename": filename,
            "parse_id": res.parse_id,
        }
        return

    stats = res.parsed.stats() if res.parsed else {}
    await _ensure_document_connector(pool, system, None)
    yield {
        "step": "complete",
        "message": (
            f"Ingested {filename}: {stats.get('pages', 0)} page(s), "
            f"{stats.get('chunks', 0)} passage(s), {stats.get('tables', 0)} table(s) — "
            f"durably stored (chain-of-custody)"
        ),
        "filename": filename,
        "parse_id": res.parse_id,
        "stats": stats,
    }


# --- generic extraction cache + corpus storage (Phase 2) -------------------
async def _extract_and_cache(pool: Any, parsed: ParsedDocument, progress=None):
    """Return (records, doc_type) for a parse. Each passage's reading is stored in asset_mentions,
    so a resumed or repeated extraction re-calls the model only for unread passages."""
    from app.services.doc_extract import classify_doc_type, extract_document_records

    async def load(key):
        async with pool.acquire() as conn:
            value = await conn.fetchval("select mentions from asset_mentions where chunk_sha256=$1 and version=$2", *key)
        return None if value is None else json.loads(value) if isinstance(value, str) else value

    async def save(key, mentions):
        async with pool.acquire() as conn:
            await conn.execute("""insert into asset_mentions(chunk_sha256,version,mentions) values($1,$2,$3::jsonb)
                on conflict(chunk_sha256,version) do nothing""", *key, json.dumps(mentions))

    records = await extract_document_records(parsed, load=load, save=save, progress=progress)
    async with pool.acquire() as conn:
        doc_type = await conn.fetchval("select doc_type from doc_extractions where sha256=$1", parsed.sha256)
    doc_type = doc_type or await classify_doc_type(parsed)
    async with pool.acquire() as conn:
        await conn.execute(
            "insert into doc_extractions (sha256, doc_type, records) "
            "values ($1,$2,$3::jsonb) on conflict (sha256) do update set "
            "records = excluded.records, doc_type = excluded.doc_type",
            parsed.sha256,
            doc_type,
            json.dumps(records),
        )
    return records, doc_type


async def _store_source_records(pool: Any, system: str, records: list[dict]) -> int:
    """Durably insert extracted mention records into source_records (dedup by
    system+record_id), mirroring the pipeline's raw-record convention."""
    n = 0
    async with pool.acquire() as conn:
        for rec in records:
            rid = str(rec.get("record_id"))
            if not rid:
                continue
            full = f"{system}:{rid}"
            inserted = await conn.fetchval(
                "insert into source_records (system, record_id, raw_json) "
                "values ($1,$2,$3::jsonb) on conflict (system, record_id) "
                "do nothing returning id",
                system,
                full,
                json.dumps({**rec, "record_id": rid}),
            )
            if inserted is not None:
                n += 1
    return n


async def _set_parse_doc_type(pool: Any, parse_id: int, doc_type: str | None) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "update document_parses set doc_type=$2 where id=$1", parse_id, doc_type
        )


async def _cursor(pool: Any, run_id: str | None, key: str, stage_name: str, status: str = "running", *, document_id=None, cursor=None) -> None:
    """Per-document stage cursor in run_items; a restarted run resumes from it."""
    if run_id is None:
        return
    async with pool.acquire() as conn:
        await conn.execute("""insert into run_items(run_id,item_key,document_id,stage,cursor,status) values($1,$2,$3,$4,$5::jsonb,$6)
            on conflict(run_id,item_key) do update set document_id=coalesce(excluded.document_id,run_items.document_id),
                stage=excluded.stage,cursor=excluded.cursor,status=excluded.status,updated_at=now()""",
            run_id, key, document_id, stage_name, json.dumps(cursor), status)


async def ingest_documents_events(items: list[tuple[str, str, bytes]], *, extract_assets: bool = False, force: bool = False, run_id: str | None = None):
    """Batch document ingest with chain-of-custody per doc, then ONE corpus
    re-resolution over everything (so a folder of PDFs resolves together).

    Per doc: parse -> DURABLE SAVE -> extract (cached) -> store records durably.
    After all docs: re-resolve the full corpus via the existing pipeline, which
    clusters the new mention records into unified assets and projects the
    physical + operational graph (operational edges come from `_event_kind`).

    run_id (a durable run) enables stage cursors and waiting: an embedding outage or budget refusal raises RunWaiting,
    and a resumed run continues each document from its cursor. Each document gets its own stage budgets.
    """
    import math
    from app.db import get_pool
    from .chat_budget import _current, chat_budget
    from .document_jobs import UNKNOWN_WAIT_LIMIT

    pool = get_pool()
    store = PgDocumentStore(pool, extract_assets, force)
    outer = _current.get()
    budget_id = run_id or (outer["run_id"] if outer else uuid4().hex)
    # The stall watchdog bounds progress in a run; this only keeps stage deadlines finite.
    stage_seconds = UNKNOWN_WAIT_LIMIT.total_seconds()

    yield {"step": "start", "message": f"Ingesting {len(items)} document(s)"}
    any_ok = False
    failed = 0
    processed_ids = []
    layout_enabled = _docling_enabled()
    from app.config import get_settings
    from .remote_parser import configured_codespace
    remote = configured_codespace()
    hosted = getattr(get_settings(), "document_extraction_enabled", False) and not layout_enabled

    for system, filename, data in items:
        sha = sha256_of(data)
        async with pool.acquire() as conn:
            existing = await conn.fetchrow("select id,system,filename from document_parses where sha256=$1", sha)
            item = run_id and await conn.fetchrow("select stage,status,document_id from run_items where run_id=$1 and item_key=$2", run_id, sha)
        if existing:
            system, filename = existing["system"], existing["filename"]
        if item and item["status"] == "done":
            any_ok = True
            if item["document_id"] is not None:
                processed_ids.append(item["document_id"])
            yield {"step": "skip", "message": f"{filename}: already processed in this run", "filename": filename}
            continue
        # A restarted run continues a saved document at its embedding or asset stage instead of parsing it again.
        resume_id = existing["id"] if item and existing and item["stage"] in ("embed", "assets") and item["document_id"] == existing["id"] else None
        if resume_id is None:
            await _cursor(pool, run_id, sha, "parse")
        yield {
            "step": "parse",
            "message": f"Reading {filename}: " + (
                "native text first, then Docling layout, tables and OCR"
                if layout_enabled else f"native text; scanned pages go to remote parser Codespace {remote}"
                + ("; other scanned, table, figure and OCR-layer pages go to the hosted page reader" if hosted else "")
                if remote else "native text; scanned, table, figure and OCR-layer pages go to the hosted page reader"
                if hosted else "native text only; Layout/OCR disabled"
            ),
            "filename": filename,
        }
        state: dict[str, Any] = {"records": 0, "doc_type": None}
        progress = asyncio.Queue()

        def notify(step, message, **data):
            progress.put_nowait({"step": step, "message": message, "filename": filename, **data})

        async def _post(_store, parse_id: int, parsed: ParsedDocument, resumed: bool = False) -> None:
            await _ensure_document_connector(pool, system, None)
            if resumed:
                progress.put_nowait({"step": "resumed", "parse_id": parse_id, "filename": filename,
                                     "message": f"{filename}: continuing from its saved passages; parsing is not repeated"})
            else:
                progress.put_nowait({
                    "step": "searchable" if parsed.chunks else "saved",
                    "parse_id": parse_id,
                    "message": f"{filename}: original saved; {len(parsed.chunks)} native passages available for questions. "
                        + ("Layout/OCR processing follows. " if layout_enabled else "Scanned pages, if any, go to the remote parser. " if remote
                           else "Hosted page reading follows for scanned, table, figure and OCR-layer pages. " if hosted
                           else "Layout/OCR disabled; native text only. ")
                        + ("Asset extraction follows." if extract_assets else "Asset extraction not requested."),
                })
                from .documents import _HOSTED_CLASSES
                from .page_extraction import CALLS_PER_PAGE
                pages = sum(p.get("class") in _HOSTED_CLASSES for p in parsed.raw.get("page_classes", []))
                # Page-reader budget (WP-09): the worst case per hosted page, retained across restarts like embeddings.
                with chat_budget(budget_id, notify, persistent=True, max_wait=0 if run_id else None, max_calls=max(1, pages * CALLS_PER_PAGE),
                                 max_tokens=math.inf, timeout=stage_seconds, item=f"extract:{sha}"):
                    async with stage(None, 'upload', 'page_extraction', filename):
                        enriched = await parse_pdf(data, filename, document_id=parse_id, progress=lambda step, message: progress.put_nowait(
                            {"step": step, "message": f"{filename}: {message}", "filename": filename, "parse_id": parse_id}))
                await _store.save_parse(system, enriched, None)
                parsed.__dict__.update(enriched.__dict__)
                if not parsed.chunks:
                    raise ValueError("No readable text found; blank pages or unreadable scans need manual transcription")
            await _cursor(pool, run_id, sha, "embed", document_id=parse_id)
            from .document_index import index_document_embeddings
            async with pool.acquire() as conn:
                passages = await conn.fetchval("select count(*) from document_chunks where document_id=$1", parse_id)

            async def covered(embedded, total):
                await _cursor(pool, run_id, sha, "embed", document_id=parse_id, cursor={"embedded": embedded, "total": total})
                progress.put_nowait({"step": "embedding", "message": f"{filename}: semantic index {embedded} of {total} passages",
                                     "filename": filename, "parse_id": parse_id, "embedded": embedded, "total": total})
            # Embedding budget: ceil(passages / 50) x 2 calls per document, retained across restarts, plus room to isolate
            # passages the provider rejects (halving a 50-passage batch costs up to 2 x 50 calls). Without it one
            # content-screening 422 exhausted the 4-call budget and the upload waited forever (30 Nov live demo).
            # Bounded by calls, not estimated tokens; pacing waits are allowed because the run is in the background.
            with chat_budget(budget_id, notify, persistent=True, max_wait=0 if run_id else None,
                             max_calls=max(1, math.ceil(passages / 50) * 2 + 2 * passages),
                             max_tokens=math.inf, timeout=stage_seconds, item=f"embed:{sha}"):
                parsed.raw['semantic_index'] = await index_document_embeddings(pool, parse_id, progress=covered)
            async with pool.acquire() as conn:
                # Keep the indexer's rejected-passage warning when this parse is saved again below.
                stored_warnings = await conn.fetchval("select parsed->'raw'->'parse_warnings' from document_parses where id=$1", parse_id)
            if stored_warnings is not None:
                parsed.raw['parse_warnings'] = json.loads(stored_warnings) if isinstance(stored_warnings, str) else stored_warnings
            if parsed.raw['semantic_index'] != 'ready':
                progress.put_nowait({'step':'retrieval_warning', 'message':f"{filename}: semantic index {parsed.raw['semantic_index']}; keyword passages remain available"})
            # Asset extraction never runs inside the upload (WP-17); a requested one is queued as its own run below.
            async with pool.acquire() as conn:
                cached = await conn.fetchval("select exists(select 1 from doc_extractions where sha256=$1)", parsed.sha256)
            parsed.raw["asset_extraction"] = ({"status": "queued", "coverage": "none"} if extract_assets else
                                              {"status": "cached", "coverage": "unknown (legacy cache)"} if cached else
                                              {"status": "not_requested", "coverage": "none"})
            async with pool.acquire() as conn:
                await conn.execute("update document_parses set parsed=$2::jsonb where id=$1", parse_id, stored_json(parsed), timeout=60)

        async def _resume(parse_id: int) -> IngestResult:
            # The post-save half of ingest_document, from the stored parse.
            parsed = await store.load_parse(parse_id)
            try:
                await _post(store, parse_id, parsed, resumed=True)
            except Exception as exc:  # noqa: BLE001 - parse retained + recoverable
                await store.mark_error(parse_id, str(exc))
                return IngestResult(status="error", parse_id=parse_id, parsed=parsed, error=str(exc))
            await store.mark_processed(parse_id)
            return IngestResult(status="processed", parse_id=parse_id, parsed=parsed)

        task = asyncio.create_task(_resume(resume_id) if resume_id else
                                   ingest_document(store, system, filename, data, parser=_staged_parse, post_save=_post))
        notice = asyncio.create_task(progress.get())
        try:
            # Relay every progress event while parsing waits, e.g. on the remote parser.
            while not task.done():
                done, _ = await asyncio.wait([task, notice], return_when=asyncio.FIRST_COMPLETED)
                if notice in done:
                    yield notice.result()
                    notice = asyncio.create_task(progress.get())
            while not progress.empty():
                yield progress.get_nowait()
            res = await task
        finally:
            for pending in (task, notice):
                if not pending.done():
                    pending.cancel()
                    with suppress(asyncio.CancelledError):
                        await pending

        await _cursor(pool, run_id, sha, "done", "error" if res.status == "error" else "done", document_id=res.parse_id or resume_id)
        if res.status == "skipped":
            any_ok = True
            if existing:
                processed_ids.append(existing["id"])
            yield {"step": "skip", "message": f"{filename}: already ingested", "filename": filename}
        elif res.status == "error":
            failed += 1
            where = (
                "after durable save — parse retained + recoverable"
                if res.parse_id
                else "before durable save — nothing persisted"
            )
            yield {
                "step": "doc_error",
                "message": f"{filename}: {res.error} ({where})",
                "filename": filename,
            }
        else:
            any_ok = True
            processed_ids.append(res.parse_id)
            await _ensure_document_connector(pool, system, state["doc_type"])
            st = res.parsed.stats() if res.parsed else {}
            yield {
                "step": "extracted",
                "message": (
                    f"{filename}: ready for document questions; "
                    + ("asset extraction follows as a separate run; " if extract_assets else "asset extraction not requested; ")
                    + f"{st.get('pages', 0)} page(s) / {st.get('chunks', 0)} passage(s); "
                    f"{st.get('ocr_pages', 0)} OCR page(s); {st.get('unreadable_pages', 0)} unreadable page(s)"
                ),
                "filename": filename,
                "records": state["records"],
                "doc_type": state["doc_type"],
            }

    if extract_assets and processed_ids:
        from .document_jobs import queue_asset_extraction
        queued = [await queue_asset_extraction(pool, document_id, run_id) for document_id in dict.fromkeys(processed_ids)]
        yield {"step": "assets_queued", "runs": queued,
               "message": f"Asset extraction queued as {len(queued)} separate background run(s); questions do not wait for it"}

    yield {"step": "error" if failed else "done", "message": f"Document ingestion finished; {failed} file(s) failed"}


def disk_free_bytes() -> int:
    import shutil
    from pathlib import Path
    return shutil.disk_usage(Path(__file__).resolve().parents[2]).free


def disk_low() -> str | None:
    """A refusal reason when free disk space is below UPLOAD_MIN_FREE_DISK_MB, else None."""
    from app.config import get_settings
    floor = getattr(get_settings(), "upload_min_free_disk_mb", 1024)
    free = disk_free_bytes()
    if free < floor * 1024**2:
        return f"Free disk space is {free // 1024**2} MB, below the {floor} MB upload floor; free space, then upload again"
    return None


async def storage_status(conn: Any) -> dict[str, Any]:
    """Sizes for /api/health, including the page render cache (D-08)."""
    from .cache import page_cache_bytes
    row = await conn.fetchrow("""select pg_database_size(current_database()) as database_bytes,
        coalesce((select sum(size) from document_originals),0)::bigint as originals_bytes""")
    low = disk_low()
    return {"ok": low is None, "database_bytes": row["database_bytes"], "originals_bytes": row["originals_bytes"],
            "page_cache_bytes": page_cache_bytes(), "disk_free_bytes": disk_free_bytes(), **({"warning": low} if low else {})}


async def migrate_originals(conn: Any) -> dict[str, int]:
    """Move original bytes from parse JSON to document_originals (D-12). Back up the database first.

    Each row is copied, its SHA-256 verified against the parse, and only then removed from the JSON, in one
    transaction per document. A hash mismatch keeps the JSON copy and is counted. Rerunning is safe."""
    import base64
    ids = [r["id"] for r in await conn.fetch(
        "select id from document_parses where parsed->'raw' ?| array['original_pdf_b64','original_image_b64'] order by id")]
    moved = mismatched = 0
    for document_id in ids:
        async with conn.transaction():
            row = await conn.fetchrow("""select sha256, coalesce(parsed->'raw'->>'original_image_b64',parsed->'raw'->>'original_pdf_b64') as encoded
                from document_parses where id=$1 for update""", document_id)
            data = base64.b64decode(row["encoded"], validate=True)
            if sha256_of(data) != row["sha256"]:
                mismatched += 1
                continue
            await conn.execute("""insert into document_originals(document_id,sha256,mime,size,bytes) values($1,$2,$3,$4,$5)
                on conflict(document_id) do nothing""", document_id, row["sha256"], _mime_of(data), len(data), data, timeout=120)
            if await conn.fetchval("select sha256 from document_originals where document_id=$1 and sha256=encode(sha256(bytes),'hex')", document_id) != row["sha256"]:
                mismatched += 1
                continue
            # An uploaded image keeps its own bytes; its converted PDF view is derived and no reader uses it.
            await conn.execute("update document_parses set parsed=parsed #- '{raw,original_pdf_b64}' #- '{raw,original_image_b64}' where id=$1",
                               document_id, timeout=120)
            moved += 1
    return {"moved": moved, "hash_mismatch": mismatched}


async def run_asset_extraction(row, emit) -> str:
    """asset_extraction runs (WP-17): one document's installed-asset mentions, then graph publication.

    Opt-in and separate from the upload. Every eligible passage is read, paced by the shared limiter;
    a provider wait makes the run `waiting`. Readings are stored per passage hash, so a resumed run
    skips finished passages, and a pause takes effect between passages."""
    import math
    from app.db import get_pool
    from app.services import pipeline
    from .chat_budget import chat_budget
    from .doc_extract import eligible_chunks
    from .document_jobs import UNKNOWN_WAIT_LIMIT
    pool, document_id = get_pool(), json.loads(row["request"])["document_id"]
    store = PgDocumentStore(pool)
    async with pool.acquire() as conn:
        system = await conn.fetchval("select system from document_parses where id=$1 and status='processed'", document_id)
    parsed = await store.load_parse(document_id) if system else None
    if parsed is None:
        await emit({"step": "error", "message": "Document not found or not processed; asset extraction needs a processed document"})
        return "error"
    notices, total = [], len(eligible_chunks(parsed))
    def notify(step, message, **data):
        notices.append({"step": step, "message": message, **data})
    async def progress(done, of):
        while notices:
            await emit(notices.pop(0))
        await emit({"step": "assets", "message": f"{parsed.filename}: asset extraction read {done} of {of} passages",
                    "done": done, "total": of}, pausable=done < of)
    seconds = UNKNOWN_WAIT_LIMIT.total_seconds()
    await emit({"step": "start", "message": f"{parsed.filename}: extracting installed assets from {total} passage(s)"})
    try:
        # Graph publication keeps the CHAT_* caps; the passage stage gets two calls per passage plus the document type.
        with chat_budget(row["id"], notify, persistent=True, max_wait=0, timeout=seconds):
            try:
                with chat_budget(row["id"], notify, persistent=True, max_wait=0, max_calls=2 * total + 1,
                                 max_tokens=math.inf, timeout=seconds, item=f"assets:{parsed.sha256}"):
                    async with stage(None, 'ingest', 'asset_extraction', parsed.filename):
                        records, doc_type = await _extract_and_cache(pool, parsed, progress)
                        stored = await _store_source_records(pool, system, records)
            except BaseException:
                parsed.raw.setdefault("asset_extraction", {})["status"] = "interrupted"
                raise
            finally:
                async with pool.acquire() as conn:
                    await conn.execute("update document_parses set parsed=$2::jsonb where id=$1", document_id, stored_json(parsed), timeout=60)
            await _set_parse_doc_type(pool, document_id, doc_type)
            await _ensure_document_connector(pool, system, doc_type)
            await emit({"step": "extracted", "message": f"{parsed.filename}: {len(records)} asset mention(s), {stored} new; resolving the graph"})
            async for event in pipeline.ingest_records({}):
                if event.get("step") == "error":
                    await emit({"step": "error", "message": "Asset mentions saved; graph projection failed. Retry the run."})
                    return "error"
                if event.get("step") != "start":
                    await emit(event)
    finally:
        while notices:
            await emit(notices.pop(0))
    return "done"
