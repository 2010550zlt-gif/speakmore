"""Read-only historical selection review. No cloud, audio, input or database writes."""
from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


def review(rows, calls, out, source):
    from vdict.core import Core
    from vdict.gating import VERSION
    from vdict.text_repair import PROMPT_SHA256
    selected = sorted((r for r in rows if r.get('text_processing', {}).get('operation') == 'repair'),
                      key=lambda r: r.get('created') or 0)
    if not selected: raise ValueError('没有可回顾的文本校对会话')
    target = Path(out).resolve()
    target.mkdir(parents=True, exist_ok=False)
    results = []
    for row in selected:
        processing = row['text_processing']
        candidate = processing.get('candidate')
        outcome = processing.get('outcome')
        expected = candidate if outcome in ('accepted', 'unchanged') else row['raw'] if outcome == 'fallback' else None
        attempt = next((a for a in row.get('attempts', []) if a.get('operation') == 'text_repair'), {})
        complete = attempt.get('status') == 'complete' and attempt.get('finish_reason') == 'stop'
        reason = Core._protection_reason(row['raw'], candidate, []) if isinstance(candidate, str) and candidate else None
        # Historical protected_terms are not stored. Do not claim a complete new decision replay.
        guard_selected = (row['raw'] if reason else candidate) if complete and isinstance(candidate, str) and candidate else None
        delivery = row.get('delivery') or {}
        results.append({'id': row['id'], 'time': row['time'], 'outcome': outcome,
                        'historical_reason': processing.get('reason'),
                        'historical_selection_consistent': row['text'] == expected if expected is not None else None,
                        'recorded_delivery_input_matches': delivery.get('input_text') == row['text'] if 'input_text' in delivery else None,
                        'historical_request_id': attempt.get('request_id'),
                        'offline_guard_reason': reason, 'offline_guard_selection_changed': guard_selected != row['text'] if guard_selected is not None else None,
                        'offline_guard_selected_text': guard_selected,
                        'model_ms': attempt.get('elapsed_ms'), 'first_token_ms': attempt.get('first_token_ms'),
                        'release_to_input_ms': row.get('timings', {}).get('release_to_input_ms')})
    rounds = []
    for index in range(min(3, len(results))):
        batch = results[index * len(results) // 3:(index + 1) * len(results) // 3] if len(results) >= 3 else [results[index]]
        rounds.append({'round': index + 1, 'from': batch[0]['time'], 'to': batch[-1]['time'],
                       'sessions': len(batch), 'outcomes': dict(Counter(x['outcome'] for x in batch)),
                       'selection_mismatches': sum(x['historical_selection_consistent'] is False for x in batch),
                       'offline_guard_changes': sum(x['offline_guard_selection_changed'] is True for x in batch)})
    source_bytes = json.dumps(selected, ensure_ascii=False, sort_keys=True).encode('utf-8')
    def distribution(values):
        values = sorted(v for v in values if isinstance(v, (int, float)))
        return {'count': len(values), 'median_ms': round(statistics.median(values), 1) if values else None,
                'p95_ms': round(values[max(0, math.ceil(.95*len(values))-1)], 1) if values else None,
                'min_ms': round(min(values), 1) if values else None, 'max_ms': round(max(values), 1) if values else None}
    current_traces = [r for r in selected if r.get('delivery', {}).get('service_input_sha256')]
    def llm_attempt(row):
        return next((a for a in row.get('attempts', []) if a.get('operation') == 'text_repair'), {})
    trace_summary = {
        'sessions': len(current_traces),
        'recorded_guard_versions': dict(Counter(r.get('text_processing', {}).get('guard_version', 'unknown') for r in current_traces)),
        'selection_to_delivery_mismatches': sum(r.get('text_processing', {}).get('selected_text') != r.get('delivery', {}).get('input_text') for r in current_traces),
        'service_hash_mismatches': sum(hashlib.sha256(r.get('delivery', {}).get('input_text', '').encode()).hexdigest() != r['delivery']['service_input_sha256'] for r in current_traces),
        'missing_native_hashes': sum(not r.get('delivery', {}).get('native_input', {}).get('sha256') for r in current_traces),
        'native_hash_mismatches': sum(r['delivery']['native_input']['sha256'] != hashlib.sha256(r['delivery'].get('input_text', '').encode()).hexdigest() for r in current_traces if r.get('delivery', {}).get('native_input', {}).get('sha256')),
        'receiver_readbacks': sum(bool(r.get('delivery', {}).get('receiver_observation')) for r in current_traces),
        'latency_percentile_method': 'median; p95 nearest rank; missing excluded',
        'latencies': {name: distribution(values) for name, values in {
            'asr_tail': [r.get('timings', {}).get('release_to_asr_ms') for r in current_traces],
            'llm_first_token': [llm_attempt(r).get('first_token_ms') for r in current_traces],
            'llm_complete': [llm_attempt(r).get('elapsed_ms') for r in current_traces],
            'delivery': [r.get('timings', {}).get('delivery_ms') for r in current_traces],
            'release_to_input': [r.get('timings', {}).get('release_to_input_ms') for r in current_traces]}.items()}}
    report = {'run_id': target.name, 'kind': 'read_only_history_and_offline_guard_review',
              'created_utc': datetime.now(timezone.utc).isoformat(), 'source_db': str(source),
              'all_sessions': len(rows), 'all_calls': len(calls), 'repair_sessions': len(selected),
              'outcomes': dict(Counter(x['outcome'] for x in results)),
              'historical_selection_mismatches': sum(x['historical_selection_consistent'] is False for x in results),
              'missing_delivery_payloads': sum(x['recorded_delivery_input_matches'] is None for x in results),
              'missing_request_ids': sum(not x['historical_request_id'] for x in results),
              'offline_guard_changes': sum(x['offline_guard_selection_changed'] is True for x in results),
              'guard_version': VERSION, 'offline_numeric_policy': 'equivalent', 'prompt_sha256': PROMPT_SHA256,
              'instrumented_trace_summary': trace_summary,
              'source_snapshot_sha256': hashlib.sha256(source_bytes).hexdigest(),
              'code_sha256': {str(p): hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in ('vdict/core.py', 'vdict/gating.py', 'vdict/trace.py', 'vdict/text_repair.py', 'validation/chain_review.py')},
              'rounds': rounds, 'sessions': results,
              'limits': ['历史字段缺失保持未知，不补造旧投递正文或服务请求ID。',
                         '离线回放只校验已保存原文/候选的当前护栏，历史 protected_terms 未保存；不是重新请求模型，也不是目标窗口回读。',
                         '没有同段音频参考标注，不能据改动量声称准确率。'],
              'side_effects': {'cloud_requests': 0, 'microphone': False, 'clipboard': False, 'source_database_writes': False}}
    (target / 'sessions.json').write_text(source_bytes.decode('utf-8'), encoding='utf-8')
    (target / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report
