"""Startup and six-hourly check of configured models against provider model lists; free GET requests, no inference.
probe_roles is the explicit exception: one tiny real call per role.

Catalogue presence is not proof that inference works, and an absent list entry is a warning only.
Startup stops only when every member of one role is absent from a list that covers its route.
"""

import asyncio
import logging
import os
import time

import httpx

from app.config import chat_chain, get_settings

logger = logging.getLogger("uvicorn.error")
REFRESH_SECONDS = 6 * 3600
NVIDIA_MODELS_URL = "https://integrate.api.nvidia.com/v1/models"
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
last_result: dict = {"ok": False, "checked": False}


class ModelRoleMissing(RuntimeError):
    """Every configured member of a role is absent from its provider's model list."""


def configured_roles(settings) -> dict[str, list[tuple[str, str]]]:
    roles = {"answer": chat_chain(settings, "answer"), "fast": chat_chain(settings, "fast"),
             "rerank": [("nvidia", settings.rerank_model)]}
    if settings.embeddings_enabled:
        roles["embedding"] = [("nvidia", settings.embedding_model)]
    return roles


async def fetch_catalogue(client: httpx.AsyncClient, provider: str, settings) -> set[str]:
    if provider == "nvidia":
        key = os.environ.get("NVIDIA_API_KEY", "")
        response = await client.get(NVIDIA_MODELS_URL, headers={"Authorization": f"Bearer {key}"} if key else {})
        response.raise_for_status()
        return {m["id"] for m in response.json()["data"]}
    # shortcut: one 1000-model page; follow nextPageToken if Google's list outgrows it.
    response = await client.get(GEMINI_MODELS_URL, params={"pageSize": 1000},
                                headers={"x-goog-api-key": settings.gemini_api_key.get_secret_value()})
    response.raise_for_status()
    return {m["name"].removeprefix("models/") for m in response.json().get("models", [])}


async def check_models(settings=None) -> dict:
    """Compare every configured role member with its provider list; raise when a whole role is missing."""
    global last_result
    settings = settings or get_settings()
    roles = configured_roles(settings)
    catalogues, unchecked = {}, {}
    async with httpx.AsyncClient(timeout=10) as client:
        for provider in sorted({p for members in roles.values() for p, _ in members} - {"fake"}):
            try:
                catalogues[provider] = await fetch_catalogue(client, provider, settings)
            except Exception as exc:  # noqa: BLE001 - a list failure is a warning; never log provider text or keys
                status = getattr(getattr(exc, "response", None), "status_code", None)
                unchecked[provider] = type(exc).__name__ + (f" HTTP {status}" if status else "")
                if status in (401, 403):
                    from app.services.llm import reject_credential
                    reject_credential(provider, status)
    # The reranker is served from ai.api.nvidia.com/v1/retrieval, which /v1/models never lists, so its absence says
    # nothing; a real retirement shows at run time as HTTP 404/410 and retrieval falls back to RRF order.
    unlisted = [{"role": "rerank", "provider": p, "model": m} for p, m in roles.get("rerank", []) if p in catalogues and m not in catalogues[p]]
    missing = [{"role": role, "provider": p, "model": m} for role, members in roles.items() if role != "rerank"
               for p, m in members if p in catalogues and m not in catalogues[p]]
    blocked = [role for role, members in roles.items() if role != "rerank" and all(p in catalogues and m not in catalogues[p] for p, m in members)]
    last_result = {"ok": not missing and not unchecked, "checked": True, "missing": missing, "not_listed": unlisted,
                   "unchecked": unchecked, "blocked_roles": blocked}
    for item in missing:
        logger.warning("Model preflight: %s (%s) for role %s is not in the provider model list", item["model"], item["provider"], item["role"])
    for item in unlisted:
        logger.info("Model preflight: reranker %s is served outside the model list; it is checked when first used", item["model"])
    for provider, error in unchecked.items():
        logger.warning("Model preflight: %s model list unavailable (%s)", provider, error)
    if blocked:
        raise ModelRoleMissing(f"Every configured model is missing for role(s): {', '.join(blocked)}. Update the model settings before starting Atlas.")
    return last_result


def summary() -> dict:
    """The last list check plus what this process learned since: retired members and rejected credentials."""
    from app.services.llm import _retired, credential_rejected
    retired = [{"provider": p, "model": m, "status": s} for (p, m), s in _retired.items()]
    return {**last_result, "ok": last_result.get("ok", False) and not retired and not credential_rejected,
            "retired": retired, "credential_rejected": dict(credential_rejected)}


async def refresh_every(seconds: float = REFRESH_SECONDS):
    """Repeat the free list check while Atlas runs; a later failure is a health warning, never a shutdown."""
    while True:
        await asyncio.sleep(seconds)
        try:
            await check_models()
        except Exception as exc:  # noqa: BLE001 - ModelRoleMissing and list failures stay visible in health
            logger.warning("Model preflight refresh: %s", type(exc).__name__)


async def probe_roles(settings=None) -> list[dict]:
    """One tiny real call per role, only on explicit command (manage.py preflight --probe). It can spend quota."""
    from langchain_core.documents import Document
    from langchain_core.messages import HumanMessage
    from app.services.embeddings import get_embedding_client
    from app.services.llm import ModelChain, _LIMITS, get_reranker, provider_error_metadata
    settings = settings or get_settings()
    checks = {
        "answer": lambda: ModelChain("answer", 0.0, _LIMITS, None).ainvoke([HumanMessage(content="Reply with the word OK.")], bound_last=True),
        "fast": lambda: ModelChain("fast", 0.0, _LIMITS, None).ainvoke([HumanMessage(content="Reply with the word OK.")], bound_last=True),
        "rerank": lambda: get_reranker(1).acompress_documents(documents=[Document(page_content="Pump"), Document(page_content="Valve")], query="valve"),
    }
    if settings.embeddings_enabled:
        checks["embedding"] = lambda: asyncio.to_thread(get_embedding_client().embed_query, "valve")
    results = []
    for role, call in checks.items():
        started = time.perf_counter()
        try:
            out = await call()
            meta = getattr(out, "response_metadata", None) or {}
            ok = out is not None and out != []
            results.append({"role": role, "ok": ok, "model": meta.get("atlas_model"), "fallbacks": meta.get("atlas_fallbacks")})
        except Exception as exc:  # noqa: BLE001 - report class and status only, never provider text
            results.append({"role": role, "ok": False, "error_type": type(exc).__name__, "provider_status": provider_error_metadata(exc)["provider_status"]})
        results[-1]["seconds"] = round(time.perf_counter() - started, 3)
    return results
