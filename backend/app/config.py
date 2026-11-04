"""Application settings from process environment or backend/.env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    # Postgres connection string (Supabase, via Supavisor pooler on :5432).
    database_url: str = Field(alias="DATABASE_URL", repr=False)
    access_mode: Literal["local", "gateway"] = Field(default="local", alias="ATLAS_ACCESS_MODE")
    gateway_token: SecretStr = Field(default=SecretStr(""), alias="ATLAS_GATEWAY_TOKEN")

    @model_validator(mode="after")
    def validate_gateway(self):
        if self.access_mode == "gateway" and len(self.gateway_token.get_secret_value()) < 32:
            raise ValueError("Gateway mode requires an ATLAS_GATEWAY_TOKEN of at least 32 characters")
        return self

    # Supabase gateway (Kong) URL — kept for later feature use.
    supabase_url: str = Field(default="http://localhost:8000", alias="SUPABASE_URL")

    # CORS: the frontend origin(s) allowed to call this API. In production set
    # FRONTEND_ORIGIN to your deployed frontend URL (e.g. the Vercel domain);
    # FRONTEND_ORIGINS may hold extra comma-separated origins.
    frontend_origin: str = Field(
        default="http://localhost:5173", alias="FRONTEND_ORIGIN"
    )
    frontend_origins: str = Field(default="", alias="FRONTEND_ORIGINS")

    @property
    def allowed_origins(self) -> list[str]:
        out: list[str] = []
        for o in [self.frontend_origin, *self.frontend_origins.split(",")]:
            o = o.strip().rstrip("/")
            if o and o not in out:
                out.append(o)
        return out

    # Embeddings (NVIDIA NIM) for Phase-2 semantic matching.
    embeddings_enabled: bool = Field(default=True, alias="EMBEDDINGS_ENABLED")
    embedding_model: str = Field(
        default="nvidia/nemotron-3-embed-1b", alias="EMBEDDING_MODEL"
    )
    embedding_dim: int = Field(default=2048, ge=2048, le=2048, alias="EMBEDDING_DIM")

    # Local process budget for chat and embeddings, not a verified provider quota.
    # NVIDIA's account/model limits can be lower and can change with shared load.
    nvidia_max_rpm: int = Field(default=35, ge=1, alias="NVIDIA_MAX_RPM")
    # Max burst allowed before the steady per-second refill throttles callers.
    nvidia_burst: int = Field(default=5, ge=1, alias="NVIDIA_BURST")

    chat_provider: Literal["nvidia", "google_genai"] = Field(default="nvidia", alias="CHAT_PROVIDER")
    gemini_api_key: SecretStr = Field(default=SecretStr(""), alias="GEMINI_API_KEY")
    gemini_max_rpm: float = Field(default=4, gt=0, alias="GEMINI_MAX_RPM")
    gemini_fast_max_rpm: float = Field(default=12, gt=0, alias="GEMINI_FAST_MAX_RPM")
    gemini_max_rpd: int = Field(default=20, ge=1, alias="GEMINI_MAX_RPD")
    gemini_fast_max_rpd: int = Field(default=500, ge=1, alias="GEMINI_FAST_MAX_RPD")
    gemini_max_estimated_tpm: int = Field(default=200000, ge=1, alias="GEMINI_MAX_ESTIMATED_TPM")
    chat_max_model_calls: int = Field(default=24, ge=1, le=64, alias="CHAT_MAX_MODEL_CALLS")
    chat_max_estimated_tokens: int = Field(default=400000, ge=1, alias="CHAT_MAX_ESTIMATED_TOKENS")
    chat_timeout_seconds: int = Field(default=360, ge=1, le=900, alias="CHAT_TIMEOUT_SECONDS")
    chat_generation_timeout_seconds: int = Field(default=90, ge=1, le=360, alias="CHAT_GENERATION_TIMEOUT_SECONDS")
    chat_thinking_level: Literal["minimal", "low", "medium", "high"] | None = Field(default=None, alias="CHAT_THINKING_LEVEL")
    chat_fast_thinking_level: Literal["minimal", "low", "medium", "high"] | None = Field(default=None, alias="CHAT_FAST_THINKING_LEVEL")

    # Hosted chat model. Grounded JSON is streamed internally and validated
    # before delivery; latency depends on retrieval, rate limiting and the provider.
    chat_model: str = Field(
        default="nvidia/nemotron-3.5-super-vl-120b-a12b", alias="CHAT_MODEL"
    )
    # Optional lightweight model for high-frequency, low-stakes tasks (query
    # routing, quick classification) to conserve the shared rate budget.
    chat_fast_model: str = Field(
        default="nvidia/nemotron-3.5-super-vl-120b-a12b", alias="CHAT_FAST_MODEL"
    )
    chat_temperature: float = Field(default=0.2, alias="CHAT_TEMPERATURE")

    # Cross-encoder reranker (NVIDIA NIM) for the final precision pass in hybrid
    # retrieval. One call per query; reorders the fused candidate pool.
    rerank_model: str = Field(
        default="nvidia/llama-nemotron-rerank-vl-1b-v2", alias="RERANK_MODEL"
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
