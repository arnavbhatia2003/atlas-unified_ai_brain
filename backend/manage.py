"""Explicit database setup and safe local readiness checks. Run from any folder."""
import argparse
import asyncio
import os
from pathlib import Path

import asyncpg
from dotenv import load_dotenv

from app.config import ENV_FILE, get_settings


async def run(action):
    load_dotenv(ENV_FILE)
    try:
        settings = get_settings()
        if action == "check-model":
            from app.workflows.chat import _triage
            result = await _triage("How do I find firmware recovery steps in an uploaded technical manual?")
            if result["scope"] != "in_scope":
                print(f"Model check failed ({result.get('error_type', result['scope'])}). Verify model access and quota; database health is separate.")
                return 1
            print(f"Model topic check succeeded: {settings.chat_fast_model}. This does not measure answer quality.")
            return 0
        conn = await asyncpg.connect(settings.database_url, timeout=10)
        try:
            if action == "init-db":
                async with conn.transaction():
                    await conn.execute((Path(__file__).parent / "app/db/schema.sql").read_text(encoding="utf-8"))
                print("Database schema applied. Existing records retained.")
                return 0
            vector = await conn.fetchval("select exists(select 1 from pg_extension where extname='vector')")
            tables = await conn.fetchval("select to_regclass('public.source_records') is not null and to_regclass('public.document_chunks') is not null")
            budget_schema=await conn.fetchval("select count(*)=3 from information_schema.columns where table_schema='public' and table_name='chat_model_attempts' and ((column_name='pending' and data_type='boolean') or (column_name in ('provider','kind') and data_type='text'))")
            print(f"Database reachable; pgvector={bool(vector)}; schema={bool(tables)}; chat_budget_schema={bool(budget_schema)}")
            if not budget_schema:
                print('Apply the retained-data schema upgrade with backend/manage.py init-db, then restart the backend.')
        finally:
            await conn.close()
        key = os.getenv("NVIDIA_API_KEY", "").strip()
        configured = bool(key) and not any(s in key.lower() for s in ("xxxx", "replace", "your-key"))
        print(f"NVIDIA key configured={configured} (provider access and credit not checked)")
        print(f"Embeddings enabled={settings.embeddings_enabled}; model={settings.embedding_model}; dimension={settings.embedding_dim}")
        tracing = any(os.getenv(k, "").lower() == "true" for k in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"))
        print(f"External tracing enabled={tracing}")
        return 0 if vector and tables and budget_schema and configured else 1
    except Exception as exc:
        # Connection errors can include credentials. Report the class, never the DSN.
        print(f"Readiness failed ({type(exc).__name__}). Check backend/.env and database status.")
        return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "check-model", "init-db"))
    raise SystemExit(asyncio.run(run(parser.parse_args().action)))
