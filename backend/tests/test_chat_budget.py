"""Quota admission uses the disposable database and no hosted services."""
import asyncio
import json
import time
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

_NVIDIA_CHAT=llm.ChatNVIDIA
_NVIDIA_RERANK=llm.NVIDIARerank


@pytest.mark.parametrize('mode',['invoke','stream','public'])
def test_provider_retries_have_safe_separate_local_trace_spans(monkeypatch,review_environment,mode):
    from langsmith import Client,trace,tracing_context
    from langsmith.run_trees import RunTree
    from langchain_google_genai import ChatGoogleGenerativeAI
    from langchain_core.messages import AIMessage,AIMessageChunk
    from langchain_core.outputs import ChatResult,ChatGeneration,ChatGenerationChunk
    from unittest.mock import AsyncMock
    class Outage(Exception):
        code=503
    calls=[]
    async def generate(*args,**kwargs):
        calls.append('attempt')
        if len(calls)==1: raise Outage('PRIVATE_PROVIDER_BODY_CANARY')
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content='PRIVATE_OUTPUT_CANARY',usage_metadata={'input_tokens':3,'output_tokens':2,'total_tokens':5}))])
    async def stream(*args,**kwargs):
        result=await generate(*args,**kwargs)
        yield ChatGenerationChunk(message=AIMessageChunk(content=result.generations[0].message.content,usage_metadata=result.generations[0].message.usage_metadata))
    def no_export(*args,**kwargs): raise AssertionError('Local tracing must not export')
    monkeypatch.setattr(RunTree,'post',no_export)
    monkeypatch.setattr(RunTree,'patch',no_export)
    monkeypatch.setattr(ChatGoogleGenerativeAI,'_agenerate',generate)
    monkeypatch.setattr(ChatGoogleGenerativeAI,'_astream',stream)
    monkeypatch.setattr(llm.asyncio,'sleep',AsyncMock())
    async def scenario():
        async with review_environment() as (pool,config):
            client=_GoogleChatModel.model_construct(model=config.chat_model,max_output_tokens=64,rate_limiter=None)
            with tracing_context(enabled='local',client=Client(api_url='http://127.0.0.1:9',api_key='offline-no-credential')),trace('Offline parent') as parent:
                with budget.chat_budget('trace-'+uuid4().hex,lambda *a,**k:None):
                    if mode=='stream':
                        assert len([c async for c in client._astream([HumanMessage(content='PRIVATE_SOURCE_CANARY')])])==1
                    elif mode=='public':
                        await client.ainvoke([HumanMessage(content='PRIVATE_SOURCE_CANARY')])
                    else:
                        await client._agenerate([HumanMessage(content='PRIVATE_SOURCE_CANARY')])
            def descendants(run):
                return [child for c in run.child_runs for child in [c,*descendants(c)]]
            children=[c for c in descendants(parent) if c.name=='Atlas inference attempt']
            assert len(children)==2 and len({c.id for c in children})==2
            assert all(c.run_type=='chain' for c in children)
            assert [c.outputs['status'] for c in children]==['failed','succeeded']
            assert children[0].outputs['provider_status']==503 and children[0].error
            assert children[1].outputs['usage']['total_tokens']==5 and not children[1].error
            assert all(c.trace_id==parent.trace_id and c.end_time for c in children)
            assert len({c.metadata['atlas_attempt_id'] for c in children})==2
            assert all(c.metadata['provider']=='google_genai' for c in children)
            assert 'PRIVATE_' not in json.dumps([c.model_dump(mode='json',exclude={'client'}) for c in children],default=str)
    asyncio.run(scenario())


@pytest.mark.parametrize('outcome',['succeeded','cancelled','operation_ended','thread'])
def test_nvidia_attempt_trace_finishes_without_leaking_context(monkeypatch,review_environment,outcome):
    from langsmith import trace,tracing_context
    from langsmith.run_helpers import get_current_run_tree
    async def scenario():
        async with review_environment(chat_provider='nvidia') as (pool,config):
            with tracing_context(enabled='local'),trace('Offline parent') as parent:
                with budget.chat_budget('nvidia-trace-'+uuid4().hex,lambda *a,**k:None):
                    if outcome=='operation_ended':
                        await budget._admit_call(config.chat_model,[],{},0,provider='nvidia',kind='rerank')
                    elif outcome=='thread':
                        def worker():
                            with budget.nvidia_request_in_thread(config.chat_model,[],{},kind='embedding') as record:
                                record['usage']={'total_tokens':5,'untrusted':'PRIVATE_USAGE_CANARY'}
                        await asyncio.to_thread(worker)
                    else:
                        async def request():
                            async with budget.nvidia_request(config.chat_model,[],{},kind='rerank') as record:
                                if outcome=='cancelled': raise asyncio.CancelledError()
                                record['usage']={'total_tokens':5}
                        if outcome=='cancelled':
                            with pytest.raises(asyncio.CancelledError): await request()
                        else: await request()
                    assert get_current_run_tree() is parent
            span=parent.child_runs[0]
            assert len(parent.child_runs)==1 and span.end_time
            assert span.outputs['status']==('succeeded' if outcome=='thread' else outcome)
            assert span.metadata['provider']=='nvidia' and span.metadata['atlas_attempt_id']
            assert bool(span.error)==(outcome in ('cancelled','operation_ended'))
            assert 'PRIVATE_' not in json.dumps(span.model_dump(mode='json',exclude={'client'}),default=str)
    asyncio.run(scenario())


@pytest.mark.parametrize('failure',['disabled','start','finish'])
def test_telemetry_failure_cannot_change_inference_or_ledger(monkeypatch,review_environment,caplog,failure):
    from langsmith import run_helpers,run_trees,utils
    from langchain_google_genai import ChatGoogleGenerativeAI
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatResult,ChatGeneration
    from unittest.mock import AsyncMock
    exports=[]
    def post(*args,**kwargs):
        exports.append('start')
        if failure=='start': raise RuntimeError('PRIVATE_TRACE_FAILURE_CANARY')
    def patch(*args,**kwargs):
        exports.append('finish')
        if failure=='finish': raise RuntimeError('PRIVATE_TRACE_FAILURE_CANARY')
    monkeypatch.setattr(utils,'tracing_is_enabled',lambda *a,**k:failure!='disabled')
    monkeypatch.setattr(run_trees.RunTree,'from_runnable_config',lambda *a,**k:None)
    monkeypatch.setattr(run_helpers,'get_current_run_tree',lambda:None)
    monkeypatch.setattr(run_trees.RunTree,'post',post)
    monkeypatch.setattr(run_trees.RunTree,'patch',patch)
    generate=AsyncMock(return_value=ChatResult(generations=[ChatGeneration(message=AIMessage(content='Controlled result'))]))
    monkeypatch.setattr(ChatGoogleGenerativeAI,'_agenerate',generate)
    async def scenario():
        async with review_environment() as (pool,config):
            run_id='trace-failure-'+uuid4().hex
            with budget.chat_budget(run_id,lambda *a,**k:None):
                result=await _GoogleChatModel.model_construct(model=config.chat_model,max_output_tokens=64,rate_limiter=None)._agenerate([])
                assert result.generations[0].text=='Controlled result'
            async with pool.acquire() as conn:
                assert await conn.fetchval('select status from chat_model_attempts where run_id=$1',run_id)=='succeeded'
    asyncio.run(scenario())
    assert generate.await_count==1
    assert exports==([] if failure=='disabled' else ['start'] if failure=='start' else ['start','finish'])
    assert 'PRIVATE_' not in caplog.text


@pytest.mark.parametrize('workflow',['pipeline','rca','compliance'])
def test_standalone_runtime_workflows_cannot_bypass_operation_cap(monkeypatch,review_environment,workflow):
    from app.services import pipeline,persistence
    from app.workflows import rca,compliance
    from langchain_nvidia_ai_endpoints import ChatNVIDIA as SDKChat
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatResult,ChatGeneration
    from unittest.mock import AsyncMock
    async def run():
        async with review_environment(chat_provider='nvidia',chat_max_model_calls=1) as (pool,config):
            calls=[]
            async def generate(*args,**kwargs):
                calls.append('request')
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content='Controlled response'))])
            monkeypatch.setattr(SDKChat,'_agenerate',generate)
            client=_NVIDIA_CHAT.model_construct(model=config.chat_model,max_tokens=64,rate_limiter=None)
            async def events(*args,**kwargs):
                yield {'step':'start','message':'Controlled workflow'}
                await client.ainvoke([HumanMessage(content='Controlled source')])
                await client.ainvoke([HumanMessage(content='Controlled source')])
                yield {'step':'complete','result':{}}
            if workflow=='pipeline':
                monkeypatch.setattr(pipeline,'get_pool',lambda:pool)
                monkeypatch.setattr(pipeline,'_ingest_records',events)
                output=[event async for event in pipeline.ingest_records({})]
            else:
                module=rca if workflow=='rca' else compliance
                from app.workflows import chat
                async def in_scope(*args,**kwargs): return {'scope':'in_scope','intent':workflow,'clarify':''}
                monkeypatch.setattr(chat,'_triage',in_scope)
                monkeypatch.setattr(module,'get_pool',lambda:pool)
                monkeypatch.setattr(persistence,'graph_is_current',AsyncMock(return_value=True))
                monkeypatch.setattr(module,'save_workflow_run',AsyncMock())
                monkeypatch.setattr(module,'get_rca_graph' if workflow=='rca' else 'get_compliance_graph',lambda:SimpleNamespace(astream=events))
                output=[json.loads(event.removeprefix('data: ')) async for event in
                    (rca.run_rca_events('Controlled question') if workflow=='rca' else compliance.run_compliance_events('Controlled question'))]
            assert calls==['request']
            assert any(e['step']=='budget_rejected' for e in output)
            assert output[-1]['step']=='error' and not any(e['step']=='complete' for e in output)
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where model=$1',config.chat_model)==1
    asyncio.run(run())


@pytest.fixture
def upload_environment(monkeypatch,review_environment):
    from app.services.document_jobs import RunRegistry,RUN_SQL
    @asynccontextmanager
    async def environment(**overrides):
        async with review_environment(**overrides) as (pool,config):
            registry=RunRegistry()
            registry._pool=pool
            job_id=uuid4().hex
            async with pool.acquire() as conn:
                await conn.execute(RUN_SQL)
                row=await conn.fetchrow("""insert into runs(id,kind,label,status,inputs)
                    values($1,'document_ingest','Controlled budget case','running',$2::jsonb) returning *""",
                    job_id,json.dumps([{'system':'test','filename':'source.pdf','data':'b3JpZ2luYWwgYnl0ZXM='}]))
            try:
                yield registry,row,pool,config
            finally:
                await registry.close()
                async with pool.acquire() as conn:
                    await conn.execute('delete from runs where id=$1',job_id)
    return environment


def test_standalone_stream_closes_without_leaking_context_between_tasks(review_environment):
    async def run():
        async with review_environment():
            seen=[]
            closed=[]
            @budget.budgeted_workflow()
            async def events():
                try:
                    seen.append(budget._current.get())
                    yield {'step':'start'}
                    await asyncio.Event().wait()
                finally:
                    closed.append(True)
            stream=events()
            assert (await anext(stream))['step']=='start'
            assert budget._current.get() is None
            await asyncio.create_task(stream.aclose())
            assert budget._current.get() is None and closed==[True]
            assert seen[0]['blocked'] and seen[0]['deadline']==0
    asyncio.run(run())


@pytest.mark.parametrize('close_in_other_task', [False, True])
def test_chat_stream_releases_caller_context_and_closes_graph(monkeypatch, review_environment, close_in_other_task):
    from app.services import persistence
    from unittest.mock import AsyncMock
    async def run():
        async with review_environment() as (pool, config):
            seen, closed = [], []
            async def graph_events(*args, **kwargs):
                try:
                    seen.append(budget._current.get())
                    yield {'step': 'probe', 'message': 'Controlled stream pause'}
                    await asyncio.Event().wait()
                finally:
                    closed.append(True)
            monkeypatch.setattr(chat, 'get_pool', lambda: pool)
            monkeypatch.setattr(chat, 'get_chat_graph', lambda: SimpleNamespace(astream=graph_events))
            monkeypatch.setattr(persistence, 'graph_is_current', AsyncMock(return_value=True))
            events = chat.run_chat_events('Controlled question')
            assert json.loads((await anext(events)).removeprefix('data: '))['step'] == 'start'
            assert json.loads((await anext(events)).removeprefix('data: '))['step'] == 'probe'
            try:
                assert budget._current.get() is None
            finally:
                if close_in_other_task:
                    await asyncio.create_task(events.aclose())
                else:
                    await events.aclose()
            assert closed == [True]
            assert budget._current.get() is None
            assert seen[0]['blocked'] and seen[0]['deadline'] == 0
    asyncio.run(run())


def test_chat_reports_admission_before_inference_finishes(monkeypatch, review_environment):
    from contextlib import aclosing
    from unittest.mock import AsyncMock

    from langgraph.graph import END, START, StateGraph

    from app.services import persistence

    async def run():
        async with review_environment() as (pool, config):
            held = asyncio.Event()

            async def infer(state):
                attempt = await budget.admit_google_call(config.chat_model, [HumanMessage(content='Evidence')], {}, 256)
                try:
                    await held.wait()
                finally:
                    await budget.finish_google_call(attempt, status='cancelled')
                return {}

            graph = StateGraph(chat.ChatState)
            graph.add_node('infer', infer)
            graph.add_edge(START, 'infer')
            graph.add_edge('infer', END)
            compiled = graph.compile()
            monkeypatch.setattr(chat, 'get_pool', lambda: pool)
            monkeypatch.setattr(chat, 'get_chat_graph', lambda: compiled)
            monkeypatch.setattr(persistence, 'graph_is_current', AsyncMock(return_value=True))
            async with aclosing(chat.run_chat_events('Controlled question')) as events:
                start = json.loads((await anext(events)).removeprefix('data: '))
                async with asyncio.timeout(3):
                    event = json.loads((await anext(events)).removeprefix('data: '))
                assert event['step'] == 'model_attempt'
                assert event['run_id'] == start['run_id']
                assert event['attempt_id'] > 0
                assert not held.is_set()
                assert budget._current.get() is None

    asyncio.run(run())


def test_standalone_stream_deadline_is_terminal_and_closes_source(review_environment):
    async def run():
        async with review_environment(chat_timeout_seconds=0.03):
            closed=[]
            @budget.budgeted_workflow()
            async def events():
                try:
                    yield {'step':'start'}
                    await asyncio.Event().wait()
                finally:
                    closed.append(True)
            output=[event async for event in events()]
            assert closed==[True] and output[-1]['step']=='error'
            assert output[-1]['error_type']=='TimeoutError' and budget._current.get() is None
    asyncio.run(run())


def test_nested_pipeline_cannot_reset_parent_budget(monkeypatch,review_environment):
    from app.services import pipeline
    async def run():
        async with review_environment(chat_provider='nvidia',chat_max_model_calls=1) as (pool,config):
            async def admit():
                async with budget.nvidia_request(config.chat_model,[],{},kind='embedding'):
                    pass
            async def events(*args):
                await admit()
                yield {'step':'complete'}
            monkeypatch.setattr(pipeline,'get_pool',lambda:pool)
            monkeypatch.setattr(pipeline,'_ingest_records',events)
            with budget.chat_budget('parent-operation',lambda *a,**k:None),pytest.raises(budget.ChatBudgetExceeded):
                await admit()
                await _collect_events(pipeline.ingest_records({}))
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where model=$1 and run_id=$2',config.chat_model,'parent-operation')==1
    asyncio.run(run())


@pytest.mark.parametrize('kind',['nvidia_chat','google_chat','embedding'])
def test_upload_job_enforces_inference_cap_and_retains_inputs(monkeypatch,upload_environment,kind):
    from app.services import document_ingest,rate_limit
    from app.services.embeddings import EmbeddingClient
    from langchain_nvidia_ai_endpoints import ChatNVIDIA as SDKChat
    from langchain_google_genai import ChatGoogleGenerativeAI as SDKGoogle
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatResult,ChatGeneration
    async def run():
        provider='google_genai' if kind=='google_chat' else 'nvidia'
        async with upload_environment(chat_provider=provider,chat_max_model_calls=1) as (registry,row,pool,config):
            calls=[]
            monkeypatch.setattr(rate_limit,'get_rate_limiter',lambda:SimpleNamespace(acquire=lambda **k:True))
            if kind=='embedding':
                client=EmbeddingClient(config.chat_model)
                def query(text):
                    calls.append(text)
                    return [1.0]
                client._embedder=SimpleNamespace(embed_query=query)
                async def invoke(): await asyncio.to_thread(client.embed_query,'Controlled source')
            else:
                async def generate(*args,**kwargs):
                    calls.append('request')
                    return ChatResult(generations=[ChatGeneration(message=AIMessage(content='Controlled response'))])
                monkeypatch.setattr(SDKGoogle if provider=='google_genai' else SDKChat,'_agenerate',generate)
                client=(_GoogleChatModel.model_construct(model=config.chat_model,max_output_tokens=64,rate_limiter=None)
                        if provider=='google_genai' else _NVIDIA_CHAT.model_construct(model=config.chat_model,max_tokens=64,rate_limiter=None))
                async def invoke(): await client.ainvoke([HumanMessage(content='Controlled source')])
            async def ingest(items,**options):
                assert items==[('test','source.pdf',b'original bytes')]
                yield {'step':'saved','message':'Original retained'}
                await invoke()
                await invoke()
                yield {'step':'done','message':'Finished'}
            monkeypatch.setattr(document_ingest,'ingest_documents_events',ingest)
            await registry._run(row)
            assert len(calls)==1
            async with pool.acquire() as conn:
                job=await conn.fetchrow('select status,inputs from runs where id=$1',row['id'])
                events=[json.loads(r['event']) for r in await conn.fetch('select event from run_events where job_id=$1 order by id',row['id'])]
                attempts=await conn.fetch('select provider,kind,status from chat_model_attempts where run_id=$1',row['id'])
            assert job['status']=='error' and job['inputs']==row['inputs']
            assert any(e['step']=='saved' for e in events) and any(e['step']=='budget_rejected' for e in events)
            assert len(attempts)==1 and attempts[0]['status']=='succeeded'
            assert attempts[0]['provider']==provider and attempts[0]['kind']==('embedding' if kind=='embedding' else 'chat')
    asyncio.run(run())


def test_upload_job_restart_keeps_prior_inference_allowance(monkeypatch,upload_environment):
    from app.services import document_ingest,rate_limit
    from app.services.document_jobs import RunRegistry
    from app.services.embeddings import EmbeddingClient
    async def run():
        async with upload_environment(chat_provider='nvidia',chat_max_model_calls=1) as (first,row,pool,config):
            calls=[]
            seen=asyncio.Event()
            client=EmbeddingClient(config.chat_model)
            def query(text):
                calls.append(text)
                return [1.0]
            client._embedder=SimpleNamespace(embed_query=query)
            monkeypatch.setattr(rate_limit,'get_rate_limiter',lambda:SimpleNamespace(acquire=lambda **k:True))
            async def ingest(items,**options):
                yield {'step':'saved','message':'Original retained'}
                await asyncio.to_thread(client.embed_query,'Controlled source')
                seen.set()
                await asyncio.Event().wait()
            monkeypatch.setattr(document_ingest,'ingest_documents_events',ingest)
            async with pool.acquire() as conn:
                await conn.execute("update runs set status='queued' where id=$1",row['id'])
            await first.initialize(pool)
            await asyncio.wait_for(seen.wait(),5)
            await first.close()
            recovered=RunRegistry()
            try:
                await recovered.initialize(pool)
                events=await asyncio.wait_for(_collect_events(recovered.stream(row['id'])),8)
                assert calls==['Controlled source'] and events[-1]['status']=='error'
                assert any(e['step']=='recovered' for e in events)
                assert any('does not reset prior usage' in e.get('message','') for e in events)
                async with pool.acquire() as conn:
                    job=await conn.fetchrow('select inputs,attempts from runs where id=$1',row['id'])
                    assert job['inputs']==row['inputs'] and job['attempts']==2
                    assert await conn.fetchval('select count(*) from chat_model_attempts where run_id=$1',row['id'])==1
            finally:
                await recovered.close()
    asyncio.run(run())


async def _collect_events(events):
    return [event async for event in events]


def test_upload_job_stall_closes_processing_waits_and_retains_input(monkeypatch,upload_environment):
    # WP-07: the stall watchdog replaced the single job deadline; a stalled upload waits instead of failing.
    from app import config as app_config
    from app.services import document_ingest
    async def run():
        async with upload_environment() as (registry,row,pool,config):
            monkeypatch.setattr(app_config,'get_settings',lambda:SimpleNamespace(upload_stall_seconds=0.05))
            closed=[]
            async def ingest(items,**options):
                try:
                    yield {'step':'saved','message':'Original retained'}
                    await asyncio.Event().wait()
                finally:
                    closed.append(True)
            monkeypatch.setattr(document_ingest,'ingest_documents_events',ingest)
            await asyncio.wait_for(registry._run(row),3)
            async with pool.acquire() as conn:
                job=await conn.fetchrow('select status,inputs,wait_reason from runs where id=$1',row['id'])
            assert closed==[True] and job['status']=='waiting' and job['inputs']==row['inputs']
            assert 'No upload progress' in job['wait_reason']
    asyncio.run(run())


@pytest.mark.parametrize('outcome',['succeeded','failed','pending','unsent'])
def test_persistent_operation_reconciles_retained_token_capacity(review_environment,outcome):
    async def run():
        async with review_environment(chat_provider='nvidia',chat_max_estimated_tokens=2000) as (pool,config):
            async def admit(): return await budget._admit_call(config.chat_model,[],{},0,provider='nvidia',kind='embedding')
            with budget.chat_budget('persistent-tokens',lambda *a,**k:None,persistent=True):
                first=await admit()
                if outcome!='pending':
                    await budget.finish_google_call(first,status='cancelled' if outcome=='unsent' else outcome,
                        usage={'total_tokens':10} if outcome=='succeeded' else None)
                    if outcome=='unsent':
                        async with pool.acquire() as conn:
                            await conn.execute("update chat_model_attempts set actual_tokens=0 where id=$1",first)
            with budget.chat_budget('persistent-tokens',lambda *a,**k:None,persistent=True):
                if outcome in ('succeeded','unsent'):
                    await admit()
                else:
                    with pytest.raises(budget.ChatBudgetExceeded,match='retained'):
                        await admit()
    asyncio.run(run())


def test_concurrent_recovered_operations_cannot_reset_call_allowance(review_environment):
    async def run():
        async with review_environment(chat_provider='nvidia',chat_max_model_calls=1) as (pool,config):
            async def attempt():
                with budget.chat_budget('persistent-race',lambda *a,**k:None,persistent=True):
                    return await budget._admit_call(config.chat_model,[],{},0,provider='nvidia',kind='embedding')
            results=await asyncio.gather(attempt(),attempt(),return_exceptions=True)
            assert sum(isinstance(r,int) for r in results)==1
            assert sum(isinstance(r,budget.ChatBudgetExceeded) for r in results)==1
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where run_id=$1','persistent-race')==1
    asyncio.run(run())


def test_document_type_fallback_does_not_swallow_budget_rejection(monkeypatch):
    from app.services import doc_extract
    class Model:
        async def ainvoke(self,*args,**kwargs):
            raise budget.ChatBudgetExceeded('Retained job budget exhausted')
    monkeypatch.setattr(doc_extract,'get_extract_model',lambda:Model())
    with pytest.raises(budget.ChatBudgetExceeded):
        asyncio.run(doc_extract.classify_doc_type(SimpleNamespace(markdown='Controlled source',title='Source')))


def test_native_pdf_custody_and_per_document_embedding_budgets(monkeypatch,upload_environment):
    import base64
    from pathlib import Path
    from app import db,config as app_config
    from app.services import embeddings,rate_limit
    from app.services.documents import sha256_of
    async def run():
        async with upload_environment(chat_provider='nvidia',chat_max_model_calls=1,embeddings_enabled=True,
                embedding_model='controlled-embedding') as (registry,row,pool,config):
            system='budget-custody-'+uuid4().hex
            root=Path(__file__).parent/'fixtures/manual_exam/controlled'
            sources=[(system+str(i),(root/name).read_bytes()) for i,name in enumerate(('site-register.pdf','maintenance-rev-a.pdf'))]
            inputs=json.dumps([{'system':name,'filename':'source.pdf','data':base64.b64encode(data).decode('ascii')} for name,data in sources])
            monkeypatch.setenv('DOCLING_ENABLED','false')
            monkeypatch.setattr(db,'get_pool',lambda:pool)
            monkeypatch.setattr(app_config,'get_settings',lambda:config)
            monkeypatch.setattr(rate_limit,'get_rate_limiter',lambda:SimpleNamespace(acquire=lambda **k:True))
            client=embeddings.EmbeddingClient(config.embedding_model)
            calls=[]
            def embed(texts):
                calls.append(list(texts))
                return [[1.0]+[0.0]*2047 for _ in texts]
            client._embedder=SimpleNamespace(max_batch_size=1,embed_documents=embed)
            monkeypatch.setattr(embeddings,'get_embedding_client',lambda:client)
            async with pool.acquire() as conn:
                row=await conn.fetchrow('update runs set inputs=$2::jsonb where id=$1 returning *',row['id'],inputs)
            try:
                # WP-07: each document has its own embedding budget, so the job's CHAT_MAX_MODEL_CALLS=1 no longer
                # stops the second document. Budget refusal itself is tested in test_ingestion_robustness.py.
                await registry._run(row)
                async with pool.acquire() as conn:
                    job=await conn.fetchrow('select status,inputs from runs where id=$1',row['id'])
                    for i,(name,data) in enumerate(sources):
                        saved=await conn.fetchrow('select id,status,parsed from document_parses where sha256=$1',sha256_of(data))
                        parsed=json.loads(saved['parsed'])
                        chunks=await conn.fetch('select text,embedding from document_chunks where document_id=$1',saved['id'])
                        assert saved['status']=='processed'
                        assert 'original_pdf_b64' not in parsed['raw']
                        assert bytes(await conn.fetchval('select bytes from document_originals where document_id=$1',saved['id']))==data
                        assert chunks and all(c['text'].strip() and c['embedding'] is not None for c in chunks)
                        assert await conn.fetchval('select count(*) from chat_model_attempts where run_id=$1 and item=$2',row['id'],'embed:'+sha256_of(data))==len(chunks)
                assert job['status']=='done'
                assert len(calls)==2
            finally:
                async with pool.acquire() as conn:
                    await conn.execute('delete from document_parses where system=any($1::text[])',[name for name,data in sources])
                    await conn.execute('delete from connectors where name=any($1::text[])',[name for name,data in sources])
                    await conn.execute('delete from chat_model_attempts where run_id=$1',row['id'])
    asyncio.run(run())


@pytest.mark.parametrize('kind',['chat','rerank','embedding'])
def test_nvidia_calls_share_the_turn_cap_and_durable_ledger(monkeypatch,review_environment,kind):
    from langchain_nvidia_ai_endpoints import ChatNVIDIA as SDKChat
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatResult,ChatGeneration
    from langchain_core.documents import Document
    from app.services.embeddings import EmbeddingClient
    from app.services import rate_limit
    async def run():
        async with review_environment(chat_provider='nvidia',chat_max_model_calls=1) as (pool,config):
            calls=[]
            async def permit(**kwargs): return True
            limiter=SimpleNamespace(acquire=lambda **kwargs:True,aacquire=permit)
            monkeypatch.setattr(llm,'get_rate_limiter',lambda:limiter)
            monkeypatch.setattr(rate_limit,'get_rate_limiter',lambda:limiter)
            if kind=='chat':
                async def generate(*args,**kwargs):
                    calls.append(kind)
                    return ChatResult(generations=[ChatGeneration(message=AIMessage(content='Controlled response',usage_metadata={'input_tokens':20,'output_tokens':10,'total_tokens':30}))])
                monkeypatch.setattr(SDKChat,'_agenerate',generate)
                client=_NVIDIA_CHAT.model_construct(model=config.chat_model,max_tokens=64,rate_limiter=None)
                async def invoke(): return await client.ainvoke([HumanMessage(content='Source question')])
            elif kind=='rerank':
                client=_NVIDIA_RERANK.model_construct(model=config.chat_model,top_n=1)
                async def generate(**kwargs):
                    calls.append(kind)
                    return json.dumps({'rankings':[{'index':0,'logit':1.0}]})
                client._async_client=SimpleNamespace(aget_req=generate)
                async def invoke(): return await client.acompress_documents([Document(page_content='Source fact')],'Question')
            else:
                client=EmbeddingClient(config.chat_model)
                def generate(text):
                    calls.append(kind)
                    return [1.0]
                client._embedder=SimpleNamespace(embed_query=generate)
                async def invoke(): return await asyncio.to_thread(client.embed_query,'Question')
            with budget.chat_budget('nvidia-cap',lambda *a,**k:None):
                await invoke()
                with pytest.raises(budget.ChatBudgetExceeded):
                    await invoke()
            assert calls==[kind]
            async with pool.acquire() as conn:
                rows=await conn.fetch('select provider,kind,status,actual_tokens from chat_model_attempts where model=$1',config.chat_model)
            assert len(rows)==1 and (rows[0]['provider'],rows[0]['kind'],rows[0]['status'])==('nvidia',kind,'succeeded')
            assert rows[0]['actual_tokens']==(30 if kind=='chat' else None)
    asyncio.run(run())


@pytest.mark.parametrize('kind',['embedding','rerank'])
def test_nvidia_tool_batches_cannot_bypass_the_turn_cap(monkeypatch,review_environment,kind):
    from app.services.embeddings import EmbeddingClient
    from app.services import rate_limit
    from langchain_core.documents import Document
    async def run():
        async with review_environment(chat_provider='google_genai',chat_max_model_calls=1) as (pool,config):
            calls=[]
            async def permit(**kwargs): return True
            limiter=SimpleNamespace(acquire=lambda **kwargs:True,aacquire=permit)
            monkeypatch.setattr(llm,'get_rate_limiter',lambda:limiter)
            monkeypatch.setattr(rate_limit,'get_rate_limiter',lambda:limiter)
            if kind=='embedding':
                client=EmbeddingClient(config.chat_model)
                def generate(texts):
                    calls.append(list(texts))
                    return [[1.0] for _ in texts]
                client._embedder=SimpleNamespace(max_batch_size=2,embed_documents=generate)
                async def invoke(): return await asyncio.to_thread(client.embed,['First','Second','Third'])
            else:
                client=_NVIDIA_RERANK.model_construct(model=config.chat_model,top_n=3,max_batch_size=2)
                async def generate(*,payload,**kwargs):
                    calls.append([p['text'] for p in payload['passages']])
                    return json.dumps({'rankings':[{'index':0,'logit':1.0}]})
                client._async_client=SimpleNamespace(aget_req=generate)
                async def invoke(): return await client.acompress_documents([Document(page_content=t) for t in ('First','Second','Third')],'Question')
            with budget.chat_budget('tool-batches',lambda *a,**k:None),pytest.raises(budget.ChatBudgetExceeded):
                await invoke()
            assert calls==[['First','Second']]
            if kind=='embedding': assert client.available
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where model=$1 and provider=$2 and kind=$3',config.chat_model,'nvidia',kind)==1
    asyncio.run(run())


@pytest.mark.parametrize('outcome',['succeeded','failed','cancelled'])
def test_nvidia_streams_reconcile_only_completed_usage(monkeypatch,review_environment,outcome):
    from langchain_nvidia_ai_endpoints import ChatNVIDIA as SDKChat
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk
    async def run():
        async with review_environment(chat_provider='nvidia') as (pool,config):
            calls=[]
            async def stream(*args,**kwargs):
                calls.append('request')
                yield ChatGenerationChunk(message=AIMessageChunk(content='Controlled ',usage_metadata={'input_tokens':20,'output_tokens':0,'total_tokens':20}))
                if outcome=='cancelled': raise asyncio.CancelledError()
                if outcome=='failed': raise RuntimeError('Controlled transport failure')
                yield ChatGenerationChunk(message=AIMessageChunk(content='response',usage_metadata={'input_tokens':0,'output_tokens':10,'total_tokens':10}))
            monkeypatch.setattr(SDKChat,'_astream',stream)
            client=_NVIDIA_CHAT.model_construct(model=config.chat_model,max_tokens=64,rate_limiter=None)
            async def consume():
                return [chunk async for chunk in client.astream([HumanMessage(content='Source question')])]
            with budget.chat_budget('nvidia-stream',lambda *a,**k:None):
                if outcome=='succeeded': await consume()
                else:
                    with pytest.raises(asyncio.CancelledError if outcome=='cancelled' else RuntimeError):
                        await consume()
            async with pool.acquire() as conn:
                row=await conn.fetchrow('select status,actual_tokens,reserved_tokens from chat_model_attempts where model=$1',config.chat_model)
            assert calls==['request'] and row['status']==outcome
            assert row['actual_tokens']==(30 if outcome=='succeeded' else None) and row['reserved_tokens']>64
    asyncio.run(run())


def test_nvidia_429_survives_turns_without_blocking_google(review_environment):
    from requests import Response,HTTPError
    async def run():
        async with review_environment(chat_fast_model='other-'+uuid4().hex) as (pool,config):
            response=Response()
            response.status_code=429
            with budget.chat_budget('nvidia-cooldown',lambda *a,**k:None),pytest.raises(HTTPError):
                async with budget.nvidia_request(config.chat_model,[],{},kind='rerank'):
                    raise HTTPError('Controlled limit',response=response)
            with budget.chat_budget('new-turn',lambda *a,**k:None),pytest.raises(budget.ChatBudgetExceeded,match='429'):
                async with budget.nvidia_request(config.chat_fast_model,[],{},kind='chat'):
                    pytest.fail('Do not switch NVIDIA models after an unknown-scope cooldown')
            with budget.chat_budget('independent-provider',lambda *a,**k:None):
                id=await budget.admit_google_call(config.chat_model,[],{},64)
                await budget.finish_google_call(id,status='succeeded',usage={'total_tokens':30})
            async with pool.acquire() as conn:
                rows=await conn.fetch('select provider,status,actual_tokens,provider_status from chat_model_attempts where model=$1 order by id',config.chat_model)
            assert [(r['provider'],r['status'],r['actual_tokens'],r['provider_status']) for r in rows]==[('nvidia','failed',None,429),('google_genai','succeeded',30,None)]
    asyncio.run(run())


@pytest.mark.parametrize('method',['embed_query','embed'])
def test_retired_embedding_model_410_is_recorded_and_visible(monkeypatch,review_environment,caplog,method):
    from requests import Response
    from app.services.embeddings import EmbeddingClient
    from app.services import rate_limit
    async def run():
        async with review_environment(chat_provider='nvidia') as (pool,config):
            monkeypatch.setattr(rate_limit,'get_rate_limiter',lambda:SimpleNamespace(acquire=lambda **k:True))
            response=Response()
            response.status_code=410
            response.headers['Retry-After']='120'
            def gone(payload):
                # The pinned SDK raises a bare Exception and keeps the HTTP response on its client.
                raise Exception('[410] Gone PRIVATE_PROVIDER_BODY_CANARY')
            client=EmbeddingClient(config.chat_model)
            client._embedder=SimpleNamespace(_client=SimpleNamespace(last_response=response),embed_query=gone,embed_documents=gone,max_batch_size=50)
            events=[]
            with budget.chat_budget('retired-'+uuid4().hex,lambda *a,**k:events.append((a,k))):
                result=await asyncio.to_thread(getattr(client,method),'Controlled source' if method=='embed_query' else ['Controlled source'])
            assert result is None and not client.available
            async with pool.acquire() as conn:
                row=await conn.fetchrow('select provider,kind,status,provider_status,provider_retry_after from chat_model_attempts where model=$1',config.chat_model)
            assert tuple(row)==('nvidia','embedding','failed',410,120.0)
            finished=[k for a,k in events if a[0]=='model_attempt_finished']
            assert [(k['provider_status'],k['retry_after_seconds']) for k in finished]==[(410,120.0)]
            assert any('provider HTTP 410' in a[1] for a,k in events if a[0]=='model_attempt_finished')
    with caplog.at_level('WARNING',logger='app.services.embeddings'):
        asyncio.run(run())
    assert 'provider HTTP 410' in caplog.text and 'PRIVATE_PROVIDER_BODY_CANARY' not in caplog.text


def test_rejected_embedding_input_raises_without_service_back_off(monkeypatch,review_environment):
    from requests import Response
    from app.services.embeddings import EmbeddingClient, EmbeddingRejected
    from app.services import rate_limit
    async def run():
        async with review_environment(chat_provider='nvidia') as (pool,config):
            monkeypatch.setattr(rate_limit,'get_rate_limiter',lambda:SimpleNamespace(acquire=lambda **k:True))
            response=Response()
            response.status_code=422
            def rejected(payload): raise Exception('input rejected by content safety screening')
            client=EmbeddingClient(config.chat_model)
            client._embedder=SimpleNamespace(_client=SimpleNamespace(last_response=response),embed_documents=rejected,max_batch_size=50)
            with budget.chat_budget('rejected-'+uuid4().hex,lambda *a,**k:None):
                with pytest.raises(EmbeddingRejected):
                    await asyncio.to_thread(client.embed,['Controlled source'])
            assert client.available
            async with pool.acquire() as conn:
                assert await conn.fetchval('select provider_status from chat_model_attempts where model=$1',config.chat_model)==422
    asyncio.run(run())


@pytest.mark.parametrize('path',['sync','async'])
def test_retired_reranker_410_is_recorded_and_visible(monkeypatch,review_environment,caplog,path):
    from langchain_core.documents import Document
    from requests import Response
    from app.services import llm, rate_limit
    async def run():
        async with review_environment(chat_provider='nvidia') as (pool,config):
            limiter=SimpleNamespace(acquire=lambda **k:True)
            async def aacquire(**k): return True
            limiter.aacquire=aacquire
            monkeypatch.setattr(llm,'get_rate_limiter',lambda:limiter)
            response=Response()
            response.status_code=410
            response.headers['Retry-After']='60'
            from pydantic import BaseModel
            from langchain_nvidia_ai_endpoints import NVIDIARerank
            # Keep the SDK's rank path; replace only network construction/I/O.
            monkeypatch.setattr(NVIDIARerank,'__init__',BaseModel.__init__)
            ranker=_NVIDIA_RERANK(model=config.chat_model,top_n=2)  # The fixture deletes this model's ledger rows.
            def gone(*a,**k): raise Exception('[410] Gone PRIVATE_PROVIDER_BODY_CANARY')
            async def agone(*a,**k): gone()
            # The pinned SDK raises a bare Exception and keeps the HTTP response on its client.
            fake=SimpleNamespace(last_response=response,get_req=gone,aget_req=agone)
            ranker._client=fake
            ranker._async_client=fake
            docs=[Document(page_content='a'),Document(page_content='b')]
            with budget.chat_budget('rerank-'+uuid4().hex,lambda *a,**k:None):
                with pytest.raises(Exception):
                    if path=='sync':
                        await asyncio.to_thread(ranker.compress_documents,documents=docs,query='q')
                    else:
                        await ranker.acompress_documents(documents=docs,query='q')
            async with pool.acquire() as conn:
                row=await conn.fetchrow("select kind,status,provider_status,provider_retry_after from chat_model_attempts where model=$1 and kind='rerank' order by id desc limit 1",ranker.model)
            assert tuple(row)==('rerank','failed',410,60.0)
    with caplog.at_level('WARNING',logger='app.services.llm'):
        asyncio.run(run())
    assert 'provider HTTP 410' in caplog.text and 'PRIVATE_PROVIDER_BODY_CANARY' not in caplog.text


def test_embedding_thread_cannot_start_another_batch_after_turn_exit(monkeypatch,review_environment):
    import threading
    from app.services.embeddings import EmbeddingClient
    from app.services import rate_limit
    async def run():
        async with review_environment() as (pool,config):
            loop=asyncio.get_running_loop()
            started=asyncio.Event()
            finished=asyncio.Event()
            release=threading.Event()
            calls,errors=[],[]
            monkeypatch.setattr(rate_limit,'get_rate_limiter',lambda:SimpleNamespace(acquire=lambda **kwargs:True))
            client=EmbeddingClient(config.chat_model)
            def generate(texts):
                calls.append(list(texts))
                loop.call_soon_threadsafe(started.set)
                assert release.wait(3)
                return [[1.0]]
            client._embedder=SimpleNamespace(max_batch_size=1,embed_documents=generate)
            def work():
                try: client.embed(['First','Second'])
                except Exception as error: errors.append(error)
                finally: loop.call_soon_threadsafe(finished.set)
            try:
                with budget.chat_budget('ended-turn',lambda *a,**k:None):
                    task=asyncio.create_task(asyncio.to_thread(work))
                    await asyncio.wait_for(started.wait(),2)
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError): await task
            finally:
                release.set()
            await asyncio.wait_for(finished.wait(),2)
            assert calls==[['First']] and len(errors)==1 and isinstance(errors[0],budget.ChatBudgetExceeded)
            async with pool.acquire() as conn:
                row=await conn.fetchrow('select status,actual_tokens from chat_model_attempts where model=$1',config.chat_model)
            assert row['status']=='succeeded' and row['actual_tokens'] is None
    asyncio.run(run())


def test_nvidia_sync_admission_on_the_event_loop_stops_without_deadlock(review_environment):
    async def run():
        async with review_environment() as (pool,config):
            with budget.chat_budget('wrong-thread',lambda *a,**k:None),pytest.raises(budget.ChatBudgetExceeded,match='worker thread'):
                with budget.nvidia_request_in_thread(config.chat_model,[],{},kind='embedding'):
                    pytest.fail('No synchronous provider call on the event loop')
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where model=$1',config.chat_model)==0
    asyncio.run(run())


def test_nvidia_output_override_is_admitted_before_provider_work(monkeypatch,review_environment):
    from langchain_nvidia_ai_endpoints import ChatNVIDIA as SDKChat
    async def run():
        async with review_environment(chat_provider='nvidia',chat_max_estimated_tokens=4000) as (pool,config):
            async def forbidden(*args,**kwargs): pytest.fail('Oversized output budget must stop before provider work')
            monkeypatch.setattr(SDKChat,'_agenerate',forbidden)
            client=_NVIDIA_CHAT.model_construct(model=config.chat_model,max_tokens=64,rate_limiter=None)
            with budget.chat_budget('output-override',lambda *a,**k:None),pytest.raises(budget.ChatBudgetExceeded):
                await client.ainvoke([HumanMessage(content='Source question')],max_completion_tokens=5000)
    asyncio.run(run())


def test_nvidia_admission_waiting_on_the_ledger_stops_when_its_turn_ends(monkeypatch,review_environment):
    from langchain_nvidia_ai_endpoints import ChatNVIDIA as SDKChat
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatResult,ChatGeneration
    async def run():
        async with review_environment() as (pool,config):
            waiting=asyncio.Event()
            calls=[]
            class ProbePool:
                @asynccontextmanager
                async def acquire(self):
                    async with pool.acquire() as conn:
                        waiting.set()
                        yield conn
            monkeypatch.setattr(budget,'get_pool',lambda:ProbePool())
            async def generate(*args,**kwargs):
                calls.append('request')
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content='Controlled response'))])
            monkeypatch.setattr(SDKChat,'_agenerate',generate)
            client=_NVIDIA_CHAT.model_construct(model=config.chat_model,max_tokens=64,rate_limiter=None)
            task=None
            try:
                async with pool.acquire() as conn,conn.transaction():
                    await conn.execute('select pg_advisory_xact_lock(71920462)')
                    with budget.chat_budget('ended-admission',lambda *a,**k:None):
                        task=asyncio.create_task(client.ainvoke([HumanMessage(content='Source question')]))
                        await asyncio.wait_for(waiting.wait(),2)
                with pytest.raises(budget.ChatBudgetExceeded):
                    await asyncio.wait_for(task,2)
                assert calls==[]
                async with pool.acquire() as conn:
                    row=await conn.fetchrow('select status,actual_tokens from chat_model_attempts where model=$1',config.chat_model)
                assert row['status']=='cancelled' and row['actual_tokens']==0
            finally:
                if task is not None and not task.done():
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)
    asyncio.run(run())


# A published answer also holds its remaining correction's minimum of 2 calls (WP-12).
@pytest.mark.parametrize('cap,published',[(2,False),(5,True)])
def test_nvidia_answer_admits_all_mandatory_reviews_before_any_check(monkeypatch,review_environment,cap,published):
    from langchain_nvidia_ai_endpoints import ChatNVIDIA as SDKChat
    from langchain_core.messages import AIMessage,AIMessageChunk
    from langchain_core.outputs import ChatResult,ChatGeneration,ChatGenerationChunk
    async def run():
        async with review_environment(chat_provider='nvidia',chat_max_model_calls=cap) as (pool,config):
            calls=[]
            async def draft(self,messages,**kwargs):
                calls.append('draft')
                schema=kwargs['response_format']['json_schema']['schema']
                span=schema['$defs']['_ClaimReferences']['properties']['evidence']['items']['enum'][0]
                yield ChatGenerationChunk(message=AIMessageChunk(content=json.dumps({'answerable':True,'claims':[{'text':'Inspect every 17 days.','evidence':[span]}]}),usage_metadata={'input_tokens':20,'output_tokens':10,'total_tokens':30}))
            async def review(self,messages,**kwargs):
                schema=kwargs['response_format']['json_schema']['schema']
                if 'verdicts' in schema['properties']:
                    calls.append('support')
                    data={'verdicts':[{'index':0,'supported':True,'reason':'Controlled source'}]}
                else:
                    calls.append('coverage')
                    span=schema['$defs']['_RequiredFact']['properties']['evidence']['items']['enum'][0]
                    data={'requirements':[{'fact':'Inspect every 17 days.','evidence':[span],'covered':True}]}
                return ChatResult(generations=[ChatGeneration(message=AIMessage(content=json.dumps(data),usage_metadata={'input_tokens':20,'output_tokens':10,'total_tokens':30}))])
            monkeypatch.setattr(SDKChat,'_astream',draft)
            monkeypatch.setattr(SDKChat,'_agenerate',review)
            client=_NVIDIA_CHAT.model_construct(model=config.chat_model,max_tokens=64,rate_limiter=None)
            monkeypatch.setattr(chat,'get_answer_model',lambda:client)
            monkeypatch.setattr(chat,'get_fast_chat_model',lambda:client)
            with budget.chat_budget('nvidia-answer',lambda *a,**k:None):
                answer=await chat._stream_grounded_answer('','What is the interval?',{'p1':'Inspect every 17 days.'},question='What is the interval?')
            assert ('17 days' in answer)==published
            # A draft whose minimum two reviews cannot fit is never sent.
            assert calls==(['draft','support','coverage'] if published else [])
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where model=$1 and provider=$2',config.chat_model,'nvidia')==(3 if published else 0)
    asyncio.run(run())


@pytest.fixture
def review_environment(monkeypatch):
    @asynccontextmanager
    async def environment(**overrides):
        pool=await asyncpg.create_pool(get_settings().database_url,min_size=1,max_size=4)
        model='review-'+uuid4().hex
        values=dict(chat_provider='google_genai',chat_model=model,chat_fast_model=model,
            gemini_max_rpd=20,gemini_fast_max_rpd=500,chat_max_model_calls=24,
            chat_max_estimated_tokens=400000,gemini_max_estimated_tpm=200000,
            gemini_max_rpm=120,gemini_fast_max_rpm=120,nvidia_max_rpm=35,chat_generation_timeout_seconds=90,chat_timeout_seconds=360,chat_thinking_level=None)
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
            gemini_max_estimated_tpm=20000,gemini_max_rpm=120)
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
            messages = [args[1] for args, _ in events if args[0] == 'model_attempt_finished']
            assert messages == [f'Model attempt {first}: failed (provider HTTP 503)', f'Model attempt {second}: cancelled']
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
            gemini_max_estimated_tpm=200000,gemini_max_rpm=120,gemini_fast_max_rpm=120))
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


@pytest.mark.parametrize('provider', ['google_genai', 'nvidia'])
def test_rolling_request_limit_survives_operation_boundary(review_environment, provider):
    async def run():
        config_overrides = {'nvidia_max_rpm': 1, 'chat_fast_model': 'fast-' + uuid4().hex} if provider == 'nvidia' else {
            'gemini_max_rpm': 4, 'gemini_fast_max_rpm': 1,
        }
        async with review_environment(chat_provider=provider, **config_overrides) as (pool, config):
            async def admit(model, kind):
                return await budget._admit_call(model, [], {}, 128, provider=provider, kind=kind)

            with budget.chat_budget('minute-first', lambda *args, **kwargs: None):
                first = await admit(config.chat_model, 'chat')
                await budget.finish_google_call(first, status='cancelled')
            kind = 'embedding' if provider == 'nvidia' else 'chat'
            with budget.chat_budget('minute-blocked', lambda *args, **kwargs: None) as state:
                state['deadline'] = time.monotonic() + 2  # Admission waits only while the next slot fits the deadline.
                with pytest.raises(budget.ChatBudgetExceeded, match='one-minute request'):
                    await admit(config.chat_fast_model, kind)

            async with pool.acquire() as conn:
                assert await conn.fetchval('select actual_tokens from chat_model_attempts where id=$1', first) is None
                await conn.execute("update chat_model_attempts set started_at=now()-interval '61 seconds' where id=$1", first)
            with budget.chat_budget('minute-recovered', lambda *args, **kwargs: None):
                second = await admit(config.chat_fast_model, kind)
                await budget.finish_google_call(second, status='succeeded', usage={'total_tokens': 100})

    asyncio.run(run())


def test_completed_usage_reconciles_turn_reservation_before_next_call(monkeypatch):
    async def run():
        pool=await asyncpg.create_pool(get_settings().database_url,min_size=1,max_size=2)
        model='budget-reconcile-'+uuid4().hex
        monkeypatch.setattr(budget,'get_pool',lambda:pool)
        monkeypatch.setattr(budget,'get_settings',lambda:SimpleNamespace(chat_model=model,chat_fast_model=model,
            gemini_max_rpd=20,gemini_fast_max_rpd=500,chat_max_model_calls=24,chat_max_estimated_tokens=20000,
            gemini_max_estimated_tpm=20000,gemini_max_rpm=120,gemini_fast_max_rpm=120))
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


@pytest.mark.parametrize('provider', ['google_genai', 'nvidia'])
def test_reserved_review_rechecks_actual_usage_before_dispatch(review_environment, provider):
    async def run():
        async with review_environment(chat_provider=provider, chat_max_estimated_tokens=6000) as (pool, config):
            request = (config.chat_model, [], {}, 1024)
            with budget.chat_budget('reconciled-plan', lambda *args, **kwargs: None):
                async with budget.google_call_group([request, request]) as (tickets, _):
                    with budget.google_call_reservation(tickets[0]):
                        first = await budget._admit_call(*request, provider=provider)
                    await budget.finish_google_call(first, status='succeeded', usage={'total_tokens': 5000})
                    with budget.google_call_reservation(tickets[1]), pytest.raises(budget.ChatBudgetExceeded, match='estimated-token'):
                        await budget._admit_call(*request, provider=provider)
                async with pool.acquire() as conn:
                    row = await conn.fetchrow('select status, actual_tokens from chat_model_attempts where id=$1', tickets[1]['id'])
                assert (row['status'], row['actual_tokens']) == ('cancelled', 0)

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
                    span=kwargs['response_format']['json_schema']['schema']['properties']['evidence']['items']['enum'][0]
                    output={'text':'The value is 17.','evidence':[span]}
                    seen.append('overview')
                elif 'question' in data:
                    span=kwargs['response_format']['json_schema']['schema']['$defs']['_RequiredFact']['properties']['evidence']['items']['enum'][0]
                    output={'requirements':[{'fact':'The value is 17.','evidence':[span],'covered':True}]}
                    seen.append('coverage')
                else:
                    index=data['claims'][0]['index']
                    output={'verdicts':[{'index':index,'supported':True,'reason':'Source agrees',**({'difference':'none'} if 'difference' in kwargs['response_format']['json_schema']['schema']['$defs']['_ClaimVerdict']['properties'] else {})}]}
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


def test_nvidia_rolling_allowance_counts_every_nvidia_model(review_environment):
    async def run():
        async with review_environment(chat_provider='nvidia',chat_fast_model='fast-'+uuid4().hex) as (pool,config):
            async with pool.acquire() as conn:
                used=await conn.fetchval("""select count(*) from chat_model_attempts where provider='nvidia'
                    and started_at>now()-interval '24 hours' and (status!='cancelled' or actual_tokens is distinct from 0)""")
            config.nvidia_max_rpd=used+1
            with budget.chat_budget('nvidia-allowance',lambda *a,**k:None):
                async with budget.nvidia_request(config.chat_model,[],{},kind='embedding'):
                    pass
                with pytest.raises(budget.ChatBudgetExceeded,match='rolling 24-hour'):
                    async with budget.nvidia_request(config.chat_fast_model,[],{},kind='rerank'):
                        pass
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where model=any($1::text[])',
                                           [config.chat_model,config.chat_fast_model])==1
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


def test_nvidia_source_plan_adapts_deadline_and_reuses_reservations(review_environment):
    async def run():
        async with review_environment(chat_provider='nvidia',nvidia_max_rpm=30,
                chat_generation_timeout_seconds=90,chat_max_model_calls=2) as (pool,config):
            requests=[(config.chat_model,[],{},4096)]*2
            with budget.chat_budget('nvidia-group',lambda *a,**k:None):
                async with budget.google_call_group(requests) as (tickets,seconds):
                    assert 90<seconds<=360
                    async with budget.google_call_group(requests,reserved=tickets) as (same,_):
                        assert same is tickets
                        for ticket in same:
                            with budget.google_call_reservation(ticket):
                                async with budget.nvidia_request(config.chat_model,[],{},4096,kind='chat'):
                                    pass
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where run_id=$1','nvidia-group')==2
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


# 8 calls plus the remaining correction's minimum of 2 (WP-12).
@pytest.mark.parametrize('allowance,published',[(7,False),(10,True)])
@pytest.mark.parametrize('provider',['google_genai','nvidia'])
def test_overview_rewrites_cannot_spend_the_following_checks_allowance(monkeypatch,review_environment,allowance,published,provider):
    async def run():
        async with review_environment(chat_provider=provider,chat_max_model_calls=allowance if provider=='nvidia' else 24,
                gemini_max_rpd=allowance,gemini_max_rpm=120,gemini_fast_max_rpm=120) as (pool,config):
            calls=[]
            class Model:
                model=config.chat_model
                max_output_tokens=4096
                async def ainvoke(self,messages,**kwargs):
                    id=await budget._admit_call(self.model,messages,{**kwargs,'max_retries':0} if provider=='google_genai' else kwargs,4096,provider=provider)
                    schema=kwargs['response_format']['json_schema']['schema']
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


@pytest.mark.parametrize('stage', ['initial', 'correction', 'transport_retry'])
def test_draft_keeps_capacity_for_required_fact_check(monkeypatch, review_environment, stage):
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk
    from langchain_google_genai import ChatGoogleGenerativeAI

    class ServiceUnavailable(Exception):
        code = 503

    async def run():
        initial_draft_fits = stage != 'initial'
        # One draft needs room for its minimum claim check and completeness check.
        async with review_environment(chat_max_model_calls=3 if initial_draft_fits else 2) as (pool, config):
            calls, notices = [], []

            async def stream(self, messages, **kwargs):
                calls.append(self.model)
                if stage == 'transport_retry':
                    raise ServiceUnavailable('Controlled provider outage')
                yield ChatGenerationChunk(message=AIMessageChunk(content='Invalid JSON to trigger correction'))

            monkeypatch.setattr(ChatGoogleGenerativeAI, '_astream', stream)
            monkeypatch.setattr(llm, '_retry_delay', lambda error: 0)
            model = _GoogleChatModel.model_construct(model=config.chat_model, max_output_tokens=4096, rate_limiter=None)
            monkeypatch.setattr(chat, 'get_answer_model', lambda: model)
            with budget.chat_budget('draft-floor', lambda step, *args, **kwargs: notices.append(step)):
                answer = await chat._stream_grounded_answer('', 'When do I inspect it?', {'p1': 'Inspect every 17 days.'}, question='When do I inspect it?')
            assert answer == ''
            assert len(calls) == int(initial_draft_fits)
            assert 'budget_rejected' in notices
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where run_id=$1', 'draft-floor') == len(calls)

    asyncio.run(run())


@pytest.mark.parametrize('case', ['same_model', 'separate_model', 'transport_retry'])
def test_google_draft_leaves_daily_room_for_required_review(monkeypatch, review_environment, case):
    from langchain_google_genai import ChatGoogleGenerativeAI

    class ServiceUnavailable(Exception):
        code = 503

    async def run():
        overrides = {'gemini_max_rpd': 3 if case == 'transport_retry' else 1}
        if case == 'separate_model':
            overrides.update(chat_fast_model='fast-'+uuid4().hex, gemini_fast_max_rpd=1)
        async with review_environment(**overrides) as (pool, config):
            calls, notices = [], []

            async def stream(self, *args, **kwargs):
                calls.append(self.model)
                raise ServiceUnavailable('Controlled provider outage')
                yield  # Match the SDK's async stream contract.

            monkeypatch.setattr(ChatGoogleGenerativeAI, '_astream', stream)
            monkeypatch.setattr(llm, '_retry_delay', lambda error: 0)
            model = _GoogleChatModel.model_construct(model=config.chat_model, max_output_tokens=4096, rate_limiter=None)
            monkeypatch.setattr(chat, 'get_answer_model', lambda: model)
            if case == 'separate_model':
                with budget.chat_budget('earlier-review', lambda *a, **k: None):
                    id = await budget.admit_google_call(config.chat_fast_model, [], {}, 4096)
                    await budget.finish_google_call(id, status='succeeded', usage={'total_tokens': 100})

            with budget.chat_budget('daily-review-floor', lambda step, *args, **kwargs: notices.append(step)):
                answer = await chat._stream_grounded_answer('', 'When do I inspect it?', {'p1': 'Inspect every 17 days.'}, question='When do I inspect it?')
            assert answer == ''
            expected = 1 if case == 'transport_retry' else 0
            assert len(calls) == expected
            assert 'budget_rejected' in notices
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where run_id=$1', 'daily-review-floor') == expected

    asyncio.run(run())


@pytest.mark.parametrize('case,published', [('turn_cap', False), ('daily_review_model', False), ('overview', False), ('fits', True)])
def test_draft_reserves_room_for_minimum_answer_review(monkeypatch, review_environment, case, published):
    overrides = {'chat_max_model_calls': {'turn_cap': 2, 'overview': 3, 'fits': 5}.get(case, 24)}  # fits: 3 calls and the held correction's 2
    if case == 'daily_review_model':
        overrides.update(chat_fast_model='fast-'+uuid4().hex, gemini_fast_max_rpd=1)

    async def run():
        async with review_environment(**overrides) as (pool, config):
            calls, notices = [], []

            class Model:
                max_output_tokens = 4096
                def __init__(self, model):
                    self.model = model
                async def ainvoke(self, messages, **kwargs):
                    id = await budget.admit_google_call(self.model, messages, {**kwargs, 'max_retries': 0}, 4096)
                    schema = kwargs['response_format']['json_schema']['schema']
                    if 'claims' in schema['properties'] or 'purpose' in schema['properties']:
                        calls.append('draft')
                        span = schema['$defs']['_OverviewClaim' if case == 'overview' else '_ClaimReferences']['properties']['evidence']['items']['enum'][0]
                        point = {'text': 'Inspect every 17 days.', 'evidence': [span]}
                        data = {'answerable': True, 'purpose': point, 'requirements': None, 'topics': []} if case == 'overview' else {'answerable': True, 'claims': [point]}
                    elif 'verdicts' in schema['properties']:
                        calls.append('support')
                        index = schema['$defs']['_ClaimVerdict']['properties']['index']['enum'][0]
                        data = {'verdicts': [{'index': index, 'supported': True, 'reason': 'Controlled source'}]}
                    else:
                        calls.append('coverage')
                        span = schema['$defs']['_RequiredFact']['properties']['evidence']['items']['enum'][0]
                        data = {'requirements': [{'fact': 'Inspect every 17 days.', 'evidence': [span], 'covered': True}]}
                    await budget.finish_google_call(id, status='succeeded', usage={'total_tokens': 100})
                    return SimpleNamespace(content=json.dumps(data))

            monkeypatch.setattr(chat, 'get_answer_model', lambda: Model(config.chat_model))
            monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: Model(config.chat_fast_model))
            with budget.chat_budget('review-floor-'+case, lambda step, *args, **kwargs: notices.append(step)):
                answer = await chat._stream_grounded_answer('', 'When do I inspect it?', {'p1': 'Inspect every 17 days.'},
                                                            overview=case == 'overview', question='When do I inspect it?')
            if published:
                assert '17 days' in answer and calls == ['draft', 'support', 'coverage']
            else:
                assert answer == '' and 'budget_rejected' in notices
                assert calls == [], 'Reject before a draft whose minimum review cannot fit'
            async with pool.acquire() as conn:
                assert await conn.fetchval('select count(*) from chat_model_attempts where run_id=$1', 'review-floor-'+case) == len(calls)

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
                    schema=kwargs['response_format']['json_schema']['schema']
                    if 'purpose' in schema['properties']:
                        drafts+=1
                        name='draft'
                        span=schema['$defs']['_OverviewClaim']['properties']['evidence']['items']['enum'][0]
                        data={'answerable':True,'purpose':{'text':'Inspect every 17 days.','evidence':[span]},'requirements':None,'topics':[]}
                    elif 'text' in schema['properties']:
                        name='rewrite'
                        span=schema['properties']['evidence']['items']['enum'][0]
                        # A changed point gets a new check; an unchanged one would reuse its rejection (WP-12).
                        data={'text':'Inspect every 17 days.' if drafts==1 else 'Inspect it every 17 days.','evidence':[span]}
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
def test_combined_overview_preserves_visuals_and_checks_in_the_fast_role(monkeypatch,review_environment,drop_visual):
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
                schema=kwargs['response_format']['json_schema']['schema']
                if 'proposed_point' in data:
                    name='rewrite'
                    result={'text':'Inspect every 17 days.','evidence':[native] if drop_visual else [native,page['id']]}
                elif 'question' in data:
                    name='coverage'
                    result={'requirements':[{'fact':'Inspect every 17 days.','evidence':[native],'covered':True}]}
                else:
                    name='support'
                    result={'verdicts':[{'index':0,'supported':True,'reason':'Controlled evidence',**({'difference':'none'} if 'difference' in schema['$defs']['_ClaimVerdict']['properties'] else {})}]}
                expected_visual=name!='support' or not drop_visual
                assert bool(files)==expected_visual
                if files:
                    assert len(files)==1 and files[0]['base64']==page['data'] and files[0]['mime_type']==page['mime_type']
                # WP-06: page checks use the fast role (Flash-Lite passed the page probe); rewrites are answer text.
                assert self.model==(config.chat_model if name=='rewrite' else config.chat_fast_model)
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
            # One role per check now, so no second role is reserved and released.
            assert len(rows)==3
            assert sum(r['status']=='succeeded' and r['actual_tokens']==100 and not r['pending'] for r in rows)==3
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
                migration='\n'.join(line for line in sql.splitlines() if line.startswith('alter table chat_model_attempts add column if not exists'))
                await conn.execute(migration)
                await conn.execute(migration)
                rows=await conn.fetch('select * from chat_model_attempts order by id')
                assert [(r['status'],r['reserved_tokens'],r['actual_tokens'],r['pending']) for r in rows]==[('reserved',5000,None,False),('failed',4000,None,False)]
                assert all(r['provider']=='google_genai' and r['kind']=='chat' for r in rows)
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


def test_reprocess_during_answer_keeps_snapshot_and_follow_up_cannot_reuse_old_span(review_environment, monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import persistence
    from app.services.evidence import text_hash
    old, new = 'Inspect the pump every 90 days.', 'Inspect the pump every 120 days.'

    async def run():
        async with review_environment() as (pool, config):
            async with pool.acquire() as conn:
                doc = await conn.fetchval("insert into document_parses(system,filename,sha256,parsed,status) values('revision-race','manual.pdf',$1,'{\"raw\":{}}','done') returning id", uuid4().hex*2)
                await conn.execute("insert into document_chunks(document_id,chunk_index,page,text,evidence) values($1,0,3,$2,$3::jsonb)", doc, old, json.dumps({'index_version':'rev-a'}))
            offered, state = [], {'reprocess': True, 'claim': old}

            async def replace():
                async with pool.acquire() as other, other.transaction():
                    await other.execute('delete from document_chunks where document_id=$1', doc)
                    await other.execute("insert into document_chunks(document_id,chunk_index,page,text,evidence) values($1,0,3,$2,$3::jsonb)", doc, new, json.dumps({'index_version':'rev-b'}))

            class Model:
                max_output_tokens = 4096
                def __init__(self, model):
                    self.model = model
                async def ainvoke(self, messages, **kwargs):
                    id = await budget.admit_google_call(self.model, messages, {**kwargs, 'max_retries': 0}, 4096)
                    schema = kwargs['response_format']['json_schema']['schema']
                    if 'claims' in schema['properties']:
                        if state.pop('reprocess', False):
                            await replace()  # Reprocessing commits while the draft is being generated.
                        spans = schema['$defs']['_ClaimReferences']['properties']['evidence']['items']['enum']
                        offered.append(spans)
                        data = {'answerable': True, 'claims': [{'text': state['claim'], 'evidence': [spans[0]]}]}
                    elif 'verdicts' in schema['properties']:
                        index = schema['$defs']['_ClaimVerdict']['properties']['index']['enum'][0]
                        data = {'verdicts': [{'index': index, 'supported': True, 'reason': 'Controlled source'}]}
                    else:
                        span = schema['$defs']['_RequiredFact']['properties']['evidence']['items']['enum'][0]
                        data = {'requirements': [{'fact': state['claim'], 'evidence': [span], 'covered': True}]}
                    await budget.finish_google_call(id, status='succeeded', usage={'total_tokens': 100})
                    return SimpleNamespace(content=json.dumps(data))

            async def triage(*args, **kwargs):
                return {'scope': 'in_scope', 'intent': 'ask', 'clarify': ''}
            monkeypatch.setattr(chat, 'get_pool', lambda: pool)
            monkeypatch.setattr(chat, 'get_chat_graph', chat.build_chat_graph)
            monkeypatch.setattr(chat, '_triage', triage)
            monkeypatch.setattr(persistence, 'graph_is_current', AsyncMock(return_value=True))
            monkeypatch.setattr(chat, 'get_answer_model', lambda: Model(config.chat_model))
            monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: Model(config.chat_fast_model))

            async def ask(history):
                events = [json.loads(e.removeprefix('data: ')) async for e in chat.run_chat_events('How often is the pump inspected?', document_id=doc, history=history)]
                assert not [e for e in events if e['step'] == 'error'], events
                return next(e['result'] for e in events if e['step'] == 'complete')
            try:
                first = await ask([])
                support = first['claims'][0]['support'][0]
                # The answer reads one consistent snapshot: quote, hash and index version all belong to the earlier revision.
                assert first['answer_mode'] == 'llm' and support['quote'] in old and support['text_sha256'] == text_hash(old)
                assert [(c['index_version'], c['text_sha256']) for c in first['citations']] == [('rev-a', text_hash(old))]
                state['claim'] = new
                second = await ask([{'role': 'user', 'content': 'How often is the pump inspected?'}, {'role': 'assistant', 'content': first['answer']}])
                support = second['claims'][0]['support'][0]
                # A follow-up after reprocessing is offered only current spans; history cannot reintroduce the old quote.
                assert not set(offered[0]) & set(offered[1])
                assert support['quote'] in new and support['text_sha256'] == text_hash(new)
                assert [(c['index_version'], c['text_sha256']) for c in second['citations']] == [('rev-b', text_hash(new))]
            finally:
                async with pool.acquire() as conn:
                    await conn.execute('delete from document_parses where id=$1', doc)
    asyncio.run(run())


def test_switching_selected_document_cannot_reuse_previous_source_or_hidden_state(review_environment, monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import persistence
    from app.services.evidence import text_hash
    texts = {'a': 'The feed pump requires 30 bar inlet pressure.', 'b': 'The feed pump requires 12 bar inlet pressure.'}

    async def run():
        async with review_environment() as (pool, config):
            docs = {}
            async with pool.acquire() as conn:
                for key, text in texts.items():
                    docs[key] = await conn.fetchval("insert into document_parses(system,filename,sha256,parsed,status) values($1,$2,$3,'{\"raw\":{}}','done') returning id", f'switch-{key}', f'manual-{key}.pdf', uuid4().hex*2)
                    await conn.execute("insert into document_chunks(document_id,chunk_index,page,text,evidence) values($1,0,2,$2,$3::jsonb)", docs[key], text, json.dumps({'index_version': f'idx-{key}'}))
            offered, drafts, state = [], [], {}

            class Model:
                max_output_tokens = 4096
                def __init__(self, model):
                    self.model = model
                async def ainvoke(self, messages, **kwargs):
                    id = await budget.admit_google_call(self.model, messages, {**kwargs, 'max_retries': 0}, 4096)
                    schema = kwargs['response_format']['json_schema']['schema']
                    if 'claims' in schema['properties']:
                        spans = schema['$defs']['_ClaimReferences']['properties']['evidence']['items']['enum']
                        offered.append(spans)
                        drafts.append((repr(messages), sorted(k for k in kwargs if k != 'response_format')))
                        data = {'answerable': True, 'claims': [{'text': state['claim'], 'evidence': [spans[0]]}]}
                    elif 'verdicts' in schema['properties']:
                        index = schema['$defs']['_ClaimVerdict']['properties']['index']['enum'][0]
                        data = {'verdicts': [{'index': index, 'supported': True, 'reason': 'Controlled source'}]}
                    else:
                        span = schema['$defs']['_RequiredFact']['properties']['evidence']['items']['enum'][0]
                        data = {'requirements': [{'fact': state['claim'], 'evidence': [span], 'covered': True}]}
                    await budget.finish_google_call(id, status='succeeded', usage={'total_tokens': 100})
                    return SimpleNamespace(content=json.dumps(data))

            async def triage(*args, **kwargs):
                return {'scope': 'in_scope', 'intent': 'ask', 'clarify': ''}
            monkeypatch.setattr(chat, 'get_pool', lambda: pool)
            monkeypatch.setattr(chat, 'get_chat_graph', chat.build_chat_graph)
            monkeypatch.setattr(chat, '_triage', triage)
            monkeypatch.setattr(persistence, 'graph_is_current', AsyncMock(return_value=True))
            monkeypatch.setattr(chat, 'get_answer_model', lambda: Model(config.chat_model))
            monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: Model(config.chat_fast_model))

            async def ask(message, doc, history):
                events = [json.loads(e.removeprefix('data: ')) async for e in chat.run_chat_events(message, document_id=doc, history=history)]
                assert not [e for e in events if e['step'] == 'error'], events
                return next(e['result'] for e in events if e['step'] == 'complete')
            try:
                state['claim'] = texts['a']
                first = await ask('What inlet pressure does the feed pump need?', docs['a'], [])
                assert first['answer_mode'] == 'llm' and first['claims'][0]['support'][0]['text_sha256'] == text_hash(texts['a'])
                # The user switches to manual B; a client still sends manual A's answer as history.
                state['claim'] = texts['b']
                history = [{'role': 'user', 'content': 'What inlet pressure does the feed pump need?'}, {'role': 'assistant', 'content': first['answer']}]
                second = await ask('What about its inlet pressure?', docs['b'], history)
                third = await ask('What about its inlet pressure?', docs['b'], history)
                # Manual A's answer reaches the prompt only as history; its spans are not offered as evidence.
                assert '30 bar' in drafts[1][0] and not set(offered[0]) & set(offered[1])
                for result in (second, third):
                    support = result['claims'][0]['support'][0]
                    assert support['quote'] in texts['b'] and support['text_sha256'] == text_hash(texts['b'])
                    assert [(c['index_version'], c['text_sha256']) for c in result['citations']] == [('idx-b', text_hash(texts['b']))]
                # Repeating the question sends the same explicit inputs: no provider-side conversation state carries over.
                assert offered[1] == offered[2] and drafts[1] == drafts[2]
            finally:
                async with pool.acquire() as conn:
                    await conn.execute('delete from document_parses where id=any($1::bigint[])', list(docs.values()))
    asyncio.run(run())
