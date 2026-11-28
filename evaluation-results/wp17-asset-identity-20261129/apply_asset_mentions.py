"""Apply only the additive WP-17 asset_mentions DDL from app/db/schema.sql to the app database, as the app login (postgres),
so the app login owns the new table and no ownership change is needed. Run after the pg_dump backup."""
import asyncio
import json
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import asyncpg  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from app.config import ENV_FILE, get_settings  # noqa: E402

load_dotenv(ENV_FILE)
sql = (Path(__file__).resolve().parents[2] / "backend/app/db/schema.sql").read_text(encoding="utf-8")
ddl = re.search(r"create table if not exists asset_mentions \(.*?\n\);", sql, re.S).group(0)
COUNTS = "select (select count(*) from document_parses) d, (select count(*) from document_chunks) c, (select count(*) from document_originals) o, (select count(*) from runs) r"


async def main():
    conn = await asyncpg.connect(get_settings().database_url)
    try:
        before = dict(await conn.fetchrow(COUNTS))
        async with conn.transaction():
            await conn.execute(ddl)
        owner = await conn.fetchval("select tableowner from pg_tables where schemaname='public' and tablename='asset_mentions'")
        after = dict(await conn.fetchrow(COUNTS))
        print(json.dumps({"ddl": ddl, "owner": owner, "counts_before": before, "counts_after": after, "unchanged": before == after}, indent=1))
    finally:
        await conn.close()

asyncio.run(main())

