"""Part 2 sealed subsets: the 10 holdout and 6 smoke cases that have never run, in declared run_order.
Source: the Part 3 subsets of 24 November (hash-checked), minus the ids recorded in Part 3's holdout-run.json.
Asserts the original sealed hashes recorded in 3f5e944. Prints only ids, run_order, category and hashes; never questions or gold."""
import hashlib, json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "evaluation-results/practice-holdout-20261123"
P3 = ROOT / "evaluation-results/holdout-fixes-20261124/part3"
OUT = Path(__file__).resolve().parent
SEALED = {"cases.json": "3b428ce2c3bc60eb40bde4b4846e2e459c79772b7bb7893962323379d194d531",
          "smoke-cases.json": "f471407ebf79ab5be950629445aaf83d1f718d8b803561596e451dc0fa3da1a6",
          "sources.json": "734724725b36222c4b3c4da509b9bd9d47e720714de376eebc9d19037ca15932"}
PART3 = {"sealed-cases.json": "d1ba79dcac08fc8d43d54ef28d1822b51698eae466c83a36d80cb05c2cae4bcd",
         "sealed-smoke-cases.json": "00b1dd8d6ba62bc6904dba78f6f851a92ad3927cb2e3428f0476fb0418a3e2a6"}
for name, sha in SEALED.items():
    assert hashlib.sha256((SRC / name).read_bytes()).hexdigest() == sha, name
originals = {"sealed-cases.json": json.loads((SRC / "cases.json").read_bytes()),
             "sealed-smoke-cases.json": json.loads((SRC / "smoke-cases.json").read_bytes())}
ran = {c["case"]["id"] for c in json.loads((P3 / "holdout-run.json").read_text(encoding="utf-8"))["cases"]}
ran |= {c["case"]["id"] for c in json.loads((P3 / "smoke-run.json").read_text(encoding="utf-8"))["cases"]}
summary = {"excluded_ran_in_part3": sorted(ran)}
for name, sha in PART3.items():
    data = (P3 / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == sha, name
    part3 = json.loads(data)
    # Each Part 3 case must be byte-for-byte the same object as in the sealed original.
    by_id = {c["id"]: c for c in originals[name]}
    assert all(by_id[c["id"]] == c for c in part3), name
    subset = sorted((c for c in part3 if c["id"] not in ran), key=lambda c: c["run_order"])
    out = OUT / ("unrun-" + name.removeprefix("sealed-"))
    if out.exists():
        raise SystemExit(f"{out} exists")
    out.write_text(json.dumps(subset, indent=2, ensure_ascii=False), encoding="utf-8")
    summary[out.name] = {"count": len(subset), "ids": [[c["id"], c["run_order"], c["category"]] for c in subset],
                         "subset_sha256": hashlib.sha256(out.read_bytes()).hexdigest()}
print(json.dumps(summary, indent=2))
