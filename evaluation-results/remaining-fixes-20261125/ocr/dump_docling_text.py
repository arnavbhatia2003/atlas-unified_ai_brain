"""Part 3 baseline: dump the stored Docling OCR text (document_chunks) for the coop sample-form pages 2-3.
Read-only. Confirms DATABASE_URL is the loopback app DB (never printed). No model call.
Usage: dump_docling_text.py <sha256> <out.json>"""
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
sha, out = sys.argv[1], Path(sys.argv[2])
async def main():
    conn = await asyncpg.connect(s.database_url, timeout=10)
    try:
        row = await conn.fetchrow("select id, filename, parser, page_count, parsed->'warnings' as warnings from document_parses where sha256=$1", sha)
        if not row:
            raise SystemExit("document not found")
        chunks = await conn.fetch("select chunk_index, page, section, text from document_chunks where document_id=$1 and page in (2,3) order by chunk_index", row["id"])
    finally:
        await conn.close()
    report = {"document_id": row["id"], "filename": row["filename"], "parser": row["parser"], "page_count": row["page_count"],
              "warnings": json.loads(row["warnings"]) if row["warnings"] else None,
              "pages": {str(p): "\n".join(c["text"] for c in chunks if c["page"] == p) for p in (2, 3)},
              "chunks": [dict(c) for c in chunks]}
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"document_id": row["id"], "chunks": len(chunks), "chars": {k: len(v) for k, v in report["pages"].items()}}))
asyncio.run(main())
