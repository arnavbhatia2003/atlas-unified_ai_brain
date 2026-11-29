"""Connectors — named data sources (IBM Maximo, SharePoint, an asset register…).

A connector either pulls records from an API endpoint or carries an inline JSON
payload (for when there's no live API to point at). Sync is:

  * incremental — the ingest pipeline only stores record_ids it hasn't seen, so
    re-syncing the same source adds nothing; adding new rows pulls only the delta.
  * accumulative — the pipeline re-resolves the whole corpus, so syncing one
    connector never wipes another.

Since we don't control source APIs, "new data only" is enforced on OUR side by
(system, record_id) dedupe — no assumption about the endpoint's own paging.
"""

from __future__ import annotations

import asyncio
import http.client
import json
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any

from app.db import get_pool

from . import pipeline
from .chat_budget import chat_budget
from .telemetry import stage

FETCH_ATTEMPTS = 3
FETCH_BACKOFF = 2.0  # Seconds before the second attempt; doubles each time.


class SourceUnavailable(Exception):
    """A transient source failure (HTTP 429 or 5xx); network errors are OSError."""


def _http_get_json(url: str) -> Any:
    import ipaddress
    import socket
    from urllib.parse import urlsplit
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Connector endpoint must be an HTTP(S) URL without credentials")
    addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    if any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("Connector endpoints must use public IP addresses")
    cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = cls(parsed.hostname, port=parsed.port, timeout=15)
    try:
        conn.connect()
        # Check the connected peer too: DNS can change between validation and connection.
        if not ipaddress.ip_address(conn.sock.getpeername()[0]).is_global:
            raise ValueError("Connector connected to a private IP address")
        target = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
        conn.request("GET", target, headers={"Accept":"application/json", "User-Agent":"UnifiedAssets/1.0"})
        response = conn.getresponse()
        if response.status == 429 or response.status >= 500:
            raise SourceUnavailable(f"Connector returned HTTP {response.status}")
        if response.status != 200:
            raise ValueError(f"Connector returned HTTP {response.status}; redirects are not supported")
        data = response.read(5 * 1024 * 1024 + 1)
        if len(data) > 5 * 1024 * 1024:
            raise ValueError("Connector response exceeds 5 MB")
        return json.loads(data.decode())
    finally:
        conn.close()


def _coerce_records(data: Any) -> list[dict[str, Any]]:
    """Accept a list of records, {"records": [...]}, or a systems-map, or one record."""
    if isinstance(data, str):
        data = json.loads(data)
    if data is None:
        return []
    if isinstance(data, list):
        if any(not isinstance(d, dict) for d in data):
            raise ValueError("Every connector record must be a JSON object")
        return data
    if isinstance(data, dict):
        if isinstance(data.get("records"), list):
            return _coerce_records(data["records"])
        if data and all(isinstance(v, list) for v in data.values()):
            out: list[dict[str, Any]] = []
            for v in data.values():
                out.extend(_coerce_records(v))
            return out
        return [data]
    raise ValueError("Connector payload must contain JSON records")


def _serialize(row: Any, record_count: int, documents: list[dict] | None = None) -> dict[str, Any]:
    last_result = row["last_result"]
    if isinstance(last_result, str):
        last_result = json.loads(last_result)
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "kind": row["kind"],
        "endpoint": row["endpoint"],
        "status": row["status"],
        "records": record_count,
        "documents": documents or [],
        "last_synced_at": row["last_synced_at"].isoformat() if row["last_synced_at"] else None,
        "last_result": last_result,
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }


async def create_connector(
    name: str,
    description: str,
    kind: str,
    endpoint: str | None = None,
    payload: Any = None,
) -> dict[str, Any]:
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            insert into connectors (name, description, kind, endpoint, payload)
            values ($1,$2,$3,$4,$5::jsonb)
            returning *
            """,
            name, description, kind, endpoint,
            json.dumps(payload) if payload is not None else None,
        )
    return _serialize(row, 0)


async def list_connectors() -> list[dict[str, Any]]:
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("select * from connectors order by created_at, id")
        counts = await conn.fetch(
            "select system, count(*) as c from source_records group by system"
        )
        documents = await conn.fetch("""
            select id,system,filename,page_count,status,error,
                   jsonb_array_length(coalesce(parsed->'chunks','[]'::jsonb)) as passages,
                   parsed->'raw'->'asset_extraction' as extraction
            from document_parses order by id
        """)
    by_system = {r["system"]: r["c"] for r in counts}
    by_doc: dict[str, list[dict]] = {}
    for d in documents:
        extraction = d["extraction"]
        if isinstance(extraction, str): extraction = json.loads(extraction)
        by_doc.setdefault(d["system"], []).append({**dict(d), "extraction": extraction})
    return [_serialize(r, by_system.get(r["name"], 0), by_doc.get(r["name"], [])) for r in rows]


async def delete_connector(connector_id: int) -> AsyncIterator[dict[str, Any]]:
    """Delete a connector, drop its records, and re-resolve the remaining corpus."""
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("select name,kind from connectors where id=$1", connector_id)
        if row is None:
            yield {"step": "error", "message": "Connector not found"}
            return
        if row["kind"] == "document":
            raise ValueError("PDF sources retain their originals; manage them from Documents")
        await conn.execute("delete from source_records where system=$1", row["name"])
        await conn.execute("delete from connectors where id=$1", connector_id)
    yield {"step": "start", "message": f"Removed {row['name']}; re-resolving remaining sources"}
    async for ev in pipeline.ingest_records({}):
        if ev.get("step") == "start":
            continue
        yield ev


async def delete_document(document_id: int) -> AsyncIterator[dict[str, Any]]:
    """Hard-delete one uploaded document: bytes, passages, extracted records; then re-resolve."""
    pool = get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow("select system,sha256 from document_parses where id=$1", document_id)
            if row is None:
                yield {"step": "error", "message": "Document not found"}
                return
            system, sha = row["system"], row["sha256"]
            # Extracted record ids embed '#<sha256[:16]>#', so only this version's records go.
            await conn.execute("delete from source_records where system=$1 and position($2 in record_id) > 0",
                               system, f"#{sha[:16]}#")
            await conn.execute("delete from doc_extractions where sha256=$1", sha)
            await conn.execute("delete from document_parses where id=$1", document_id)  # cascades bytes, passages
            if not await conn.fetchval("select exists(select 1 from document_parses where system=$1)", system):
                await conn.execute("delete from source_records where system=$1", system)
                await conn.execute("delete from connectors where name=$1 and kind='document'", system)
    yield {"step": "start", "message": "Removed the document; re-resolving remaining sources"}
    async for ev in pipeline.ingest_records({}):
        if ev.get("step") == "start":
            continue
        yield ev


async def _fetch(name: str, endpoint: str) -> Any:
    """Fetch with a timeout and backoff; a source that stays down makes the run wait."""
    from .document_jobs import RunWaiting
    for attempt in range(FETCH_ATTEMPTS):
        try:
            return await asyncio.to_thread(_http_get_json, endpoint)
        except (SourceUnavailable, OSError, http.client.HTTPException) as exc:
            failure = exc
            if attempt + 1 < FETCH_ATTEMPTS:
                await asyncio.sleep(FETCH_BACKOFF * 2 ** attempt)
    raise RunWaiting(None, f"Source {name} is unavailable ({type(failure).__name__}) after {FETCH_ATTEMPTS} attempts; "
                           "stored records and the published graph are unchanged, and the sync retries automatically")


def accept_rows(records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Rows without a usable record_id, or sharing one, are rejected and reported; the rest sync."""
    def usable(rid):
        return isinstance(rid, (str, int)) and not isinstance(rid, bool) and str(rid).strip()
    seen: dict[str, int] = {}
    for rec in records:
        if usable(rec.get("record_id")):
            seen[str(rec["record_id"])] = seen.get(str(rec["record_id"]), 0) + 1
    accepted, rejected = [], []
    for row, rec in enumerate(records, start=1):
        rid = rec.get("record_id")
        if not usable(rid):
            rejected.append({"row": row, "reason": "missing or invalid record_id"})
        elif seen[str(rid)] > 1:
            rejected.append({"row": row, "record_id": str(rid), "reason": "duplicate record_id"})
        else:
            accepted.append(rec)
    return accepted, rejected


async def run_sync(row, emit) -> str:
    """connector_sync and records_import runs. A restart reuses the fetched rows and the stored delta (run_items)."""
    request = json.loads(row["request"])
    notices = []
    def notify(step, message, **data):
        notices.append({"step": step, "message": message, **data})
    connector_id = request.get("connector_id")
    # The same caps and deadline as the earlier request-bound sync, per execution attempt.
    with chat_budget(row["id"], notify, persistent=True) as state:
        try:
            async with asyncio.timeout_at(state["deadline"]):
                return await _sync(row, emit, request, notices)
        except BaseException as exc:
            if connector_id is not None:
                from .document_jobs import RunWaiting
                with suppress(Exception):
                    await _set_status(connector_id, "waiting" if isinstance(exc, RunWaiting) else "error")
            raise


async def _sync(row, emit, request, notices) -> str:
    connector_id, pool = request.get("connector_id"), get_pool()
    if connector_id is None:
        name, records = None, None
        systems = request["systems"]
    else:
        async with pool.acquire() as conn:
            source = await conn.fetchrow("select * from connectors where id=$1", connector_id)
            if source is not None and request.get("payload") is not None:
                source = await conn.fetchrow("update connectors set payload=$2::jsonb where id=$1 returning *",
                                             connector_id, json.dumps(request["payload"]))
            fetched = await conn.fetchval("select cursor from run_items where run_id=$1 and item_key='fetch' and status='done'", row["id"])
        if source is None or source["kind"] == "document":
            await emit({"step": "error", "message": "Connector not found" if source is None else "PDF sources cannot sync JSON; reprocess the original from Documents"})
            return "error"
        name = source["name"]
        await emit({"step": "start", "message": f"Syncing {name}"})
        await _set_status(connector_id, "syncing")
        if fetched is not None:
            records = json.loads(fetched)["records"]
            await emit({"step": "fetch", "message": f"Reusing {len(records)} record(s) fetched before the restart"})
        else:
            try:
                async with stage(row["id"], "sync", "fetch", name):
                    data = await _fetch(name, source["endpoint"]) if source["kind"] == "api" and source["endpoint"] else source["payload"]
                    records = _coerce_records(data)
            except ValueError as exc:
                await _set_status(connector_id, "error")
                await emit({"step": "error", "message": f"Fetch failed: {exc}"})
                return "error"
            async with pool.acquire() as conn:
                await conn.execute("""insert into run_items(run_id,item_key,stage,cursor,status) values($1,'fetch','fetch',$2::jsonb,'done')
                    on conflict(run_id,item_key) do nothing""", row["id"], json.dumps({"records": records}))
            await emit({"step": "fetch", "message": f"Fetched {len(records)} record(s) from {name}"})
        accepted, rejected = accept_rows(records)
        systems = {name: accepted}
    summary, failed = None, False
    async for ev in pipeline.ingest_records(systems, run_id=row["id"]):
        while notices:
            await emit(notices.pop(0))
        if name is not None and ev.get("step") == "start":
            continue
        if ev.get("step") == "complete":
            summary = ev.get("summary")
        failed |= ev.get("step") == "error"
        await emit(ev)
    while notices:
        await emit(notices.pop(0))
    if failed or summary is None:
        if connector_id is not None:
            await _set_status(connector_id, "error")
        return "error"
    if connector_id is not None:
        summary = {**summary, "rejected": len(rejected), "rejected_rows": rejected[:20],
                   "partial": bool(rejected or summary.get("absent"))}
        await emit({"step": "report", "message": _report(summary), **{k: v for k, v in summary.items() if k != "clusters"}})
        await _finish(connector_id, summary)
    return "done"


def _report(summary: dict[str, Any]) -> str:
    parts = [f"{summary.get('new', 0)} new", f"{summary.get('updated', 0)} changed", f"{summary.get('skipped', 0)} unchanged",
             f"{summary.get('absent', 0)} absent", f"{summary.get('rejected', 0)} rejected"]
    changes = summary.get("schema_changes") or {}
    text = "Sync report: " + ", ".join(parts)
    if changes:
        text += "; schema changed in " + ", ".join(sorted(changes)) + " (discovery rerun, review item created)"
    return text + ("; partial sync" if summary.get("partial") else "")



async def _set_status(connector_id: int, status: str) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "update connectors set status=$2 where id=$1", connector_id, status
        )


async def _finish(connector_id: int, summary: dict[str, Any] | None) -> None:
    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "update connectors set status='idle', last_synced_at=now(), "
            "last_result=$2::jsonb where id=$1",
            connector_id, json.dumps(summary) if summary is not None else None,
        )
