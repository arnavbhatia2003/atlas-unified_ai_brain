"""Configured chat clients; NVIDIA embeddings/reranking remain independent.

NVIDIA chat and embeddings share a process-local budget. Google uses separate
per-model buckets. Actual account quotas can be lower. A direct Google async call
owns one bounded server-error retry; inside a ModelChain the client's retry is
off and the chain gives each model at most one delayed retry after HTTP 503 or a
timeout, before the next member.

Model chains come from Settings. Structured answers are validated before their
text is emitted; SSE also carries retrieval and processing progress.
"""

from __future__ import annotations

from contextlib import aclosing
from contextvars import ContextVar
from functools import lru_cache
from copy import deepcopy
import asyncio
import inspect
import logging
import math
import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import aiohttp
import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_nvidia_ai_endpoints import ChatNVIDIA as _SDKChatNVIDIA, NVIDIARerank as _SDKReranker

from app.config import chat_chain, get_settings, model_provider, thinking_models, visual_models
from app.services.rate_limit import get_rate_limiter, get_gemini_rate_limiter
from app.services.chat_budget import (ModelUnavailable, admit_google_call, dispatch_timeout, fallback_pending, finish_google_call,
                                      notify as budget_notify, nvidia_request, nvidia_request_in_thread, operation_seconds_left,
                                      wait_for_capacity, waiting_enabled)

logger = logging.getLogger(__name__)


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


def retry_after_seconds(headers) -> float | None:
    """Parsed Retry-After delay in seconds (delta or HTTP date); None when absent or malformed."""
    value = (headers or {}).get('Retry-After')
    if not isinstance(value, str) or len(value) > 128:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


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
    # Keep the parsed Retry-After for the chain's transport retry before the response is dropped.
    error.atlas_retry_after = retry_after_seconds(getattr(getattr(error, 'response', None), 'headers', None))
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
        last = 1 if _single_attempt.get() else 2
        for attempt in range(1, last + 1):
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
                await finish_google_call(ledger_id, status='failed', provider_status=provider_error_metadata(error)['provider_status'],
                                         retry_after=retry_after_seconds(getattr(getattr(error, 'response', None), 'headers', None)))
                if attempt == last or not await self._wait_to_retry(error, run_manager):
                    _detach_async_error_response(error)
                    raise

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        kwargs['max_retries'] = 0
        last = 1 if _single_attempt.get() else 2
        for attempt in range(1, last + 1):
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
                await finish_google_call(ledger_id, status='failed', provider_status=provider_error_metadata(error)['provider_status'],
                                         retry_after=retry_after_seconds(getattr(getattr(error, 'response', None), 'headers', None)))
                if delivered or attempt == last or not await self._wait_to_retry(error, run_manager):
                    _detach_async_error_response(error)
                    raise


def _nvidia_status(client, error):
    """The SDK raises a bare Exception after an HTTP error; keep only that response's status."""
    if type(error) is Exception and provider_error_metadata(error)['provider_status'] is None:
        response = getattr(getattr(client, '_async_client', None), 'last_response', None)
        status = getattr(response, 'status', None)
        if type(status) is int and 400 <= status <= 599:
            error.status_code = status
            error.atlas_retry_after = retry_after_seconds(getattr(response, 'headers', None))


class ChatNVIDIA(_SDKChatNVIDIA):
    """Keep SDK behavior while admitting each async application chat attempt."""

    async def _agenerate(self,messages,stop=None,run_manager=None,**kwargs):
        limit=max(self.max_tokens or 1024,kwargs.get('max_tokens') or 0,kwargs.get('max_completion_tokens') or 0)
        async with nvidia_request(self.model,messages,kwargs,limit,kind='chat') as record:
            try:
                # Admission estimates the original blocks; only the dispatched copy carries image_url.
                result=await super()._agenerate(provider_messages('nvidia',messages),stop=stop,run_manager=run_manager,**kwargs)
            except Exception as error:
                _nvidia_status(self,error)
                raise
            record['usage']=result.generations[0].message.usage_metadata
            return result

    async def _astream(self,messages,stop=None,run_manager=None,**kwargs):
        limit=max(self.max_tokens or 1024,kwargs.get('max_tokens') or 0,kwargs.get('max_completion_tokens') or 0)
        async with nvidia_request(self.model,messages,kwargs,limit,kind='chat') as record:
            accumulated=None
            try:
                async for chunk in super()._astream(provider_messages('nvidia',messages),stop=stop,run_manager=run_manager,**kwargs):
                    accumulated=chunk.message if accumulated is None else accumulated+chunk.message
                    yield chunk
            except Exception as error:
                _nvidia_status(self,error)
                raise
            record['usage']=getattr(accumulated,'usage_metadata',None)


class NVIDIARerank(_SDKReranker):
    """Pace every SDK batch; keep the class name used by its model registry."""

    def _rank(self, documents, query):
        get_rate_limiter().acquire(blocking=True)
        with nvidia_request_in_thread(self.model,[],{'query':query,'documents':[(d.page_content,d.metadata) for d in documents]},kind='rerank'):
            try:
                return super()._rank(documents,query)
            except Exception as error:
                _rerank_failed(self,error,'_client')
                raise

    async def _arank(self, documents, query):
        await get_rate_limiter().aacquire(blocking=True)
        async with nvidia_request(self.model,[],{'query':query,'documents':[(d.page_content,d.metadata) for d in documents]},kind='rerank'):
            try:
                return await super()._arank(documents,query)
            except Exception as error:
                _rerank_failed(self,error,'_async_client')
                raise


def _rerank_failed(ranker, error, client):
    """Attach the SDK's last HTTP response so the ledger keeps status and Retry-After; log class and status only."""
    response = getattr(getattr(ranker, client, None), 'last_response', None)
    status = getattr(response, 'status_code', None) or getattr(response, 'status', None)
    if type(error) is Exception and provider_error_metadata(error)['provider_status'] is None and type(status) is int and 400 <= status <= 599:
        error.status_code = status
        error.response = response
    logger.warning("Rerank request failed for %s (%s; provider HTTP %s)", ranker.model, type(error).__name__,
                   provider_error_metadata(error)['provider_status'] or 'unknown')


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


def _build(model: str, temperature: float, max_tokens: int = 1024, *, thinking_level: str | None = None, provider: str | None = None) -> BaseChatModel:
    settings = get_settings()
    if (provider or model_provider(settings, model)) == "fake":
        from app.config import fake_models_allowed
        from app.services.fake_model import FakeChatModel
        if not fake_models_allowed(settings):
            raise ValueError("fake: models need ATLAS_ALLOW_FAKE_MODELS=true and ATLAS_ACCESS_MODE=local")
        return FakeChatModel(model)
    if (provider or model_provider(settings, model)) == "google_genai":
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
        model_kwargs={"chat_template_kwargs": {"enable_thinking": _thinking(model, None, "nvidia") == "enabled"}}
        if _thinking(model, None, "nvidia") != "provider_default" else {},
    )


def _thinking(model: str, level: str | None, provider: str | None = None) -> str:
    """Thinking setting sent by _build; provider_default means no explicit request parameter."""
    if (provider or model_provider(get_settings(), model)) == "google_genai":
        return level or "provider_default"
    if model in thinking_models(get_settings()):
        return "enabled"
    return "disabled" if model.startswith("nvidia/nemotron-3") else "provider_default"


def answer_settings() -> dict:
    """Safe identity of the answer chain for run lineage; the answering member is recorded after generation."""
    settings = get_settings()
    chain = chat_chain(settings, "answer")
    provider, model = chain[0]
    # _build sends no temperature to Gemini, so the SDK/provider default applies.
    temperature = "provider_default" if provider == "google_genai" else 0.0
    return {"provider": provider, "model": model, "temperature": temperature,
            "max_output_tokens": 4096, "thinking": _thinking(model, settings.chat_thinking_level, provider),
            "chain": [f"{p}:{m}" for p, m in chain]}


# Inside a chain the client's own retry is off; ModelChain owns the one same-model transport retry.
_single_attempt = ContextVar('single_provider_attempt', default=False)


class ModelUnavailableForInput(RuntimeError):
    """No chain member is verified for this input; visual evidence is never dropped to continue."""


def _has_visual_input(messages) -> bool:
    return any(isinstance(block, dict) and block.get('type') in ('file', 'image', 'image_url', 'media')
               for message in messages if not isinstance(message.content, str) for block in message.content)


_CARRIED_BLOCKS = {'nvidia': ('text', 'image_url'), 'google_genai': ('text', 'file', 'image', 'image_url', 'media'), 'fake': ('text',)}
# Super VL read a sideways handwritten scan better with turned copies (evaluation-results/remaining-fixes-20261125/ocr).
_ROTATIONS_NOTE = ('Derived copies of the same original page follow, turned 90 degrees clockwise and counterclockwise; '
                   'read the upright one. They are not separate sources; cite the original page.')


def provider_messages(provider: str, messages):
    """Translate original-page blocks into a form the provider keeps; raise rather than send one it would drop.

    ChatNVIDIA silently removes file blocks, so NVIDIA receives the page image (original PNG/JPEG or the
    derived PDF-page PNG) as an image_url. Citations and custody still refer to the original page bytes.
    """
    if not _has_visual_input(messages):
        return messages
    translated = []
    for message in messages:
        if isinstance(message.content, str):
            translated.append(message)
            continue
        blocks = []
        for block in message.content:
            if provider == 'nvidia' and isinstance(block, dict) and block.get('type') == 'file':
                extras = block.get('extras') or {}
                image = extras.get('atlas_page_image') or (block if block.get('mime_type') in ('image/png', 'image/jpeg') else None)
                if image:
                    images = [{'type': 'image_url', 'image_url': {'url': f"data:{i['mime_type']};base64,{i['base64']}"}}
                              for i in [image, *extras.get('atlas_page_image_rotations', [])]]
                    if len(images) > 1:
                        images.insert(1, {'type': 'text', 'text': _ROTATIONS_NOTE})
                    blocks.extend(images)
                    continue
            if isinstance(block, dict) and block.get('type') not in _CARRIED_BLOCKS[provider]:
                raise ModelUnavailableForInput(f"The {provider} route cannot carry this original-page input ({block.get('type')} {block.get('mime_type', '')}). Visual evidence was not discarded.")
            blocks.append(block)
        translated.append(message.model_copy(update={'content': blocks}))
    return translated


class ModelsRetired(RuntimeError):
    """Every member of a role was reported gone (HTTP 404/410) earlier in this process; nothing was sent."""


# (provider, model) -> HTTP status of a 404/410 answer; skipped for the process lifetime, never a quality outcome.
_retired: dict[tuple[str, str], int] = {}
# provider -> HTTP 401/403 status; admission sends that provider nothing more until restart (no retry storm).
credential_rejected: dict[str, int] = {}


def reject_credential(provider, status):
    if provider not in credential_rejected:
        credential_rejected[provider] = status
        logger.warning('Provider %s rejected the configured credential (HTTP %s); no further calls until restart', provider, status)
        budget_notify('credential_rejected', f'The {provider} credential was rejected (HTTP {status}); no further {provider} calls until restart',
                      provider=provider, status=status)


def _retire_if_gone(provider, model, error):
    status = provider_error_metadata(error)['provider_status']
    if status in (401, 403):
        reject_credential(provider, status)
    if status in (404, 410):
        _retired[provider, model] = status
        logger.warning('Model %s (%s) returned HTTP %s; skipped until restart', model, provider, status)
        budget_notify('model_retired', f'{model} ({provider}) permanently unavailable (HTTP {status}); skipped until restart',
                      provider=provider, model=model, status=status)


def fallback_reason(error: Exception) -> str | None:
    """Availability outcomes that allow the next chain member; quality and other errors return None."""
    status = provider_error_metadata(error)['provider_status']
    if status is not None:
        return f'HTTP {status}' if status in (401, 403, 404, 410, 429, 503) else None
    cause = error
    for _ in range(4):
        if isinstance(cause, (TimeoutError, httpx.TimeoutException)):
            return 'timeout'
        if isinstance(cause, (ConnectionError, httpx.NetworkError, aiohttp.ClientConnectionError)):
            return 'connection error'
        cause = cause.__cause__ or cause.__context__
        if cause is None:
            break
    return None


# Jittered pause before the one same-model transport retry when the provider sends no Retry-After.
_RETRY_BACKOFF = (1.0, 3.0)
_MAX_RETRY_AFTER = 30.0


# Same-model waits after HTTP 429 (29 Nov user decision): free tiers limit requests per minute, so a short wait
# usually succeeds; only after these does the chain move on. They stay above chat_budget's 5 s doubling pause.
_RATE_BACKOFF = (5.0, 10.0, 20.0)
def transport_retry_delay(error: Exception, reason: str | None, attempt: int = 1) -> float | None:
    """Pause before a same-model retry; None means no retry.
    503 or timeout: one retry. 429: up to three, at about 5, 10 and 20 s. A Retry-After up to 30 s is honoured;
    a longer one moves to the next member instead. 404/410 retire the model and other 4xx are request errors.
    """
    if reason == 'HTTP 429' and attempt <= len(_RATE_BACKOFF):
        after = getattr(error, 'atlas_retry_after', None)
        if after is None:
            after = retry_after_seconds(getattr(getattr(error, 'response', None), 'headers', None))
        if after is not None:
            return after if after <= _MAX_RETRY_AFTER else None
        return _RATE_BACKOFF[attempt - 1] * random.uniform(1.05, 1.3)
    if reason not in ('HTTP 503', 'timeout') or attempt > 1:
        return None
    after = getattr(error, 'atlas_retry_after', None)
    if after is None:
        after = retry_after_seconds(getattr(getattr(error, 'response', None), 'headers', None))
    if after is None:
        return random.uniform(*_RETRY_BACKOFF)
    return after if after <= _MAX_RETRY_AFTER else None


def provider_kwargs(provider: str, kwargs: dict) -> dict:
    """Translate the canonical JSON-schema request into the member provider's native form."""
    if provider == 'google_genai' and 'chat_template_kwargs' in kwargs:
        kwargs = {k: v for k, v in kwargs.items() if k != 'chat_template_kwargs'}  # NVIDIA-only request field.
    if provider != 'google_genai' or 'response_format' not in kwargs:
        return kwargs
    kwargs = dict(kwargs)
    schema = kwargs.pop('response_format')['json_schema']['schema']
    return {**kwargs, 'response_mime_type': 'application/json', 'response_json_schema': _gemini_schema(schema)}


class ModelChain:
    """Ordered role members. A later member runs only after a 404, 410, 429, 503, timeout or connection error.
    A 503 or timeout first gets one delayed retry on the same model when the deadline allows it.
    A 404/410 member is skipped for the rest of the process.

    Each attempt still passes its provider's limiter, ledger and turn/daily admission. Validation
    and evidence failures are returned to the caller unchanged; they never select another model.
    """

    def __init__(self, role: str, temperature: float, max_tokens: dict, thinking_level: str | None):
        self.role, self.temperature, self.limits, self.thinking_level = role, temperature, max_tokens, thinking_level
        self.members = chat_chain(get_settings(), role)
        # Group reservations plan for the first member; a fallback admits its own call.
        self.model = self.members[0][1]
        self.max_tokens = max_tokens.get(self.members[0][0], 4096)  # The test-only fake provider has no limit entry.
        self._clients = {}

    def _client(self, provider, model):
        if (provider, model) not in self._clients:
            self._clients[provider, model] = _build(model, self.temperature, self.limits.get(provider, 4096), thinking_level=self.thinking_level, provider=provider)
        return self._clients[provider, model]

    def _live(self):
        return [m for m in self.members if m not in _retired and m[0] not in credential_rejected]

    async def _wait_for_capacity(self, messages, error):
        """In a durable run, a chain with no capacity waits (D-13); other failures keep today's error."""
        if not isinstance(error, (ModelUnavailable, ModelsRetired)) and provider_error_metadata(error)['provider_status'] not in (401, 403, 404, 410, 429):
            return False
        live = self._live()
        if _has_visual_input(messages):
            live = [m for m in live if m[1] in visual_models(get_settings())]
        return await wait_for_capacity(self.role, live)

    async def ainvoke(self, messages, **kwargs):
        while True:
            try:
                return await self._ainvoke(messages, **kwargs)
            except Exception as error:  # RunWaiting and cancellation are BaseExceptions and pass through.
                if not await self._wait_for_capacity(messages, error):
                    raise

    async def astream(self, messages, **kwargs):
        while True:
            started = False
            try:
                async with aclosing(self._astream(messages, **kwargs)) as stream:
                    async for chunk in stream:
                        started = True
                        yield chunk
                return
            except Exception as error:
                # Only a chain that produced no output may wait and run again.
                if started or not await self._wait_for_capacity(messages, error):
                    raise

    def _eligible(self, messages):
        for provider, model in self.members:
            if (provider, model) in _retired:
                budget_notify('model_skipped', f'{model} ({provider}) skipped: retired (HTTP {_retired[provider, model]})',
                              provider=provider, model=model, reason='retired', status=_retired[provider, model])
            elif provider in credential_rejected:
                budget_notify('model_skipped', f'{model} ({provider}) skipped: credential rejected (HTTP {credential_rejected[provider]})',
                              provider=provider, model=model, reason='credential_rejected', status=credential_rejected[provider])
        live = self._live()
        if not live:
            raise ModelsRetired(f'Every {self.role}-role model was reported permanently unavailable or its credential was rejected. Update the model chain or key and restart Atlas.')
        if not _has_visual_input(messages):
            return live
        allowed = visual_models(get_settings())
        for provider, model in live:
            if model not in allowed:
                budget_notify('model_skipped', f'{model} ({provider}) skipped: not verified for original-page input',
                              provider=provider, model=model, reason='visual_unverified')
        members = [m for m in live if m[1] in allowed]
        if not members:
            raise ModelUnavailableForInput(f'No {self.role}-role model is verified for original-page input. Visual evidence was not discarded.')
        for provider, _ in members:
            provider_messages(provider, messages)  # Fail before any call if a member would drop a page.
        return members

    def _failed(self, provider, model, reason, members, index):
        following = members[index + 1]
        budget_notify('model_fallback', f'{model} ({provider}) unavailable ({reason}); trying {following[1]} ({following[0]})',
                      provider=provider, model=model, reason=reason, next_provider=following[0], next_model=following[1])

    @staticmethod
    def _tag(message, provider, model, index, attempt=1):
        message.response_metadata = {**(message.response_metadata or {}), 'atlas_provider': provider, 'atlas_model': model,
                                     'atlas_fallbacks': index, 'atlas_transport_attempts': attempt}
        return message

    @staticmethod
    async def _retry_once(provider, model, error, reason, timeout, attempt=1):
        """A delayed same-model retry, only if the pause plus a full attempt fits the operation deadline.
        The retry is admitted like any call, so it counts against the turn, minute and daily caps."""
        delay = transport_retry_delay(error, reason, attempt)
        left = operation_seconds_left()
        if delay is None or left is not None and delay + timeout >= left:
            return False
        budget_notify('model_retry', f'{model} ({provider}) {reason}; one transport retry after {delay:.1f} s',
                      provider=provider, model=model, reason=reason, seconds=round(delay, 3))
        await asyncio.sleep(delay)
        return True

    async def _ainvoke(self, messages, *, bound_last=False, **kwargs):
        """bound_last also gives the final member the availability timeout (short routing checks)."""
        members = self._eligible(messages)
        timeout = get_settings().chat_fallback_timeout_seconds
        # A waiting run also needs the last member's capacity refusal as ModelUnavailable, without blocking the operation.
        waits = waiting_enabled()
        for index, (provider, model) in enumerate(members):
            last = index == len(members) - 1
            for attempt in range(1, 2 + len(_RATE_BACKOFF)):
                token = _single_attempt.set(True)
                try:
                    with fallback_pending(not last or waits):
                        async with dispatch_timeout(None if last and not bound_last else timeout):
                            result = await self._client(provider, model).ainvoke(messages, **provider_kwargs(provider, kwargs))
                except ModelUnavailable:
                    if last:
                        raise
                    self._failed(provider, model, 'local admission', members, index)
                    break
                except Exception as error:
                    reason = fallback_reason(error)
                    _retire_if_gone(provider, model, error)
                    error.atlas_transport_attempts = attempt
                    if await self._retry_once(provider, model, error, reason, timeout, attempt):
                        continue
                    if last or reason is None:
                        raise
                    self._failed(provider, model, reason, members, index)
                    break
                finally:
                    _single_attempt.reset(token)
                return self._tag(result, provider, model, index, attempt)

    async def _astream(self, messages, **kwargs):
        members = self._eligible(messages)
        timeout = get_settings().chat_fallback_timeout_seconds
        waits = waiting_enabled()
        for index, (provider, model) in enumerate(members):
            last = index == len(members) - 1
            for attempt in range(1, 2 + len(_RATE_BACKOFF)):
                async with aclosing(self._client(provider, model).astream(messages, **provider_kwargs(provider, kwargs))) as stream:
                    # Context variables are reset before each yield so they cannot leak into the consumer.
                    token = _single_attempt.set(True)
                    try:
                        with fallback_pending(not last or waits):
                            async with dispatch_timeout(None if last else timeout):
                                first = await anext(stream, None)
                    except ModelUnavailable:
                        if last:
                            raise
                        self._failed(provider, model, 'local admission', members, index)
                        break
                    except Exception as error:
                        reason = fallback_reason(error)
                        _retire_if_gone(provider, model, error)
                        error.atlas_transport_attempts = attempt
                        # Retry only before output starts; a partial stream is never repeated or mixed.
                        if await self._retry_once(provider, model, error, reason, timeout, attempt):
                            continue
                        if last or reason is None:
                            raise
                        self._failed(provider, model, reason, members, index)
                        break
                    finally:
                        _single_attempt.reset(token)
                    if first is None:
                        return
                    # Output has started: a later failure is raised, never mixed with another model's output.
                    yield self._tag(first, provider, model, index, attempt)
                    async for chunk in stream:
                        yield chunk
                    return


_LIMITS = {'nvidia': 4096, 'google_genai': 4096}


@lru_cache
def get_chat_model() -> ModelChain:
    """Answer-role chain with the configured chat temperature."""
    settings = get_settings()
    return ModelChain('answer', settings.chat_temperature, {'nvidia': 1024, 'google_genai': 1024}, settings.chat_thinking_level)


@lru_cache
def get_answer_model() -> ModelChain:
    """Final answers use the answer chain; checks retain the fast chain."""
    return ModelChain('answer', 0.0, _LIMITS, get_settings().chat_thinking_level)


@lru_cache
def get_fast_chat_model() -> ModelChain:
    """Low-temperature chain for grounded JSON checks and intent routing."""
    return ModelChain('fast', 0.0, _LIMITS, get_settings().chat_fast_thinking_level)


@lru_cache
def get_extract_model() -> ModelChain:
    """Bounded fast-chain client for structured extraction."""
    # A table page with six assets needs ~1,000 output tokens; 640 truncated it and failed the whole run.
    return ModelChain('fast', 0.0, {'nvidia': 2048, 'google_genai': 4096}, get_settings().chat_fast_thinking_level)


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
    """Canonical request; ModelChain translates it for each member's provider."""
    return {"response_format": json_response_format(name, schema)}


def get_reranker(top_n: int = 8) -> NVIDIARerank:
    """NIM reranker with one shared limiter admission per SDK request batch."""
    settings = get_settings()
    from langchain_nvidia_ai_endpoints import Model, register_model
    from langchain_nvidia_ai_endpoints._statics import MODEL_TABLE
    if settings.rerank_model not in MODEL_TABLE:
        # The installed SDK predates this model and would post to {base_url}/ranking (HTTP 404); use NVIDIA's hosted retrieval path.
        register_model(Model(id=settings.rerank_model, model_type='ranking', client='NVIDIARerank',
                             endpoint=f'https://ai.api.nvidia.com/v1/retrieval/{settings.rerank_model}/reranking'))
    # The SDK default of 32 split every 36-candidate PDF pool into two calls; NVIDIA documents 1-512 passages per
    # Nemotron 3.5 Rerank request, so one call now ranks the whole pool in a single comparable batch.
    return NVIDIARerank(model=settings.rerank_model, top_n=top_n, max_batch_size=64)


def resilient(runnable: Runnable) -> Runnable:
    """Keep provider-owned recovery; never replay a whole chain on every error.

    NVIDIA's installed adapter discards structured HTTP status when raising.
    Unknown errors must stop rather than retry credentials or account cooldowns.
    """
    return runnable
