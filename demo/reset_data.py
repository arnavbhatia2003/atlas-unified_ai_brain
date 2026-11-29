"""Empty every Atlas data table in the application database.

Deletes connectors, records, assets, graph, documents (with their stored files),
conversations, runs, history, caches and the model-usage ledger. The schema stays.
Run demo/seed_data.py afterwards to load the demo data.

    backend\\.venv\\Scripts\\python.exe demo\\reset_data.py          (asks for confirmation)
    backend\\.venv\\Scripts\\python.exe demo\\reset_data.py --yes    (no prompt)

The database is DATABASE_URL from backend/.env. Stop active uploads or syncs first;
restart the backend afterwards so no in-memory state from the old data remains.
"""
from __future__ import annotations

import argparse
import asyncio
import pathlib
import sys
from urllib.parse import urlsplit

BACKEND = pathlib.Path(__file__).resolve().parents[1] / "backend"

# Every table Atlas creates (backend/app/db/schema.sql and the service modules).
TABLES = [
    "run_events", "run_items", "run_stages", "conversation_turns", "conversations", "runs",
    "chat_model_attempts", "page_extractions", "document_figure_hints", "document_chunks",
    "document_originals", "document_parses", "doc_extractions", "asset_mentions",
    "asset_source_records", "asset_identifiers", "edges", "unified_assets",
    "source_record_revisions", "source_records", "review_queue", "manual_decisions",
    "okf_documents", "operational_extractions", "workflow_runs", "discovered_fields",
    "source_systems", "connectors", "graph_publication", "cache_entries",
]


def database_url() -> str:
    for line in (BACKEND / ".env").read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() == "DATABASE_URL":
            return value.strip().strip('"').strip("'")
    sys.exit("DATABASE_URL is not set in backend/.env")


async def reset(dsn: str, force: bool) -> None:
    import asyncpg
    conn = await asyncpg.connect(dsn=dsn, timeout=15)
    try:
        present = {r["tablename"] for r in await conn.fetch(
            "select tablename from pg_tables where schemaname = current_schema()")}
        tables = [t for t in TABLES if t in present]
        if "runs" in present and not force:
            active = await conn.fetchval("select count(*) from runs where status in ('queued','running','waiting','paused')")
            if active:
                sys.exit(f"{active} run(s) are still active. Cancel them in the app, or pass --force.")
        async with conn.transaction():
            # Child tables come first; retry any table a foreign key still blocks.
            pending = list(tables)
            while pending:
                blocked = []
                for table in pending:
                    try:
                        async with conn.transaction():
                            status = await conn.execute(f'delete from "{table}"')
                        print(f"  {table:28} {status.split()[-1]} row(s) deleted")
                    except asyncpg.ForeignKeyViolationError:
                        blocked.append(table)
                if len(blocked) == len(pending):
                    raise SystemExit(f"Foreign keys block: {', '.join(blocked)}")
                pending = blocked
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    parser.add_argument("--force", action="store_true", help="reset even while runs are active")
    args = parser.parse_args()
    dsn = database_url()
    target = urlsplit(dsn)
    where = f"{target.hostname}:{target.port or 5432}{target.path}"  # no credentials
    if not args.yes:
        answer = input(f"Delete ALL Atlas data in {where}? Type DELETE to continue: ")
        if answer.strip() != "DELETE":
            sys.exit("Cancelled; nothing was deleted.")
    print(f"Emptying Atlas tables in {where}")
    asyncio.run(reset(dsn, args.force))
    print("Done. Restart the backend, then run demo/seed_data.py.")


if __name__ == "__main__":
    main()
