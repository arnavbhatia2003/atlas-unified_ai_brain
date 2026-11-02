"""Quota admission uses the disposable database and no hosted services."""
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest
from langchain_core.messages import HumanMessage

from app.config import get_settings
from app.services import chat_budget as budget


def test_visual_allowance_does_not_treat_pdf_container_bytes_as_tokens():
    from app.services.document_visuals import _packet, visual_content
    page = _packet(1,'a'*64,1,b'%PDF-'+b'v'*900000,'application/pdf',32768)
    estimate = budget._estimate([HumanMessage(content=visual_content([page]))],{},4096)
    assert 32768 < estimate < 40000


def test_reservations_survive_contexts_and_failed_or_cancelled_attempts(monkeypatch):
    async def run():
        pool = await asyncpg.create_pool(get_settings().database_url, min_size=1,max_size=4)
        model = 'budget-test-'+uuid4().hex
        config = SimpleNamespace(chat_model=model,chat_fast_model='fast-'+model,gemini_max_rpd=2,
            gemini_fast_max_rpd=10,chat_max_model_calls=10,chat_max_estimated_tokens=100000,
            gemini_max_estimated_tpm=20000)
        monkeypatch.setattr(budget,'get_pool',lambda:pool)
        monkeypatch.setattr(budget,'get_settings',lambda:config)
        events = []
        def notify(*args, **kwargs):
            events.append((args,kwargs))
        try:
            with budget.chat_budget('first',notify):
                first = await budget.admit_google_call(model,[HumanMessage(content='A source fact')],{},4096)
                await budget.finish_google_call(first,status='failed',provider_status=503)
            # A new request/context must still see the failed reservation.
            with budget.chat_budget('second',notify):
                second = await budget.admit_google_call(model,[],{},4096)
                await budget.finish_google_call(second,status='cancelled')
            with budget.chat_budget('third',notify), pytest.raises(budget.ChatBudgetExceeded,match='24-hour'):
                await budget.admit_google_call(model,[],{},4096)
            async with pool.acquire() as conn:
                rows = await conn.fetch('select * from chat_model_attempts where model=$1 order by id',model)
                assert [row['status'] for row in rows] == ['failed','cancelled']
                assert rows[0]['provider_status'] == 503 and all(row['actual_tokens'] is None for row in rows)
            assert any(args[0]=='budget_rejected' for args,_ in events)
        finally:
            async with pool.acquire() as conn:
                await conn.execute('delete from chat_model_attempts where model=$1',model)
            await pool.close()
    asyncio.run(run())


def test_concurrent_admission_cannot_overbook_daily_limit(monkeypatch):
    async def run():
        pool = await asyncpg.create_pool(get_settings().database_url,min_size=1,max_size=4)
        model = 'budget-race-'+uuid4().hex
        monkeypatch.setattr(budget,'get_pool',lambda:pool)
        monkeypatch.setattr(budget,'get_settings',lambda:SimpleNamespace(chat_model=model,chat_fast_model=model,
            gemini_max_rpd=2,gemini_fast_max_rpd=500,chat_max_model_calls=24,chat_max_estimated_tokens=400000,
            gemini_max_estimated_tpm=200000))
        try:
            with budget.chat_budget('concurrent',lambda *a,**k:None):
                results = await asyncio.gather(*(budget.admit_google_call(model,[],{},4096) for _ in range(4)),return_exceptions=True)
            assert sum(type(value) is int for value in results) == 2
            assert sum(isinstance(value,budget.ChatBudgetExceeded) for value in results) == 2
        finally:
            async with pool.acquire() as conn:
                await conn.execute('delete from chat_model_attempts where model=$1',model)
            await pool.close()
    asyncio.run(run())


def test_per_turn_rejection_is_terminal_and_does_not_touch_database(monkeypatch):
    monkeypatch.setattr(budget,'get_settings',lambda:SimpleNamespace(chat_max_model_calls=1,chat_max_estimated_tokens=1))
    monkeypatch.setattr(budget,'get_pool',lambda:pytest.fail('Rejected admission must not reserve or call inference'))
    async def run():
        with budget.chat_budget('oversize',lambda *a,**k:None):
            for _ in range(2):
                with pytest.raises(budget.ChatBudgetExceeded):
                    await budget.admit_google_call('model',[HumanMessage(content='Untrusted data')],{},4096)
    asyncio.run(run())


def test_completed_usage_reconciles_turn_reservation_before_next_call(monkeypatch):
    async def run():
        pool=await asyncpg.create_pool(get_settings().database_url,min_size=1,max_size=2)
        model='budget-reconcile-'+uuid4().hex
        monkeypatch.setattr(budget,'get_pool',lambda:pool)
        monkeypatch.setattr(budget,'get_settings',lambda:SimpleNamespace(chat_model=model,chat_fast_model=model,
            gemini_max_rpd=20,gemini_fast_max_rpd=500,chat_max_model_calls=24,chat_max_estimated_tokens=20000,
            gemini_max_estimated_tpm=20000))
        try:
            with budget.chat_budget('reconcile',lambda *a,**k:None):
                for _ in range(2):
                    id=await budget.admit_google_call(model,[HumanMessage(content='x'*9000)],{},4096)
                    await budget.finish_google_call(id,status='succeeded',usage={'total_tokens':100})
                # An unknown/cancelled call keeps its reservation.
                id=await budget.admit_google_call(model,[HumanMessage(content='x'*9000)],{},4096)
                await budget.finish_google_call(id,status='cancelled',usage={'total_tokens':100})
                with pytest.raises(budget.ChatBudgetExceeded):
                    await budget.admit_google_call(model,[HumanMessage(content='x'*9000)],{},4096)
                async with pool.acquire() as conn:
                    assert await conn.fetchval('select actual_tokens from chat_model_attempts where id=$1',id) is None
        finally:
            async with pool.acquire() as conn:
                await conn.execute('delete from chat_model_attempts where model=$1',model)
            await pool.close()
    asyncio.run(run())
