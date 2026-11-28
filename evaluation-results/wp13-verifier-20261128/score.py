"""WP-13 step 3-4, offline: score the retained checker runs and apply the plan's decision rule. Writes decision.json.
A failed or malformed check counts as a rejection (the app fails the claim) and is also counted on its own.
Model rates use the gate-passing items, which are the only claims the app sends to a model check (D-11).
Pipeline rates add the deterministic gate's rejections over all items.
Run: python score.py
"""
import json, statistics
from pathlib import Path
HERE = Path(__file__).resolve().parent
data = json.loads((HERE / 'verdict-set.json').read_text(encoding='utf-8'))
items = {i['id']: i for i in data['items']}
gated = {k for k, i in items.items() if i['deterministic_gate']}
BASELINE = 'nemotron-3.5-super-vl-120b-a12b-isolated'
SCREEN = ('nemotron-3.5-bolt-e4b-isolated', 'nemotron-3-nano-omni-30b-a3b-reasoning-isolated')


def load(name):
    path = HERE / 'results' / f'{name}.jsonl'
    if not path.exists():
        return None
    rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    verdicts, errors = {}, 0
    for row in rows:
        for item in row['items']:
            verdicts[item] = bool(row.get('verdicts', {}).get(item, {}).get('supported', False))
        errors += row['status'] != 'completed'
    seconds = [r['seconds'] for r in rows]
    return {'accepted': verdicts, 'calls': len(rows), 'errors': errors, 'seconds': seconds,
            'error_items': [i for r in rows if r['status'] != 'completed' for i in r['items']]}


def rates(accepted, keys, gate=False):
    pos = [k for k in keys if items[k]['label_supported']]
    neg = [k for k in keys if not items[k]['label_supported']]
    ok = lambda k: (not (gate and k in gated)) and accepted.get(k, False)
    fa = [k for k in neg if ok(k)]
    fr = [k for k in pos if not ok(k)]
    return {'false_accept_rate': round(100 * len(fa) / len(neg), 1), 'false_reject_rate': round(100 * len(fr) / len(pos), 1),
            'false_accepts': fa, 'false_rejects': fr, 'positives': len(pos), 'negatives': len(neg)}


def p95(values):
    return round(sorted(values)[max(0, round(0.95 * len(values)) - 1)], 3) if values else None


configs = {name: run for name in ('nemotron-3.5-super-vl-120b-a12b-isolated', 'gemini-3.5-flash-lite-isolated',
                                  'nemotron-3.5-super-vl-120b-a12b-grouped', 'gemini-3.5-flash-lite-grouped', *SCREEN)
           if (run := load(name))}
if BASELINE in configs and 'gemini-3.5-flash-lite-isolated' in configs:
    a, b = configs[BASELINE], configs['gemini-3.5-flash-lite-isolated']
    configs['both-must-pass-isolated'] = {'accepted': {k: a['accepted'].get(k, False) and b['accepted'].get(k, False) for k in a['accepted']},
                                          'calls': a['calls'] + b['calls'], 'errors': a['errors'] + b['errors'],
                                          'seconds': [max(x, y) for x, y in zip(a['seconds'], b['seconds'])], 'error_items': a['error_items'] + b['error_items'],
                                          'note': 'Derived from the two isolated runs; both checks of a claim can run in parallel, so latency is the slower one.'}
model_keys = [k for k in items if k not in gated]
table = {}
for name, run in configs.items():
    keys = data['screen_subset'] if name in SCREEN and len(run['accepted']) <= len(data['screen_subset']) else model_keys
    table[name] = {'items': len(keys), 'calls': run['calls'], 'errors': run['errors'], 'error_items': run['error_items'],
                   'median_seconds_per_call': round(statistics.median(run['seconds']), 3), 'p95_seconds_per_call': p95(run['seconds']),
                   'model': rates(run['accepted'], keys), **({'pipeline_all_items': rates(run['accepted'], list(items), gate=True)} if keys == model_keys else {}),
                   **({'note': run['note']} if 'note' in run else {})}
    table[name]['false_accepts_by_kind'] = {k: sum(items[i]['kind'] == k for i in table[name]['model']['false_accepts'])
                                            for k in sorted({items[i]['kind'] for i in table[name]['model']['false_accepts']})}
screen = {}
if BASELINE in configs:
    for name in SCREEN:
        if name in configs:
            base = rates(configs[BASELINE]['accepted'], data['screen_subset'])
            cand = rates(configs[name]['accepted'], data['screen_subset'])
            screen[name] = {'candidate_false_accept_rate': cand['false_accept_rate'], 'super_vl_false_accept_rate_same_items': base['false_accept_rate'],
                            'candidate_false_reject_rate': cand['false_reject_rate'], 'super_vl_false_reject_rate_same_items': base['false_reject_rate'],
                            'joins_full_comparison': cand['false_accept_rate'] <= base['false_accept_rate']}
decision = None
full = {n: t for n, t in table.items() if t['items'] == len(model_keys)}
if BASELINE in full:
    limit = full[BASELINE]['model']['false_reject_rate'] + 2
    eligible = []
    for name, t in full.items():
        if t['model']['false_reject_rate'] > limit:
            continue
        iso = name.replace('-grouped', '-isolated')
        if name.endswith('-grouped') and (iso not in full or t['model']['false_accept_rate'] > full[iso]['model']['false_accept_rate']):
            continue  # Grouping only if no higher false-accept rate than the same model's isolated checks.
        eligible.append(name)
    # Lowest false-accept rate; ties go to fewer calls, then to the baseline (no change).
    chosen = min(eligible, key=lambda n: (full[n]['model']['false_accept_rate'], full[n]['calls'], n != BASELINE))
    decision = {'rule': 'Lowest false-accept rate whose false-reject rate is at most 2 points above the baseline; grouping only if its '
                        'false-accept rate is no higher than isolated checks. Ties: fewer calls, then the baseline.',
                'baseline': BASELINE, 'false_reject_limit': limit, 'eligible': eligible, 'chosen': chosen}
result = {'items': len(items), 'gate_rejected': sorted(gated), 'model_checked_items': len(model_keys), 'table': table,
          'screen': screen, 'decision': decision}
(HERE / 'decision.json').write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding='utf-8')
for name, t in table.items():
    print(f"{name:55} items {t['items']:3} calls {t['calls']:3} err {t['errors']} FAR {t['model']['false_accept_rate']:5} FRR {t['model']['false_reject_rate']:5} "
          f"p50 {t['median_seconds_per_call']} p95 {t['p95_seconds_per_call']}")
print(json.dumps({'screen': screen, 'decision': decision}, indent=1))
