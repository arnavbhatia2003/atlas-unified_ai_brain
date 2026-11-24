"""Grading aid: print the stored source text around a pattern on one page (read-only; no model calls).
Usage: source_check.py <document_id> <page> <regex> [...more triples]"""
import asyncio, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.config import get_settings  # noqa: E402
import asyncpg  # noqa: E402


async def main(args):
    conn = await asyncpg.connect(get_settings().database_url, timeout=10)
    try:
        for i in range(0, len(args), 3):
            doc, page, pattern = int(args[i]), int(args[i + 1]), args[i + 2]
            for row in await conn.fetch("select chunk_index, text from document_chunks where document_id=$1 and page=$2 order by 1", doc, page):
                for m in re.finditer(pattern, row["text"]):
                    print(doc, page, row["chunk_index"], repr(row["text"][max(0, m.start() - 200):m.end() + 100]))
    finally:
        await conn.close()

asyncio.run(main(sys.argv[1:]))
