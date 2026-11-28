"""WP-07 gate: offline eight-manual upload rehearsal on the dedicated test database.

Native text only (Docling off, no Codespace), embeddings from the test-only fake: provider (D-16), no asset
extraction, no hosted calls. Runs the real run queue and upload handler in this process and samples its peak
resident memory. Writes rehearsal.json beside this file and removes the rehearsal's documents and run afterwards.
"""
import asyncio
import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
THOUSAND = '--1000-pages' in sys.argv
SOURCES = [
    'evaluation-results/fullflow-20261101/sources/pico-datasheet.pdf',
    'demo/atmega328p-datasheet.pdf',
    'evaluation-results/practice-holdout-20261123/sources/nwsm-10-1315.pdf',
    'evaluation-results/practice-holdout-20261123/sources/nist-sp811-2008.pdf',
    'evaluation-results/practice-holdout-20261123/sources/ti-msp430g2553-datasheet.pdf',
    'evaluation-results/t02-completion-20261102/sources/ti-xtr117-rev-e.pdf',
    'evaluation-results/fullflow-20261101/sources/ti-lm35.pdf',
    'evaluation-results/fullflow-20261101/sources/esp32-datasheet.pdf',
]

os.environ.update(
    DATABASE_URL=os.environ['ATLAS_TEST_DATABASE_URL'], PYTHON_DOTENV_DISABLED='true',
    LANGSMITH_TRACING='false', LANGCHAIN_TRACING_V2='false', DOCLING_ENABLED='false', REMOTE_PARSER_CODESPACE='',
    EMBEDDINGS_ENABLED='true', EMBEDDING_MODEL='fake:rehearsal', ATLAS_ALLOW_FAKE_MODELS='true', ATLAS_ACCESS_MODE='local',
    CHAT_MODEL_CHAIN='fake:answer', CHAT_FAST_MODEL_CHAIN='fake:fast')
sys.path.insert(0, str(ROOT / 'backend'))
from app.config import Settings  # noqa: E402

Settings.model_config['env_file'] = None  # Never read backend/.env or its keys.

import psutil  # noqa: E402


async def main():
    from app import db
    from app.services.document_index import initialize_document_index
    from app.services.document_jobs import RunRegistry
    process = psutil.Process()
    peak = {'rss': process.memory_info().rss, 'min_available': psutil.virtual_memory().available}
    stop = threading.Event()

    def sample():
        while not stop.is_set():
            peak['rss'] = max(peak['rss'], process.memory_info().rss)
            peak['min_available'] = min(peak['min_available'], psutil.virtual_memory().available)
            time.sleep(0.1)

    files = [ROOT / p for p in SOURCES]
    if THOUSAND:  # U08: one synthetic 1,000-page native PDF built with the test fixture generator.
        sys.path.insert(0, str(ROOT / 'backend' / 'tests'))
        from test_document_qa import pdf_bytes
        synthetic = Path(os.environ['TEMP']) / 'wp07-1000-pages.pdf'
        synthetic.write_bytes(pdf_bytes([f'Page {i}: the inspection interval for unit {i} is {i % 31 + 1} days.' for i in range(1, 1001)]))
        files = [synthetic]
    items = [(f'wp07-rehearsal {f.stem}', f.name, f.read_bytes()) for f in files]
    shas = [hashlib.sha256(d).hexdigest() for _, _, d in items]
    pool = await db.init_pool()
    preexisting = await pool.fetchval('select count(*) from document_parses where sha256=any($1::text[])', shas)
    if preexisting:
        raise SystemExit(f'{preexisting} rehearsal source(s) already exist in the test database; remove them first')
    await initialize_document_index(pool)
    registry = RunRegistry()
    await registry.initialize(pool)
    baseline = process.memory_info().rss
    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    started = time.perf_counter()
    run = await registry.start('document_ingest', 'WP-07 eight-manual rehearsal', items)
    del items
    while (status := await pool.fetchval('select status from runs where id=$1', run['job_id'])) in ('queued', 'running', 'waiting'):
        await asyncio.sleep(0.5)
    elapsed = time.perf_counter() - started
    stop.set()
    sampler.join()
    docs = []
    for f, sha in zip(files, shas):
        row = await pool.fetchrow("""select p.id,p.status,p.page_count,p.parsed->'raw'->>'semantic_index' as semantic_index,
                (select count(*) from document_chunks c where c.document_id=p.id) as passages,
                (select count(*) from document_chunks c where c.document_id=p.id and c.embedding is not null) as embedded,
                (select size from document_originals o where o.document_id=p.id) as original_bytes,
                (select encode(sha256(bytes),'hex') from document_originals o where o.document_id=p.id) = p.sha256 as original_hash_ok,
                p.parsed->'raw' ?| array['original_pdf_b64','original_image_b64'] as inline_original
            from document_parses p where p.sha256=$1""", sha)
        docs.append({'file': f.name, 'bytes': f.stat().st_size, **(dict(row) if row else {'status': 'missing'})})
    items_rows = [dict(r) for r in await pool.fetch('select item_key,stage,status,cursor from run_items where run_id=$1 order by item_key', run['job_id'])]
    events = [json.loads(r['event'])['step'] for r in await pool.fetch('select event from run_events where job_id=$1 order by id', run['job_id'])]
    ledger = await pool.fetchval('select count(*) from chat_model_attempts where run_id=$1', run['job_id'])
    full = all(d.get('status') == 'processed' and d['passages'] and d['embedded'] == d['passages'] and d['original_hash_ok'] and not d['inline_original'] for d in docs)
    result = {
        'gate': 'PASSED' if status == 'done' and full else 'FAILED',
        'run_status': status, 'elapsed_seconds': round(elapsed, 1),
        'documents': [{k: v for k, v in d.items() if k != 'id'} for d in docs],
        'total_bytes': sum(d['bytes'] for d in docs),
        'total_passages': sum(d.get('passages', 0) for d in docs), 'total_embedded': sum(d.get('embedded', 0) for d in docs),
        'run_items': [{**r, 'cursor': json.loads(r['cursor']) if r['cursor'] else None} for r in items_rows],
        'event_steps': {step: events.count(step) for step in dict.fromkeys(events)},
        'ledger_rows': ledger,
        'peak_backend_rss_mb': round(peak['rss'] / 2**20, 1), 'baseline_rss_mb': round(baseline / 2**20, 1),
        'min_system_available_mb': round(peak['min_available'] / 2**20, 1),
        'hosted_calls': {'nvidia': 0, 'google_genai': 0},
        'settings': {'embedding_model': 'fake:rehearsal', 'docling': False, 'asset_extraction': False, 'database': 'ATLAS_TEST_DATABASE_URL'},
    }
    await registry.close()
    await pool.execute('delete from document_parses where sha256=any($1::text[])', shas)
    await pool.execute("delete from connectors where name like 'wp07-rehearsal %'")
    await pool.execute('delete from run_stages where run_id=$1', run['job_id'])
    await pool.execute('delete from runs where id=$1', run['job_id'])
    await db.close_pool()
    out = Path(__file__).with_name('rehearsal-1000-pages.json' if THOUSAND else 'rehearsal.json')
    out.write_text(json.dumps(result, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({k: result[k] for k in ('gate', 'run_status', 'elapsed_seconds', 'total_passages', 'total_embedded', 'peak_backend_rss_mb', 'min_system_available_mb')}))


asyncio.run(main())
