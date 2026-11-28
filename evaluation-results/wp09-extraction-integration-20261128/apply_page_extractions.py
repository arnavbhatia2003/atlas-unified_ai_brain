"""Apply only the additive WP-09 page_extractions DDL from app/db/schema.sql to the app database, as the app login.
manage.py upgrade re-runs the whole schema and fails on tables owned by supabase_admin (InsufficientPrivilegeError,
rolled back); this new table needs no change to existing objects. Run after the pg_dump backup."""
import asyncio
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import asyncpg  # noqa: E402
from app.config import get_settings  # noqa: E402

sql = (Path(__file__).resolve().parents[2] / "backend/app/db/schema.sql").read_text(encoding="utf-8")
ddl = re.search(r"create table if not exists page_extractions \(.*?\n\);", sql, re.S).group(0)


async def main():
    conn = await asyncpg.connect(get_settings().database_url)
    try:
        async with conn.transaction():
            await conn.execute(ddl)
        print("page_extractions present:", await conn.fetchval("select to_regclass('public.page_extractions') is not null"))
    finally:
        await conn.close()

asyncio.run(main())
