"""WP-16 step 6: full re-resolution time on synthetic records. Offline, no database, no hosted calls.

Runs the same discover -> normalize -> resolve path as pipeline._ingest_records over the whole corpus.
Usage: python bench_resolution.py N [--embeddings] [--cap SECONDS]
--embeddings adds a random 2048-dimension vector per record through build_similarity, as when embeddings are on.
"""
import argparse
import json
import os
import random
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'backend'))
os.environ.setdefault('PYTHON_DOTENV_DISABLED', 'true')

from app.engine.resolution import resolve  # noqa: E402
from app.engine.schema_discovery import discover_schema  # noqa: E402
from app.services.pipeline import normalize_records  # noqa: E402


def corpus(n, seed=16):
    """About half register rows, a third work orders, the rest incidents; work orders and incidents cite register serials."""
    rng = random.Random(seed)
    assets = max(1, n // 2)
    systems = {'register': [], 'cmms': [], 'scada': []}
    for i in range(assets):
        systems['register'].append({'record_id': f'A{i}', 'asset_name': f'Pump unit {i}', 'serial_number': f'SN-{i:07d}',
                                    'model_number': f'MDL-{i % 50:03d}', 'location': f'Bay {i % 40}'})
    # Distinct assets per source keep serial cardinality high, so discovery treats serials as identifiers in every source.
    cited = rng.sample(range(assets), min(assets, n // 3))
    for j, i in enumerate(cited):
        systems['cmms'].append({'record_id': f'W{j}', 'serial_number': f'SN-{i:07d}', 'description': f'Replace pump seal on unit {i}',
                                'status': rng.choice(['open', 'closed'])})
    for k, i in enumerate(rng.sample(range(assets), min(assets, n - assets - n // 3))):
        # Near-collision noise: one digit off from a real serial.
        serial = f'SN-{i:07d}' if rng.random() < 0.8 else f'SN-{(i + 1) % assets:07d}'
        systems['scada'].append({'record_id': f'I{k}', 'serial_number': serial, 'description': f'High vibration alarm on pump motor {k}'})
    return systems


def rss_mb():
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / 2**20, 1)
    except ImportError:
        return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('n', type=int)
    parser.add_argument('--embeddings', action='store_true')
    parser.add_argument('--cap', type=float, default=1800)
    args = parser.parse_args()
    out = {'records': args.n, 'embeddings': args.embeddings, 'cap_seconds': args.cap}
    timer = threading.Timer(args.cap, lambda: (print(json.dumps({**out, 'status': 'cap_reached', 'rss_mb': rss_mb()}), flush=True), os._exit(3)))
    timer.daemon = True
    timer.start()
    started = time.perf_counter()
    systems = corpus(args.n)
    records = []
    for system, raws in systems.items():
        records.extend(normalize_records(system, raws, discover_schema(raws)))
    out['discover_normalize_s'] = round(time.perf_counter() - started, 2)
    similarity = None
    if args.embeddings:
        from app.services.embeddings import build_similarity
        rng = random.Random(7)
        similarity = build_similarity({r.record_id: [rng.uniform(-1, 1) for _ in range(2048)] for r in records})
    began = time.perf_counter()
    result = resolve(records, similarity=similarity)
    out.update(status='done', resolve_s=round(time.perf_counter() - began, 2), total_s=round(time.perf_counter() - started, 2),
               clusters=len(result.clusters), review_items=len(result.review_items), rss_mb=rss_mb())
    print(json.dumps(out), flush=True)


if __name__ == '__main__':
    main()
