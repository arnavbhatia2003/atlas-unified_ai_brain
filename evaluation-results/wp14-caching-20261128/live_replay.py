"""WP-14 live replay: one short session on a public manual, then the same session in a new conversation.

Counts every ledger attempt per run (chat_model_attempts), so the second session's calls show the cache hit rate.
Keys load only through the app loader inside the running backend; this script reads the ledger with the app login.
Cap: 40 NVIDIA calls (plan); the script stops before the replay if the first session used more than 30.
"""
import asyncio
import json
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
import asyncpg  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from app.config import ENV_FILE, get_settings  # noqa: E402

BASE = 'http://127.0.0.1:8001'
DOCUMENT = int(sys.argv[1])
QUESTIONS = sys.argv[2:]
OUT = Path(__file__).with_name('live-replay.json')


def ask(client, message, conversation):
    body = {'message': message, 'document_ids': [DOCUMENT], **({'conversation_id': conversation} if conversation else {})}
    events = []
    with client.stream('POST', '/api/chat', json=body) as response:
        response.raise_for_status()
        run_id, conversation = response.headers['X-Atlas-Run-Id'], response.headers['X-Atlas-Conversation-Id']
        for line in response.iter_lines():
            if line.startswith('data:'):
                events.append(json.loads(line[5:]))
    result = next((e['result'] for e in reversed(events) if e.get('step') == 'complete'), {})
    return run_id, conversation, result, [e.get('step') for e in events]


async def ledger(run_ids):
    conn = await asyncpg.connect(get_settings().database_url)
    try:
        rows = await conn.fetch("""select run_id, provider, kind, status, provider_status, count(*) n from chat_model_attempts
            where run_id=any($1::text[]) group by 1,2,3,4,5 order by 1,2,3,4""", run_ids)
        return [dict(r) for r in rows]
    finally:
        await conn.close()


def session(client, label):
    conversation, turns = None, []
    for question in QUESTIONS:
        started = time.perf_counter()
        run_id, conversation, result, steps = ask(client, question, conversation)
        turns.append({'session': label, 'question': question, 'run_id': run_id, 'seconds': round(time.perf_counter() - started, 2),
                      'answer_mode': result.get('answer_mode'), 'reused': result.get('reused'), 'answer': result.get('answer'),
                      'retrieval_warnings': result.get('retrieval_warnings'), 'steps': steps})
    return turns


def main():
    load_dotenv(ENV_FILE)
    report = {'document_id': DOCUMENT, 'questions': QUESTIONS, 'cap_nvidia': 40}
    with httpx.Client(base_url=BASE, timeout=httpx.Timeout(360, connect=10)) as client:
        report['first'] = session(client, 'first')
        report['first_ledger'] = asyncio.run(ledger([t['run_id'] for t in report['first']]))
        used = sum(r['n'] for r in report['first_ledger'] if r['provider'] == 'nvidia')
        rate_limited = any(r['provider_status'] == 429 for r in report['first_ledger'])
        if used <= 30 and not rate_limited:
            report['second'] = session(client, 'second')
            report['second_ledger'] = asyncio.run(ledger([t['run_id'] for t in report['second']]))
        report['metrics_cache'] = client.get('/api/metrics/summary', params={'hours': 1}).json().get('cache')
    calls = lambda key: {p: sum(r['n'] for r in report.get(key, []) if r['provider'] == p) for p in ('nvidia', 'google_genai')}
    report['calls'] = {'first': calls('first_ledger'), 'second': calls('second_ledger')}
    second = report.get('second', [])
    report['identical_answers'] = bool(second) and [t['answer'] for t in report['first']] == [t['answer'] for t in second]
    report['labelled_reuses'] = sum(bool(t['reused']) for t in second)
    OUT.write_text(json.dumps(report, indent=1, default=str), encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('calls', 'identical_answers', 'labelled_reuses', 'metrics_cache')}, indent=1, default=str))


main()
