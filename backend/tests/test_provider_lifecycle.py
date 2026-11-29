"""Provider lifecycle and waiting (WP-06): Ultra member, preflight, waiting, credential rejection. Offline; no hosted calls."""
import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import asyncpg
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.config import VISUAL_MODELS, Settings, chat_chain, get_settings, visual_models
from app.services import chat_budget as budget
from app.services import llm, model_preflight
from app.services.document_jobs import HANDLERS, RunWaiting
from test_model_chain import Status, chain_config, members, run_in_budget  # noqa: F401 - members is a fixture
from test_runs import _events, _is, _until, runs  # noqa: F401 - runs is a fixture
from test_setup import mocked_lists, preflight_settings

ULTRA = 'nvidia/nemotron-3-ultra-550b-a55b'
VL = 'nvidia/nemotron-3.5-super-vl-120b-a12b'
HYDROGEN = 'gemini-4-hydrogen'
LITE = 'gemini-3.5-flash-lite'
PAGE = {'type': 'file', 'base64': 'iVBORw0K', 'mime_type': 'image/png'}


def text():
    return [HumanMessage(content='q')]


def page():
    return [HumanMessage(content=[{'type': 'text', 'text': 'q'}, dict(PAGE)])]


def test_ultra_is_the_last_text_only_answer_member_with_thinking_on(monkeypatch):
    settings = Settings(DATABASE_URL='postgresql://local', _env_file=None)
    answer = chat_chain(settings, 'answer')
    assert answer == [('nvidia', VL), ('google_genai', HYDROGEN), ('nvidia', ULTRA)], 'Ultra is appended after Hydrogen'
    assert ULTRA not in {m for _, m in chat_chain(settings, 'fast')} and ULTRA not in visual_models(settings)
    assert 'gemini-3.8-flash' not in VISUAL_MODELS.split(','), 'It timed out on every recorded call'
    with pytest.raises(ValueError, match='answer-role members'):
        Settings(DATABASE_URL='postgresql://local', _env_file=None, CHAT_FAST_MODEL_CHAIN=f'nvidia:{VL},nvidia:{ULTRA}')
    monkeypatch.setattr(llm, 'get_settings', lambda: settings)
    monkeypatch.setattr(llm, 'ChatNVIDIA', lambda **kwargs: kwargs)
    monkeypatch.setattr(llm, 'get_rate_limiter', lambda: None)
    assert llm._build(ULTRA, 0, 4096, provider='nvidia')['model_kwargs'] == {'chat_template_kwargs': {'enable_thinking': True}}
    assert llm._build(VL, 0, 4096, provider='nvidia')['model_kwargs'] == {'chat_template_kwargs': {'enable_thinking': False}}


def test_visual_turns_and_the_fast_role_never_reach_ultra(members):
    defaults = Settings(DATABASE_URL='postgresql://local', _env_file=None)
    config = chain_config(chat_model_chain=defaults.chat_model_chain, chat_fast_model_chain=defaults.chat_fast_model_chain,
                          chat_visual_models=defaults.chat_visual_models)
    calls = members(config, {VL: Status(503), HYDROGEN: Status(503), ULTRA: 'text answer', LITE: 'check'})
    answer = lambda messages: lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke(messages)
    with pytest.raises(Status):
        run_in_budget(answer(page()))
    assert [m for m, _ in calls] == [VL, VL, HYDROGEN, HYDROGEN], 'A visual turn ends at the last visual member'
    calls.clear()
    result, _ = run_in_budget(answer(text()))
    assert result.response_metadata['atlas_model'] == ULTRA and [m for m, _ in calls][-1] == ULTRA
    calls.clear()
    result, _ = run_in_budget(lambda: llm.ModelChain('fast', 0.0, llm._LIMITS, None).ainvoke(text()))
    assert result.content == 'check' and ULTRA not in [m for m, _ in calls]


@pytest.fixture
def ledger(monkeypatch):
    """A Google-only chain on the test database; NVIDIA rows would cool every NVIDIA model in other tests."""
    tag = uuid4().hex[:8]
    names = {k: f'{k}-{tag}' for k in ('a', 'b', 'c', 'd', 'e')}
    config = chain_config(chat_model_chain=f"google_genai:{names['a']},google_genai:{names['b']}",
                          chat_fast_model_chain=f"google_genai:{names['c']},google_genai:{names['e']}", gemini_fast_max_rpd=2)
    state = {}
    async def open_pool():
        state['pool'] = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=4)
        monkeypatch.setattr(budget, 'get_pool', lambda: state['pool'])
        return state['pool']
    async def close_pool():
        await state['pool'].execute('delete from chat_model_attempts where model=any($1::text[])', list(names.values()))
        await state['pool'].close()
    monkeypatch.setattr(budget, 'get_settings', lambda: config)
    return names, config, open_pool, close_pool


async def _row(pool, model, *, status='failed', provider_status=429, retry_after=None, age=timedelta(0)):
    await pool.execute("""insert into chat_model_attempts(run_id,model,status,reserved_tokens,provider_status,provider_retry_after,provider,pending,started_at,finished_at)
        values($1,$2,$3,10,$4,$5,'google_genai',false,now()-$6::interval,now()-$6::interval)""", 'wp06-'+uuid4().hex, model, status, provider_status, retry_after, age)


def _near(value, expected, seconds=15):
    return abs((value - expected).total_seconds()) < seconds


def test_resume_time_comes_from_retry_after_the_cooling_window_or_the_daily_window(ledger):
    names, config, open_pool, close_pool = ledger
    async def scenario():
        pool = await open_pool()
        try:
            now = datetime.now(timezone.utc)
            await _row(pool, names['a'], retry_after=90)
            await _row(pool, names['b'], age=timedelta(seconds=30))  # No Retry-After: a 60-second pause.
            for age in (23, 22, 1):  # Three counted calls against a daily cap of two.
                await _row(pool, names['c'], status='succeeded', provider_status=None, age=timedelta(hours=age))
            await _row(pool, names['e'], retry_after=1, age=timedelta(seconds=5))  # Its Retry-After has passed.
            kind, at = await budget.capacity_resume_at([('google_genai', names['a'])])
            assert kind == 'known' and _near(at, now + timedelta(seconds=90))
            kind, at = await budget.capacity_resume_at([('google_genai', names['b'])])
            assert kind == 'known' and _near(at, now + timedelta(seconds=30), 3)
            kind, at = await budget.capacity_resume_at([('google_genai', names['c'])])
            assert kind == 'known' and _near(at, now + timedelta(hours=2)), 'The cap frees when the second-oldest call leaves the window'
            kind, at = await budget.capacity_resume_at([('google_genai', names['b']), ('google_genai', names['a'])])
            assert _near(at, now + timedelta(seconds=30), 3), 'The earliest member decides'
            assert await budget.capacity_resume_at([('google_genai', names['d'])]) == ('ready', None)
            assert await budget.capacity_resume_at([('google_genai', names['e'])]) == ('ready', None)
            assert await budget.capacity_resume_at([]) == ('unknown', None)
            with budget.chat_budget('wp06-'+uuid4().hex, lambda *a, **k: None):
                planned = await budget._reserve_calls([(names['e'], text(), {}, 64)])
                await budget._release_unstarted(planned)  # Admission also ends the cooldown at Retry-After.
        finally:
            await close_pool()
    asyncio.run(scenario())


def test_nvidia_429_without_retry_after_pauses_five_seconds_doubling_to_one_minute(ledger):
    """29 November user decision: NVIDIA's limit is per minute, so its unknown cooldown is a short backoff."""
    names, config, open_pool, close_pool = ledger
    run = 'wp23-nvidia-' + uuid4().hex
    model = 'nvidia-backoff-' + uuid4().hex[:8]
    async def row(status='failed', provider_status=429, retry_after=None, age=timedelta(0)):
        await pool.execute("""insert into chat_model_attempts(run_id,model,status,reserved_tokens,provider_status,provider_retry_after,provider,pending,started_at,finished_at)
            values($1,$2,$3,10,$4,$5,'nvidia',false,now()-$6::interval,now()-$6::interval)""", run, model, status, provider_status, retry_after, age)
    async def resume():
        return await budget.capacity_resume_at([('nvidia', model)])
    async def reset():
        await pool.execute('delete from chat_model_attempts where run_id=$1', run)
        await row('succeeded', None, age=timedelta(hours=3))  # Earlier NVIDIA rows in this database do not join the streak.
    async def scenario():
        nonlocal pool
        pool = await open_pool()
        try:
            await reset()
            await row()
            kind, at = await resume()
            assert kind == 'known' and _near(at, datetime.now(timezone.utc) + timedelta(seconds=5), 2), 'First 429: 5 seconds'
            await row()
            assert _near((await resume())[1], datetime.now(timezone.utc) + timedelta(seconds=10), 2), 'Second consecutive 429: doubled'
            for _ in range(5):
                await row()
            assert _near((await resume())[1], datetime.now(timezone.utc) + timedelta(seconds=60), 2), 'Seventh consecutive 429: capped at 60 seconds'
            await reset()
            for _ in range(6):
                await row(age=timedelta(hours=2))
            assert await resume() == ('ready', None), 'A 2-hour-old 429 without Retry-After no longer blocks NVIDIA'
            await row(age=timedelta(seconds=30))
            assert _near((await resume())[1], datetime.now(timezone.utc) + timedelta(seconds=30), 2), 'The streak continues without a success (capped 60 s)'
            await reset()
            for _ in range(7):
                await row(age=timedelta(hours=2))
            await row('succeeded', None, age=timedelta(hours=1))
            await row()
            assert _near((await resume())[1], datetime.now(timezone.utc) + timedelta(seconds=5), 2), 'A success resets the pause'
            await reset()
            await row(retry_after=30)
            assert _near((await resume())[1], datetime.now(timezone.utc) + timedelta(seconds=30), 5), 'Retry-After wins over the 5-second pause'
            await row(retry_after=7200)
            assert _near((await resume())[1], datetime.now(timezone.utc) + timedelta(hours=2)), 'Retry-After wins over the 60-second cap'
            google = names['a']
            await _row(pool, google, age=timedelta(seconds=20))
            kind, at = await budget.capacity_resume_at([('google_genai', google)])
            assert _near(at, datetime.now(timezone.utc) + timedelta(seconds=40), 2), 'A Google 429 without Retry-After pauses 60 seconds'
        finally:
            await pool.execute('delete from chat_model_attempts where run_id=$1', run)
            await close_pool()
    pool = None
    asyncio.run(scenario())


def _chain_run(config_names, outcomes, members, max_wait, events):
    names, config = config_names
    calls = members(config, outcomes)
    async def scenario():
        with budget.chat_budget('wp06-'+uuid4().hex, lambda step, message, **data: events.append({'step': step, **data}), max_wait=max_wait):
            return await llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke(text())
    return calls, scenario


def test_background_runs_raise_waiting_and_answer_runs_wait_in_place(ledger, members, monkeypatch):
    monkeypatch.setattr(llm, '_RATE_BACKOFF', (0.01, 0.01, 0.01))  # Retries inside the pause are refused locally.
    names, config, open_pool, close_pool = ledger
    a, b = names['a'], names['b']
    async def scenario():
        pool = await open_pool()
        try:
            await _row(pool, a, retry_after=90)
            await _row(pool, b, retry_after=120)
            events = []
            calls, run = _chain_run((names, config), {a: Status(429), b: Status(429)}, members, 0, events)
            with pytest.raises(RunWaiting) as waiting:
                await run()
            # The new 429 rows pause for 60 s at most, so they decide the resume time before the 90 s Retry-After.
            assert datetime.now(timezone.utc) < waiting.value.resume_at <= datetime.now(timezone.utc) + timedelta(seconds=91) and 'background' in waiting.value.reason
            assert [m for m, _ in calls] == [a] * 4 + [b] * 4, 'Each 429 member gets three same-model retries before the next'
            # An answer run whose capacity returns within CHAT_MAX_WAIT_SECONDS waits with a countdown, then answers.
            await pool.execute('delete from chat_model_attempts where model=any($1::text[])', [a, b])
            await _row(pool, a, retry_after=1)
            await _row(pool, b, retry_after=1)
            outcomes = {a: Status(429), b: Status(429)}
            events = []
            calls, run = _chain_run((names, config), outcomes, members, 120, events)
            async def recovered(messages, kwargs):
                return AIMessage(content='answer after the wait')
            async def first_then_recover():
                await asyncio.sleep(0.2)
                outcomes[a] = recovered
            asyncio.create_task(first_then_recover())
            result = await run()
            assert result.content == 'answer after the wait'
            countdown = [e for e in events if e['step'] == 'waiting']
            assert countdown and countdown[0]['seconds'] >= 1 and countdown[0]['resume_at'] > 0
        finally:
            await close_pool()
    asyncio.run(scenario())


def test_every_member_retired_waits_with_an_unknown_reset(members, monkeypatch):
    config = chain_config()
    calls = members(config, {'first': Status(410), 'second': Status(404), 'third': Status(410)})
    async def scenario():
        with budget.chat_budget('wp06-'+uuid4().hex, lambda *a, **k: None, max_wait=0):
            return await llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke(text())
    with pytest.raises(RunWaiting) as waiting:
        asyncio.run(scenario())
    assert waiting.value.resume_at is None and 'unknown' in waiting.value.reason
    with pytest.raises(llm.ModelsRetired):  # Outside a durable run the failure stays immediate.
        run_in_budget(lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke(text()))


def test_an_answer_run_beyond_the_in_place_wait_finishes_in_the_background(runs, ledger, members, monkeypatch):
    from app.workflows.base import run_durable
    monkeypatch.setattr(llm, '_RATE_BACKOFF', (0.01, 0.01, 0.01))
    names, config, open_pool, close_pool = ledger
    a, b = names['a'], names['b']
    outcomes = {a: Status(429), b: Status(429)}
    members(config, outcomes)
    async def events():
        result = await llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke(text())
        yield {'step': 'complete', 'message': result.content}
    async def handler(row, emit):
        return await run_durable(row, emit, events())
    monkeypatch.setitem(HANDLERS, 'test_answer', ('answer', handler))
    async def scenario():
        await open_pool()
        async with runs() as (registry, pool, tag):
            try:
                await _row(pool, a, retry_after=600)  # Beyond the default 120 s in-place wait.
                await _row(pool, b, retry_after=600)
                run = await registry.start('test_answer', f'wait {tag}', [])
                await _until(lambda: _is(pool, run['job_id'], 'waiting'))
                resume = await pool.fetchval('select resume_at from runs where id=$1', run['job_id'])
                assert datetime.now(timezone.utc) < resume <= datetime.now(timezone.utc) + timedelta(seconds=601)
                # Capacity returns: the cooldown ends and the provider answers.
                await pool.execute('delete from chat_model_attempts where model=any($1::text[])', [a, b])
                async def answer(messages, kwargs):
                    return AIMessage(content='background answer')
                outcomes[a] = answer
                await pool.execute('update runs set resume_at=now() where id=$1', run['job_id'])
                await _until(lambda: _is(pool, run['job_id'], 'done'), 8)
                steps = [e for _, e in await _events(registry, run['job_id'])]
                assert any(e['step'] == 'waiting' and e.get('resume_at') for e in steps)
                assert any(e['step'] == 'complete' and e['message'] == 'background answer' for e in steps)
            finally:
                await close_pool()
    asyncio.run(scenario())


def test_unknown_reset_polls_every_15_minutes_then_fails_after_6_hours(runs, monkeypatch):
    async def handler(row, emit):
        raise RunWaiting(None, 'Every answer-role model is retired')
    monkeypatch.setitem(HANDLERS, 'test_answer', ('answer', handler))
    async def scenario():
        async with runs() as (registry, pool, tag):
            run = await registry.start('test_answer', f'unknown {tag}', [])
            await _until(lambda: _is(pool, run['job_id'], 'waiting'))
            row = await pool.fetchrow('select resume_at,waiting_since from runs where id=$1', run['job_id'])
            assert _near(row['resume_at'], datetime.now(timezone.utc) + timedelta(minutes=15)) and row['waiting_since']
            await pool.execute("update runs set waiting_since=now()-interval '7 hours',resume_at=now() where id=$1", run['job_id'])
            await _until(lambda: _is(pool, run['job_id'], 'error'), 8)
            steps = [e for _, e in await _events(registry, run['job_id'])]
            assert any(e['step'] == 'error' and '6 hours' in e['message'] for e in steps)
    asyncio.run(scenario())


def test_credential_rejection_stops_that_provider_until_restart(members):
    calls = members(chain_config(), {'first': Status(401), 'second': 'unused', 'third': 'google answer'})
    chain = lambda: llm.ModelChain('answer', 0.0, llm._LIMITS, None).ainvoke(text())
    run_in_budget(chain)
    assert calls[0][0] == 'first' and [m for m, _ in calls].count('first') == 1, 'No retry storm'
    assert llm.credential_rejected == {'nvidia': 401}
    calls.clear()
    result, events = run_in_budget(chain)
    assert [m for m, _ in calls] == ['third'] and result.content == 'google answer'
    assert {(e['model'], e['reason']) for e in events if e['step'] == 'model_skipped'} == {('first', 'credential_rejected'), ('second', 'credential_rejected')}
    # Admission refuses the provider's embeddings and reranks too, without blocking the rest of the operation.
    async def embedding():
        with budget.chat_budget('wp06-'+uuid4().hex, lambda *a, **k: None) as state:
            with pytest.raises(budget.ModelUnavailable, match='credential was rejected'):
                await budget._admit_call('embed', [], {'query': 'q'}, 0, provider='nvidia', kind='embedding')
            assert not state['blocked'] and state['calls'] == 0
    asyncio.run(embedding())
    health = model_preflight.summary()
    assert health['ok'] is False and health['credential_rejected'] == {'nvidia': 401}


def test_preflight_reports_retired_members_refreshes_and_flags_rejected_list_keys(monkeypatch):
    import httpx
    preflight, _ = mocked_lists(monkeypatch, {'nvidia': {'super', 'embed', 'rerank'}, 'google_genai': {'hydrogen', 'lite'}})
    asyncio.run(preflight.check_models(preflight_settings()))
    assert preflight.summary()['ok'] is True
    llm._retired[('nvidia', 'super')] = 410
    assert preflight.summary()['ok'] is False and preflight.summary()['retired'] == [{'provider': 'nvidia', 'model': 'super', 'status': 410}]
    rejected = httpx.HTTPStatusError('401', request=httpx.Request('GET', 'https://example.invalid'), response=httpx.Response(401))
    preflight, _ = mocked_lists(monkeypatch, {'nvidia': rejected, 'google_genai': {'hydrogen', 'lite'}})
    asyncio.run(preflight.check_models(preflight_settings()))
    assert llm.credential_rejected == {'nvidia': 401} and preflight.summary()['unchecked'] == {'nvidia': 'HTTPStatusError HTTP 401'}
    checks = []
    async def check():
        checks.append(1)
        if len(checks) == 3:
            raise asyncio.CancelledError  # Shutdown cancels the refresher.
        raise model_preflight.ModelRoleMissing('every answer model missing')
    monkeypatch.setattr(model_preflight, 'check_models', check)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(model_preflight.refresh_every(0.01))
    assert len(checks) == 3, 'A later failure is a health warning, never a shutdown'
    assert model_preflight.REFRESH_SECONDS == 6 * 3600


def test_retired_embedding_and_rejected_credentials_raise_alerts():
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url)
        model = 'embed-'+uuid4().hex
        try:
            await conn.execute("""insert into chat_model_attempts(run_id,model,status,reserved_tokens,provider_status,provider,kind,pending)
                values('wp06',$1,'failed',10,410,'nvidia','embedding',false),('wp06',$2,'failed',10,401,'google_genai','chat',false)""", model, 'key-'+model)
            alerts = await budget.operational_alerts(conn)
        finally:
            await conn.execute('delete from chat_model_attempts where model=any($1::text[])', [model, 'key-'+model])
            await conn.close()
        assert {'kind': 'model_retired', 'provider': 'nvidia', 'model': model, 'status': 410, 'inference_kind': 'embedding'} in alerts
        assert {'kind': 'credential_rejected', 'provider': 'google_genai', 'model': 'key-'+model, 'status': 401} in alerts
    asyncio.run(scenario())


def test_page_checks_use_the_fast_role_with_flash_lite_as_visual_fallback(monkeypatch):
    from app.services.document_visuals import _packet
    from app.workflows import chat
    answer, fast = object(), object()
    monkeypatch.setattr(chat, 'get_answer_model', lambda: answer)
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: fast)
    page = _packet(1, 'a'*64, 1, b'%PDF-page', 'application/pdf')
    support = {'kind': 'visual', **{k: page[k] for k in ('citation', 'source_sha256', 'payload_sha256', 'physical_page')}}
    requests, _ = chat._prepare_claim_checks([{'text': 'A relation.', 'support': [support]}], {}, 'Which way?', {page['id']: page})
    assert requests and all(r[0] is fast for r in requests)
    assert {VL, LITE} <= set(VISUAL_MODELS.split(',')), 'Both fast members carry page images'


def test_a_wait_inside_parallel_source_checks_suspends_the_run():
    from app.workflows import chat
    class Waiting:
        model, max_tokens = 'm', 64
        async def ainvoke(self, messages, **kwargs):
            raise RunWaiting(None, 'cooling')
    with pytest.raises(RunWaiting):
        asyncio.run(chat._run_source_requests([(Waiting(), text(), {}, 'ClaimSupport')]))
