"""WP-20 compliance obligations: status per rule and asset as of a stated date, built deterministically from records.

The gate scenario projects the demo corpus and the synthetic stale and contradictory records through the operational
edge builder (no model call), then computes the status table and its narrative (L01-L07).
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.engine.resolution import SourceRecord
from app.workflows import compliance, extract_ops
from app.workflows.retrieval import relation_from_description

ROOT = Path(__file__).resolve().parents[2]
AS_OF = "2026-11-29"


def project(*corpora: Path, monkeypatch) -> list[dict]:
    """Operational edges for connector-format corpora, clustered by asset tag (serials map through the register)."""
    async def extracted(conn, rid, text, raw):
        return {"rule_id": raw.get("rule_id"), "status": raw.get("status"), "sensors": [], "is_anomaly": True,
                "extraction_mode": "test"}
    monkeypatch.setattr(extract_ops, "_load_or_extract", extracted)

    class Conn:
        def __init__(self): self.edges = []
        async def execute(self, query, *args):
            if query.startswith("insert into edges"):
                self.edges.append({"source_id": args[0], "relation": args[1], "target_id": args[2], "metadata": json.loads(args[3])})
    records, raw, relation, cluster = [], {}, {}, {}
    for path in corpora:
        for connector in json.loads(path.read_text(encoding="utf-8"))["connectors"]:
            relation[connector["name"]] = relation_from_description(connector["description"], connector["name"])
            for rec in connector["records"]:
                rid = f"{connector['name']}:{rec['record_id']}"
                records.append(SourceRecord(record_id=rid, system=connector["name"]))
                raw[rid] = rec
    tags = {r["serial_number"]: r["asset_tag"] for r in raw.values() if r.get("serial_number") and r.get("asset_tag")}
    for rid, rec in raw.items():
        cluster[rid] = rec.get("asset_tag") or tags.get(rec.get("serial_number"))
    conn = Conn()
    asyncio.run(extract_ops.rebuild_operational_edges(conn, records, {k: v for k, v in cluster.items() if v}, relation, raw))
    return conn.edges


def table(edges: list[dict], as_of: str = AS_OF) -> dict[tuple[str, str], dict]:
    rows = compliance.obligation_rows([e for e in edges if e["relation"] == "SUBJECT_TO"],
                                      [e for e in edges if e["relation"] == "HAS_WORK_ORDER"], as_of, 14)
    return {(r["asset"].removeprefix("asset:"), r["rule"]): r for r in rows}


@pytest.fixture
def gate_edges(monkeypatch):
    return project(Path(__file__).parent / "fixtures" / "compliance" / "demo_corpus.json", Path(__file__).parent / "fixtures" / "compliance" / "synthetic_records.json",
                   monkeypatch=monkeypatch)


def test_each_status_on_demo_and_synthetic_records(gate_edges):
    rows = table(gate_edges)
    status = {k: r["status"] for k, r in rows.items()}
    assert status == {
        ("P-101", "RULE-VIB-Q"): "never_completed", ("db-prod-02", "RULE-PATCH-Q"): "never_completed",  # demo: no work order cites a rule
        ("SYN-A", "RULE-SYN-LUBE"): "compliant", ("SYN-A", "RULE-SYN-FILTER"): "due_soon",  # L01, L06
        ("SYN-B", "RULE-SYN-LUBE"): "overdue",  # L02
        ("SYN-C", "RULE-SYN-LUBE"): "never_completed",  # L03: an open work order is not a completion
        ("SYN-D", "RULE-SYN-CAL"): "unknown", ("SYN-D", "RULE-SYN-LUBE"): "unknown",  # L04: no interval; no completion date
        ("SYN-E", "RULE-SYN-LUBE"): "conflicting", ("SYN-E", "RULE-SYN-PATCH"): "conflicting",  # L05
        ("SYN-F", "RULE-SYN-TEST"): "never_completed",  # its only completion is after the as-of date
        ("SYN-G", "RULE-SYN-LUBE"): "unknown",  # unreadable interval
    }
    assert rows[("SYN-B", "RULE-SYN-LUBE")]["days"] == 122 and rows[("SYN-B", "RULE-SYN-LUBE")]["due"] == "2026-07-30"
    assert "overdue by 122 days" in rows[("SYN-B", "RULE-SYN-LUBE")]["sentence"]
    assert rows[("SYN-A", "RULE-SYN-FILTER")]["due"] == "2026-12-05" and rows[("SYN-A", "RULE-SYN-FILTER")]["days"] == 6
    assert rows[("SYN-A", "RULE-SYN-LUBE")]["due"] == "2026-12-30"
    assert "unreadable: interval=when needed" in rows[("SYN-G", "RULE-SYN-LUBE")]["reason"]
    assert "intervals 180 days, 90 days" in rows[("SYN-E", "RULE-SYN-LUBE")]["reason"]
    assert "2026-10-10 are both completed and not completed" in rows[("SYN-E", "RULE-SYN-PATCH")]["reason"]
    assert rows[("SYN-E", "RULE-SYN-LUBE")]["evidence"] == ["Synthetic Compliance Register:SREG-7", "Synthetic Compliance Register:SREG-8"]


def test_as_of_date_moves_the_status(gate_edges):
    later = table(gate_edges, "2026-12-20")
    assert later[("SYN-F", "RULE-SYN-TEST")]["status"] == "compliant" and later[("SYN-F", "RULE-SYN-TEST")]["due"] == "2027-01-15"
    assert later[("SYN-A", "RULE-SYN-FILTER")]["status"] == "overdue" and later[("SYN-A", "RULE-SYN-FILTER")]["days"] == 15
    assert later[("SYN-A", "RULE-SYN-LUBE")]["status"] == "due_soon"
    earlier = table(gate_edges, "2026-07-30")
    assert earlier[("SYN-B", "RULE-SYN-LUBE")]["status"] == "due_soon" and earlier[("SYN-B", "RULE-SYN-LUBE")]["days"] == 0
    assert earlier[("SYN-A", "RULE-SYN-LUBE")]["status"] == "never_completed"


def test_narrative_matches_the_table_and_says_not_legal_certification(gate_edges):
    rows = list(table(gate_edges).values())
    narrative = compliance.table_narrative(rows, AS_OF)
    assert narrative["generation_mode"] == "table" and narrative["posture"] == "at_risk"
    assert narrative["summary"] == (f"As of {AS_OF}, 12 obligation(s): 1 compliant, 1 due soon, 1 overdue, 4 never completed, "
                                    "3 unknown, 2 conflicting. " + compliance.NOT_CERTIFICATION)
    assert "not legal certification" in narrative["summary"]
    assert narrative["contradictions"] == [r["sentence"] for r in rows if r["status"] == "conflicting"]
    assert narrative["unresolved"] == [r["sentence"] for r in rows if r["status"] == "unknown"]
    for r in rows:  # Each row sentence states its own status.
        assert r["sentence"].startswith(f"{r['asset']} {r['rule']}: {r['status'].replace('_', ' ')}")
    only_current = [r for r in rows if r["status"] in ("compliant", "due_soon")]
    assert compliance.table_narrative(only_current, AS_OF)["posture"] == "compliant"
    assert compliance.table_narrative([r for r in rows if r["status"] == "unknown"], AS_OF)["posture"] == "unknown"


def test_period_window_and_month_end_arithmetic():
    rule = {"source_id": "asset:x", "target_id": "rule:R", "metadata": {"period": "2026", "citation": "reg"}}
    old = {"source_id": "asset:x", "metadata": {"rule_id": "R", "status": "completed", "period": "2025"}}
    current = {"source_id": "asset:x", "metadata": {"rule_id": "rule:R", "status": "completed", "period": "2026"}}
    assert compliance.obligation_rows([rule], [old], AS_OF, 14)[0]["status"] == "never_completed"
    assert compliance.obligation_rows([rule], [old, current], AS_OF, 14)[0]["status"] == "compliant"
    assert compliance._add(compliance.date(2026, 1, 31), (1, "months")) == compliance.date(2026, 2, 28)
    assert compliance._interval("interval_years", "2") == (24, "months") and compliance._interval("frequency", "every 2 weeks") == (14, "days")
    assert compliance._interval("interval", "0 days") is None


def test_model_summary_is_off_by_default_and_checked_when_on(monkeypatch):
    from app.config import get_settings
    from app.workflows import chat
    rows = [{"id": "O1", "asset": "asset:x", "rule": "R", "status": "overdue", "sentence": "asset:x R: overdue by 3 days: last completed 2026-01-01, due 2026-11-26."}]
    assert get_settings().compliance_model_summary is False

    class Model:
        async def ainvoke(self, messages, **kwargs):
            assert kwargs["response_format"]["json_schema"]["schema"]["$defs"]["_SummaryClaim"]["properties"]["evidence"]["items"]["enum"] == ["O1"]
            return type("R", (), {"content": json.dumps({"claims": [{"text": "x is overdue by 3 days.", "evidence": ["O1"]},
                                                                    {"text": "x is overdue by 9 days.", "evidence": ["O1"]}]}),
                                  "response_metadata": {}})()
    async def checked(claims, passages, *args, **kwargs):
        assert claims[0]["support"] == [{"citation": "obligation:O1", "quote": rows[0]["sentence"]}]
        return [{"claim": n, "error": "unsupported"} for n, c in enumerate(claims) if "9 days" in c["text"]]
    monkeypatch.setattr(compliance, "get_answer_model", lambda: Model())
    monkeypatch.setattr(compliance, "resilient", lambda m: m)
    monkeypatch.setattr(chat, "_check_claim_support", checked)
    summary = asyncio.run(compliance._default_reason("", {"obligations": rows}))
    assert summary["generation_mode"] == "llm" and [c["text"] for c in summary["claims"]] == ["x is overdue by 3 days."]
    assert summary["dropped"] == 1
