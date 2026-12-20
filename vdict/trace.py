"""Local trace projection. Never reconstruct unrecorded historical requests."""
from __future__ import annotations

import copy
import hashlib


def only(data, names):
    return {key: clean_metadata(data[key]) for key in names if key in (data or {})}


def clean_metadata(value):
    """Defense in depth for nested metrics; transcript string contents stay intact."""
    if isinstance(value, dict):
        blocked = ('key', 'api_key', 'headers', 'authorization', 'audio', 'pcm', 'raw_audio', 'credential', 'credentials')
        return {key: clean_metadata(v) for key, v in value.items() if str(key).lower() not in blocked}
    if isinstance(value, (tuple, list)): return [clean_metadata(v) for v in value if not isinstance(v, bytes)]
    if isinstance(value, bytes): return None
    return copy.deepcopy(value)


def view(item):
    if not item: return None
    row = only(item, ('id', 'created', 'state', 'mode', 'engine', 'raw', 'text', 'error', 'audio_metrics'))
    row['timings'] = {k: v for k, v in (item.get('timings') or {}).items()
                      if isinstance(v, (int, float, type(None))) or k == 'first_preview_source'}
    processing = item.get('text_processing') or {}
    row['text_processing'] = only(processing, ('remote_polish_enabled', 'operation', 'model', 'prompt_version', 'guard_version', 'candidate',
        'response_text', 'normalization', 'attempt_id', 'outcome', 'reason', 'guard_violation', 'gate', 'selected_source', 'selected_text'))
    request = processing.get('request_payload')
    if isinstance(request, dict):
        safe = only(request, ('model', 'temperature', 'max_tokens', 'enable_thinking', 'stream', 'stream_options'))
        if 'stream_options' in safe: safe['stream_options'] = only(safe['stream_options'], ('include_usage',))
        safe['messages'] = [only(message, ('role', 'content')) for message in request.get('messages', [])
                            if isinstance(message, dict) and isinstance(message.get('content'), str)]
        row['text_processing']['request_payload'] = safe
    delivery = item.get('delivery') or {}
    row['delivery'] = only(delivery, ('status', 'input_source', 'input_text', 'evidence_scope', 'error_type', 'reason',
        'service_input_sha256', 'service_input_chars', 'native_input', 'phases', 'write_phases', 'unicode_fallback', 'unicode_reason', 'receiver_observation'))
    row['attempts'] = []
    for attempt in item.get('attempts') or []:
        safe = only(attempt, ('id', 'model', 'kind', 'purpose', 'operation', 'status', 'reason', 'quality_issue', 'error_type',
            'elapsed_ms', 'release_to_done_ms', 'first_token_ms', 'audio_seconds', 'usage', 'finish_reason',
            'response_model', 'request_id', 'response_id', 'http_status', 'chunk_count', 'input_sha256',
            'output_sha256', 'response_sha256', 'prompt_version', 'prompt_sha256', 'local_diagnostics',
            'model_request', 'first_result_ms', 'first_intermediate_ms', 'intermediate_count', 'sentence_count'))
        if 'input_info' in attempt:
            safe['input_info'] = only(attempt['input_info'], ('transport', 'sample_rate', 'channels', 'encoding',
                'language', 'configured_language', 'use_itn', 'threads', 'vad_max_speech_seconds', 'interim_interval',
                'context_applied', 'hotwords_applied', 'note', 'started', 'pcm_bytes', 'frames', 'audio_seconds', 'pcm_sha256'))
        row['attempts'].append(safe)
    text = delivery.get('input_text')
    digest = hashlib.sha256(text.encode('utf-8')).hexdigest() if isinstance(text, str) else None
    observation = delivery.get('receiver_observation') or {}
    row['integrity'] = {
        'selected_equals_delivery': processing.get('selected_text') == text if 'selected_text' in processing and text is not None else None,
        'service_equals_delivery': digest == delivery['service_input_sha256'] if digest and delivery.get('service_input_sha256') else None,
        'native_equals_delivery': digest == delivery['native_input'].get('sha256') if digest and delivery.get('native_input') else None,
        'receiver_observed': bool(observation),
        'receiver_equals_delivery': observation.get('text') == text if observation and text is not None else None}
    row['missing'] = [name for name, present in (
        ('actual_model_request', bool(request) or any(a.get('model_request') for a in row['attempts'])),
        ('asr_input_metadata', any(a.get('input_info') for a in row['attempts'])),
        ('recorded_gate_checks', bool(processing.get('gate'))),
        ('delivery_input', text is not None),
        ('receiver_readback', bool(delivery.get('receiver_observation')))) if not present]
    return row


def active_view(session):
    return view({'id': session.id, 'created': session.created_at, 'state': session.state,
                 'mode': session.cfg['mode'], 'engine': session.cfg['engine'], 'raw': session.raw or session.raw_preview,
                 'text': session.text, 'timings': dict(session.timings), 'text_processing': dict(session.text_processing),
                 'delivery': dict(session.delivery), 'attempts': list(session.attempts)})


def summary(item):
    row = view(item)
    return {**only(row, ('id', 'created', 'state', 'mode', 'engine', 'error', 'timings', 'missing', 'integrity')),
            'excerpt': (row.get('text') or row.get('raw') or '')[:120],
            'outcome': row['text_processing'].get('outcome'), 'reason': row['text_processing'].get('reason'),
            'guard_version': row['text_processing'].get('guard_version')}
