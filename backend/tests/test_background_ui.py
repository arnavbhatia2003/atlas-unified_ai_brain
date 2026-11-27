"""API fields the background-run UI reads (WP-05): run headers, conversation runs, partial availability.

Offline: the test-only fake: provider answers; nothing is sent to a hosted model.
"""
import asyncio
import time
from functools import partial
from uuid import uuid4

from test_durable_answers import _client, _events, fake_models  # noqa: F401 - fake_models is a fixture


def test_browser_can_read_run_headers_and_follow_a_retried_turn(fake_models, monkeypatch):
    from app.config import get_settings
    with _client() as client:
        response = client.post('/api/chat', json={'message': 'What is the inspection interval?'},
                               headers={'Origin': get_settings().allowed_origins[0]})
        # CORS must expose the IDs, or a browser cannot reattach to the run it started.
        exposed = response.headers['access-control-expose-headers'].lower()
        assert 'x-atlas-run-id' in exposed and 'x-atlas-conversation-id' in exposed
        run_id, conversation = response.headers['X-Atlas-Run-Id'], response.headers['X-Atlas-Conversation-Id']
        assert client.get(f'/api/runs/{run_id}').json()['conversation_id'] == conversation
        stored = client.get(f'/api/conversations/{conversation}').json()
        assert stored['runs'] == [{'id': run_id, 'status': 'done', 'parent_id': None}]
        monkeypatch.setenv('ATLAS_FAKE_MODEL_DELAY_SECONDS', '5')  # Slow enough to cancel mid-turn.
        # Start the turn on the app's loop without tailing it, so it can be cancelled mid-turn.
        from app.api import routes
        cancelled = client.portal.call(partial(routes.job_registry.start, 'chat_turn', 'second', [], request={'message': 'And how is it recorded?'},
                                               conversation={'id': conversation, 'scope': {}}))['job_id']
        assert client.post(f'/api/runs/{cancelled}/cancel').json() == {'ok': True}
        monkeypatch.setenv('ATLAS_FAKE_MODEL_DELAY_SECONDS', '0')
        retried = client.post(f'/api/runs/{cancelled}/retry').json()['job_id']
        # A retry adds no user turn; the client follows the turn's run to its latest linked run.
        runs = client.get(f'/api/conversations/{conversation}').json()['runs']
        assert [(r['id'], r['parent_id']) for r in runs] == [(run_id, None), (cancelled, None), (retried, cancelled)]


def test_document_list_reports_keyword_and_semantic_coverage():
    async def scenario():
        from app import db
        from app.api import routes
        pool = await db.init_pool()
        try:
            async with pool.acquire() as conn:
                doc = await conn.fetchval("insert into document_parses(system,filename,sha256,parsed) values('coverage','partial.pdf',$1,'{}') returning id", uuid4().hex * 2)
                await conn.executemany("insert into document_chunks(document_id,chunk_index,page,text) values($1,$2,1,'Inspect the seal.')", [(doc, i) for i in range(3)])
                await conn.execute("update document_chunks set embedding=array_fill(0.01::real, array[2048])::vector where document_id=$1 and chunk_index=0", doc)
            try:
                found = next(d for d in await routes.list_documents() if d['id'] == doc)
                assert (found['indexed_passages'], found['embedded_passages']) == (3, 1)
            finally:
                async with pool.acquire() as conn:
                    await conn.execute('delete from document_chunks where document_id=$1', doc)
                    await conn.execute('delete from document_parses where id=$1', doc)
        finally:
            await db.close_pool()
    asyncio.run(scenario())


def test_fake_model_delay_makes_a_turn_slow_enough_to_interrupt(monkeypatch):
    from app.services.fake_model import FakeChatModel
    monkeypatch.setenv('ATLAS_FAKE_MODEL_DELAY_SECONDS', '0.2')
    started = time.perf_counter()
    asyncio.run(FakeChatModel('t').ainvoke([]))
    assert time.perf_counter() - started >= 0.2
