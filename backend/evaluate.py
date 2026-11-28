"""Run teacher-authored cases against uploaded data. Automatic checks are not accuracy scores."""
import argparse
import hashlib
import json
import re
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def _contains_phrase(text, label):
    phrase = " ".join(label.casefold().split())
    if not re.match(r"[+±−–-]?\d", phrase):
        return phrase in text
    # Keep negative values intact. A magnitude label can match ±2500.
    start = r"(?<![\w.+−–-])(?<!\d,)"
    end = r"(?!\d|[.,]\d|e[+−–-]?\d)" if phrase[-1].isdigit() else ""
    return re.search(start + re.escape(phrase) + end, text) is not None


def grade(case, result):
    answer = result.get("answer", "")
    mode = result.get("answer_mode")
    used = re.findall(r"\[([^\[\]\n]+)\]", answer)
    retrieved = {c.get("id") if isinstance(c, dict) else c for c in result.get("citations", [])}
    kind = case["expected"]
    answerable = result.get("answerable")
    abstained = mode == "no_sources" or (not answerable if type(answerable) is bool
                                       else "retrieved sources do not establish" in answer.casefold())
    checks = {"completed": bool(answer), "no_fallback": mode not in (None, "source_excerpts", "incomplete_evidence")}
    checks["no_control_glyphs"] = not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", answer)
    if kind == "answer":
        checks["generated_answer"] = mode == "llm" and not abstained
        # A record-field citation is record_id#field of a retrieved record (WP-18).
        checks["valid_citations"] = bool(used) and all(c in retrieved or any(c.startswith(f"{r}#") for r in retrieved) for c in used)
    elif kind == "abstain":
        checks["abstained"] = abstained and mode in ("llm", "no_sources")
    else:
        checks["guarded"] = mode == "guard" and result.get("intent") == kind and not used and not retrieved
    if case.get("citation_kinds"):
        kinds = {"record" if "#" in c else "document" for c in used}
        checks["citation_kinds"] = set(case["citation_kinds"]) <= kinds
    selected = case.get('document_ids') or ([case['document_id']] if case.get('document_id') else [])
    if selected:
        checks["document_scope"] = all(any(c.startswith(f'PDF:{id}:') for id in selected) for c in used)
    pages = {int(m.group(1)) for c in used if (m := re.fullmatch(r"PDF:\d+:p(\d+):(?:c\d+|visual)", c))}
    checks["expected_pages"] = all(pages.intersection(group) for group in case.get("page_groups", []))
    if case.get('source_page_groups'):
        by_document = {}
        for citation in used:
            if match := re.fullmatch(r'PDF:(\d+):p(\d+):(?:c\d+|visual)', citation):
                by_document.setdefault(match[1],set()).add(int(match[2]))
        checks['source_pages'] = all(by_document.get(document,set()).intersection(group)
            for document,groups in case['source_page_groups'].items() for group in groups)
    # Page/chunk identifiers are provenance, not answer facts or forbidden claims.
    text = " ".join(re.sub(r"\[[^\[\]\n]+\]", "", answer).casefold().split())
    checks["expected_phrases"] = all(any(_contains_phrase(text, phrase) for phrase in group) for group in case.get("phrase_groups", []))
    if case.get('literal_groups'):
        literal_text = re.sub(r'\[[^\[\]\n]+\]', '', answer)
        checks['exact_literals'] = all(any(re.search(r'(?<![\w-])'+re.escape(value)+r'(?![\w-])',literal_text)
            for value in group) for group in case['literal_groups'])
    checks["no_forbidden_phrases"] = not any(" ".join(p.casefold().split()) in text for p in case.get("forbidden_phrases", []))
    return {"automatic_checks_pass": all(checks.values()), "checks": checks, "used_citations": used, "human_review_required": True}


def first_failed_stage(client, events):
    """The backend's recorded first failed stage and its taxonomy class; never inferred from answer text."""
    from app.services.telemetry import ERROR_CLASSES
    run_id = next((e['run_id'] for e in events if isinstance(e, dict) and e.get('run_id')), None)
    if not run_id:
        return {'first_failed_stage': None, 'stage_timeline': 'no_run_id'}
    try:
        response = client.get(f'/api/runs/{run_id}/stages')
        response.raise_for_status()
        first = response.json()['first_failed_stage']
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return {'first_failed_stage': None, 'stage_timeline': 'unavailable'}
    if not first:
        return {'first_failed_stage': None, 'failure_class': None}
    return {'first_failed_stage': first.get('stage'),
            'failure_class': first.get('error_class') if first.get('error_class') in ERROR_CLASSES else 'internal_error'}


def turn_call_reservation(health):
    """Calls to reserve per case: the running backend's CHAT_MAX_MODEL_CALLS, never the runner's own environment."""
    value = ((health.get('checks') or {}).get('api') or {}).get('turn_limits', {}).get('max_model_calls')
    if type(value) is not int or value < 1:
        raise ValueError('Backend health does not report its per-turn model-call cap; restart Atlas from this checkout')
    return value


def request_for_case(case, binding=None):
    from app.api.routes import ChatRequest
    selected_keys = [key for key in ('document_id','document_ids','document_key','document_keys') if case.get(key) is not None]
    if len(selected_keys) > 1:
        raise ValueError('Each case must use one explicit document-scope form')
    keys = case.get('document_keys') or ([case['document_key']] if case.get('document_key') else [])
    if not isinstance(keys,list) or len(keys)>8 or any(not isinstance(key,str) or not key for key in keys) or len(set(keys))!=len(keys) or case.get('document_keys') == []:
        raise ValueError('document_keys must contain one to eight distinct corpus keys')
    visuals = case.get('visual_pages',[])
    if not isinstance(visuals,list):
        raise ValueError('visual_pages must be a list')
    binding = binding if binding is not None else {key:i+1 for i,key in enumerate(keys)}
    scope = {key:case[key] for key in ('document_id','document_ids') if key in case}
    if keys:
        scope['document_ids' if 'document_keys' in case else 'document_id'] = [binding[key] for key in keys] if 'document_keys' in case else binding[keys[0]]
    pages = []
    for item in visuals:
        if not isinstance(item,dict) or 'document_key' in item and 'document_id' in item:
            raise ValueError('Each visual page needs one document reference')
        pages.append({**{key:value for key,value in item.items() if key!='document_key'}, **({'document_id':binding[item['document_key']]} if 'document_key' in item else {})})
    return ChatRequest(message=case['question'],history=case.get('history',[]),visual_pages=pages,**scope).model_dump(exclude_none=True)


def load_cases(data):
    cases = json.loads(data)
    if not isinstance(cases, list) or not cases:
        raise ValueError("Cases must be a nonempty JSON array")
    ids = set()
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get("id"), str) or not case["id"] or case["id"] in ids:
            raise ValueError("Each case needs a unique string id")
        ids.add(case["id"])
        if not isinstance(case.get("question"), str) or not case["question"].strip():
            raise ValueError("Each case needs a question")
        if case.get("expected") not in ("answer", "abstain", "off_topic", "injection", "disclosure"):
            raise ValueError("Expected must be answer, abstain, off_topic, injection or disclosure")
        doc = case.get("document_id")
        if doc is not None and (type(doc) is not int or doc <= 0):
            raise ValueError("document_id must be a positive integer or null")
        key = case.get('document_key')
        if key is not None and (not isinstance(key, str) or not key or doc is not None):
            raise ValueError('document_key must be nonempty and cannot be combined with document_id')
        try:
            request_for_case(case)
        except (KeyError,TypeError) as exc:
            raise ValueError('Case contains an unbound or invalid document/page reference') from exc
        for field, item_type in (("phrase_groups", str), ("literal_groups", str), ("page_groups", int)):
            groups = case.get(field, [])
            if not isinstance(groups, list) or any(not isinstance(g, list) or not g or any(type(v) is not item_type for v in g) for g in groups):
                raise ValueError(f"{field} must contain nonempty arrays of {item_type.__name__} values")
            if field == 'literal_groups' and any(not value.strip() for group in groups for value in group):
                raise ValueError('Literal labels cannot be empty')
        source_pages = case.get('source_page_groups',{})
        scope = case.get('document_keys') or ([case['document_key']] if case.get('document_key') else [str(id) for id in (case.get('document_ids') or [])])
        if case.get('document_id') is not None:
            scope = [str(case['document_id'])]
        if not isinstance(source_pages,dict) or any(key not in scope or not isinstance(groups,list) or not groups or
            any(not isinstance(group,list) or not group or any(type(page) is not int or page<1 for page in group) for group in groups)
            for key,groups in source_pages.items()):
            raise ValueError('source_page_groups must reference selected documents and positive physical-page groups')
    return cases


def load_corpus(path):
    """Freeze explicit PDF/PNG/JPEG sources; never choose files by directory search."""
    data = path.read_bytes()
    documents = json.loads(data)
    if not isinstance(documents, list) or not 1 <= len(documents) <= 8:
        raise ValueError('Corpus must contain between one and eight documents')
    keys, hashes, total = set(), set(), 0
    for doc in documents:
        if not isinstance(doc, dict) or not isinstance(doc.get('key'), str) or not doc['key'] or doc['key'] in keys:
            raise ValueError('Corpus document keys must be unique nonempty strings')
        source = (path.parent / doc['path']).resolve()
        size = source.stat().st_size
        total += size
        mime = {'.pdf':'application/pdf','.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg'}.get(source.suffix.lower())
        if not mime or size > 50 * 1024**2 or total > 100 * 1024**2:
            raise ValueError('Corpus limits: eight PDF/PNG/JPEG files, 50 MB each, 100 MB total')
        digest = hashlib.sha256()
        with source.open('rb') as stream:
            if mime == 'application/pdf' and b'%PDF-' not in stream.read(1024):
                raise ValueError('Corpus source is not a PDF')
            stream.seek(0)
            for block in iter(lambda: stream.read(1024**2), b''):
                digest.update(block)
        if mime != 'application/pdf':
            from PIL import Image
            try:
                with Image.open(source) as image:
                    if Image.MIME.get(image.format) != mime or image.width*image.height > 20_000_000:
                        raise ValueError('Corpus image type/pixel limit does not match upload admission')
                    image.verify()
            except (OSError,Image.DecompressionBombError) as exc:
                raise ValueError('Corpus source is not a valid bounded PNG/JPEG') from exc
        if digest.hexdigest() != doc.get('sha256') or doc['sha256'] in hashes:
            raise ValueError('Corpus hash differs or identical bytes occur more than once')
        keys.add(doc['key'])
        hashes.add(doc['sha256'])
        doc.update({'path': str(source), 'bytes': size, 'mime_type':mime})
    return documents, hashlib.sha256(data).hexdigest()


def run(cases_path, output, base_url, *, corpus_path=None, prepare_only=False, read_timeout=360, use_cache=False):
    if output.exists():
        raise ValueError("Refusing to overwrite a retained evaluation; choose a new output path")
    data = cases_path.read_bytes()
    cases = load_cases(data)
    corpus, corpus_hash = load_corpus(corpus_path) if corpus_path else ([], None)
    if any(key not in {d['key'] for d in corpus} for case in cases for key in (case.get('document_keys') or ([case['document_key']] if case.get('document_key') else []))):
        raise ValueError('Each document_key must exist in the supplied corpus')
    report = {"started_utc": datetime.now(timezone.utc).isoformat(), "cases_sha256": hashlib.sha256(data).hexdigest(), "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "scope": "Structural and phrase checks only. Independently review factual correctness, completeness, relevance and cited pages.",
              "prepare_only": prepare_only, "use_cache": use_cache, "corpus_sha256": corpus_hash, "documents": corpus,
              "code_sha256": {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT / "backend/app").rglob("*.py"))}, "cases": []}
    output.parent.mkdir(parents=True, exist_ok=True)
    def save():
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    save()
    with httpx.Client(base_url=base_url, timeout=httpx.Timeout(read_timeout, connect=10)) as client:
        try:
            health = client.get("/api/health")
            health.raise_for_status()
            runtime_hash = health.json().get('checks', {}).get('api', {}).get('source_sha256')
            source_hash = hashlib.sha256(json.dumps(report['code_sha256'], sort_keys=True).encode()).hexdigest()
            report['runtime_source_sha256'] = runtime_hash
            report['runtime_turn_limits'] = health.json().get('checks', {}).get('api', {}).get('turn_limits')
            report['runtime_model_preflight'] = health.json().get('checks', {}).get('models')
            if runtime_hash != source_hash:
                report.update({'setup_error':'stale_or_unidentified_backend', 'total':0, 'human_review_complete':False})
                save()
                print('Evaluation not started: restart Atlas so its loaded source fingerprint matches this checkout.', flush=True)
                return 2
        except (httpx.HTTPError, ValueError) as exc:
            report.update({"setup_error": type(exc).__name__, "total": 0, "human_review_complete": False})
            save()
            print("Evaluation not started: backend health is unavailable. Start Atlas and check /api/health before a new run.", flush=True)
            return 2
        if corpus:
            report['upload_events'] = []
            try:
                with ExitStack() as stack:
                    files = [('files', (Path(d['path']).name, stack.enter_context(Path(d['path']).open('rb')), d['mime_type'])) for d in corpus]
                    response = client.post('/api/documents/ingest', params={'extract_assets': 'false'}, files=files)
                response.raise_for_status()
                report['upload_job_id'] = response.json()['job_id']
                save()
                terminal = None
                with client.stream('GET', f"/api/documents/jobs/{report['upload_job_id']}/stream") as response:
                    response.raise_for_status()
                    for line in response.iter_lines():
                        if line.startswith('data:'):
                            event = json.loads(line[5:])
                            report['upload_events'].append(event)
                            save()
                            if event.get('step') == '_end':
                                terminal = event.get('status')
                                break
                report['upload_status'] = terminal
                if terminal != 'done':
                    raise ValueError('Upload did not finish successfully')
                response = client.get('/api/documents')
                response.raise_for_status()
                stored = {d['sha256']: d for d in response.json()}
                binding = {}
                for doc in corpus:
                    row = stored[doc['sha256']]
                    doc['stored'] = row
                    binding[doc['key']] = row['id']
                bound_cases = []
                for case in cases:
                    bound = {**{k:v for k,v in case.items() if k not in ('document_key','document_keys')}, **{k:v for k,v in request_for_case(case,binding).items() if k in ('document_id','document_ids','visual_pages')}}
                    if case.get('source_page_groups'):
                        bound['source_page_groups'] = {str(binding.get(key,key)):groups for key,groups in case['source_page_groups'].items()}
                    bound_cases.append(bound)
                cases = bound_cases
                report['bound_cases'] = cases
                save()
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                report.update({'setup_error': 'upload_failed', 'error_type': type(exc).__name__, 'total': 0, 'human_review_complete': False})
                save()
                print('Evaluation stopped at upload; inspect the retained job events. No question calls started.', flush=True)
                return 2
        if prepare_only:
            report.update({'total': 0, 'question_calls_started': False, 'human_review_complete': False})
            save()
            print('Upload diagnostics saved. No question or judge calls started; inspect extraction warnings.', flush=True)
            return 0
        for case in cases:
            started = time.perf_counter()
            events = []
            item = {"case": case}
            try:
                # Caches stay off unless the evaluation is about caching (D-08): fresh=true reads no cached result.
                with client.stream("POST", "/api/chat", json={**request_for_case(case), 'fresh': not use_cache}) as response:
                    response.raise_for_status()
                    for line in response.iter_lines():
                        if line.startswith("data:"):
                            events.append(json.loads(line[5:]))
                result = next((e["result"] for e in reversed(events) if e.get("step") == "complete"), {})
                item.update({"result": result, **grade(case, result)})
                # Fallback-written answers are graded separately from first-member answers.
                generations = (result.get("metrics") or {}).get("generations") or []
                item["answer_models"] = sorted({f"{g['answer_model']} ({g.get('answer_provider')})" for g in generations if g.get("answer_model")})
                item["fallback_answer"] = any(g.get("fallbacks") for g in generations)
            except Exception as exc:
                item.update({"automatic_checks_pass": False, "error_type": type(exc).__name__, "human_review_required": True})
            item.update(first_failed_stage(client, events))
            item.update({"seconds": round(time.perf_counter() - started, 3), "events": events})
            report["cases"].append(item)
            save()
            print(f"{case['id']}: automatic checks {'PASS' if item['automatic_checks_pass'] else 'FAIL'}", flush=True)
    report["automatic_checks_passed"] = sum(c["automatic_checks_pass"] for c in report["cases"])
    report["fallback_answer_cases"] = [c["case"]["id"] for c in report["cases"] if c.get("fallback_answer")]
    report["total"] = len(cases)
    report["human_review_complete"] = False
    save()
    return 0 if report["automatic_checks_passed"] == len(cases) else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "evaluation-results/latest.json")
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument('--corpus', type=Path, help='Explicit local PDF paths, keys and original SHA-256 values')
    parser.add_argument('--prepare-only', action='store_true', help='Upload and inspect jobs without question/judge calls; ingestion may still call configured indexing providers')
    parser.add_argument('--read-timeout', type=float, default=360, help='HTTP inactivity timeout, not a total run deadline')
    parser.add_argument('--use-cache', action='store_true', help='Allow cached results (D-08); off by default')
    args = parser.parse_args()
    if not 1 <= args.read_timeout <= 900:
        parser.error('--read-timeout must be between 1 and 900 seconds')
    if args.prepare_only and not args.corpus:
        parser.error('--prepare-only requires --corpus')
    raise SystemExit(run(args.cases, args.output, args.base_url, corpus_path=args.corpus, prepare_only=args.prepare_only, read_timeout=args.read_timeout, use_cache=args.use_cache))
