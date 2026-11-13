"""Shared NVIDIA NIM rate budget.

Chat, embeddings and reranking share a configured process-local token bucket. This is
not a verified account/model quota and does not coordinate separate processes.

- Embeddings call ``get_rate_limiter().acquire(blocking=True)`` before each API
  request (from a worker thread, so blocking is fine).
- The chat model (ChatNVIDIA) is constructed with ``rate_limiter=`` set to this
  same instance, so both share one bucket.
- The reranker acquires this limiter for every SDK request batch.

Refill is steady at ``nvidia_max_rpm / 60`` tokens/second with a small burst
allowance. Lower or changing provider limits can still produce HTTP 429.
"""

from __future__ import annotations

from functools import lru_cache

from langchain_core.rate_limiters import InMemoryRateLimiter

from app.config import chat_chain, get_settings


@lru_cache
def get_rate_limiter() -> InMemoryRateLimiter:
    settings = get_settings()
    requests_per_second = settings.nvidia_max_rpm / 60.0
    return InMemoryRateLimiter(
        requests_per_second=requests_per_second,
        # Wake often enough to feel responsive without busy-waiting.
        check_every_n_seconds=0.1,
        # Bound bursts within the configured local budget.
        max_bucket_size=float(settings.nvidia_burst),
    )


def gemini_requests_per_minute(settings, model: str) -> float:
    """Fast-role-only models use the fast pace; any answer-role listing applies the stricter pace."""
    fast = any(name == model for _, name in chat_chain(settings, "fast"))
    answer = any(name == model for _, name in chat_chain(settings, "answer"))
    if not fast:
        return settings.gemini_max_rpm
    if answer:
        return min(settings.gemini_max_rpm, settings.gemini_fast_max_rpm)
    return settings.gemini_fast_max_rpm


@lru_cache
def get_gemini_rate_limiter(model: str) -> InMemoryRateLimiter:
    """Share a bucket for the same model across stages, independent of NVIDIA."""
    return InMemoryRateLimiter(
        requests_per_second=gemini_requests_per_minute(get_settings(), model) / 60.0,
        check_every_n_seconds=0.1,
        max_bucket_size=1,
    )
