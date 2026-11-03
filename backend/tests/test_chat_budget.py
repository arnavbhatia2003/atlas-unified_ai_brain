"""Quota admission uses the disposable database and no hosted services."""
import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest
from langchain_core.messages import HumanMessage

from app.config import get_settings
from app.services import chat_budget as budget
from app.workflows import chat
from app.services import llm
from app.services.llm import _GoogleChatModel


@pytest.fixture
def review_environment(monkeypatch):
    @asynccontextmanager
    async def environment(**overrides):
        pool=await asyncpg.create_pool(get_settings().database_url,min_size=1,max_size=4)
        model='review-'+uuid4().hex
        values=dict(chat_provider='google_genai',chat_model=model,chat_fast_model=model,
            gemini_max_rpd=20,gemini_fast_max_rpd=500,chat_max_model_calls=24,
            chat_max_estimated_tokens=400000,gemini_max_estimated_tpm=200000,
            gemini_max_rpm=4,gemini_fast_max_rpm=12,chat_generation_timeout_seconds=90,chat_timeout_seconds=360)
        config=SimpleNamespace(**(values|overrides))
        monkeypatch.setattr(budget,'get_pool',lambda:pool)
        for module in (budget,chat,llm):
            monkeypatch.setattr(module,'get_settings',lambda:config)
        try:
            yield pool,config
        finally:
            async with pool.acquire() as conn:
                await conn.execute('delete from chat_model_attempts where model=any($1::text[])',[config.chat_model,config.chat_fast_model])
            await pool.close()
    return environment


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


@pytest.mark.parametrize('stage',['review','overview'])
def test_review_group_that_cannot_fit_sends_no_partial_checks(monkeypatch,stage):
    async def run():
        pool=await asyncpg.create_pool(get_settings().database_url,min_size=1,max_size=4)
        model='budget-review-'+uuid4().hex
        config=SimpleNamespace(chat_provider='google_genai',chat_model=model,chat_fast_model=model,
            gemini_max_rpd=2,gemini_fast_max_rpd=500,chat_max_model_calls=24,
            chat_max_estimated_tokens=400000,gemini_max_estimated_tpm=200000,
            gemini_max_rpm=120,gemini_fast_max_rpm=120,chat_generation_timeout_seconds=3,chat_timeout_seconds=30)
        monkeypatch.setattr(budget,'get_pool',lambda:pool)
        monkeypatch.setattr(budget,'get_settings',lambda:config)
        monkeypatch.setattr(chat,'get_settings',lambda:config)
        calls=[]
        class Model:
            async def ainvoke(self,messages,**kwargs):
                id=await budget.admit_google_call(model,messages,{**kwargs,'max_retries':0},4096)
                calls.append(id)
                await budget.finish_google_call(id,status='succeeded',usage={'total_tokens':100})
                data=json.loads(messages[-1].content)
                if 'proposed_point' in data:
                    result={'text':'The value is 17.','evidence':[next(iter(data['sources']))]}
                else:
                    result={'verdicts':[{'index':data['claims'][0]['index'],'supported':True,'reason':'Supported'}]}
                return SimpleNamespace(content=json.dumps(result))
        client=Model()
        client.model=model
        client.max_output_tokens=4096
        monkeypatch.setattr(chat,'get_fast_chat_model',lambda:client)
        try:
            claims=[{'text':'The value is 17.','support':[{'citation':'p1','quote':'The value is 17.'}]} for _ in range(3)]
            with budget.chat_budget('review-plan',lambda *a,**k:None), pytest.raises(budget.ChatBudgetExceeded):
                if stage=='review':
                    await chat._check_claim_support(claims,{'p1':'The value is 17.'})
                else:
                    from app.services.evidence import evidence_spans
                    spans=evidence_spans({'p1':'The value is 17.'})
                    draft=chat._ReferencedAnswer(answerable=True,claims=[chat._ClaimReferences(text='A draft point.',evidence=[next(iter(spans))]) for _ in range(3)])
                    await chat._ground_overview_points(draft,spans,1)
            assert calls == [], 'The complete review must be admitted before any provider work'
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where model=$1',model) == 0
        finally:
            async with pool.acquire() as conn:
                await conn.execute('delete from chat_model_attempts where model=$1',model)
            await pool.close()
    asyncio.run(run())


@pytest.mark.parametrize('visual',[False,True])
@pytest.mark.parametrize('stage',['review','overview'])
def test_public_source_calls_consume_reservations_once(monkeypatch,review_environment,visual,stage):
    from langchain_google_genai import ChatGoogleGenerativeAI
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatResult,ChatGeneration
    async def run():
        async with review_environment() as (pool,config):
            seen=[]
            async def generate(self,messages,**kwargs):
                content=messages[-1].content
                if visual:
                    files=[block for block in content if isinstance(block,dict) and block.get('type')=='file']
                    assert len(files)==1 and files[0]['base64']==page['data'] and files[0]['mime_type']==page['mime_type']
                data=json.loads(content[0]['text'] if isinstance(content,list) else content)
                if 'proposed_point' in data:
                    span=kwargs['response_json_schema']['properties']['evidence']['items']['enum'][0]
                    output={'text':'The value is 17.','evidence':[span]}
                    seen.append('overview')
                elif 'question' in data:
                    span=kwargs['response_json_schema']['$defs']['_RequiredFact']['properties']['evidence']['items']['enum'][0]
                    output={'requirements':[{'fact':'The value is 17.','evidence':[span],'covered':True}]}
                    seen.append('coverage')
                else:
                    index=data['claims'][0]['index']
                    output={'verdicts':[{'index':index,'supported':True,'reason':'Source agrees'}]}
                    seen.append(index)
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content=json.dumps(output),usage_metadata={'input_tokens':80,'output_tokens':20,'total_tokens':100}))])
            monkeypatch.setattr(ChatGoogleGenerativeAI,'_agenerate',generate)
            client=_GoogleChatModel.model_construct(model=config.chat_model,max_output_tokens=4096,rate_limiter=None)
            monkeypatch.setattr(chat,'get_fast_chat_model',lambda:client)
            monkeypatch.setattr(chat,'get_answer_model',lambda:client)
            events=[]
            monkeypatch.setattr(chat,'emit',lambda *a,**k:events.append((a,k)))
            visuals={}
            support={'citation':'p1','quote':'The value is 17.'}
            if visual:
                from app.services.document_visuals import _packet
                page=_packet(1,'a'*64,1,b'%PDF-controlled-provider-input','application/pdf',32768)
                visuals[page['id']]=page
                support={'kind':'visual',**page}
            claims=[{'text':'The value is 17.','support':[support]} for _ in range(2)]
            with budget.chat_budget('complete-review',lambda *a,**k:events.append((a,k))):
                if stage=='review':
                    assert await chat._check_claim_support(claims,{'p1':'The value is 17.'},'What is the value?',visuals=visuals) == []
                else:
                    from app.services.evidence import evidence_spans
                    spans=evidence_spans({'p1':'The value is 17.'})
                    selected=page['id'] if visual else next(iter(spans))
                    draft=chat._ReferencedAnswer(answerable=True,claims=[chat._ClaimReferences(text='A proposed point.',evidence=[selected]) for _ in range(2)])
                    grounded=await chat._ground_overview_points(draft,spans,2,visuals)
                    assert len(grounded.claims)==2 and all(c.text=='The value is 17.' for c in grounded.claims)
            async with pool.acquire() as conn:
                rows=await conn.fetch('select status,actual_tokens from chat_model_attempts where model=$1',config.chat_model)
            assert sorted(seen,key=str)==([0,1,'coverage'] if stage=='review' else ['overview','overview'])
            count=3 if stage=='review' else 2
            assert len(rows)==count and all(r['status']=='succeeded' and r['actual_tokens']==100 for r in rows)
            assert next(data['calls'] for args,data in events if args[0]=='model_group_admitted') == count
            if stage=='overview':
                metrics=[data['metrics'] for args,data in events if args[0]=='generation_complete']
                assert len(metrics)==2 and all(m['attempt']==2 and m['stage']=='source_local_overview' and m['answer_delivery']=='buffered_until_validated' for m in metrics)
    asyncio.run(run())


def test_unused_review_reservations_release_but_started_cancelled_usage_stays(review_environment):
    async def run():
        async with review_environment(gemini_max_rpd=2) as (pool,config):
            request=(config.chat_model,[],{},4096)
            with budget.chat_budget('interrupted-review',lambda *a,**k:None):
                async with budget.google_call_group([request,request]) as (tickets,seconds):
                    assert seconds > 60  # Text reviews include pacing and service time, too.
                    with budget.google_call_reservation(tickets[0]):
                        id=await budget.admit_google_call(*request)
                        await budget.finish_google_call(id,status='cancelled')
            async with pool.acquire() as conn:
                rows=await conn.fetch('select status,actual_tokens from chat_model_attempts where model=$1 order by id',config.chat_model)
            assert [(r['status'],r['actual_tokens']) for r in rows]==[('cancelled',None),('cancelled',0)]
            with budget.chat_budget('next-turn',lambda *a,**k:None):
                id=await budget.admit_google_call(*request)
                await budget.finish_google_call(id,status='succeeded',usage={'total_tokens':100})
                with pytest.raises(budget.ChatBudgetExceeded):
                    await budget.admit_google_call(*request)
    asyncio.run(run())


def test_retry_cannot_spend_another_mandatory_reviews_reserved_allowance(review_environment):
    async def run():
        async with review_environment(gemini_max_rpd=2) as (pool,config):
            request=(config.chat_model,[],{},4096)
            with budget.chat_budget('retry-review',lambda *a,**k:None):
                async with budget.google_call_group([request,request]) as (tickets,_):
                    with budget.google_call_reservation(tickets[0]):
                        id=await budget.admit_google_call(*request)
                        await budget.finish_google_call(id,status='failed',provider_status=503)
                        with pytest.raises(budget.ChatBudgetExceeded):
                            await budget.admit_google_call(*request)
            async with pool.acquire() as conn:
                rows=await conn.fetch('select status,actual_tokens from chat_model_attempts where model=$1 order by id',config.chat_model)
            assert [(r['status'],r['actual_tokens']) for r in rows]==[('failed',None),('cancelled',0)]
    asyncio.run(run())


def test_mixed_model_plan_is_atomic_when_one_models_allowance_is_full(review_environment):
    async def run():
        async with review_environment(chat_fast_model='fast-'+uuid4().hex,gemini_fast_max_rpd=1) as (pool,config):
            with budget.chat_budget('mixed-review',lambda *a,**k:None):
                id=await budget.admit_google_call(config.chat_fast_model,[],{},4096)
                await budget.finish_google_call(id,status='succeeded',usage={'total_tokens':100})
                with pytest.raises(budget.ChatBudgetExceeded):
                    async with budget.google_call_group([(config.chat_model,[],{},4096),(config.chat_fast_model,[],{},4096)]):
                        pytest.fail('An incomplete mixed-model plan must not start')
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where model=$1',config.chat_model)==0
    asyncio.run(run())


def test_deadline_rejects_review_plan_before_database_or_model_work(monkeypatch):
    config=SimpleNamespace(chat_provider='google_genai',chat_model='slow',chat_fast_model='slow',
        gemini_max_rpm=4,gemini_fast_max_rpm=12,chat_generation_timeout_seconds=90,chat_timeout_seconds=1)
    monkeypatch.setattr(budget,'get_settings',lambda:config)
    monkeypatch.setattr(budget,'get_pool',lambda:pytest.fail('A plan that cannot fit pacing must stop before reservation'))
    async def run():
        with budget.chat_budget('too-late',lambda *a,**k:None),pytest.raises(budget.ChatBudgetExceeded,match='deadline'):
            async with budget.google_call_group([('slow',[],{},4096)]):
                pytest.fail('No review may start')
    asyncio.run(run())


def test_concurrent_single_calls_cannot_overbook_turn_cap(review_environment):
    async def run():
        async with review_environment(chat_max_model_calls=2) as (pool,config):
            with budget.chat_budget('turn-race',lambda *a,**k:None):
                results=await asyncio.gather(*(budget.admit_google_call(config.chat_model,[],{},4096) for _ in range(4)),return_exceptions=True)
            assert sum(type(r) is int for r in results)==2
            assert sum(isinstance(r,budget.ChatBudgetExceeded) for r in results)==2
    asyncio.run(run())


def test_concurrent_calls_cannot_reuse_one_review_reservation(review_environment):
    async def run():
        async with review_environment(gemini_max_rpd=2) as (pool,config):
            request=(config.chat_model,[],{},4096)
            with budget.chat_budget('ticket-race',lambda *a,**k:None):
                async with budget.google_call_group([request]) as (tickets,_):
                    with budget.google_call_reservation(tickets[0]):
                        ids=await asyncio.gather(budget.admit_google_call(*request),budget.admit_google_call(*request))
                    assert len(set(ids))==2
                    for id in ids:
                        await budget.finish_google_call(id,status='succeeded',usage={'total_tokens':100})
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where model=$1',config.chat_model)==2
    asyncio.run(run())


@pytest.mark.parametrize('allowance,published',[(7,False),(8,True)])
def test_overview_rewrites_cannot_spend_the_following_checks_allowance(monkeypatch,review_environment,allowance,published):
    async def run():
        async with review_environment(gemini_max_rpd=allowance,gemini_max_rpm=120,gemini_fast_max_rpm=120) as (pool,config):
            calls=[]
            class Model:
                model=config.chat_model
                max_output_tokens=4096
                async def ainvoke(self,messages,**kwargs):
                    id=await budget.admit_google_call(self.model,messages,{**kwargs,'max_retries':0},4096)
                    schema=kwargs['response_json_schema']
                    if 'purpose' in schema['properties']:
                        calls.append('draft')
                        span=schema['$defs']['_OverviewClaim']['properties']['evidence']['items']['enum'][0]
                        point={'text':'Inspect every 17 days.','evidence':[span]}
                        data={'answerable':True,'purpose':point,'requirements':None,'topics':[point,point]}
                    elif 'text' in schema['properties']:
                        calls.append('rewrite')
                        span=schema['properties']['evidence']['items']['enum'][0]
                        data={'text':'Inspect every 17 days.','evidence':[span]}
                    elif 'verdicts' in schema['properties']:
                        assert published
                        calls.append('support')
                        index=schema['$defs']['_ClaimVerdict']['properties']['index']['enum'][0]
                        data={'verdicts':[{'index':index,'supported':True,'reason':'Controlled source'}]}
                    else:
                        assert published
                        calls.append('coverage')
                        span=schema['$defs']['_RequiredFact']['properties']['evidence']['items']['enum'][0]
                        data={'requirements':[{'fact':'Inspect every 17 days.','evidence':[span],'covered':True}]}
                    await budget.finish_google_call(id,status='succeeded',usage={'total_tokens':100})
                    return SimpleNamespace(content=json.dumps(data))
            monkeypatch.setattr(chat,'get_answer_model',lambda:Model())
            monkeypatch.setattr(chat,'get_fast_chat_model',lambda:Model())
            with budget.chat_budget('combined-overview',lambda *a,**k:None):
                answer=await chat._stream_grounded_answer('','Summarise the manual.',{'p1':'Inspect every 17 days.'},overview=True,question='Summarise the manual.')
            if published:
                assert '17 days' in answer and calls.count('draft')==1 and calls.count('rewrite')==3 and calls.count('support')==3 and calls.count('coverage')==1
            else:
                assert answer==''
                assert calls==['draft'], 'Reserve rewrites and their checks together, before any rewrite'
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where model=$1',config.chat_model)==(8 if published else 1)
    asyncio.run(run())


def test_pending_plans_do_not_count_as_tokens_already_sent(review_environment):
    async def run():
        async with review_environment(gemini_max_estimated_tpm=6000) as (pool,config):
            request=(config.chat_model,[],{},4096)
            with budget.chat_budget('pending-plan',lambda *a,**k:None):
                async with budget.google_call_group([request,request]) as (tickets,_):
                    assert sum(t['estimated'] for t in tickets)>6000
                    async with pool.acquire() as conn:
                        assert await conn.fetchval('select bool_and(pending) from chat_model_attempts where model=$1',config.chat_model)
                    for ticket in tickets:
                        with budget.google_call_reservation(ticket):
                            id=await budget.admit_google_call(*request)
                            await budget.finish_google_call(id,status='succeeded',usage={'total_tokens':100})
            async with pool.acquire() as conn:
                assert not await conn.fetchval('select bool_or(pending) from chat_model_attempts where model=$1',config.chat_model)
    asyncio.run(run())


def test_overview_correction_gets_a_new_plan_with_the_same_turn_cap(monkeypatch,review_environment):
    async def run():
        async with review_environment(gemini_max_rpd=8,chat_max_model_calls=8,gemini_max_rpm=120,gemini_fast_max_rpm=120) as (pool,config):
            calls=[]
            drafts=0
            class Model:
                model=config.chat_model
                max_output_tokens=4096
                async def ainvoke(self,messages,**kwargs):
                    nonlocal drafts
                    id=await budget.admit_google_call(self.model,messages,{**kwargs,'max_retries':0},4096)
                    schema=kwargs['response_json_schema']
                    if 'purpose' in schema['properties']:
                        drafts+=1
                        name='draft'
                        span=schema['$defs']['_OverviewClaim']['properties']['evidence']['items']['enum'][0]
                        data={'answerable':True,'purpose':{'text':'Inspect every 17 days.','evidence':[span]},'requirements':None,'topics':[]}
                    elif 'text' in schema['properties']:
                        name='rewrite'
                        span=schema['properties']['evidence']['items']['enum'][0]
                        data={'text':'Inspect every 17 days.','evidence':[span]}
                    elif 'verdicts' in schema['properties']:
                        name='support'
                        data={'verdicts':[{'index':0,'supported':drafts==2,'reason':'Controlled first-pass rejection'}]}
                    else:
                        name='coverage'
                        span=schema['$defs']['_RequiredFact']['properties']['evidence']['items']['enum'][0]
                        data={'requirements':[{'fact':'Inspect every 17 days.','evidence':[span],'covered':True}]}
                    calls.append(name)
                    await budget.finish_google_call(id,status='succeeded',usage={'total_tokens':100})
                    return SimpleNamespace(content=json.dumps(data))
            monkeypatch.setattr(chat,'get_answer_model',lambda:Model())
            monkeypatch.setattr(chat,'get_fast_chat_model',lambda:Model())
            events=[]
            with budget.chat_budget('combined-correction',lambda *a,**k:events.append((a,k))):
                answer=await chat._stream_grounded_answer('','Explain the manual.',{'p1':'Inspect every 17 days.'},overview=True,question='Explain the manual.',retry_support=True)
                assert budget._current.get()['calls']==8
                with pytest.raises(budget.ChatBudgetExceeded):
                    await budget.admit_google_call(config.chat_model,[],{},4096)
            assert '17 days' in answer and all(calls.count(name)==2 for name in ('draft','rewrite','support','coverage'))
            assert [data['calls'] for args,data in events if args[0]=='model_group_admitted']==[3,3]
            async with pool.acquire() as conn:
                assert await conn.fetchval("select count(*) from chat_model_attempts where model=$1 and status='succeeded' and not pending",config.chat_model)==8
    asyncio.run(run())


@pytest.mark.parametrize('drop_visual',[False,True])
def test_combined_overview_preserves_visuals_and_releases_unused_model_role(monkeypatch,review_environment,drop_visual):
    from langchain_google_genai import ChatGoogleGenerativeAI
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatResult,ChatGeneration
    from app.services.document_visuals import _packet
    from app.services.evidence import evidence_spans
    async def run():
        async with review_environment(chat_fast_model='fast-'+uuid4().hex) as (pool,config):
            page=_packet(1,'a'*64,1,b'%PDF-controlled-original-page','application/pdf',32768)
            visuals={page['id']:page}
            citations={'p1':'Inspect every 17 days.'}
            spans=evidence_spans(citations)
            native=next(iter(spans))
            seen=[]
            async def generate(self,messages,**kwargs):
                content=messages[-1].content
                blocks=content if isinstance(content,list) else []
                files=[b for b in blocks if isinstance(b,dict) and b.get('type')=='file']
                data=json.loads(blocks[0]['text'] if blocks else content)
                schema=kwargs['response_json_schema']
                if 'proposed_point' in data:
                    name='rewrite'
                    result={'text':'Inspect every 17 days.','evidence':[native] if drop_visual else [native,page['id']]}
                elif 'question' in data:
                    name='coverage'
                    result={'requirements':[{'fact':'Inspect every 17 days.','evidence':[native],'covered':True}]}
                else:
                    name='support'
                    result={'verdicts':[{'index':0,'supported':True,'reason':'Controlled evidence'}]}
                expected_visual=name!='support' or not drop_visual
                assert bool(files)==expected_visual
                if files:
                    assert len(files)==1 and files[0]['base64']==page['data'] and files[0]['mime_type']==page['mime_type']
                assert self.model==(config.chat_model if expected_visual else config.chat_fast_model)
                seen.append(name)
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content=json.dumps(result),usage_metadata={'input_tokens':80,'output_tokens':20,'total_tokens':100}))])
            monkeypatch.setattr(ChatGoogleGenerativeAI,'_agenerate',generate)
            primary=_GoogleChatModel.model_construct(model=config.chat_model,max_output_tokens=4096,rate_limiter=None)
            fast=_GoogleChatModel.model_construct(model=config.chat_fast_model,max_output_tokens=4096,rate_limiter=None)
            monkeypatch.setattr(chat,'get_answer_model',lambda:primary)
            monkeypatch.setattr(chat,'get_fast_chat_model',lambda:fast)
            references=chat._ReferencedAnswer(answerable=True,claims=[chat._ClaimReferences(text='A proposed point.',evidence=[native,page['id']])])
            with budget.chat_budget('combined-mixed',lambda *a,**k:None):
                answer,claims,issues,_=await chat._verify_overview_plan(references,spans,citations,'Explain the manual.',visuals,1)
                assert budget._current.get()['calls']==3 and budget._current.get()['tokens']==300
            assert '17 days' in answer and issues==[] and sorted(seen)==['coverage','rewrite','support']
            assert [s['span_id'] for s in claims[0]['support']]==([native] if drop_visual else [native,page['id']])
            async with pool.acquire() as conn:
                rows=await conn.fetch('select status,actual_tokens,pending from chat_model_attempts where model=any($1::text[])',[config.chat_model,config.chat_fast_model])
            assert len(rows)==4
            assert sum(r['status']=='succeeded' and r['actual_tokens']==100 and not r['pending'] for r in rows)==3
            assert sum(r['status']=='cancelled' and r['actual_tokens']==0 and r['pending'] for r in rows)==1
    asyncio.run(run())


def test_schema_upgrade_keeps_old_reservations_conservative():
    from pathlib import Path
    async def run():
        conn=await asyncpg.connect(get_settings().database_url)
        try:
            async with conn.transaction():
                await conn.execute('create temporary table chat_model_attempts(id bigint,status text,reserved_tokens bigint,actual_tokens bigint) on commit drop')
                await conn.execute("insert into chat_model_attempts values(1,'reserved',5000,null),(2,'failed',4000,null)")
                sql=(Path(__file__).parents[1]/'app/db/schema.sql').read_text()
                migration=next(line for line in sql.splitlines() if line.startswith('alter table chat_model_attempts add column if not exists pending'))
                await conn.execute(migration)
                await conn.execute(migration)
                rows=await conn.fetch('select * from chat_model_attempts order by id')
                assert [(r['status'],r['reserved_tokens'],r['actual_tokens'],r['pending']) for r in rows]==[('reserved',5000,None,False),('failed',4000,None,False)]
        finally:
            await conn.close()
    asyncio.run(run())


@pytest.mark.parametrize('text',['\x00'*1200,'"'*1200,'\\'*1200,'\U0001f600'*1200])
def test_future_review_text_bound_covers_json_escaping(monkeypatch,text):
    monkeypatch.setattr(chat,'get_fast_chat_model',lambda:SimpleNamespace(model='test',max_output_tokens=4096))
    empty=[{'text':'','support':[{'citation':'p1'}]} for _ in range(2)]
    actual=[{**claim,'text':text} for claim in empty]
    template,_=chat._prepare_claim_checks(empty,{'p1':'A source fact.'},'What is the fact?',{})
    filled,_=chat._prepare_claim_checks(actual,{'p1':'A source fact.'},'What is the fact?',{})
    before=budget.google_call_estimates(chat._source_specs(template))
    after=budget.google_call_estimates(chat._source_specs(filled))
    growth=6*chat._OverviewClaim.model_json_schema()['properties']['text']['maxLength']
    assert all(value<=bound+(growth*2 if i==2 else growth) for i,(bound,value) in enumerate(zip(before,after)))
