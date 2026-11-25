"""Part 3: list NVIDIA catalogue entries containing 'parse' (free GET /v1/models, no inference). Prints no key.
Usage: catalogue.py <out.json>"""
import asyncio, json, os, sys
from datetime import datetime, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))
from dotenv import load_dotenv  # noqa: E402
from app.config import ENV_FILE, get_settings  # noqa: E402
import httpx  # noqa: E402
from app.services.model_preflight import fetch_catalogue  # noqa: E402
load_dotenv(ENV_FILE)
async def main():
    async with httpx.AsyncClient(timeout=30) as client:
        ids = await fetch_catalogue(client, "nvidia", get_settings())
    report = {"checked_utc": datetime.now(timezone.utc).isoformat(), "total": len(ids),
              "parse_models": sorted(i for i in ids if "parse" in i),
              "super_vl_listed": "nvidia/nemotron-3.5-super-vl-120b-a12b" in ids}
    Path(sys.argv[1]).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
asyncio.run(main())
