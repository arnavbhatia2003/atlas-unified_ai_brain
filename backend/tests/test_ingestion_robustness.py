"""Ingestion robustness (WP-07): stage cursors, waiting embeddings, originals storage and clear file failures. Offline."""
import asyncio
import base64
import io
import json
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest

from app.config import get_settings
from app.services import chat_budget as budget
from app.services.document_jobs import RunRegistry
from app.services.documents import sha256_of
from test_document_qa import pdf_bytes


def _encrypted_pdf():
    # Standard security handler whose /U does not match the empty password, so PDFium asks for a password.
    h = '11' * 32
    return pdf_bytes(['Locked page']).replace(b'/Root 1 0 R >>', (
        f'/Root 1 0 R /Encrypt << /Filter /Standard /V 1 /R 2 /O <{h}> /U <{h}> /P -4 >> /ID [<{h[:32]}><{h[:32]}>] >>').encode())


def _unique(data, tag):
    return data + b'\n% ' + tag.encode()


@pytest.fixture
def ingest(monkeypatch):
    """A test pool, a durable run row, test embeddings and cleanup of everything the run created."""
    from app import db
    from app.services import embeddings, rate_limit
    @asynccontextmanager
    async def environment(items, embed=None, batch_size=50):
        monkeypatch.setenv('DOCLING_ENABLED', 'false')
        monkeypatch.setenv('EMBEDDINGS_ENABLED', 'true' if embed else 'false')
        model = 'wp07-embed-' + uuid4().hex[:8]
        monkeypatch.setenv('EMBEDDING_MODEL', model)
        get_settings.cache_clear()  # Settings are cached per process; read this test's environment.
        pool = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=8)
        monkeypatch.setattr(db, 'get_pool', lambda: pool)
        monkeypatch.setattr(budget, 'get_pool', lambda: pool)
        monkeypatch.setattr(rate_limit, 'get_rate_limiter', lambda: SimpleNamespace(acquire=lambda **k: True))
        client = embeddings.EmbeddingClient(model)
        client._embedder = SimpleNamespace(max_batch_size=batch_size, embed_documents=embed)
        monkeypatch.setattr(embeddings, 'get_embedding_client', lambda: client)
        registry = RunRegistry()
        registry._pool = pool
        run_id = 'wp07-' + uuid4().hex
        inputs = json.dumps([{'system': s, 'filename': f, 'data': base64.b64encode(d).decode()} for s, f, d in items])
        row = await pool.fetchrow("insert into runs(id,kind,label,status,inputs) values($1,'document_ingest',$2,'running',$3::jsonb) returning *",
                                  run_id, 'WP-07 ' + run_id, inputs)
        try:
            yield SimpleNamespace(pool=pool, registry=registry, row=row, client=client, model=model)
        finally:
            shas = [sha256_of(d) for _, _, d in items]
            await pool.execute('delete from document_parses where sha256=any($1::text[])', shas)
            await pool.execute('delete from connectors where name=any($1::text[])', [s for s, _, _ in items])
            await pool.execute('delete from chat_model_attempts where run_id=$1 or model=$2', run_id, model)
            await pool.execute('delete from run_stages where run_id=$1', run_id)
            await pool.execute('delete from runs where id=$1', run_id)
            await pool.close()
            get_settings.cache_clear()
    return environment


async def _rerun(env):
    """What the worker does after a restart or at resume_at: claim the same run again."""
    row = await env.pool.fetchrow("update runs set status='running' where id=$1 returning *", env.row['id'])
    await env.registry._run(row)


def _vectors(texts):
    return [[1.0] + [0.0] * 2047 for _ in texts]


def test_restart_mid_embedding_resumes_from_the_batch_cursor(ingest, monkeypatch):
    from app.services import document_ingest
    tag = uuid4().hex
    data = _unique(pdf_bytes([f'Page {i}: the inspection interval is {i} days.' for i in range(1, 121)]), tag)
    parses, calls = [], []
    real = document_ingest._staged_parse
    async def counted(*args):
        parses.append(args[1])
        return await real(*args)
    monkeypatch.setattr(document_ingest, '_staged_parse', counted)
    def embed(texts):
        calls.append(len(texts))
        if len(calls) == 2:
            raise asyncio.CancelledError  # The process stops during the second batch.
        return _vectors(texts)
    async def scenario():
        async with ingest([('wp07-restart-' + tag, 'long.pdf', data)], embed) as env:
            with pytest.raises(asyncio.CancelledError):
                await env.registry._run(env.row)
            doc = await env.pool.fetchrow('select id,status from document_parses where sha256=$1', sha256_of(data))
            assert doc['status'] == 'parsed'
            assert await env.pool.fetchval('select count(*) from document_chunks where document_id=$1 and embedding is not null', doc['id']) == 50
            item = await env.pool.fetchrow('select stage,cursor from run_items where run_id=$1', env.row['id'])
            assert item['stage'] == 'embed' and json.loads(item['cursor']) == {'embedded': 50, 'total': 120}
            await _rerun(env)
            assert calls == [50, 50, 50, 20]  # The restart re-sent only the unfinished batch.
            assert parses == ['long.pdf']  # Parsing and the durable save were not repeated.
            assert await env.pool.fetchval('select status from runs where id=$1', env.row['id']) == 'done'
            assert await env.pool.fetchval('select status from document_parses where id=$1', doc['id']) == 'processed'
            item = await env.pool.fetchrow('select stage,status,cursor from run_items where run_id=$1', env.row['id'])
            assert (item['stage'], item['status']) == ('done', 'done')
            assert await env.pool.fetchval('select count(*) from document_chunks where document_id=$1 and embedding is not null', doc['id']) == 120
            events = [json.loads(e) for e in await env.pool.fetchval("select array_agg(event order by id) from run_events where job_id=$1", env.row['id'])]
            assert any(e['step'] == 'resumed' for e in events) and any(e['step'] == 'embedding' and e['message'].endswith('120 of 120 passages') for e in events)
    asyncio.run(scenario())


def test_two_queued_uploads_run_in_order_with_separate_cursors_and_budgets(ingest):
    import threading
    tag = uuid4().hex
    first = _unique(pdf_bytes([f'First manual page {i}: torque {i} Nm.' for i in range(1, 51)]), tag)
    second = _unique(pdf_bytes([f'Second manual page {i}: pressure {i} bar.' for i in range(1, 51)]), tag)
    release, calls = threading.Event(), []
    def embed(texts):
        calls.append('First' if 'First manual' in texts[0] else 'Second')
        if len(calls) == 1:
            release.wait(10)  # Hold the first run inside its embedding stage.
        return _vectors(texts)
    async def scenario():
        # 50 passages in batches of 25 use exactly the ceil(50/50) x 2 = 2 call budget, so any sharing between runs would refuse.
        async with ingest([('wp07-q1-' + tag, 'first.pdf', first), ('wp07-q2-' + tag, 'second.pdf', second)], embed, batch_size=25) as env:
            await env.pool.execute("update runs set status='done' where id=$1", env.row['id'])  # The fixture row is not part of this queue.
            await env.registry.initialize(env.pool)
            run_ids = []
            try:
                a = await env.registry.start('document_ingest', 'WP-07 queue A ' + tag, [('wp07-q1-' + tag, 'first.pdf', first)])
                # The second upload repeats the first manual with reprocessing, so both runs embed the same embed:<sha> item.
                b = await env.registry.start('document_ingest', 'WP-07 queue B ' + tag, [('wp07-q2-' + tag, 'second.pdf', second),
                                                                                        ('wp07-q1-' + tag, 'first.pdf', first)], force=True)
                run_ids = [a['job_id'], b['job_id']]
                async with asyncio.timeout(10):
                    while not calls:
                        await asyncio.sleep(0.05)
                await asyncio.sleep(0.3)  # The ingest lane would claim B within this window if it over-admitted.
                assert [await env.pool.fetchval('select status from runs where id=$1', r) for r in run_ids] == ['running', 'queued']
                release.set()
                async with asyncio.timeout(30):
                    while await env.pool.fetchval("select count(*) from runs where id=any($1::text[]) and status in ('queued','running')", run_ids):
                        await asyncio.sleep(0.1)
                assert [await env.pool.fetchval('select status from runs where id=$1', r) for r in run_ids] == ['done', 'done']
                assert calls == ['First', 'First', 'Second', 'Second', 'First', 'First']  # A finished before B started.
                items = {r: sorted((i['item_key'], i['stage'], i['status']) for i in await env.pool.fetch(
                    'select item_key,stage,status from run_items where run_id=$1', r)) for r in run_ids}
                assert items[a['job_id']] == [(sha256_of(first), 'done', 'done')]
                assert items[b['job_id']] == sorted([(sha256_of(first), 'done', 'done'), (sha256_of(second), 'done', 'done')])
                ledger = {r: sorted((x['item'], x['n']) for x in await env.pool.fetch(
                    "select item,count(*) n from chat_model_attempts where run_id=$1 and item like 'embed:%' group by item", r)) for r in run_ids}
                assert ledger[a['job_id']] == [('embed:' + sha256_of(first), 2)]
                assert ledger[b['job_id']] == sorted([('embed:' + sha256_of(first), 2), ('embed:' + sha256_of(second), 2)])
            finally:
                release.set()
                await env.registry.close()
                await env.pool.execute('delete from chat_model_attempts where run_id=any($1::text[])', run_ids)
                await env.pool.execute('delete from runs where id=any($1::text[])', run_ids)
    asyncio.run(scenario())


def test_embedding_429_sets_waiting_then_resumes(ingest):
    tag = uuid4().hex
    data = _unique(pdf_bytes(['The relief valve opens at 12 bar.']), tag)
    calls = []
    def embed(texts):
        calls.append(len(texts))
        if len(calls) == 1:
            error = RuntimeError('rate limited')
            error.response = SimpleNamespace(status_code=429, headers={'Retry-After': '2'})
            raise error
        return _vectors(texts)
    async def scenario():
        async with ingest([('wp07-429-' + tag, 'valve.pdf', data)], embed) as env:
            await env.registry._run(env.row)
            run = await env.pool.fetchrow('select status,resume_at,wait_reason from runs where id=$1', env.row['id'])
            assert run['status'] == 'waiting' and 'Semantic indexing paused' in run['wait_reason']
            assert 0 < (run['resume_at'] - datetime.now(timezone.utc)).total_seconds() <= 3  # Retry-After, not a fixed poll.
            doc = await env.pool.fetchrow('select status,parsed from document_parses where sha256=$1', sha256_of(data))
            assert doc['status'] == 'parsed' and json.loads(doc['parsed'])['raw']['semantic_index'] == 'incomplete'
            await asyncio.sleep(max(0, (run['resume_at'] - datetime.now(timezone.utc)).total_seconds()) + 0.2)
            env.client._retry_at = 0  # The client's local 10 s back-off is shorter than a real resume interval.
            await _rerun(env)
            assert calls == [1, 1]
            assert await env.pool.fetchval('select status from runs where id=$1', env.row['id']) == 'done'
            attempts = [r['provider_status'] for r in await env.pool.fetch(
                'select provider_status from chat_model_attempts where run_id=$1 and item like $2 order by id', env.row['id'], 'embed:%')]
            assert attempts == [429, None]
    asyncio.run(scenario())


def test_embedding_budget_refusal_finishes_keyword_only_keeps_custody_and_survives_restart(ingest):
    tag = uuid4().hex
    data = _unique(pdf_bytes(['Gauge reads 4 V at rest.']), tag)
    calls = []
    def embed(texts):
        calls.append(texts)
        return _vectors(texts)
    async def scenario():
        async with ingest([('wp07-budget-' + tag, 'gauge.pdf', data)], embed) as env:
            # One passage allows ceil(1/50) x 2 + 2 x 1 = 4 calls; all were already used by an earlier attempt of this run.
            # A spent budget never resets, so the upload finishes keyword-only instead of blocking the lane (30 Nov).
            await env.pool.execute("""insert into chat_model_attempts(run_id,model,status,reserved_tokens,provider,kind,item,pending)
                select $1,$2,'succeeded',10,'nvidia','embedding',$3,false from generate_series(1,4)""", env.row['id'], env.model, 'embed:' + sha256_of(data))
            for _ in range(1):  # The retained stage allowance is already spent; no new call is sent.
                await _rerun(env)
                run = await env.pool.fetchrow('select status,wait_reason,inputs from runs where id=$1', env.row['id'])
                assert run['status'] == 'done'  # A finished job clears its inputs; the original is checked below.
            assert calls == []
            doc = await env.pool.fetchrow('select id,status,parsed from document_parses where sha256=$1', sha256_of(data))
            raw = json.loads(doc['parsed'])['raw']
            assert raw['semantic_index'] == 'incomplete'
            assert 'original_pdf_b64' not in raw and 'original_image_b64' not in raw
            original = await env.pool.fetchrow('select sha256,mime,size,bytes from document_originals where document_id=$1', doc['id'])
            assert bytes(original['bytes']) == data and original['sha256'] == sha256_of(data) and original['size'] == len(data) and original['mime'] == 'application/pdf'
            assert await env.pool.fetchval('select count(*) from document_chunks where document_id=$1', doc['id']) == 1
    asyncio.run(scenario())


def test_same_pdf_is_reused_and_reprocessed_only_on_request(ingest, monkeypatch):
    from app.services import document_ingest
    from app.services.document_ingest import ingest_documents_events
    tag = uuid4().hex
    data = _unique(pdf_bytes(['Torque the flange bolts to 40 Nm.']), tag)
    parses = []
    real = document_ingest._staged_parse
    async def counted(*args):
        parses.append(args[1])
        return await real(*args)
    monkeypatch.setattr(document_ingest, '_staged_parse', counted)
    async def scenario():
        async with ingest([('wp07-dedupe-' + tag, 'flange.pdf', data)]) as env:
            item = [('wp07-dedupe-' + tag, 'flange.pdf', data)]
            first = [e['step'] async for e in ingest_documents_events(item)]
            again = [e['step'] async for e in ingest_documents_events([('other name', 'copy.pdf', data)])]
            assert 'extracted' in first and 'skip' in again and parses == ['flange.pdf']
            assert await env.pool.fetchval('select count(*) from document_parses where sha256=$1', sha256_of(data)) == 1
            forced = [e['step'] async for e in ingest_documents_events(item, force=True)]
            assert 'extracted' in forced and parses == ['flange.pdf', 'flange.pdf']
    asyncio.run(scenario())


def _png(width, height):
    from PIL import Image
    stream = io.BytesIO()
    Image.new('L', (width, height), 255).save(stream, format='PNG')
    return stream.getvalue()


def test_bad_files_fail_with_their_reason_and_the_others_continue(ingest):
    from app.services.document_ingest import ingest_documents_events
    tag = uuid4().hex
    good = _unique(pdf_bytes(['Inspection interval: 17 days.']), tag)
    bad = [
        ('encrypted.pdf', _unique(_encrypted_pdf(), tag), 'password-protected (encrypted)'),
        ('truncated.pdf', good[:len(good) // 3], 'not a readable PDF (corrupt or truncated)'),
        ('huge.pdf', _unique(pdf_bytes([''] * 1001), tag), '1,001 pages; the limit is 1,000 pages'),
        ('photo.png', _png(5000, 4001), '20.0 megapixels; the limit is 20 megapixels'),
    ]
    items = [(f'wp07-bad-{i}-{tag}', name, data) for i, (name, data, _) in enumerate(bad)] + [('wp07-good-' + tag, 'good.pdf', good)]
    async def scenario():
        async with ingest(items) as env:
            events = [e async for e in ingest_documents_events(items)]
            errors = {e['filename']: e['message'] for e in events if e['step'] == 'doc_error'}
            for name, _, reason in bad:
                assert reason in errors[name]
            assert any(e['step'] == 'extracted' and e['filename'] == 'good.pdf' for e in events)
            assert events[-1]['step'] == 'error' and '4 file(s) failed' in events[-1]['message']
            assert await env.pool.fetchval('select status from document_parses where sha256=$1', sha256_of(good)) == 'processed'
    asyncio.run(scenario())


def test_originals_migration_round_trip_keeps_hashes(monkeypatch):
    from app.services.document_ingest import migrate_originals
    tag = uuid4().hex
    pdf, image = _unique(pdf_bytes(['Migrated page']), tag), _png(10, 10) + tag.encode()
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url)
        tx = conn.transaction()
        await tx.start()
        try:
            rows = {}
            for name, raw, sha in (
                    ('pdf', {'original_pdf_b64': base64.b64encode(pdf).decode(), 'pages': 1}, sha256_of(pdf)),
                    ('image', {'original_image_b64': base64.b64encode(image).decode(), 'original_pdf_b64': base64.b64encode(b'%PDF-view').decode(),
                               'source_mime': 'image/png'}, sha256_of(image)),
                    ('mismatch', {'original_pdf_b64': base64.b64encode(b'%PDF-other').decode()}, 'f' * 64)):
                rows[name] = await conn.fetchval("insert into document_parses(system,filename,sha256,parsed) values($1,$2,$3,$4::jsonb) returning id",
                                                 f'wp07-mig-{name}-{tag}', name, sha, json.dumps({'raw': raw, 'chunks': []}))
            first = await migrate_originals(conn)
            assert first['moved'] >= 2 and first['hash_mismatch'] >= 1
            for name, data, mime in (('pdf', pdf, 'application/pdf'), ('image', image, 'image/png')):
                saved = await conn.fetchrow('select sha256,mime,size,bytes from document_originals where document_id=$1', rows[name])
                assert bytes(saved['bytes']) == data and sha256_of(bytes(saved['bytes'])) == saved['sha256'] and saved['mime'] == mime and saved['size'] == len(data)
                raw = json.loads(await conn.fetchval("select parsed->'raw' from document_parses where id=$1", rows[name]))
                assert not {'original_pdf_b64', 'original_image_b64'} & set(raw)
            assert await conn.fetchval('select count(*) from document_originals where document_id=$1', rows['mismatch']) == 0
            assert 'original_pdf_b64' in json.loads(await conn.fetchval("select parsed->'raw' from document_parses where id=$1", rows['mismatch']))
            again = await migrate_originals(conn)
            assert again['moved'] == 0 and again['hash_mismatch'] == first['hash_mismatch']
        finally:
            await tx.rollback()
            await conn.close()
    asyncio.run(scenario())


def test_document_list_answers_in_under_a_second_with_a_50_mib_original(monkeypatch):
    import os
    from app.api import routes
    from app.services.document_ingest import PgDocumentStore
    from app.services.documents import ParsedDocument
    data = b'%PDF-1.7\n' + os.urandom(50 * 1024**2 - 9)
    parsed = ParsedDocument(filename='large.pdf', sha256=sha256_of(data), parser='pypdfium2-text', page_count=1, title='large',
                            markdown='', sections=[], tables=[], chunks=[], raw={'original_pdf_b64': base64.b64encode(data).decode()})
    async def scenario():
        pool = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=4)
        monkeypatch.setattr(routes, 'get_pool', lambda: pool)
        try:
            await PgDocumentStore(pool).save_parse('wp07-large-' + parsed.sha256[:8], parsed, None)
            await routes.list_documents()  # Warm the connection and plan caches.
            start = time.perf_counter()
            listed = await routes.list_documents()
            assert time.perf_counter() - start < 1.0
            assert any(d['sha256'] == parsed.sha256 for d in listed)
            assert await pool.fetchval('select size from document_originals o join document_parses p on p.id=o.document_id where p.sha256=$1', parsed.sha256) == len(data)
        finally:
            await pool.execute('delete from document_parses where sha256=$1', parsed.sha256)
            await pool.close()
    asyncio.run(scenario())


def test_health_reports_storage_and_low_disk_refuses_uploads(monkeypatch):
    from fastapi import HTTPException
    from app.api import routes
    from app.services import document_ingest
    async def scenario():
        conn = await asyncpg.connect(get_settings().database_url)
        try:
            storage = await document_ingest.storage_status(conn)
            assert storage['ok'] and storage['database_bytes'] > 0 and storage['originals_bytes'] >= 0 and storage['page_cache_bytes'] >= 0
            monkeypatch.setattr(document_ingest, 'disk_free_bytes', lambda: 10 * 1024**2)
            low = await document_ingest.storage_status(conn)
            assert not low['ok'] and 'below the 1024 MB upload floor' in low['warning']
        finally:
            await conn.close()
        async def never(*args, **kwargs):
            raise AssertionError('A low-disk upload must not start a run')
        monkeypatch.setattr(routes.job_registry, 'start', never)
        with pytest.raises(HTTPException) as refused:
            await routes._start_document_job('document_ingest', 'label', [])
        assert refused.value.status_code == 507 and 'free space' in refused.value.detail
    asyncio.run(scenario())


def test_question_while_a_document_is_processing_answers_from_available_text_with_a_warning(monkeypatch):
    from app.workflows import chat
    from app.workflows.chat import build_chat_graph
    from app.workflows.retrieval import RetrievedRecord
    class Connection:
        async def fetch(self, *args): return []
    async def allowed(message, **context):
        return {'scope': 'in_scope', 'intent': 'ask', 'clarify': ''}
    monkeypatch.setattr(chat, '_triage', allowed)  # Topic classification is stubbed as in test_chat_router.
    async def search(conn, message, document_id, **kwargs):
        return [RetrievedRecord(citation='PDF:22:p3:c6', system='test.pdf', text='Interval: 3 days.',
                                raw={'document_status': 'parsed', 'filename': 'test.pdf', 'page': 3})]
    async def answer(system, human, citations, **kwargs):
        return '3 days [PDF:22:p3:c6]'
    monkeypatch.setattr(chat, 'document_search', search)
    monkeypatch.setattr(chat, '_stream_grounded_answer', answer)
    state = asyncio.run(build_chat_graph().ainvoke({'conn': Connection(), 'message': 'What is the interval?', 'document_id': 22, 'stages': []}))
    assert '3 days' in state['result']['answer'] and 'processing is incomplete' in state['result']['answer'], state['result']
    assert state['result']['coverage_warning']
