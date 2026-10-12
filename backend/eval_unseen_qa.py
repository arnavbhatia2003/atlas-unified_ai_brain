"""Live acceptance against a gold set frozen before document upload.

Run from backend. Public originals are in the existing demo folder. Reports
retain every answer, fallback, citation and measured time; failures do not pass.
"""
import argparse
import hashlib
import json
import re
import statistics
import time
import unicodedata
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def normalized(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def median(values):
    values=[v for v in values if v is not None]
    return round(statistics.median(values),3) if values else None


def ask(client, case, documents):
    payload = {'message': case['question'], 'document_id': documents[case['filename']]['id'] if case['filename'] else None,
               'history': case.get('history', [])}
    started = time.perf_counter()
    first_status = first_answer = None
    events = []
    with client.stream('POST', '/api/chat', json=payload) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith('data:'): continue
            event = json.loads(line[5:]); events.append(event)
            elapsed = time.perf_counter()-started
            if first_status is None: first_status = elapsed
            if event.get('step') == 'token' and first_answer is None: first_answer = elapsed
    result = next((e['result'] for e in reversed(events) if e.get('step') == 'complete'), {})
    answer = result.get('answer', '')
    text = normalized(answer)
    concepts = case['expected_concepts']
    concepts_ok = all(any(normalized(term) in text for term in alternatives) for alternatives in concepts)
    if case['expected_abstention']: concepts_ok = 'do not establish' in text
    used = re.findall(r'\[(PDF:\d+:p\d+:c\d+)\]', answer)
    retrieved = {c['id'] for c in result.get('citations', []) if isinstance(c, dict)}
    pages = {int(c.split(':p')[1].split(':')[0]) for c in used}
    pages_ok = all(set(group) & pages for group in case['physical_page_groups'])
    scope_ok = all(c.startswith(f"PDF:{payload['document_id']}:") for c in used) if payload['document_id'] else True
    citations_ok = all(c in retrieved for c in used) and (bool(used) if concepts and case['expected_mode']=='llm' else True)
    if case['id']=='cross_document':
        citations_ok = citations_ok and all(any(c.startswith(f"PDF:{documents[n]['id']}:") for c in used)
            for n in ['hse-pressure-guide.pdf', 'ni-sensor-measurements.pdf'])
    mode_ok = result.get('answer_mode') == case['expected_mode']
    return {'id': case['id'], 'question':case['question'], 'document_id':payload['document_id'], 'answer':answer,
        'mode':result.get('answer_mode'), 'retrieval':result.get('retrieval_method'), 'used_citations':used,
        'total_seconds':round(time.perf_counter()-started,3), 'first_status_seconds':round(first_status,3) if first_status is not None else None,
        'first_validated_answer_seconds':round(first_answer,3) if first_answer is not None else None,
        'metrics':result.get('metrics'), 'run_id':result.get('run_id'), 'tracing_enabled':result.get('tracing_enabled'),
        'warnings':[e.get('message') for e in events if e.get('step') in ['answer_validation','retrieval_warning','coverage']],
        'concepts_ok':bool(concepts_ok),'pages_ok':bool(pages_ok),'scope_ok':bool(scope_ok),'citations_ok':bool(citations_ok),
        'passed':bool(mode_ok and concepts_ok and pages_ok and scope_ok and citations_ok)}


def main(output, reuse):
    gold_path = ROOT/'docs/atlas-unseen-gold.json'
    gold_bytes = gold_path.read_bytes()
    gold = json.loads(gold_bytes)
    report = {'scope':gold['scope'], 'gold_sha256':hashlib.sha256(gold_bytes).hexdigest(),
              'gold_prepared_at':gold['prepared_at_utc'], 'started_at_unix':time.time(),
              'timing_definition':'Model TTFT measures first streamed provider content (structured JSON), including rate-limit wait. First validated answer measures client receipt after citation validation. Token rate uses provider completion tokens, including JSON/support, over generation time after first output; never simulated answer tokens.',
              'uploads':[], 'cases':[], 'trace_verification':[],
              'code_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'backend/app').rglob('*.py')}}
    target = ROOT/output
    def save(): target.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    try:
        with httpx.Client(base_url='http://127.0.0.1:8001',timeout=420) as client:
            report['health_before'] = client.get('/api/health').json()
            before_assets = client.get('/api/assets').json()
            documents = {}
            for source in gold['sources']:
                name=source['filename']; data=(ROOT/'demo'/name).read_bytes()
                assert hashlib.sha256(data).hexdigest()==source['sha256'], 'Gold source changed'
                existing=next((d for d in client.get('/api/documents').json() if d['filename']==name),None)
                started=time.perf_counter(); searchable=None; messages=[]
                if not (reuse and existing):
                    r=client.post('/api/documents/ingest',files={'files':(name,data,'image/png' if name.endswith('.png') else 'application/pdf')})
                    r.raise_for_status()
                    with client.stream('GET',f"/api/documents/jobs/{r.json()['job_id']}/stream") as stream:
                        stream.raise_for_status()
                        for line in stream.iter_lines():
                            if not line.startswith('data:'): continue
                            ev=json.loads(line[5:]); messages.append(ev)
                            if ev.get('step')=='searchable': searchable=round(time.perf_counter()-started,3)
                            if ev.get('step')=='_end': assert ev['status']=='done',ev
                doc=next(d for d in client.get('/api/documents').json() if d['filename']==name)
                documents[name]=doc
                raw=client.get(f"/api/documents/{doc['id']}/file").content
                original_match=raw==data if name.endswith('.pdf') else raw.startswith(b'%PDF')
                assert original_match
                item={'filename':name,'id':doc['id'],'pages':doc['page_count'],'passages':doc['passages'],
                    'parser':doc['parser'],'semantic_index':doc.get('semantic_index'),'already_present':bool(existing),
                    'reused':bool(reuse and existing),'native_searchable_seconds':searchable,'finished_seconds':round(time.perf_counter()-started,3),
                    'pdf_bytes_match_or_image_viewable':original_match,'job_events':messages}
                report['uploads'].append(item);save();print('upload',name,item['finished_seconds'],doc['semantic_index'],flush=True)
                assert doc['status']=='processed' and not doc['unreadable_pages']
                assert doc.get('semantic_index')=='ready'
            assert client.get('/api/assets').json()==before_assets, 'Reference manuals created installed assets'
            for case in gold['cases']:
                result=ask(client,case,documents);report['cases'].append(result);save()
                print(case['id'],result['passed'],result['mode'],result['total_seconds'],flush=True)
            report['health_after']=client.get('/api/health').json()
        # Verify persisted remote runs, rather than equating configuration with delivery.
        load_dotenv(ROOT/'backend/.env')
        from langsmith import Client
        smith=Client()
        for case in report['cases']:
            try:
                run=smith.read_run(case['run_id'])
                children=list(smith.list_runs(project_name='atlas',trace_id=case['run_id']))
                model_runs=[r for r in children if r.run_type=='llm']
                item={'id':case['id'],'run_id':str(run.id),'url':smith.get_run_url(run=run),
                    'persisted':True,'finished':run.end_time is not None,'model_runs':len(model_runs),
                    'model_errors':[r.error[:300] for r in model_runs if r.error]}
                item['passed']=item['finished'] and (bool(model_runs) if case['mode']=='llm' else True)
            except Exception as exc:
                item={'id':case['id'],'persisted':False,'error_type':type(exc).__name__,'passed':False}
            report['trace_verification'].append(item)
        llm_cases=[c for c in report['cases'] if c['mode']=='llm']
        generations=[m for c in llm_cases for m in (c.get('metrics') or {}).get('generations',[])]
        report['summary']={'answer_passes':sum(c['passed'] for c in report['cases']),'answer_cases':len(report['cases']),
            'trace_passes':sum(t['passed'] for t in report['trace_verification']),
            'median_total_seconds':round(statistics.median(c['total_seconds'] for c in llm_cases),3),
            'median_first_answer_seconds':round(statistics.median(c['first_validated_answer_seconds'] for c in llm_cases if c['first_validated_answer_seconds'] is not None),3),
            'median_model_ttft_seconds':median(m['model_ttft_seconds'] for m in generations),
            'median_provider_tokens_per_second':median(m['tokens_per_second'] for m in generations),
            'generations_with_measurable_token_rate':sum(m['tokens_per_second'] is not None for m in generations)}
        report['passed']=all(c['passed'] for c in report['cases']) and all(t['passed'] for t in report['trace_verification'])
    except Exception as exc:
        report['passed']=False;report['error_type']=type(exc).__name__;report['error']=str(exc)[:600]
        save();raise
    save();print(json.dumps(report['summary']),flush=True)
    assert report['passed'], 'Failures are retained in the report; inspect before claiming readiness'


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',default='docs/atlas-unseen-acceptance.json')
    parser.add_argument('--reuse',action='store_true',help='Reuse originals after a code repair; never call these upload timings')
    args=parser.parse_args();main(args.output,args.reuse)
