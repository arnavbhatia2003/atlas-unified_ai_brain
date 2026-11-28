"""WP-09 gate subset: the development cases the plan names for re-ingested scans, handwriting and tables.
Each case is byte-for-byte the object in the original practice-holdout files (hashes recorded at 3f5e944).
These cases are development/regression cases now; nothing run from them is holdout accuracy.
Prints only ids, category and hashes; never questions or gold."""
import hashlib, json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "evaluation-results/practice-holdout-20261123"
OUT = Path(__file__).resolve().parent
SEALED = {"cases.json": "3b428ce2c3bc60eb40bde4b4846e2e459c79772b7bb7893962323379d194d531",
          "smoke-cases.json": "f471407ebf79ab5be950629445aaf83d1f718d8b803561596e451dc0fa3da1a6"}
ORDER = ["handwriting-e15-header", "handwriting-remarks-and-highest-max", "handwriting-trace-depth-with-guidelines",
         "composite-hw-26th-time-and-tube", "composite-false-premise-coldest-pg", "composite-e15-to-b91-weather-marks",
         "table-fpr-calibration-10in", "table-pg-schedule-plus15", "table-display-fault-codes", "table-b4-thermometer-reset",
         "smoke-fmh1-wind-codes-scanned"]  # WP-09 gate: the plan's list (composites 1, 3 and 6 of cases.json)
out = OUT / "dev-cases.json"
if out.exists():
    raise SystemExit(f"{out} exists")
by_id = {}
for name, sha in SEALED.items():
    data = (SRC / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == sha, name
    by_id.update({c["id"]: {**c, "_source_file": name} for c in json.loads(data)})
subset = [by_id[i] for i in ORDER]
out.write_text(json.dumps(subset, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps({"sealed_hashes_match": True, "ids": [[c["id"], c["_source_file"], c["category"]] for c in subset],
                  "subset_sha256": hashlib.sha256(out.read_bytes()).hexdigest()}, indent=2))


