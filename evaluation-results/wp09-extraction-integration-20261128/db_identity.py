"""Print only the app database's host, port, database name and user (never the password or full URL)."""
import sys
from pathlib import Path
from urllib.parse import urlparse
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.config import get_settings  # noqa: E402
u = urlparse(get_settings().database_url)
print(u.hostname, u.port, u.path.lstrip("/"), u.username)
