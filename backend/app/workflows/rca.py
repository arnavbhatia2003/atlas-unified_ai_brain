"""Root-Cause Analysis workflow (LangGraph).

A controlled 4-stage graph over the operational knowledge graph:

    resolve_asset -> gather_evidence -> reason -> assemble

- resolve_asset:  canonical mention resolution (no LLM). Unknown -> stop, flagged.
- gather_evidence: recursive-CTE walk (Asset->Failure->Cause->Rule) + facts +
                   neighborhood. Pure SQL, no LLM.
- reason:         ONE structured LLM call producing ranked hypotheses made of
                  claims that select evidence-span IDs (record fields and passages
                  of manuals that name the asset's identifiers). Each claim then
                  passes the chat deterministic gate and isolated model check; a
                  failed claim is labelled "inference" (WP-19). Skipped entirely
                  when the graph holds no failure evidence (grounding: say so
                  plainly instead of inventing a cause).
- assemble:       finalize the grounded result (+ evidence provenance).

Cost per run: one draft, one check per claim and one manual search (0 calls if no
failure evidence). Per-stage SSE status via
``emit``. The LLM reasoner is injectable so tests can assert structure without
depending on model wording.
"""

from __future__ import annotations

import json
import operator
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, aclosing
from typing import Annotated, Any, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from app.db import get_pool
from app.engine.graph.model import RelationType, asset_node
from app.engine.graph.store import GraphStore
from app.services.llm import get_answer_model, structured_output_kwargs, resilient, completion_exhausted, response_text as _text_of
from app.services.chat_budget import budget_run_id, budgeted_workflow
from app.services.telemetry import corpus_fingerprint, staged_node
from app.config import chat_chain, get_settings, uses_fake_models

from .base import emit, pooled, run_durable, sse
from . import rubrics
from .resolve_mention import resolve_mention
from .retrieval import (_identifier_patterns, _loads, asset_facts, asset_records, document_search, graph_neighborhood,
                        record_fields, save_workflow_run)

_graph_store = GraphStore()

# Relations that constitute actual failure evidence (vs. mere structure).
_FAILURE_RELATIONS = {
    RelationType.HAS_FAILURE.value,
    RelationType.MAY_BE_CAUSED_BY.value,
    RelationType.VIOLATES.value,
}

Reasoner = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


async def _upstream_failures(conn: Any, uid: str) -> list[dict[str, Any]]:
    """Failures on the assets this asset DEPENDS_ON (one hop) — multi-hop RCA:
    a symptom here may be caused by a fault on an upstream asset it relies on."""
    rows = await conn.fetch(
        """
        select e.target_id as dep, f.metadata as meta
        from edges e
        join edges f on f.source_id = e.target_id and f.relation_type = 'HAS_FAILURE'
        where e.source_id = $1 and e.relation_type = 'DEPENDS_ON'
        """,
        asset_node(uid),
    )
    out: list[dict[str, Any]] = []
    for r in rows:
        meta = r["meta"]
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except json.JSONDecodeError:
                meta = {}
        out.append(
            {
                "depends_on": str(r["dep"]).replace("asset:", ""),
                "observation": (meta or {}).get("observation", ""),
                "detail": (meta or {}).get("detail", ""),
                "component": (meta or {}).get("component", ""),
                "citation": (meta or {}).get("citation", ""),
            }
        )
    return out


_DOCUMENT_PASSAGES = 6


async def _evidence_passages(conn: Any, uid: str, chain: list[dict[str, Any]], upstream: list[dict[str, Any]],
                             question: str) -> dict[str, str]:
    """WP-19 evidence: quotable fields of the asset's records and of each cited failure, work-order and upstream
    record, plus passages from manuals linked to the asset. A manual is linked when its text names an identifier
    (a token with an upper-case letter and a digit, case and separators kept) from the asset's own record fields."""
    items = [r.get("metadata") or {} for r in chain
             if r.get("relation_type") in (RelationType.HAS_FAILURE.value, RelationType.HAS_WORK_ORDER.value)] + list(upstream)
    cited = list(dict.fromkeys(str(m["citation"]) for m in items if m.get("citation")))
    passages: dict[str, str] = {}
    own: dict[str, str] = {}
    for record in await asset_records(conn, uid, k=20):
        own.update(record.raw["record_fields"])
    for r in await conn.fetch("select record_id, raw_json from source_records where record_id = any($1::text[])", cited):
        passages.update(record_fields(r["record_id"], _loads(r["raw_json"])))
    passages.update(own)
    values = " ".join(t for key, text in own.items() if not key.endswith("#record_id")
                      for t in text.split(": ", 1)[-1].split() if re.search("[A-Z]", t))
    patterns = list(_identifier_patterns(values).values())
    documents = [r["document_id"] for r in await conn.fetch(
        "select document_id from document_chunks where text ~ any($1::text[]) group by document_id "
        "order by count(*) desc, document_id limit 8", patterns)] if patterns else []
    if documents:
        query = " ".join([question, *(str(m.get(k) or "") for m in items for k in ("component", "observation"))]).strip()
        found = await document_search(conn, query or "failure", document_ids=documents, k=_DOCUMENT_PASSAGES)
        # A short manual comes back whole; keep the passages sharing most query words (stable order otherwise).
        terms = set(re.findall(r"[a-z0-9]{4,}", query.casefold()))
        for r in sorted(found, key=lambda r: -sum(t in r.text.casefold() for t in terms))[:_DOCUMENT_PASSAGES]:
            passages[r.citation] = r.text
    return passages


def _passages(evidence: dict[str, Any]) -> dict[str, str]:
    """Quotable evidence: stored record fields and manual passages. A cited record whose fields were not found is
    quotable by the verbatim source text its operational edge carries."""
    passages = dict(evidence.get("passages") or {})
    for group in ("observed_failures", "maintenance_history", "upstream_failures"):
        for item in evidence.get(group) or []:
            cite, detail = str(item.get("citation") or ""), str(item.get("detail") or "")
            if cite and detail and cite not in passages and not any(k.startswith(cite + "#") for k in passages):
                passages[cite] = detail
    return passages


def _source_of(citation: str) -> str:
    """The record ID of a record-field citation, or the passage citation itself."""
    return citation.rpartition("#")[0] if "#" in citation and not citation.startswith("PDF:") else citation


# --- structured LLM output -------------------------------------------------
class RCAClaim(BaseModel):
    text: str = Field(min_length=1, max_length=600, description="one statement the selected spans state")
    evidence: list[str] = Field(min_length=1, max_length=6, description="evidence-span IDs that state this claim")


class Hypothesis(BaseModel):
    cause: str = Field(min_length=1, max_length=300, description="the candidate root cause")
    claims: list[RCAClaim] = Field(min_length=1, max_length=6)
    confidence: float = Field(ge=0, le=1, description="0..1 heuristic strength given ONLY the evidence; not a probability")


class RCAReport(BaseModel):
    hypotheses: list[Hypothesis] = Field(min_length=1, max_length=5)


_SYSTEM = rubrics.RCA

def _format_evidence(evidence: dict[str, Any]) -> str:
    lines = [f"Asset: {evidence.get('asset')}"]
    ident = evidence.get("identifiers")
    if ident:
        lines.append(f"Identifiers: {ident}")
    failures = evidence.get("observed_failures") or []
    if failures:
        lines.append("\nObserved failures (symptoms only — cause withheld):")
        for i, f in enumerate(failures, 1):
            cite = f.get("citation") or "?"
            comp = f.get("component") or "unspecified component"
            lines.append(f"  {i}. [{cite}] component: {comp}")
            lines.append(f"     observed: {f.get('detail') or f.get('observation')}")
    upstream = evidence.get("upstream_failures") or []
    if upstream:
        lines.append(
            "\nUpstream dependency failures (this asset DEPENDS_ON these — a "
            "symptom here may originate there):"
        )
        for u in upstream:
            cite = u.get("citation") or "?"
            lines.append(
                f"  - depends on {u.get('depends_on')} [{cite}] "
                f"({u.get('component') or 'component n/a'}): "
                f"{u.get('detail') or u.get('observation')}"
            )
    # Any already-known causal links (failure -> cause -> rule) from the graph.
    causal = [
        r
        for r in (evidence.get("causal_chain") or [])
        if r.get("relation_type")
        in (RelationType.MAY_BE_CAUSED_BY.value, RelationType.VIOLATES.value)
    ]
    if causal:
        lines.append("\nKnown causal links in the graph:")
        for r in causal:
            rel = str(r.get("relation_type", "")).lower().replace("_", " ")
            lines.append(f"  - {r.get('source_id')} {rel} {r.get('target_id')}")
    maint = evidence.get("maintenance_history") or []
    if maint:
        lines.append("\nMaintenance history:")
        for m in maint:
            lines.append(
                f"  - [{m.get('citation')}] ({m.get('status') or 'n/a'}) {m.get('detail')}"
            )
    if not failures:
        lines.append("\n(No observed failures are linked to this asset.)")
    return "\n".join(lines)


_JSON_SHAPE = (
    '\n\nRespond with ONLY a JSON object (no prose, no markdown fences) of exactly '
    'this shape:\n'
    '{"hypotheses": [{"cause": "the candidate root cause", "claims": [{"text": "one '
    'statement the selected spans state", "evidence": ["span ID(s)"]}], "confidence": 0.0-1.0}]}'
)


def _known_citations(evidence: dict[str, Any]) -> set[str]:
    known = set()
    for group in ("observed_failures", "maintenance_history", "upstream_failures"):
        for item in evidence.get(group) or []:
            for key in ("citation", "depends_on"):
                if item.get(key): known.add(str(item[key]))
    for row in evidence.get("causal_chain") or []:
        for key in ("source_id", "target_id"):
            if row.get(key): known.add(str(row[key]))
    known |= {_source_of(c) for c in evidence.get("passages") or {}}
    return known


def _calibrate_confidence(
    report: dict[str, Any], evidence: dict[str, Any]
) -> dict[str, Any]:
    """Cap each hypothesis's confidence by how much the EVIDENCE actually supports
    it — so confidence tracks grounding, not the model's eagerness.

    Domain-neutral factors (no dataset-specific cues):
      * grounded    — the hypothesis cites an evidence id that really exists for
                       this asset. Ungrounded claims are capped low.
      * resolving   — a resolving upstream-dependency cause exists and is used.
      * corroborated— multiple observed failures / multiple distinct sources.
      * contradicted— open contradictions lower the ceiling.
    A hypothesis can only approach high confidence when it is grounded AND a
    resolving cause is present; thin evidence stays low. These scores are heuristics, not probabilities.
    """
    known = _known_citations(evidence)
    upstream_ids = {str(u[k]) for u in evidence.get("upstream_failures") or []
                    for k in ("citation", "depends_on") if u.get(k)}

    n_failures = len(evidence.get("observed_failures") or [])
    has_upstream = bool(evidence.get("upstream_failures"))
    n_contra = len(report.get("contradictions") or [])

    def _matches(ev_id: str, pool: set[str]) -> bool:
        e = ev_id.strip()
        return bool(e) and e in pool

    for h in report.get("hypotheses") or []:
        ev_ids = [str(e) for e in (h.get("evidence") or [])]
        grounded = bool(ev_ids) and all(_matches(e, known) for e in ev_ids)
        rejected = [e for e in ev_ids if not _matches(e, known)]
        if rejected:
            h["evidence"] = [e for e in ev_ids if _matches(e, known)]
            report.setdefault("unresolved", []).append("Rejected unsupported citation(s): " + ", ".join(rejected))
        uses_upstream = has_upstream and (
            any(_matches(e, upstream_ids) for e in ev_ids)
        )

        cap = 0.45
        if grounded:
            cap += 0.25
        if uses_upstream:
            cap += 0.20  # a resolving cause was found one hop away
        if n_failures >= 2:
            cap += 0.05  # corroborated by multiple observations
        cap -= 0.08 * min(n_contra, 3)
        if not grounded:
            cap = min(cap, 0.40)  # ungrounded claim can't be confident
        cap = max(0.10, min(0.98, cap))  # never assert absolute certainty

        try:
            model_conf = float(h.get("confidence", 0.5))
        except (TypeError, ValueError):
            model_conf = 0.5
        h["confidence"] = round(min(model_conf, cap), 2)

    return report


def _manual(evidence: dict[str, Any], error_type: str | None) -> dict[str, Any]:
    failures = evidence.get("observed_failures") or []
    return {
        "generation_mode": "manual_evidence", "error_type": error_type,
        "summary": (
            "A checked analysis could not be produced this run; the observed "
            "failures are listed below for manual review."
        ),
        "hypotheses": [],
        "contradictions": [],
        "unresolved": [
            f"[{f.get('citation')}] {f.get('detail') or f.get('observation')}"
            for f in failures
        ],
    }


async def _default_reason(question: str, evidence: dict[str, Any]) -> dict[str, Any]:
    """One draft: hypotheses made of claims that select evidence-span IDs. The server copies each span's literal quote."""
    from app.services.evidence import evidence_spans
    # An empty question is NOT an assertion that the asset failed; it simply asks
    # to diagnose whatever failures are linked (this node only runs when failure
    # evidence exists — otherwise RCA says so and skips the LLM).
    q = question.strip() or "Infer the most likely root cause of each observed failure."
    spans = evidence_spans(_passages(evidence))
    if not spans:
        return _manual(evidence, "NoEvidenceSpans")
    listing = json.dumps([{"id": id, "source": s["citation"], "text": s["quote"]} for id, s in spans.items()], ensure_ascii=False)
    human = f"{_format_evidence(evidence)}\n\nEvidence spans (claims cite only these IDs):\n{listing}\n\nTask: {q}{_JSON_SHAPE}"
    schema = RCAReport.model_json_schema()
    schema["$defs"]["RCAClaim"]["properties"]["evidence"]["items"]["enum"] = sorted(spans)
    try:
        model = resilient(get_answer_model())
        raw = await model.ainvoke(
            [SystemMessage(content=_SYSTEM), HumanMessage(content=human)],
            **structured_output_kwargs("RCAReport", schema),
        )
        if completion_exhausted(raw):
            raise ValueError("Truncated workflow output")
        data = RCAReport.model_validate_json(_text_of(raw))
        hypotheses = [{"cause": h.cause, "confidence": h.confidence, "claims": [
            {"text": c.text, "evidence": list(dict.fromkeys(c.evidence)),
             "support": [{"citation": spans[id]["citation"], "quote": spans[id]["quote"]} for id in dict.fromkeys(c.evidence)]}
            for c in h.claims]} for h in data.hypotheses]
    except Exception as exc:  # An unknown span ID is a KeyError: the draft is not shown.
        return _manual(evidence, type(exc).__name__)
    return {"generation_mode": "llm", "hypotheses": hypotheses, "contradictions": [], "unresolved": []}


async def _check_hypotheses(report: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    """D-14: every claim runs the chat deterministic gate and isolated model support check. A claim that fails, or
    that joins an asset record and a manual in one statement, stays visible labelled "inference"."""
    from . import chat
    claims = [c for h in report.get("hypotheses") or [] for c in h.get("claims") or []]
    if not claims:
        return report
    passages = _passages(evidence)
    mixed = {n for n, c in enumerate(claims) if len({s["citation"].startswith("PDF:") for s in c["support"]}) > 1}
    checked = [n for n in range(len(claims)) if n not in mixed]
    try:
        issues = await chat._check_claim_support([{"text": claims[n]["text"], "support": claims[n]["support"]} for n in checked], passages)
    except Exception as exc:  # Unchecked text is never shown; a RunWaiting (BaseException) still suspends the run.
        return _manual(evidence, type(exc).__name__)
    errors = {checked[i["claim"]]: i["error"] for i in issues}
    errors |= dict.fromkeys(mixed, "Joins an asset record and a manual in one statement; the link between them is inference")
    for n, claim in enumerate(claims):
        claim["status"] = "inference" if n in errors else "supported"
        if n in errors:
            claim["reason"] = errors[n]
    for h in report["hypotheses"]:
        h["evidence"] = sorted({_source_of(s["citation"]) for c in h["claims"] if c["status"] == "supported" for s in c["support"]})
    supported = sum(c["status"] == "supported" for c in claims)
    report["sources"] = {s["citation"]: passages[s["citation"]] for c in claims for s in c["support"]}
    report["summary"] = (f"{len(report['hypotheses'])} hypothesis(es) for review, not a diagnosis. {supported} of {len(claims)} "
                         "claims passed the source checks; the rest are labelled inference.")
    return report


# --- graph state -----------------------------------------------------------
class RCAState(TypedDict, total=False):
    conn: Any  # Direct callers and tests only; checkpointed runs never store a connection (base.pooled).
    question: str
    asset_hint: str | None
    unified_id: str | None
    resolution: dict[str, Any]
    facts: dict[str, Any] | None
    chain: list[dict[str, Any]]
    neighborhood: list[dict[str, Any]]
    upstream: list[dict[str, Any]]
    has_failure_evidence: bool
    passages: dict[str, str]
    report: dict[str, Any] | None
    stages: Annotated[list[str], operator.add]
    result: dict[str, Any] | None


def build_rca_graph(reasoner: Reasoner = _default_reason, checkpointer=None) -> Any:
    async def resolve_asset(state: RCAState) -> dict[str, Any]:
        conn = state["conn"]
        mention = (state.get("asset_hint") or state.get("question") or "").strip()
        emit("resolve", f"Resolving asset '{mention}'")
        res = await resolve_mention(conn, mention)
        uid = res.asset.unified_id if res.asset else None
        if uid:
            emit("resolve", f"Resolved to canonical asset {uid}")
        else:
            emit("resolve", res.reason or "Asset not resolved")
        return {
            "stages": ["resolve_asset"],
            "resolution": res.model_dump(),
            "unified_id": uid,
        }

    async def gather_evidence(state: RCAState) -> dict[str, Any]:
        conn = state["conn"]
        uid = state["unified_id"]
        assert uid is not None
        chain = await _graph_store.rca(conn, asset_node(uid))
        facts = await asset_facts(conn, uid)
        neighborhood = await graph_neighborhood(conn, asset_node(uid))
        upstream = await _upstream_failures(conn, uid)
        # RCA explains an observed failure on THIS asset; upstream failures can
        # explain it but cannot stand in for it.
        has_failure = any(
            row["relation_type"] in _FAILURE_RELATIONS for row in chain
        )
        # Record fields and manual passages; no search (so no model call) without failure evidence.
        passages = await _evidence_passages(conn, uid, chain, upstream, state.get("question") or "") if has_failure else {}
        emit(
            "gather",
            f"Gathering evidence: {len(chain)} causal-chain hop(s), "
            f"{len(neighborhood)} neighbor edge(s), "
            f"{len(upstream)} upstream-dependency failure(s)",
            failure_evidence=has_failure,
        )
        return {
            "stages": ["gather_evidence"],
            "chain": chain,
            "facts": facts.model_dump() if facts else None,
            "neighborhood": neighborhood,
            "upstream": upstream,
            "has_failure_evidence": has_failure,
            "passages": passages,
        }

    async def reason(state: RCAState) -> dict[str, Any]:
        if not state.get("has_failure_evidence"):
            emit(
                "reason",
                "No failure or incident evidence linked to this asset in the index.",
            )
            report = {
                "generation_mode": "no_evidence",
                "summary": (
                    "No failure, incident, or violation evidence is linked to this "
                    "asset in the current index, so a root cause cannot be "
                    "determined from available evidence."
                ),
                "hypotheses": [],
                "contradictions": [],
                "unresolved": [
                    "No operational (failure/work-order) evidence found for this asset."
                ] + [
                    f"Depended-on asset {u['depends_on']} has a recorded failure "
                    f"[{u.get('citation') or '?'}]; run RCA on that asset to review it."
                    for u in state.get("upstream") or []
                ],
            }
            return {"stages": ["reason"], "report": report}
        emit("reason", "Scoring root-cause hypotheses against evidence")
        facts = state.get("facts") or {}
        failures: list[dict[str, Any]] = []
        maintenance: list[dict[str, Any]] = []
        for row in state.get("chain") or []:
            rel = row.get("relation_type")
            meta = row.get("metadata") or {}
            if rel == RelationType.HAS_FAILURE.value:
                failures.append(
                    {
                        "observation": meta.get("observation", ""),
                        "component": meta.get("component", ""),
                        "detail": meta.get("detail") or meta.get("observation", ""),
                        "citation": meta.get("citation", ""),
                    }
                )
            elif rel == RelationType.HAS_WORK_ORDER.value:
                maintenance.append(
                    {
                        "detail": meta.get("detail", ""),
                        "status": meta.get("status", ""),
                        "citation": meta.get("citation", ""),
                    }
                )
        evidence = {
            "asset": facts.get("asset_name") or state.get("unified_id"),
            "identifiers": facts.get("identifiers"),
            "observed_failures": failures,
            "maintenance_history": maintenance,
            # Failures on upstream assets this asset depends on (multi-hop cause).
            "upstream_failures": state.get("upstream") or [],
            # Full walk kept for any seeded/extracted failure->cause->rule links
            # (rendered when present) and for downstream/structural consumers.
            "causal_chain": state.get("chain") or [],
            "passages": state.get("passages") or {},
        }
        report = await reasoner(state.get("question", ""), evidence)
        report = await _check_hypotheses(report, evidence)
        # Bound heuristic scores by available evidence; they are not calibrated probabilities.
        report = _calibrate_confidence(report, evidence)
        emit(
            "reason",
            f"Produced {len(report.get('hypotheses', []))} hypothesis(es)",
        )
        return {"stages": ["reason"], "report": report}

    async def assemble(state: RCAState) -> dict[str, Any]:
        uid = state.get("unified_id")
        if uid is None:
            resolution = state.get("resolution") or {}
            candidates = [f"{m.get('asset_name') or m['unified_id']} ({m['unified_id']})" for m in resolution.get("matches") or []]
            ask = (" Which asset did you mean? Candidates: " + "; ".join(candidates[:5]) if candidates
                   else " Check the tag, serial number or name and try again.")
            result = {
                "resolved": False,
                "asset": None,
                "resolution": resolution,
                "report": None,
                "evidence_from": "index",
                "message": (resolution.get("reason") or "Could not resolve the asset from available evidence.") + ask,
            }
        else:
            result = {
                "resolved": True,
                "asset": {"unified_id": uid, "facts": state.get("facts")},
                "report": state.get("report"),
                "causal_chain": state.get("chain"),
                "evidence_from": "index",
            }
        emit("complete", "Root-cause analysis complete", result=result)
        return {"stages": ["assemble"], "result": result}

    def route_after_resolve(state: RCAState) -> str:
        return "gather_evidence" if state.get("unified_id") else "assemble"

    g = StateGraph(RCAState)
    for name, node in [("resolve_asset", pooled(resolve_asset)), ("gather_evidence", pooled(gather_evidence)), ("reason", reason), ("assemble", assemble)]:
        g.add_node(name, staged_node("rca", name, node))

    g.add_edge(START, "resolve_asset")
    g.add_conditional_edges(
        "resolve_asset", route_after_resolve, ["gather_evidence", "assemble"]
    )
    g.add_edge("gather_evidence", "reason")
    g.add_edge("reason", "assemble")
    g.add_edge("assemble", END)
    return g.compile(checkpointer=checkpointer)


_compiled = {}


def get_rca_graph(checkpointer=None) -> Any:
    if checkpointer not in _compiled:
        _compiled[checkpointer] = build_rca_graph(checkpointer=checkpointer)
    return _compiled[checkpointer]


async def rca_events(question: str, asset_hint: str | None = None, *, run_id: str | None = None, checkpointer=None) -> AsyncIterator[dict]:
    """RCA events. With a checkpointer the graph is the run's thread: a restart continues it and skips finished nodes."""
    from . import chat  # chat imports this module
    from app.services.persistence import graph_is_current, GRAPH_PENDING_MESSAGE
    config = {'configurable': {'thread_id': run_id}} if checkpointer else {}
    resuming = checkpointer is not None and await checkpointer.aget_tuple(config) is not None
    if not resuming:  # A checkpoint exists only after the guard passed.
        guarded = await chat.workflow_guard('rca', question, asset=asset_hint)
        if guarded:
            yield {"step": "complete", "message": guarded["message"], "result": {**guarded, "report": None}}
            return
    pool = get_pool()
    async with AsyncExitStack() as held:
        conn = await held.enter_async_context(pool.acquire())
        await held.enter_async_context(conn.transaction(isolation="repeatable_read"))
        if not await graph_is_current(conn):
            yield {"step": "complete", "result": {"resolved": False, "message": GRAPH_PENDING_MESSAGE, "report": None}}
            return
        state: RCAState = {"question": question, "asset_hint": asset_hint, "stages": [], **({} if checkpointer else {"conn": conn})}
        if not resuming:
            yield {"step": "start", "message": "Starting root-cause analysis"}
        metadata = {'atlas_run_id': budget_run_id(), 'atlas_run_kind': 'rca', 'corpus_fingerprint': await corpus_fingerprint(conn),
                    'prompt_versions': {'rca': rubrics.PROMPT_VERSIONS['rca']}, 'answer_chain': [f"{m} ({p})" for p, m in chat_chain(get_settings(), 'answer')]}
        if checkpointer:
            await held.aclose()  # Checkpointed nodes acquire their own connections.
        final: dict[str, Any] | None = None
        graph = get_rca_graph(checkpointer) if checkpointer else get_rca_graph()
        async for chunk in graph.astream(None if resuming else state, config={**config, 'run_name': 'Atlas RCA', 'metadata': metadata},
                                         stream_mode="custom", **({'durability': 'sync'} if checkpointer else {})):
            if chunk.get("step") == "complete":
                final = chunk.get("result")
                if uses_fake_models(get_settings()):
                    final['test_model'] = True
            yield chunk
        if checkpointer:
            final = final or (await graph.aget_state(config)).values.get('result')
            async with pool.acquire() as conn:
                await save_workflow_run(conn, "rca", question, final, asset=asset_hint)
        else:
            await save_workflow_run(conn, "rca", question, final, asset=asset_hint)


@budgeted_workflow(encode=sse)
async def run_rca_events(
    question: str, asset_hint: str | None = None
) -> AsyncIterator[str]:
    """Run RCA, streaming per-stage status (SSE)."""
    async with aclosing(rca_events(question, asset_hint)) as events:
        async for event in events:
            yield sse(event)


async def run_rca(row, emit_event) -> str:
    """The durable `rca` run handler."""
    from app.services.checkpoints import get_checkpointer
    request = json.loads(row['request'])
    saver = await get_checkpointer()
    status = await run_durable(row, emit_event, rca_events(request.get('question', ''), request.get('asset'), run_id=row['id'], checkpointer=saver))
    await saver.adelete_thread(row['id'])  # A finished run needs no checkpoint; its events and result remain.
    return status
