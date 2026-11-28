"""Fix-attempt rerun subset: the one case with the extraction-caused critical error, byte-identical from dev-cases.json."""
import hashlib, json
from pathlib import Path
HERE = Path(__file__).resolve().parent
out = HERE / "fix-cases.json"
if out.exists():
    raise SystemExit("exists")
cases = [c for c in json.loads((HERE / "dev-cases.json").read_text(encoding="utf-8")) if c["id"] == "composite-e15-to-b91-weather-marks"]
out.write_text(json.dumps(cases, indent=2, ensure_ascii=False), encoding="utf-8")
print(hashlib.sha256(out.read_bytes()).hexdigest())
