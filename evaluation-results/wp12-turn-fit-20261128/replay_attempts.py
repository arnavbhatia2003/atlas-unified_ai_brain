"""WP-12 gate, review round 2, offline: replay every recorded answer attempt, not only published claims.
For each retained case with recorded checks, events are split into attempts at each `claim_check` event. Per attempt:
- recorded: ClaimSupport and AnswerCoverage calls, and the attempt's validation issues;
- wp12: a claim the recomputation rule rejected (its issue text) no longer gets a model check (before WP-12 it did);
  published claims are replayed through the literal gate with their recorded passage, or with the current stored
  passage that contains every quote when the recorded passage hash is gone.
Failed drafts' claim text is not retained (answer_validation keeps only indexes and reasons), so the literal gate and
overview verdict reuse cannot be replayed on failed attempts; those are counted as not replayable, not as savings.
No model or network access; reads document_chunks from the application database read-only (URL never printed).
Run from backend/: python ../evaluation-results/wp12-turn-fit-20261128/replay_attempts.py
"""
import asyncio, json, pathlib, re, sys
sys.path.insert(0, str(pathlib.Path.cwd()))
import asyncpg
from app.config import get_settings
from app.workflows.chat import _literal_issue, _arithmetic_issue

RECOMPUTED = re.compile(r'^(?:Derived |Claim states the computed quantity)')


async def _chunks():
    conn = await asyncpg.connect(get_settings().database_url)
    try:
        rows = await conn.fetch("select encode(sha256(convert_to(text,'UTF8')),'hex') as h, text from document_chunks")
    finally:
        await conn.close()
    return rows


rows = asyncio.run(_chunks())
by_hash = {r['h']: r['text'] for r in rows}
squash = lambda s: re.sub(r'\s+', ' ', s or '').strip()
squashed = [(squash(r['text']), r['text']) for r in rows]


def passages_for(claim):
    """Recorded passage by hash; else the current stored passage containing all of that citation's quotes."""
    found, kinds = {}, set()
    for s in claim['support']:
        if s.get('text_sha256') in by_hash:
            found[s['citation']] = by_hash[s['text_sha256']]
            kinds.add('recorded_hash')
    for citation in dict.fromkeys(s['citation'] for s in claim['support']):
        if citation in found:
            continue
        quotes = [squash(s.get('quote')) for s in claim['support'] if s['citation'] == citation and s.get('quote')]
        match = next((raw for text, raw in squashed if quotes and all(q in text for q in quotes)), None)
        if match:
            found[citation] = match
            kinds.add('current_passage_with_quotes')
    return found, sorted(kinds) or ['quotes_only']


root = pathlib.Path(__file__).resolve().parents[1]
cases, seen, regressions = [], set(), []
for path in sorted(root.rglob('*.json')):
    if 'wp12-' in str(path) or path.stat().st_size > 30_000_000:
        continue
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        continue
    table = data.get('cases') if isinstance(data, dict) else None
    if not isinstance(table, list):
        continue
    for row in table:
        if not isinstance(row, dict) or not isinstance(row.get('result'), dict):
            continue
        case, result = row.get('case') or {}, row['result']
        key = (case.get('id'), result.get('run_id'))
        if key in seen:
            continue
        seen.add(key)
        question = case.get('question') or row.get('question') or ''
        docs = {c['id']: {'document': c.get('filename'), 'physical_page': c.get('page')} for c in result.get('citations') or [] if isinstance(c, dict) and c.get('filename')}
        claims = [c for c in result.get('claims') or [] if isinstance(c, dict) and 'support' in c]
        attempts, current = [], None
        for e in row.get('events') or []:
            if not isinstance(e, dict):
                continue
            if e.get('step') == 'claim_check':
                current = {'claim_checks': 0, 'completeness': 0, 'issues': None}
                attempts.append(current)
            elif current is not None and e.get('step') == 'verification_complete':
                current['claim_checks' if e.get('kind') == 'ClaimSupport' else 'completeness'] += e.get('kind') in ('ClaimSupport', 'AnswerCoverage')
            elif current is not None and e.get('step') == 'answer_validation':
                current['issues'] = e.get('validation_issues') or []
        if not attempts:
            continue
        plan = []
        for number, a in enumerate(attempts):
            final = number == len(attempts) - 1 and a['issues'] is None
            if final:
                gated = []
                for claim in claims:
                    if _arithmetic_issue(claim, question):
                        continue  # Already rejected before WP-12; it still got a model check then.
                    passages, kinds = passages_for(claim)
                    if problem := _literal_issue(claim, question, docs, passages):
                        gated.append(claim['text'])
                        regressions.append({'file': str(path.relative_to(root)), 'case': case.get('id'), 'claim': claim['text'], 'issue': problem,
                                            'passage_source': kinds, 'quotes': [s.get('quote') for s in claim['support']]})
                saved, replayable = 0, True  # A pass -> fail is a regression, never a saving.
            else:
                recomputed = {i.get('claim') for i in a['issues'] or [] if RECOMPUTED.match(str(i.get('error'))) and i.get('claim') is not None}
                saved, replayable, gated = min(len(recomputed), a['claim_checks']), False, []
            plan.append({'attempt': number + 1, 'published': final, 'recorded_claim_checks': a['claim_checks'], 'recorded_completeness': a['completeness'],
                         'wp12_claim_checks': a['claim_checks'] - saved, 'saved_by_recomputation_skip': saved,
                         'literal_and_reuse_replayable': replayable, 'published_claims_gated': len(gated)})
        recorded = sum(p['recorded_claim_checks'] + p['recorded_completeness'] for p in plan)
        wp12 = sum(p['wp12_claim_checks'] + p['recorded_completeness'] for p in plan)
        cases.append({'file': str(path.relative_to(root)), 'case': case.get('id'), 'attempts': plan, 'recorded_calls': recorded, 'wp12_calls': wp12})

failed_attempts = [p for c in cases for p in c['attempts'] if not p['published']]
summary = {
    'cases_with_recorded_checks': len(cases),
    'attempts': sum(len(c['attempts']) for c in cases),
    'failed_attempts': len(failed_attempts),
    'failed_attempt_claim_checks_recorded': sum(p['recorded_claim_checks'] for p in failed_attempts),
    'failed_attempt_claim_checks_saved_by_recomputation_skip': sum(p['saved_by_recomputation_skip'] for p in failed_attempts),
    'failed_attempts_literal_and_reuse_not_replayable': sum(not p['literal_and_reuse_replayable'] for p in failed_attempts),
    'check_calls': {'recorded': sum(c['recorded_calls'] for c in cases), 'wp12': sum(c['wp12_calls'] for c in cases),
                    'cases_lower': sum(c['wp12_calls'] < c['recorded_calls'] for c in cases),
                    'cases_equal': sum(c['wp12_calls'] == c['recorded_calls'] for c in cases),
                    'cases_higher': sum(c['wp12_calls'] > c['recorded_calls'] for c in cases)},
    'published_pass_to_fail': len(regressions), 'regressions': regressions, 'cases': cases}
out = pathlib.Path(__file__).with_name('replay-attempts.json')
out.write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding='utf-8')
print(json.dumps({k: v for k, v in summary.items() if k != 'cases'}, indent=1, ensure_ascii=False)[:12000])
