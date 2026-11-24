"""Holdout-last sealed subsets: the 13 cases that have never run (7 holdout, 6 smoke), in declared run_order.
Ids come from holdout-final-20261124/sealed-run.json not_run. Each case must be byte-for-byte the object in the
original sealed files (hashes recorded at 3f5e944) and in the hash-checked holdout-final unrun subsets.
Prints only ids, run_order, category and hashes; never questions or gold."""
import hashlib, json, subprocess
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "evaluation-results/practice-holdout-20261123"
PREV = ROOT / "evaluation-results/holdout-final-20261124"
OUT = Path(__file__).resolve().parent
SEALED = {"cases.json": "3b428ce2c3bc60eb40bde4b4846e2e459c79772b7bb7893962323379d194d531",
          "smoke-cases.json": "f471407ebf79ab5be950629445aaf83d1f718d8b803561596e451dc0fa3da1a6",
          "sources.json": "734724725b36222c4b3c4da509b9bd9d47e720714de376eebc9d19037ca15932"}
PREV_SUBSETS = {"cases.json": ("unrun-cases.json", "9ecdcfb9c12b2ea250791d4c34ddf9f96ce11ff58ade6b862e244517323fbbe1"),
                "smoke-cases.json": ("unrun-smoke-cases.json", "00b1dd8d6ba62bc6904dba78f6f851a92ad3927cb2e3428f0476fb0418a3e2a6")}
evaluation_at_3f5e944 = subprocess.run(["git", "show", "3f5e944:docs/EVALUATION.md"], cwd=ROOT, capture_output=True,
                                       text=True, encoding="utf-8", check=True).stdout
summary = {"sealed_hashes": {}}
for name, sha in SEALED.items():
    actual = hashlib.sha256((SRC / name).read_bytes()).hexdigest()
    assert actual == sha and sha in evaluation_at_3f5e944, name
    summary["sealed_hashes"][name] = {"sha256": actual, "matches_recorded_3f5e944": True}
not_run = [n["id"] for n in json.loads((PREV / "sealed-run.json").read_text(encoding="utf-8"))["not_run"]]
assert len(not_run) == 13, not_run
for name, (prev_name, prev_sha) in PREV_SUBSETS.items():
    prev_data = (PREV / prev_name).read_bytes()
    assert hashlib.sha256(prev_data).hexdigest() == prev_sha, prev_name
    prev = {c["id"]: c for c in json.loads(prev_data)}
    subset = sorted((c for c in json.loads((SRC / name).read_bytes()) if c["id"] in not_run), key=lambda c: c["run_order"])
    assert all(prev[c["id"]] == c for c in subset), name
    out = OUT / ("last-" + name)
    if out.exists():
        raise SystemExit(f"{out} exists")
    out.write_text(json.dumps(subset, indent=2, ensure_ascii=False), encoding="utf-8")
    summary[out.name] = {"count": len(subset), "ids": [[c["id"], c["run_order"], c["category"]] for c in subset],
                         "subset_sha256": hashlib.sha256(out.read_bytes()).hexdigest()}
assert summary["last-cases.json"]["count"] == 7 and summary["last-smoke-cases.json"]["count"] == 6
print(json.dumps(summary, indent=2))
