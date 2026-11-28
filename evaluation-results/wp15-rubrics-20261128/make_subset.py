"""WP-15 development rerun subset: one case per category, the lowest run_order in each, from the practice-holdout
and smoke files (hashes recorded at 3f5e944). These are development/regression cases; nothing here is holdout
accuracy. The rule picks cases mechanically; no case is chosen by its earlier result.
Prints only ids, category and hashes; never questions or gold."""
import hashlib, json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "evaluation-results/practice-holdout-20261123"
OUT = Path(__file__).resolve().parent / "dev-cases.json"
SEALED = {"cases.json": "3b428ce2c3bc60eb40bde4b4846e2e459c79772b7bb7893962323379d194d531",
          "smoke-cases.json": "f471407ebf79ab5be950629445aaf83d1f718d8b803561596e451dc0fa3da1a6"}
if OUT.exists():
    raise SystemExit(f"{OUT} exists")
first = {}
for name, sha in SEALED.items():
    data = (SRC / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == sha, name
    for case in sorted(json.loads(data), key=lambda c: c["run_order"]):
        first.setdefault(case["category"], {**case, "_source_file": name})
subset = list(first.values())
OUT.write_text(json.dumps(subset, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps({"sealed_hashes_match": True, "categories": len(subset),
                  "ids": [[c["id"], c["_source_file"], c["category"]] for c in subset],
                  "subset_sha256": hashlib.sha256(OUT.read_bytes()).hexdigest()}, indent=2))
