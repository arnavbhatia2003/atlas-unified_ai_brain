"""WP-11 final measurement through retrieval._knn (per-call plan, ef_search 100), the code path the app runs.
    python verify_knn.py 5000|50000|app
Same queries as bench_recall.py (stored passages plus noise, seed 7). The plan is read with EXPLAIN under the same
settings. Recall is by passage ID and, because real passages can share an identical vector, also by distance: a result
counts when its exact distance is no larger than the twelfth exact neighbour's. Prints no URL; app is read only.
"""
import asyncio, json, os, statistics, sys, time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import numpy as np
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.workflows.retrieval import _knn  # noqa: E402
K, LIMIT = 12, 36
# The production passage query (document_search), with the exact distance added for tie-aware recall.
QUERY = """
    select c.document_id,c.chunk_index,c.embedding <=> $1::vector as exact_distance
    from document_chunks c join document_parses d on d.id=c.document_id
    where ($2::bigint[] is null or c.document_id=any($2)) and c.embedding is not null and c.embedding_model=$3
    order by c.embedding::halfvec(2048) <=> $1::vector::halfvec(2048) limit $4
"""
EXACT = QUERY.replace("c.embedding::halfvec(2048) <=> $1::vector::halfvec(2048)", "c.embedding <=> $1::vector")
async def main(target):
    import asyncpg
    if target == "app":
        from app.config import get_settings
        url = get_settings().database_url
    else:
        base = urlsplit(os.environ["ATLAS_TEST_DATABASE_URL"])
        assert base.hostname in ("127.0.0.1", "localhost") and base.port == 5434
        url = urlunsplit(base._replace(path=f"/atlas_wp11_{target}"))
    conn = await asyncpg.connect(url, command_timeout=600)
    try:
        model = await conn.fetchval("select embedding_model from document_chunks where embedding is not null group by 1 order by count(*) desc limit 1")
        rng = np.random.default_rng(7)
        sample = await conn.fetch("select embedding::text e from document_chunks where embedding is not null and embedding_model=$1 and chunk_index % 7 = 3 limit 100", model)
        queries = []
        for r in sample:
            v = np.array(json.loads(r["e"]), dtype=np.float32) + rng.standard_normal(2048).astype(np.float32) * (0.3 / 2048 ** 0.5)
            queries.append("[" + ",".join(f"{x:.5f}" for x in v / np.linalg.norm(v)) + "]")
        docs = [r[0] for r in await conn.fetch("select document_id from document_chunks where embedding is not null and embedding_model=$1 group by 1 order by count(*) desc limit 8", model)]
        p = lambda t: {"p50_ms": round(statistics.median(t), 2), "p95_ms": round(statistics.quantiles(t, n=20)[18], 2)}
        report = {"target": target, "embedded_passages": await conn.fetchval("select count(*) from document_chunks where embedding is not null and embedding_model=$1", model),
                  "distinct_vectors": await conn.fetchval("select count(distinct md5(embedding::text)) from document_chunks where embedding is not null and embedding_model=$1", model),
                  "pgvector": await conn.fetchval("select extversion from pg_extension where extname='vector'"),
                  "path": "retrieval._knn (plan_cache_mode=force_custom_plan, hnsw.ef_search=100)", "queries": len(queries), "k": K, "scopes": {}}
        for label, scope in {"all documents": None, "one document": docs[:1], "eight documents": docs}.items():
            for q in queries[:10]:
                await _knn(conn, QUERY, q, scope, model, LIMIT)  # Warm the cache.
            truth, exact_t, got, knn_t = [], [], [], []
            for q in queries:
                async with conn.transaction(readonly=True):
                    await conn.execute("set local enable_indexscan=off")
                    await conn.execute("set local enable_bitmapscan=off")
                    t = time.perf_counter(); truth.append(await conn.fetch(EXACT, q, scope, model, LIMIT)); exact_t.append((time.perf_counter() - t) * 1000)
                t = time.perf_counter(); got.append(await _knn(conn, QUERY, q, scope, model, LIMIT)); knn_t.append((time.perf_counter() - t) * 1000)
            async with conn.transaction(readonly=True):
                await conn.execute("set local plan_cache_mode=force_custom_plan")
                await conn.execute("set local hnsw.ef_search=100")
                plan = "\n".join(r[0] for r in await conn.fetch("explain (costs off) " + QUERY, queries[0], scope, model, LIMIT))
            ids = [len({tuple(r[:2]) for r in a[:K]} & {tuple(r[:2]) for r in b[:K]}) / max(1, len(b[:K])) for a, b in zip(got, truth)]
            ties = [sum(r[2] <= b[min(K, len(b)) - 1][2] + 1e-6 for r in a[:K]) / max(1, len(b[:K])) for a, b in zip(got, truth)]
            report["scopes"][label] = {"plan": "hnsw index" if "embedding_hnsw" in plan else "exact (no vector index)",
                                       "recall_at_12_by_id": round(statistics.mean(ids), 4), "worst_query_by_id": round(min(ids), 3),
                                       "queries_below_0.9_by_id": sum(x < 0.9 for x in ids),
                                       "recall_at_12_by_distance": round(statistics.mean(ties), 4), "worst_query_by_distance": round(min(ties), 3),
                                       "knn": p(knn_t), "exact": p(exact_t)}
        with (HERE / f"verify-knn-{target}.json").open("x", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
        print(json.dumps(report, indent=1))
    finally:
        await conn.close()
asyncio.run(main(sys.argv[1]))
