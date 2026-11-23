"""Run real LangGraph transitions with controlled model responses."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from langgraph.graph import END, START, StateGraph

from app.workflows import chat


def response(kwargs, text='Inspection interval is 17 days.'):
    schema = kwargs['response_format']['json_schema']['schema']
    span = schema['$defs']['_ClaimReferences']['properties']['evidence']['items']['enum'][0]
    return SimpleNamespace(content=json.dumps({'answerable': True, 'claims': [{'text': text, 'evidence': [span]}]}))


def test_answer_subgraph_forwards_progress_and_publishes_only_after_review(monkeypatch):
    async def checked(*args):
        return []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            return response(kwargs)
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Model())
    monkeypatch.setattr(chat, '_check_claim_support', checked)
    async def answer(state):
        return {'answer': await chat._stream_grounded_answer('', '', {'PDF:1:p2:c0': 'Inspection interval is 17 days.'})}
    graph = StateGraph(dict).add_node('answer', answer).add_edge(START, 'answer').add_edge('answer', END).compile()
    async def run():
        return [event async for event in graph.astream({}, stream_mode='custom')]
    events = asyncio.run(run())
    stages = [event['node'] for event in events if event['step'] == 'answer_stage']
    assert stages == ['generate', 'verify']
    assert [e['step'] for e in events][-2:] == ['answer_evidence', 'token']
    assert '17 days' in events[-1]['text']


@pytest.mark.parametrize('code', [400, 429, 503])
def test_provider_error_cannot_become_an_answer_correction(monkeypatch, code):
    class Rejected(ValueError):
        pass
    error = Rejected('sensitive provider response')
    error.code = code
    error.atlas_transport_attempts = 2 if code == 503 else 1
    calls, events = [], []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            calls.append(messages)
            raise error
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Model())
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, **data}))
    assert asyncio.run(chat._stream_grounded_answer('', '', {'p1': 'A source fact.'})) == ''
    assert len(calls) == 1 and not any(e['step'] == 'token' for e in events)
    assert events[-1]['provider_status'] == code
    assert 'sensitive' not in json.dumps(events)


def test_failed_generation_retains_prompt_model_and_offered_evidence_lineage(monkeypatch):
    error = ValueError('sensitive provider response')
    error.code = 503
    events = []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            raise error
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Model())
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, **data}))
    assert asyncio.run(chat._stream_grounded_answer('System rule', 'Private question', {'PDF:1:p2:c0': 'Private source fact.'})) == ''
    stage = next(e for e in events if e['step'] == 'answer_stage' and e['node'] == 'generate')
    lineage = stage['lineage']
    settings = chat.get_settings()
    assert lineage['provider'] == settings.chat_provider and lineage['model'] == settings.chat_model
    assert 'thinking' in lineage and lineage['schema'] == 'ClaimAnswer'
    assert len(lineage['prompt_sha256']) == 64
    assert len(lineage['offered_spans']) == 1 and lineage['offered_spans'][0].startswith('E')
    assert lineage['offered_visuals'] == []
    assert 'Private' not in json.dumps(events) and 'sensitive' not in json.dumps(events)


def test_prohibition_questions_keep_only_when_permissions(monkeypatch):
    # Regression (T15, 14 and 22 Nov live runs): a "what is prohibited" answer listed the bans and dropped the source's "only when" rule.
    prompts = []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            prompts.append(messages[0].content)
            raise ValueError('stop after the prompt')
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Model())
    monkeypatch.setattr(chat, 'emit', lambda *args, **kwargs: None)
    chat_answer = chat._stream_grounded_answer('', 'Question: What is prohibited?', {'p1': 'Start only when the supply is on.'}, retry_support=False)
    assert asyncio.run(chat_answer) == ''
    assert 'prohibited, allowed or required' in prompts[0] and "'only when'" in prompts[0]


def test_review_outage_does_not_regenerate_or_publish(monkeypatch):
    calls, events = [], []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            calls.append(messages)
            return response(kwargs)
    async def unavailable(*args):
        error = ValueError('quota body must not become correction feedback')
        error.status_code = 429
        raise error
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Model())
    monkeypatch.setattr(chat, '_check_claim_support', unavailable)
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, **data}))
    assert asyncio.run(chat._stream_grounded_answer('', '', {'p1': 'Inspection interval is 17 days.'})) == ''
    assert len(calls) == 1 and events[-1]['provider_status'] == 429
    assert not any(e['step'] == 'token' for e in events)


def test_contract_correction_is_limited_to_one_new_draft(monkeypatch):
    calls, events = [], []
    class Model:
        async def ainvoke(self, messages, **kwargs):
            calls.append(messages[1].content)
            return SimpleNamespace(content='{"broken":true}')
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Model())
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, **data}))
    assert asyncio.run(chat._stream_grounded_answer('', '', {'p1': 'Inspection interval is 17 days.'})) == ''
    assert len(calls) == 2 and 'unverified_draft' in calls[1]
    assert sum(e['step'] == 'answer_validation' for e in events) == 2
    assert not any(e['step'] == 'token' for e in events)


def test_stream_usage_totals_include_all_chunks(monkeypatch):
    from langchain_core.messages import AIMessageChunk
    events = []
    class Model:
        async def astream(self, messages, **kwargs):
            text = response(kwargs).content
            yield AIMessageChunk(content=text[:10], usage_metadata={'input_tokens': 30, 'output_tokens': 2, 'total_tokens': 32})
            yield AIMessageChunk(content=text[10:], usage_metadata={'input_tokens': 0, 'output_tokens': 5, 'total_tokens': 5})
    async def checked(*args):
        return []
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Model())
    monkeypatch.setattr(chat, '_check_claim_support', checked)
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, **data}))
    asyncio.run(chat._stream_grounded_answer('', '', {'p1': 'Inspection interval is 17 days.'}))
    usage = next(e['metrics'] for e in events if e['step'] == 'generation_complete')
    assert (usage['input_tokens'], usage['output_tokens'], usage['total_tokens']) == (30, 7, 37)
