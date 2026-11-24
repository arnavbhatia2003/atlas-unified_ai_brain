"""Provider contracts, without hosted calls or tracing."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, SecretStr
from langchain_nvidia_ai_endpoints.reranking import NVIDIARerank as SDKReranker

from app.config import Settings
from app.services import llm, rate_limit

_RERANKER_TYPE=llm.NVIDIARerank
_SDK_RERANKER_INIT=SDKReranker.__init__


def test_reranker_factory_keeps_the_sdk_client_identity(monkeypatch):
    from langchain_nvidia_ai_endpoints import reranking
    seen=[]
    def clients(**kwargs):
        seen.append(kwargs)
        client=SimpleNamespace(mdl_name=kwargs['mdl_name'],base_url='https://integrate.api.nvidia.com/v1')
        return client,client
    monkeypatch.setattr(SDKReranker,'__init__',_SDK_RERANKER_INIT)
    monkeypatch.setattr(llm,'NVIDIARerank',_RERANKER_TYPE)
    monkeypatch.setattr(reranking,'_build_clients',clients)
    ranker=llm.get_reranker(7)
    assert len(seen)==1 and seen[0]['cls']=='NVIDIARerank'
    assert ranker.top_n==7 and ranker.model==llm.get_settings().rerank_model
    # One request scores the whole 36-candidate PDF pool (two SDK-default batches before).
    assert ranker.max_batch_size>=36


@pytest.mark.parametrize('async_call',[False,True])
@pytest.mark.parametrize('count,failure',[(0,None),(1,None),(33,None),(65,None),(65,'limiter'),(65,'provider')])
def test_reranker_paces_every_sdk_batch_and_preserves_ranking(monkeypatch,async_call,count,failure):
    from langchain_core.documents import Document
    from langchain_nvidia_ai_endpoints import NVIDIARerank
    # Keep the installed SDK's public batching/merge path; replace only network construction/I/O.
    monkeypatch.setattr(NVIDIARerank,'__init__',BaseModel.__init__)
    monkeypatch.setattr(llm,'NVIDIARerank',_RERANKER_TYPE)
    events=[]
    class Limiter:
        def acquire(self,**kwargs):
            assert kwargs=={'blocking':True}
            events.append('admit')
            if failure=='limiter' and events.count('admit')==2:
                raise RuntimeError('Controlled limiter failure')
            return True
        async def aacquire(self,**kwargs):
            return self.acquire(**kwargs)
    monkeypatch.setattr(llm,'get_rate_limiter',lambda:Limiter())
    ranker=llm.get_reranker(5)
    batch_size=ranker.max_batch_size
    documents=[Document(page_content=f'Passage {i}',metadata={'source':f'p{i}'}) for i in range(count)]
    def response(payload):
        events.append('request')
        assert payload['query']=={'text':'serial A-001'}
        assert 0<len(payload['passages'])<=batch_size
        if failure=='provider' and events.count('request')==2:
            raise RuntimeError('Controlled provider failure')
        ranks=[{'index':i,'logit':float(p['text'].split()[-1])} for i,p in enumerate(payload['passages'])]
        return {'rankings':sorted(ranks,key=lambda r:r['logit'],reverse=True)}
    def get_req(*,payload,extra_headers):
        data=response(payload)
        return SimpleNamespace(status_code=200,json=lambda:data)
    async def aget_req(*,payload,extra_headers):
        return json.dumps(response(payload))
    ranker._client=SimpleNamespace(get_req=get_req)
    ranker._async_client=SimpleNamespace(aget_req=aget_req)
    def invoke():
        return asyncio.run(ranker.acompress_documents(documents,'serial A-001')) if async_call else ranker.compress_documents(documents,'serial A-001')
    if failure:
        with pytest.raises(RuntimeError,match='Controlled'):
            invoke()
        assert events==(['admit','request','admit'] if failure=='limiter' else ['admit','request']*2)
        return
    result=invoke()
    assert events==['admit','request']*((count+batch_size-1)//batch_size), 'Each SDK batch needs its own shared NVIDIA limiter admission'
    expected=list(reversed(range(len(documents))))[:5]
    assert [d.metadata['source'] for d in result]==[f'p{i}' for i in expected]
    assert [d.metadata['relevance_score'] for d in result]==expected
    assert [(d.page_content,d.metadata['source']) for d in documents]==[(f'Passage {i}',f'p{i}') for i in range(count)]


def test_async_reranker_cancellation_stops_before_the_waiting_batch(monkeypatch):
    from langchain_core.documents import Document
    from langchain_nvidia_ai_endpoints import NVIDIARerank
    monkeypatch.setattr(NVIDIARerank,'__init__',BaseModel.__init__)
    monkeypatch.setattr(llm,'NVIDIARerank',_RERANKER_TYPE)
    async def scenario():
        waiting=asyncio.Event()
        requests=[]
        class Limiter:
            async def aacquire(self,**kwargs):
                if requests:
                    waiting.set()
                    await asyncio.Event().wait()
                return True
        monkeypatch.setattr(llm,'get_rate_limiter',lambda:Limiter())
        ranker=llm.get_reranker(5)
        async def send(*,payload,extra_headers):
            requests.append(payload)
            return json.dumps({'rankings':[{'index':0,'logit':1.0}]})
        ranker._async_client=SimpleNamespace(aget_req=send)
        task=asyncio.create_task(ranker.acompress_documents([Document(page_content='Source passage') for _ in range(ranker.max_batch_size+1)],'Question'))
        try:
            await asyncio.wait_for(waiting.wait(),timeout=1)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert len(requests)==1
    asyncio.run(scenario())


def settings(**values):
    return Settings(_env_file=None, **{Settings.model_fields[key].alias or key:value for key, value in values.items()})


def test_google_factory_uses_developer_api_without_sampling_or_retries(monkeypatch):
    config = settings(chat_model_chain="google_genai:gemini-candidate", gemini_api_key=SecretStr("test-only"))
    monkeypatch.setattr(llm, "get_settings", lambda: config)
    monkeypatch.setattr(llm, "_GoogleChatModel", lambda **kw: kw)
    monkeypatch.setattr(llm, "get_gemini_rate_limiter", lambda model: "local-budget")
    result = llm._build("gemini-candidate", .2, thinking_level="medium")
    assert result["vertexai"] is False and result["max_retries"] == 0
    assert result["thinking_level"] == "medium" and result["include_thoughts"] is False
    assert not {"temperature", "top_p", "model_kwargs", "max_completion_tokens"}.intersection(result)
    assert llm.resilient(result) is result
    config.gemini_api_key = SecretStr("")
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        llm._build("gemini-candidate", 0)


@pytest.mark.parametrize("provider,temperature,thinking", [
    ("google_genai", "provider_default", "medium"), ("nvidia", 0.0, "provider_default")])
def test_answer_lineage_records_only_the_sampling_settings_sent(monkeypatch, provider, temperature, thinking):
    config = settings(chat_model_chain=f"{provider}:candidate", chat_thinking_level="medium",
                      gemini_api_key=SecretStr("test-only"))
    monkeypatch.setattr(llm, "get_settings", lambda: config)
    monkeypatch.setattr(llm, "_GoogleChatModel", lambda **kw: kw)
    monkeypatch.setattr(llm, "get_gemini_rate_limiter", lambda model: None)
    lineage = llm.answer_settings()
    assert lineage["temperature"] == temperature and lineage["thinking"] == thinking
    if provider == "google_genai":
        assert "temperature" not in llm._build("candidate", 0.0, max_tokens=4096, thinking_level="medium")


def test_gemini_grammar_preserves_named_fields_and_original_validation():
    schema = {"type":"object", "properties":{
        "maxItems":{"type":"string", "const":"maxItems"},
        "rows":{"type":"array", "maxItems":2, "items":{"type":"string", "enum":["maxItems"]}}}}
    original = json.dumps(schema)
    native = llm.provider_kwargs("google_genai", llm.structured_output_kwargs("Rows", schema))
    assert native["response_mime_type"] == "application/json"
    adapted = native["response_json_schema"]
    assert adapted["properties"]["maxItems"]["const"] == "maxItems"
    assert adapted["properties"]["rows"]["items"]["enum"] == ["maxItems"]
    assert "maxItems" not in adapted["properties"]["rows"]
    assert json.dumps(schema) == original


def test_same_google_model_shares_stricter_budget_across_roles(monkeypatch):
    config = settings(chat_model_chain="google_genai:shared", chat_fast_model_chain="google_genai:shared", gemini_max_rpm=4, gemini_fast_max_rpm=12)
    monkeypatch.setattr(rate_limit, "get_settings", lambda: config)
    rate_limit.get_gemini_rate_limiter.cache_clear()
    try:
        limiter = rate_limit.get_gemini_rate_limiter("shared")
        assert limiter is rate_limit.get_gemini_rate_limiter("shared")
        assert limiter.requests_per_second == 4/60
        assert limiter.max_bucket_size == 1
    finally:
        rate_limit.get_gemini_rate_limiter.cache_clear()


def test_unknown_provider_errors_cannot_enable_blanket_framework_retries():
    class Client:
        def with_retry(self, **kwargs):
            pytest.fail('A blanket retry would also retry invalid credentials and unknown cooldowns')
    client = Client()
    assert llm.resilient(client) is client


def test_final_answer_uses_primary_and_ignores_reasoning_blocks(monkeypatch):
    from app.workflows import chat
    calls = []
    class Primary:
        async def ainvoke(self, messages, **kwargs):
            calls.append("primary")
            schema = kwargs["response_format"]["json_schema"]["schema"]
            span = schema["$defs"]["_ClaimReferences"]["properties"]["evidence"]["items"]["enum"][0]
            answer = {"answerable":True,"claims":[{"text":"Inspect every 17 days.","evidence":[span]}]}
            return SimpleNamespace(content=[{"type":"reasoning","reasoning":"not answer JSON"},
                {"type":"text","text":json.dumps(answer)}])
    async def checked(*args, **kwargs):
        calls.append("check")
        return []
    monkeypatch.setattr(chat, "get_answer_model", lambda: Primary())
    monkeypatch.setattr(chat, "get_fast_chat_model", lambda: pytest.fail("Generation used fast role"))
    monkeypatch.setattr(chat, "_check_claim_support", checked)
    monkeypatch.setattr(chat, "emit", lambda *a, **k: None)
    answer = asyncio.run(chat._stream_grounded_answer("", "", {"p1":"Inspect every 17 days."}))
    assert "17 days" in answer and calls == ["primary", "check"]
    assert chat._json_obj([{"type":"reasoning","text":'{"answerable":true}'}]) == {}


def test_asset_extraction_cannot_promote_reasoning_to_source_facts():
    from app.services.doc_extract import _ie_chunk
    class Model:
        async def ainvoke(self, *args, **kwargs):
            return SimpleNamespace(content="", additional_kwargs={"reasoning_content":'{"mentions":[]}'} )
    with pytest.raises(ValueError, match="invalid JSON"):
        asyncio.run(_ie_chunk(Model(), "A manual describes a product family."))


@pytest.mark.parametrize('reason,expected', [('length', True), ('MAX_TOKENS', True), ('FinishReason.MAX_TOKENS', True), ('STOP', False), (None, False)])
def test_completion_limit_is_recognised_across_providers(reason, expected):
    assert llm.completion_exhausted(SimpleNamespace(response_metadata={'finish_reason': reason})) is expected
