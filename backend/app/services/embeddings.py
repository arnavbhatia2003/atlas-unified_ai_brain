"""NVIDIA NIM embeddings for Phase-2 semantic matching.

Model: EMBEDDING_MODEL, default nvidia/nemotron-3.5-embed-1b (2048-dim, free hosted endpoint). Records are
embedded as passages (symmetric record-to-record comparison), and similarity is
cosine. If the embedding service is unavailable, resolution degrades gracefully
to exact-identifier (anchor) matching only.
"""

from __future__ import annotations

import logging
import math
import time
import warnings
from functools import lru_cache

from app.config import get_settings
from app.services.chat_budget import ChatBudgetExceeded, nvidia_request_in_thread
from app.engine.resolution.extractors import SimilarityFn
from app.engine.resolution.models import SourceRecord

logger = logging.getLogger(__name__)

# Benign: the installed client's static model catalog predates this (new) model,
# so it warns "type unknown". Inference works correctly; silence the noise.
warnings.filterwarnings(
    "ignore", message=r".*type is unknown and inference may fail.*"
)

# Trace embedding calls in LangSmith when tracing is enabled (no-op otherwise).
try:
    from langsmith import traceable
except Exception:  # pragma: no cover - langsmith optional at runtime
    def traceable(*_args, **_kwargs):  # type: ignore[no-redef]
        def _wrap(fn):
            return fn
        return _wrap


class EmbeddingRejected(ValueError):
    """The provider rejected a passage batch's content (HTTP 422); other batches may still succeed."""


class EmbeddingClient:
    """Lazy wrapper over NVIDIAEmbeddings with graceful failure."""

    def __init__(self, model: str) -> None:
        self.model = model
        self._embedder = None
        self._retry_at = 0.0

    @property
    def available(self) -> bool:
        return time.monotonic() >= self._retry_at

    @property
    def _fake(self) -> bool:
        return self.model.startswith("fake:")

    def _embedder_or_load(self):
        if self._embedder is None:
            if self._fake:
                # Test-only provider (D-16): deterministic vectors for offline rehearsals, never a real index.
                from app.config import fake_models_allowed
                from langchain_core.embeddings import DeterministicFakeEmbedding
                if not fake_models_allowed(get_settings()):
                    raise ValueError("fake: models need ATLAS_ALLOW_FAKE_MODELS=true and ATLAS_ACCESS_MODE=local")
                self._embedder = DeterministicFakeEmbedding(size=2048)
                return self._embedder
            from langchain_nvidia_ai_endpoints import NVIDIAEmbeddings

            self._embedder = NVIDIAEmbeddings(model=self.model)
        return self._embedder

    @traceable(run_type="embedding", name="nvidia-embed")
    def embed(self, texts: list[str]) -> list[list[float]] | None:
        """Embed passages. Returns vectors, or None if the service failed.

        Each SDK-sized batch consumes one shared NVIDIA limiter admission.
        """
        if not self.available or not texts:
            return None
        try:
            # This process-local pacing cannot establish the account's actual allowance.
            from app.services.rate_limit import get_rate_limiter

            embedder = self._embedder_or_load()
            batch_size = getattr(embedder, "max_batch_size", 50)
            vectors = []
            for start in range(0, len(texts), batch_size):
                batch=texts[start:start+batch_size]
                if self._fake:  # No provider, so no pacing or ledger row.
                    vectors.extend(embedder.embed_documents(batch))
                    continue
                get_rate_limiter().acquire(blocking=True)
                with nvidia_request_in_thread(self.model,[],{'passages':batch},kind='embedding'):
                    vectors.extend(_with_http_status(embedder, embedder.embed_documents, batch))
            return vectors
        except ChatBudgetExceeded:
            raise
        except Exception as error:
            from app.services.llm import provider_error_metadata
            if provider_error_metadata(error)['provider_status'] == 422:
                # Input-specific rejection (e.g. content screening), not an outage: no back-off.
                logger.warning("Embedding input rejected for %s (provider HTTP 422)", self.model)
                raise EmbeddingRejected('The embedding provider rejected this input (HTTP 422)') from None
            self._failed(error)
            return None

    @traceable(run_type="embedding", name="nvidia-embed-query")
    def embed_query(self, text: str) -> list[float] | None:
        """Embed a single query for retrieval (input_type=query, asymmetric).

        Used by the chatbot's grounded RAG path to search source_records. Returns
        the query vector, or None if the service is unavailable.
        """
        if not self.available or not text.strip():
            return None
        try:
            from app.services.rate_limit import get_rate_limiter

            if self._fake:
                return self._embedder_or_load().embed_query(text)
            get_rate_limiter().acquire(blocking=True)
            with nvidia_request_in_thread(self.model,[],{'query':text},kind='embedding'):
                embedder = self._embedder_or_load()
                return _with_http_status(embedder, embedder.embed_query, text)
        except ChatBudgetExceeded:
            raise
        except Exception as error:
            self._failed(error)
            return None

    def _failed(self, error: Exception) -> None:
        # Callers degrade to keyword/anchor matching; keep the cause visible without provider text.
        self._retry_at = time.monotonic() + 10
        from app.services.llm import provider_error_metadata
        logger.warning("Embedding request failed for %s (%s; provider HTTP %s)", self.model,
                       type(error).__name__, provider_error_metadata(error)['provider_status'] or 'unknown')


def _with_http_status(embedder, call, payload):
    """The sync SDK raises a bare Exception after an HTTP error; attach that response for status/Retry-After."""
    try:
        return call(payload)
    except Exception as error:
        response = getattr(getattr(embedder, '_client', None), 'last_response', None)
        status = getattr(response, 'status_code', None)
        if type(error) is Exception and getattr(error, 'response', None) is None and type(status) is int and 400 <= status <= 599:
            error.response = response
        raise


@lru_cache
def get_embedding_client() -> EmbeddingClient:
    return EmbeddingClient(get_settings().embedding_model)


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a or not all(math.isfinite(x) for x in [*a, *b]):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def build_similarity(vectors_by_id: dict[str, list[float]]) -> SimilarityFn:
    """A resolution SimilarityFn backed by precomputed embedding vectors."""

    def similarity(a: SourceRecord, b: SourceRecord) -> float:
        va = vectors_by_id.get(a.record_id)
        vb = vectors_by_id.get(b.record_id)
        if not va or not vb:
            return 0.0
        return max(0.0, cosine(va, vb))

    return similarity
