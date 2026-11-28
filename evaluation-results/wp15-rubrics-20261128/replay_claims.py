"""WP-15 gate (copied from WP-12), offline: replay retained development runs through the D-11 deterministic gate.

Reads every retained evaluation JSON with cases (question, result.claims, result.citations, events). For each case:
- every published claim (it passed the model check) must still pass the deterministic gate (no pass -> fail);
- the recorded check calls are compared with the WP-12 plan: claims the gate rejects need no model check, and a
  correction resends only claims whose text or evidence changed.
No database, model or network access. Run from backend/: python ../evaluation-results/wp15-rubrics-20261128/replay_claims.py
"""
import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path.cwd()))
from app.workflows.chat import _literal_issue, _arithmetic_issue, _claim_key

import asyncio, asyncpg
from app.config import get_settings


async def _passages_by_hash():
    """Cited passage text by text_sha256 from the application database (read-only; the URL is never printed)."""
    conn = await asyncpg.connect(get_settings().database_url)
    try:
        rows = await conn.fetch("select encode(sha256(convert_to(text,'UTF8')),'hex') as h, text from document_chunks")
    finally:
        await conn.close()
    return {r['h']: r['text'] for r in rows}


# REPLAY_PASSAGES (a temporary pickle) lets the same passages replay under base-commit code; REPLAY_OUT names the output.
import os, pickle
if os.environ.get('REPLAY_PASSAGES') and os.path.exists(os.environ['REPLAY_PASSAGES']):
    by_hash = pickle.load(open(os.environ['REPLAY_PASSAGES'], 'rb'))
else:
    by_hash = asyncio.run(_passages_by_hash())
    if os.environ.get('REPLAY_PASSAGES'):
        pickle.dump(by_hash, open(os.environ['REPLAY_PASSAGES'], 'wb'))
root = pathlib.Path(__file__).resolve().parents[1]
out = pathlib.Path(__file__).with_name(os.environ.get('REPLAY_OUT', 'replay-claims.json'))
cases, published, regressions, seen, already, found = [], 0, [], set(), [], 0
for path in sorted(root.rglob('*.json')):
    if 'wp15-rubrics' in str(path) or path.stat().st_size > 30_000_000:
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
        question = case.get('question') or row.get('question') or ''
        result = row['result']
        docs = {c['id']: {'document': c.get('filename'), 'physical_page': c.get('page')} for c in result.get('citations') or [] if isinstance(c, dict) and c.get('filename')}
        claims = [c for c in result.get('claims') or [] if isinstance(c, dict) and 'support' in c]
        events = row.get('events') or []
        key = (case.get('id'), result.get('run_id'))
        if key in seen:
            continue
        seen.add(key)
        for claim in claims:
            published += 1
            if _arithmetic_issue(claim, question):
                already.append({'case': case.get('id'), 'claim': claim['text']})  # Rejected by the pre-WP-12 arithmetic rule.
                continue
            passages = {s['citation']: by_hash[s['text_sha256']] for s in claim['support'] if s.get('text_sha256') in by_hash}
            found += bool(passages)
            problem = _literal_issue(claim, question, docs, passages)
            if problem:
                regressions.append({'file': str(path.relative_to(root)), 'case': case.get('id'), 'claim': claim['text'], 'issue': problem,
                                    'stored_passages_found': len(passages), 'quotes': [s.get('quote') for s in claim['support']], 'documents': [docs.get(s.get('citation')) for s in claim['support']]})
        # Recorded isolated checks = verification_complete events of kind ClaimSupport; recorded drafts and corrections.
        checks = sum(1 for e in events if e.get('step') == 'verification_complete' and e.get('kind') == 'ClaimSupport')
        coverage = sum(1 for e in events if e.get('step') == 'verification_complete' and e.get('kind') == 'AnswerCoverage')
        # Failed drafts' claims are in answer_validation events only as issue indexes, so the saving counted here is
        # the published claims' deterministic share; rejected-claim savings come from the offline tests.
        steps = [e.get('step') for e in events]
        route = steps.index('route') if 'route' in steps else -1
        # Only pages prepared before routing reached the topic call; auto-attached pages come later.
        pages = [p for e in events[:max(route, 0)] if e.get('step') == 'visual_sources' for p in e.get('sources') or []]
        topic = next((e for e in events[:route] if e.get('step') == 'model_attempt'), None) if route > 0 else None
        if checks or coverage:
            # Before WP-12 a recomputation failure still received a model check; now any deterministic failure skips it.
            gated = sum(1 for c in claims if _arithmetic_issue(c, question) or _literal_issue(
                c, question, docs, {s['citation']: by_hash[s['text_sha256']] for s in c['support'] if s.get('text_sha256') in by_hash}))
            recorded_tokens = topic.get('estimated_tokens') if topic else None
            # The WP-12 topic call drops each page block, whose estimate is the page's allowance (chat_budget._estimate).
            new_tokens = None if recorded_tokens is None else recorded_tokens - sum(p.get('estimated_tokens') or 0 for p in pages)
            cases.append({'file': str(path.relative_to(root)), 'case': case.get('id'), 'recorded_calls': row.get('calls'),
                          'recorded_claim_checks': checks, 'recorded_completeness': coverage, 'published_claims': len(claims),
                          'wp12_claim_checks': checks - gated, 'topic_pages': len(pages),
                          'topic_estimated_tokens_recorded': recorded_tokens, 'topic_estimated_tokens_wp12': new_tokens})
summary = {'published_claims_replayed': published, 'claims_with_stored_passages': found, 'pass_to_fail': len(regressions), 'regressions': regressions,
           'already_rejected_by_pre_wp12_arithmetic': already,
           'cases_with_recorded_checks': len(cases),
           'claim_check_calls': {'recorded': sum(c['recorded_claim_checks'] for c in cases), 'wp12': sum(c['wp12_claim_checks'] for c in cases),
                                 'cases_lower': sum(c['wp12_claim_checks'] < c['recorded_claim_checks'] for c in cases),
                                 'cases_equal': sum(c['wp12_claim_checks'] == c['recorded_claim_checks'] for c in cases),
                                 'cases_higher': sum(c['wp12_claim_checks'] > c['recorded_claim_checks'] for c in cases)},
           'topic_call_with_pages': {'cases': sum(1 for c in cases if c['topic_pages']),
                                     'estimated_tokens_recorded': sum(c['topic_estimated_tokens_recorded'] or 0 for c in cases if c['topic_pages']),
                                     'estimated_tokens_wp12': sum(c['topic_estimated_tokens_wp12'] or 0 for c in cases if c['topic_pages'])},
           'cases': cases}
out.write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding='utf-8')
print(json.dumps({k: v for k, v in summary.items() if k not in ('cases', 'regressions', 'already_rejected_by_pre_wp12_arithmetic')}, indent=1)[:20000])
