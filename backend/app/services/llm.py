"""Configured chat clients; NVIDIA embeddings/reranking remain independent.

NVIDIA chat and embeddings share a process-local budget. Google uses separate
per-model buckets. Actual account quotas can be lower. Google async calls own
one bounded server-error retry; wrappers must not multiply those attempts.

Model names come from Settings. Structured answers are validated before their
text is emitted; SSE also carries retrieval and processing progress.
"""

from __future__ import annotations

from functools import lru_cache
from copy import deepcopy
import asyncio
import inspect
import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_nvidia_ai_endpoints import ChatNVIDIA as _SDKChatNVIDIA, NVIDIARerank as _SDKReranker

from app.config import get_settings
from app.services.rate_limit import get_rate_limiter, get_gemini_rate_limiter
from app.services.chat_budget import admit_google_call, finish_google_call, nvidia_request, nvidia_request_in_thread


def provider_error_metadata(error: Exception) -> dict:
    """Export status and attempt count, never provider error text or headers."""
    status = None
    cause = error
    for _ in range(4):
        candidate = getattr(cause, 'code', None) or getattr(cause, 'status_code', None) or getattr(getattr(cause,'response',None),'status_code',None)
        if type(candidate) is int and 100 <= candidate <= 599:
            status = candidate
            break
        cause = cause.__cause__
        if cause is None:
            break
    return {'provider_status': status if type(status) is int else None,
            'transport_attempts': getattr(error, 'atlas_transport_attempts', None)}


def _retry_delay(error: Exception) -> float | None:
    if provider_error_metadata(error)['provider_status'] not in (500, 502, 503, 504):
        return None
    headers = getattr(getattr(error, 'response', None), 'headers', None) or {}
    retry_after = headers.get('Retry-After')
    delay = 2.0
    if retry_after is not None:
        try:
            delay = float(retry_after)
        except (ValueError, TypeError):
            try:
                date = parsedate_to_datetime(retry_after)
                if date.tzinfo is None:
                    return None
                delay = max(0, (date - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                return None
    if not 0 <= delay <= 30:
        return None
    return delay + random.uniform(0, 1)


def _detach_async_error_response(error):
    # langchain-core 1.7.3 reads error.response.json() synchronously; retain SDK status/details instead.
    if inspect.iscoroutinefunction(getattr(getattr(error, 'response', None), 'json', None)):
        error.response = None


class _GoogleChatModel(ChatGoogleGenerativeAI):
    """One async server-error retry; SDK retries stay off and partial streams stop."""

    async def _wait_to_retry(self, error, run_manager):
        delay = _retry_delay(error)
        if delay is None:
            return False
        if run_manager is not None:
            await run_manager.on_text(f"Google server error {provider_error_metadata(error)['provider_status']}; retry 2/2 after {delay:.1f}s plus rate-limit admission")
        await asyncio.sleep(delay)
        if self.rate_limiter is not None:
            await self.rate_limiter.aacquire(blocking=True)
        return True

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        kwargs['max_retries'] = 0
        for attempt in (1, 2):
            ledger_id = await admit_google_call(self.model, messages, kwargs, self.max_output_tokens)
            try:
                result = await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
                await finish_google_call(ledger_id, status='succeeded', usage=result.generations[0].message.usage_metadata)
                result.llm_output = {**(result.llm_output or {}), 'atlas_transport_attempts': attempt}
                return result
            except asyncio.CancelledError:
                await finish_google_call(ledger_id, status='cancelled')
                raise
            except Exception as error:
                error.atlas_transport_attempts = attempt
                await finish_google_call(ledger_id, status='failed', provider_status=provider_error_metadata(error)['provider_status'])
                if attempt == 2 or not await self._wait_to_retry(error, run_manager):
                    _detach_async_error_response(error)
                    raise

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        kwargs['max_retries'] = 0
        for attempt in (1, 2):
            ledger_id = await admit_google_call(self.model, messages, kwargs, self.max_output_tokens)
            delivered = False
            accumulated = None
            try:
                async for chunk in super()._astream(messages, stop=stop, run_manager=run_manager, **kwargs):
                    if not delivered:
                        chunk.generation_info = {**(chunk.generation_info or {}), 'atlas_transport_attempts': attempt}
                    delivered = True
                    accumulated = chunk.message if accumulated is None else accumulated + chunk.message
                    yield chunk
                await finish_google_call(ledger_id, status='succeeded', usage=getattr(accumulated, 'usage_metadata', None))
                return
            except asyncio.CancelledError:
                await finish_google_call(ledger_id, status='cancelled', usage=getattr(accumulated,'usage_metadata',None))
                raise
            except Exception as error:
                error.atlas_transport_attempts = attempt
                await finish_google_call(ledger_id, status='failed', provider_status=provider_error_metadata(error)['provider_status'])
                if delivered or attempt == 2 or not await self._wait_to_retry(error, run_manager):
                    _detach_async_error_response(error)
                    raise


class ChatNVIDIA(_SDKChatNVIDIA):
    """Keep SDK behavior while admitting each async application chat attempt."""

    async def _agenerate(self,messages,stop=None,run_manager=None,**kwargs):
        limit=max(self.max_tokens or 1024,kwargs.get('max_tokens') or 0,kwargs.get('max_completion_tokens') or 0)
        async with nvidia_request(self.model,messages,kwargs,limit,kind='chat') as record:
            result=await super()._agenerate(messages,stop=stop,run_manager=run_manager,**kwargs)
            record['usage']=result.generations[0].message.usage_metadata
            return result

    async def _astream(self,messages,stop=None,run_manager=None,**kwargs):
        limit=max(self.max_tokens or 1024,kwargs.get('max_tokens') or 0,kwargs.get('max_completion_tokens') or 0)
        async with nvidia_request(self.model,messages,kwargs,limit,kind='chat') as record:
            accumulated=None
            async for chunk in super()._astream(messages,stop=stop,run_manager=run_manager,**kwargs):
                accumulated=chunk.message if accumulated is None else accumulated+chunk.message
                yield chunk
            record['usage']=getattr(accumulated,'usage_metadata',None)


class NVIDIARerank(_SDKReranker):
    """Pace every SDK batch; keep the class name used by its model registry."""

    def _rank(self, documents, query):
        get_rate_limiter().acquire(blocking=True)
        with nvidia_request_in_thread(self.model,[],{'query':query,'documents':[(d.page_content,d.metadata) for d in documents]},kind='rerank'):
            return super()._rank(documents,query)

    async def _arank(self, documents, query):
        await get_rate_limiter().aacquire(blocking=True)
        async with nvidia_request(self.model,[],{'query':query,'documents':[(d.page_content,d.metadata) for d in documents]},kind='rerank'):
            return await super()._arank(documents,query)


def response_text(raw) -> str:
    """Read final text blocks; reasoning is never a fallback answer or record."""
    content = getattr(raw, "content", raw)
    if isinstance(content, list):
        return "".join(part if isinstance(part, str) else part.get("text", "")
                       for part in content if isinstance(part, str) or isinstance(part, dict) and part.get("type") == "text")
    return content if isinstance(content, str) else ""


def completion_exhausted(raw) -> bool:
    reason = str((getattr(raw, 'response_metadata', None) or {}).get('finish_reason', '')).rsplit('.', 1)[-1].lower()
    return reason in ('length', 'max_tokens')


def _build(model: str, temperature: float, max_tokens: int = 1024, *, thinking_level: str | None = None) -> BaseChatModel:
    settings = get_settings()
    if settings.chat_provider == "google_genai":
        if not settings.gemini_api_key.get_secret_value():
            raise ValueError("GEMINI_API_KEY is required for the Gemini Developer API")
        return _GoogleChatModel(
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
        model_kwargs={"chat_template_kwargs": {"enable_thinking": False}} if _thinking(model, None) == "disabled" else {},
    )


def _thinking(model: str, level: str | None) -> str:
    """Thinking setting sent by _build; provider_default means no explicit request parameter."""
    if get_settings().chat_provider == "google_genai":
        return level or "provider_default"
    return "disabled" if model.startswith("nvidia/nemotron-3") else "provider_default"


def answer_settings() -> dict:
    """Safe identity of the get_answer_model configuration for run lineage."""
    settings = get_settings()
    # _build sends no temperature to Gemini, so the SDK/provider default applies.
    temperature = "provider_default" if settings.chat_provider == "google_genai" else 0.0
    return {"provider": settings.chat_provider, "model": settings.chat_model, "temperature": temperature,
            "max_output_tokens": 4096, "thinking": _thinking(settings.chat_model, settings.chat_thinking_level)}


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
    """NIM reranker with one shared limiter admission per SDK request batch."""
    settings = get_settings()
    return NVIDIARerank(model=settings.rerank_model, top_n=top_n)


def resilient(runnable: Runnable) -> Runnable:
    """Keep provider-owned recovery; never replay a whole chain on every error.

    NVIDIA's installed adapter discards structured HTTP status when raising.
    Unknown errors must stop rather than retry credentials or account cooldowns.
    """
    return runnable
