"""Startup check of configured models against provider model lists; free GET requests, no inference.

Catalogue presence is not proof that inference works, and an absent list entry is a warning only.
Startup stops only when every member of one role is absent from a list that covers its route.
"""

import logging
import os

import httpx

from app.config import chat_chain, get_settings

logger = logging.getLogger("uvicorn.error")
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
    missing = [{"role": role, "provider": p, "model": m} for role, members in roles.items()
               for p, m in members if p in catalogues and m not in catalogues[p]]
    # The reranker is served from ai.api.nvidia.com/v1/retrieval, which /v1/models does not cover: warn, never block.
    blocked = [role for role, members in roles.items() if role != "rerank" and all(p in catalogues and m not in catalogues[p] for p, m in members)]
    last_result = {"ok": not missing and not unchecked, "checked": True, "missing": missing,
                   "unchecked": unchecked, "blocked_roles": blocked}
    for item in missing:
        logger.warning("Model preflight: %s (%s) for role %s is not in the provider model list", item["model"], item["provider"], item["role"])
    for provider, error in unchecked.items():
        logger.warning("Model preflight: %s model list unavailable (%s)", provider, error)
    if blocked:
        raise ModelRoleMissing(f"Every configured model is missing for role(s): {', '.join(blocked)}. Update the model settings before starting Atlas.")
    return last_result
