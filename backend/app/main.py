"""FastAPI entrypoint, database lifecycle, parser warm-up and service health."""

from __future__ import annotations

import asyncio
import logging
import secrets
import hashlib
import json
from pathlib import Path
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from .config import ENV_FILE

# Use uvicorn's configured logger so startup status is visible in the server
# console (a bare custom logger has no handler under uvicorn).
logger = logging.getLogger("uvicorn.error")

# Load .env into os.environ so LangSmith tracing (LANGCHAIN_TRACING_V2, project,
# API key) and other env-based integrations are active in the server process.
# pydantic-settings reads .env for Settings, but does not populate os.environ.
load_dotenv(ENV_FILE)

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api.routes import router as api_router
from .config import get_settings
from .db import check_database, close_pool, get_pool, init_pool


async def _warm_embeddings() -> None:
    """Pre-warm the NVIDIA NIM embedding model so the first real ingest isn't
    cold. The hosted endpoint scales to zero when idle; a cold request can take
    10-20s while warm requests are sub-second. Fire-and-forget: never blocks
    startup and never fails it if the service is unavailable.
    """
    if not get_settings().embeddings_enabled:
        return
    try:
        from .services.embeddings import get_embedding_client

        client = get_embedding_client()
        result = await asyncio.to_thread(client.embed, ["warmup"])
        if result is not None:
            logger.info("Embedding model warmed (dim=%d)", len(result[0]))
        else:
            logger.warning("Embedding warm-up skipped: service unavailable")
    except Exception as exc:  # noqa: BLE001 - warm-up is best-effort
        logger.warning("Embedding warm-up failed: %s", exc)


async def _warm_docling() -> None:
    from .services.documents import docling_status, warm_docling_worker
    try:
        await warm_docling_worker()
        status = docling_status()
        logger.info("Docling OCR state: %s", status["state"])
    except Exception as exc:
        logger.warning("Docling OCR warm-up unavailable (%s)", type(exc).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create the Postgres pool on startup, tear it down on shutdown. If the DB
    # is unreachable, log the host + error clearly (a hung/blank startup is the
    # usual "stuck at Deploying" symptom) before failing — never leak the password.
    try:
        await init_pool()
    except Exception as exc:  # noqa: BLE001 - surface DB startup failures loudly
        from urllib.parse import urlsplit

        host = urlsplit(get_settings().database_url).hostname or "?"
        logger.error(
            "Database connection FAILED at startup (host=%s): %s. "
            "Check DATABASE_URL — for Supabase use the IPv4 'Session pooler' "
            "string (user postgres.<ref>), not the IPv6 'Direct connection'.",
            host,
            type(exc).__name__,
        )
        raise
    # Warm the embedding endpoint in the background (does not block readiness).
    from .services.document_index import initialize_document_index
    await initialize_document_index(get_pool())
    from .services.pipeline import initialize_source_revisions
    await initialize_source_revisions(get_pool())
    from .services.document_jobs import registry
    await registry.initialize(get_pool())
    warmup_task = asyncio.create_task(_warm_embeddings())
    docling_task = asyncio.create_task(_warm_docling())
    try:
        yield
    finally:
        warmup_task.cancel()
        docling_task.cancel()
        await registry.close()
        from .services.documents import close_docling_worker
        await close_docling_worker()
        await close_pool()


app = FastAPI(title="Atlas API", version="0.1.0", lifespan=lifespan)
_source_root = Path(__file__).resolve().parents[2]
_runtime_sources = {p.relative_to(_source_root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in sorted(Path(__file__).parent.rglob('*.py'))}
RUNTIME_SOURCE_SHA256 = hashlib.sha256(json.dumps(_runtime_sources, sort_keys=True).encode()).hexdigest()

settings = get_settings()


@app.middleware("http")
async def access_boundary(request: Request, call_next):
    if settings.access_mode == "gateway":
        supplied = request.headers.get("x-atlas-gateway-token", "")
        allowed = secrets.compare_digest(supplied.encode(), settings.gateway_token.get_secret_value().encode())
    else:
        allowed = request.client is not None and request.client.host in {"127.0.0.1", "::1"}
    if not allowed:
        return JSONResponse(status_code=403, content={"detail": "Use the authenticated Atlas gateway or the local loopback server"})
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD", "OPTIONS"} and origin and origin.rstrip("/") not in settings.allowed_origins:
        return JSONResponse(status_code=403, content={"detail": "This browser origin cannot change Atlas data or start model work"})
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


app.add_middleware(
    CORSMiddleware,
    # Browser origins are explicit, including any alternate local development port.
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# NOTE: this FastAPI build's include_router() fails to attach this prefixed
# router's routes (verified). The routes already carry their full "/api" paths,
# so attach them directly.
app.router.routes.extend(api_router.routes)


@app.get("/")
async def root() -> dict[str, str]:
    return {"service": "atlas-api", "status": "ok"}


@app.get("/api/health")
async def health() -> JSONResponse:
    """Report service health, including a live Postgres query.

    Returns 200 when the database is reachable, 503 otherwise. The response
    always names what was checked so the frontend can show real status rather
    than a generic spinner outcome.
    """
    from .services.documents import docling_status
    ocr = docling_status()
    from .services.document_jobs import registry
    try:
        db = await check_database()
        return JSONResponse(
            status_code=200 if registry.healthy else 503,
            content={
                "status": "healthy" if registry.healthy else "unhealthy",
                "checks": {
                    "api": {"ok": True, "source_sha256": RUNTIME_SOURCE_SHA256},
                    "database": {"ok": True, **db},
                    "docling": ocr,
                    "upload_worker": {"ok": registry.healthy},
                },
            },
        )
    except Exception as exc:  # noqa: BLE001 - surface the failure explicitly
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "checks": {
                    "api": {"ok": True, "source_sha256": RUNTIME_SOURCE_SHA256},
                    "database": {"ok": False, "error_type": type(exc).__name__},
                    "docling": ocr,
                },
            },
        )
