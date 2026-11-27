"""Shared plumbing for the LangGraph read-path workflows.

- ``emit`` streams a human-readable status event from inside a graph node via
  LangGraph's custom stream writer (the "real interim status" the ui-ux steering
  requires). Outside a streaming run (e.g. tests using ``invoke``) it is a no-op.
- ``stream_graph`` runs a compiled graph and yields SSE-formatted status lines,
  forwarding every custom event a node emits.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from functools import wraps
from typing import Any

from langgraph.graph.state import CompiledStateGraph


def emit(step: str, message: str, **extra: Any) -> None:
    """Emit a status event to the SSE stream, if running under a stream."""
    try:
        from langgraph.config import get_stream_writer

        writer = get_stream_writer()
    except Exception:
        writer = None
    if writer is not None:
        writer({"step": step, "message": message, **extra})


def sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def durable() -> bool:
    """Whether the running graph is checkpointed (a background run's thread)."""
    from langgraph.config import get_config
    try:
        return 'thread_id' in get_config().get('configurable', {})
    except RuntimeError:
        return False


def pooled(node):
    """Checkpointed state never holds a connection: acquire one per node. Direct callers and tests may pass `conn`."""
    @wraps(node)
    async def run(state):
        if state.get('conn') is not None:
            return await node(state)
        from app.db import get_pool
        async with get_pool().acquire() as conn, conn.transaction(isolation='repeatable_read'):
            return await node({**state, 'conn': conn})
    return run


async def run_durable(row, emit_event, events) -> str:
    """Emit a workflow's events to its run under the run's persistent budget; an error event fails the run.

    Restart recovery keeps the ledger usage of earlier attempts (persistent budget), as uploads do.
    """
    from contextlib import aclosing
    import asyncio
    from app.services.chat_budget import ChatBudgetExceeded, chat_budget
    notices, failed = [], False
    def notify(step, message, **data):
        notices.append({'step': step, 'message': message, 'run_id': row['id'], **data})
    from app.config import get_settings
    with chat_budget(row['id'], notify, persistent=True, max_wait=get_settings().chat_max_wait_seconds) as allowance:
        try:
            async with asyncio.timeout_at(allowance['deadline']), aclosing(events) as stream:
                async for event in stream:
                    while notices:
                        await emit_event(notices.pop(0))
                    failed |= event.get('step') == 'error'
                    await emit_event(event)
        except (ChatBudgetExceeded, TimeoutError) as error:
            failed = True
            notify('error', str(error) if isinstance(error, ChatBudgetExceeded) else 'The operation timed out. Saved sources remain available; an already sent provider request may still consume quota.', error_type=type(error).__name__)
        finally:
            while notices:
                await emit_event(notices.pop(0))
    return 'error' if failed else 'done'


async def stream_graph(
    graph: CompiledStateGraph, state: dict[str, Any]
) -> AsyncIterator[str]:
    """Run a graph and forward each node's custom status events as SSE lines."""
    async for chunk in graph.astream(state, stream_mode="custom"):
        yield sse(chunk)
