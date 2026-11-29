"""WP-20 gate: status tables for the demo corpus plus synthetic stale and contradictory records (offline, no model call).
Run from backend/: .venv\\Scripts\\python.exe ..\\evaluation-results\\wp20-compliance-20261129\\gate_table.py
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path.cwd()))
from tests.test_compliance_obligations import AS_OF, ROOT, project, table  # noqa: E402
from app.workflows import compliance  # noqa: E402

out = Path(__file__).parent / "gate-table.json"
with pytest.MonkeyPatch.context() as mp:
    edges = project(ROOT / "demo" / "demo_corpus.json", ROOT / "backend" / "tests" / "fixtures" / "compliance" / "synthetic_records.json",
                    monkeypatch=mp)
report = {}
for as_of in (AS_OF, "2026-12-20", "2026-07-30"):
    rows = list(table(edges, as_of).values())
    report[as_of] = {"narrative": compliance.table_narrative(rows, as_of),
                     "rows": [{k: r[k] for k in ("asset", "rule", "status", "interval", "last_completed", "due", "days", "reason", "evidence", "work_orders")} for r in rows]}
out.write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps({d: v["narrative"]["summary"] for d, v in report.items()}, indent=2))
