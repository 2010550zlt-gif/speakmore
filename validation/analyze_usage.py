"""Read-only, reproducible audit of history, all original evidence and costs."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from validation.budget import Budget
from validation.effects_report import distance, normalize, percentile
from vdict.costs import estimate


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]


def latency(values):
    values = [v for v in values if isinstance(v, (float, int))]
    return {'n': len(values), 'p50_ms': percentile(values, .5), 'p95_ms': percentile(values, .95), 'max_ms': max(values) if values else None}


def accuracy(rows):
    chars = sum(len(normalize(r.get('reference', ''))) for r in rows)
    edits = sum(distance(normalize(r.get('reference', '')), normalize(r.get('text', ''))) for r in rows)
    return {'n': len(rows), 'reference_chars': chars, 'edits': edits, 'cer': edits / chars if chars else None,
            'exact': sum(normalize(r.get('reference', '')) == normalize(r.get('text', '')) for r in rows),
            'latency': latency([r.get('elapsed_ms') for r in rows])}


def analyze(db):
    con = sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        integrity = con.execute('PRAGMA integrity_check').fetchone()[0]
        if integrity != 'ok': raise RuntimeError('history integrity: ' + integrity)
        sessions = [json.loads(r[0]) for r in con.execute('SELECT data FROM sessions')]
        calls = [json.loads(r[0]) for r in con.execute('SELECT data FROM calls')]
    finally:
        con.close()
    attempts = [a for s in sessions for a in s.get('attempts', [])]
    receipts = [estimate(c.get('model'), c.get('usage')) for c in calls]
    models = []
    for path in sorted((ROOT / 'bench').glob('asr-http-*.jsonl')):
        rows = read_rows(path)
        item = {'source': str(path.relative_to(ROOT)), 'model': rows[0]['model'] if rows else None, **accuracy(rows)}
        costs = [estimate(r['model'], r.get('usage')) for r in rows]
        item['cost_cny'] = sum(c['estimate_cny'] for c in costs if c['estimate_cny'] is not None)
        item['unknown_costs'] = sum(c['estimate_cny'] is None for c in costs)
        item['over_2s'] = sum(r.get('elapsed_ms', 0) > 2000 for r in rows)
        models.append(item)
    baseline = read_rows(ROOT / 'validation/runs/20261020-real/corpus-v1.jsonl')
    base = accuracy([{**r, 'elapsed_ms': r.get('release_to_asr_ms')} for r in baseline])
    base['boundary'] = 'release_to_asr; HTTP is full request after recording, not equivalent'
    human = []
    for path in sorted((ROOT / 'validation/runs/20261020-real').glob('human*.jsonl')):
        for r in read_rows(path):
            results = [e for e in r.get('events', []) if e.get('type') == 'result']
            deliveries = [e for e in r.get('events', []) if e.get('type') == 'delivery']
            stops = [e for e in r.get('keyboard_events', []) if e.get('action') == 'stop']
            human.append({'source': path.name, 'id': r.get('id'), 'at': r.get('at'), 'status': r.get('status'),
                'human_evidence': r.get('human_evidence'), 'reference': r.get('reference'), 'received': r.get('received'),
                'normalized_edits': r.get('normalized_edits'),
                'result_to_delivery_ms': (deliveries[0]['at'] - results[0]['at'])*1000 if results and deliveries else None,
                'release_to_received_ms': (r['received_at'] - stops[-1]['at'])*1000 if r.get('received_at') and stops else None})
    # Inventory every original JSONL. Snapshot/reviewed copies do not add samples.
    inventory = []; hashes = set(); call_ids = {}; unidentified = 0; errors = []
    for folder in [ROOT / 'validation', ROOT / 'bench', ROOT / 'scratch']:
        for path in sorted(folder.rglob('*.jsonl')):
            if any(part in ('snapshot', 'snapshots', 'node_modules', '.git') for part in path.parts): continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest in hashes: continue
            hashes.add(digest)
            try: rows = read_rows(path)
            except (ValueError, UnicodeError) as exc:
                errors.append({'source': str(path.relative_to(ROOT)), 'error': str(exc)}); continue
            inventory.append({'source': str(path.relative_to(ROOT)), 'rows': len(rows), 'sha256': digest,
                'states': dict(Counter(str(r.get('status', r.get('state', 'unknown'))) for r in rows if isinstance(r, dict)))})
            for row in rows:
                if not isinstance(row, dict): continue
                for a in row.get('attempts') or []:
                    if isinstance(a, dict) and a.get('id') and a.get('model'):
                        previous = call_ids.get(a['id'])
                        if previous is None or (previous.get('usage') is None and a.get('usage') is not None):
                            call_ids[a['id']] = a
                    else: unidentified += 1
    historical_costs = [estimate(a['model'], a.get('usage')) for a in call_ids.values()]
    return {'db': str(db.resolve()), 'db_sha256': hashlib.sha256(db.read_bytes()).hexdigest(), 'integrity': integrity,
        'daily': {'sessions': len(sessions), 'calls': len(calls), 'states': dict(Counter(s['state'] for s in sessions)),
            'audio_seconds': sum(a.get('audio_seconds') or 0 for a in attempts),
            'receipt_seconds': sum((c.get('usage') or {}).get('duration', 0) for c in calls),
            'tail': latency([a.get('release_to_done_ms') for a in attempts]),
            'long_tail': latency([a.get('release_to_done_ms') for a in attempts if (a.get('audio_seconds') or 0) >= 15]),
            'recorded_cost_cny': sum(c['estimate_cny'] for c in receipts if c['estimate_cny'] is not None),
            'unknown_costs': sum(c['estimate_cny'] is None for c in receipts),
            'accuracy': None, 'accuracy_note': 'Unlabeled daily transcripts; no retained audio or independently corrected reference. CER cannot be computed.',
            'end_to_end_note': 'delivered means paste_issued, not receiver readback; old history lacks result-to-paste timing'},
        'http_models': models, 'stream_baseline': base, 'human_batches': human,
        'budget_reservations': Budget().spent(),
        'original_evidence': {'unique_files': len(inventory), 'rows': sum(i['rows'] for i in inventory), 'files': inventory, 'parse_errors': errors,
            'identified_attempts': len(call_ids), 'unidentified_attempt_entries': unidentified,
            'known_receipt_cost_cny': sum(c['estimate_cny'] for c in historical_costs if c['estimate_cny'] is not None),
            'unknown_costs': sum(c['estimate_cny'] is None for c in historical_costs),
            'note': 'Partial observed calls, deduplicated by attempt id; do not add to reservation ledger or daily totals; no complete billing export.'}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    data = analyze(args.db)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'out': str(args.out), 'daily': data['daily'], 'original_evidence': {k: v for k, v in data['original_evidence'].items() if k != 'files'}}, ensure_ascii=False))
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
