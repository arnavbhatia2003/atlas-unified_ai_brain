"""List which tables/columns that manage.py check expects are missing in the app database (names only)."""
import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import asyncpg  # noqa: E402
from app.config import get_settings  # noqa: E402


async def main():
    conn = await asyncpg.connect(get_settings().database_url)
    try:
        for t in ("source_records", "document_chunks", "run_stages", "page_extractions", "document_originals", "runs", "run_items",
                  "run_events", "conversations", "conversation_turns", "chat_model_attempts"):
            print(t, await conn.fetchval("select to_regclass('public.'||$1) is not null", t),
                  await conn.fetchval("select tableowner from pg_tables where schemaname='public' and tablename=$1", t))
        print("ledger columns", [r["column_name"] for r in await conn.fetch(
            "select column_name from information_schema.columns where table_schema='public' and table_name='chat_model_attempts'")])
        print("checkpoint tables", await conn.fetchval("select to_regclass('public.checkpoints') is not null"))
    finally:
        await conn.close()

asyncio.run(main())
