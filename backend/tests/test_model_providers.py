"""Provider contracts, without hosted calls or tracing."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from app.config import Settings
from app.services import llm, rate_limit


def settings(**values):
    return Settings(_env_file=None, **{Settings.model_fields[key].alias or key:value for key, value in values.items()})


def test_google_factory_uses_developer_api_without_sampling_or_retries(monkeypatch):
    config = settings(chat_provider="google_genai", gemini_api_key=SecretStr("test-only"))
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


def test_gemini_grammar_preserves_named_fields_and_original_validation(monkeypatch):
    monkeypatch.setattr(llm, "get_settings", lambda: settings(chat_provider="google_genai"))
    schema = {"type":"object", "properties":{
        "maxItems":{"type":"string", "const":"maxItems"},
        "rows":{"type":"array", "maxItems":2, "items":{"type":"string", "enum":["maxItems"]}}}}
    original = json.dumps(schema)
    native = llm.structured_output_kwargs("Rows", schema)
    assert native["response_mime_type"] == "application/json"
    adapted = native["response_json_schema"]
    assert adapted["properties"]["maxItems"]["const"] == "maxItems"
    assert adapted["properties"]["rows"]["items"]["enum"] == ["maxItems"]
    assert "maxItems" not in adapted["properties"]["rows"]
    assert json.dumps(schema) == original


def test_same_google_model_shares_stricter_budget_across_roles(monkeypatch):
    config = settings(chat_model="shared", chat_fast_model="shared", gemini_max_rpm=4, gemini_fast_max_rpm=12)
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
    async def checked(*args):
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
