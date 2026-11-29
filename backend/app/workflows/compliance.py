"""Compliance workflow (LangGraph).

A controlled 4-stage graph over the knowledge graph:

    resolve_scope -> gather -> reason -> assemble

Two scopes:
  - rule scope   (rule_hint):  which assets subject to a rule are at risk?
  - asset scope  (asset_hint): which rules does an asset owe, and is it at risk?

WP-20: gather builds a DETERMINISTIC status table per rule and asset as of a stated
date (compliant, due soon, overdue, never completed, unknown, conflicting). The
narrative is built from that table. An optional model summary (COMPLIANCE_MODEL_SUMMARY,
off by default) cites table rows and is checked like chat claims; it never changes
the table. Every result is labelled "not legal certification".

Cost per run: 0 model calls by default; with the summary on, one draft plus its checks.
"""

from __future__ import annotations

import calendar
import json
import operator
import re
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, aclosing
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Any, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from app.db import get_pool
from app.engine.graph.model import RelationType, asset_node, rule_node
from app.services.llm import get_answer_model, structured_output_kwargs, resilient, completion_exhausted, response_text as _text_of
from app.services.chat_budget import budget_run_id, budgeted_workflow
from app.services.telemetry import corpus_fingerprint, staged_node
from app.config import chat_chain, get_settings, uses_fake_models

from .base import emit, pooled, run_durable, sse
from . import rubrics
from .resolve_mention import resolve_mention
from .retrieval import save_workflow_run

Reasoner = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


class _SummaryClaim(BaseModel):
    text: str = Field(min_length=1, max_length=600, description="one statement the cited status rows state")
    evidence: list[str] = Field(min_length=1, max_length=6, description="status-row IDs that state this claim")


class ComplianceSummary(BaseModel):
    """Optional model summary (COMPLIANCE_MODEL_SUMMARY). The status table stays deterministic and authoritative."""
    claims: list[_SummaryClaim] = Field(min_length=1, max_length=8)


_SYSTEM = rubrics.COMPLIANCE

_JSON_SHAPE = (
    '\n\nRespond with ONLY a JSON object (no prose, no markdown fences) of exactly this shape:\n'
    '{"claims": [{"text": "one statement the cited rows state", "evidence": ["row ID(s)"]}]}'
)

NOT_CERTIFICATION = "Status from recorded obligations only; not legal certification."
AT_RISK = ("overdue", "never_completed")
_ORDER = ("compliant", "due_soon", "overdue", "never_completed", "unknown", "conflicting")
_PERIODS = {"daily": (1, "days"), "weekly": (7, "days"), "fortnightly": (14, "days"), "biweekly": (14, "days"),
            "monthly": (1, "months"), "quarterly": (3, "months"), "semiannual": (6, "months"),
            "semi-annual": (6, "months"), "half-yearly": (6, "months"), "biannual": (6, "months"),
            "annual": (12, "months"), "annually": (12, "months"), "yearly": (12, "months")}
_UNITS = {"day": (1, "days"), "week": (7, "days"), "month": (1, "months"), "year": (12, "months")}


def _interval(key: str, value: Any) -> tuple[int, str] | None:
    """A rule interval from one source field: a period label, "N days|weeks|months|years", or a bare number (days,
    or months/years when the field name says so). None when unreadable."""
    text = str(value).strip().lower()
    if text in _PERIODS:
        return _PERIODS[text]
    if m := re.fullmatch(r"(?:every\s+)?(\d+)\s*(day|week|month|year)s?", text):
        size, unit = _UNITS[m[2]]
        return (int(m[1]) * size, unit) if int(m[1]) else None
    if text.isdigit() and int(text):
        name = key.lower()
        return (int(text), "months") if "month" in name else (int(text) * 12, "months") if "year" in name else (int(text), "days")
    return None


def _shown(interval: tuple[int, str]) -> str:
    return f"{interval[0]} {interval[1][:-1] if interval[0] == 1 else interval[1]}"


def _add(day: date, interval: tuple[int, str]) -> date:
    size, unit = interval
    if unit == "days":
        return day + timedelta(days=size)
    year, month = divmod(day.year * 12 + day.month - 1 + size, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _completed_on(meta: dict[str, Any]) -> date | None:
    """A completion-named date field first, else a plain date field (not a due, start, planned or report date)."""
    names = {k: k.lower() for k in meta}
    for keys in ([k for k, n in names.items() if "complet" in n],
                 [k for k, n in names.items() if "date" in n and not re.search(r"due|start|sched|plan|report", n)]):
        if days := [d for k in keys if (d := _day(meta[k]))]:
            return max(days)
    return None


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def obligation_rows(subjects: list[dict[str, Any]], work_orders: list[dict[str, Any]], as_of: str,
                    due_soon_days: int) -> list[dict[str, Any]]:
    """WP-20: the status of each rule and asset as of a stated date, from SUBJECT_TO and HAS_WORK_ORDER edges.
    Deterministic and authoritative; the narrative and any model summary only restate it."""
    as_of_day = date.fromisoformat(as_of)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for s in subjects:
        groups.setdefault((s["source_id"], s["target_id"]), []).append(s.get("metadata") or {})
    rows = []
    for n, ((asset, rule), metas) in enumerate(sorted(groups.items()), 1):
        rule_id = rule.removeprefix("rule:")
        fields = [(k, v) for m in metas for k, v in (m.get("interval") or {}).items()]
        intervals = {i for k, v in fields if (i := _interval(k, v))}
        intervals |= {i for m in metas if (i := _PERIODS.get(str(m.get("period") or "").strip().lower()))}
        windows = {str(m["period"]) for m in metas if m.get("period") and str(m["period"]).strip().lower() not in _PERIODS}
        done, other = [], []
        for w in work_orders:
            meta = w.get("metadata") or {}
            if w["source_id"] != asset or str(meta.get("rule_id") or "") not in (rule, rule_id):
                continue
            if windows and str(meta.get("period")) not in windows:
                continue  # A completion for another period cannot satisfy this one.
            (done if str(meta.get("status") or "").strip().lower() == "completed" else other).append(meta)
        dated = sorted(((d, m) for m in done if (d := _completed_on(m))), key=lambda x: x[0])
        counted = [(d, m) for d, m in dated if d <= as_of_day]
        undated = [m for m in done if not _completed_on(m)]
        clash = sorted({str(d) for d, _ in dated} & {str(d) for m in other if (d := _completed_on(m))})
        row: dict[str, Any] = {"id": f"O{n}", "asset": asset, "rule": rule_id, "status": "", "interval": None,
                               "last_completed": None, "due": None, "days": None,
                               "evidence": [m["citation"] for m in metas if m.get("citation")],
                               "work_orders": [m["citation"] for m in done + other if m.get("citation")]}
        if len(intervals) == 1:
            row["interval"] = _shown(next(iter(intervals)))
        if len(intervals) > 1 or len(windows) > 1 or clash:
            parts = ([f"intervals {', '.join(sorted(_shown(i) for i in intervals))}"] if len(intervals) > 1 else []) + \
                    ([f"periods {', '.join(sorted(windows))}"] if len(windows) > 1 else []) + \
                    ([f"work orders dated {', '.join(clash)} are both completed and not completed"] if clash else [])
            row["status"], reason = "conflicting", "conflicting records: " + "; ".join(parts)
        elif not counted and not undated:
            row["status"], reason = "never_completed", f"never completed: no completed work order on or before {as_of}"
        elif windows and not intervals:
            row["status"], reason = "compliant", f"compliant: completed for period {next(iter(windows))}"
        elif not intervals:
            unreadable = f" (unreadable: {', '.join(f'{k}={v}' for k, v in fields)})" if fields else ""
            row["status"], reason = "unknown", "unknown: the rule has no readable interval" + unreadable
        elif not counted:
            row["status"], reason = "unknown", "unknown: the completed work order has no completion date"
        else:
            last, meta = counted[-1]
            due = _add(last, next(iter(intervals)))
            left = (due - as_of_day).days
            row.update(last_completed=str(last), due=str(due), days=abs(left))
            done_by = f"last completed {last}" + (f" ({meta['citation']})" if meta.get("citation") else "")
            if left < 0:
                row["status"], reason = "overdue", f"overdue by {-left} days: {done_by}, due {due}"
            elif left <= due_soon_days:
                row["status"], reason = "due_soon", f"due soon, in {left} days: {done_by}, due {due}"
            else:
                row["status"], reason = "compliant", f"compliant: {done_by}, next due {due}"
        row["reason"] = reason
        row["sentence"] = f"{asset} {rule_id}: {reason}."
        rows.append(row)
    return rows


def table_narrative(rows: list[dict[str, Any]], as_of: str) -> dict[str, Any]:
    """The deterministic narrative: counts and row sentences copied from the status table."""
    counts = Counter(r["status"] for r in rows)
    statuses = set(counts)
    return {
        "generation_mode": "table",
        "summary": (f"As of {as_of}, {len(rows)} obligation(s): "
                    + ", ".join(f"{counts[s]} {s.replace('_', ' ')}" for s in _ORDER if counts[s]) + ". " + NOT_CERTIFICATION),
        "posture": "at_risk" if statuses & set(AT_RISK) else "unknown" if statuses & {"unknown", "conflicting"} else "compliant",
        "contradictions": [r["sentence"] for r in rows if r["status"] == "conflicting"],
        "unresolved": [r["sentence"] for r in rows if r["status"] == "unknown"],
    }


async def _default_reason(question: str, evidence: dict[str, Any]) -> dict[str, Any]:
    """Optional summary: claims cite status-row IDs, the server copies each row sentence as the quote, and every claim
    runs the chat deterministic gate and isolated model check. Failed claims are dropped; the table never changes."""
    from . import chat
    rows = evidence.get("obligations") or []
    passages = {f"obligation:{r['id']}": r["sentence"] for r in rows}
    q = question.strip() or "Summarize the compliance status of these obligations."
    listing = json.dumps([{"id": r["id"], "text": r["sentence"]} for r in rows], ensure_ascii=False)
    human = f"Status rows (claims cite only these IDs):\n{listing}\n\nTask: {q}{_JSON_SHAPE}"
    schema = ComplianceSummary.model_json_schema()
    schema["$defs"]["_SummaryClaim"]["properties"]["evidence"]["items"]["enum"] = sorted(r["id"] for r in rows)
    try:
        model = resilient(get_answer_model())
        raw = await model.ainvoke(
            [SystemMessage(content=_SYSTEM), HumanMessage(content=human)],
            **structured_output_kwargs("ComplianceSummary", schema),
        )
        if completion_exhausted(raw):
            raise ValueError("Truncated workflow output")
        data = ComplianceSummary.model_validate_json(_text_of(raw))
        claims = [{"text": c.text, "support": [{"citation": f"obligation:{id}", "quote": passages[f"obligation:{id}"]}
                                               for id in dict.fromkeys(c.evidence)]} for c in data.claims]
        issues = await chat._check_claim_support(claims, passages)
    except Exception as exc:  # An unknown row ID is a KeyError; unchecked text is never shown.
        return {"generation_mode": "manual_evidence", "error_type": type(exc).__name__, "claims": []}
    failed = {i["claim"] for i in issues}
    return {"generation_mode": "llm", "claims": [c for n, c in enumerate(claims) if n not in failed], "dropped": len(failed)}


class ComplianceState(TypedDict, total=False):
    conn: Any  # Direct callers and tests only; checkpointed runs never store a connection (base.pooled).
    question: str
    rule_hint: str | None
    asset_hint: str | None
    as_of: str                       # ISO date the status table is computed for
    scope: str                       # "rule" | "asset" | "none"
    rule_id: str | None
    unified_id: str | None
    resolution: dict[str, Any]
    at_risk: list[dict[str, Any]]    # deterministic, authoritative
    rules: list[dict[str, Any]]      # the status table: one row per rule and asset
    has_compliance_evidence: bool
    narrative: dict[str, Any] | None
    stages: Annotated[list[str], operator.add]
    result: dict[str, Any] | None


def _edge(record: Any) -> dict[str, Any]:
    edge = dict(record)
    if isinstance(edge.get("metadata"), str):
        edge["metadata"] = json.loads(edge["metadata"])
    return edge


def build_compliance_graph(reasoner: Reasoner = _default_reason, checkpointer=None) -> Any:
    async def resolve_scope(state: ComplianceState) -> dict[str, Any]:
        conn = state["conn"]
        rule_hint = (state.get("rule_hint") or "").strip()
        asset_hint = (state.get("asset_hint") or "").strip()
        if rule_hint:
            emit("resolve", f"Scope: rule '{rule_hint}'")
            return {"stages": ["resolve_scope"], "scope": "rule", "rule_id": rule_hint}
        if asset_hint:
            emit("resolve", f"Resolving asset '{asset_hint}'")
            res = await resolve_mention(conn, asset_hint)
            uid = res.asset.unified_id if res.asset else None
            emit(
                "resolve",
                f"Resolved to {uid}" if uid else (res.reason or "Asset not resolved"),
            )
            return {
                "stages": ["resolve_scope"],
                "scope": "asset" if uid else "none",
                "unified_id": uid,
                "resolution": res.model_dump(),
            }
        emit("resolve", "No rule or asset scope provided")
        return {"stages": ["resolve_scope"], "scope": "none"}

    async def gather(state: ComplianceState) -> dict[str, Any]:
        conn = state["conn"]
        scope = state.get("scope")
        as_of = state.get("as_of") or today()
        subjects: list[dict[str, Any]] = []
        work: list[dict[str, Any]] = []
        if scope in ("rule", "asset"):
            subjects = [_edge(r) for r in await conn.fetch(
                "select source_id, target_id, metadata from edges where relation_type = $1 and "
                "(target_id = $2 or source_id = $3) order by source_id, target_id, id",
                RelationType.SUBJECT_TO.value,
                rule_node(state["rule_id"]) if scope == "rule" else None,
                asset_node(state["unified_id"]) if scope == "asset" else None)]
            work = [_edge(r) for r in await conn.fetch(
                "select source_id, metadata from edges where relation_type = $1 and source_id = any($2::text[]) order by id",
                RelationType.HAS_WORK_ORDER.value, sorted({s["source_id"] for s in subjects}))]
        rows = obligation_rows(subjects, work, as_of, get_settings().compliance_due_soon_days)
        at_risk = [{"asset": r["asset"], "rule": r["rule"], "reason": r["reason"]} for r in rows if r["status"] in AT_RISK]
        emit(
            "gather",
            f"Checked compliance as of {as_of}: {len(rows)} obligation(s), {len(at_risk)} at risk",
            at_risk=len(at_risk),
        )
        return {
            "stages": ["gather"],
            "as_of": as_of,
            "at_risk": at_risk,
            "rules": rows,
            "has_compliance_evidence": bool(rows),
        }

    async def reason(state: ComplianceState) -> dict[str, Any]:
        if not state.get("has_compliance_evidence"):
            emit("reason", "No compliance rules linked to this scope in the index.")
            narrative = {
                "generation_mode": "no_evidence",
                "summary": (
                    "No compliance rules are linked to this scope in the current "
                    "index, so compliance cannot be determined from available evidence. " + NOT_CERTIFICATION
                ),
                "posture": "unknown",
                "contradictions": [],
                "unresolved": ["No SUBJECT_TO (rule) evidence found for this scope."],
            }
            return {"stages": ["reason"], "narrative": narrative}
        rows = state.get("rules") or []
        narrative = table_narrative(rows, state["as_of"])
        if get_settings().compliance_model_summary:
            emit("reason", "Writing a model summary of the status table and checking its claims")
            summary = await reasoner(state.get("question", ""), {"obligations": rows})
            if summary.get("claims"):
                narrative.update(generation_mode="llm", model_claims=summary["claims"])
            else:
                narrative["model_error"] = summary.get("error_type") or "No summary claim passed the source checks"
        emit("reason", f"Posture: {narrative['posture']}")
        return {"stages": ["reason"], "narrative": narrative}

    async def assemble(state: ComplianceState) -> dict[str, Any]:
        result = {
            "scope": state.get("scope"),
            "rule_id": state.get("rule_id"),
            "asset": state.get("unified_id"),
            "resolution": state.get("resolution"),
            "as_of": state.get("as_of"),
            "due_soon_days": get_settings().compliance_due_soon_days,
            # Deterministic, authoritative — never model-generated.
            "obligations": state.get("rules") or [],
            "at_risk_assets": state.get("at_risk", []),
            "assessed_rule_links": len(state.get("rules") or []),
            "narrative": state.get("narrative"),
            "certification": NOT_CERTIFICATION,
            "evidence_from": "index",
        }
        emit("complete", "Compliance analysis complete", result=result)
        return {"stages": ["assemble"], "result": result}

    g = StateGraph(ComplianceState)
    for name, node in [("resolve_scope", pooled(resolve_scope)), ("gather", pooled(gather)), ("reason", reason), ("assemble", assemble)]:
        g.add_node(name, staged_node("compliance", name, node))

    g.add_edge(START, "resolve_scope")
    g.add_edge("resolve_scope", "gather")
    g.add_edge("gather", "reason")
    g.add_edge("reason", "assemble")
    g.add_edge("assemble", END)
    return g.compile(checkpointer=checkpointer)


_compiled = {}


def get_compliance_graph(checkpointer=None) -> Any:
    if checkpointer not in _compiled:
        _compiled[checkpointer] = build_compliance_graph(checkpointer=checkpointer)
    return _compiled[checkpointer]


async def compliance_events(question: str, rule_hint: str | None = None, asset_hint: str | None = None, *,
                            as_of: str | None = None, run_id: str | None = None, checkpointer=None) -> AsyncIterator[dict]:
    """Compliance events. With a checkpointer the graph is the run's thread: a restart skips finished nodes."""
    from . import chat  # chat imports this module
    from app.services.persistence import graph_is_current, GRAPH_PENDING_MESSAGE
    config = {'configurable': {'thread_id': run_id}} if checkpointer else {}
    resuming = checkpointer is not None and await checkpointer.aget_tuple(config) is not None
    if not resuming:  # A checkpoint exists only after the guard passed.
        guarded = await chat.workflow_guard('compliance', question, rule=rule_hint, asset=asset_hint)
        if guarded:
            yield {"step": "complete", "message": guarded["message"], "result": {**guarded, "narrative": None, "at_risk_assets": []}}
            return
    pool = get_pool()
    async with AsyncExitStack() as held:
        conn = await held.enter_async_context(pool.acquire())
        await held.enter_async_context(conn.transaction(isolation="repeatable_read"))
        if not await graph_is_current(conn):
            yield {"step": "complete", "result": {"resolved": False, "message": GRAPH_PENDING_MESSAGE, "narrative": None, "at_risk_assets": []}}
            return
        # The date is fixed at the start, so a resumed run keeps the same as-of date.
        state: ComplianceState = {"question": question, "rule_hint": rule_hint, "asset_hint": asset_hint, "as_of": as_of or today(),
                                  "stages": [], **({} if checkpointer else {"conn": conn})}
        if not resuming:
            yield {"step": "start", "message": "Starting compliance analysis"}
        metadata = {'atlas_run_id': budget_run_id(), 'atlas_run_kind': 'compliance', 'corpus_fingerprint': await corpus_fingerprint(conn),
                    'prompt_versions': {'compliance': rubrics.PROMPT_VERSIONS['compliance']}, 'answer_chain': [f"{m} ({p})" for p, m in chat_chain(get_settings(), 'answer')]}
        if checkpointer:
            await held.aclose()  # Checkpointed nodes acquire their own connections.
        final: dict[str, Any] | None = None
        graph = get_compliance_graph(checkpointer) if checkpointer else get_compliance_graph()
        async for chunk in graph.astream(None if resuming else state, config={**config, 'run_name': 'Atlas compliance', 'metadata': metadata},
                                         stream_mode="custom", **({'durability': 'sync'} if checkpointer else {})):
            if chunk.get("step") == "complete":
                final = chunk.get("result")
                if uses_fake_models(get_settings()):
                    final['test_model'] = True
            yield chunk
        if checkpointer:
            final = final or (await graph.aget_state(config)).values.get('result')
            async with pool.acquire() as conn:
                await save_workflow_run(conn, "compliance", question, final, asset=asset_hint, rule=rule_hint)
        else:
            await save_workflow_run(conn, "compliance", question, final, asset=asset_hint, rule=rule_hint)


@budgeted_workflow(encode=sse)
async def run_compliance_events(
    question: str,
    rule_hint: str | None = None,
    asset_hint: str | None = None,
    as_of: str | None = None,
) -> AsyncIterator[str]:
    """Run compliance analysis, streaming per-stage status (SSE)."""
    async with aclosing(compliance_events(question, rule_hint, asset_hint, as_of=as_of)) as events:
        async for event in events:
            yield sse(event)


async def run_compliance(row, emit_event) -> str:
    """The durable `compliance` run handler."""
    from app.services.checkpoints import get_checkpointer
    request = json.loads(row['request'])
    saver = await get_checkpointer()
    status = await run_durable(row, emit_event, compliance_events(request.get('question', ''), request.get('rule'), request.get('asset'),
                                                                  as_of=request.get('as_of'), run_id=row['id'], checkpointer=saver))
    await saver.adelete_thread(row['id'])  # A finished run needs no checkpoint; its events and result remain.
    return status
