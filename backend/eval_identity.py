"""Asset identity evaluation on a labelled pair set (WP-17, T28). Offline by default.

Each system's records go through schema discovery, normalisation and one corpus resolution, as in a sync.
A pair is merged when both records end in one auto-merged cluster; review when they share a suggested or review
cluster or a review item; otherwise separate. A false merge is a different-asset pair that merged; a missed
match is a same-asset pair that did not.

  python eval_identity.py [--similarity none|lexical|live] [--out report.json]

lexical is an offline token-cosine proxy for the embedding signal, not the production model. live embeds each
record's semantic text with the configured NVIDIA embedding model (one call per 50 records) inside a capped budget.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path

from app.engine.resolution import MergeDecision, resolve
from app.engine.schema_discovery import discover_schema
from app.services.pipeline import normalize_records

LABELS = Path(__file__).parent / "tests/fixtures/identity/labelled_pairs.json"


def _lexical(a, b) -> float:
    ta, tb = (Counter(re.findall(r"[a-z0-9]+", r.semantic_text.lower())) for r in (a, b))
    dot = sum(ta[t] * tb[t] for t in ta)
    norm = math.sqrt(sum(v * v for v in ta.values())) * math.sqrt(sum(v * v for v in tb.values()))
    return dot / norm if norm else 0.0


def _live_similarity(records, max_calls):
    import asyncio
    from uuid import uuid4
    from app import db
    from app.services.chat_budget import chat_budget
    from app.services.embeddings import build_similarity, get_embedding_client
    texts = [r.semantic_text for r in records if r.semantic_text.strip()]
    ids = [r.record_id for r in records if r.semantic_text.strip()]

    async def embed():
        await db.init_pool()
        try:  # Every attempt is counted in the durable ledger under this capped budget.
            with chat_budget(f"eval-identity-{uuid4().hex[:8]}", lambda *a, **k: None, max_calls=max_calls, max_tokens=math.inf, timeout=600):
                return await asyncio.to_thread(get_embedding_client().embed, texts)
        finally:
            await db.close_pool()
    vectors = asyncio.run(embed())
    if vectors is None:
        raise RuntimeError("Embedding service unavailable; no live result")
    return build_similarity(dict(zip(ids, vectors))), math.ceil(len(texts) / 50)


def evaluate(similarity: str = "none", labels: Path = LABELS, max_calls: int = 10) -> dict:
    data = json.loads(labels.read_text(encoding="utf-8"))
    records = [r for system, raws in data["systems"].items() if raws for r in normalize_records(system, raws, discover_schema(raws))]
    calls = 0
    if similarity == "lexical":
        fn = _lexical
    elif similarity == "live":
        fn, calls = _live_similarity(records, max_calls)
    else:
        fn = None
    result = resolve(records, similarity=fn)
    reviewed = {frozenset(i.records) for i in result.review_items if len(i.records) == 2}
    rows, counts = [], Counter()
    for p in data["pairs"]:
        ca, cb = result.cluster_of(p["a"]), result.cluster_of(p["b"])
        together = ca is not None and ca is cb
        outcome = ("merged" if together and ca.decision == MergeDecision.AUTO_MERGED else
                   "review" if together or frozenset((p["a"], p["b"])) in reviewed else "separate")
        error = ("false_merge" if outcome == "merged" and not p["same"] else
                 "missed_match" if outcome != "merged" and p["same"] else None)
        counts[error or "correct"] += 1
        rows.append({**p, "outcome": outcome, "error": error, "together": together,
                     "confidence": ca.confidence if together else None})
    same = sum(p["same"] for p in data["pairs"])
    by_category = {}
    for r in rows:
        c = by_category.setdefault(r["category"], Counter())
        c[r["outcome"]] += 1
        c["errors"] += r["error"] is not None
    return {"similarity": similarity, "embedding_calls": calls, "pairs": len(rows), "same_pairs": same,
            "different_pairs": len(rows) - same, "false_merges": counts["false_merge"],
            "missed_matches": counts["missed_match"],
            "missed_matches_in_review": sum(r["error"] == "missed_match" and r["outcome"] == "review" for r in rows),
            # A suggested or review cluster is still published as one asset flagged needs_review until a person decides.
            "different_pairs_held_in_one_review_cluster": sum(r["together"] and r["outcome"] == "review" and not r["same"] for r in rows),
            "largest_review_cluster": max([len(c.members) for c in result.clusters if c.decision in
                                           (MergeDecision.SUGGESTED, MergeDecision.REVIEW)] or [0]),
            "records": len(records),
            "false_merge_rate": round(counts["false_merge"] / max(1, len(rows) - same), 4),
            "missed_match_rate": round(counts["missed_match"] / max(1, same), 4),
            "by_category": {k: dict(v) for k, v in by_category.items()}, "rows": rows}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--similarity", choices=["none", "lexical", "live"], default="none")
    parser.add_argument("--max-calls", type=int, default=10)
    parser.add_argument("--out")
    args = parser.parse_args()
    report = evaluate(args.similarity, max_calls=args.max_calls)
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
