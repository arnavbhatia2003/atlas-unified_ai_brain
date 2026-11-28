"""WP-15 gate, offline: the 120-claim WP-13 verdict set against the current code.
For each item: the deterministic gate decision (D-11) and the SHA-256 of the exact isolated claim-check request
(system rubric, human payload and schema) that the model would receive. Identical requests to the base commit mean
the WP-13 model measurement still describes this check. No database, model or network access.
Usage (from a backend/ folder): python <this file> <output.json>
"""
import hashlib, json, os, pathlib, sys
sys.path.insert(0, str(pathlib.Path.cwd()))
os.environ.update(LANGSMITH_TRACING='false', LANGCHAIN_TRACING_V2='false')
from app.workflows.chat import _arithmetic_issue, _literal_issue, _prepare_claim_checks  # noqa: E402
here = pathlib.Path(__file__).resolve().parent
data = json.loads((here.parent / 'wp13-verifier-20261128' / 'verdict-set.json').read_text(encoding='utf-8'))
out = {}
for item in data['items']:
    support = [{'citation': key, 'quote': ''} for key in item['passages']]
    claim = {'text': item['claim'], 'support': support}
    gate = _arithmetic_issue(claim, item['question']) or _literal_issue(claim, item['question'], None, item['passages'])
    requests, _ = _prepare_claim_checks([claim], item['passages'], '', {})
    _, messages, kwargs, _ = requests[0]
    payload = json.dumps([[m.type, m.content] for m in messages] + [kwargs], sort_keys=True, ensure_ascii=False)
    out[item['id']] = {'gate': gate, 'stored_gate': item['deterministic_gate'], 'request_sha256': hashlib.sha256(payload.encode()).hexdigest()}
pathlib.Path(sys.argv[1]).write_text(json.dumps(out, indent=1), encoding='utf-8')
print(len(out), 'items;', sum(bool(v['gate']) for v in out.values()), 'gate-rejected;',
      sum(v['gate'] != v['stored_gate'] for v in out.values()), 'differ from the stored WP-13 gate')
