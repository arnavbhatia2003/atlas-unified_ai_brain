"""Part 3: read-only look at the stored parse JSON shape for the coop document (keys, page-2 text-item boxes). No model call."""
import asyncio, json, sys
from pathlib import Path
from urllib.parse import urlparse
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings  # noqa: E402
import asyncpg  # noqa: E402
s = get_settings()
url = urlparse(s.database_url)
if not (url.hostname in ("127.0.0.1", "localhost") and url.port == 5433):
    raise SystemExit("DATABASE_URL is not the loopback app database; refusing")
async def main():
    conn = await asyncpg.connect(s.database_url, timeout=10)
    try:
        parsed = json.loads(await conn.fetchval("select parsed - 'raw' from document_parses where id=133"))
        raw_keys = await conn.fetchval("select array(select jsonb_object_keys(parsed->'raw')) from document_parses where id=133")
        docs = json.loads(await conn.fetchval("select parsed->'raw'->'docling_documents' from document_parses where id=133"))
        extra = {k: json.loads(v) if isinstance(v, str) else v for k, v in (await conn.fetchrow("select parsed->'raw'->'ocr_pages' a, parsed->'raw'->'text_quality_pages' b, parsed->'raw'->'parse_warnings' c, parsed->'raw'->'remote_parser' d from document_parses where id=133")).items()}
    finally:
        await conn.close()
    print(json.dumps(extra)[:1500])
    doc = docs[0] if isinstance(docs, list) else docs
    doc = doc.get("document", doc) if isinstance(doc, dict) else doc
    print(type(docs).__name__, list(doc)[:30] if isinstance(doc, dict) else None)
    for t in (doc.get("texts") or [])[:400]:
        for p in t.get("prov", []):
            if p.get("page_no") == 2:
                b = p["bbox"]
                print(repr(t.get("text"))[:40], round(b["r"] - b["l"]), round(abs(b["t"] - b["b"])))
    print(json.dumps(doc.get("pages", {}).get("2"), default=str)[:400])
    def shape(v, d=0):
        if isinstance(v, dict):
            return {k: shape(x, d + 1) for k, x in list(v.items())[:25]} if d < 3 else "dict"
        if isinstance(v, list):
            return [len(v), shape(v[0], d + 1) if v else None]
        return type(v).__name__
    print(json.dumps({"raw_keys": raw_keys, "shape": shape(parsed)}, indent=1)[:6000])
asyncio.run(main())
