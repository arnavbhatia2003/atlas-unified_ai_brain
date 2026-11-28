"""WP-13 step 1a, offline: collect published text-only claims from retained runs, with their cited passage text.
Passage text comes from the application database by text_sha256 (read-only; the URL is never printed). No model calls.
Run from backend/: python ../evaluation-results/wp13-verifier-20261128/collect_claims.py
"""
import asyncio, json, pathlib, sys
sys.path.insert(0, str(pathlib.Path.cwd()))
import asyncpg
from app.config import get_settings

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent


async def passages_by_hash():
    conn = await asyncpg.connect(get_settings().database_url)
    try:
        rows = await conn.fetch("select encode(sha256(convert_to(text,'UTF8')),'hex') as h, text from document_chunks")
    finally:
        await conn.close()
    return {r['h']: r['text'] for r in rows}


by_hash = asyncio.run(passages_by_hash())
seen, out = set(), []
for path in sorted(ROOT.rglob('*.json')):
    if 'wp1' in path.parts[-2] or path.stat().st_size > 30_000_000:
        continue
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        continue
    rows = data.get('cases') if isinstance(data, dict) else None
    if not isinstance(rows, list):
        continue
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('result'), dict):
            continue
        case = row.get('case') or {}
        result = row['result']
        docs = {c['id']: c.get('filename') for c in result.get('citations') or [] if isinstance(c, dict) and c.get('filename')}
        for claim in result.get('claims') or []:
            if not isinstance(claim, dict) or not claim.get('support') or any(s.get('kind') == 'visual' for s in claim['support']):
                continue
            passages = {s['citation']: by_hash.get(s.get('text_sha256')) for s in claim['support']}
            if None in passages.values() or claim['text'] in seen:
                continue
            seen.add(claim['text'])
            out.append({'source_file': str(path.relative_to(ROOT)), 'case': case.get('id'), 'question': case.get('question') or row.get('question') or '',
                        'claim': claim['text'], 'support': claim['support'], 'passages': passages,
                        'documents': {k: docs.get(k) for k in passages}})
(HERE / 'candidates.json').write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding='utf-8')
print(len(out), 'unique text-only published claims with stored passages')
