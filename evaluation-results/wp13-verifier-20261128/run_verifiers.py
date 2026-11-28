"""WP-13 step 2, live: run one checker configuration on the verdict set's gate-passing items.

The prompt and schema are the application's isolated claim check (chat._prepare_claim_checks). Grouped mode sends
one set's group (at most 4 claims sharing one passage) with the same rules, reworded for several claims. Clients come
from compare_models (one attempt per call, no transport retry, no fallback). Every dispatched attempt is counted in
calls.json before it is sent; a run refuses to exceed the WP cap and stops its provider on HTTP 429. Results append
to results/<config>.jsonl, so a stopped run resumes without repeating finished items. Prints no settings or secrets.
Usage (from backend/): python ../evaluation-results/wp13-verifier-20261128/run_verifiers.py <model> isolated|grouped [subset]
"""
import asyncio, json, os, sys, time
from datetime import datetime, timezone
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'backend'))
os.environ.update(LANGSMITH_TRACING='false', LANGCHAIN_TRACING_V2='false')
from dotenv import load_dotenv  # noqa: E402
from langchain_core.messages import HumanMessage, SystemMessage  # noqa: E402
import compare_models as compare  # noqa: E402
from app.config import ENV_FILE, get_settings  # noqa: E402
from app.services import llm  # noqa: E402
from app.workflows.chat import _ClaimChecks, _json_obj, _prepare_claim_checks  # noqa: E402
load_dotenv(ENV_FILE)  # The application's credential loader; values are never read here.

CAPS = {'nvidia': 600, 'gemini-3.5-flash-lite': 150, 'gemini-4-hydrogen': 0}  # NVIDIA 300 doubled under approval 1 (28 Nov).
TIMEOUT, TOKENS = 120, 4096
model, mode = sys.argv[1], sys.argv[2]
subset = len(sys.argv) > 3 and sys.argv[3] == 'subset'
provider = compare.provider_of(model)
cap_key = 'nvidia' if provider == 'nvidia' else model
data = json.loads((HERE / 'verdict-set.json').read_text(encoding='utf-8'))
items = {i['id']: i for i in data['items'] if not i['deterministic_gate']}
if subset:
    items = {k: items[k] for k in data['screen_subset']}
config = f"{model.split('/')[-1]}-{mode}"
out = HERE / 'results' / f'{config}.jsonl'
out.parent.mkdir(exist_ok=True)
done = {json.loads(line)['key'] for line in out.read_text(encoding='utf-8').splitlines()} if out.exists() else set()
ledger_path = HERE / 'calls.json'


def count_attempt():
    ledger = json.loads(ledger_path.read_text(encoding='utf-8')) if ledger_path.exists() else {'attempts': {}, 'log': []}
    used = ledger['attempts'].get(cap_key, 0)
    if used >= CAPS[cap_key]:
        raise SystemExit(f'{cap_key} cap {CAPS[cap_key]} reached; no call sent')
    ledger['attempts'][cap_key] = used + 1
    ledger['log'].append({'utc': datetime.now(timezone.utc).isoformat(), 'model': model, 'config': config})
    ledger_path.write_text(json.dumps(ledger, indent=1), encoding='utf-8')


def isolated_request(item):
    claim = {'text': item['claim'], 'support': [{'citation': c, 'quote': ''} for c in item['passages']]}
    requests, _ = _prepare_claim_checks([claim], item['passages'], '', {})
    _, messages, kwargs, _ = requests[0]
    return messages, kwargs


def grouped_request(members):
    messages, kwargs = isolated_request(members[0])
    system = messages[0].content
    for old, new in (('in the single claim follows', 'in each claim follows'),
                     ('Return exactly one verdict with the supplied index,',
                      'Judge each claim independently of the others. Return exactly one verdict per claim, with its supplied index,')):
        assert old in system
        system = system.replace(old, new)
    schema = kwargs['response_format']['json_schema']['schema']
    schema['$defs']['_ClaimVerdict']['properties']['index']['enum'] = list(range(len(members)))
    schema['properties']['verdicts']['minItems'] = schema['properties']['verdicts']['maxItems'] = len(members)
    passages = {k: v for m in members for k, v in m['passages'].items()}
    human = json.dumps({'claims': [{'index': n, 'text': m['claim']} for n, m in enumerate(members)], 'passages': passages}, ensure_ascii=False)
    return [SystemMessage(content=system), HumanMessage(content=human)], kwargs


def units():
    if mode == 'isolated':
        return [(k, [items[k]]) for k in items]
    return [(','.join(m for m in g if m in items), [items[m] for m in g if m in items]) for g in data['groups'] if any(m in items for m in g)]


async def main():
    client = compare.make_model(model, TIMEOUT, TOKENS, thinking_level=get_settings().chat_fast_thinking_level)
    for key, members in units():
        if key in done:
            continue
        messages, kwargs = isolated_request(members[0]) if mode == 'isolated' else grouped_request(members)
        messages = llm.provider_messages(provider, messages)
        kwargs = llm.provider_kwargs(provider, kwargs)
        row = {'key': key, 'config': config, 'model': model, 'mode': mode, 'items': [m['id'] for m in members],
               'started_utc': datetime.now(timezone.utc).isoformat()}
        count_attempt()
        started = time.perf_counter()
        captured = {}
        try:
            response = await compare.invoke(client, messages, kwargs, TIMEOUT, captured)
            row['content'] = llm.response_text(response)
            verdicts = _ClaimChecks.model_validate(_json_obj(response.content)).verdicts
            if sorted(v.index for v in verdicts) != list(range(len(members))):
                raise ValueError('Check omitted or duplicated a claim')
            row['verdicts'] = {members[v.index]['id']: {'supported': v.supported, 'reason': v.reason} for v in verdicts}
            row['status'] = 'completed'
        except Exception as error:
            status = llm.provider_error_metadata(error)['provider_status']
            if status is None:
                last = getattr(getattr(client, '_async_client', None), 'last_response', None)
                status = getattr(last, 'status', None)
            row.update(status='error', error_type=type(error).__name__, http_status=status, error=str(error)[:300] if status is None else None)
        row['seconds'] = round(time.perf_counter() - started, 3)
        row['usage'] = (captured.get('metrics') or {}).get('usage')
        with out.open('a', encoding='utf-8') as f:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
        print(key, row['status'], row.get('http_status') or '', row['seconds'], flush=True)
        if row.get('http_status') == 429:
            raise SystemExit(f'HTTP 429 from {provider}; provider stopped')
        await asyncio.sleep(15 if row['status'] != 'completed' else 2.5 if provider == 'nvidia' else 0.5)  # Pause after a failed call.

asyncio.run(main())
