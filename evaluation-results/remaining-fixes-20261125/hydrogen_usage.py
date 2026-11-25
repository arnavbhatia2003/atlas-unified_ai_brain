"""Before a live probe: confirm DATABASE_URL is the loopback app DB (never printed) and count this app's Gemini
ledger attempts since Pacific midnight and in the last 24 h, plus any 429 cooling. Usage: hydrogen_usage.py <out.json>"""
import asyncio, json, sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import get_settings  # noqa: E402
import asyncpg  # noqa: E402
s = get_settings()
url = urlparse(s.database_url)
report = {"checked_utc": datetime.now(timezone.utc).isoformat(),
          "database_is_app_db_port_5433_loopback": url.hostname in ("127.0.0.1", "localhost") and url.port == 5433}
if not report["database_is_app_db_port_5433_loopback"]:
    raise SystemExit("DATABASE_URL is not the loopback app database; refusing")
async def main():
    conn = await asyncpg.connect(s.database_url, timeout=10)
    try:
        rows = await conn.fetch("""select model,
            count(*) filter(where not pending and started_at >= date_trunc('day', now() at time zone 'America/Los_Angeles') at time zone 'America/Los_Angeles') as since_pacific_midnight,
            count(*) filter(where not pending and started_at > now()-interval '24 hours') as last_24h,
            bool_or(provider_status=429 and started_at > now()-interval '24 hours') as cooling_429
            from chat_model_attempts where provider='google_genai' group by model order by model""")
    finally:
        await conn.close()
    report["google"] = {r["model"]: {k: r[k] for k in ("since_pacific_midnight", "last_24h", "cooling_429")} for r in rows}
asyncio.run(main())
Path(sys.argv[1]).write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report))
