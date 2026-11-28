"""Exact-key caches (D-08, WP-14). Offline: the test-only fake: provider answers; nothing reaches a hosted model."""
import asyncio
import inspect
import json
import os
from uuid import uuid4

import pytest

from app import config as app_config
from app.services import cache
from app.services.fake_model import FakeChatModel
from test_durable_answers import _client, _events, fake_models  # noqa: F401 - fake_models is a fixture

SESSION = [f'What does section {n} of the manual require for the inspection interval?' for n in range(1, 11)]


@pytest.fixture
def cached(fake_models, monkeypatch, tmp_path):
    monkeypatch.setenv('CACHE_ENABLED', 'true')
    monkeypatch.setattr(cache, 'PAGE_DIR', tmp_path / 'pages')
    app_config.get_settings.cache_clear()
    calls = []
    ainvoke, astream = FakeChatModel.ainvoke, FakeChatModel.astream
    async def invoke(self, messages, **kwargs):
        calls.append(kwargs['response_format']['json_schema']['name'])
        return await ainvoke(self, messages, **kwargs)
    async def stream(self, messages, **kwargs):
        calls.append('draft')
        async for chunk in astream(self, messages, **kwargs):
            yield chunk
    monkeypatch.setattr(FakeChatModel, 'ainvoke', invoke)
    monkeypatch.setattr(FakeChatModel, 'astream', stream)
    with _client() as client:
        client.portal.call(_clear)
        try:
            yield client, calls
        finally:
            client.portal.call(_clear)
    app_config.get_settings.cache_clear()


async def _clear():
    from app import db
    await db.get_pool().execute('delete from cache_entries')


def _ask(client, message, **body):
    response = client.post('/api/chat', json={'message': message, **body}, headers={'Idempotency-Key': 'cache-' + uuid4().hex})
    assert response.status_code == 200
    events = [e for _, e in _events(response.text)]
    return response.headers['X-Atlas-Run-Id'], response.headers['X-Atlas-Conversation-Id'], next(e for e in events if e['step'] == 'complete')['result']


def _session(client, calls):
    before, conversation, results = len(calls), None, []
    for question in SESSION:
        _, conversation, result = _ask(client, question, **({'conversation_id': conversation} if conversation else {}))
        results.append(result)
    return len(calls) - before, results


def test_replayed_session_reuses_labelled_answers_with_far_fewer_calls(cached):
    """WP-14 gate: a 10-question session replayed in a new conversation makes at least 80% fewer model calls."""
    client, calls = cached
    first_calls, first = _session(client, calls)
    second_calls, second = _session(client, calls)
    print(json.dumps({'questions': len(SESSION), 'first_calls': first_calls, 'second_calls': second_calls,
                      'reduction': 1 - second_calls / first_calls, 'identical_answers': [a['answer'] for a in first] == [b['answer'] for b in second],
                      'reused_labels': sum(bool(b.get('reused')) for b in second)}))
    assert first_calls >= 2 * len(SESSION) and second_calls <= 0.2 * first_calls
    assert [a['answer'] for a in first] == [b['answer'] for b in second]
    assert all(not a.get('reused') for a in first)
    # A reused answer is labelled with the run and time it came from.
    assert [b['reused']['run_id'] for b in second] == [a['run_id'] for a in first] and all(b['reused']['at'] for b in second)
    summary = client.get('/api/metrics/summary?hours=1').json()
    answer = next(row for row in summary['cache'] if row['namespace'] == 'answer')
    assert answer['hits'] >= len(SESSION) and 0 < answer['hit_rate'] < 1


def test_fresh_request_reads_no_cache_and_evaluation_defaults_to_fresh(cached):
    client, calls = cached
    question = 'What is the inspection interval?'
    first_id, _, _ = _ask(client, question)
    _, _, reused = _ask(client, question)
    assert reused['reused']['run_id'] == first_id
    before = len(calls)
    _, _, again = _ask(client, question, fresh=True)  # "Ask again"
    assert 'reused' not in again and calls[before:].count('draft') == 1 and 'Intent' in calls[before:]
    import evaluate
    assert inspect.signature(evaluate.run).parameters['use_cache'].default is False
    assert "'fresh': not use_cache" in inspect.getsource(evaluate.run)


def test_keys_change_with_model_prompt_and_document_revision(cached, monkeypatch):
    client, calls = cached
    question = 'What is the inspection interval?'
    pool_call = client.portal.call
    async def add_document():
        from app import db
        return await db.get_pool().fetchval("""insert into document_parses(system,filename,sha256,parser,page_count,parsed,status,processed_at)
            values('cache-test','m.pdf',$1,'native',1,'{"raw":{"index_version":"i1"}}','processed',now()) returning id""", uuid4().hex)
    document = pool_call(add_document)
    try:
        _ask(client, question, document_ids=[document])
        assert _ask(client, question, document_ids=[document])[2].get('reused')
        async def reprocess():  # What a reprocess records (mark_processed), with the same bytes.
            from app import db
            await db.get_pool().execute("update document_parses set processed_at=now()+interval '1 second' where id=$1", document)
        pool_call(reprocess)
        assert not _ask(client, question, document_ids=[document])[2].get('reused')
        assert _ask(client, question, document_ids=[document])[2].get('reused')
        from app.workflows import chat
        monkeypatch.setattr(chat, 'PROMPT_VERSIONS', {**chat.PROMPT_VERSIONS, 'draft': 'changed'})
        assert not _ask(client, question, document_ids=[document])[2].get('reused')
        os.environ['CHAT_MODEL_CHAIN'] = 'fake:other-answer'  # fake_models restores the chain; monkeypatch would undo after it.
        app_config.get_settings.cache_clear()
        assert not _ask(client, question, document_ids=[document])[2].get('reused')
        monkeypatch.setenv('CHUNKING_VERSION', 'structure-2')
        app_config.get_settings.cache_clear()
        assert not _ask(client, question, document_ids=[document])[2].get('reused')
    finally:
        os.environ['CHAT_MODEL_CHAIN'] = 'fake:test-answer'
        async def remove():
            from app import db
            await db.get_pool().execute('delete from document_parses where id=$1', document)
        pool_call(remove)


def test_failures_are_never_cached(cached, monkeypatch):
    client, calls = cached
    async def broken(self, messages, **kwargs):
        raise ConnectionError('provider down')
        yield  # pragma: no cover
    monkeypatch.setattr(FakeChatModel, 'astream', broken)
    _, _, result = _ask(client, 'What is the inspection interval?')
    assert result['answer_mode'] == 'source_excerpts'
    async def namespaces():
        from app import db
        return {r['namespace'] for r in await db.get_pool().fetch('select distinct namespace from cache_entries')}
    assert 'answer' not in client.portal.call(namespaces)
    async def failed_topic(self, messages, **kwargs):
        raise ConnectionError('provider down')
    monkeypatch.setattr(FakeChatModel, 'ainvoke', failed_topic)
    client.portal.call(_clear)
    _ask(client, 'What is the replacement torque?')
    assert client.portal.call(namespaces) == set()


def test_failed_query_embedding_is_not_stored(monkeypatch):
    from app.workflows import retrieval
    stored = []
    async def miss(namespace, key_hash):
        return None
    async def put(namespace, key_hash, value, meta=None):
        stored.append(value)
    monkeypatch.setattr(cache, 'get', miss)
    monkeypatch.setattr(cache, 'put', put)
    class Unavailable:
        def embed_query(self, text):
            return None
    monkeypatch.setattr(retrieval, 'get_embedding_client', lambda: Unavailable())
    assert asyncio.run(retrieval._query_vector('torque')) is None and stored == []


def test_page_render_cache_evicts_least_recently_used(monkeypatch, tmp_path):
    monkeypatch.setenv('CACHE_ENABLED', 'true')
    monkeypatch.setenv('PAGE_CACHE_MAX_MB', '1')
    app_config.get_settings.cache_clear()
    monkeypatch.setattr(cache, 'PAGE_DIR', tmp_path)
    try:
        page = [{'physical_page': 1, 'data': 'x' * 400_000}]
        cache.page_put('a', page)
        cache.page_put('b', page)
        os.utime(tmp_path / 'a.json', (1, 1))
        os.utime(tmp_path / 'b.json', (2, 2))
        assert asyncio.run(cache.page_get('a')) == page  # A hit makes "a" the most recent.
        cache.page_put('c', page)  # 1.2 MB is over the 1 MB cap: the least recently used, "b", goes.
        assert sorted(p.stem for p in tmp_path.glob('*.json')) == ['a', 'c'] and cache.page_cache_bytes() <= 1024**2
    finally:
        app_config.get_settings.cache_clear()


def test_answer_key_covers_the_scope_rubrics():
    from app.workflows import chat, rubrics
    with open(chat.__file__, 'rb') as source, open(rubrics.__file__, 'rb') as scopes:
        chat_bytes, rubric_bytes = source.read(), scopes.read()
    assert chat._CHAT_SOURCE == chat._source_fingerprint(chat_bytes, rubric_bytes)
    line = rubrics.ASK_SCOPE.encode()
    assert line in rubric_bytes
    assert chat._source_fingerprint(chat_bytes, rubric_bytes.replace(line, line + b' Changed.')) != chat._CHAT_SOURCE


def test_component_diagnostic_uses_existing_chat_names():
    import re
    import evaluate_components
    from app.workflows import chat, rubrics
    source = inspect.getsource(evaluate_components)
    for module, name in re.findall(r'\b(chat|rubrics)\.([A-Za-z_]\w*)', source):
        assert hasattr({'chat': chat, 'rubrics': rubrics}[module], name), f'{module}.{name}'