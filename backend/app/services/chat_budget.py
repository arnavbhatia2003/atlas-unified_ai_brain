"""Application-owned Gemini admission; other clients' account usage is unknown."""
from __future__ import annotations

import base64
import math
import json
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar

from app.config import get_settings
from app.db import get_pool

_current = ContextVar('chat_budget', default=None)
_planned = ContextVar('planned_google_call', default=None)


class ChatBudgetExceeded(RuntimeError):
    pass


@contextmanager
def chat_budget(run_id, notify):
    token = _current.set({'run_id':str(run_id), 'calls':0, 'tokens':0, 'reservations':{}, 'notify':notify, 'blocked':False,
                          'deadline':time.monotonic()+getattr(get_settings(),'chat_timeout_seconds',360)})
    try:
        yield
    finally:
        _current.reset(token)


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


async def _reserve_google_calls(requests):
    state = _current.get()
    settings = get_settings()
    planned = [{'model':model,'estimated':_estimate(messages,{**kwargs,'max_retries':0},output_limit or 4096),'used':False}
               for model,messages,kwargs,output_limit in requests]
    reason = None
    if state['blocked'] or state['calls']+len(planned) > settings.chat_max_model_calls or state['tokens']+sum(p['estimated'] for p in planned) > settings.chat_max_estimated_tokens:
        reason = 'This question reached its local model-call or estimated-token budget. Narrow the question or select fewer pages.'
    if reason is None:
        # Reserve turn capacity before yielding to concurrent admission tasks.
        state['calls'] += len(planned)
        state['tokens'] += sum(p['estimated'] for p in planned)
        async with get_pool().acquire() as conn, conn.transaction():
            await conn.execute('select pg_advisory_xact_lock(71920462)')
            for model in dict.fromkeys(p['model'] for p in planned):
                own = [p for p in planned if p['model']==model]
                daily = min([limit for name, limit in ((settings.chat_model,settings.gemini_max_rpd), (settings.chat_fast_model,settings.gemini_fast_max_rpd)) if name == model], default=0)
                usage = await conn.fetchrow("""select count(*) filter(where status!='cancelled' or actual_tokens is distinct from 0) as daily,
                    coalesce(sum(coalesce(actual_tokens,reserved_tokens)) filter(where started_at > now()-interval '1 minute'),0) as minute_tokens,
                    bool_or(provider_status=429) as cooling
                    from chat_model_attempts where model=$1 and started_at > now()-interval '24 hours'""", model)
                if daily <= 0 or usage['daily']+len(own) > daily:
                    reason = 'The local rolling 24-hour allowance cannot fit the required calls. No new request was sent. Provider/project usage elsewhere is not known.'
                elif usage['cooling']:
                    reason = 'This model returned HTTP 429 within the last 24 hours. Local admission is paused for that window; check the provider quota/cooldown. No fallback or new key was used.'
                elif usage['minute_tokens'] + sum(p['estimated'] for p in own) > settings.gemini_max_estimated_tpm:
                    reason = 'Local estimated token admission cannot fit the required calls. Wait for earlier calls to leave the one-minute window, or select fewer passages/pages.'
                if reason:
                    break
            if reason is None:
                for p in planned:
                    p['id'] = await conn.fetchval("insert into chat_model_attempts(run_id,model,reserved_tokens) values($1,$2,$3) returning id",state['run_id'],p['model'],p['estimated'])
        if reason is None:
            state['reservations'].update({p['id']:p['estimated'] for p in planned})
            return planned
    _reject(state, reason)


@contextmanager
def google_call_reservation(planned):
    token = _planned.set(planned)
    try:
        yield
    finally:
        _planned.reset(token)


@asynccontextmanager
async def google_call_group(requests, *, concurrency=3):
    """Reserve all required source calls before starting any; never-started work costs zero."""
    state = _current.get()
    settings = get_settings()
    if settings.chat_provider != 'google_genai':
        yield [None]*len(requests), 60
        return
    by_model = {model:sum(r[0]==model for r in requests) for model,*_ in requests}
    paced_seconds = sum(count*60/(min(settings.gemini_max_rpm,settings.gemini_fast_max_rpm) if model==settings.chat_model==settings.chat_fast_model
                         else settings.gemini_fast_max_rpm if model==settings.chat_fast_model else settings.gemini_max_rpm)
                        for model,count in by_model.items())
    remaining = state['deadline']-time.monotonic() if state is not None else settings.chat_timeout_seconds
    if paced_seconds >= remaining:
        reason = 'The remaining question deadline cannot fit rate admission for all required source calls. Narrow the question or retry later; no request from this group was sent.'
        if state is not None:
            _reject(state,reason)
        raise ChatBudgetExceeded(reason)
    seconds = min(remaining, max(60,paced_seconds+math.ceil(len(requests)/concurrency)*settings.chat_generation_timeout_seconds))
    if state is None:
        yield [None]*len(requests), seconds
        return
    planned = await _reserve_google_calls(requests)
    state['notify']('model_group_admitted','All required source calls reserved before provider work',
                    calls=len(planned),estimated_tokens=sum(p['estimated'] for p in planned),seconds=round(seconds,3))
    try:
        yield planned, seconds
    finally:
        unused = [p for p in planned if not p['used']]
        if unused:
            try:
                async with get_pool().acquire() as conn:
                    await conn.execute("update chat_model_attempts set status='cancelled',actual_tokens=0,finished_at=now() where id=any($1::bigint[])", [p['id'] for p in unused])
            except Exception:
                state['notify']('budget_retained','Could not release never-started source-call reservations; conservative counters remain')
            else:
                for p in unused:
                    state['calls'] -= 1
                    state['tokens'] -= state['reservations'].pop(p['id'])
                state['notify']('model_group_released','Released reservations for source calls never started',calls=len(unused))


async def admit_google_call(model, messages, kwargs, output_limit):
    state = _current.get()
    if state is None:
        return None  # Explicit standalone evaluations own a separate declared budget.
    p = _planned.get()
    if p is not None and not p['used']:
        if state['blocked'] or model!=p['model'] or _estimate(messages,kwargs,output_limit or 4096)>p['estimated']:
            _reject(state,'The source request no longer fits its reserved model/input budget. No request was sent.')
        p['used'] = True
        try:
            async with get_pool().acquire() as conn, conn.transaction():
                await conn.execute('select pg_advisory_xact_lock(71920462)')
                usage = await conn.fetchrow("""select coalesce(sum(coalesce(actual_tokens,reserved_tokens)) filter(where started_at>now()-interval '1 minute' and id!=$2),0) as minute_tokens,
                    bool_or(provider_status=429) as cooling from chat_model_attempts where model=$1 and started_at>now()-interval '24 hours'""",model,p['id'])
                if usage['cooling'] or usage['minute_tokens']+p['estimated']>get_settings().gemini_max_estimated_tpm:
                    _reject(state,'Reserved source call paused by local token admission or a provider 429. No request was sent; retry later without changing keys.')
                await conn.execute('update chat_model_attempts set started_at=now() where id=$1',p['id'])
        except BaseException:
            p['used'] = False  # No provider work can start until admission returns.
            raise
    else:
        p = (await _reserve_google_calls([(model,messages,kwargs,output_limit)]))[0]
        p['used'] = True
    state['notify']('model_attempt',f'{model}: starting admitted application attempt',model=model,attempt_id=p['id'],estimated_tokens=p['estimated'])
    return p['id']


async def finish_google_call(id, *, status, usage=None, provider_status=None):
    if id is None:
        return
    state = _current.get()
    tokens = (usage or {}).get('total_tokens')
    if status != 'succeeded' or type(tokens) is not int or tokens < 0:
        tokens = None
    if state is not None and status == 'succeeded' and tokens is not None:
        reserved = state['reservations'].pop(id,None)
        if reserved is not None:
            state['tokens'] += tokens-reserved
    try:
        async with get_pool().acquire() as conn:
            await conn.execute("update chat_model_attempts set status=$2,actual_tokens=$3,provider_status=$4,finished_at=now() where id=$1",id,status,tokens,provider_status)
    except Exception:
        # Keep the durable reservation when usage recording fails; never free unknown spend.
        return
    if state:
        state['notify']('model_attempt_finished', f'Model attempt {id}: {status}', attempt_id=id, status=status, provider_status=provider_status, usage=usage if status=='succeeded' else None)
