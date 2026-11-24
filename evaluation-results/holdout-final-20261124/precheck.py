"""Part 2 precheck: settings and DATABASE_URL identity (never the value), ledger baseline, cooling state and
today's Gemini usage. Run with the same process environment as the backend. Prints no secrets or URLs.
Usage: precheck.py <output.json>"""
import asyncio, json, os, sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings, chat_chain  # noqa: E402
import asyncpg  # noqa: E402

out = Path(sys.argv[1])
s = get_settings()
app, test = urlparse(s.database_url), urlparse(os.environ.get("ATLAS_TEST_DATABASE_URL") or "")
env_test = None
try:  # The test DB setting may live only in backend/.env; read just that one key's identity, never print it.
    from dotenv import dotenv_values
    env_test = dotenv_values(ROOT / "backend/.env").get("ATLAS_TEST_DATABASE_URL")
except Exception:
    pass
test = test if test.netloc else urlparse(env_test or "")
report = {
    "checked_utc": datetime.now(timezone.utc).isoformat(),
    "database_is_app_db_port_5433_loopback": app.hostname in ("127.0.0.1", "localhost") and app.port == 5433,
    "database_differs_from_test_db": (app.hostname, app.port, app.path) != (test.hostname, test.port, test.path),
    "test_db_setting_found": bool(test.netloc),
    "process_chain_overrides": {k: (k in os.environ) for k in ("CHAT_MODEL_CHAIN", "CHAT_FAST_MODEL_CHAIN", "CHAT_VISUAL_MODELS", "CHAT_FALLBACK_TIMEOUT_SECONDS")},
    "remote_parser_codespace_set": bool(os.environ.get("REMOTE_PARSER_CODESPACE", "").strip()),
    "langsmith_tracing": os.environ.get("LANGSMITH_TRACING"), "langchain_tracing_v2": os.environ.get("LANGCHAIN_TRACING_V2"),
    "docling_enabled_env": os.environ.get("DOCLING_ENABLED"),
    "gemini_key_present": bool(s.gemini_api_key.get_secret_value()),
    "nvidia_max_rpm": s.nvidia_max_rpm, "nvidia_max_rpd": getattr(s, "nvidia_max_rpd", None),
    "gemini_max_rpm": s.gemini_max_rpm, "gemini_fast_max_rpm": s.gemini_fast_max_rpm,
    "gemini_max_rpd": s.gemini_max_rpd, "gemini_fast_max_rpd": s.gemini_fast_max_rpd,
    "chat_max_model_calls": s.chat_max_model_calls, "chat_timeout_seconds": s.chat_timeout_seconds,
    "chat_fallback_timeout_seconds": s.chat_fallback_timeout_seconds,
    "embedding_model": s.embedding_model,
    "answer_chain": [f"{p}:{m}" for p, m in chat_chain(s, "answer")],
    "fast_chain": [f"{p}:{m}" for p, m in chat_chain(s, "fast")],
    "chat_visual_models": s.chat_visual_models,
}


async def ledger():
    conn = await asyncpg.connect(s.database_url, timeout=10)
    try:
        rows = await conn.fetch("""select provider, model, kind, count(*) n,
                count(*) filter (where status='failed') failed, count(*) filter (where provider_status=429) n429,
                count(*) filter (where provider_status=503) n503
            from chat_model_attempts where started_at > now() - interval '24 hours' group by 1,2,3 order by 1,2,3""")
        # Gemini daily quotas reset at midnight Pacific time.
        today = await conn.fetch("""select model, count(*) n from chat_model_attempts where provider='google_genai'
            and started_at >= date_trunc('day', now() at time zone 'America/Los_Angeles') at time zone 'America/Los_Angeles' group by 1""")
        cooling = await conn.fetch("""select provider, case when provider='nvidia' then '*' else model end m, max(started_at) last_429
            from chat_model_attempts where provider_status=429 and started_at > now() - interval '24 hours' group by 1,2""")
        maxid = await conn.fetchval("select max(id) from chat_model_attempts")
        now = await conn.fetchval("select now()")
    finally:
        await conn.close()
    return {"db_now": now, "max_attempt_id": maxid, "rolling_24h": [dict(r) for r in rows],
            "google_since_pacific_midnight": {r["model"]: r["n"] for r in today},
            "cooling_429_last_24h": [dict(r) for r in cooling]}

report["ledger"] = asyncio.run(ledger())
out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
print(json.dumps(report, indent=2, default=str))
