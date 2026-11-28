"""Postgres run queue with an ingest lane and an answer lane. One owner process executes runs; SSE only reads events."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
from contextlib import aclosing, suppress
from datetime import datetime, timedelta, timezone
from functools import partial
from uuid import uuid4
import asyncpg

logger = logging.getLogger(__name__)

# Upgrade in place: the upload queue becomes the general run queue and keeps every row and event.
RUN_SQL = """
do $$ begin
    if to_regclass('document_jobs') is not null and to_regclass('runs') is null then
        alter table document_jobs rename to runs;
    end if;
    if to_regclass('document_job_events') is not null and to_regclass('run_events') is null then
        alter table document_job_events rename to run_events;
    end if;
end $$;
create table if not exists runs (
    id text primary key, kind text not null, label text not null, status text not null,
    inputs jsonb, extract_assets boolean not null default false, force boolean not null default false,
    attempts integer not null default 0,
    started_at timestamptz not null default now(), finished_at timestamptz
);
alter table runs add column if not exists attempts integer not null default 0;
alter table runs add column if not exists lane text not null default 'ingest' check(lane in ('ingest','answer'));
alter table runs add column if not exists conversation_id text;
alter table runs add column if not exists request jsonb;
alter table runs add column if not exists result jsonb;
alter table runs add column if not exists stage text;
alter table runs add column if not exists progress jsonb;
alter table runs add column if not exists resume_at timestamptz;
alter table runs add column if not exists wait_reason text;
alter table runs add column if not exists pause_requested boolean not null default false;
alter table runs add column if not exists cancel_requested boolean not null default false;
alter table runs add column if not exists parent_id text;
alter table runs add column if not exists idempotency_key text unique;
alter table runs add column if not exists waiting_since timestamptz;
do $$ begin
    if not exists(select 1 from pg_constraint where conname='runs_status_check' and conrelid='runs'::regclass) then
        alter table runs drop constraint if exists document_jobs_status_check;
        alter table runs add constraint runs_status_check check(status in ('queued','running','waiting','paused','done','error','cancelled'));
    end if;
end $$;
drop index if exists document_jobs_one_active;
create index if not exists runs_lane_status on runs(lane,status,started_at);
update runs set kind='document_ingest' where kind in ('upload','path');
update runs set kind='document_reprocess' where kind='reprocess';
create table if not exists run_events (
    id bigserial primary key, job_id text not null references runs(id) on delete cascade,
    event jsonb not null
);
create index if not exists document_job_events_job on run_events(job_id,id);
create table if not exists run_items (
    run_id text not null references runs(id) on delete cascade, item_key text not null, document_id bigint,
    stage text, cursor jsonb, status text not null, attempts integer not null default 0, error_class text,
    updated_at timestamptz not null default now(), primary key(run_id,item_key)
);
create table if not exists conversations (
    id uuid primary key default gen_random_uuid(), title text not null default '', scope jsonb,
    created_at timestamptz not null default now(), updated_at timestamptz not null default now(),
    archived boolean not null default false
);
create table if not exists conversation_turns (
    id bigserial primary key, conversation_id uuid not null references conversations(id) on delete cascade,
    role text not null check(role in ('user','assistant')), content text not null, run_id text, result jsonb,
    created_at timestamptz not null default now()
);
create index if not exists conversation_turns_conversation on conversation_turns(conversation_id,id);
"""

_LIVE = ('queued', 'running', 'waiting')
UNKNOWN_POLL = timedelta(minutes=15)
UNKNOWN_WAIT_LIMIT = timedelta(hours=6)
_SUMMARY = """select j.id,j.kind,j.lane,j.label,j.status,j.wait_reason,j.parent_id,j.conversation_id,
    extract(epoch from j.resume_at)::float8 as resume_at,
    extract(epoch from j.started_at)::float8 as started_at,
    extract(epoch from j.finished_at)::float8 as finished_at,
    (select count(*) from run_events e where e.job_id=j.id) as event_count,
    (select e.event->>'message' from run_events e where e.job_id=j.id order by e.id desc limit 1) as last_message,
    (j.status in ('error','cancelled') and j.inputs is not null) as retryable
    from runs j"""


class JobBusy(ValueError):
    pass


class JobUnavailable(RuntimeError):
    pass


class RunQueueFull(RuntimeError):
    pass


class RunWaiting(BaseException):
    """Raised by a stage that must wait, such as a provider cooldown; the run continues at resume_at.

    A BaseException, so node-level `except Exception` fallbacks cannot turn a wait into a degraded answer.
    resume_at=None means the reset time is unknown: the run is polled every 15 minutes for up to 6 hours."""
    def __init__(self, resume_at, reason):
        super().__init__(reason)
        self.resume_at, self.reason = resume_at, reason


class _Paused(Exception):
    pass


class _Repeated(Exception):
    pass


# kind -> (lane, handler). A handler is `async def handler(row, emit) -> 'done' | 'error'`;
# `await emit(event, pausable=True)` marks an item boundary where a requested pause stops the run.
HANDLERS = {}


def register(kind, lane):
    def add(handler):
        HANDLERS[kind] = (lane, handler)
        return handler
    return add


@register('chat_turn', 'answer')
async def _chat_turn(row, emit):
    from app.workflows.chat import run_chat_turn
    return await run_chat_turn(row, emit)


@register('rca', 'answer')
async def _rca(row, emit):
    from app.workflows.rca import run_rca
    return await run_rca(row, emit)


@register('compliance', 'answer')
async def _compliance(row, emit):
    from app.workflows.compliance import run_compliance
    return await run_compliance(row, emit)


@register('records_import', 'ingest')
@register('connector_sync', 'ingest')
async def _sync_records(row, emit):
    from .connectors import run_sync
    return await run_sync(row, emit)


@register('asset_extraction', 'ingest')
async def _asset_extraction(row, emit):
    from .document_ingest import run_asset_extraction
    return await run_asset_extraction(row, emit)


async def queue_asset_extraction(pool, document_id, parent_run=None):
    """Queue one document's asset extraction run (WP-17); a repeat from the same upload run returns the same run."""
    async with pool.acquire() as conn:
        filename = await conn.fetchval("select filename from document_parses where id=$1", document_id)
        key = f"assets:{parent_run or uuid4().hex}:{document_id}"
        await conn.execute("""insert into runs(id,kind,lane,label,status,inputs,request,idempotency_key)
            values($1,'asset_extraction','ingest',$2,'queued','[]'::jsonb,$3::jsonb,$4) on conflict(idempotency_key) do nothing""",
            uuid4().hex, f"Assets: {filename}", json.dumps({"document_id": document_id}), key)
        return await conn.fetchval("select id from runs where idempotency_key=$1", key)


@register('document_reprocess', 'ingest')
@register('document_ingest', 'ingest')
async def _ingest_documents(row, emit):
    from .document_ingest import ingest_documents_events
    from .chat_budget import chat_budget
    notices = []
    def notify(step, message, **data):
        notices.append({'step': step, 'message': message, **data})
    from app.config import get_settings
    from .remote_parser import JOB_SECONDS
    inputs = json.loads(row["inputs"])
    items = [(i["system"], i["filename"], base64.b64decode(i["data"], validate=True)) for i in inputs]
    failed, finished = False, 0
    stall = getattr(get_settings(), 'upload_stall_seconds', 600)
    loop, watchdog = asyncio.get_running_loop(), None
    try:
        # Stage budgets are per document (WP-07); this guard covers only work outside them, such as graph publication.
        # Its deadline only stays finite: the stall watchdog below bounds progress. Background runs wait without a countdown.
        with chat_budget(row['id'], notify, persistent=True, max_wait=0, timeout=UNKNOWN_WAIT_LIMIT.total_seconds()):
            async with (
                asyncio.timeout(stall) as watchdog,
                aclosing(ingest_documents_events(items, extract_assets=row['extract_assets'], force=row['force'], run_id=row['id'])) as events,
            ):
                async for event in events:
                    while notices:
                        await emit(notices.pop(0))
                    failed |= event.get("step") in ("error", "doc_error")
                    # A resumed run re-reads its input and continues each document from its run_items cursor.
                    finished += event.get("step") in ("skip", "doc_error", "extracted")
                    await emit(event, pausable=event.get("step") in ("skip", "doc_error", "extracted") and finished < len(items))
                    # A remote Docling batch reports once, then may run for up to JOB_SECONDS.
                    watchdog.reschedule(loop.time() + stall + (JOB_SECONDS if event.get('step') == 'waiting_remote_parser' else 0))
    except TimeoutError:
        if watchdog is None or not watchdog.expired():
            raise
        raise RunWaiting(None, f'No upload progress for {stall} s; the run continues from its last completed step') from None
    finally:
        while notices:
            await emit(notices.pop(0))
    return "error" if failed else "done"


class RunRegistry:
    def __init__(self):
        self._pool = None
        self._owner = None
        self._worker = None
        self._active = {}
        self._lanes = {}
        self._wake = asyncio.Event()

    async def initialize(self, pool):
        from app.config import get_settings
        settings = get_settings()
        self._limits = {'ingest': 1, 'answer': getattr(settings, 'chat_max_concurrent_runs', 2)}
        self._max_queued = getattr(settings, 'runs_max_queued', 20)
        self._pool = pool
        self._owner = await pool.acquire()
        locked = False
        try:
            locked = await self._owner.fetchval("select pg_try_advisory_lock(hashtext('atlas:document-worker'))")
            if not locked:
                raise RuntimeError("Another Atlas upload worker is active; use one backend process")
            async with self._owner.transaction():
                await self._owner.execute(RUN_SQL)
                exhausted = await self._owner.fetch("update runs set status='error',finished_at=now() where status='running' and attempts>=3 returning id")
                for row in exhausted:
                    await self._owner.execute("insert into run_events(job_id,event) values($1,$2::jsonb)", row["id"], json.dumps({"step": "error", "message": "Restart recovery limit reached after three attempts; inspect the input and re-upload or reprocess manually"}))
                interrupted = await self._owner.fetch("update runs set status='queued' where status='running' returning id")
                for row in interrupted:
                    await self._owner.execute("insert into run_events(job_id,event) values($1,$2::jsonb)", row["id"], json.dumps({"step": "recovered", "message": "Resuming after a service restart; saved documents are deduplicated"}))
                await self._owner.execute("delete from runs where finished_at < now()-interval '30 days'")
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
            tasks = [t for t in (self._worker, *self._active.values()) if t]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            from .checkpoints import close_checkpointer
            await close_checkpointer()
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

    async def start(self, kind, label, items, *, extract_assets=False, force=False, idempotency_key=None, request=None, conversation=None):
        """conversation: {'id': existing id or None, 'scope': ...} adds the run as a user turn, in the same transaction."""
        if not self.healthy:
            raise JobUnavailable("Upload worker is unavailable; restart Atlas after checking database health")
        lane = HANDLERS[kind][0]
        inputs = [{"system": system, "filename": name, "data": base64.b64encode(data).decode("ascii")} for system, name, data in items]
        existing = "select id,status,label,conversation_id from runs where idempotency_key=$1"
        async with self._pool.acquire() as conn:
            if idempotency_key and (row := await conn.fetchrow(existing, idempotency_key)):
                return {"job_id": row["id"], "status": row["status"], "label": row["label"], "conversation_id": row["conversation_id"]}
            try:
                async with conn.transaction():
                    if await conn.fetchval("select count(*) from runs where lane=$1 and status='queued'", lane) >= self._max_queued:
                        raise RunQueueFull(f"The {lane} queue holds {self._max_queued} runs; wait for one to finish")
                    conversation_id = None
                    if conversation is not None:
                        scope = json.dumps(conversation.get('scope'))
                        if conversation.get('id'):
                            found = await conn.fetchval("update conversations set scope=$2::jsonb,updated_at=now() where id=$1::uuid and not archived returning id",
                                                        conversation['id'], scope)
                        else:
                            found = await conn.fetchval("insert into conversations(title,scope) values($1,$2::jsonb) returning id", label, scope)
                        if found is None:
                            raise LookupError("Conversation not found or archived")
                        conversation_id = str(found)
                    job_id = await conn.fetchval("""insert into runs(id,kind,lane,label,status,inputs,extract_assets,force,idempotency_key,request,conversation_id)
                        values($1,$2,$3,$4,'queued',$5::jsonb,$6,$7,$8,$9::jsonb,$10) on conflict(idempotency_key) do nothing returning id""",
                        uuid4().hex, kind, lane, label, json.dumps(inputs), extract_assets, force, idempotency_key,
                        None if request is None else json.dumps(request), conversation_id)
                    if job_id is None:
                        raise _Repeated
                    if conversation is not None:
                        await conn.execute("insert into conversation_turns(conversation_id,role,content,run_id) values($1::uuid,'user',$2,$3)",
                                           conversation_id, request['message'], job_id)
            except _Repeated:  # A concurrent repeat with the same key won the insert; this attempt rolled back.
                row = await conn.fetchrow(existing, idempotency_key)
                return {"job_id": row["id"], "status": row["status"], "label": row["label"], "conversation_id": row["conversation_id"]}
        self._wake.set()
        return {"job_id": job_id, "status": "queued", "label": label, "conversation_id": conversation_id}

    async def get(self, job_id):
        async with self._pool.acquire() as conn:
            return await conn.fetchrow("select id,status from runs where id=$1", job_id)

    async def retry(self, job_id, idempotency_key=None):
        """Explicitly copy a failed run; its original status/events remain immutable."""
        if not self.healthy:
            raise JobUnavailable("Upload worker is unavailable; restart Atlas after checking database health")
        async with self._pool.acquire() as conn, conn.transaction():
            if idempotency_key and (row := await conn.fetchrow("select id,status,label from runs where idempotency_key=$1", idempotency_key)):
                return {'job_id': row['id'], 'status': row['status'], 'label': row['label']}
            source = await conn.fetchrow("select status,inputs is not null as retained from runs where id=$1 for share", job_id)
            if source is None:
                return None
            if source['status'] not in ('error', 'cancelled') or not source['retained']:
                raise JobBusy("Only failed or cancelled jobs with retained inputs can be retried")
            if await conn.fetchval("select count(*) from runs where lane=(select lane from runs where id=$1) and status='queued'", job_id) >= self._max_queued:
                raise RunQueueFull(f"The queue holds {self._max_queued} runs; wait for one to finish")
            new_id = uuid4().hex
            row = await conn.fetchrow("""insert into runs(id,kind,lane,label,status,inputs,extract_assets,force,parent_id,idempotency_key,request,conversation_id)
                select $2,kind,lane,label,'queued',inputs,extract_assets,force,id,$3,request,conversation_id from runs where id=$1
                returning label""", job_id, new_id, idempotency_key)
            await conn.execute("insert into run_events(job_id,event) values($1,$2::jsonb)", new_id,
                json.dumps({'step': 'retry', 'message': 'Retrying retained input; the previous attempt remains available', 'previous_job_id': job_id}))
        self._wake.set()
        return {'job_id': new_id, 'status': 'queued', 'label': row['label']}

    async def list(self, *, lane=None, status=None, kind=None, run_id=None):
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(_SUMMARY + """ where ($1::text is null or j.lane=$1) and ($2::text is null or j.status=$2)
                and ($3::text is null or j.kind=$3) and ($4::text is null or j.id=$4) order by j.started_at desc limit 100""",
                lane, status, kind, run_id)
        return [dict(r) for r in rows]

    async def running(self):
        async with self._pool.acquire() as conn:
            return await conn.fetchval("select id from runs where lane='ingest' and status in ('queued','running','waiting') limit 1")

    async def _add(self, job_id, event):
        async with self._pool.acquire() as conn:
            await conn.execute("insert into run_events(job_id,event) values($1,$2::jsonb)", job_id, json.dumps(event))

    async def _control(self, sql, job_id, event):
        async with self._pool.acquire() as conn, conn.transaction():
            found = await conn.fetchval(sql, job_id)
            if found:
                await conn.execute("insert into run_events(job_id,event) values($1,$2::jsonb)", job_id, json.dumps(event))
        self._wake.set()
        return found

    async def cancel(self, job_id):
        found = await self._control("""update runs set status='cancelled',cancel_requested=true,finished_at=now()
            where id=$1 and status in ('queued','running','waiting','paused') returning id""", job_id,
            {"step": "cancelled", "message": "Run cancelled; originals already saved remain available"})
        if found and (task := self._active.get(job_id)):
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        return bool(found)

    async def pause(self, job_id):
        """Queued and waiting runs pause now; a running run stops after its current item."""
        found = await self._control("""update runs set pause_requested=true,
            status=case when status in ('queued','waiting') then 'paused' else status end
            where id=$1 and status in ('queued','running','waiting') returning status""", job_id,
            {"step": "pause_requested", "message": "Pause requested; the run stops after its current item"})
        return bool(found)

    async def resume(self, job_id):
        # Resuming continues the same attempt; the claim counts attempts only for queued runs.
        found = await self._control("""update runs set status='waiting',resume_at=now(),wait_reason='Resumed',pause_requested=false
            where id=$1 and status='paused' returning id""", job_id,
            {"step": "resumed", "message": "Resumed; saved documents are skipped"})
        return bool(found)

    async def _run(self, row):
        async def emit(event, pausable=False):
            await self._add(row['id'], event)
            if pausable and await self._pool.fetchval("select pause_requested from runs where id=$1", row['id']):
                raise _Paused
        try:
            handler = HANDLERS.get(row['kind'])
            if handler is None:
                raise LookupError(f"No handler is registered for run kind {row['kind']}")
            status = await handler[1](row, emit)
        except asyncio.CancelledError:
            raise  # Startup resumes interrupted work; explicit cancellation stays terminal.
        except _Paused:
            await self._add(row['id'], {'step': 'paused', 'message': 'Paused after the current item; resume continues and skips saved documents'})
            status = 'paused'
        except RunWaiting as wait:
            async with self._pool.acquire() as conn:
                # Unknown resets keep their first wait time; a known reset clears it.
                since = await conn.fetchval("""update runs set waiting_since=case when $2 then coalesce(waiting_since,now()) end
                    where id=$1 returning extract(epoch from now()-waiting_since)::float8""", row['id'], wait.resume_at is None)
            if since is not None and since >= UNKNOWN_WAIT_LIMIT.total_seconds():
                await self._add(row['id'], {'step': 'error', 'message': f'{wait.reason}. The wait passed 6 hours, so the run failed; inputs retained'})
                status = 'error'
            else:
                resume_at = wait.resume_at or datetime.now(timezone.utc) + UNKNOWN_POLL
                await self._add(row['id'], {'step': 'waiting', 'message': wait.reason, 'resume_at': resume_at.timestamp()})
                async with self._pool.acquire() as conn:
                    await conn.execute("update runs set status='waiting',resume_at=$2,wait_reason=$3 where id=$1 and status='running'",
                                       row['id'], resume_at, wait.reason)
                return
        except TimeoutError:
            await self._add(row['id'], {'step': 'error', 'message': 'Upload job reached its processing deadline; retained inputs and already saved originals remain available. Review the job before retrying explicitly.'})
            status = 'error'
        except Exception as exc:
            await self._add(row["id"], {"step": "error", "message": f"{'Ingestion' if row['lane'] == 'ingest' else 'Run'} failed ({type(exc).__name__}); inputs retained"})
            status = "error"
        async with self._pool.acquire() as conn:
            await conn.execute("""update runs set status=$2,pause_requested=false,
                finished_at=case when $2='paused' then null else now() end,
                inputs=case when $2='done' then null else inputs end where id=$1 and status='running'""", row["id"], status)

    def _finished(self, run_id, task):
        self._active.pop(run_id, None)
        self._lanes.pop(run_id, None)
        if not task.cancelled() and task.exception():
            logger.error('Run %s failed outside its handler (%s)', run_id, type(task.exception()).__name__)
        self._wake.set()

    async def _work(self):
        while True:
            self._wake.clear()
            for lane, limit in self._limits.items():
                while sum(active == lane for active in self._lanes.values()) < limit:
                    row = await self._owner.fetchrow("""update runs set status='running',resume_at=null,wait_reason=null,
                        attempts=attempts+(status='queued')::int
                        where id=(select id from runs where lane=$1 and (status='queued' or (status='waiting' and resume_at<=now()))
                                  order by started_at limit 1) returning *""", lane)
                    if not row:
                        break
                    task = asyncio.create_task(self._run(row), name=row["id"])
                    self._active[row["id"]], self._lanes[row["id"]] = task, lane
                    task.add_done_callback(partial(self._finished, row["id"]))
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=2)
            except asyncio.TimeoutError:
                pass

    async def events(self, job_id, after=0):
        """Yield (event id, event) after the given event id; heartbeats and the end marker have no id."""
        cursor, idle = after, 0
        while True:
            async with self._pool.acquire() as conn:
                async with conn.transaction(isolation="repeatable_read", readonly=True):
                    status = await conn.fetchval("select status from runs where id=$1", job_id)
                    rows = await conn.fetch("select id,event from run_events where job_id=$1 and id>$2 order by id", job_id, cursor)
            for row in rows:
                yield row["id"], json.loads(row["event"])
                cursor = row["id"]
            if status not in _LIVE:
                yield None, {"step": "_end", "message": "", "status": status or "missing"}
                return
            idle = 0 if rows else idle+1
            if idle >= 15:
                yield None, {"step": "heartbeat", "message": ""}
                idle = 0
            await asyncio.sleep(1)

    async def stream(self, job_id):
        async for _, event in self.events(job_id):
            yield event


registry = RunRegistry()
