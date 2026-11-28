"""WP-11, second benchmark: recall and latency of the HNSW path itself.

    python bench_recall.py <rows>        # reuses the database bench_hnsw.py filled (atlas_wp11_<rows>)
    python bench_recall.py app           # the application database, read only

bench_hnsw.py fetched without a per-call plan, so most of its unscoped "index" rows ran the cached generic plan (an
exact halfvec scan). Here every query sets plan_cache_mode=force_custom_plan, as retrieval._knn does, and the plan is
checked with EXPLAIN. Queries are stored passages plus noise. Prints no URL.
"""
import asyncio, json, os, statistics, sys, time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
K, LIMIT = 12, 36
QUERY = """
    select c.document_id,c.chunk_index from document_chunks c join document_parses d on d.id=c.document_id
    where ($2::bigint[] is null or c.document_id=any($2)) and c.embedding is not null and c.embedding_model=$3
    order by c.embedding::halfvec(2048) <=> $1::vector::halfvec(2048) limit $4
"""
EXACT = QUERY.replace("c.embedding::halfvec(2048) <=> $1::vector::halfvec(2048)", "c.embedding <=> $1::vector")


async def main(target):
    import asyncpg
    if target == "app":
        from dotenv import dotenv_values
        url = dotenv_values(ROOT / "backend/.env")["DATABASE_URL"]
    else:
        base = urlsplit(os.environ["ATLAS_TEST_DATABASE_URL"])
        assert base.hostname in ("127.0.0.1", "localhost") and base.port == 5434
        url = urlunsplit(base._replace(path=f"/atlas_wp11_{target}"))
    conn = await asyncpg.connect(url, command_timeout=600)
    try:
        model = await conn.fetchval("select embedding_model from document_chunks where embedding is not null group by 1 order by count(*) desc limit 1")
        rows = await conn.fetchval("select count(*) from document_chunks where embedding is not null and embedding_model=$1", model)
        rng = np.random.default_rng(7)
        sample = await conn.fetch("select embedding::text e from document_chunks where embedding is not null and embedding_model=$1 and chunk_index % 7 = 3 limit 100", model)
        queries = []
        for r in sample:
            v = np.array(json.loads(r["e"]), dtype=np.float32) + rng.standard_normal(2048).astype(np.float32) * (0.3 / 2048 ** 0.5)
            queries.append("[" + ",".join(f"{x:.5f}" for x in v / np.linalg.norm(v)) + "]")
        docs = [r[0] for r in await conn.fetch("select document_id from document_chunks where embedding is not null and embedding_model=$1 group by 1 order by count(*) desc limit 8", model)]
        scopes = {"all documents": None, "one document": docs[:1], "eight documents": docs}
        async def run(sql, settings, scope):
            results, times = [], []
            for q in queries:
                async with conn.transaction(readonly=True):
                    await conn.execute("set local plan_cache_mode=force_custom_plan")
                    for s in settings:
                        await conn.execute(s)
                    t = time.perf_counter()
                    found = await conn.fetch(sql, q, scope, model, LIMIT)
                    times.append((time.perf_counter() - t) * 1000)
                results.append([tuple(r) for r in found])
            return results, times
        async def plan(settings, scope):
            async with conn.transaction(readonly=True):
                await conn.execute("set local plan_cache_mode=force_custom_plan")
                for s in settings:
                    await conn.execute(s)
                text = "\n".join(r[0] for r in await conn.fetch("explain (costs off) " + QUERY, queries[0], scope, model, LIMIT))
            return "hnsw index" if "embedding_hnsw" in text else "exact (no vector index)"
        p = lambda times: {"p50_ms": round(statistics.median(times), 2), "p95_ms": round(statistics.quantiles(times, n=20)[18], 2)}
        report = {"target": target, "embedded_passages": rows, "queries": len(queries), "k": K, "limit": LIMIT,
                  "pgvector": await conn.fetchval("select extversion from pg_extension where extname='vector'"),
                  "per_call_plan": True, "scopes": {}}
        for label, scope in scopes.items():
            await run(QUERY, [], scope)  # Warm the cache.
            truth, exact_times = await run(EXACT, ["set local enable_indexscan=off", "set local enable_bitmapscan=off"], scope)
            cell = {"exact": p(exact_times), "variants": {}}
            for ef in (40, 100, 200):
                settings = [f"set local hnsw.ef_search={ef}"]
                results, times = await run(QUERY, settings, scope)
                recall = statistics.mean(len(set(a[:K]) & set(b[:K])) / max(1, len(b[:K])) for a, b in zip(results, truth))
                cell["variants"][f"ef_search {ef}"] = {"recall_at_12": round(recall, 4), "worst_query_recall": round(min(len(set(a[:K]) & set(b[:K])) / max(1, len(b[:K])) for a, b in zip(results, truth)), 3),
                                                       "rows_short_of_exact": sum(len(a) < len(b) for a, b in zip(results, truth)), **p(times), "plan": await plan(settings, scope)}
            report["scopes"][label] = cell
        with (HERE / f"recall-{target}.json").open("x", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
        print(json.dumps(report, indent=1))
    finally:
        await conn.close()


asyncio.run(main(sys.argv[1]))
