"""Offline contracts for the opt-in hosted-model screening command."""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessageChunk

import compare_models as compare

SUITE = Path(__file__).parent / "fixtures/model_comparison/cases.json"


def args(tmp_path, **changes):
    return SimpleNamespace(**dict({"cases": SUITE, "output": tmp_path/"report.json", "model": ["test/model"],
                                  "tokens": 512, "timeout": 2, "max_seconds": 10, "max_requests": 2, "interval": 0, "thinking_level": None, "nemotron_thinking": False}, **changes))


def test_suite_is_varied_and_gold_labels_do_not_enter_model_prompts():
    cases = compare.load_suite(SUITE)
    assert len(cases) == 8 and {c.kind for c in cases} == {"qa", "triage", "tool", "vision"}
    case = cases[0].model_copy(update={"phrase_groups": [["GOLD_CANARY_NOT_IN_SOURCE"]], "provenance": "PRIVATE_LABEL_CANARY"})
    messages, kwargs, spans = compare.prepare(case, SUITE.parent)
    prompt = " ".join(str(m.content) for m in messages)
    assert "GOLD_CANARY_NOT_IN_SOURCE" not in prompt and "PRIVATE_LABEL_CANARY" not in prompt
    assert spans and kwargs["response_format"]["type"] == "json_schema"


def test_dry_run_never_loads_credentials_or_constructs_a_client(monkeypatch, tmp_path):
    import dotenv
    def forbidden(*a, **k): raise AssertionError("Dry run attempted a live operation")
    monkeypatch.setattr(dotenv, "load_dotenv", forbidden)
    monkeypatch.setattr(compare, "make_model", forbidden)
    monkeypatch.setattr(sys, "argv", ["compare_models.py", "--model", "test/model", "--output", str(tmp_path/"dry.json")])
    assert compare.main() == 0 and not (tmp_path/"dry.json").exists()


def test_request_cap_rejects_an_unbalanced_partial_comparison(monkeypatch, tmp_path):
    argv = ["compare_models.py", "--output", str(tmp_path/"dry.json"), "--max-requests", "1", "--model", "test/model"]
    monkeypatch.setattr(sys,"argv",argv)
    with pytest.raises(SystemExit): compare.main()


def test_long_latency_settings_validate_without_a_live_call(monkeypatch, tmp_path):
    monkeypatch.setattr(sys,"argv",["compare_models.py","--model","test/model","--output",str(tmp_path/"dry.json"),
                                  "--timeout","360","--interval","60","--max-seconds","1800"])
    assert compare.main() == 0


def test_spacing_follows_completion_of_a_slow_call(monkeypatch, tmp_path):
    import dotenv
    monkeypatch.setattr(dotenv,"load_dotenv",lambda *a,**k:False)
    monkeypatch.setenv("NVIDIA_API_KEY","unit-test-placeholder")
    clock, waits = [1000.0], []
    monkeypatch.setattr(compare.time,"perf_counter",lambda:clock[0])
    async def sleep(seconds): waits.append(seconds);clock[0] += seconds
    async def invoke(*a): clock[0] += 240;raise ValueError("Test response")
    monkeypatch.setattr(compare.asyncio,"sleep",sleep)
    monkeypatch.setattr(compare,"invoke",invoke)
    monkeypatch.setattr(compare,"make_model",lambda *a:object())
    asyncio.run(compare.run(args(tmp_path,interval=60,max_seconds=1000),compare.load_suite(SUITE)[:2]))
    assert waits == [60]


@pytest.mark.parametrize("header,expected",[("1800",1800),("Thu, 29 Oct 2026 12:30:00 GMT",1800),
                                          ("not-a-time",None),("NaN",None)])
def test_rate_limit_stops_all_models_and_retains_only_parsed_cooldown(monkeypatch, tmp_path, header, expected):
    import dotenv
    from datetime import datetime, timezone
    monkeypatch.setattr(dotenv,"load_dotenv",lambda *a,**k:False)
    monkeypatch.setenv("NVIDIA_API_KEY","unit-test-placeholder")
    class Clock:
        @staticmethod
        def now(tz): return datetime(2026,10,29,12,tzinfo=timezone.utc)
    monkeypatch.setattr(compare,"datetime",Clock)
    class Model:
        _async_client=SimpleNamespace(last_response=SimpleNamespace(status=429,headers={"Retry-After":header,"Authorization":"SECRET_CANARY"}))
        async def astream(self,*a,**k):
            raise RuntimeError("SECRET_CANARY")
            yield
    monkeypatch.setattr(compare,"make_model",lambda *a:Model())
    asyncio.run(compare.run(args(tmp_path,model=["test/one","test/two"]),compare.load_suite(SUITE)[:1]))
    text=(tmp_path/"report.json").read_text()
    report=json.loads(text)
    assert report["requests"] == 1 and report["results"][1]["status"] == "not_run"
    assert report["results"][0]["retry_after_seconds"] == expected and "SECRET_CANARY" not in text


def test_interrupted_call_is_checkpointed_before_provider_execution(monkeypatch, tmp_path):
    import dotenv
    monkeypatch.setattr(dotenv,"load_dotenv",lambda *a,**k:False)
    monkeypatch.setenv("NVIDIA_API_KEY","unit-test-placeholder")
    class Model:
        async def astream(self,*a,**k):
            report=json.loads((tmp_path/"report.json").read_text())
            assert report["requests"] == 1 and report["results"][0]["status"] == "in_flight"
            raise asyncio.CancelledError()
            yield
    monkeypatch.setattr(compare,"make_model",lambda *a:Model())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(compare.run(args(tmp_path),compare.load_suite(SUITE)[:1]))


def test_suite_rejects_private_image_paths(tmp_path):
    path = tmp_path/"cases.json"
    path.write_text(json.dumps([{"id":"private","kind":"vision","question":"Read this","image":"../private.png","expected_value":"x"}]))
    with pytest.raises(ValueError, match="within the suite directory"): compare.load_suite(path)


def test_unknown_span_and_false_abstention_do_not_pass():
    case = compare.load_suite(SUITE)[0]
    _, _, spans = compare.prepare(case, SUITE.parent)
    with pytest.raises(ValueError,match="unknown immutable span"):
        compare.score(case,json.dumps({"answerable":True,"claims":[{"text":"An invented answer.","evidence":["forged"]}]}),[],spans)
    result = compare.score(case,json.dumps({"answerable":False,"claims":[]}),[],spans)
    assert not result["automatic_checks_pass"]


def test_abstention_text_cannot_hide_an_incorrect_answerable_flag():
    case = next(c for c in compare.load_suite(SUITE) if c.expected == "abstain")
    _, _, spans = compare.prepare(case,SUITE.parent)
    value = {"answerable":True,"claims":[{"text":"The retrieved sources do not establish an answer.","evidence":[next(iter(spans))]}]}
    result = compare.score(case,json.dumps(value),[],spans)
    assert not result["checks"]["answerable_flag"] and not result["automatic_checks_pass"]


def test_tool_name_and_exact_serial_arguments_must_both_match():
    case = next(c for c in compare.load_suite(SUITE) if c.kind == "tool")
    correct = {"name":case.expected_tool,"args":case.expected_args}
    assert compare.score(case,"",[correct],{})["automatic_checks_pass"]
    assert not compare.score(case,"",[{**correct,"args":{"serial_number":"ZX0007"}}],{})["automatic_checks_pass"]


def test_shared_langchain_factory_uses_nvidia_options_without_importing_other_providers(monkeypatch):
    import langchain.chat_models
    seen = {}
    def init(model, **kwargs): seen.update(model=model,**kwargs);return "client"
    monkeypatch.setattr(langchain.chat_models,"init_chat_model",init)
    assert compare.make_model("nvidia/nemotron-3.5-lightning-30b-a3b",20,1024) == "client"
    assert seen["model_provider"] == "nvidia" and seen["max_completion_tokens"] == 1024
    assert seen["model_kwargs"]["chat_template_kwargs"]["enable_thinking"] is False
    compare.make_model("nvidia/nemotron-3-ultra-550b-a55b",20,1024,None,True)
    assert seen["model_kwargs"]["chat_template_kwargs"]["enable_thinking"] is True
def test_nemotron_thinking_is_opt_in_and_recorded(monkeypatch, tmp_path):
    import dotenv
    monkeypatch.setattr(dotenv,"load_dotenv",lambda *a,**k:False)
    monkeypatch.setenv("NVIDIA_API_KEY","unit-test-placeholder")
    calls = []
    monkeypatch.setattr(compare,"make_model",lambda *a:calls.append(a) or object())
    async def invoke(*a): raise ValueError("Test response")
    monkeypatch.setattr(compare,"invoke",invoke)
    model = "nvidia/nemotron-3-ultra-550b-a55b"
    asyncio.run(compare.run(args(tmp_path,model=[model],nemotron_thinking=True,max_requests=1),compare.load_suite(SUITE)[:1]))
    report = json.loads((tmp_path/"report.json").read_text(encoding="utf-8"))
    assert calls[0][-1] is True and report["settings"]["nemotron_thinking"] is True
    assert report["results"][0]["reasoning_control"] == "thinking_enabled"


def test_gemini_screen_reuses_the_app_client_and_limiter_without_transport_retry(monkeypatch):
    import app.config
    from pydantic import SecretStr
    from app.services import llm, rate_limit
    class AppClient:  # conftest blocks real client construction offline.
        def __init__(self,**kw): self.kw=kw
    monkeypatch.setattr(llm,"_GoogleChatModel",AppClient)
    monkeypatch.setattr(rate_limit,"get_gemini_rate_limiter",lambda model:f"app-limiter:{model}")
    monkeypatch.setattr(app.config,"get_settings",lambda:SimpleNamespace(gemini_api_key=SecretStr("unit-test-placeholder")))
    model = compare.make_model("gemini-3.8-flash",20,1024,"low")
    assert isinstance(model,AppClient) and model.kw["max_retries"] == 0 and model.kw["thinking_level"] == "low"
    assert model.kw["rate_limiter"] == "app-limiter:gemini-3.8-flash" and model.kw["vertexai"] is False
    assert asyncio.run(model._wait_to_retry(RuntimeError("503"),None)) is False
    case = next(c for c in compare.load_suite(SUITE) if c.id == "procedure-conditions")
    _, kwargs, _ = compare.prepare(case,SUITE.parent,"google_genai")
    assert kwargs["response_mime_type"] == "application/json" and "maxItems" not in json.dumps(kwargs["response_json_schema"])


def test_gemini_503_stops_the_provider_screen(monkeypatch, tmp_path):
    import dotenv
    monkeypatch.setattr(dotenv,"load_dotenv",lambda *a,**k:False)
    monkeypatch.setenv("GEMINI_API_KEY","unit-test-placeholder")
    class Unavailable(Exception):
        code = 503
    class Model:
        async def astream(self,*a,**k):
            raise Unavailable("SECRET_CANARY")
            yield
    monkeypatch.setattr(compare,"make_model",lambda *a:Model())
    asyncio.run(compare.run(args(tmp_path,model=["gemini-a","gemini-b"]),compare.load_suite(SUITE)[:1]))
    text=(tmp_path/"report.json").read_text()
    report=json.loads(text)
    assert report["requests"] == 1 and report["results"][0]["http_status"] == 503
    assert report["results"][1]["reason"] == "provider_unavailable_503" and "SECRET_CANARY" not in text


def test_failed_json_keeps_the_actual_model_output_and_usage(monkeypatch, tmp_path):
    import dotenv
    monkeypatch.setattr(dotenv,"load_dotenv",lambda *a,**k:False)
    monkeypatch.setenv("NVIDIA_API_KEY","unit-test-placeholder")
    class Model:
        async def astream(self,*a,**k):
            yield AIMessageChunk(content="invalid JSON",usage_metadata={"input_tokens":10,"output_tokens":2,"total_tokens":12})
    monkeypatch.setattr(compare,"make_model",lambda *a:Model())
    assert asyncio.run(compare.run(args(tmp_path),compare.load_suite(SUITE)[:1])) == 1
    report = json.loads((tmp_path/"report.json").read_text())
    result = report["results"][0]
    assert result["status"] == "error" and result["content"] == "invalid JSON"
    assert result["metrics"]["usage"]["total_tokens"] == 12 and report["requests"] == 1


def test_provider_auth_failure_stops_calls_and_does_not_log_exception_secrets(monkeypatch, tmp_path):
    import dotenv
    monkeypatch.setattr(dotenv,"load_dotenv",lambda *a,**k:False)
    monkeypatch.setenv("NVIDIA_API_KEY","unit-test-placeholder")
    class Model:
        _async_client = SimpleNamespace(last_response=SimpleNamespace(status=401))
        async def astream(self,*a,**k):
            raise RuntimeError("SECRET_VALUE_MUST_NOT_BE_LOGGED")
            yield
    monkeypatch.setattr(compare,"make_model",lambda *a:Model())
    asyncio.run(compare.run(args(tmp_path),compare.load_suite(SUITE)[:2]))
    text = (tmp_path/"report.json").read_text()
    report = json.loads(text)
    assert "SECRET_VALUE_MUST_NOT_BE_LOGGED" not in text
    assert report["requests"] == 1 and report["results"][1]["status"] == "not_run"


def test_stream_failure_retains_partial_content_without_turning_it_into_an_answer():
    class Model:
        async def astream(self,*a,**k):
            yield AIMessageChunk(content='{"answerable":')
            raise TimeoutError("Provider stream stopped")
    captured = {}
    with pytest.raises(TimeoutError):
        asyncio.run(compare.invoke(Model(),[],{},2,captured))
    assert captured["content"] == '{"answerable":' and captured["metrics"]["content_chunks"] == 1


def test_repeated_sdk_metadata_is_not_concatenated_into_a_different_model_label():
    class Model:
        async def astream(self,*a,**k):
            for content in ['{"answer":', '"x"}']:
                yield AIMessageChunk(content=content,response_metadata={"model_name":"test/model","finish_reason":"stop"})
    captured = {}
    asyncio.run(compare.invoke(Model(),[],{},2,captured))
    assert captured["metrics"]["response_metadata"] == {"model_name":"test/model","finish_reason":"stop"}


def test_repeated_timeouts_open_the_circuit_without_relabelling_the_cases(monkeypatch, tmp_path):
    import dotenv
    monkeypatch.setattr(dotenv,"load_dotenv",lambda *a,**k:False)
    monkeypatch.setenv("NVIDIA_API_KEY","unit-test-placeholder")
    class Model:
        async def astream(self,*a,**k):
            raise TimeoutError("Unavailable endpoint")
            yield
    monkeypatch.setattr(compare,"make_model",lambda *a:Model())
    asyncio.run(compare.run(args(tmp_path,max_requests=3),compare.load_suite(SUITE)[:3]))
    report=json.loads((tmp_path/"report.json").read_text())
    assert report["requests"] == 2 and report["results"][2]["reason"] == "two_consecutive_timeouts"
