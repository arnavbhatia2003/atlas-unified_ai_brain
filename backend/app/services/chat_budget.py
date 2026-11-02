"""Application-owned Gemini admission; other clients' account usage is unknown."""
from __future__ import annotations

import base64
import json
from contextlib import contextmanager
from contextvars import ContextVar

from app.config import get_settings
from app.db import get_pool

_current = ContextVar('chat_budget', default=None)


class ChatBudgetExceeded(RuntimeError):
    pass


@contextmanager
def chat_budget(run_id, notify):
    token = _current.set({'run_id':str(run_id), 'calls':0, 'tokens':0, 'reservations':{}, 'notify':notify, 'blocked':False})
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


async def admit_google_call(model, messages, kwargs, output_limit):
    state = _current.get()
    if state is None:
        return None  # Explicit standalone evaluations own a separate declared budget.
    settings = get_settings()
    estimated = _estimate(messages, kwargs, output_limit or 4096)
    state['calls'] += 1
    state['tokens'] += estimated
    reason = None
    if state['blocked'] or state['calls'] > settings.chat_max_model_calls or state['tokens'] > settings.chat_max_estimated_tokens:
        reason = 'This question reached its local model-call or estimated-token budget. Narrow the question or select fewer pages.'
    if reason is None:
        daily = min([limit for name, limit in ((settings.chat_model,settings.gemini_max_rpd), (settings.chat_fast_model,settings.gemini_fast_max_rpd)) if name == model], default=0)
        async with get_pool().acquire() as conn, conn.transaction():
            await conn.execute('select pg_advisory_xact_lock(71920462)')
            usage = await conn.fetchrow("""select count(*) as daily,
                coalesce(sum(coalesce(actual_tokens,reserved_tokens)) filter(where started_at > now()-interval '1 minute'),0) as minute_tokens,
                bool_or(provider_status=429) as cooling
                from chat_model_attempts where model=$1 and started_at > now()-interval '24 hours'""", model)
            if daily <= 0 or usage['daily'] >= daily:
                reason = 'The local rolling 24-hour allowance for this model is exhausted. No request was sent. Provider/project usage elsewhere is not known.'
            elif usage['cooling']:
                reason = 'This model returned HTTP 429 within the last 24 hours. Local admission is paused for that window; check the provider quota/cooldown. No fallback or new key was used.'
            elif usage['minute_tokens'] + estimated > settings.gemini_max_estimated_tpm:
                reason = 'Local estimated token admission is full. Wait for earlier calls to leave the one-minute window, or select fewer passages/pages.'
            else:
                id = await conn.fetchval("insert into chat_model_attempts(run_id,model,reserved_tokens) values($1,$2,$3) returning id",state['run_id'],model,estimated)
        if reason is None:
            state['reservations'][id] = estimated
            state['notify']('model_attempt', f'{model}: admitted application attempt {state["calls"]}/{settings.chat_max_model_calls}', model=model, attempt_id=id, estimated_tokens=estimated)
            return id
    state['blocked'] = True
    state['notify']('budget_rejected',reason)
    raise ChatBudgetExceeded(reason)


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
