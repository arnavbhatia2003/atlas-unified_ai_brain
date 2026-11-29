"""LangGraph checkpoints for durable chat, RCA and compliance runs (D-03); thread_id is the run ID.

Atlas runs the pinned langgraph-checkpoint-postgres package's PostgresSaver in worker threads, on its own psycopg
pool. AsyncPostgresSaver needs psycopg's async mode, which refuses Windows' Proactor event loop, and Atlas needs
that loop for its page-rendering and remote-parser subprocesses. Tables come from `manage.py upgrade`, not requests.
"""
from __future__ import annotations

import asyncio

from langgraph.checkpoint.postgres import PostgresSaver


class ThreadedPostgresSaver(PostgresSaver):
    async def aget_tuple(self, config):
        return await asyncio.to_thread(self.get_tuple, config)

    async def alist(self, config, *, filter=None, before=None, limit=None):
        for item in await asyncio.to_thread(lambda: list(self.list(config, filter=filter, before=before, limit=limit))):
            yield item

    async def aput(self, config, checkpoint, metadata, new_versions):
        return await asyncio.to_thread(self.put, config, checkpoint, metadata, new_versions)

    async def aput_writes(self, config, writes, task_id, task_path=''):
        return await asyncio.to_thread(self.put_writes, config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id):
        return await asyncio.to_thread(self.delete_thread, thread_id)

    async def aget_delta_channel_history(self, *args, **kwargs):
        return await asyncio.to_thread(self.get_delta_channel_history, *args, **kwargs)


_saver = None


def _pool(size):
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
    from app.config import get_settings
    return ConnectionPool(get_settings().database_url, min_size=1, max_size=size, open=True,
                          kwargs={'autocommit': True, 'prepare_threshold': 0, 'row_factory': dict_row})


async def get_checkpointer():
    """The process checkpointer; its pool fits the answer lane plus one resume lookup."""
    global _saver
    if _saver is None:
        from app.config import get_settings
        pool = await asyncio.to_thread(_pool, getattr(get_settings(), 'chat_max_concurrent_runs', 2) + 1)
        _saver = ThreadedPostgresSaver(pool)
    return _saver


async def close_checkpointer():
    global _saver
    if _saver is not None:
        saver, _saver = _saver, None
        await asyncio.to_thread(saver.conn.close)


async def prune_checkpoints(conn, older_than_days):
    """Delete checkpoint threads of runs finished more than `older_than_days` ago (WP-21); returns the thread count.

    Runs, stages and events stay. A thread whose run row is gone belongs to a run the startup prune already removed
    (finished over 30 days ago), so it goes too. Unfinished and recent runs keep their threads for resumption."""
    async with conn.transaction():
        threads = [r['thread_id'] for r in await conn.fetch("""select distinct c.thread_id from checkpoints c
            where not exists(select 1 from runs r where r.id=c.thread_id
                             and (r.finished_at is null or r.finished_at >= now() - make_interval(days => $1)))""", older_than_days)]
        for table in ('checkpoint_writes', 'checkpoint_blobs', 'checkpoints'):
            await conn.execute(f'delete from {table} where thread_id = any($1::text[])', threads)
    return len(threads)


def setup_checkpoints(database_url):
    """Create or migrate the checkpoint tables (manage.py upgrade)."""
    from psycopg import Connection
    from psycopg.rows import dict_row
    with Connection.connect(database_url, autocommit=True, prepare_threshold=0, row_factory=dict_row) as conn:
        PostgresSaver(conn).setup()
