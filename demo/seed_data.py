"""Load the Riverbend demo data into a running Atlas backend through its public API.

Creates and syncs the seven connectors in demo/data/connectors (one of them as an
API connector) and uploads the PDFs in demo/data/documents. --extract also runs
asset extraction on the Riverbend manual. Files in
demo/data/extra and demo/data/images are for live upload during the walkthrough.

    backend\\.venv\\Scripts\\python.exe demo\\seed_data.py
    backend\\.venv\\Scripts\\python.exe demo\\seed_data.py --extract
    backend\\.venv\\Scripts\\python.exe demo\\seed_data.py --skip-documents

Run demo/reset_data.py first for a clean start. Re-running skips connectors that
already exist and documents with identical bytes. Uploads use the hosted parser and
embedding models, so the backend needs its provider keys and network access.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

DATA = pathlib.Path(__file__).resolve().parent / "data"
EXTRACT = "riverbend-line3-maintenance-manual.pdf"


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def _request(self, method: str, path: str, body=None, timeout=60):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
        return urllib.request.urlopen(req, timeout=timeout)

    def json(self, method: str, path: str, body=None):
        try:
            with self._request(method, path, body) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")
            raise RuntimeError(f"{method} {path} -> HTTP {e.code}: {detail[:300]}") from None

    def stream(self, method: str, path: str, body=None) -> str:
        """Print an SSE stream's messages; return 'error' if any event failed, else 'done'."""
        outcome = "done"
        try:
            with self._request(method, path, body, timeout=3600) as r:
                for raw in r:
                    line = raw.decode(errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    try:
                        ev = json.loads(line[5:])
                    except ValueError:
                        continue
                    step, msg = ev.get("step"), ev.get("message") or ""
                    if step == "_end":
                        return "error" if ev.get("status") in ("error", "cancelled") else outcome
                    if step == "error":
                        outcome = "error"
                    if msg and step not in ("heartbeat", "model_attempt", "model_attempt_finished"):
                        print(f"    {step}: {msg[:160]}")
        except urllib.error.HTTPError as e:
            print(f"    HTTP {e.code}: {e.read().decode(errors='replace')[:300]}")
            return "error"
        return outcome


def seed_connectors(api: Api) -> None:
    manifest = json.loads((DATA / "connectors" / "connectors.json").read_text(encoding="utf-8-sig"))["connectors"]
    existing = {c["name"] for c in api.json("GET", "/api/connectors")}
    for spec in manifest:
        records = json.loads((DATA / "connectors" / spec["file"]).read_text(encoding="utf-8-sig"))
        if spec["name"] in existing:
            print(f"\n> {spec['name']}: already exists, skipped")
            continue
        if spec["kind"] == "api" and not reachable(spec["endpoint"]):
            # A source that stays down makes a sync wait, so fall back before creating it.
            print(f"\n  ! {spec['endpoint']} is unreachable (offline or not pushed); using the same records as JSON")
            spec = {**spec, "kind": "manual", "endpoint": None}
        print(f"\n> {spec['name']} ({spec['kind']}, {len(records)} records)")
        body = {"name": spec["name"], "description": spec["description"], "kind": spec["kind"],
                "endpoint": spec.get("endpoint"), "payload": None if spec["kind"] == "api" else records}
        created = api.json("POST", "/api/connectors", body)
        if api.stream("POST", f"/api/connectors/{created['id']}/sync", {"payload": None}) == "done":
            continue
        print("  ! sync failed; open Connectors and press Sync to retry")


def reachable(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status == 200 and isinstance(json.loads(r.read()), list)
    except Exception:  # noqa: BLE001 - any failure means use the inline copy
        return False


def seed_documents(api: Api) -> None:
    folder = DATA / "documents"
    print(f"\n> Uploading {len(list(folder.glob('*.pdf')))} PDF(s) from {folder}")
    started = api.json("POST", "/api/documents/ingest-path", {"path": str(folder), "extract_assets": False})
    if started.get("error"):
        sys.exit(f"  ! {started['error']}")
    api.stream("GET", f"/api/documents/jobs/{started['job_id']}/stream")


def extract_assets(api: Api) -> None:
    doc = next((d for d in api.json("GET", "/api/documents") if d["filename"] == EXTRACT), None)
    if doc is None or doc["status"] != "processed":
        print(f"\n! {EXTRACT} is not processed yet; run Extract assets on the Documents page later")
        return
    print(f"\n> Extracting assets from {EXTRACT}")
    started = api.json("POST", f"/api/documents/{doc['id']}/extract-assets")
    api.stream("GET", f"/api/documents/jobs/{started['job_id']}/stream")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://127.0.0.1:8001", help="backend URL")
    parser.add_argument("--skip-documents", action="store_true", help="seed connectors only")
    parser.add_argument("--extract", action="store_true", help="also extract assets from the Riverbend manual (adds document-derived assets)")
    args = parser.parse_args()
    api = Api(args.api)
    try:
        api.json("GET", "/api/health")
    except Exception as exc:  # noqa: BLE001 - any failure means the backend is not usable
        sys.exit(f"Backend not reachable at {args.api} ({exc}). Start it first.")
    t0 = time.monotonic()
    seed_connectors(api)
    if not args.skip_documents:
        seed_documents(api)
        if args.extract:
            extract_assets(api)
    o = api.json("GET", "/api/overview")
    print(f"\nSeeded in {time.monotonic() - t0:.0f} s: {o.get('unified_assets')} assets, "
          f"{o.get('source_records')} source records, {o.get('edges_total')} edges "
          f"({o.get('edges_operational')} operational), {o.get('review_open')} open review item(s).")
    print("Open http://localhost:5173 and follow demo/finaldemosuite.md.")


if __name__ == "__main__":
    main()
