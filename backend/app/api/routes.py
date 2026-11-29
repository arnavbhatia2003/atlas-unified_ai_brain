"""Unified Assets Brain HTTP API (Layer 5, minus the chat/AI surface).

Sync endpoints for discovery/resolution/queries; an SSE endpoint for ingestion
that streams real per-step status (ui-ux "wait UX" requirement).
"""

from __future__ import annotations

import json
import asyncio
import time
from collections import defaultdict, deque
from typing import Any
from typing import Annotated, Literal

from asyncpg import UndefinedTableError
from fastapi import APIRouter, File, Header, Path, Query, Request, UploadFile, HTTPException
from fastapi.responses import StreamingResponse, Response
from datetime import date
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app.db import get_pool
from app.engine.graph.model import asset_node, rule_node
from app.engine.graph.store import GraphStore
from app.engine.resolution import SourceRecord
from app.services import connectors, pipeline
from app.services.document_ingest import (
    _clean_system_name,
)
from app.services.document_jobs import JobBusy, JobUnavailable, RunQueueFull, registry as job_registry
from app.services.figure_hints import FIGURE_NUMBER, find_figure_pages
from app.workflows.retrieval import (
    asset_okf,
    get_workflow_run,
    list_workflow_runs,
)


async def _sse(gen) -> Any:
    """Format a dict-event async generator as an SSE byte stream."""
    async for event in gen:
        yield pipeline.sse(event)

router = APIRouter(prefix="/api", tags=["unified-assets"])
_graph = GraphStore()

_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
_DOCUMENT_FILE_LIMIT = 50 * 1024 * 1024
_DOCUMENT_BATCH_LIMIT = 100 * 1024 * 1024
_DOCUMENT_COUNT_LIMIT = 8


async def _require_current_graph(conn):
    from app.services.persistence import graph_is_current, GRAPH_PENDING_MESSAGE
    if not await graph_is_current(conn):
        raise HTTPException(503, GRAPH_PENDING_MESSAGE)


class DiscoverRequest(BaseModel):
    records: list[dict[str, Any]] = Field(default_factory=list)


class ResolveRequest(BaseModel):
    records: list[SourceRecord] = Field(default_factory=list)


class IngestRequest(BaseModel):
    systems: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


class ChatTurn(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    role: Literal["user", "assistant"]
    content: str = Field(max_length=2000)


_DocumentID = Annotated[int, Field(gt=0, le=2**63 - 1)]
_UUID = r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'


class VisualPageSelection(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    document_id: _DocumentID
    page: int = Field(gt=0, le=1000)


class ChatSettings(BaseModel):
    """User-tunable chat settings; model, retrieval and budget settings stay server-side."""
    model_config = ConfigDict(extra='forbid', strict=True)
    temperature: float = Field(default=0.3, ge=0.0, le=1.0)
    max_tokens: int = Field(default=1500, ge=256, le=4096)
    thinking: bool = False
    detail: Literal['brief', 'balanced', 'detailed'] = 'balanced'
class ChatRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    message: str = Field(min_length=1, max_length=8000)
    document_id: _DocumentID | None = None
    document_ids: list[_DocumentID] | None = Field(default=None, min_length=1, max_length=8)
    visual_pages: list[VisualPageSelection] = Field(default_factory=list, max_length=4)
    intent: Literal["ask", "rca", "compliance", "asset_lookup", "overview"] | None = None
    # Ignored: history comes from the stored conversation turns. The UI stopped sending it in WP-05;
    # evaluate.py still sends case history, so remove the field when evaluation uses conversations.
    history: list[ChatTurn] = Field(default_factory=list, max_length=6)
    conversation_id: str | None = Field(default=None, pattern=_UUID)
    fresh: bool = False  # "Ask again": this turn reads no cached result (D-08).
    settings: ChatSettings | None = None

    @model_validator(mode='after')
    def validate_document_scope(self):
        if self.document_ids is not None:
            if self.document_id is not None or len(set(self.document_ids)) != len(self.document_ids):
                raise ValueError('Choose document_id or one list of distinct document_ids')
        allowed = self.document_ids or ([self.document_id] if self.document_id else [])
        pairs = [(page.document_id,page.page) for page in self.visual_pages]
        if len(set(pairs)) != len(pairs) or any(id not in allowed for id, _ in pairs):
            raise ValueError('Visual pages must be distinct pages of the selected manuals')
        return self


# Asset and rule hints: names, tags and IDs only.
_Hint = Annotated[str, Field(max_length=200, pattern=r"^[\w .,:;/#()&+'-]*$")]


class RCARequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    question: str = Field(default="", max_length=2000)
    asset: _Hint | None = None   # asset id / identifier / name


class ComplianceRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    question: str = Field(default="", max_length=2000)
    rule: _Hint | None = None
    asset: _Hint | None = None
    as_of: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$"), AfterValidator(lambda v: date.fromisoformat(v).isoformat())] | None = None


_turns: dict[str, deque[float]] = defaultdict(deque)


def _admit_turn(request: Request) -> None:
    """Hosted mode: per-client chat, RCA and compliance turn limits (process-local)."""
    from app.config import get_settings
    settings = get_settings()
    if settings.access_mode != "gateway":
        return
    # Caddy sets X-Forwarded-For to the connecting client; the gateway token proves the request came through Caddy.
    client = request.headers.get("x-forwarded-for", "").rsplit(",", 1)[-1].strip() or (request.client.host if request.client else "")
    now, turns = time.monotonic(), _turns[client]
    while turns and now - turns[0] >= 86400:
        turns.popleft()
    if len(turns) >= settings.chat_max_turns_per_day:
        raise HTTPException(429, f"Daily limit of {settings.chat_max_turns_per_day} questions reached. Try again tomorrow.", headers={"Retry-After": str(int(86400 - (now - turns[0])) + 1)})
    if sum(now - t < 60 for t in turns) >= settings.chat_max_turns_per_minute:
        raise HTTPException(429, f"Limit of {settings.chat_max_turns_per_minute} questions per minute reached. Wait a minute and retry.", headers={"Retry-After": "60"})
    turns.append(now)


class ReviewAction(BaseModel):
    action: str  # merge | separate | dismiss


class ConnectorCreate(BaseModel):
    name: str
    description: str = ""
    kind: Literal["manual", "api"] = "manual"
    endpoint: str | None = None
    payload: Any = None


class SyncRequest(BaseModel):
    payload: Any = None  # optional inline records to store before syncing


# A repeated request with the same key returns the run it created (double-click or network retry).
_IdempotencyKey = Annotated[str | None, Header(alias='Idempotency-Key', min_length=1, max_length=200, pattern=r'^[\x21-\x7e]+$')]


@router.post("/discover")
async def discover(req: DiscoverRequest) -> dict[str, Any]:
    result = pipeline.run_discovery(req.records)
    return result.model_dump()


@router.post("/resolve")
async def resolve_endpoint(req: ResolveRequest) -> dict[str, Any]:
    result = pipeline.run_resolution(req.records)
    return result.model_dump()


@router.post("/ingest")
async def ingest(req: IngestRequest, idempotency_key: _IdempotencyKey = None) -> StreamingResponse:
    """Import records as a background records_import run, streaming its per-step status as SSE."""
    return await _run_stream('records_import', f"Import: {', '.join(req.systems)[:80]}", {'systems': req.systems}, idempotency_key)


async def _start_document_job(kind, label, items, **options):
    from app.services.document_ingest import disk_low
    if reason := disk_low():
        raise HTTPException(507, reason)
    try:
        return await job_registry.start(kind, label, items, **options)
    except RunQueueFull as exc:
        raise HTTPException(429, str(exc)) from None
    except JobUnavailable as exc:
        raise HTTPException(503, str(exc)) from None



class IngestPathRequest(BaseModel):
    path: str  # a server-side PDF file OR a folder of PDFs (local dev only)
    extract_assets: bool = False


@router.post("/documents/ingest")
async def documents_ingest(files: list[UploadFile] = File(...), extract_assets: bool = Query(False),
                           idempotency_key: _IdempotencyKey = None) -> dict[str, Any]:
    """Upload one or more PDFs. Reads the files within the request, then starts a
    BACKGROUND job (parse -> durable save -> extract -> resolve). Returns a job id
    immediately; the job keeps running even if the browser navigates away. Tail
    status via GET /documents/jobs/{id}/stream."""
    items: list[tuple[str, str, bytes]] = []
    if not 1 <= len(files) <= _DOCUMENT_COUNT_LIMIT:
        raise HTTPException(400, "Upload between one and eight PDF/PNG/JPEG documents")
    total = 0
    for f in files:
        data = await f.read(_DOCUMENT_FILE_LIMIT + 1)  # must read while the request is open
        name = (f.filename or "document.pdf").replace("\\", "/").split("/")[-1]
        total += len(data)
        if len(data) > _DOCUMENT_FILE_LIMIT or total > _DOCUMENT_BATCH_LIMIT:
            raise HTTPException(413, "Limit: 50 MB per document, 100 MB per upload")
        pdf = name.lower().endswith('.pdf') and b'%PDF-' in data[:1024]
        image = name.lower().endswith(('.png','.jpg','.jpeg')) and (data.startswith(b'\x89PNG\r\n\x1a\n') or data.startswith(b'\xff\xd8\xff'))
        if not pdf and not image:
            raise HTTPException(415, "Only PDF, PNG and JPEG files are accepted")
        items.append((_clean_system_name(name), name, data))
    label = (
        items[0][1] if len(items) == 1 else f"{len(items)} documents"
    ) if items else "documents"
    return await _start_document_job("document_ingest", label, items, extract_assets=extract_assets, idempotency_key=idempotency_key)


def _read_path_items(path: str) -> tuple[list[tuple[str, str, bytes]], str | None]:
    """Read PDFs from a server-side file/folder into (system, name, bytes) items.
    Returns (items, error). Local-dev convenience (reads the server filesystem)."""
    import os
    from pathlib import Path

    if not os.path.exists(path):
        return [], f"Path not found: {path}"
    if os.path.isdir(path):
        pdfs = sorted(
            os.path.join(path, n) for n in os.listdir(path) if n.lower().endswith(".pdf")
        )
    else:
        pdfs = [path]
    if not pdfs:
        return [], "No PDF files found"
    items: list[tuple[str, str, bytes]] = []
    if len(pdfs) > _DOCUMENT_COUNT_LIMIT:
        return [], "Ingest at most eight PDFs at a time"
    total = 0
    for fp in pdfs:
        if not Path(fp).resolve().is_relative_to(Path(__file__).resolve().parents[3]):
            return [], "PDF paths must stay inside the project folder"
        if not fp.lower().endswith(".pdf") or os.path.getsize(fp) > _DOCUMENT_FILE_LIMIT:
            return [], "Only PDFs up to 50 MB are accepted"
        name = os.path.basename(fp)
        try:
            with open(fp, "rb") as fh:
                data = fh.read(_DOCUMENT_FILE_LIMIT + 1)
                total += len(data)
                if len(data) > _DOCUMENT_FILE_LIMIT or total > _DOCUMENT_BATCH_LIMIT or b"%PDF-" not in data[:1024]:
                    return [], "Invalid PDF or upload size limit exceeded"
                items.append((_clean_system_name(name), name, data))
        except OSError:
            return [], f"Cannot read PDF: {name}"
    return items, None


@router.post("/documents/ingest-path")
async def documents_ingest_path(req: IngestPathRequest, idempotency_key: _IdempotencyKey = None) -> dict[str, Any]:
    """Ingest PDFs from a server-side path (file or folder) as a BACKGROUND job.
    Returns a job id; tail via GET /documents/jobs/{id}/stream. Local-dev only."""
    from app.config import get_settings
    if get_settings().access_mode != "local":
        raise HTTPException(403, "Server-path ingestion is disabled on hosted servers; upload the file")
    from pathlib import Path
    candidate = Path(req.path).resolve()
    root = Path(__file__).resolve().parents[3]
    if not candidate.is_relative_to(root):
        raise HTTPException(403, "Server paths must stay inside the project folder; use PDF upload for other files")
    items, err = _read_path_items(str(candidate))
    if err:
        return {"error": err}
    import os

    label = os.path.basename(req.path.rstrip("/\\")) or req.path
    return {**await _start_document_job("document_ingest", f"{label} ({len(items)} PDF)", items, extract_assets=req.extract_assets, idempotency_key=idempotency_key), "count": len(items)}


@router.get("/documents/jobs")
async def documents_jobs() -> dict[str, Any]:
    """List ingestion jobs (so the UI can reconnect to one still running)."""
    return {"jobs": await job_registry.list(lane="ingest"), "running": await job_registry.running() is not None}


@router.get("/documents/jobs/{job_id}/stream")
async def documents_job_stream(job_id: str) -> StreamingResponse:
    """Tail a background ingestion job's status (SSE). Reconnect-safe: replays the
    full buffer then follows the live tail. Disconnecting does NOT stop the job."""
    job = await job_registry.get(job_id)
    if job is None:

        async def _missing():
            yield {"step": "error", "message": "Job not found (it may have expired)"}

        return StreamingResponse(_sse(_missing()), media_type="text/event-stream", headers=_SSE_HEADERS)

    return StreamingResponse(
        _sse(job_registry.stream(job_id)),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


@router.post("/documents/jobs/{job_id}/cancel")
async def documents_job_cancel(job_id: str) -> dict[str, Any]:
    ok = await job_registry.cancel(job_id)
    return {"ok": ok}


@router.post("/documents/jobs/{job_id}/retry")
async def documents_job_retry(job_id: str, idempotency_key: _IdempotencyKey = None) -> dict[str, Any]:
    try:
        job = await job_registry.retry(job_id, idempotency_key)
    except JobBusy as exc:
        raise HTTPException(409, str(exc)) from None
    except RunQueueFull as exc:
        raise HTTPException(429, str(exc)) from None
    except JobUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    if job is None:
        raise HTTPException(404, "Ingestion job not found")
    return job


# Run control API. The /documents/jobs endpoints above are aliases until the UI switches (WP-05).
@router.get("/runs")
async def runs_list(lane: Literal["ingest", "answer"] | None = None,
                    status: Literal["queued", "running", "waiting", "paused", "done", "error", "cancelled"] | None = None,
                    kind: str | None = Query(default=None, max_length=40, pattern=r"^[a-z_]+$")) -> dict[str, Any]:
    return {"runs": await job_registry.list(lane=lane, status=status, kind=kind)}


@router.get("/runs/{run_id}")
async def runs_get(run_id: str) -> dict[str, Any]:
    found = await job_registry.list(run_id=run_id)
    if not found:
        raise HTTPException(404, "Run not found")
    return found[0]


@router.get("/runs/{run_id}/stream")
async def runs_stream(run_id: str, after: int = Query(default=0, ge=0, le=2**63 - 1),
                      last_event_id: Annotated[str | None, Header(alias="Last-Event-ID", pattern=r"^\d{1,18}$")] = None) -> StreamingResponse:
    """Replay events after Last-Event-ID (or `after`), then follow the run. Each event carries its event ID."""
    if await job_registry.get(run_id) is None:
        raise HTTPException(404, "Run not found")
    async def frames():
        async for event_id, event in job_registry.events(run_id, int(last_event_id) if last_event_id else after):
            yield (f"id: {event_id}\n" if event_id else "") + pipeline.sse(event)
    return StreamingResponse(frames(), media_type="text/event-stream", headers=_SSE_HEADERS)


@router.post("/runs/{run_id}/cancel")
async def runs_cancel(run_id: str) -> dict[str, Any]:
    return {"ok": await job_registry.cancel(run_id)}


@router.post("/runs/{run_id}/pause")
async def runs_pause(run_id: str) -> dict[str, Any]:
    return {"ok": await job_registry.pause(run_id)}


@router.post("/runs/{run_id}/resume")
async def runs_resume(run_id: str) -> dict[str, Any]:
    return {"ok": await job_registry.resume(run_id)}


@router.post("/runs/{run_id}/retry")
async def runs_retry(run_id: str, idempotency_key: _IdempotencyKey = None) -> dict[str, Any]:
    return await documents_job_retry(run_id, idempotency_key)


@router.get("/documents")
async def list_documents() -> list[dict[str, Any]]:
    """List durably-stored document parses (chain-of-custody records)."""
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "select id, system, filename, sha256, doc_type, parser, page_count, title, "
            "status, error, parsed_at, processed_at, parsed->'raw'->'unreadable_pages' as unreadable_pages, "
            "parsed->'raw'->'parse_warnings' as parse_warnings, parsed->'raw'->'text_quality_pages' as text_quality_pages, "
            "jsonb_array_length(coalesce(parsed->'chunks','[]'::jsonb)) as passages, "
            "parsed->'raw'->'asset_extraction' as extraction, parsed->'raw'->>'semantic_index' as semantic_index, "
            "(select count(*) from document_chunks c where c.document_id=document_parses.id) as indexed_passages, "
            "(select count(*) from document_chunks c where c.document_id=document_parses.id and c.embedding is not null) as embedded_passages "
            "from document_parses order by parsed_at desc, id desc"
        )
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "id": r["id"],
                "system": r["system"],
                "filename": r["filename"],
                "sha256": r["sha256"],
                "doc_type": r["doc_type"],
                "parser": r["parser"],
                "page_count": r["page_count"],
                "title": r["title"],
                "status": r["status"],
                "passages": r["passages"],
                "parse_warnings": json.loads(r["parse_warnings"]) if isinstance(r["parse_warnings"], str) else r["parse_warnings"] or [],
                "text_quality_pages": json.loads(r["text_quality_pages"]) if isinstance(r["text_quality_pages"], str) else r["text_quality_pages"] or [],
                "extraction": json.loads(r["extraction"]) if isinstance(r["extraction"], str) else r["extraction"],
                "semantic_index": r['semantic_index'] or 'not indexed',
                # Keyword search covers every indexed passage; semantic search covers the embedded ones.
                "indexed_passages": r['indexed_passages'],
                "embedded_passages": r['embedded_passages'],
                "unreadable_pages": json.loads(r["unreadable_pages"]) if isinstance(r["unreadable_pages"], str) else r["unreadable_pages"] or [],
                "error": r["error"],
                "parsed_at": r["parsed_at"].isoformat() if r["parsed_at"] else None,
                "processed_at": r["processed_at"].isoformat() if r["processed_at"] else None,
            }
        )
    return out


@router.get('/documents/figure-pages')
async def document_figure_pages(
    figure: str = Query(pattern=rf'^{FIGURE_NUMBER}$', max_length=14),
    document_id: list[_DocumentID] = Query(min_length=1, max_length=_DOCUMENT_COUNT_LIMIT),
) -> dict[str, Any]:
    """Return possible locations in selected originals, with no extracted answer text."""
    try:
        async with get_pool().acquire() as conn:
            pages = await find_figure_pages(conn, document_id, figure)
    except UndefinedTableError:
        raise HTTPException(503, 'Figure index unavailable. Apply the database schema upgrade or open the original to choose a page.') from None
    return {'pages': pages[:20], 'truncated': len(pages) > 20}


@router.get("/documents/{document_id}/file")
async def document_file(document_id: int, sha256: str | None = Query(default=None, pattern=r'^[a-f0-9]{64}$')) -> Response:
    from app.services.documents import sha256_of
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""select p.sha256,o.mime,o.bytes as original
            from document_parses p left join document_originals o on o.document_id=p.id where p.id=$1""", document_id)
    if row and sha256 is not None and sha256 != row['sha256']:
        raise HTTPException(409, 'The cited source revision changed; refresh the evidence before opening this page')
    data = row['original'] if row else None
    if not data:
        raise HTTPException(404, "Original file unavailable; re-upload the document")
    if sha256_of(data) != row['sha256']:
        raise HTTPException(409, 'Saved original failed its integrity check; re-upload the document')
    mime = row['mime'] if row['mime'] in ('image/png','image/jpeg') else 'application/pdf'
    return Response(data, media_type=mime, headers={"Content-Disposition": "inline"})


class ReprocessRequest(BaseModel):
    extract_assets: bool = False


@router.post("/documents/{document_id}/reprocess")
async def reprocess_document(document_id: int, req: ReprocessRequest, idempotency_key: _IdempotencyKey = None) -> dict[str, Any]:
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("""select p.system,p.filename,o.bytes as original
            from document_parses p left join document_originals o on o.document_id=p.id where p.id=$1""", document_id)
    if row is None or not row["original"]:
        raise HTTPException(404, "Original PDF unavailable; re-upload to reprocess")
    items = [(row["system"], row["filename"], bytes(row["original"]))]
    return await _start_document_job("document_reprocess", row["filename"], items, extract_assets=req.extract_assets, force=True, idempotency_key=idempotency_key)
@router.post("/documents/{document_id}/extract-assets")
async def extract_document_assets(document_id: int, idempotency_key: _IdempotencyKey = None) -> dict[str, Any]:
    """Start an opt-in asset extraction run for one processed document (WP-17); the upload never does this work."""
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("select filename,status from document_parses where id=$1", document_id)
    if row is None:
        raise HTTPException(404, "Document not found")
    if row["status"] != "processed":
        raise HTTPException(409, "Finish processing the document before extracting assets")
    return await _start_document_job("asset_extraction", f"Assets: {row['filename']}", [], request={"document_id": document_id},
                                     idempotency_key=idempotency_key)


@router.get("/assets")
async def list_assets() -> list[dict[str, Any]]:
    pool = get_pool()
    async with pool.acquire() as conn:
        await _require_current_graph(conn)
        assets = await conn.fetch(
            "select unified_id, asset_name, needs_review, review_reason "
            "from unified_assets order by unified_id"
        )
        idents = await conn.fetch(
            "select unified_id, concept, value, is_primary from asset_identifiers"
        )
    by_asset: dict[str, list[dict[str, Any]]] = {}
    for r in idents:
        by_asset.setdefault(r["unified_id"], []).append(
            {"concept": r["concept"], "value": r["value"], "is_primary": r["is_primary"]}
        )
    return [
        {
            "unified_id": a["unified_id"],
            "asset_name": a["asset_name"],
            "needs_review": a["needs_review"],
            "review_reason": a["review_reason"],
            "identifiers": by_asset.get(a["unified_id"], []),
        }
        for a in assets
    ]


@router.get("/review")
async def review_queue() -> list[dict[str, Any]]:
    """Open review items, each enriched with the CANDIDATE records under review
    (system, text, identifiers, and which asset they resolved to) so a human can
    see exactly what is being compared — not just a bare confidence number."""
    pool = get_pool()
    out: list[dict[str, Any]] = []
    async with pool.acquire() as conn:
        await _require_current_graph(conn)
        rows = await conn.fetch(
            "select id, kind, payload, reason, status from review_queue "
            "where status = 'open' order by id"
        )
        for r in rows:
            payload = r["payload"]
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except json.JSONDecodeError:
                    payload = {}
            records = payload.get("records", []) if isinstance(payload, dict) else []
            candidates: list[dict[str, Any]] = []
            if records:
                crows = await conn.fetch(
                    """
                    select sr.system, sr.record_id, sr.semantic_text, sr.raw_json,
                           asr.unified_id, ua.asset_name
                    from source_records sr
                    left join asset_source_records asr on asr.source_record_id = sr.id
                    left join unified_assets ua on ua.unified_id = asr.unified_id
                    where sr.record_id = any($1::text[])
                    """,
                    records,
                )
                for c in crows:
                    raw = c["raw_json"]
                    if isinstance(raw, str):
                        try:
                            raw = json.loads(raw)
                        except json.JSONDecodeError:
                            raw = {}
                    # surface identifier-ish fields (skip meta + free text)
                    idents = {
                        k: v
                        for k, v in (raw or {}).items()
                        if k not in ("record_id", "description", "asset_name")
                        and not k.startswith("_")
                        and v not in (None, "", [])
                    }
                    candidates.append(
                        {
                            "record_id": c["record_id"],
                            "system": c["system"],
                            "text": (c["semantic_text"] or "")[:240],
                            "unified_id": c["unified_id"],
                            "asset_name": c["asset_name"],
                            "fields": idents,
                        }
                    )
            out.append(
                {
                    "id": r["id"],
                    "kind": r["kind"],
                    "payload": payload,
                    "reason": r["reason"],
                    "status": r["status"],
                    "candidates": candidates,
                }
            )
    return out


@router.post("/review/{item_id}/resolve")
async def resolve_review(item_id: int, req: ReviewAction) -> dict[str, Any]:
    """Act on a review item.

    dismiss  -> just close it.
    merge    -> record a durable 'merge' decision for its records and re-resolve.
    separate -> record a durable 'separate' decision and re-resolve.
    Decisions live in manual_decisions and are re-applied on every sync.
    """
    pool = get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await _require_current_graph(conn)
        row = await conn.fetchrow(
            "select payload from review_queue where id=$1 and status='open'", item_id
        )
        if row is None:
            return {"ok": False, "error": "not found or already resolved"}

        if req.action == "dismiss":
            await conn.execute(
                "update review_queue set status='dismissed' where id=$1", item_id
            )
            return {"ok": True, "status": "dismissed"}

        if req.action not in ("merge", "separate"):
            return {"ok": False, "error": "invalid action"}

        payload = row["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        records = payload.get("records", []) if isinstance(payload, dict) else []
        if len(records) < 2:
            raise HTTPException(400, "This review item has fewer than two source records")
        await conn.execute("update graph_publication set source_sha256='' where id=1")
        for i in range(len(records)):
            for j in range(i + 1, len(records)):
                a, b = sorted((records[i], records[j]))
                await conn.execute("delete from manual_decisions where record_a=$1 and record_b=$2 and kind<>$3", a, b, req.action)
                await conn.execute(
                    "insert into manual_decisions (kind, record_a, record_b) "
                    "values ($1,$2,$3) on conflict do nothing",
                    req.action, a, b,
                )
        await conn.execute(
            "update review_queue set status='resolved' where id=$1", item_id
        )

    # Re-resolve the corpus so the decision takes effect immediately.
    async for event in pipeline.ingest_records({}):
        if event.get("step") == "error":
            raise HTTPException(503, "Decision saved; graph publication failed. Sync sources to retry.")
    return {"ok": True, "status": "resolved", "action": req.action}


@router.get("/graph/rca")
async def rca(asset: str = Query(..., description="unified asset id, e.g. ua-0001")) -> dict[str, Any]:
    pool = get_pool()
    async with pool.acquire() as conn:
        await _require_current_graph(conn)
        rows = await _graph.rca(conn, asset_node(asset))
    return {"asset": asset, "chain": rows}


@router.get("/graph/compliance")
async def compliance(rule: str = Query(..., description="rule id, e.g. RULE-LUBE-001")) -> dict[str, Any]:
    pool = get_pool()
    async with pool.acquire() as conn:
        await _require_current_graph(conn)
        at_risk = await _graph.compliance_at_risk(conn, rule_node(rule))
    return {"rule": rule, "at_risk_assets": at_risk}


@router.get("/overview")
async def overview() -> dict[str, Any]:
    """Dashboard counts + recent evidence for the Home screen."""
    pool = get_pool()
    async with pool.acquire() as conn:
        review_open = await conn.fetchval(
            "select count(*) from review_queue where status = 'open'"
        )
        assets = await conn.fetchval("select count(*) from unified_assets")
        needs_review = await conn.fetchval(
            "select count(*) from unified_assets where needs_review"
        )
        records = await conn.fetchval("select count(*) from source_records")
        edges_total = await conn.fetchval("select count(*) from edges")
        edges_op = await conn.fetchval(
            "select count(*) from edges where layer = 'operational'"
        )
        recent = await conn.fetch(
            """
            select sr.system, sr.record_id, sr.semantic_text, sr.ingest_ts,
                   asr.unified_id
            from source_records sr
            left join asset_source_records asr on asr.source_record_id = sr.id
            order by sr.ingest_ts desc, sr.id desc
            limit 6
            """
        )
    return {
        "review_open": review_open or 0,
        "unified_assets": assets or 0,
        "assets_needing_review": needs_review or 0,
        "source_records": records or 0,
        "edges_total": edges_total or 0,
        "edges_operational": edges_op or 0,
        "recent_evidence": [
            {
                "citation": r["record_id"],
                "system": r["system"],
                "text": r["semantic_text"] or "",
                "unified_id": r["unified_id"],
                "ingested_at": r["ingest_ts"].isoformat() if r["ingest_ts"] else None,
            }
            for r in recent
        ],
    }


def _node_type(node_id: str) -> tuple[str, str]:
    """Map a prefixed node id to (type, display label)."""
    prefix, _, rest = node_id.partition(":")
    mapping = {
        "asset": "asset",
        "sr": "record",
        "fm": "failure",
        "cf": "cause",
        "rule": "rule",
        "wo": "work_order",
        "sensor": "signal",
    }
    if prefix in mapping:
        return mapping[prefix], rest or node_id
    # identifier concepts (serial_number:..., mac_address:..., uuid:...)
    if prefix:
        return "identifier", rest or node_id
    return "concept", node_id


@router.get("/graph")
async def graph(
    asset: str | None = Query(default=None, description="scope to an asset's neighborhood"),
    limit: int = Query(default=500, le=2000),
) -> dict[str, Any]:
    """Return nodes + links for the knowledge-graph visualization."""
    pool = get_pool()
    async with pool.acquire() as conn:
        await _require_current_graph(conn)
        if asset:
            rows = await _graph.traverse(conn, asset_node(asset), None, max_depth=4)
            links_raw = [
                (r["source_id"], r["relation_type"], r["target_id"], r.get("layer", "physical"))
                for r in rows
            ]
        else:
            edge_rows = await conn.fetch(
                "select source_id, relation_type, target_id, layer from edges limit $1",
                limit,
            )
            links_raw = [
                (r["source_id"], r["relation_type"], r["target_id"], r["layer"])
                for r in edge_rows
            ]
        # asset display names
        names = {
            r["unified_id"]: r["asset_name"]
            for r in await conn.fetch("select unified_id, asset_name from unified_assets")
        }

    node_ids: set[str] = set()
    links: list[dict[str, Any]] = []
    for src, rel, tgt, layer in links_raw:
        node_ids.add(src)
        node_ids.add(tgt)
        links.append({"source": src, "target": tgt, "relation": rel, "layer": layer})

    nodes: list[dict[str, Any]] = []
    for nid in sorted(node_ids):
        ntype, label = _node_type(nid)
        if ntype == "asset":
            label = names.get(label, label)
        nodes.append({"id": nid, "type": ntype, "label": label})

    # Derived asset-to-asset relations so the graph shows how the canonical
    # assets we resolved relate to EACH OTHER, not just asset->record spokes:
    #   RELATED_TO  — grounded, exact: the two assets share an identifier value.
    #   SIMILAR_TO  — grounded in descriptive text (labeled, not a hard link).
    if not asset:
        pair_seen: set[frozenset[str]] = set()
        async with pool.acquire() as conn:
            shared = await conn.fetch(
                """
                select distinct a.unified_id as a_id, b.unified_id as b_id,
                       a.concept, a.value
                from asset_identifiers a
                join asset_identifiers b
                  on a.concept = b.concept
                 and lower(a.value) = lower(b.value)
                 and a.unified_id < b.unified_id
                """
            )
            try:
                similar = await conn.fetch(
                    """
                    select a_id, b_id, sim from (
                      select asr1.unified_id as a_id, asr2.unified_id as b_id,
                             max(1 - (sr1.embedding <=> sr2.embedding)) as sim
                      from asset_source_records asr1
                      join source_records sr1
                        on sr1.id = asr1.source_record_id and sr1.embedding is not null
                      join asset_source_records asr2 on asr2.unified_id > asr1.unified_id
                      join source_records sr2
                        on sr2.id = asr2.source_record_id and sr2.embedding is not null
                      group by asr1.unified_id, asr2.unified_id
                    ) p
                    where sim >= 0.72
                    order by sim desc
                    limit 60
                    """
                )
            except Exception:
                similar = []
        for r in shared:
            an, bn = asset_node(r["a_id"]), asset_node(r["b_id"])
            if an in node_ids and bn in node_ids:
                pair_seen.add(frozenset((an, bn)))
                links.append(
                    {
                        "source": an,
                        "target": bn,
                        "relation": "RELATED_TO",
                        "layer": "physical",
                        "metadata": {"via": f"{r['concept']} = {r['value']}"},
                    }
                )
        for r in similar:
            an, bn = asset_node(r["a_id"]), asset_node(r["b_id"])
            if an in node_ids and bn in node_ids and frozenset((an, bn)) not in pair_seen:
                pair_seen.add(frozenset((an, bn)))
                links.append(
                    {
                        "source": an,
                        "target": bn,
                        "relation": "SIMILAR_TO",
                        "layer": "physical",
                        "metadata": {"similarity": round(float(r["sim"]), 2)},
                    }
                )

    return {
        "nodes": nodes,
        "links": links,
        "stats": {"records": len(nodes), "relationships": len(links)},
    }


@router.get("/asset/{unified_id}")
async def asset_detail(unified_id: str) -> dict[str, Any]:
    """OKF-shaped concept document for one canonical asset (frontmatter + body).

    Front matter = canonical name/type + aliases with their source provenance;
    body = consolidated per-source knowledge; plus asset-to-asset relations and
    citations. Powers the node inspector. 404 if the asset is unknown.
    """
    pool = get_pool()
    async with pool.acquire() as conn:
        await _require_current_graph(conn)
        doc = await asset_okf(conn, unified_id)
    if doc is None:
        return {"error": "not_found", "unified_id": unified_id}
    return doc


# --- workflow run history --------------------------------------------------
@router.get("/history")
async def history(
    kind: str | None = Query(default=None, description="rca | compliance"),
    limit: int = Query(default=50, le=200),
) -> list[dict[str, Any]]:
    pool = get_pool()
    async with pool.acquire() as conn:
        return await list_workflow_runs(conn, kind, limit)


@router.get("/history/{run_id}")
async def history_run(run_id: int) -> dict[str, Any]:
    pool = get_pool()
    async with pool.acquire() as conn:
        run = await get_workflow_run(conn, run_id)
    return run or {"error": "not_found", "id": run_id}


@router.get("/metrics/summary")
async def metrics_summary(hours: int = Query(default=24, ge=1, le=720)) -> dict[str, Any]:
    """Per-stage latency, status and error-class counts, provider errors, usage per run kind and cache hit rate."""
    from app.services.telemetry import metrics_summary as summary
    async with get_pool().acquire() as conn:
        return await summary(conn, hours)


@router.get("/runs/{run_id}/stages")
async def run_stages(run_id: str) -> dict[str, Any]:
    """One run's stage timeline and its first failed stage."""
    from app.services.telemetry import run_timeline
    async with get_pool().acquire() as conn:
        return await run_timeline(conn, run_id)


# --- AI workflows (background runs, streamed) -------------------------------
async def _run_stream(kind, label, request, idempotency_key, conversation=None):
    """Create a run and tail its events; a disconnect stops only the tail, never the run."""
    try:
        run = await job_registry.start(kind, label, [], request=request, conversation=conversation, idempotency_key=idempotency_key)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except RunQueueFull as exc:
        raise HTTPException(429, str(exc)) from None
    except JobUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    async def frames():
        async for event_id, event in job_registry.events(run['job_id']):
            if event['step'] != '_end':  # The stream ending is the end marker on this endpoint.
                yield (f"id: {event_id}\n" if event_id else "") + pipeline.sse(event)
    headers = {**_SSE_HEADERS, 'X-Atlas-Run-Id': run['job_id'], **({'X-Atlas-Conversation-Id': run['conversation_id']} if run.get('conversation_id') else {})}
    return StreamingResponse(frames(), media_type="text/event-stream", headers=headers)


@router.post("/chat")
async def chat(req: ChatRequest, request: Request, idempotency_key: _IdempotencyKey = None) -> StreamingResponse:
    """Chatbot: one chat_turn run per message, streaming its status + answer. History is server-side."""
    _admit_turn(request)
    # req.history is accepted but ignored; the server reads stored turns.
    body = {'message': req.message, 'intent': req.intent, 'document_id': req.document_id, 'document_ids': req.document_ids,
            'visual_pages': [page.model_dump() for page in req.visual_pages], 'fresh': req.fresh,
            'settings': req.settings.model_dump() if req.settings else None}
    scope = {'document_id': req.document_id, 'document_ids': req.document_ids}
    return await _run_stream('chat_turn', req.message[:80], body, idempotency_key, {'id': req.conversation_id, 'scope': scope})


@router.post("/rca")
async def rca_workflow(req: RCARequest, request: Request, idempotency_key: _IdempotencyKey = None) -> StreamingResponse:
    """Root-cause analysis as a background run, streaming per-stage status (SSE)."""
    _admit_turn(request)
    return await _run_stream('rca', f"RCA: {req.asset or req.question[:60]}", req.model_dump(), idempotency_key)


@router.post("/compliance")
async def compliance_workflow(req: ComplianceRequest, request: Request, idempotency_key: _IdempotencyKey = None) -> StreamingResponse:
    """Compliance posture + at-risk propagation as a background run, streaming per-stage status (SSE)."""
    _admit_turn(request)
    return await _run_stream('compliance', f"Compliance: {req.rule or req.asset or req.question[:60]}", req.model_dump(), idempotency_key)


@router.get("/conversations")
async def conversations_list(archived: bool = False) -> dict[str, Any]:
    async with get_pool().acquire() as conn:
        rows = await conn.fetch("""select id::text,title,scope,created_at,updated_at,archived from conversations
            where archived=$1 order by updated_at desc limit 100""", archived)
    return {'conversations': [{**dict(r), 'scope': json.loads(r['scope']) if r['scope'] else None} for r in rows]}


@router.get("/conversations/{conversation_id}")
async def conversation_get(conversation_id: Annotated[str, Path(pattern=_UUID)]) -> dict[str, Any]:
    """Turns in order, each with its run's status."""
    async with get_pool().acquire() as conn:
        found = await conn.fetchrow("select id::text,title,scope,created_at,updated_at,archived from conversations where id=$1::uuid", conversation_id)
        if found is None:
            raise HTTPException(404, "Conversation not found")
        turns = await conn.fetch("""select t.id,t.role,t.content,t.run_id,t.result,t.created_at,r.status as run_status
            from conversation_turns t left join runs r on r.id=t.run_id where t.conversation_id=$1::uuid order by t.id""", conversation_id)
        # Retries are linked runs without a new user turn; parent_id lets a client follow a turn to its latest run.
        runs = await conn.fetch("select id,status,parent_id from runs where conversation_id=$1 order by started_at", conversation_id)
    return {**dict(found), 'scope': json.loads(found['scope']) if found['scope'] else None,
            'turns': [{**dict(t), 'result': json.loads(t['result']) if t['result'] else None} for t in turns],
            'runs': [dict(r) for r in runs]}


@router.post("/conversations/{conversation_id}/archive")
async def conversation_archive(conversation_id: Annotated[str, Path(pattern=_UUID)]) -> dict[str, Any]:
    async with get_pool().acquire() as conn:
        found = await conn.fetchval("update conversations set archived=true,updated_at=now() where id=$1::uuid returning id", conversation_id)
    if found is None:
        raise HTTPException(404, "Conversation not found")
    return {'ok': True}


# --- connectors (named data sources, incremental + accumulative sync) -------
@router.get("/connectors")
async def get_connectors() -> list[dict[str, Any]]:
    return await connectors.list_connectors()


@router.post("/connectors")
async def add_connector(req: ConnectorCreate) -> dict[str, Any]:
    return await connectors.create_connector(
        req.name, req.description, req.kind, req.endpoint, req.payload
    )


@router.post("/connectors/import")
async def import_connector_records(file: UploadFile = File(...)) -> dict[str, Any]:
    """Parse for review. Records are saved only when the user creates a connector."""
    from app.services.record_import import MAX_BYTES, parse_record_file
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Structured files must be at most 5 MB")
    try:
        records = await asyncio.to_thread(parse_record_file, file.filename or "", data)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"records": records}


@router.post("/connectors/{connector_id}/sync")
async def sync_connector(connector_id: int, req: SyncRequest, idempotency_key: _IdempotencyKey = None) -> StreamingResponse:
    """Fetch the source's records and re-resolve the corpus as a background connector_sync run (streamed SSE)."""
    async with get_pool().acquire() as conn:
        source = await conn.fetchrow("select name,kind from connectors where id=$1", connector_id)
    if source is None:
        raise HTTPException(404, "Connector not found")
    if source["kind"] == "document":
        raise HTTPException(409, "PDF sources are reprocessed from Documents, not synced as JSON")
    return await _run_stream('connector_sync', f"Sync: {source['name']}", {'connector_id': connector_id, 'payload': req.payload}, idempotency_key)


@router.delete("/connectors/{connector_id}")
async def remove_connector(connector_id: int) -> dict[str, Any]:
    """Delete a connector, drop its records, and re-resolve what remains."""
    try:
        async for event in connectors.delete_connector(connector_id):
            if event.get("step") == "error":
                raise HTTPException(503, "Source removal or graph publication failed. Refresh connectors and sync the remaining sources to retry.")
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"ok": True}


@router.delete("/documents/{document_id}")
async def remove_document(document_id: int) -> dict[str, Any]:
    """Hard-delete an uploaded document and its extracted records, then republish the graph."""
    async for event in connectors.delete_document(document_id):
        if event.get("step") == "error":
            if event.get("message") == "Document not found":
                raise HTTPException(404, "Document not found")
            raise HTTPException(503, "The document was removed but the graph was not republished. Sync a connector to retry.")
    return {"ok": True}
