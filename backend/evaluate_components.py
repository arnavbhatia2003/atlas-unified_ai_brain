"""Offline component diagnostics. Source labels are human-authored, never model-generated gold."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

# Diagnostics do not export the corpus to a trace backend. Live generation is explicit.
os.environ['LANGSMITH_TRACING'] = 'false'
os.environ['LANGCHAIN_TRACING_V2'] = 'false'

from app.services.evidence import normalized_quote, text_hash


def retrieval_metrics(returned, relevance, k):
    """Unique passage handles, missing positions nonrelevant, graded gain 2**grade-1."""
    if k <= 0:
        raise ValueError('k must be positive')
    ranked = list(dict.fromkeys(returned))[:k]
    relevant = {key for key, grade in relevance.items() if grade > 0}
    hits = [i+1 for i, key in enumerate(ranked) if key in relevant]
    gain = lambda grade: 2**grade-1
    dcg = sum(gain(relevance.get(key, 0))/math.log2(i+2) for i, key in enumerate(ranked))
    ideal = sum(gain(grade)/math.log2(i+2) for i, grade in enumerate(sorted(relevance.values(), reverse=True)[:k]))
    return {'recall_at_k': len(hits)/len(relevant) if relevant else None,
            'precision_at_k': len(hits)/k, 'reciprocal_rank': 1/hits[0] if hits else 0,
            'ndcg_at_k': dcg/ideal if ideal else None, 'k': k, 'returned_count': len(ranked),
            'relevant_passages': len(relevant)}


def map_labels(labels, passages):
    """Exact source-version/page/span mapping; generated retrieval context is excluded."""
    mapped = {}
    for label in labels:
        text = normalized_quote(label['text'])
        mapped[label['id']] = [p['citation'] for p in passages
            if p['source_sha256'] == label['source_sha256'] and p['page'] == label['page']
            and text in normalized_quote(p['text'])]
    return mapped


def label_coverage(mapping, returned, support_sets):
    found = {label for label, handles in mapping.items() if set(handles).intersection(returned)}
    return {'label_recall': len(found)/len(mapping) if mapping else None,
            'found_labels': sorted(found), 'unmapped_labels': sorted(key for key, value in mapping.items() if not value),
            'complete_support': any(set(group).issubset(found) for group in support_sets) if support_sets else None}


def load_component_cases(data):
    from evaluate import load_cases
    cases = load_cases(data)
    for case in cases:
        labels = case.get('evidence_labels', [])
        if not labels or not isinstance(labels, list):
            raise ValueError('Component cases need evidence_labels')
        ids = set()
        for label in labels:
            if not isinstance(label, dict) or not isinstance(label.get('id'), str) or not label['id'] or label['id'] in ids:
                raise ValueError('Evidence label IDs must be unique')
            ids.add(label['id'])
            if not isinstance(label.get('source_sha256'), str) or len(label['source_sha256']) != 64 or any(c not in '0123456789abcdef' for c in label['source_sha256']):
                raise ValueError('Each evidence label needs its original SHA-256')
            if type(label.get('page')) is not int or label['page'] < 1 or not isinstance(label.get('text'), str) or len(label['text'].strip()) < 4:
                raise ValueError('Each label needs a physical page and an exact supporting span')
            if type(label.get('grade', 1)) is not int or not 1 <= label.get('grade', 1) <= 3:
                raise ValueError('Relevance grade must be 1, 2 or 3')
        groups = case.get('support_sets')
        if not isinstance(groups, list) or not groups or any(not isinstance(g, list) or not g or any(v not in ids for v in g) for g in groups):
            raise ValueError('support_sets must list complete acceptable sets of label IDs')
    return cases


async def run(args):
    import asyncpg
    from dotenv import load_dotenv
    from app.config import ENV_FILE, get_settings
    load_dotenv(ENV_FILE)
    from app.workflows.retrieval import document_search, RetrievedRecord
    cases_data = args.cases.read_bytes()
    cases = load_component_cases(cases_data)
    settings = get_settings()
    report = {'started_utc': datetime.now(timezone.utc).isoformat(), 'cases_sha256': text_hash(cases_data.decode('utf-8')),
              'runner_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'grader_sha256': hashlib.sha256((Path(__file__).parent/'evaluate.py').read_bytes()).hexdigest(),
              'mode': args.mode, 'live_generation': args.live_generation, 'k': args.k,
              'configuration': {'chat_model': settings.chat_fast_model, 'embedding_model': settings.embedding_model,
                                'embeddings_enabled': settings.embeddings_enabled, 'rerank_model': settings.rerank_model},
              'code_sha256': {str(p.relative_to(Path(__file__).parent)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((Path(__file__).parent/'app').rglob('*.py'))},
              'scope': 'Component diagnostics; exact span mapping is not semantic correctness or blind acceptance.', 'cases': []}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as f:
        json.dump(report, f, indent=2)
    def save():
        temporary = args.output.with_suffix('.tmp')
        temporary.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
        temporary.replace(args.output)
    conn = await asyncpg.connect(settings.database_url, timeout=10)
    try:
        for case in cases:
            start, item = time.perf_counter(), {'case': case, 'human_review_required': True}
            try:
                async with conn.transaction(isolation='repeatable_read', readonly=True):
                    rows = await conn.fetch('''select d.id,d.sha256,c.chunk_index,c.page,c.text,c.evidence from document_chunks c
                        join document_parses d on d.id=c.document_id where ($1::bigint is null or d.id=$1) order by d.id,c.chunk_index''', case.get('document_id'))
                    passages = [{'citation': f"PDF:{r['id']}:p{r['page']}:c{r['chunk_index']}", 'source_sha256': r['sha256'],
                                 'page': r['page'], 'text': r['text'], 'evidence': json.loads(r['evidence'])} for r in rows]
                    mapping = map_labels(case['evidence_labels'], passages)
                    if args.mode == 'retrieval':
                        records = await document_search(conn, case['question'], case.get('document_id'), args.k)
                    else:
                        if any(not handles for handles in mapping.values()):
                            raise ValueError('Human-selected evidence is absent from this parse; inspect source fidelity')
                        # Supply original supporting passages; never join disjoint spans into a fabricated quote.
                        selected = set(mapping[label['id']][0] for label in case['evidence_labels'])
                        records = [RetrievedRecord(citation=p['citation'], system='human-selected evidence', text=p['text'],
                                   raw={**p['evidence'], 'source_sha256': p['source_sha256'], 'page': p['page']}) for p in passages if p['citation'] in selected]
                    item['source_mapping'] = mapping
                    item['retrieved'] = [r.model_dump() for r in records]
                    handles = [r.citation for r in records]
                    item.update(label_coverage(mapping, handles, case['support_sets']))
                    relevance = {p['citation']: max((label.get('grade', 1) for label in case['evidence_labels'] if p['citation'] in mapping[label['id']]), default=0) for p in passages}
                    whole = bool(records and records[0].raw.get('retrieval_method') in ('whole_document', 'document_overview'))
                    item['ranking'] = retrieval_metrics(handles, relevance, args.k) if args.mode == 'retrieval' and not whole else None
                    item['context_characters'] = sum(len(r.text) for r in records)
                if args.live_generation:
                    from app.workflows import chat, rubrics
                    from evaluate import grade
                    events = []
                    original_emit = chat.emit
                    chat.emit = lambda step, message, **extra: events.append({'step': step, 'message': message, **extra})
                    try:
                        evidence = {}
                        for record in records:
                            evidence[record.citation] = record.text
                        answer = await chat._stream_grounded_answer(rubrics.ASK_SCOPE, 'Sources:\n'+chat._sources_block(records, None)+'\n\nQuestion: '+case['question'], evidence, question=case['question'])
                    finally:
                        chat.emit = original_emit
                    result = {'answer': answer, 'answer_mode': 'llm' if answer else 'source_excerpts', 'citations': [{'id': r.citation} for r in records]}
                    item.update({'result': result, 'events': events, **grade(case, result)})
            except Exception as exc:
                item.update({'error_type': type(exc).__name__, 'diagnostic_failed': True})
            item['seconds'] = round(time.perf_counter()-start, 3)
            report['cases'].append(item)
            save()
            print(f"{case['id']}: complete_support={item.get('complete_support')}, diagnostic_failed={item.get('diagnostic_failed', False)}", flush=True)
    finally:
        await conn.close()
    return int(any(c.get('diagnostic_failed') or c.get('complete_support') is not True or c.get('automatic_checks_pass') is False for c in report['cases']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--mode', choices=('retrieval', 'oracle'), default='retrieval')
    parser.add_argument('--k', type=int, default=12)
    parser.add_argument('--lexical-only', action='store_true')
    parser.add_argument('--live-generation', action='store_true')
    args = parser.parse_args()
    if args.k < 1:
        parser.error('--k must be positive')
    if args.lexical_only:
        os.environ['EMBEDDINGS_ENABLED'] = 'false'
    raise SystemExit(asyncio.run(run(args)))
