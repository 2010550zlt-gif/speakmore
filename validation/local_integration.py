"""Local-only file replay through the real Core and provider. No device/cloud access."""
from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from vdict.audio import read_wave
from vdict.config import validate
from vdict.core import Core
from vdict.providers import Providers
from validation.compare_local import score
from validation.effects_report import distance, normalize

ROOT = Path(__file__).resolve().parents[1]
REPLAY_SETTINGS = {
    'mode': 'quick', 'history_enabled': False, 'retain_failed_audio': False,
    'local_cloud_fallback': False, 'warm': False, 'mic_warm': False,
}


def stratify(rows, hotwords):
    import re
    terms = list(hotwords.keys())

    def fold(text):
        return re.sub(r'\d+(?:[.,]\d+)*', '#', text)

    def aggregate(rs):
        chars = sum(len(normalize(r['reference'])) for r in rs) or 1
        ref_terms = [(r, [t for t in terms if t.lower() in normalize(r['reference']).lower()]) for r in rs]
        total_terms = sum(len(v) for _, v in ref_terms)
        hits = sum(1 for r, ts in ref_terms for t in ts if t.lower() in normalize(r.get('text') or '').lower())
        return {'n': len(rs),
                'cer': round(sum(distance(normalize(r['reference']), normalize(r.get('text') or '')) for r in rs) / chars, 4),
                'folded_cer': round(sum(distance(fold(normalize(r['reference'])), fold(normalize(r.get('text') or ''))) for r in rs) / chars, 4),
                'sentence_exact': sum(1 for r in rs if normalize(r['reference']) and normalize(r['reference']) == normalize(r.get('text') or '')),
                'term_recall': round(hits / total_terms, 4) if total_terms else None}

    out = {'overall': aggregate(rows), 'by_tag': {}}
    for r in rows:
        for tag in (r.get('tags') or ['legacy']):
            out['by_tag'].setdefault(tag, []).append(r)
    out['by_tag'] = {tag: aggregate(rs) for tag, rs in sorted(out['by_tag'].items())}
    return out


class MemoryHistory:
    def __init__(self): self.items = {}; self.calls = []; self.lock = threading.RLock()
    def call(self, attempt): self.calls.append(dict(attempt))
    def put(self, item): self.items[item['id']] = dict(item)
    def close(self): pass


def run_local(args, config):
    overrides = {}
    for pair in getattr(args, 'set', None) or []:
        key, sep, raw = pair.partition('=')
        if not sep or key not in config:
            raise ValueError('--set 需要已知的 KEY=VALUE')
        if key == 'engine' or key in REPLAY_SETTINGS:
            raise ValueError(f'--set 禁止覆盖 {key}（回放隔离保护）')
        try:
            overrides[key] = json.loads(raw)
        except Exception:
            overrides[key] = raw
    bundled = ROOT / 'validation/20261019-corpus/corpus/corpus.json'
    corpus_path = Path(getattr(args, 'corpus', None) or bundled).resolve()
    corpus_bytes = corpus_path.read_bytes()
    items = json.loads(corpus_bytes)['items']
    if not 1 <= args.limit <= len(items):
        raise ValueError(f'--limit 必须在 1–{len(items)} 之间')
    items = items[: args.limit]
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    run = Path(args.run_dir) if args.run_dir else ROOT / 'validation/runs' / (stamp + '-local-integration')
    engine = getattr(args, 'engine', None) or config['engine']
    if engine not in ('local', 'local-http'): raise ValueError('local test 仅支持 local/local-http')
    cfg = validate({**config, **overrides, 'engine': engine, **REPLAY_SETTINGS})
    run.mkdir(parents=True, exist_ok=False)
    source_files = ['vdict/config.py', 'vdict/core.py', 'vdict/providers.py',
                    'validation/local_integration.py', 'sm.py']
    manifest = [{'path': name, 'sha256': hashlib.sha256((ROOT / name).read_bytes()).hexdigest()}
                for name in source_files]
    report = {'run_id': run.name, 'started_utc': datetime.now(timezone.utc).isoformat(),
              'kind': 'local-core-file-replay', 'gate_layer': None, 'manifest': manifest,
              'input_source': 'existing_tts_corpus_file' if corpus_path == bundled.resolve() else 'custom_corpus_file',
              'human_evidence': False, 'engine':engine, 'warm_microphone_blocked': False,
              'microphone_access': False, 'clipboard_access': False, 'cloud_calls': 0,
              'product_history_access': False,
              'local_model': cfg['local_model'] if engine == 'local-http' else cfg['local_stream_model'],
              'local_url': cfg['local_asr_url'], 'rows': [],
              'corpus_sha256': hashlib.sha256(corpus_bytes).hexdigest()}
    def blocked(*args): raise AssertionError('Cloud calls are forbidden in local integration')
    def save():
        (run / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    for item in items:
        path = Path(item['path'])
        row = {'index': item['index'], 'reference': item['text'], 'tags': item.get('tags') or [], 'status': 'FAIL'}
        core = None
        try:
            pcm = read_wave(path).pcm()
            row.update(audio_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), audio_seconds=len(pcm)/32000)
            fed = threading.Event()
            class FileMicrophone:
                def __init__(self, config, audio):
                    self.audio = audio; self.error = None; self.last_frame = time.perf_counter(); self.metrics = {}
                def start(self):
                    # Pace the file like the microphone does, so the streaming
                    # engine really produces text while the session is open.
                    block = int(16000 * cfg['blocksize_ms'] / 1000) * 2
                    def pump():
                        for offset in range(0, len(pcm), block):
                            time.sleep(cfg['blocksize_ms'] / 1000)
                            self.last_frame = time.perf_counter()
                            self.audio.append(pcm[offset:offset + block])
                        fed.set()
                    threading.Thread(target=pump, daemon=True).start()
                def stop(self): self.audio.finish()
            history = MemoryHistory(); events = []; done = threading.Event()
            def emit(event):
                events.append(event)
                if event['type'] == 'complete': done.set()
            # Core falls back to the ordinary microphone if warm startup fails.
            # Block construction itself and fail the replay even after that fallback.
            with patch('vdict.core.Microphone', FileMicrophone), \
                 patch('vdict.core.WarmMicrophone', side_effect=AssertionError('file replay only')) as warm:
                core = Core(cfg, blocked, history, emit, provider_factory=
                            lambda key, call: Providers(key, call, authorize=blocked))
                if warm.called:
                    report['warm_microphone_blocked'] = True
                    raise RuntimeError('unexpected warm microphone initialization')
                core._start(time.perf_counter())
                session = core.active
                if not fed.wait(cfg['local_finish_timeout']): raise TimeoutError('audio feed timeout')
                row['preview_before_release'] = sum(e['type'] == 'preview' for e in events)
                core._stop(time.perf_counter())
                if not done.wait(cfg['local_finish_timeout'] + 5): raise TimeoutError('Core replay timeout')
                row.update(text=session.text, state=session.state, error=session.error, attempts=session.attempts,
                           timings=session.timings, result_events=sum(e['type']=='result' for e in events),
                           fallback_events=sum(e['type']=='asr_fallback' for e in events))
                row['status'] = 'PASS' if (session.state == 'recovered' and session.text.strip()
                    and row['result_events'] == 1 and (engine == 'local-http' or row['preview_before_release'] >= 1)
                    and row['fallback_events'] == 0 and all(a['kind']=='local' for a in session.attempts)) else 'FAIL'
        except Exception as exc:
            row['error'] = type(exc).__name__ + ': local integration failed'
        finally:
            if core: core.shutdown()
        report['rows'].append(row); save()
        print(json.dumps({k: row.get(k) for k in ('index','status','state','text','error','timings')}, ensure_ascii=False), flush=True)
    pairs = [(r['reference'], r.get('text') or '') for r in report['rows']]
    latencies = sorted(r['timings']['release_to_asr_ms'] for r in report['rows'] if r.get('timings',{}).get('release_to_asr_ms') is not None)
    report['effects'] = score(pairs)
    report['stratified'] = stratify(report['rows'], cfg.get('asr_hotwords') or {})
    report['config_overrides'] = {k: cfg[k] for k, v in overrides.items()}
    report['performance'] = {name: latencies[min(len(latencies)-1, math.ceil(len(latencies)*p)-1)] if latencies else None
                             for name,p in [('p50_ms',.5),('p95_ms',.95)]}
    report['functional'] = {'status': 'PASS' if len(report['rows']) == args.limit and all(r['status']=='PASS' for r in report['rows']) else 'FAIL',
                            'sample_count':len(report['rows'])}
    report['exit_code'] = 0 if report['functional']['status']=='PASS' else 1
    report['finished_utc'] = datetime.now(timezone.utc).isoformat(); save()
    print(json.dumps({'run_dir':str(run),'functional':report['functional'],'effects':report['effects'],
                      'performance':report['performance'],'cloud_calls':0,'exit_code':report['exit_code']}, ensure_ascii=False))
    return report['exit_code']
