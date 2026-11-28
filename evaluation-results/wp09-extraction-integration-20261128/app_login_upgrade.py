"""The app-login half of manage.py upgrade, after schema.sql was applied as supabase_admin: create the LangGraph
checkpoint tables, then move inline originals out of the parse JSON (hash-checked; exit 1 on any mismatch).
Also prints the app login's privileges on the tables supabase_admin created."""
import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import asyncpg  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.services.checkpoints import setup_checkpoints  # noqa: E402
from app.services.document_ingest import migrate_originals  # noqa: E402


async def main():
    settings = get_settings()
    await asyncio.to_thread(setup_checkpoints, settings.database_url)
    conn = await asyncpg.connect(settings.database_url)
    try:
        print("checkpoints table:", await conn.fetchval("select to_regclass('public.checkpoints') is not null"))
        for t in ("run_stages", "document_originals", "run_items", "conversations", "conversation_turns", "runs", "run_events"):
            print(t, {p: await conn.fetchval("select has_table_privilege(current_user, 'public.'||$1, $2)", t, p)
                      for p in ("SELECT", "INSERT", "UPDATE", "DELETE")})
        moved = await migrate_originals(conn)
        print("originals moved:", moved)
        return 1 if moved["hash_mismatch"] else 0
    finally:
        await conn.close()

sys.exit(asyncio.run(main()))
