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
    async def checked(*args, **kwargs):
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
    async def unavailable(*args, **kwargs):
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
    async def checked(*args, **kwargs):
        return []
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Model())
    monkeypatch.setattr(chat, '_check_claim_support', checked)
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, **data}))
    asyncio.run(chat._stream_grounded_answer('', '', {'p1': 'Inspection interval is 17 days.'}))
    usage = next(e['metrics'] for e in events if e['step'] == 'generation_complete')
    assert (usage['input_tokens'], usage['output_tokens'], usage['total_tokens']) == (30, 7, 37)


def _span(kwargs, definition):
    schema = kwargs['response_format']['json_schema']['schema']
    return schema['$defs'][definition]['properties']['evidence']['items']['enum'][0]


def test_correction_rechecks_only_changed_claims_and_always_reruns_coverage(monkeypatch):
    """Identical claim text and evidence reuse the isolated verdict, including a rejection; coverage reruns."""
    drafts = [['Charge 1.5 quarts.', 'Use glass containers.'], ['Charge 1.5 quarts.', 'Use four containers.']]
    checked, events = [], []
    class Answer:
        async def ainvoke(self, messages, **kwargs):
            texts = drafts[len([e for e in events if e['step'] == 'generation_complete'])]
            span = _span(kwargs, '_ClaimReferences')
            return SimpleNamespace(content=json.dumps({'answerable': True, 'claims': [{'text': t, 'evidence': [span]} for t in texts]}))
    class Checks:
        async def ainvoke(self, messages, **kwargs):
            name = kwargs['response_format']['json_schema']['name']
            if name == 'AnswerCoverage':
                checked.append('coverage')
                return SimpleNamespace(content=json.dumps({'requirements': [{'fact': 'Charge', 'evidence': [_span(kwargs, '_RequiredFact')], 'covered': True}]}))
            claim = json.loads(messages[1].content)['claims'][0]
            checked.append(claim['text'])
            return SimpleNamespace(content=json.dumps({'verdicts': [{'index': claim['index'], 'supported': 'glass' not in claim['text'], 'reason': 'checked'}]}))
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Answer())
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: Checks())
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, **data}))
    answer = asyncio.run(chat._stream_grounded_answer('', 'How much?', {'p1': 'Charge 1.5 quarts. Use four containers.'}, question='How much?'))
    assert 'four containers' in answer
    assert checked == ['Charge 1.5 quarts.', 'Use glass containers.', 'coverage', 'Use four containers.', 'coverage']
    assert next(e for e in events if e['step'] == 'claim_check_reused')['claims'] == [0]


def test_unchanged_rejected_claim_stays_rejected_without_a_new_check(monkeypatch):
    calls = []
    async def run():
        claim = {'text': 'Use glass containers.', 'support': [{'citation': 'p1', 'quote': 'Use four containers.'}]}
        verdicts = {chat._claim_key(claim): (False, 'Value differs')}
        monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: pytest.fail('A known verdict must not be resent'))
        return await chat._check_claim_support([claim], {'p1': 'Use four containers.'}, verdicts=verdicts)
    monkeypatch.setattr(chat, 'emit', lambda *a, **k: calls.append(a))
    assert asyncio.run(run()) == [{'claim': 0, 'error': 'Value differs'}]


def test_claim_checks_stay_isolated_on_the_super_vl_fast_chain(monkeypatch):
    # WP-13 (28 Nov): isolated Super VL checks had the lowest false-accept rate within the false-reject limit; grouped
    # checks accepted more wrong claims (evaluation-results/wp13-verifier-20261128/decision.json).
    from app.config import Settings, parse_chain
    assert parse_chain(Settings.model_fields['chat_fast_model_chain'].default)[0] == ('nvidia', 'nvidia/nemotron-3.5-super-vl-120b-a12b')
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: 'fast chain')
    claims = [{'text': f'Fact {n}.', 'support': [{'citation': 'p1', 'quote': f'Fact {n}.'}]} for n in range(3)]
    requests, _ = chat._prepare_claim_checks(claims, {'p1': 'Fact 0. Fact 1. Fact 2.'}, '', {})
    assert len(requests) == 3
    for index, (model, messages, kwargs, name) in enumerate(requests):
        assert model == 'fast chain' and name == 'ClaimSupport'
        assert [c['index'] for c in json.loads(messages[1].content)['claims']] == [index]
        verdicts = kwargs['response_format']['json_schema']['schema']['properties']['verdicts']
        assert verdicts['minItems'] == verdicts['maxItems'] == 1


@pytest.mark.parametrize('text,problem', [
    ('The charge plus four additions is 1.5 + 4 × 1.5 = 7.5 qt, which is less than 8 qt.', None),
    ('1.5 qt + 4 x 1.5 qt = 7.5 qt ≤ 8 qt', None),
    ('1.5 + 4 × 1.5 = 9 qt', 'does not recompute'),
    ('1.5 + 4 × 1.5 = 7.5 qt, which is more than 8 qt', 'is false'),
    ('2.5 + 4 × 1.5 = 8.5 qt', 'operand 2.5 is not stated'),
    ('8 qt ≥ 7.5 qt', 'operand 7.5 is not stated'),
    ('Four 2-quart containers hold 8 quarts.', None),
])
def test_derived_claim_operands_are_checked_against_spans_and_recomputed(text, problem):
    quote = 'Initial charge 1.5 quarts; add 1.5 quarts at each level. Four 2-quart containers, 8 quarts in total.'
    issue = chat._arithmetic_issue({'text': text, 'support': [{'citation': 'p1', 'quote': quote}]})
    assert issue is None if problem is None else problem in issue


_TUBE = 'The measuring tube holds 1.00 inch. Empty the full tube and repeat until less than a tube remains.'
_TUBE_QUESTION = 'How many full tubes are emptied for 3.40 inches?'


@pytest.mark.parametrize('text,problem', [
    # Development evidence (25 Nov, part 4): a prose count and remainder that contradict the source rule passed the checks.
    ('One full tube is emptied, leaving 2.40 inches.', 'computed quantity'),
    ('Three full tubes are emptied.', 'computed quantity'),
    ('3.40 ÷ 1.00 = 1 full tube, remainder 2.40 inches', 'does not recompute'),
    ('3.40 in ÷ 1.00 in = 3 full tubes, remainder 0.30 in', 'does not recompute'),
    ('3.40 ÷ 2.00 = 1 full tube, remainder 1.40', 'operand 2 is not stated'),
    ('3.40 in ÷ 1.00 in = 3 full tubes, remainder 0.40 in, so three full tubes are emptied, leaving 0.40 inch.', None),
    ('The tube holds 1.00 inch.', None),
])
def test_derived_counts_and_remainders_are_recomputed(text, problem):
    issue = chat._arithmetic_issue({'text': text, 'support': [{'citation': 'p1', 'quote': _TUBE}]}, _TUBE_QUESTION)
    assert issue is None if problem is None else problem in issue


def test_question_inputs_are_operands_only_when_the_question_supplies_them():
    claim = {'text': '3.40 ÷ 1.00 = 3 full tubes, remainder 0.40', 'support': [{'citation': 'p1', 'quote': _TUBE}]}
    assert chat._arithmetic_issue(claim, _TUBE_QUESTION) is None
    assert 'operand 3.4 is not stated' in chat._arithmetic_issue(claim)


def test_wrong_count_is_rejected_even_when_the_model_check_accepts_it(monkeypatch):
    class Checks:
        async def ainvoke(self, messages, **kwargs):
            claim = json.loads(messages[1].content)['claims'][0]
            return SimpleNamespace(content=json.dumps({'verdicts': [{'index': claim['index'], 'supported': True, 'reason': 'accepted'}]}))
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: Checks())
    monkeypatch.setattr(chat, 'emit', lambda *a, **k: None)
    claim = {'text': 'The tube is emptied once, leaving 2.40 inches.', 'support': [{'citation': 'p1', 'quote': _TUBE}]}
    issues = asyncio.run(chat._check_claim_support([claim], {'p1': _TUBE}))
    assert len(issues) == 1 and 'computed quantity "leaving 2.40"' in issues[0]['error']


def test_wrong_derivation_is_rejected_even_when_the_model_check_accepts_it(monkeypatch):
    class Checks:
        async def ainvoke(self, messages, **kwargs):
            claim = json.loads(messages[1].content)['claims'][0]
            return SimpleNamespace(content=json.dumps({'verdicts': [{'index': claim['index'], 'supported': True, 'reason': 'accepted'}]}))
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: Checks())
    monkeypatch.setattr(chat, 'emit', lambda *a, **k: None)
    claim = {'text': '1.5 + 4 × 1.5 = 9 qt', 'support': [{'citation': 'p1', 'quote': 'Add 1.5 quarts four times.'}]}
    issues = asyncio.run(chat._check_claim_support([claim], {'p1': 'Add 1.5 quarts four times.'}))
    assert len(issues) == 1 and 'does not recompute' in issues[0]['error']


def test_claim_check_offers_recorded_metadata_and_derivation_rule_not_headers(monkeypatch):
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: SimpleNamespace())
    claim = {'text': 'Observing Handbook No. 2 gives the rule.', 'support': [{'citation': 'PDF:1:p49:c84', 'quote': 'raise today’s MAXIMUM'}]}
    documents = {'PDF:1:p49:c84': {'document': 'observing-handbook-2.pdf', 'physical_page': 49}, 'PDF:2:p1:c0': {'document': 'other.pdf', 'physical_page': 1}}
    requests, _ = chat._prepare_claim_checks([claim], {'PDF:1:p49:c84': 'raise today’s MAXIMUM'}, '', {}, documents=documents)
    system, human = requests[0][1][0].content, json.loads(requests[0][1][1].content)
    assert human['recorded_document_metadata'] == {'PDF:1:p49:c84': {'document': 'observing-handbook-2.pdf', 'physical_page': 49}}
    assert 'DERIVED by explicit arithmetic' in system and 'recompute' in system
    assert 'edition, year or author that neither that record nor the cited evidence states is unsupported' in system
    assert 'Section headers are search aids, not metadata' in system

# WP-12, D-11: deterministic literal gate before the model support check.
_PUMP = 'Model PX-0100 runs at 1,450 rpm. Do not exceed 6 bar. Flow enters from the left inlet.'


@pytest.mark.parametrize('text,problem', [
    ('PX-0100 runs at 1450 rpm.', None),                                       # Number compared by value.
    ('Model PX-0100 must not exceed 6 bar.', None),                             # Negation and unit stated.
    ('Flow enters from the left.', None),                                       # Direction stated.
    ('The sources do not state a flow rate for PX-0100.', None),                # Saying the sources lack a fact is not a negated fact.
    ('PX-100 runs at 1,450 rpm.', 'Identifier "PX-100"'),                       # Leading zero dropped.
    ('px-0100 runs at 1,450 rpm.', None),                                       # Lowercase words are compared by their numbers.
    ('Model PX_0100 runs at 1,450 rpm.', 'Identifier "PX_0100"'),               # Separator changed.
    ('Model PX-0101 runs at 1,450 rpm.', 'Identifier "PX-0101"'),               # Near-collision identifier.
    ('PX-0100 runs at 1,540 rpm.', 'Number 1,540'),
    ('PX-0100 is limited to 6 psi.', 'Unit "psi"'),
    ('Do not exceed six bar.', None),                                           # A count word compared by value.
    ('Do not exceed seven bar.', 'Number seven'),                               # A wrong spelled count.
    ('Flow enters from the right inlet.', 'Direction word "right"'),
])
def test_literal_gate_rules(text, problem):
    claim = {'text': text, 'support': [{'citation': 'p1', 'quote': _PUMP}]}
    issue = chat._literal_issue(claim)
    assert issue is None if problem is None else problem in issue


def test_literal_gate_sources_question_metadata_and_rounding():
    claim = lambda text, quote='Gauge reads 43.5 °F.': {'text': text, 'support': [{'citation': 'p1', 'quote': quote}]}
    # The cited passage the model check receives also counts, not only the selected span.
    assert chat._literal_issue(claim('The limit is 9 bar.', 'The limit is'), passages={'p1': 'The limit is 9 bar.'}) is None
    assert 'Number 9' in chat._literal_issue(claim('The limit is 9 bar.', 'The limit is'))
    # A recorded filename names a document without case; an identifier in it is not case-sensitive there.
    assert chat._literal_issue(claim('The UNO R4 guide lists it.', 'It is listed.'), documents={'p1': {'document': 'uno-r4.pdf'}}) is None
    # Question numbers are inputs; question identifiers only in a claim that says the sources do not show them.
    assert chat._literal_issue(claim('At 50 °F the reading differs.'), 'Is 50 °F shown?') is None
    assert 'Identifier "TX-9"' in chat._literal_issue(claim('TX-9 reads 43.5 °F.'), 'What does TX-9 read?')
    assert chat._literal_issue(claim('The sources do not show TX-9.'), 'What does TX-9 read?') is None
    # A stated value rounded to a whole number, and a recomputed expression's result.
    assert chat._literal_issue(claim('43.5 °F rounds to 44 °F.')) is None
    assert chat._literal_issue(claim('43.5 + 1.5 = 45 °F.')) is None
    assert 'negates a fact' in chat._literal_issue(claim('The gauge does not read 43.5 °F.'))
    # C19: a unit conversion needs a cited factor and a recomputed expression.
    assert 'Number 87' in chat._literal_issue(claim('The 6 bar limit is about 87 psi.', 'Limit 6 bar.'))
    assert 'Unit "psi"' in chat._literal_issue(claim('The limit is 6 psi.', 'Limit 6 bar.'))
    assert chat._literal_issue(claim('6 × 14.5 = 87 psi.', 'Limit 6 bar. 1 bar = 14.5 psi.')) is None
    # A premise correction "1.00 inch, not 2.00" contrasts values; it is not a negated source fact.
    assert chat._literal_issue(claim('The tube holds 1.00 inch, not 2.00 inches.', 'The tube holds 1.00 inch.'), 'Is it 2.00 inches?') is None


def test_literal_mismatch_fails_without_a_model_check_and_visual_claims_go_to_the_model(monkeypatch):
    checked, events = [], []
    class Checks:
        async def ainvoke(self, messages, **kwargs):
            claim = json.loads(messages[1].content)['claims'][0]
            checked.append(claim['text'])
            return SimpleNamespace(content=json.dumps({'verdicts': [{'index': claim['index'], 'supported': True, 'reason': 'accepted'}]}))
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: Checks())
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, **data}))
    claims = [{'text': 'Model PX-0101 runs at 1,450 rpm.', 'support': [{'citation': 'p1', 'quote': _PUMP}]},
              {'text': 'Model PX-0100 runs at 1,450 rpm.', 'support': [{'citation': 'p1', 'quote': _PUMP}]}]
    issues = asyncio.run(chat._check_claim_support(claims, {'p1': _PUMP}))
    assert checked == ['Model PX-0100 runs at 1,450 rpm.'], 'The mismatched claim made no model call'
    assert [i['claim'] for i in issues] == [0] and 'PX-0101' in issues[0]['error']
    plan = next(e for e in events if e['step'] == 'turn_plan')
    assert (plan['claims'], plan['deterministic_rejections'], plan['model_claim_checks'], plan['completeness'], plan['calls']) == (2, 1, 1, 0, 1)
    # A claim whose check carries a page image is left to the model: the page can show what derived text misreads.
    page = {'id': 'V1', 'citation': 'PDF:1:p1:visual', 'cited_by': ['p1']}
    assert chat._claim_visuals(claims[0], {'V1': page}) and chat._literal_issue(
        {'text': 'Reads 112KT.', 'support': [{'kind': 'visual', 'citation': 'PDF:1:p1:visual'}]}) is None


def test_turn_plan_counts_the_correction_and_reuses_unchanged_verdicts(monkeypatch):
    """The plan event reports this attempt's model calls and the remaining correction's minimum; a correction
    re-checks only the changed claim and never a deterministically rejected one."""
    from app.services import chat_budget as budget
    drafts = [['Charge 1.5 quarts.', 'Charge 2.5 quarts.'], ['Charge 1.5 quarts.', 'Use four containers.']]
    checked, events = [], []
    class Answer:
        async def ainvoke(self, messages, **kwargs):
            texts = drafts[len([e for e in events if e['step'] == 'generation_complete'])]
            span = _span(kwargs, '_ClaimReferences')
            return SimpleNamespace(content=json.dumps({'answerable': True, 'claims': [{'text': t, 'evidence': [span]} for t in texts]}))
    class Checks:
        async def ainvoke(self, messages, **kwargs):
            if kwargs['response_format']['json_schema']['name'] == 'AnswerCoverage':
                checked.append('coverage')
                return SimpleNamespace(content=json.dumps({'requirements': [{'fact': 'Charge', 'evidence': [_span(kwargs, '_RequiredFact')], 'covered': True}]}))
            claim = json.loads(messages[1].content)['claims'][0]
            checked.append(claim['text'])
            return SimpleNamespace(content=json.dumps({'verdicts': [{'index': claim['index'], 'supported': True, 'reason': 'checked'}]}))
    monkeypatch.setattr(chat, 'get_answer_model', lambda: Answer())
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: Checks())
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append({'step': step, **data}))
    monkeypatch.setattr(chat, 'calls_left', lambda: 10)
    answer = asyncio.run(chat._stream_grounded_answer('', 'How much?', {'p1': 'Charge 1.5 quarts. Use four containers.'}, question='How much?'))
    assert 'four containers' in answer
    assert checked == ['Charge 1.5 quarts.', 'coverage', 'Use four containers.', 'coverage']
    plans = [{k: e[k] for k in ('deterministic_rejections', 'reused', 'model_claim_checks', 'calls', 'correction_minimum', 'correction_fits')}
             for e in events if e['step'] == 'turn_plan']
    assert plans == [{'deterministic_rejections': 1, 'reused': 0, 'model_claim_checks': 1, 'calls': 2, 'correction_minimum': 2, 'correction_fits': True},
                     {'deterministic_rejections': 0, 'reused': 1, 'model_claim_checks': 1, 'calls': 2, 'correction_minimum': 0, 'correction_fits': None}]
    assert budget.calls_left() is None  # Outside an operation budget there is no turn cap to report.
    # Failed drafts keep each claim's hash and deterministic outcome in the run events (measured live in WP-14/WP-22).
    first, second = [e['drafts'] for e in events if e['step'] == 'turn_plan']
    import hashlib
    assert [d['text_sha256'] for d in first] == [hashlib.sha256(t.encode()).hexdigest() for t in drafts[0]]
    assert first[0]['deterministic'] is None and 'Number 2.5' in first[1]['deterministic'] and 'Charge 2.5' not in json.dumps(events)
    assert [d['reused'] for d in second] == [True, False] and all(d['deterministic'] is None for d in second)


@pytest.mark.parametrize('left,correction,sent', [(3, True, False), (4, True, True), (2, False, True)])
def test_checks_cannot_spend_the_reserved_correction(monkeypatch, left, correction, sent):
    """One claim check and completeness need 2 calls; a remaining correction holds 2 more before any check is sent."""
    checked, events = [], []
    class Checks:
        async def ainvoke(self, messages, **kwargs):
            if kwargs['response_format']['json_schema']['name'] == 'AnswerCoverage':
                checked.append('coverage')
                return SimpleNamespace(content=json.dumps({'requirements': [{'fact': 'Speed', 'evidence': [_span(kwargs, '_RequiredFact')], 'covered': True}]}))
            claim = json.loads(messages[1].content)['claims'][0]
            checked.append(claim['text'])
            return SimpleNamespace(content=json.dumps({'verdicts': [{'index': claim['index'], 'supported': True, 'reason': 'checked'}]}))
    monkeypatch.setattr(chat, 'get_fast_chat_model', lambda: Checks())
    monkeypatch.setattr(chat, 'emit', lambda step, message, **data: events.append(step))
    monkeypatch.setattr(chat, 'calls_left', lambda: left)
    claim = {'text': 'Model PX-0100 runs at 1,450 rpm.', 'support': [{'citation': 'p1', 'quote': _PUMP}]}
    run = chat._check_claim_support([claim], {'p1': _PUMP}, 'What speed?', correction=correction)
    if sent:
        assert asyncio.run(run) == [] and checked
    else:
        with pytest.raises(chat.ChatBudgetExceeded, match='reserved correction'):
            asyncio.run(run)
        assert checked == [] and 'budget_rejected' in events
