"""Configured chat clients; NVIDIA embeddings/reranking remain independent.

NVIDIA chat and embeddings share a process-local budget. Google uses separate
per-model buckets. Actual account quotas can be lower. ``resilient()`` adds
bounded NVIDIA retries; it does not establish or guarantee quota.

Model names come from Settings. Structured answers are validated before their
text is emitted; SSE also carries retrieval and processing progress.
"""

from __future__ import annotations

from functools import lru_cache
from copy import deepcopy

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_nvidia_ai_endpoints import ChatNVIDIA, NVIDIARerank

from app.config import get_settings
from app.services.rate_limit import get_rate_limiter, get_gemini_rate_limiter


def response_text(raw) -> str:
    """Read final text blocks; reasoning is never a fallback answer or record."""
    content = getattr(raw, "content", raw)
    if isinstance(content, list):
        return "".join(part if isinstance(part, str) else part.get("text", "")
                       for part in content if isinstance(part, str) or isinstance(part, dict) and part.get("type") == "text")
    return content if isinstance(content, str) else ""


def _build(model: str, temperature: float, max_tokens: int = 1024, *, thinking_level: str | None = None) -> BaseChatModel:
    settings = get_settings()
    if settings.chat_provider == "google_genai":
        if not settings.gemini_api_key.get_secret_value():
            raise ValueError("GEMINI_API_KEY is required for the Gemini Developer API")
        return ChatGoogleGenerativeAI(
            model=model, api_key=settings.gemini_api_key, vertexai=False,
            max_output_tokens=max_tokens, thinking_level=thinking_level,
            include_thoughts=False, max_retries=0,
            rate_limiter=get_gemini_rate_limiter(model),
        )
    return ChatNVIDIA(
        model=model,
        temperature=temperature,
        max_completion_tokens=max_tokens,
        # This is a local budget, not a guarantee of NVIDIA's actual quota.
        rate_limiter=get_rate_limiter(),
        # Nemotron 3 uses a request parameter; the older textual prefix does not disable reasoning.
        model_kwargs={"chat_template_kwargs": {"enable_thinking": False}} if model.startswith("nvidia/nemotron-3") else {},
    )


@lru_cache
def get_chat_model() -> BaseChatModel:
    """Configured primary client; grounded chat uses a larger output budget."""
    settings = get_settings()
    return _build(settings.chat_model, settings.chat_temperature, thinking_level=settings.chat_thinking_level)


@lru_cache
def get_answer_model() -> BaseChatModel:
    """Final answers use the primary model; checks retain the fast model."""
    settings = get_settings()
    return _build(settings.chat_model, 0.0, max_tokens=4096, thinking_level=settings.chat_thinking_level)


@lru_cache
def get_fast_chat_model() -> BaseChatModel:
    """Configured low-temperature model for grounded JSON and intent routing."""
    settings = get_settings()
    return _build(settings.chat_fast_model, 0.0, max_tokens=4096, thinking_level=settings.chat_fast_thinking_level)


@lru_cache
def get_extract_model() -> BaseChatModel:
    """Bounded client for structured extraction."""
    settings = get_settings()
    limit = 4096 if settings.chat_provider == "google_genai" else 640
    return _build(settings.chat_fast_model, 0.0, max_tokens=limit, thinking_level=settings.chat_fast_thinking_level)


def json_response_format(name: str, schema: dict) -> dict:
    """Enforce JSON at the hosted endpoint, rather than only in prompt text."""
    return {"type": "json_schema", "json_schema": {"name": name, "schema": schema, "strict": True}}


def _gemini_schema(schema):
    """Reduce native grammar complexity; full application validation still applies."""
    if isinstance(schema, list):
        return [_gemini_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    result = {}
    for key, value in schema.items():
        if key == "maxItems":
            continue
        if key in ("properties", "$defs", "definitions", "patternProperties", "dependentSchemas"):
            result[key] = {name: _gemini_schema(child) for name, child in value.items()}
        elif key in ("items", "additionalProperties", "allOf", "anyOf", "oneOf", "prefixItems"):
            result[key] = _gemini_schema(value)
        else:
            result[key] = deepcopy(value)
    return result


def structured_output_kwargs(name: str, schema: dict) -> dict:
    if get_settings().chat_provider == "google_genai":
        return {"response_mime_type": "application/json", "response_json_schema": _gemini_schema(schema)}
    return {"response_format": json_response_format(name, schema)}


def get_reranker(top_n: int = 8) -> NVIDIARerank:
    """Cross-encoder reranker (NIM) for the precision pass in hybrid retrieval.
    One request scores the whole candidate pool against the query, so it's a
    single call regardless of pool size. Construction is network-free."""
    settings = get_settings()
    return NVIDIARerank(model=settings.rerank_model, top_n=top_n)


def resilient(runnable: Runnable, attempts: int = 4) -> Runnable:
    """Wrap a model/chain with bounded backoff retries for transient throttling.

    NIM can 429 even below the nominal rate cap when the shared endpoint is busy.
    The shared limiter minimizes this; ``resilient`` handles the residual case so
    a transient throttle degrades to a short wait rather than a failed request.
    Retries preserve streaming: the wrapped runnable is still ``.stream``-able.
    """
    if get_settings().chat_provider == "google_genai":
        return runnable
    return runnable.with_retry(
        stop_after_attempt=attempts,
        wait_exponential_jitter=True,
    )
