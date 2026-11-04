"""Transport recovery uses fake SDK results, never hosted inference."""
import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import GoogleAPIError, GoogleRateLimitError

from app.services import llm
from app.services.llm import _GoogleChatModel


class ProviderError(Exception):
    def __init__(self, code, retry_after=None):
        super().__init__('Untrusted provider error; never export this text')
        self.code = code
        self.response = SimpleNamespace(headers={} if retry_after is None else {'Retry-After': retry_after})


def model():
    return _GoogleChatModel.model_construct(model='test-only', rate_limiter=SimpleNamespace(aacquire=AsyncMock()))


@pytest.mark.parametrize('code', [400, 401, 403, 404, 408, 429, 501])
def test_nontransient_status_is_not_retried(code):
    assert llm._retry_delay(ProviderError(code)) is None


@pytest.mark.parametrize('value', ['broken', '-1', '31', 'NaN', 'inf'])
def test_retry_after_cannot_bypass_bounded_wait(value):
    assert llm._retry_delay(ProviderError(503, value)) is None


def test_retry_after_and_translated_status_are_safe(monkeypatch):
    monkeypatch.setattr(llm.random, 'uniform', lambda *a: 0)
    assert llm._retry_delay(ProviderError(503, '7')) == 7
    future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=12))
    assert 10 <= llm._retry_delay(ProviderError(503, future)) <= 12
    translated = GoogleRateLimitError('untrusted quota response')
    translated.__cause__ = ProviderError(429)
    assert llm.provider_error_metadata(translated) == {'provider_status': 429, 'transport_attempts': None}


def test_retry_reuses_messages_and_reacquires_admission(monkeypatch):
    calls = []
    async def generate(self, messages, **kwargs):
        calls.append((messages, kwargs))
        if len(calls) == 1:
            raise ProviderError(503, '0')
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content='valid result'))])
    monkeypatch.setattr(ChatGoogleGenerativeAI, '_agenerate', generate)
    monkeypatch.setattr(llm.asyncio, 'sleep', AsyncMock())
    client = model()
    messages = [HumanMessage(content='fixed evidence')]
    result = asyncio.run(client._agenerate(messages, response_mime_type='application/json'))
    assert len(calls) == 2 and calls[0] == calls[1]
    assert calls[0][1]['max_retries'] == 0
    assert result.llm_output['atlas_transport_attempts'] == 2
    client.rate_limiter.aacquire.assert_awaited_once_with(blocking=True)


def test_every_transport_attempt_has_separate_admission_and_terminal_record(monkeypatch):
    reserve = AsyncMock(side_effect=[10,11])
    finish = AsyncMock()
    generate = AsyncMock(side_effect=[ProviderError(503,'0'),ChatResult(generations=[ChatGeneration(message=AIMessage(content='result'))])])
    monkeypatch.setattr(llm,'admit_google_call',reserve)
    monkeypatch.setattr(llm,'finish_google_call',finish)
    monkeypatch.setattr(ChatGoogleGenerativeAI,'_agenerate',generate)
    monkeypatch.setattr(llm.asyncio,'sleep',AsyncMock())
    asyncio.run(model()._agenerate([]))
    assert reserve.await_count == 2
    assert finish.await_args_list[0].args == (10,) and finish.await_args_list[0].kwargs['provider_status'] == 503
    assert finish.await_args_list[1].args == (11,) and finish.await_args_list[1].kwargs['status'] == 'succeeded'


def test_public_visual_invocation_keeps_page_token_allowance(monkeypatch):
    from app.services.chat_budget import _estimate
    from app.services.document_visuals import _packet,visual_content
    class Inspected(RuntimeError): pass
    seen = []
    async def inspect(model,messages,kwargs,limit):
        seen.append({'estimate':_estimate(messages,kwargs,limit or 4096), 'blocks':[(block.get('type'),list(block)) for message in messages if isinstance(message.content,list) for block in message.content if isinstance(block,dict)]})
        raise Inspected()
    monkeypatch.setattr(llm,'admit_google_call',inspect)
    page = _packet(1,'a'*64,1,b'%PDF-'+b'x'*900000,'application/pdf',32768)
    async def run():
        with pytest.raises(Inspected):
            await asyncio.wait_for(model().ainvoke([HumanMessage(content=visual_content([page]))]),timeout=10)
    asyncio.run(run())
    assert seen[0]['estimate'] < 40000, seen


@pytest.mark.parametrize('code,expected', [(503, 2), (429, 1), (400, 1), (404, 1)])
def test_terminal_failure_retains_status_and_actual_attempt_count(monkeypatch, code, expected):
    fake = AsyncMock(side_effect=ProviderError(code, '0'))
    monkeypatch.setattr(ChatGoogleGenerativeAI, '_agenerate', fake)
    monkeypatch.setattr(llm.asyncio, 'sleep', AsyncMock())
    with pytest.raises(ProviderError) as caught:
        asyncio.run(model()._agenerate([]))
    assert fake.await_count == expected
    assert llm.provider_error_metadata(caught.value) == {'provider_status': code, 'transport_attempts': expected}


@pytest.mark.parametrize('partial', [False, True])
def test_stream_retries_only_before_any_chunk(monkeypatch, partial):
    calls = []
    async def stream(self, messages, **kwargs):
        calls.append(messages)
        if len(calls) == 1:
            if partial:
                yield ChatGenerationChunk(message=AIMessageChunk(content='partial'))
            raise ProviderError(503, '0')
        yield ChatGenerationChunk(message=AIMessageChunk(content='complete'))
    monkeypatch.setattr(ChatGoogleGenerativeAI, '_astream', stream)
    monkeypatch.setattr(llm.asyncio, 'sleep', AsyncMock())
    chunks = []
    async def scenario():
        async for chunk in model()._astream([]):
            chunks.append(chunk)
    if partial:
        with pytest.raises(ProviderError):
            asyncio.run(scenario())
        assert len(calls) == 1 and chunks[0].text == 'partial'
    else:
        asyncio.run(scenario())
        assert len(calls) == 2 and chunks[0].text == 'complete'
        assert chunks[0].generation_info['atlas_transport_attempts'] == 2


def test_cancellation_during_backoff_does_not_call_again(monkeypatch):
    fake = AsyncMock(side_effect=ProviderError(503))
    monkeypatch.setattr(ChatGoogleGenerativeAI, '_agenerate', fake)
    monkeypatch.setattr(llm.asyncio, 'sleep', AsyncMock(side_effect=asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(model()._agenerate([]))
    assert fake.await_count == 1


def test_public_langchain_invoke_accounts_for_both_attempts(monkeypatch):
    calls = []
    async def generate(self, messages, **kwargs):
        calls.append(messages)
        if len(calls) == 1:
            raise ProviderError(503, '0')
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content='complete'))])
    monkeypatch.setattr(ChatGoogleGenerativeAI, '_agenerate', generate)
    monkeypatch.setattr(llm.asyncio, 'sleep', AsyncMock())
    client = model()
    result = asyncio.run(client.ainvoke([HumanMessage(content='source')]))
    assert result.content == 'complete' and result.response_metadata['atlas_transport_attempts'] == 2
    assert client.rate_limiter.aacquire.await_count == 2


@pytest.mark.parametrize('streaming', [False, True])
def test_async_error_response_cannot_be_read_synchronously_by_langchain(monkeypatch, streaming):
    response = SimpleNamespace(json=AsyncMock(), headers={})
    error = GoogleAPIError(code=503, response_json={'error': {'message': 'Temporary outage'}}, response=response)
    async def generate(self, *args, **kwargs):
        raise error
    async def stream(self, *args, **kwargs):
        raise error
        yield
    monkeypatch.setattr(ChatGoogleGenerativeAI, '_agenerate', generate)
    monkeypatch.setattr(ChatGoogleGenerativeAI, '_astream', stream)
    monkeypatch.setattr(llm.asyncio, 'sleep', AsyncMock())
    async def run():
        if streaming:
            async for _ in model().astream([HumanMessage(content='source')]):
                pass
        else:
            await model().ainvoke([HumanMessage(content='source')])
    with pytest.raises(GoogleAPIError) as caught:
        asyncio.run(run())
    response.json.assert_not_called()
    assert caught.value.response is None
    assert caught.value.code == 503 and caught.value.details['error']['message'] == 'Temporary outage'
    assert caught.value.atlas_transport_attempts == 2
