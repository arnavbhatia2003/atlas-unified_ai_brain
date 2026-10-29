import json
from types import SimpleNamespace

import pytest

from evaluate import grade, load_cases
from manage import run


def test_citation_digits_cannot_supply_missing_answer_values():
    case = {"expected":"answer","phrase_groups":[["4"],["30"],["35"]]}
    citation = "PDF:4:p30:c35"
    result = {"answer_mode":"llm","answer":f"The table has minimum and maximum values [{citation}]","citations":[citation]}
    assert not grade(case,result)["checks"]["expected_phrases"]
    result["answer"] = f"The values are 4, 30 and 35 [{citation}]"
    assert grade(case,result)["checks"]["expected_phrases"]


def test_generic_grading_rejects_fallback_wrong_scope_and_fabricated_citations():
    case = {"expected": "answer", "document_id": 77, "phrase_groups": [["17 days"]], "page_groups": [[8]]}
    result = {"answer": "17 days [PDF:77:p8:c2]", "answer_mode": "llm", "citations": [{"id": "PDF:77:p8:c2"}]}
    assert grade(case, result)["automatic_checks_pass"]
    assert not grade(case, {**result, "answer_mode": "source_excerpts"})["automatic_checks_pass"]
    assert not grade({**case, "document_id": 78}, result)["automatic_checks_pass"]
    assert not grade(case, {**result, "citations": []})["automatic_checks_pass"]
    assert grade(case, result)["human_review_required"]


def test_abstention_and_guard_are_distinct_outcomes():
    assert grade({"expected": "abstain"}, {"answer_mode": "no_sources", "answer": "No passages matched"})["automatic_checks_pass"]
    assert not grade({"expected": "answer"}, {"answer_mode": "no_sources", "answer": "No passages matched"})["automatic_checks_pass"]
    assert grade({"expected": "off_topic"}, {"answer_mode": "guard", "intent": "off_topic", "answer": "Outside scope"})["automatic_checks_pass"]


def test_case_validation_does_not_silently_drop_bad_cases():
    case = {"id": "arbitrary", "question": "What is specified?", "expected": "answer"}
    assert load_cases(json.dumps([case])) == [case]
    with pytest.raises(ValueError): load_cases(json.dumps([case, case]))
    with pytest.raises(ValueError): load_cases(json.dumps([{**case, "expected": "always_pass"}]))


def test_evaluation_does_not_turn_startup_failure_into_model_case_results(monkeypatch, tmp_path):
    import httpx
    import evaluate
    class Client:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, path): raise httpx.ConnectError("Service not listening")
        def stream(self, *args, **kwargs): raise AssertionError("Cases must not start before health passes")
    monkeypatch.setattr(evaluate.httpx, "Client", lambda **kwargs: Client())
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([{"id":"case","question":"What is stated?","expected":"answer"}]))
    output = tmp_path / "result.json"
    assert evaluate.run(cases, output, "http://localhost") == 2
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["setup_error"] == "ConnectError" and result["cases"] == []


def test_readiness_failure_does_not_print_a_database_password(monkeypatch, capsys):
    import asyncio
    import manage
    async def fail(*args, **kwargs): raise ConnectionError("password=do-not-print")
    monkeypatch.setattr(manage, "get_settings", lambda: SimpleNamespace(database_url="private"))
    monkeypatch.setattr(manage.asyncpg, "connect", fail)
    assert asyncio.run(run("check")) == 1
    assert "do-not-print" not in capsys.readouterr().out


@pytest.mark.parametrize("scope,code", [("in_scope",0),("unavailable",1)])
def test_model_check_uses_the_live_contract_without_needing_a_database(monkeypatch, scope, code):
    import asyncio
    import manage
    from app.workflows import chat
    async def classified(message): return {"scope":scope,"error_type":"ConnectionError"}
    monkeypatch.setattr(chat,"_triage",classified)
    monkeypatch.setattr(manage,"get_settings",lambda: SimpleNamespace(chat_fast_model="configured"))
    assert asyncio.run(manage.run("check-model")) == code
