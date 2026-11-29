"""Ordered model-role fallback, without hosted calls or tracing."""
import asyncio
import json
import time
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage

from app.config import get_settings
from app.services import chat_budget as budget
from app.services import llm
from app.services.llm import _GoogleChatModel
from app.workflows import chat


class Status(Exception):
    def __init__(self, code):
        super().__init__('PRIVATE_PROVIDER_BODY')
        self.status_code = code


def chain_config(**overrides):
    values = dict(chat_model_chain='nvidia:first,nvidia:second,google_genai:third', chat_fast_model_chain='nvidia:first,google_genai:lite',
                  chat_visual_models='third', chat_fallback_timeout_seconds=0.05, chat_temperature=0.0,
                  chat_thinking_level=None, chat_fast_thinking_level=None, gemini_max_rpd=20, gemini_fast_max_rpd=500,
                  gemini_max_rpm=120, gemini_fast_max_rpm=120, nvidia_max_rpm=35, gemini_max_estimated_tpm=200000,
                  chat_max_model_calls=24, chat_max_estimated_tokens=400000, chat_timeout_seconds=360, chat_generation_timeout_seconds=90)
    return SimpleNamespace(**(values | overrides))


@pytest.fixture
def members(monkeypatch):
    """Patch client construction; each member follows a scripted outcome."""
    def install(config, outcomes):
        calls = []
        class Client:
            def __init__(self, model):
                self.model = model
            async def ainvoke(self, messages, **kwargs):
                budget.dispatch_started()  # A real client starts the clock after its local admission.
                calls.append((self.model, kwargs))
                outcome = outcomes[self.model]
                if callable(outcome):
                    return await outcome(messages, kwargs)
                if outcome == 'slow':
                    await asyncio.sleep(5)
                if isinstance(outcome, BaseException):
                    raise outcome
                return AIMessage(content=outcome)
            async def astream(self, messages, **kwargs):
                budget.dispatch_started()
                calls.append((self.model, kwargs))
                outcome = outcomes[self.model]
                if isinstance(outcome, BaseException):
                    raise outcome
                if callable(outcome):
                    yield AIMessageChunk(content=(await outcome(messages, kwargs)).content)
                    return
                for part in outcome:
                    if isinstance(part, BaseException):
                        raise part
                    yield AIMessageChunk(content=part)
        monkeypatch.setattr(llm, 'get_settings', lambda: config)
        monkeypatch.setattr(llm, '_build', lambda model, *a, **k: Client(model))
        return calls
    return install


def run_in_budget(coroutine_factory):
    events = []
    async def scenario():
        with budget.chat_budget('chain-'+uuid4().hex, lambda step, message, **data: events.append({'step': step, 'message': message, **data})):
            return await coroutine_factory()
    return asyncio.run(scenario()), events


@pytest.mark.parametrize('error,reason', [(Status(503), 'HTTP 503'), (Status(404), 'HTTP 404'), (Status(410), 'HTTP 410'), ('slow', 'timeout'),
                                          (ConnectionError('refused'), 'connection error'), (Status(429), 'HTTP 429')])
def test_availability_failure_moves_to_the_next_model_once(members, error, reason, monkeypatch):
    monkeypatch.setattr(llm, '_RATE_BACKOFF', (0.01, 0.01, 0.01))
    calls = members(chain_config(), {'first': error, 'second': 'answer', 'third': 'unused'})
    result, events = run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')]))
    # 503 and timeouts get one same-model retry; 429 gets three (29 Nov policy); then the fallback.
    retries = 3 if reason == 'HTTP 429' else 1 if reason in ('HTTP 503', 'timeout') else 0
    assert [model for model, _ in calls] == ['first'] * (retries + 1) + ['second']
    assert [e['reason'] for e in events if e['step'] == 'model_retry'] == [reason] * retries
    assert result.content == 'answer' and result.response_metadata['atlas_model'] == 'second'
    assert result.response_metadata['atlas_provider'] == 'nvidia' and result.response_metadata['atlas_fallbacks'] == 1
    fallback = [e for e in events if e['step'] == 'model_fallback']
    assert len(fallback) == 1 and fallback[0]['reason'] == reason and fallback[0]['next_model'] == 'second'
    assert 'PRIVATE' not in json.dumps(events)


@pytest.mark.parametrize('error', [Status(400), Status(500), ValueError('invalid JSON'), budget.ChatBudgetExceeded('turn budget')])
def test_quality_request_and_budget_errors_never_select_another_model(members, error):
    calls = members(chain_config(), {'first': error, 'second': 'answer', 'third': 'answer'})
    with pytest.raises(type(error)):
        run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')]))
    assert [model for model, _ in calls] == ['first']


def test_503_then_retired_410_reaches_hydrogen_and_later_turns_skip_the_retired_model(members):
    config = chain_config(chat_model_chain='nvidia:super-vl,nvidia:gemma,google_genai:gemini-4-hydrogen')
    calls = members(config, {'super-vl': Status(503), 'gemma': Status(410), 'gemini-4-hydrogen': 'hydrogen answer'})
    chain = lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')])
    result, events = run_in_budget(chain)
    assert [m for m, _ in calls] == ['super-vl', 'super-vl', 'gemma', 'gemini-4-hydrogen']
    assert result.content == 'hydrogen answer' and result.response_metadata['atlas_model'] == 'gemini-4-hydrogen'
    retired = [e for e in events if e['step'] == 'model_retired']
    assert [(e['model'], e['provider'], e['status']) for e in retired] == [('gemma', 'nvidia', 410)]
    assert 'PRIVATE' not in json.dumps(events)
    calls.clear()
    result, events = run_in_budget(chain)
    assert [m for m, _ in calls] == ['super-vl', 'super-vl', 'gemini-4-hydrogen'], 'A retired model gets no call in later turns'
    assert [(e['model'], e['reason']) for e in events if e['step'] == 'model_skipped'] == [('gemma', 'retired')]


def test_every_retired_member_gives_the_guarded_unavailable_answer(monkeypatch, members):
    calls = members(chain_config(), {'first': Status(410), 'second': Status(404), 'third': Status(410)})
    with pytest.raises(Status):
        run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')]))
    assert llm._retired == {('nvidia', 'first'): 410, ('nvidia', 'second'): 404, ('google_genai', 'third'): 410}
    calls.clear()
    monkeypatch.setattr(chat, 'get_answer_model', lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None))
    events = []
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, 'message': message}))
    assert asyncio.run(chat._stream_grounded_answer('', '', {'p1': 'Inspect every 17 days.'})) == ''
    assert calls == [] and any('ModelsRetired' in e['message'] for e in events if e['step'] == 'answer_validation')
    assert not any(e['step'] == 'token' for e in events)


def test_last_member_failure_is_raised_with_its_status(members):
    calls = members(chain_config(), {'first': Status(503), 'second': Status(503), 'third': Status(503)})
    with pytest.raises(Status) as raised:
        run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')]))
    assert raised.value.status_code == 503 and [m for m, _ in calls] == ['first', 'first', 'second', 'second', 'third', 'third']
    assert raised.value.atlas_transport_attempts == 2


def test_google_member_gets_the_canonical_schema_in_native_form(members):
    calls = members(chain_config(), {'first': Status(503), 'lite': 'ok'})
    kwargs = llm.structured_output_kwargs('Intent', {'type': 'object', 'properties': {'a': {'type': 'array', 'maxItems': 2}}})
    run_in_budget(lambda: llm.ModelChain('fast', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')], **kwargs))
    assert [m for m, _ in calls] == ['first', 'first', 'lite']
    assert 'response_format' in calls[0][1] and 'response_format' not in calls[-1][1]
    assert calls[-1][1]['response_mime_type'] == 'application/json' and 'maxItems' not in json.dumps(calls[-1][1]['response_json_schema'])


def visual_messages():
    return [HumanMessage(content=[{'type': 'text', 'text': 'q'}, {'type': 'file', 'base64': 'JVBERi0=', 'mime_type': 'application/pdf'}])]


def test_visual_evidence_skips_unverified_models_instead_of_dropping_pages(members):
    calls = members(chain_config(), {'first': 'unused', 'second': 'unused', 'third': 'visual answer'})
    result, events = run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke(visual_messages()))
    assert [m for m, _ in calls] == ['third'] and result.response_metadata['atlas_model'] == 'third'
    assert [e['model'] for e in events if e['step'] == 'model_skipped'] == ['first', 'second']


def test_visual_evidence_fails_visibly_when_no_member_is_verified(members):
    calls = members(chain_config(chat_visual_models='none'), {'first': 'unused', 'lite': 'unused'})
    with pytest.raises(llm.ModelUnavailableForInput, match='Visual evidence was not discarded'):
        run_in_budget(lambda: llm.ModelChain('fast', 0.0, llm._LIMITS, None).ainvoke(visual_messages()))
    assert calls == []


def test_nvidia_receives_original_pages_as_image_url_not_a_dropped_file_block():
    from langchain_nvidia_ai_endpoints._utils import convert_message_to_dict
    pdf = {'type': 'file', 'base64': 'JVBERi0=', 'mime_type': 'application/pdf', 'extras': {'atlas_estimated_tokens': 9, 'atlas_page_image': {'base64': 'UE5H', 'mime_type': 'image/png'}}}
    jpeg = {'type': 'file', 'base64': '/9j/', 'mime_type': 'image/jpeg'}
    messages = [HumanMessage(content=[{'type': 'text', 'text': 'q'}, pdf, jpeg])]
    sent = convert_message_to_dict(llm.provider_messages('nvidia', messages)[0])['content']
    assert [b['image_url']['url'] for b in sent[1:]] == ['data:image/png;base64,UE5H', 'data:image/jpeg;base64,/9j/']
    assert messages[0].content[1] == pdf, 'Admission and custody keep the original block'
    assert llm.provider_messages('google_genai', messages)[0].content == messages[0].content


def test_visual_member_that_cannot_carry_the_page_fails_before_any_call(members, monkeypatch):
    calls = members(chain_config(chat_visual_models='first,third'), {'first': 'unused', 'second': 'unused', 'third': 'unused'})
    with pytest.raises(llm.ModelUnavailableForInput, match='nvidia route cannot carry.*Visual evidence was not discarded'):
        run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke(visual_messages()))
    assert calls == []
    # The grounded-answer workflow shows the guard as a visible unavailable answer, never a text-only answer.
    monkeypatch.setattr(chat, 'get_answer_model', lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None))
    events = []
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, 'message': message}))
    from app.services.document_visuals import _packet
    page = _packet(1, 'a'*64, 1, b'%PDF-original', 'application/pdf')
    assert asyncio.run(chat._stream_grounded_answer('', '', {}, visuals={page['id']: page})) == ''
    assert calls == [] and any('ModelUnavailableForInput' in e['message'] for e in events if e['step'] == 'answer_validation')


def test_stream_falls_back_only_before_output_starts(members):
    calls = members(chain_config(), {'first': Status(503), 'second': ['Part ', 'two'], 'third': ['unused']})
    async def consume():
        return [chunk async for chunk in llm.ModelChain('answer', 0.0, llm._LIMITS, None).astream([HumanMessage(content='q')])]
    chunks, _ = run_in_budget(consume)
    assert [m for m, _ in calls] == ['first', 'first', 'second'] and ''.join(c.content for c in chunks) == 'Part two'
    assert sum(chunks[1:], chunks[0]).response_metadata['atlas_model'] == 'second'
    calls = members(chain_config(), {'first': ['Started ', Status(503)], 'second': ['unused'], 'third': ['unused']})
    with pytest.raises(Status):
        run_in_budget(consume)
    assert [m for m, _ in calls] == ['first']


def test_cancellation_stops_the_chain(members):
    started = asyncio.Event()
    async def hang(messages, kwargs):
        started.set()
        await asyncio.Event().wait()
    calls = members(chain_config(chat_fallback_timeout_seconds=30), {'first': hang, 'second': 'unused', 'third': 'unused'})
    async def scenario():
        with budget.chat_budget('cancel-'+uuid4().hex, lambda *a, **k: None):
            task = asyncio.create_task(llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')]))
            await asyncio.wait_for(started.wait(), 1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    asyncio.run(scenario())
    assert [m for m, _ in calls] == ['first']


def test_google_member_makes_one_attempt_inside_a_chain(monkeypatch, members):
    from langchain_google_genai import ChatGoogleGenerativeAI
    attempts = []
    async def outage(*args, **kwargs):
        attempts.append('google')
        raise Status(503)
    monkeypatch.setattr(ChatGoogleGenerativeAI, '_agenerate', outage)
    google = _GoogleChatModel.model_construct(model='lite', max_output_tokens=64, rate_limiter=None)
    async def via_google(messages, kwargs):
        return await google.ainvoke(messages, **kwargs)
    calls = members(chain_config(chat_fast_model_chain='google_genai:lite,nvidia:first'), {'lite': via_google, 'first': 'answer'})
    result = asyncio.run(llm.ModelChain('fast', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')]))
    # The client's own retry stays off; only the chain's one retry runs, so attempts never multiply (2, not 4).
    assert attempts == ['google', 'google'] and result.response_metadata['atlas_model'] == 'first'
    assert [m for m, _ in calls] == ['lite', 'lite', 'first']


def test_nvidia_sdk_http_status_is_recovered_from_the_failed_response():
    client = SimpleNamespace(_async_client=SimpleNamespace(last_response=SimpleNamespace(status=503)))
    error = Exception('[503] Service Unavailable PRIVATE')
    llm._nvidia_status(client, error)
    assert llm.provider_error_metadata(error)['provider_status'] == 503 and llm.fallback_reason(error) == 'HTTP 503'
    transport = ConnectionError('refused')
    llm._nvidia_status(client, transport)
    assert not hasattr(transport, 'status_code')


@pytest.fixture
def ledger(monkeypatch):
    pools = []
    async def open(config, *models):
        pool = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=4)
        pools.append((pool, models))
        monkeypatch.setattr(budget, 'get_pool', lambda: pool)
        monkeypatch.setattr(budget, 'get_settings', lambda: config)
        monkeypatch.setattr(llm, 'get_settings', lambda: config)
        return pool
    async def close():
        for pool, models in pools:
            async with pool.acquire() as conn:
                await conn.execute('delete from chat_model_attempts where model=any($1::text[])', list(models))
            await pool.close()
    yield open, close


def scripted(model, provider, sent, error=None):
    async def call(messages, kwargs):
        if provider == 'nvidia':
            async with budget.nvidia_request(model, messages, {}, kind='chat'):
                sent.append(model)
                if error:
                    raise error
            return AIMessage(content='nvidia answer')
        id = await budget.admit_google_call(model, messages, {}, 64)
        sent.append(model)
        await budget.finish_google_call(id, status='succeeded', usage={'total_tokens': 5})
        return AIMessage(content='google answer')
    return call


def test_429_cools_the_provider_and_later_turns_use_the_next_provider(monkeypatch, ledger):
    monkeypatch.setattr(llm, '_RATE_BACKOFF', (0.01, 0.01, 0.01))  # Shorter than the pause, so the retry is refused locally.
    open, close = ledger
    nvidia, google = 'chain-nvidia-'+uuid4().hex, 'chain-google-'+uuid4().hex
    config = chain_config(chat_model_chain=f'nvidia:{nvidia},google_genai:{google}')
    sent, events = [], []
    def install(error):
        monkeypatch.setattr(llm, '_build', lambda model, *a, **k: SimpleNamespace(ainvoke=lambda messages, **kw: scripted(model, k['provider'], sent, error if model == nvidia else None)(messages, kw)))
    async def scenario():
        pool = await open(config, nvidia, google)
        try:
            install(Status(429))
            for turn in ('limited', 'cooling'):
                with budget.chat_budget(f'{turn}-'+uuid4().hex, lambda step, message, **data: events.append(step)):
                    result = await llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')])
                assert result.response_metadata['atlas_model'] == google
            async with pool.acquire() as conn:
                return [(r['provider'], r['status'], r['provider_status']) for r in await conn.fetch(
                    'select provider,status,provider_status from chat_model_attempts where model=any($1::text[]) order by id', [nvidia, google])]
        finally:
            await close()
    rows = asyncio.run(scenario())
    assert sent == [nvidia, google, google], 'A cooling provider receives no request in the next turn'
    assert rows == [('nvidia', 'failed', 429), ('google_genai', 'succeeded', None), ('google_genai', 'succeeded', None)]
    assert 'model_unavailable' in events and 'model_fallback' in events


def test_fallback_respects_each_daily_cap_and_fails_visibly_when_all_are_spent(monkeypatch, ledger):
    open, close = ledger
    first, second = 'chain-a-'+uuid4().hex, 'chain-b-'+uuid4().hex
    config = chain_config(chat_model_chain=f'google_genai:{first},google_genai:{second}', gemini_max_rpd=1)
    sent = []
    monkeypatch.setattr(llm, '_build', lambda model, *a, **k: SimpleNamespace(ainvoke=lambda messages, **kw: scripted(model, 'google_genai', sent)(messages, kw)))
    async def scenario():
        await open(config, first, second)
        answered = []
        try:
            for _ in range(2):
                with budget.chat_budget('cap-'+uuid4().hex, lambda *a, **k: None):
                    answered.append((await llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')])).response_metadata['atlas_model'])
            with budget.chat_budget('spent-'+uuid4().hex, lambda *a, **k: None) as state:
                with pytest.raises(budget.ChatBudgetExceeded, match='24-hour allowance'):
                    await llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')])
                assert state['blocked']
        finally:
            await close()
        return answered
    assert asyncio.run(scenario()) == [first, second]
    assert sent == [first, second]


def test_local_minute_pacing_stops_instead_of_spending_a_fallback_allowance(monkeypatch, ledger):
    open, close = ledger
    nvidia, google = 'chain-pace-'+uuid4().hex, 'chain-spare-'+uuid4().hex
    config = chain_config(chat_model_chain=f'nvidia:{nvidia},google_genai:{google}', nvidia_max_rpm=1)
    sent = []
    monkeypatch.setattr(llm, '_build', lambda model, *a, **k: SimpleNamespace(ainvoke=lambda messages, **kw: scripted(model, k['provider'], sent)(messages, kw)))
    async def scenario():
        await open(config, nvidia, google)
        try:
            with budget.chat_budget('pace-'+uuid4().hex, lambda *a, **k: None) as state:
                chain = llm.ModelChain('answer', 0.0, llm._LIMITS, None)
                await chain.ainvoke([HumanMessage(content='q')])
                state['deadline'] = time.monotonic() + 2  # The next slot (~60 s) cannot fit the remaining deadline.
                with pytest.raises(budget.ChatBudgetExceeded, match='one-minute.*after the operation deadline'):
                    await chain.ainvoke([HumanMessage(content='q')])
        finally:
            await close()
    asyncio.run(scenario())
    assert sent == [nvidia]


def test_local_minute_pacing_waits_for_the_next_slot_without_fallback(monkeypatch, ledger):
    """A full rolling minute delays admission within the deadline; the wait is not provider time."""
    open, close = ledger
    nvidia, google = 'chain-wait-'+uuid4().hex, 'chain-spare-'+uuid4().hex
    config = chain_config(chat_model_chain=f'nvidia:{nvidia},google_genai:{google}', nvidia_max_rpm=1)  # 0.05 s fallback timeout
    sent, events = [], []
    monkeypatch.setattr(llm, '_build', lambda model, *a, **k: SimpleNamespace(ainvoke=lambda messages, **kw: scripted(model, k['provider'], sent)(messages, kw)))
    async def scenario():
        await open(config, nvidia, google)
        try:
            with budget.chat_budget('wait-'+uuid4().hex, lambda step, message, **data: events.append((step, data))):
                chain = llm.ModelChain('answer', 0.0, llm._LIMITS, None)
                await chain.ainvoke([HumanMessage(content='q')])
                async with budget.get_pool().acquire() as conn:
                    # The earlier call leaves the rolling minute in ~0.4 s, eight times the fallback timeout.
                    await conn.execute("update chat_model_attempts set started_at=now()-interval '59.6 seconds' where model=$1", nvidia)
                started = time.monotonic()
                result = await chain.ainvoke([HumanMessage(content='q')])
                return result, time.monotonic() - started
        finally:
            await close()
    result, waited = asyncio.run(scenario())
    assert result.response_metadata['atlas_model'] == nvidia and sent == [nvidia, nvidia]
    assert waited >= 0.3
    steps = [step for step, _ in events]
    assert 'admission_wait' in steps and 'model_fallback' not in steps and 'budget_rejected' not in steps


def test_slow_local_admission_never_falls_back(monkeypatch, ledger):
    """The fallback clock covers the provider call only; admission waits under the operation deadline."""
    open, close = ledger
    nvidia, google = 'chain-slow-'+uuid4().hex, 'chain-unused-'+uuid4().hex
    config = chain_config(chat_model_chain=f'nvidia:{nvidia},google_genai:{google}')  # 0.05 s fallback timeout
    sent, events = [], []
    monkeypatch.setattr(llm, '_build', lambda model, *a, **k: SimpleNamespace(ainvoke=lambda messages, **kw: scripted(model, k['provider'], sent)(messages, kw)))
    reserve = budget._reserve_calls
    async def slow_reserve(*args, **kwargs):
        await asyncio.sleep(0.3)  # Six times the fallback timeout, spent before any request is sent.
        return await reserve(*args, **kwargs)
    monkeypatch.setattr(budget, '_reserve_calls', slow_reserve)
    async def scenario():
        await open(config, nvidia, google)
        try:
            with budget.chat_budget('slow-'+uuid4().hex, lambda step, message, **data: events.append(step)):
                return await llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')])
        finally:
            await close()
    result = asyncio.run(scenario())
    assert result.response_metadata['atlas_model'] == nvidia and sent == [nvidia]
    assert 'model_fallback' not in events


IN_SCOPE = '{"scope":"in_scope","intent":"ask","clarify":""}'


async def hang(messages, kwargs):
    await asyncio.Event().wait()


def test_slow_topic_check_falls_back_to_the_next_fast_member(monkeypatch, members):
    calls = members(chain_config(), {'first': hang, 'lite': IN_SCOPE})
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: llm.ModelChain('fast', 0.0, llm._LIMITS, None))
    result, events = run_in_budget(lambda: chat._triage('How is firmware recovered?'))
    assert result['scope'] == 'in_scope' and [m for m, _ in calls] == ['first', 'first', 'lite']
    assert [(e['model'], e['reason']) for e in events if e['step'] == 'model_fallback'] == [('first', 'timeout')]


def test_topic_check_fails_guarded_when_every_fast_member_is_slow(monkeypatch, members):
    calls = members(chain_config(), {'first': hang, 'lite': hang})
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: llm.ModelChain('fast', 0.0, llm._LIMITS, None))
    started = time.monotonic()
    result, _ = run_in_budget(lambda: chat._triage('How is firmware recovered?'))
    assert result['scope'] == 'unavailable' and result['error_type'] == 'TimeoutError'
    assert [m for m, _ in calls] == ['first', 'first', 'lite', 'lite'] and time.monotonic() - started < 2, 'The last member is bounded too'


def test_slow_topic_check_admission_never_falls_back(monkeypatch, ledger):
    open, close = ledger
    nvidia, google = 'topic-slow-'+uuid4().hex, 'topic-unused-'+uuid4().hex
    config = chain_config(chat_fast_model_chain=f'nvidia:{nvidia},google_genai:{google}')  # 0.05 s fallback timeout
    sent, events = [], []
    async def classify(messages, kwargs):
        async with budget.nvidia_request(nvidia, messages, {}, kind='chat'):
            sent.append(nvidia)
        return AIMessage(content=IN_SCOPE)
    monkeypatch.setattr(llm, '_build', lambda model, *a, **k: SimpleNamespace(ainvoke=lambda messages, **kw: classify(messages, kw)))
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: llm.ModelChain('fast', 0.0, llm._LIMITS, None))
    reserve = budget._reserve_calls
    async def slow_reserve(*args, **kwargs):
        await asyncio.sleep(0.3)  # Six times the fallback timeout, spent before any request is sent.
        return await reserve(*args, **kwargs)
    monkeypatch.setattr(budget, '_reserve_calls', slow_reserve)
    async def scenario():
        await open(config, nvidia, google)
        try:
            with budget.chat_budget('topic-'+uuid4().hex, lambda step, message, **data: events.append(step)):
                return await chat._triage('How is firmware recovered?')
        finally:
            await close()
    assert asyncio.run(scenario())['scope'] == 'in_scope' and sent == [nvidia]
    assert 'model_fallback' not in events


def test_verification_failure_corrects_on_the_same_model_and_never_falls_back(monkeypatch, members):
    calls = members(chain_config(), {'first': '{"broken":true}', 'second': 'unused', 'third': 'unused'})
    monkeypatch.setattr(chat, 'get_answer_model', lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None))
    events = []
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, **data}))
    assert asyncio.run(chat._stream_grounded_answer('', '', {'p1': 'Inspection interval is 17 days.'})) == ''
    assert [m for m, _ in calls] == ['first', 'first'], 'One correction on the same model; quality failures do not change models'
    assert not any(e['step'] == 'token' for e in events)


@pytest.mark.parametrize('workflow', ['rca', 'compliance'])
def test_report_narratives_use_the_answer_chain_and_never_reach_flash_lite(members, workflow):
    from importlib import import_module
    module = import_module('app.workflows.' + workflow)
    calls = members(chain_config(), {'first': Status(503), 'second': '{}', 'third': 'unused', 'lite': 'unused'})
    llm.get_answer_model.cache_clear(); llm.get_fast_chat_model.cache_clear()
    try:
        evidence = {'obligations': [{'id': 'O1', 'sentence': 'test R1: never completed.'}], 'observed_failures': [{'citation': 'INC-1', 'detail': 'Alarm'}]}
        run_in_budget(lambda: module._default_reason('Analyze', evidence))
    finally:
        llm.get_answer_model.cache_clear(); llm.get_fast_chat_model.cache_clear()
    assert [m for m, _ in calls] == ['first', 'first', 'second'], 'The fast-only fallback must not write report text'


def test_answer_after_fallback_records_the_answering_model(monkeypatch, members):
    async def valid(messages, kwargs):
        schema = kwargs['response_format']['json_schema']['schema']
        span = schema['$defs']['_ClaimReferences']['properties']['evidence']['items']['enum'][0]
        return AIMessage(content=json.dumps({'answerable': True, 'claims': [{'text': 'Inspect every 17 days.', 'evidence': [span]}]}))
    members(chain_config(), {'first': Status(503), 'second': valid, 'third': 'unused'})
    monkeypatch.setattr(chat, 'get_answer_model', lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None))
    async def checked(*args, **kwargs):
        return []
    monkeypatch.setattr(chat, '_check_claim_support', checked)
    events = []
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, **data}))
    assert '17 days' in asyncio.run(chat._stream_grounded_answer('', '', {'p1': 'Inspect every 17 days.'}))
    metrics = next(e['metrics'] for e in events if e['step'] == 'generation_complete')
    assert metrics['answer_model'] == 'second' and metrics['answer_provider'] == 'nvidia' and metrics['fallbacks'] == 1


# Part 1(a): one delayed same-model transport retry, separate from answer correction.

def outcomes(*steps):
    """Scripted per-attempt outcomes for one member: an exception is raised, a string is returned."""
    queue = list(steps)
    async def call(messages, kwargs):
        step = queue.pop(0)
        if isinstance(step, BaseException):
            raise step
        return AIMessage(content=step)
    return call


def test_503_retry_recovers_on_the_same_model_without_fallback(members):
    calls = members(chain_config(), {'first': outcomes(Status(503), 'answer'), 'second': 'unused', 'third': 'unused'})
    result, events = run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')]))
    assert [m for m, _ in calls] == ['first', 'first'] and result.response_metadata['atlas_model'] == 'first'
    assert result.response_metadata['atlas_transport_attempts'] == 2 and result.response_metadata['atlas_fallbacks'] == 0
    assert [e['step'] for e in events if e['step'] in ('model_retry', 'model_fallback')] == ['model_retry']


def test_retry_honours_retry_after_and_skips_one_beyond_the_cap(members):
    short, long = Status(503), Status(503)
    short.atlas_retry_after, long.atlas_retry_after = 0.3, 31
    calls = members(chain_config(), {'first': outcomes(short, 'answer'), 'second': 'unused', 'third': 'unused'})
    started = time.monotonic()
    result, events = run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')]))
    assert time.monotonic() - started >= 0.3 and result.response_metadata['atlas_model'] == 'first'
    assert [e['seconds'] for e in events if e['step'] == 'model_retry'] == [0.3]
    calls = members(chain_config(), {'first': long, 'second': 'answer', 'third': 'unused'})
    result, events = run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')]))
    assert [m for m, _ in calls] == ['first', 'second'] and not any(e['step'] == 'model_retry' for e in events)


def test_retry_without_retry_after_uses_a_short_jittered_backoff(members, monkeypatch):
    monkeypatch.setattr(llm, '_RETRY_BACKOFF', (1.0, 3.0))
    delays = {llm.transport_retry_delay(Status(503), 'HTTP 503') for _ in range(20)}
    assert all(1.0 <= d <= 3.0 for d in delays) and len(delays) > 1
    assert llm.transport_retry_delay(TimeoutError(), 'timeout') is not None
    for reason in ('HTTP 404', 'HTTP 410', 'connection error', None):
        assert llm.transport_retry_delay(Status(503), reason) is None
    assert llm.transport_retry_delay(Status(503), 'HTTP 503', 2) is None
    waits = [llm.transport_retry_delay(Status(429), 'HTTP 429', n) for n in (1, 2, 3, 4)]
    assert 5 < waits[0] < waits[1] < waits[2] <= 26 and waits[3] is None


@pytest.mark.parametrize('error', [Status(400), Status(401), Status(404), Status(410)])
def test_4xx_is_never_retried_on_the_same_model(members, error):
    calls = members(chain_config(), {'first': error, 'second': 'answer', 'third': 'unused'})
    try:
        run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')]))
    except Status:
        pass
    assert [m for m, _ in calls].count('first') == 1


def test_retry_is_skipped_when_the_operation_deadline_cannot_fit_it(members):
    calls = members(chain_config(chat_fallback_timeout_seconds=1), {'first': Status(503), 'second': 'answer', 'third': 'unused'})
    async def chain():
        budget._current.get()['deadline'] = time.monotonic() + 0.5  # Less than one more bounded attempt.
        return await llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')])
    result, events = run_in_budget(chain)
    assert [m for m, _ in calls] == ['first', 'second'] and not any(e['step'] == 'model_retry' for e in events)


def test_stream_retries_before_output_and_never_after_it_starts(members):
    async def consume():
        return [c async for c in llm.ModelChain('answer', 0.0, llm._LIMITS, None).astream([HumanMessage(content='q')])]
    calls = members(chain_config(), {'first': outcomes(Status(503), 'Part two'), 'second': 'unused', 'third': 'unused'})
    chunks, events = run_in_budget(consume)
    assert [m for m, _ in calls] == ['first', 'first'] and ''.join(c.content for c in chunks) == 'Part two'
    assert chunks[0].response_metadata['atlas_transport_attempts'] == 2
    calls = members(chain_config(), {'first': ['Started ', Status(503)], 'second': ['unused'], 'third': ['unused']})
    with pytest.raises(Status):
        run_in_budget(consume)
    assert [m for m, _ in calls] == ['first'], 'A partial stream is never retried'


def test_retry_is_admitted_and_counted_in_the_turn_call_cap(monkeypatch, ledger):
    open, close = ledger
    nvidia = 'chain-retry-'+uuid4().hex
    sent = []
    attempt = iter([Status(503), None, Status(503)])
    async def call(messages, kwargs):
        async with budget.nvidia_request(nvidia, messages, {}, kind='chat'):
            sent.append(nvidia)
            error = next(attempt)
            if error:
                raise error
        return AIMessage(content='nvidia answer')
    monkeypatch.setattr(llm, '_build', lambda model, *a, **k: SimpleNamespace(ainvoke=lambda messages, **kw: call(messages, kw)))
    async def scenario(cap):
        config = chain_config(chat_model_chain=f'nvidia:{nvidia}', chat_max_model_calls=cap)
        pool = await open(config, nvidia)
        with budget.chat_budget('retry-'+uuid4().hex, lambda *a, **k: None) as state:
            try:
                result = await llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')])
            except budget.ChatBudgetExceeded as error:
                result = error
            calls = state['calls']
        async with pool.acquire() as conn:
            rows = [(r['status'], r['provider_status']) for r in await conn.fetch(
                "select status,provider_status from chat_model_attempts where model=$1 and status!='cancelled' order by id", nvidia)]
        async with pool.acquire() as conn:
            await conn.execute('delete from chat_model_attempts where model=$1', nvidia)
        return result, calls, rows
    async def both():
        try:
            return await scenario(2), await scenario(1)
        finally:
            await close()
    (ok, ok_calls, ok_rows), (capped, capped_calls, capped_rows) = asyncio.run(both())
    assert ok.content == 'nvidia answer' and ok_calls == 2 and ok_rows == [('failed', 503), ('succeeded', None)]
    assert isinstance(capped, budget.ChatBudgetExceeded) and capped_calls == 1 and capped_rows == [('failed', 503)]
    assert sent == [nvidia, nvidia, nvidia], 'The capped turn sends no retry'


def test_nvidia_and_google_failures_keep_retry_after_for_the_chain():
    client = SimpleNamespace(_async_client=SimpleNamespace(last_response=SimpleNamespace(status=503, headers={'Retry-After': '4'})))
    error = Exception('[503] Service Unavailable PRIVATE')
    llm._nvidia_status(client, error)
    assert error.atlas_retry_after == 4.0 and llm.transport_retry_delay(error, llm.fallback_reason(error)) == 4.0
    google = Status(503)
    google.response = SimpleNamespace(headers={'Retry-After': '2'}, json=lambda: {})
    llm._detach_async_error_response(google)
    assert google.atlas_retry_after == 2.0


# Part 1(c): the Gemini route carries the application's original-page blocks as inline bytes.

def test_gemini_request_carries_original_page_bytes_for_pdf_and_image_pages():
    import base64
    from langchain_google_genai.chat_models import _convert_to_parts
    from app.services.document_visuals import _packet, visual_content
    pdf, png = b'%PDF-1.4 original page', b'\x89PNG\r\n\x1a\n-page'
    packets = [_packet(1, 'a'*64, 3, pdf, 'application/pdf', page_image=base64.b64encode(b'derived').decode()),
               _packet(2, 'b'*64, 1, png, 'image/png')]
    sent = llm.provider_messages('google_genai', [HumanMessage(content=[{'type': 'text', 'text': 'q'}, *visual_content(packets)])])
    parts = _convert_to_parts(sent[0].content, 'gemini-4-hydrogen')
    blobs = [(p.inline_data.mime_type, p.inline_data.data) for p in parts if p.inline_data]
    assert blobs == [('application/pdf', pdf), ('image/png', png)], 'Gemini gets the original page bytes, not the derived PNG'


def test_page_image_turn_falls_back_from_super_vl_to_visual_verified_hydrogen(members):
    from app.config import VISUAL_MODELS
    vl, hydrogen = 'nvidia/nemotron-3.5-super-vl-120b-a12b', 'gemini-4-hydrogen'
    seen = []
    async def answer(messages, kwargs):
        seen.append(messages)
        return AIMessage(content='visual answer')
    calls = members(chain_config(chat_model_chain=f'nvidia:{vl},google_genai:{hydrogen}', chat_visual_models=VISUAL_MODELS),
                    {vl: Status(503), hydrogen: answer})
    page = {'type': 'file', 'base64': 'iVBORw0K', 'mime_type': 'image/png'}
    messages = lambda: [HumanMessage(content=[{'type': 'text', 'text': 'q'}, dict(page)])]
    result, events = run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke(messages()))
    assert [m for m, _ in calls] == [vl, vl, hydrogen] and result.response_metadata['atlas_model'] == hydrogen
    assert not any(e['step'] == 'model_skipped' for e in events)
    assert seen[0][0].content[1] == page, 'Hydrogen receives the original page block'


def test_measured_timeout_defaults_and_env_example_agree():
    from pathlib import Path
    from app.config import Settings
    fields = Settings.model_fields
    assert fields['chat_fallback_timeout_seconds'].default == 30, 'Measured: max successful Super VL reply 27.3 s'
    assert fields['chat_generation_timeout_seconds'].default == 150
    example = (Path(__file__).resolve().parents[1] / '.env.example').read_text(encoding='utf-8').splitlines()
    values = {k.strip(): v.strip() for k, _, v in (line.lstrip('# ').partition('=') for line in example) if v.strip()}
    assert values['CHAT_GENERATION_TIMEOUT_SECONDS'] == '150'
    assert values.get('CHAT_FALLBACK_TIMEOUT_SECONDS', '30') == '30'


@pytest.mark.parametrize('visuals', [None, {'V1': {'id': 'V1', 'citation': 'PDF:7:p3:visual', 'document_id': 7, 'physical_page': 3,
                                                  'data': 'iVBORw0K', 'page_image': 'iVBORw0K', 'estimated_tokens': 32768, 'mime_type': 'image/png'}}])
def test_topic_budget_fits_two_attempts_and_backoff_per_fast_member(monkeypatch, visuals):
    """WP-12: page images never reach the topic check; it gets short page descriptions and the text budget."""
    t, generation = 30, 150
    seen, sent = [], []
    original = asyncio.wait_for
    async def capture(awaitable, timeout):
        seen.append(timeout)
        return await original(awaitable, timeout)
    class Model:
        async def ainvoke(self, messages, **kwargs):
            sent.append(messages[-1].content)
            return AIMessage(content='{"scope":"in_scope","intent":"ask","clarify":""}')
    monkeypatch.setattr(chat, 'get_settings', lambda: SimpleNamespace(chat_fallback_timeout_seconds=t, chat_generation_timeout_seconds=generation))
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: Model())
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Model())
    monkeypatch.setattr(chat, 'resilient', lambda m: m)
    monkeypatch.setattr(chat.asyncio, 'wait_for', capture)
    assert asyncio.run(chat._triage('How is firmware recovered?', visuals=visuals))['scope'] == 'in_scope'
    # 3 s is the production maximum of llm._RETRY_BACKOFF (conftest zeroes it for speed).
    assert seen == [2 * (2 * t + 3) + 20], 'Two fast members, each two attempts and one backoff'
    assert isinstance(sent[0], str) and 'iVBORw0K' not in sent[0] and 'estimated_tokens' not in sent[0]
    if visuals:
        assert json.loads(sent[0].split('\n', 1)[1])['selected_pages'] == [{'citation': 'PDF:7:p3:visual', 'document_id': 7, 'physical_page': 3}]
