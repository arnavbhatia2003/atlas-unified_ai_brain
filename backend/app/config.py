"""Application settings from process environment or backend/.env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
VISUAL_MODELS = "nvidia/nemotron-3.5-super-vl-120b-a12b,gemini-4-hydrogen,gemini-3.5-flash-lite,gemini-3.6-flash"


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


    # CORS: the frontend origin(s) allowed to call this API. In production set
    # FRONTEND_ORIGIN to your deployed frontend URL (e.g. the Vercel domain);
    # FRONTEND_ORIGINS may hold extra comma-separated origins.
    frontend_origin: str = Field(
        default="http://localhost:5173", alias="FRONTEND_ORIGIN"
    )
    # 127.0.0.1 and localhost are different browser origins; both open the local dev server.
    frontend_origins: str = Field(default="http://127.0.0.1:5173", alias="FRONTEND_ORIGINS")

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
        default="nvidia/nemotron-3.5-embed-1b", alias="EMBEDDING_MODEL"
    )
    embedding_dim: int = Field(default=2048, ge=2048, le=2048, alias="EMBEDDING_DIM")

    # Local process budget for chat and embeddings, not a verified provider quota.
    # NVIDIA's account/model limits can be lower and can change with shared load.
    nvidia_max_rpm: int = Field(default=35, ge=1, alias="NVIDIA_MAX_RPM")
    # Max burst allowed before the steady per-second refill throttles callers.
    nvidia_burst: int = Field(default=5, ge=1, alias="NVIDIA_BURST")
    # Optional local rolling 24-hour call allowance across all NVIDIA models; 0 disables it.
    nvidia_max_rpd: int = Field(default=0, ge=0, alias="NVIDIA_MAX_RPD")

    gemini_api_key: SecretStr = Field(default=SecretStr(""), alias="GEMINI_API_KEY")
    gemini_max_rpm: float = Field(default=4, gt=0, alias="GEMINI_MAX_RPM")
    gemini_fast_max_rpm: float = Field(default=12, gt=0, alias="GEMINI_FAST_MAX_RPM")
    gemini_max_rpd: int = Field(default=20, ge=1, alias="GEMINI_MAX_RPD")
    gemini_fast_max_rpd: int = Field(default=500, ge=1, alias="GEMINI_FAST_MAX_RPD")
    gemini_max_estimated_tpm: int = Field(default=200000, ge=1, alias="GEMINI_MAX_ESTIMATED_TPM")
    chat_max_model_calls: int = Field(default=24, ge=1, le=64, alias="CHAT_MAX_MODEL_CALLS")
    chat_max_estimated_tokens: int = Field(default=400000, ge=1, alias="CHAT_MAX_ESTIMATED_TOKENS")
    chat_timeout_seconds: int = Field(default=360, ge=1, le=900, alias="CHAT_TIMEOUT_SECONDS")
    # Hosted (gateway) mode only: chat, RCA and compliance turns per client.
    chat_max_turns_per_minute: int = Field(default=10, ge=1, alias="CHAT_MAX_TURNS_PER_MINUTE")
    chat_max_turns_per_day: int = Field(default=300, ge=1, alias="CHAT_MAX_TURNS_PER_DAY")
    # Background runs: answer-lane concurrency (the ingest lane runs one at a time) and queued runs per lane.
    chat_max_concurrent_runs: int = Field(default=2, ge=1, le=8, alias="CHAT_MAX_CONCURRENT_RUNS")
    runs_max_queued: int = Field(default=20, ge=1, alias="RUNS_MAX_QUEUED")
    # An upload with no progress event for this long becomes a waiting run that resumes at its last completed step.
    upload_stall_seconds: int = Field(default=600, ge=1, alias="UPLOAD_STALL_SECONDS")
    # Uploads are refused, and health warns, below this much free disk space.
    upload_min_free_disk_mb: int = Field(default=1024, ge=0, alias="UPLOAD_MIN_FREE_DISK_MB")
    # Draft deadline: two 30 s Super VL attempts plus backoff (63 s) and room for the final member, whose slowest
    # measured response (a Hydrogen HTTP 503) took 71.7 s (evaluation-results/remaining-fixes-20261125/latency-01.json).
    chat_generation_timeout_seconds: int = Field(default=150, ge=1, le=360, alias="CHAT_GENERATION_TIMEOUT_SECONDS")
    chat_thinking_level: Literal["minimal", "low", "medium", "high"] | None = Field(default=None, alias="CHAT_THINKING_LEVEL")
    chat_fast_thinking_level: Literal["minimal", "low", "medium", "high"] | None = Field(default=None, alias="CHAT_FAST_THINKING_LEVEL")

    # Ordered provider:model chains. The answer role writes grounded answers; the fast
    # role routes and checks evidence. Later members run only after an availability failure.
    # Ultra is last and text only (user decision, 26 Nov 2026; evaluation-results/stack-selection-20261126/ultra-thinking-on.json).
    chat_model_chain: str = Field(
        default="nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b,google_genai:gemini-4-hydrogen,nvidia:nvidia/nemotron-3-ultra-550b-a55b",
        alias="CHAT_MODEL_CHAIN")
    chat_fast_model_chain: str = Field(
        default="nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b,google_genai:gemini-3.5-flash-lite",
        alias="CHAT_FAST_MODEL_CHAIN")
    # NVIDIA members sent with enable_thinking=true; other nvidia/nemotron-3* members send false. Answer role only.
    chat_nvidia_thinking_models: str = Field(default="nvidia/nemotron-3-ultra-550b-a55b", alias="CHAT_NVIDIA_THINKING_MODELS")
    # An answer run waits in place this long for model capacity, with a countdown, before it becomes a waiting run.
    chat_max_wait_seconds: int = Field(default=120, ge=0, le=600, alias="CHAT_MAX_WAIT_SECONDS")
    # Models with a validated original-page (PDF/image) input route; others are skipped for visual evidence.
    # Super VL: diagram-direction probe passed 14 Nov 2026, evaluation-results/workflow-20261114-fixes/vision-probe/super-vl-01.json.
    # gemini-4-hydrogen: same probe through the app's Gemini file block passed 25 Nov 2026 (PUMP-13),
    # evaluation-results/remaining-fixes-20261125/vision-probe/hydrogen-png-02.json; its PDF-page variant got HTTP 503, unmeasured.
    # gemini-3.5-flash-lite (7.4 s) and gemini-3.6-flash (59.4 s): same probe passed 28 Nov 2026,
    # evaluation-results/wp06-provider-lifecycle-20261128/visual-gemini-01.json. Ultra is text only and never listed.
    chat_visual_models: str = Field(default=VISUAL_MODELS, alias="CHAT_VISUAL_MODELS")
    # Time to a response (first chunk when streaming) before a non-final chain member is abandoned.
    # 30 s: none of 478 successful Super VL ledger replies took longer (max 27.3 s); 68 took over 15 s.
    chat_fallback_timeout_seconds: float = Field(default=30, gt=0, le=120, alias="CHAT_FALLBACK_TIMEOUT_SECONDS")

    # Compliance (WP-20): an obligation due within this many days is "due soon". The model summary is off by default;
    # when on, it cites status rows and its claims are checked like chat claims.
    compliance_due_soon_days: int = Field(default=14, ge=0, alias="COMPLIANCE_DUE_SOON_DAYS")
    compliance_model_summary: bool = Field(default=False, alias="COMPLIANCE_MODEL_SUMMARY")

    # Hosted page readers (D-05, WP-09): scanned, table, figure and OCR-layer pages go to two-pass Parse, then OCR v2.
    document_extraction_enabled: bool = Field(default=True, alias="DOCUMENT_EXTRACTION_ENABLED")
    # Gemini handwriting transcription of scanned pages (Hydrogen, then Flash-Lite). Google's free tier may use inputs
    # (5A rule 6), so enable it only for public or synthetic documents unless the user approves others.
    document_transcription_enabled: bool = Field(default=False, alias="DOCUMENT_TRANSCRIPTION_ENABLED")
    # Passage units (D-06): page-bounded windows, or the structure-aware candidate measured in WP-10.
    chunking_version: Literal["page-window-1", "structure-2"] = Field(default="page-window-1", alias="CHUNKING_VERSION")

    # D-08 exact-key caches (WP-14). Off in unit tests; a request with fresh=true bypasses every read for its run.
    cache_enabled: bool = Field(default=True, alias="CACHE_ENABLED")
    page_cache_max_mb: int = Field(default=1024, ge=1, alias="PAGE_CACHE_MAX_MB")

    # Test-only provider (D-16): fake: chain members run only with this switch in local access mode.
    allow_fake_models: bool = Field(default=False, alias="ATLAS_ALLOW_FAKE_MODELS")

    @model_validator(mode="after")
    def validate_chains(self):
        for chain in (self.chat_model_chain, self.chat_fast_model_chain):
            members = parse_chain(chain)
            if not members or len(set(members)) != len(members):
                raise ValueError("Model chains need at least one unique provider:model member")
            if any(p == "fake" for p, _ in members) and not fake_models_allowed(self):
                raise ValueError("fake: models need ATLAS_ALLOW_FAKE_MODELS=true and ATLAS_ACCESS_MODE=local")
        if any(model in thinking_models(self) for _, model in parse_chain(self.chat_fast_model_chain)):
            raise ValueError("CHAT_NVIDIA_THINKING_MODELS are answer-role members; remove them from CHAT_FAST_MODEL_CHAIN")
        return self

    @property
    def chat_provider(self) -> str:
        return parse_chain(self.chat_model_chain)[0][0]

    @property
    def chat_model(self) -> str:
        return parse_chain(self.chat_model_chain)[0][1]

    @property
    def chat_fast_model(self) -> str:
        return parse_chain(self.chat_fast_model_chain)[0][1]

    chat_temperature: float = Field(default=0.2, alias="CHAT_TEMPERATURE")
    # conversational: one streamed cited Markdown reply (user decision, 29 Nov 2026); verified: claim JSON + per-claim checks.
    chat_answer_mode: Literal["conversational", "verified"] = Field(default="conversational", alias="CHAT_ANSWER_MODE")

    # Cross-encoder reranker (NVIDIA NIM) for the final precision pass in hybrid
    # retrieval. One call per query; reorders the fused candidate pool.
    rerank_model: str = Field(
        default="nvidia/nemotron-3.5-rerank-8b", alias="RERANK_MODEL"
    )


_PROVIDERS = ("nvidia", "google_genai", "fake")


def uses_fake_models(settings) -> bool:
    """Results then carry test_model: true; they are never real answers."""
    return any(p == "fake" for role in ("answer", "fast") for p, _ in chat_chain(settings, role))


def fake_models_allowed(settings) -> bool:
    return getattr(settings, "allow_fake_models", False) is True and getattr(settings, "access_mode", None) == "local"


def parse_chain(value: str) -> list[tuple[str, str]]:
    members = []
    for item in value.split(","):
        provider, _, model = item.strip().partition(":")
        if provider not in _PROVIDERS or not model.strip():
            raise ValueError("Model chain members must be nvidia:<model>, google_genai:<model> or the test-only fake:<name>")
        members.append((provider, model.strip()))
    return members


def chat_chain(settings, role: str) -> list[tuple[str, str]]:
    """Ordered (provider, model) members for the answer or fast role."""
    value = getattr(settings, "chat_model_chain" if role == "answer" else "chat_fast_model_chain", None)
    if value:
        return parse_chain(value)
    # Test doubles may still describe one single-provider model per role.
    return [(getattr(settings, "chat_provider", "nvidia"), settings.chat_model if role == "answer" else settings.chat_fast_model)]


def model_provider(settings, model: str) -> str:
    for role in ("answer", "fast"):
        for provider, name in chat_chain(settings, role):
            if name == model:
                return provider
    return getattr(settings, "chat_provider", "nvidia")


def has_fallback(settings, model: str) -> bool:
    """Whether a later chain member can take a call first planned for this model."""
    return any(name == model for role in ("answer", "fast") for _, name in chat_chain(settings, role)[:-1])


def visual_models(settings) -> set[str]:
    return {m.strip() for m in getattr(settings, "chat_visual_models", VISUAL_MODELS).split(",") if m.strip()}


def thinking_models(settings) -> set[str]:
    return {m.strip() for m in (getattr(settings, "chat_nvidia_thinking_models", "") or "").split(",") if m.strip()}


def gemini_daily_limit(settings, model: str) -> int:
    """Local rolling 24-hour cap per Google model; 0 when no role lists it."""
    limits = [limit for role, limit in (("answer", settings.gemini_max_rpd), ("fast", settings.gemini_fast_max_rpd))
              if any(name == model for _, name in chat_chain(settings, role))]
    return min(limits, default=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
