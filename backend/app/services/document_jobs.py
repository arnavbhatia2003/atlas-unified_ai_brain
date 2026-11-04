"""Postgres upload queue. One worker owns execution; SSE only reads events."""
from __future__ import annotations

import asyncio
import base64
import json
from contextlib import aclosing, suppress
from uuid import uuid4
import asyncpg

JOB_SQL = """
create table if not exists document_jobs (
    id text primary key, kind text not null, label text not null,
    status text not null check(status in ('queued','running','done','error','cancelled')),
    inputs jsonb, extract_assets boolean not null default false, force boolean not null default false,
    attempts integer not null default 0,
    started_at timestamptz not null default now(), finished_at timestamptz
);
create unique index if not exists document_jobs_one_active on document_jobs((true)) where status in ('queued','running');
create table if not exists document_job_events (
    id bigserial primary key, job_id text not null references document_jobs(id) on delete cascade,
    event jsonb not null
);
create index if not exists document_job_events_job on document_job_events(job_id,id);
alter table document_jobs add column if not exists attempts integer not null default 0;
"""


class JobBusy(ValueError):
    pass


class JobUnavailable(RuntimeError):
    pass


class JobRegistry:
    def __init__(self):
        self._pool = None
        self._owner = None
        self._worker = None
        self._active = None
        self._wake = asyncio.Event()

    async def initialize(self, pool):
        self._pool = pool
        self._owner = await pool.acquire()
        locked = False
        try:
            locked = await self._owner.fetchval("select pg_try_advisory_lock(hashtext('atlas:document-worker'))")
            if not locked:
                raise RuntimeError("Another Atlas upload worker is active; use one backend process")
            async with self._owner.transaction():
                await self._owner.execute(JOB_SQL)
                exhausted = await self._owner.fetch("update document_jobs set status='error',finished_at=now() where status='running' and attempts>=3 returning id")
                for row in exhausted:
                    await self._owner.execute("insert into document_job_events(job_id,event) values($1,$2::jsonb)", row["id"], json.dumps({"step": "error", "message": "Restart recovery limit reached after three attempts; inspect the input and re-upload or reprocess manually"}))
                interrupted = await self._owner.fetch("update document_jobs set status='queued' where status='running' returning id")
                for row in interrupted:
                    await self._owner.execute("insert into document_job_events(job_id,event) values($1,$2::jsonb)", row["id"], json.dumps({"step": "recovered", "message": "Resuming after a service restart; saved documents are deduplicated"}))
                await self._owner.execute("delete from document_jobs where finished_at < now()-interval '30 days'")
            self._wake = asyncio.Event()
            self._worker = asyncio.create_task(self._work())
        except BaseException:
            if locked:
                await self._owner.execute("select pg_advisory_unlock(hashtext('atlas:document-worker'))")
            await pool.release(self._owner)
            self._owner = None
            raise

    async def close(self):
        try:
            if self._worker:
                self._worker.cancel()
                with suppress(asyncio.CancelledError):
                    await self._worker
        finally:
            if self._owner:
                try:
                    await self._owner.execute("select pg_advisory_unlock(hashtext('atlas:document-worker'))")
                finally:
                    await self._pool.release(self._owner)
                    self._owner = None

    @property
    def healthy(self):
        return bool(self._worker and not self._worker.done())

    async def start(self, kind, label, items, *, extract_assets=False, force=False):
        if not self.healthy:
            raise JobUnavailable("Upload worker is unavailable; restart Atlas after checking database health")
        job_id = uuid4().hex
        inputs = [{"system": system, "filename": name, "data": base64.b64encode(data).decode("ascii")} for system, name, data in items]
        try:
            async with self._pool.acquire() as conn:
                await conn.execute("insert into document_jobs(id,kind,label,status,inputs,extract_assets,force) values($1,$2,$3,'queued',$4::jsonb,$5,$6)", job_id, kind, label, json.dumps(inputs), extract_assets, force)
        except asyncpg.UniqueViolationError:
            raise JobBusy("An ingestion job is already queued or running") from None
        self._wake.set()
        return {"job_id": job_id, "status": "queued", "label": label}

    async def get(self, job_id):
        async with self._pool.acquire() as conn:
            return await conn.fetchrow("select id,status from document_jobs where id=$1", job_id)

    async def retry(self, job_id):
        """Explicitly copy a failed job; its original status/events remain immutable."""
        if not self.healthy:
            raise JobUnavailable("Upload worker is unavailable; restart Atlas after checking database health")
        new_id = uuid4().hex
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                source = await conn.fetchrow("select status,inputs is not null as retained from document_jobs where id=$1 for share", job_id)
                if source is None:
                    return None
                if source['status'] not in ('error', 'cancelled') or not source['retained']:
                    raise JobBusy("Only failed or cancelled jobs with retained inputs can be retried")
                row = await conn.fetchrow("""insert into document_jobs(id,kind,label,status,inputs,extract_assets,force)
                    select $2,kind,label,'queued',inputs,extract_assets,force from document_jobs where id=$1
                    returning label""", job_id, new_id)
                await conn.execute("insert into document_job_events(job_id,event) values($1,$2::jsonb)", new_id,
                    json.dumps({'step': 'retry', 'message': 'Retrying retained input; the previous attempt remains available', 'previous_job_id': job_id}))
        except asyncpg.UniqueViolationError:
            raise JobBusy("An ingestion job is already queued or running") from None
        self._wake.set()
        return {'job_id': new_id, 'status': 'queued', 'label': row['label']}

    async def list(self):
        async with self._pool.acquire() as conn:
            rows = await conn.fetch("""select j.id,j.kind,j.label,j.status,
                extract(epoch from j.started_at)::float8 as started_at,
                extract(epoch from j.finished_at)::float8 as finished_at,
                (select count(*) from document_job_events e where e.job_id=j.id) as event_count,
                (select e.event->>'message' from document_job_events e where e.job_id=j.id order by e.id desc limit 1) as last_message,
                (j.status in ('error','cancelled') and j.inputs is not null) as retryable
                from document_jobs j order by j.started_at desc limit 100""")
        return [dict(r) for r in rows]

    async def running(self):
        async with self._pool.acquire() as conn:
            return await conn.fetchval("select id from document_jobs where status in ('queued','running') limit 1")

    async def _add(self, job_id, event):
        async with self._pool.acquire() as conn:
            await conn.execute("insert into document_job_events(job_id,event) values($1,$2::jsonb)", job_id, json.dumps(event))

    async def cancel(self, job_id):
        async with self._pool.acquire() as conn, conn.transaction():
            found = await conn.fetchval("update document_jobs set status='cancelled',finished_at=now() where id=$1 and status in ('queued','running') returning id", job_id)
            if found:
                await conn.execute("insert into document_job_events(job_id,event) values($1,$2::jsonb)", job_id, json.dumps({"step": "cancelled", "message": "Ingestion cancelled; originals already saved remain available"}))
        if found and self._active and self._active.get_name() == job_id:
            self._active.cancel()
            with suppress(asyncio.CancelledError):
                await self._active
        return bool(found)

    async def _run(self, row):
        from .document_ingest import ingest_documents_events
        from .chat_budget import chat_budget
        notices = []
        def notify(step, message, **data):
            notices.append({'step': step, 'message': message, **data})
        try:
            inputs = json.loads(row["inputs"])
            items = [(i["system"], i["filename"], base64.b64decode(i["data"], validate=True)) for i in inputs]
            failed = False
            with chat_budget(row['id'], notify, persistent=True) as allowance:
                async with (
                    asyncio.timeout_at(allowance['deadline']),
                    aclosing(ingest_documents_events(items, extract_assets=row['extract_assets'], force=row['force'])) as events,
                ):
                    async for event in events:
                        while notices:
                            await self._add(row['id'], notices.pop(0))
                        failed |= event.get("step") in ("error", "doc_error")
                        await self._add(row["id"], event)
            status = "error" if failed else "done"
        except asyncio.CancelledError:
            raise  # Startup resumes interrupted work; explicit cancellation stays terminal.
        except TimeoutError:
            await self._add(row['id'], {'step': 'error', 'message': 'Upload job reached its processing deadline; retained inputs and already saved originals remain available. Review the job before retrying explicitly.'})
            status = 'error'
        except Exception as exc:
            await self._add(row["id"], {"step": "error", "message": f"Ingestion failed ({type(exc).__name__}); inputs retained"})
            status = "error"
        finally:
            while notices:
                await self._add(row['id'], notices.pop(0))
        async with self._pool.acquire() as conn:
            await conn.execute("update document_jobs set status=$2,finished_at=now(),inputs=case when $2='done' then null else inputs end where id=$1 and status='running'", row["id"], status)

    async def _work(self):
        while True:
            self._wake.clear()
            row = await self._owner.fetchrow("update document_jobs set status='running',attempts=attempts+1 where id=(select id from document_jobs where status='queued' order by started_at limit 1) returning *")
            if row:
                self._active = asyncio.create_task(self._run(row), name=row["id"])
                try:
                    await self._active
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        raise
                finally:
                    self._active = None
                continue
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=2)
            except asyncio.TimeoutError:
                pass

    async def stream(self, job_id):
        cursor, idle = 0, 0
        while True:
            async with self._pool.acquire() as conn:
                async with conn.transaction(isolation="repeatable_read", readonly=True):
                    status = await conn.fetchval("select status from document_jobs where id=$1", job_id)
                    rows = await conn.fetch("select id,event from document_job_events where job_id=$1 and id>$2 order by id", job_id, cursor)
            for row in rows:
                yield json.loads(row["event"])
                cursor = row["id"]
            if status not in ("queued", "running"):
                yield {"step": "_end", "message": "", "status": status or "missing"}
                return
            idle = 0 if rows else idle+1
            if idle >= 12:
                yield {"step": "heartbeat", "message": ""}
                idle = 0
            await asyncio.sleep(1)


registry = JobRegistry()
