"""WP-11: HNSW halfvec index against exact search on synthetic passages, in an isolated database on the test server.

    python bench_hnsw.py <rows>          # 5000 or 50000

Uses the application schema and the production passage query (halfvec cast, document scope, model filter, limit k*3).
Vectors are synthetic: 64 cluster centres plus noise, unit length, 2,048 dimensions. No model, network or application
database. Prints no URL.
"""
import asyncio, json, os, statistics, sys, time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DIM, PER_DOC, K, QUERIES = 2048, 100, 12, 100
QUERY = """
    select d.id,c.chunk_index,1-(c.embedding::halfvec(2048) <=> $1::vector::halfvec(2048)) as rank
    from document_chunks c join document_parses d on d.id=c.document_id
    where ($2::bigint[] is null or c.document_id=any($2)) and c.embedding is not null and c.embedding_model=$3
    order by c.embedding::halfvec(2048) <=> $1::vector::halfvec(2048) limit $4
"""
EXACT = QUERY.replace("c.embedding::halfvec(2048) <=> $1::vector::halfvec(2048)", "c.embedding <=> $1::vector")


def literal(v):
    return "[" + ",".join(f"{x:.5f}" for x in v) + "]"


async def main(rows):
    import asyncpg
    base = urlsplit(os.environ["ATLAS_TEST_DATABASE_URL"])
    assert base.hostname in ("127.0.0.1", "localhost") and base.port == 5434
    name = f"atlas_wp11_{rows}"
    admin = await asyncpg.connect(os.environ["ATLAS_TEST_DATABASE_URL"])
    try:
        if not await admin.fetchval("select 1 from pg_database where datname=$1", name):
            await admin.execute(f"create database {name}")
    finally:
        await admin.close()
    conn = await asyncpg.connect(urlunsplit(base._replace(path="/" + name)), command_timeout=3600)
    rng = np.random.default_rng(11)
    centres = rng.standard_normal((64, DIM)).astype(np.float32)
    centres /= np.linalg.norm(centres, axis=1, keepdims=True)
    def points(n, spread):
        v = centres[rng.integers(0, 64, n)] + rng.standard_normal((n, DIM)).astype(np.float32) * (spread / DIM ** 0.5)
        return v / np.linalg.norm(v, axis=1, keepdims=True)
    try:
        if not await conn.fetchval("select to_regclass('document_parses') is not null"):
            await conn.execute((ROOT / "backend/app/db/schema.sql").read_text(encoding="utf-8"))
        await conn.execute("drop index if exists document_chunks_embedding_hnsw")
        if await conn.fetchval("select count(*) from document_chunks") != rows:
            await conn.execute("truncate document_parses cascade")
            docs = rows // PER_DOC
            ids = [r["id"] for r in await conn.fetch(
                """insert into document_parses(system,filename,sha256,parsed,status) select 'bench','bench-'||g, md5(g::text)||md5(g::text), '{}'::jsonb,'processed'
                   from generate_series(1,$1) g returning id""", docs)]
            for start in range(0, rows, 500):
                batch = points(500, 0.6)
                await conn.executemany("insert into document_chunks(document_id,chunk_index,page,text,embedding,embedding_model) values($1,$2,1,'synthetic',$3::vector,'bench')",
                                       [(ids[(start + i) // PER_DOC], (start + i) % PER_DOC, literal(v)) for i, v in enumerate(batch)])
        ids = [r["id"] for r in await conn.fetch("select id from document_parses order by id")]
        queries = [literal(v) for v in points(QUERIES, 0.75)]
        scopes = {"all documents": None, "one document": "one", "eight documents": "eight"}
        def scope(kind, i):
            return None if kind is None else [ids[(i * 7) % len(ids)]] if kind == "one" else [ids[(i * 7 + j * 13) % len(ids)] for j in range(8)]
        async def run(sql, settings):
            out = {}
            for label, kind in scopes.items():
                results, times = [], []
                for i, q in enumerate(queries):
                    async with conn.transaction():
                        for s in settings:
                            await conn.execute(s)
                        t = time.perf_counter()
                        found = await conn.fetch(sql, q, scope(kind, i), "bench", K * 3)
                        times.append((time.perf_counter() - t) * 1000)
                    results.append([(r["id"], r["chunk_index"]) for r in found])
                out[label] = (results, times)
            return out
        exact = await run(EXACT, ["set local enable_indexscan=off", "set local enable_bitmapscan=off"])
        await conn.execute("set maintenance_work_mem='512MB'")
        t = time.perf_counter()
        await conn.execute("create index document_chunks_embedding_hnsw on document_chunks using hnsw ((embedding::halfvec(2048)) halfvec_cosine_ops)")
        build = round(time.perf_counter() - t, 1)
        await conn.execute("analyze document_chunks")
        size = await conn.fetchval("select pg_size_pretty(pg_relation_size('document_chunks_embedding_hnsw'))")
        report = {"rows": rows, "documents": len(ids), "queries": QUERIES, "k": K, "limit": K * 3, "index_build_seconds": build, "index_size": size,
                  "pgvector": await conn.fetchval("select extversion from pg_extension where extname='vector'"), "variants": {}}
        variants = {"default (ef_search 40)": [], "iterative strict_order": ["set local hnsw.iterative_scan='strict_order'"],
                    "ef_search 100": ["set local hnsw.ef_search=100"],
                    "ef_search 100 + iterative strict_order": ["set local hnsw.ef_search=100", "set local hnsw.iterative_scan='strict_order'"]}
        def p95(times):
            return round(statistics.quantiles(times, n=20)[18], 2)
        for name_, settings in variants.items():
            got = await run(QUERY, settings)
            row = {}
            for label in scopes:
                truth, exact_times = exact[label]
                results, times = got[label]
                recall = statistics.mean(len(set(a[:K]) & set(b[:K])) / max(1, len(b[:K])) for a, b in zip(results, truth))
                short = sum(len(a) < len(b) for a, b in zip(results, truth))
                row[label] = {"recall_at_12": round(recall, 4), "queries_returning_fewer_rows_than_exact": short, "p50_ms": round(statistics.median(times), 2),
                              "p95_ms": p95(times), "exact_p50_ms": round(statistics.median(exact_times), 2), "exact_p95_ms": p95(exact_times)}
            plan = await conn.fetchval("explain (format json) " + QUERY, queries[0], None, "bench", K * 3)
            row["plan_uses_hnsw_unscoped"] = "document_chunks_embedding_hnsw" in plan
            report["variants"][name_] = row
        with (HERE / f"bench-{rows}.json").open("x", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
        print(json.dumps(report, indent=1))
    finally:
        await conn.close()


asyncio.run(main(int(sys.argv[1])))
