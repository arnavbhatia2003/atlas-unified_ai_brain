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
def test_availability_failure_moves_to_the_next_model_once(members, error, reason):
    calls = members(chain_config(), {'first': error, 'second': 'answer', 'third': 'unused'})
    result, events = run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')]))
    assert [model for model, _ in calls] == ['first', 'second']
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
    assert [m for m, _ in calls] == ['super-vl', 'gemma', 'gemini-4-hydrogen']
    assert result.content == 'hydrogen answer' and result.response_metadata['atlas_model'] == 'gemini-4-hydrogen'
    retired = [e for e in events if e['step'] == 'model_retired']
    assert [(e['model'], e['provider'], e['status']) for e in retired] == [('gemma', 'nvidia', 410)]
    assert 'PRIVATE' not in json.dumps(events)
    calls.clear()
    result, events = run_in_budget(chain)
    assert [m for m, _ in calls] == ['super-vl', 'gemini-4-hydrogen'], 'A retired model gets no call in later turns'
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
    assert raised.value.status_code == 503 and [m for m, _ in calls] == ['first', 'second', 'third']


def test_google_member_gets_the_canonical_schema_in_native_form(members):
    calls = members(chain_config(), {'first': Status(503), 'lite': 'ok'})
    kwargs = llm.structured_output_kwargs('Intent', {'type': 'object', 'properties': {'a': {'type': 'array', 'maxItems': 2}}})
    run_in_budget(lambda: llm.ModelChain('fast', 0.0, llm._LIMITS, None).ainvoke([HumanMessage(content='q')], **kwargs))
    assert 'response_format' in calls[0][1] and 'response_format' not in calls[1][1]
    assert calls[1][1]['response_mime_type'] == 'application/json' and 'maxItems' not in json.dumps(calls[1][1]['response_json_schema'])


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
    assert [m for m, _ in calls] == ['first', 'second'] and ''.join(c.content for c in chunks) == 'Part two'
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
    assert attempts == ['google'] and result.response_metadata['atlas_model'] == 'first'
    assert [m for m, _ in calls] == ['lite', 'first']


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
    assert result['scope'] == 'in_scope' and [m for m, _ in calls] == ['first', 'lite']
    assert [(e['model'], e['reason']) for e in events if e['step'] == 'model_fallback'] == [('first', 'timeout')]


def test_topic_check_fails_guarded_when_every_fast_member_is_slow(monkeypatch, members):
    calls = members(chain_config(), {'first': hang, 'lite': hang})
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: llm.ModelChain('fast', 0.0, llm._LIMITS, None))
    started = time.monotonic()
    result, _ = run_in_budget(lambda: chat._triage('How is firmware recovered?'))
    assert result['scope'] == 'unavailable' and result['error_type'] == 'TimeoutError'
    assert [m for m, _ in calls] == ['first', 'lite'] and time.monotonic() - started < 2, 'The last member is bounded too'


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
        evidence = {'at_risk': [{'asset': 'test', 'rule': 'R1'}], 'observed_failures': [{'citation': 'INC-1', 'detail': 'Alarm'}]}
        run_in_budget(lambda: module._default_reason('Analyze', evidence))
    finally:
        llm.get_answer_model.cache_clear(); llm.get_fast_chat_model.cache_clear()
    assert [m for m, _ in calls] == ['first', 'second'], 'The fast-only fallback must not write report text'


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
