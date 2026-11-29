"""Application-owned provider admission; other clients' account usage is unknown."""
from __future__ import annotations

import base64
import asyncio
import math
import json
import time
from contextlib import aclosing, asynccontextmanager, contextmanager
from contextvars import ContextVar
from functools import partial, wraps
from uuid import uuid4

from app.config import gemini_daily_limit, get_settings, has_fallback, model_provider
from app.db import get_pool
from app.services.rate_limit import gemini_requests_per_minute

_current = ContextVar('chat_budget', default=None)
_planned = ContextVar('planned_google_call', default=None)
_coverage_model = ContextVar('coverage_review_model', default=None)
# Set by a model chain while a later member could still take the call.
_fallback_pending = ContextVar('model_fallback_pending', default=False)


class ChatBudgetExceeded(RuntimeError):
    pass


class ModelUnavailable(ChatBudgetExceeded):
    """A 429 cooldown or spent daily cap refused one model; a later chain member may run."""


@contextmanager
def fallback_pending(value):
    token = _fallback_pending.set(value)
    try:
        yield
    finally:
        _fallback_pending.reset(token)


# A non-final chain member's fallback clock. It covers only the dispatched provider call: local limiter and ledger
# admission wait under the operation deadline instead, so slow admission can never select another provider.
_dispatch = ContextVar('provider_dispatch_timeout', default=None)


@asynccontextmanager
async def dispatch_timeout(seconds):
    async with asyncio.timeout(None) as timer:
        token = _dispatch.set((timer, seconds) if seconds else None)
        try:
            yield
        finally:
            _dispatch.reset(token)


def dispatch_started():
    """Start the fallback clock once admission has succeeded and the provider request is about to be sent."""
    pending = _dispatch.get()
    if pending and pending[0].when() is None:
        pending[0].reschedule(asyncio.get_running_loop().time() + pending[1])


def _dispatch_finished():
    pending = _dispatch.get()
    if pending:
        pending[0].reschedule(None)  # Post-response ledger bookkeeping is not provider time.


def operation_seconds_left():
    """Seconds before the active operation deadline; None outside an operation budget."""
    state = _current.get()
    return None if state is None else state['deadline'] - time.monotonic()


def notify(step, message, **data):
    state = _current.get()
    if state is not None:
        state['notify'](step, message, **data)


def _budget_state(run_id, notify, persistent=False, max_wait=None, max_calls=None, max_tokens=None, timeout=None, item=None):
    return {'run_id':str(run_id), 'calls':0, 'tokens':0, 'reservations':{}, 'notify':notify, 'blocked':False,
                          'persistent':persistent, 'max_wait':max_wait, 'waited':0.0, 'item':item,
                          'max_calls':max_calls, 'max_tokens':max_tokens,
                          'loop':asyncio.get_running_loop(),
                          'deadline':time.monotonic()+(timeout or getattr(get_settings(),'chat_timeout_seconds',360))}


@contextmanager
def chat_budget(run_id, notify, *, persistent=False, max_wait=None, max_calls=None, max_tokens=None, timeout=None, item=None):
    """Share operation caps; recovered upload jobs also retain prior run usage.

    max_wait (seconds) gives a durable run waiting semantics when every chain member lacks capacity:
    it waits in place up to max_wait, then raises RunWaiting. None keeps the immediate failure.
    max_calls, max_tokens and timeout replace the CHAT_* caps; item scopes retained usage to one upload stage."""
    state = _budget_state(run_id, notify, persistent, max_wait, max_calls, max_tokens, timeout, item)
    token = _current.set(state)
    try:
        yield state
    finally:
        state['blocked']=True  # A cancelled worker thread must not start another batch after this turn ends.
        state['deadline']=0
        for id in list(state.get('attempt_traces',{})):
            _finish_attempt_trace(state,id,'operation_ended')
        _current.reset(token)


def budget_run_id():
    state = _current.get()
    if state is None:
        raise RuntimeError('No active workflow budget')
    return state['run_id']


def calls_left():
    """Model calls this operation may still reserve, or None outside a budget."""
    state = _current.get()
    cap = state and (state.get('max_calls') or getattr(get_settings(), 'chat_max_model_calls', None))
    return None if not cap else cap - state['calls']


def budgeted_workflow(*, encode=None, stream_notify=None):
    """Guard standalone event streams; nested work keeps its parent's allowance."""
    def decorate(function):
        @wraps(function)
        async def guarded(*args,**kwargs):
            if _current.get() is not None:
                async with aclosing(function(*args,**kwargs)) as events:
                    async for event in events:
                        yield event
                return
            notices=[]
            run_id=str(uuid4())
            def notify(step,message,**data):
                event={'step':step,'message':message,'run_id':run_id,**data}
                notices.append(encode(event) if encode else event)
            state=_budget_state(run_id,partial(stream_notify,run_id=run_id) if stream_notify else notify)
            events=function(*args,**kwargs)
            try:
                async with asyncio.timeout_at(state['deadline']):
                    while True:
                        # Do not leave a ContextVar token active while yielding to another task.
                        token=_current.set(state)
                        try:
                            event=await anext(events)
                        except StopAsyncIteration:
                            break
                        finally:
                            _current.reset(token)
                        while notices:
                            yield notices.pop(0)
                        yield event
            except (ChatBudgetExceeded,TimeoutError) as error:
                notify('error',str(error) if isinstance(error,ChatBudgetExceeded) else 'The operation timed out. Saved sources remain available; an already sent provider request may still consume quota.',error_type=type(error).__name__)
            finally:
                state['blocked']=True
                state['deadline']=0
                for id in list(state.get('attempt_traces',{})):
                    _finish_attempt_trace(state,id,'operation_ended')
                token=_current.set(state)
                try:
                    await events.aclose()
                finally:
                    _current.reset(token)
            while notices:
                yield notices.pop(0)
        return guarded
    return decorate


def _estimate(messages, kwargs, output_limit):
    # Conservative byte-based admission, not provider tokenization or a bill estimate.
    size = 1024 + output_limit + len(json.dumps(kwargs, default=str).encode())
    for message in messages:
        content = message.content
        if isinstance(content, str):
            size += len(content.encode())
        else:
            for block in content:
                if isinstance(block, dict) and (block.get('source_type') == 'base64' or 'base64' in block):
                    allowance = block.get('extras',{}).get('atlas_estimated_tokens')
                    size += allowance if type(allowance) is int and allowance > 0 else len(base64.b64decode(block.get('base64',block.get('data','')), validate=True))
                else:
                    size += len(json.dumps(block, ensure_ascii=False).encode())
    return size


def _reject(state, reason):
    state['blocked'] = True
    state['notify']('budget_rejected',reason)
    raise ChatBudgetExceeded(reason)


def google_call_estimates(requests, *, provider='google_genai'):
    """provider=None estimates each request for its model's configured provider."""
    settings = get_settings() if provider is None else None
    def one(model,messages,kwargs,limit):
        google=(provider or model_provider(settings,model))=='google_genai'
        return _estimate(messages,{**kwargs,'max_retries':0} if google else kwargs,(limit or 4096) if google else limit or 0)
    return [one(*request) for request in requests]


@asynccontextmanager
async def keep_coverage_call(*models):
    """Check capacity for the minimum mandatory post-draft calls on each draft or transport attempt."""
    token = _coverage_model.set(tuple(m for m in models if m) or _coverage_model.get())
    try:
        yield
    finally:
        _coverage_model.reset(token)


# When a 429 row's cooldown ends. A structured Retry-After wins. An NVIDIA 429 without one pauses all NVIDIA models
# for 5 seconds, doubling per consecutive NVIDIA 429 since the last NVIDIA success, up to 60 seconds; a Google 429
# without one pauses its model for 60 seconds (29 Nov user decision: free tiers limit requests per minute, and
# llm.ModelChain retries the same model at about 5, 10 and 20 s before moving on).
NVIDIA_429_PAUSE_SECONDS, NVIDIA_429_MAX_PAUSE_SECONDS = 5, 60
_STREAK = ("(select count(*) from chat_model_attempts c429 where c429.provider='nvidia' and c429.provider_status=429"
           " and c429.id<=chat_model_attempts.id and c429.id>coalesce((select max(ok.id) from chat_model_attempts ok"
           " where ok.provider='nvidia' and ok.status='succeeded' and ok.id<chat_model_attempts.id),0))")
_COOL_END = ("(case when provider_retry_after is not null"
             " then coalesce(finished_at,started_at)+make_interval(secs=>provider_retry_after)"
             f" when provider='nvidia' then coalesce(finished_at,started_at)+make_interval(secs=>least({NVIDIA_429_MAX_PAUSE_SECONDS},"
             f" {NVIDIA_429_PAUSE_SECONDS}*power(2,least(16,{_STREAK}-1))))"
             " else coalesce(finished_at,started_at)+interval '60 seconds' end)")
_COOLING = f"provider_status=429 and {_COOL_END}>now()"
_COUNTED = "(status!='cancelled' or actual_tokens is distinct from 0)"


def _check_credential(state, provider, model):
    """A provider that answered HTTP 401/403 gets no further call until restart; the operation stays open."""
    from app.services.llm import credential_rejected
    if provider in credential_rejected:
        _skip_model(state, f'The {provider} credential was rejected (HTTP {credential_rejected[provider]}). No request was sent; replace the key and restart Atlas.', provider, model)


async def _reserve_calls(requests, estimates=None, *, provider='google_genai', kind='chat'):
    if provider not in ('google_genai','nvidia') or kind not in ('chat','embedding','rerank','parse','ocr','transcription'):
        raise ValueError('Unknown provider or inference kind')
    state = _current.get()
    _check_credential(state, provider, requests[0][0])
    settings = get_settings()
    values=google_call_estimates(requests,provider=provider)
    planned = [{'model':request[0],'provider':provider,'kind':kind,'estimated':value,'used':False} for request,value in zip(requests,values)]
    if estimates is not None:
        if len(estimates)!=len(planned) or any(type(value) is not int or value<p['estimated'] for p,value in zip(planned,estimates)):
            raise ValueError('Future call estimates must bound every prepared request')
        for p,value in zip(planned,estimates):
            p['estimated']=value
    reason = None
    max_calls = state.get('max_calls') or settings.chat_max_model_calls
    max_tokens = state.get('max_tokens') or settings.chat_max_estimated_tokens
    floor = _coverage_model.get() or ()
    required_calls = len(planned) + len(floor)
    if time.monotonic()>=state['deadline']:
        reason='The operation deadline has ended. No new provider request was sent.'
    elif floor and state['calls']+required_calls>max_calls:
        reason='The remaining model-call budget cannot fit a draft and its minimum mandatory claim and completeness checks. No new request was sent.'
    elif state['blocked'] or state['calls']+len(planned) > max_calls or state['tokens']+sum(p['estimated'] for p in planned) > max_tokens:
        reason = 'This operation reached its local model-call or estimated-token budget. Reduce the requested work; no new request was sent.'
    if reason is None:
        # Reserve turn capacity before yielding to concurrent admission tasks.
        state['calls'] += len(planned)
        state['tokens'] += sum(p['estimated'] for p in planned)
        async with get_pool().acquire() as conn, conn.transaction():
            await conn.execute('select pg_advisory_xact_lock(71920462)')
            if state['persistent']:
                previous=await conn.fetchrow("""select count(*) as calls,coalesce(sum(coalesce(actual_tokens,reserved_tokens)),0) as tokens
                    from chat_model_attempts where run_id=$1 and item is not distinct from $2 and (status!='cancelled' or actual_tokens is distinct from 0)""",state['run_id'],state.get('item'))
                if previous['calls']+required_calls>max_calls or previous['tokens']+sum(p['estimated'] for p in planned)>max_tokens:
                    reason='This upload job reached its retained model-call or estimated-token budget. Automatic recovery does not reset prior usage; inputs remain available for review and explicit retry.'
            models = dict.fromkeys(p['model'] for p in planned)
            if provider == 'google_genai':
                for model in floor:
                    if model_provider(settings, model) == 'google_genai':
                        models.setdefault(model)
            model_level = reason is None
            for model in models:
                if reason:
                    break
                own = [p for p in planned if p['model']==model]
                review_floor = floor.count(model)
                if provider=='google_genai':
                    daily = gemini_daily_limit(settings, model)
                else:
                    # Optional local allowance across all NVIDIA models; 0 leaves it off.
                    daily = getattr(settings, 'nvidia_max_rpd', 0) or None
                    if daily:
                        own, review_floor = planned, sum(model_provider(settings, m)=='nvidia' for m in floor)
                usage = await conn.fetchrow(f"""select count(*) filter(where status!='cancelled' or actual_tokens is distinct from 0) as daily,
                    bool_or({_COOLING}) as cooling
                    from chat_model_attempts where provider=$2 and (model=$1 or $2='nvidia') and started_at > now()-interval '24 hours'""", model,provider)
                if daily is not None and (daily <= 0 or usage['daily']+len(own)+review_floor > daily):
                    reason = 'The local rolling 24-hour allowance cannot fit the required calls. No new request was sent. Provider/project usage elsewhere is not known.'
                elif usage['cooling']:
                    reason = 'This provider/model returned HTTP 429. Local admission is paused until its Retry-After; without one, NVIDIA pauses 5 seconds (doubling per consecutive 429, at most 60 seconds) and a Google model 60 seconds. Check the provider quota/cooldown. No new key was used.'
                elif provider=='google_genai' and any(p['estimated']>settings.gemini_max_estimated_tpm for p in own):
                    reason = 'A required call exceeds the local estimated token-per-minute allowance. Select fewer passages/pages; no request from this plan was sent.'
                    model_level = False
                if reason:
                    break
            if reason is None:
                for p in planned:
                    p['id'] = await conn.fetchval("insert into chat_model_attempts(run_id,model,reserved_tokens,pending,provider,kind,item) values($1,$2,$3,true,$4,$5,$6) returning id",state['run_id'],p['model'],p['estimated'],provider,kind,state.get('item'))
        if reason is None:
            state['reservations'].update({p['id']:p['estimated'] for p in planned})
            return planned
        if model_level and _fallback_pending.get():
            state['calls'] -= len(planned)
            state['tokens'] -= sum(p['estimated'] for p in planned)
            _skip_model(state, reason, provider, planned[0]['model'])
    _reject(state, reason)


def _skip_model(state, reason, provider, model):
    """A model-scoped refusal while a later chain member remains; the operation stays open."""
    state['notify']('model_unavailable', f'{model} ({provider}) skipped: {reason}', provider=provider, model=model)
    raise ModelUnavailable(reason)


@contextmanager
def google_call_reservation(planned):
    token = _planned.set(planned)
    try:
        yield
    finally:
        _planned.reset(token)


@asynccontextmanager
async def google_call_group(requests, *, concurrency=3, estimates=None, reserved=None):
    """Reserve all required source calls before starting any; never-started work costs zero."""
    state = _current.get()
    settings = get_settings()
    providers=[model_provider(settings,r[0]) for r in requests]
    by_model = {model:sum(r[0]==model for r in requests) for model,*_ in requests}
    paced_seconds = (providers.count('nvidia')*60/settings.nvidia_max_rpm if 'nvidia' in providers else 0) + sum(count*60/gemini_requests_per_minute(settings, model)
                        for model,count in by_model.items() if model_provider(settings,model)=='google_genai')
    remaining = state['deadline']-time.monotonic() if state is not None else settings.chat_timeout_seconds
    if paced_seconds >= remaining:
        reason = 'The remaining question deadline cannot fit rate admission for all required source calls. Narrow the question or retry later; no request from this group was sent.'
        if state is not None:
            _reject(state,reason)
        raise ChatBudgetExceeded(reason)
    # One extra rolling minute lets admission wait for a window that earlier turn calls filled.
    seconds = min(remaining, 60+paced_seconds+math.ceil(len(requests)/concurrency)*settings.chat_generation_timeout_seconds)
    if state is None:
        yield [None]*len(requests), seconds
        return
    if reserved is not None:
        # None marks a call that admits itself through its fallback chain.
        tickets=[p for p in reserved if p is not None]
        if state['blocked'] or len(reserved)!=len(requests) or len({p['id'] for p in tickets})!=len(tickets) or any(
            p is not None and (p['used'] or p['provider']!=provider or p['kind']!='chat' or p['model']!=model or google_call_estimates([(model,messages,kwargs,limit)],provider=provider)[0]>p['estimated'])
            for p,provider,(model,messages,kwargs,limit) in zip(reserved,providers,requests)):
            _reject(state,'A source group no longer fits its reserved work plan. No call from this group was sent.')
        yield reserved,seconds
        return
    planned=[None]*len(requests)
    groups={}
    for i,provider in enumerate(providers):
        if provider!='fake':  # The test-only provider sends nothing, so it holds no provider reservation.
            groups.setdefault(provider,[]).append(i)
    done=[]
    try:
        with fallback_pending(all(has_fallback(settings,r[0]) for r in requests)):
            for provider,indexes in groups.items():
                got=await _reserve_calls([requests[i] for i in indexes],None if estimates is None else [estimates[i] for i in indexes],provider=provider)
                done+=got
                for i,p in zip(indexes,got):
                    planned[i]=p
    except ModelUnavailable:
        await _release_unstarted(done)
        done,planned=[],[None]*len(requests)
        state['notify']('model_group_fallback','A first-choice model is locally unavailable; each source call admits through its fallback chain',calls=len(requests))
    except BaseException:
        await _release_unstarted(done)
        raise
    else:
        state['notify']('model_group_admitted','All required source calls reserved before provider work',
                        provider=providers[0] if len(groups)==1 else 'mixed',calls=len(done),estimated_tokens=sum(p['estimated'] for p in done),seconds=round(seconds,3))
    try:
        yield planned, seconds
    finally:
        await _release_unstarted(done)


async def _release_unstarted(planned):
    state=_current.get()
    unused=[p for p in planned if not p['used']]
    if not unused:
        return
    try:
        async with get_pool().acquire() as conn:
            await conn.execute("update chat_model_attempts set status='cancelled',actual_tokens=0,finished_at=now() where id=any($1::bigint[])", [p['id'] for p in unused])
    except Exception:
        state['notify']('budget_retained','Could not release never-started source-call reservations; conservative counters remain')
    else:
        for p in unused:
            state['calls']-=1
            state['tokens']-=state['reservations'].pop(p['id'])
        state['notify']('model_group_released','Released reservations for source calls never started',calls=len(unused))


async def admit_google_call(model, messages, kwargs, output_limit):
    return await _admit_call(model,messages,kwargs,output_limit)


async def _admit_call(model,messages,kwargs,output_limit,*,provider='google_genai',kind='chat'):
    state = _current.get()
    if state is None:
        dispatch_started()
        return None  # Explicit standalone evaluations own a separate declared budget.
    _check_credential(state, provider, model)
    p = _planned.get()
    if p is not None and (p['provider']!=provider or p['kind']!=kind or p['model']!=model):
        p=None  # A fallback model admits its own call; the unused ticket is released with its group.
    own=p is None or p['used']
    if own:
        p=(await _reserve_calls([(model,messages,kwargs,output_limit)],provider=provider,kind=kind))[0]
    try:
        settings = get_settings()
        rpm = settings.nvidia_max_rpm if provider == 'nvidia' else gemini_requests_per_minute(settings, model)
        estimated=_estimate(messages,kwargs,(output_limit or 4096) if provider=='google_genai' else output_limit or 0)
        if (state['blocked'] and not own) or model!=p['model'] or estimated>p['estimated']:
            _reject(state,'The source request no longer fits its reserved model/input budget. No request was sent.')
        p['used'] = True
        while True:
            async with get_pool().acquire() as conn, conn.transaction():
                await conn.execute('select pg_advisory_xact_lock(71920462)')
                usage = await conn.fetchrow(f"""select
                    count(*) filter(where not pending and started_at>statement_timestamp()-interval '1 minute'
                        and id!=$2 and (status!='cancelled' or actual_tokens is distinct from 0)) as minute_calls,
                    coalesce(sum(coalesce(actual_tokens,reserved_tokens)) filter(where not pending
                        and started_at>statement_timestamp()-interval '1 minute' and id!=$2),0) as minute_tokens,
                    extract(epoch from min(started_at) filter(where not pending and started_at>statement_timestamp()-interval '1 minute' and id!=$2)
                        + interval '1 minute' - statement_timestamp()) as next_slot,
                    bool_or({_COOLING}) as cooling from chat_model_attempts
                    where provider=$3 and (model=$1 or $3='nvidia') and started_at>statement_timestamp()-interval '24 hours'""",model,p['id'],provider)
                if time.monotonic()>=state['deadline']:
                    _reject(state,'The operation deadline has ended. No new provider request was sent.')
                if usage['cooling'] and _fallback_pending.get():
                    _skip_model(state,'This provider/model returned HTTP 429 and its cooldown has not ended. No request was sent; no new key was used.',provider,model)
                if usage['cooling']:
                    _reject(state,'Reserved source call paused by a provider 429. No request was sent; retry later without changing keys.')
                full = usage['minute_calls'] >= max(1, math.floor(rpm)) or (
                    provider=='google_genai' and usage['minute_tokens']+estimated>settings.gemini_max_estimated_tpm)
                if not full:
                    await conn.execute('update chat_model_attempts set pending=false,started_at=statement_timestamp(),reserved_tokens=$2 where id=$1',p['id'],estimated)
                    break
            # Local pacing waits for the oldest call to leave the rolling minute, under the operation deadline only:
            # the fallback clock has not started, so a wait never becomes a provider timeout or selects another model.
            wait = max(0.05, float(usage['next_slot'] or 0) + 0.05)
            if time.monotonic()+wait >= state['deadline']:
                _reject(state,'The local rolling one-minute request allowance is full and its next slot falls after the operation deadline. No request was sent; retry later.')
            state['notify']('admission_wait',f'{model}: waiting {wait:.1f} s for the local one-minute request allowance',provider=provider,kind=kind,model=model,seconds=round(wait,3))
            await asyncio.sleep(wait)
        if time.monotonic()>=state['deadline']:
            _reject(state,'The operation deadline has ended. No new provider request was sent.')
        if state['tokens']-p['estimated']+estimated>(state.get('max_tokens') or settings.chat_max_estimated_tokens):
            _reject(state,'Reported usage leaves insufficient room in this operation’s estimated-token budget. No new request was sent; narrow the question or upload.')
        state['tokens']+=estimated-p['estimated']
        state['reservations'][p['id']]=estimated
        p['estimated']=estimated
    except BaseException:
        p['used'] = False  # No provider work can start until admission returns.
        if own:
            await _release_unstarted([p])
        raise
    span_id=_start_attempt_trace(state,p['id'],model,provider,kind)
    state['notify']('model_attempt',f'{model}: starting admitted application attempt',provider=provider,kind=kind,model=model,attempt_id=p['id'],estimated_tokens=p['estimated'],trace_span_id=span_id)
    dispatch_started()
    return p['id']


def _start_attempt_trace(state,id,model,provider,kind):
    from langsmith import run_helpers,run_trees,utils
    enabled=utils.tracing_is_enabled()
    if not enabled:
        return None
    metadata={'atlas_run_id':state['run_id'],'atlas_attempt_id':id,'model':model,'provider':provider,'kind':kind}
    try:
        parent=run_trees.RunTree.from_runnable_config(None) or run_helpers.get_current_run_tree()
        # Keep token/cost aggregation on the enclosing LangChain model span.
        options={'name':'Atlas inference attempt','run_type':'chain','inputs':{}}
        span=parent.create_child(**options) if parent else run_trees.RunTree(**options)
        span.extra={'metadata':metadata}
        if enabled is True:
            span.post()
        state.setdefault('attempt_traces',{})[id]=(span,enabled is True)
        return str(span.id)
    except Exception as error:
        import logging
        logging.getLogger(__name__).warning('Attempt trace unavailable (%s)',type(error).__name__)
        return None


def _finish_attempt_trace(state,id,status,usage=None,provider_status=None,retry_after=None):
    entry=state.get('attempt_traces',{}).pop(id,None) if state else None
    if entry is None:
        return
    span,export=entry
    counts={key:value for key,value in (usage or {}).items() if key in ('input_tokens','output_tokens','total_tokens') and type(value) is int and value>=0}
    outputs={'status':status,'provider_status':provider_status,'retry_after_seconds':retry_after,'usage':counts or None}
    try:
        span.end(outputs=outputs,error=None if status=='succeeded' else f'Provider attempt {status}; HTTP status {provider_status or "unknown"}')
        if export:
            span.patch()
    except Exception as error:
        import logging
        logging.getLogger(__name__).warning('Attempt trace completion unavailable (%s)',type(error).__name__)


async def finish_google_call(id, *, status, usage=None, provider_status=None, retry_after=None):
    """Record either provider's outcome; retain unknown or failed usage."""
    _dispatch_finished()
    if id is None:
        return
    state = _current.get()
    _finish_attempt_trace(state,id,status,usage,provider_status,retry_after)
    tokens = (usage or {}).get('total_tokens')
    if status != 'succeeded' or type(tokens) is not int or tokens < 0:
        tokens = None
    if state is not None and status == 'succeeded' and tokens is not None:
        reserved = state['reservations'].pop(id,None)
        if reserved is not None:
            state['tokens'] += tokens-reserved
    try:
        async with get_pool().acquire() as conn:
            provider = await conn.fetchval("update chat_model_attempts set status=$2,actual_tokens=$3,provider_status=$4,provider_retry_after=$5,finished_at=now() where id=$1 returning provider",id,status,tokens,provider_status,retry_after)
    except Exception:
        # Keep the durable reservation when usage recording fails; never free unknown spend.
        return
    if provider_status in (401, 403) and provider:
        from app.services.llm import reject_credential
        reject_credential(provider, provider_status)
    if state:
        http_status = f' (provider HTTP {provider_status})' if provider_status is not None else ''
        wait = f'; Retry-After {retry_after:g}s' if retry_after is not None else ''
        state['notify']('model_attempt_finished', f'Model attempt {id}: {status}{http_status}{wait}', attempt_id=id, status=status, provider_status=provider_status, retry_after_seconds=retry_after, usage=usage if status=='succeeded' else None)


@asynccontextmanager
async def nvidia_request(model,messages,kwargs,output_limit=0,*,kind):
    """Meter one actual NVIDIA inference attempt inside the active chat budget."""
    id=await _admit_call(model,messages,kwargs,output_limit,provider='nvidia',kind=kind)
    record={}
    try:
        yield record
    except BaseException as error:
        from app.services.llm import provider_error_metadata, retry_after_seconds
        await finish_google_call(id,status='cancelled' if isinstance(error,asyncio.CancelledError) else 'failed',provider_status=provider_error_metadata(error)['provider_status'],
                                 retry_after=getattr(error,'atlas_retry_after',None) or retry_after_seconds(getattr(getattr(error,'response',None),'headers',None)))
        raise
    else:
        await finish_google_call(id,status='succeeded',usage=record.get('usage'))


@contextmanager
def nvidia_request_in_thread(model,messages,kwargs,output_limit=0,*,kind):
    state=_current.get()
    if state is None:
        yield {}
        return
    try:
        loop=asyncio.get_running_loop()
    except RuntimeError:
        loop=None
    if loop is state['loop']:
        _reject(state,'Synchronous NVIDIA work must run in a worker thread so its budget can be admitted safely.')
    def on_loop(coroutine,timeout=10):
        try:
            future=asyncio.run_coroutine_threadsafe(coroutine,state['loop'])
        except BaseException:
            coroutine.close()
            raise
        try:
            return future.result(timeout=timeout)
        except BaseException:
            future.cancel()
            raise
    request=nvidia_request(model,messages,kwargs,output_limit,kind=kind)
    # Admission may wait for the local one-minute allowance until the operation deadline.
    record=on_loop(request.__aenter__(),max(10,state['deadline']-time.monotonic()+1))
    try:
        yield record
    except BaseException as error:
        on_loop(request.__aexit__(type(error),error,error.__traceback__))
        raise
    else:
        on_loop(request.__aexit__(None,None,None))


async def capacity_resume_at(members):
    """When the earliest member can be admitted again, from the ledger's 429 cooling and rolling daily rows.

    ('ready', None): a member has no recorded blocker, so lack of capacity is not the cause.
    ('known', time): the earliest end of a member's cooling or daily window. ('unknown', None): no live member remains."""
    if not members:
        return 'unknown', None
    settings = get_settings()
    ends = []
    async with get_pool().acquire() as conn:
        for provider, model in members:
            where = "provider=$2 and (model=$1 or $2='nvidia') and started_at>now()-interval '24 hours'"
            row = await conn.fetchrow(f"""select max({_COOL_END}) filter(where {_COOLING}) as cooling,
                count(*) filter(where {_COUNTED}) as daily from chat_model_attempts where {where}""", model, provider)
            blockers = [row['cooling']] if row['cooling'] else []
            limit = gemini_daily_limit(settings, model) if provider == 'google_genai' else getattr(settings, 'nvidia_max_rpd', 0)
            if limit and row['daily'] >= limit:
                # The window falls below the cap once the oldest (daily - limit + 1) counted rows leave it.
                blockers.append(await conn.fetchval(f"""select started_at+interval '24 hours' from chat_model_attempts
                    where {where} and {_COUNTED} order by started_at offset $3 limit 1""", model, provider, row['daily']-limit))
            if not blockers:
                return 'ready', None
            ends.append(max(blockers))
    return 'known', min(ends)


def waiting_enabled():
    state = _current.get()
    return state is not None and state.get('max_wait') is not None


def _announce(step, message, **data):
    """Stream immediately from a graph node; budget notices otherwise flush at the next workflow event."""
    try:
        from langgraph.config import get_stream_writer
        writer = get_stream_writer()
    except Exception:
        writer = None
    if writer:
        writer({'step': step, 'message': message, **data})
    else:
        notify(step, message, **data)


async def wait_for_capacity(role, members):
    """Durable runs wait instead of failing when no chain member has capacity (D-13).

    Returns True after an in-place wait (retry the chain now), raises RunWaiting for a later resume,
    or returns False to keep the caller's error (no waiting semantics, or capacity is not the cause)."""
    if not waiting_enabled():
        return False
    from datetime import datetime, timezone
    from app.services.document_jobs import RunWaiting
    state = _current.get()
    kind, resume_at = await capacity_resume_at(members)
    if kind == 'ready':
        return False
    if kind == 'unknown':
        raise RunWaiting(None, f'Every {role}-role model is retired or its credential was rejected; the reset time is unknown')
    reason = f'Every {role}-role model is cooling down or at its daily allowance'
    # At least 1 s, so a disagreement between ledger and admission still uses up the in-place allowance.
    seconds = max(1.0, (resume_at - datetime.now(timezone.utc)).total_seconds())
    if seconds > state['max_wait'] - state['waited'] or seconds + get_settings().chat_fallback_timeout_seconds >= state['deadline'] - time.monotonic():
        raise RunWaiting(resume_at, f'{reason}; the run continues in the background')
    end = time.monotonic() + seconds
    while (remaining := end - time.monotonic()) > 0:
        _announce('waiting', f'{reason}; retrying in {math.ceil(remaining)} s', resume_at=resume_at.timestamp(), seconds=math.ceil(remaining))
        await asyncio.sleep(min(15, remaining))
    state['waited'] += seconds
    return True


async def operational_alerts(conn):
    """Rolling 24-hour upload/provider failures and local Google quota pressure; no prompts or keys."""
    settings = get_settings()
    alerts = [{'kind':'upload_failed','count':r['count'],'latest_job_id':r['latest']} for r in await conn.fetch(
        """select count(*) as count, (array_agg(id order by coalesce(finished_at,started_at) desc))[1] as latest
           from runs where lane='ingest' and status='error' and coalesce(finished_at,started_at) > now()-interval '24 hours'
           having count(*)>0""")]
    for r in await conn.fetch(f"""select provider, model, count(*) filter(where status='failed') as failed,
            coalesce(bool_or({_COOLING}),false) as cooling,
            (array_agg(provider_status order by id desc) filter(where provider_status in (401,403,404,410)))[1] as gone,
            (array_agg(kind order by id desc) filter(where provider_status in (404,410)))[1] as gone_kind,
            count(*) filter(where status!='cancelled' or actual_tokens is distinct from 0) as daily
            from chat_model_attempts where started_at > now()-interval '24 hours' group by provider, model order by provider, model"""):
        where = {'provider':r['provider'],'model':r['model']}
        if r['cooling']:
            alerts.append({'kind':'provider_cooldown',**where})
        # Embedding and reranker retirement fall back to keyword search / RRF order; this alert names the migration need.
        if r['gone'] in (404, 410):
            alerts.append({'kind':'model_retired',**where,'status':r['gone'],'inference_kind':r['gone_kind']})
        elif r['gone'] in (401, 403):
            alerts.append({'kind':'credential_rejected',**where,'status':r['gone']})
        if r['failed']:
            alerts.append({'kind':'provider_failures',**where,'count':r['failed']})
        limit = gemini_daily_limit(settings, r['model'])
        # Warn at 80% of the local allowance, before admission starts rejecting turns.
        if r['provider']=='google_genai' and limit and r['daily'] >= 0.8*limit:
            alerts.append({'kind':'quota_pressure',**where,'daily_attempts':r['daily'],'daily_limit':limit})
    return alerts
