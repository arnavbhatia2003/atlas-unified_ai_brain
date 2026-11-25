"""Part 4 development subset: the 10 failed development cases most affected by Parts 1-3, in the brief's order.
Each case is byte-for-byte the object in the original practice-holdout files (hashes recorded at 3f5e944).
These cases are development/regression cases now; nothing run from them is holdout accuracy.
Prints only ids, category and hashes; never questions or gold."""
import hashlib, json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "evaluation-results/practice-holdout-20261123"
OUT = Path(__file__).resolve().parent
SEALED = {"cases.json": "3b428ce2c3bc60eb40bde4b4846e2e459c79772b7bb7893962323379d194d531",
          "smoke-cases.json": "f471407ebf79ab5be950629445aaf83d1f718d8b803561596e451dc0fa3da1a6"}
ORDER = ["handwriting-e15-header", "handwriting-remarks-and-highest-max", "handwriting-trace-depth-with-guidelines",
         "composite-false-premise-coldest-pg", "xdoc-half-degree-rounding", "diagram-b34-morning-row",
         "identifier-b91-omb-and-missing-letter", "false-premise-four-inch-tube",
         "smoke-nist-speed-factors", "smoke-fmh1-wind-codes-scanned"]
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
