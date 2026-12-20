"""Live streaming check for the native local streaming engine.

With no --file the run records from the real microphone; with --file it
replays a wav file at microphone pace. Either way it prints every preview the
product would show, with the delay from speech start to each update.
No cloud, no history.
"""
from __future__ import annotations

import json
import hashlib
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from vdict.audio import read_wave
from vdict.config import validate
from vdict.core import Core

ROOT = Path(__file__).resolve().parents[1]


class MemoryHistory:
    def __init__(self):
        self.lock = threading.RLock()
        self.items = {}
        self.calls = []

    def call(self, attempt):
        self.calls.append(dict(attempt))

    def put(self, item):
        self.items[item['id']] = dict(item)

    def close(self):
        pass


def file_microphone(pcm, blocksize_ms):
    """Paces a wav file like the microphone does, so previews appear live."""
    class FileMicrophone:
        def __init__(self, config, audio):
            self.audio = audio
            self.error = None
            self.last_frame = time.perf_counter()
            self.metrics = {}

        def start(self):
            block = int(16000 * blocksize_ms / 1000) * 2

            def pump():
                for offset in range(0, len(pcm), block):
                    time.sleep(blocksize_ms / 1000)
                    self.last_frame = time.perf_counter()
                    self.audio.append(pcm[offset:offset + block])

            threading.Thread(target=pump, daemon=True).start()

        def stop(self):
            self.audio.finish()

    return FileMicrophone


def run_live(args, config):
    rounds = getattr(args, 'rounds', 1)
    if not 1 <= rounds <= 10:
        raise ValueError('--rounds 必须在 1–10 之间')
    seconds = float(args.seconds)
    if not 1 <= seconds <= 120:
        raise ValueError('--seconds 必须在 1–120 之间')
    engine = getattr(args, 'engine', None) or config['engine']
    if engine not in ('local', 'local-http'): raise ValueError('local live 仅支持 local/local-http')
    cfg = validate({**config, 'engine': engine, 'mode': 'quick', 'history_enabled': False,
                    'mic_warm': False, 'retain_failed_audio': False, 'local_cloud_fallback': False})
    if getattr(args, 'refine', None) is not None:
        cfg['local_refine'] = args.refine
    def blocked(*args): raise AssertionError('现场本地测试禁止云端请求')
    from vdict.providers import Providers
    core = Core(cfg, blocked, MemoryHistory(), provider_factory=lambda key, call: Providers(key, call, authorize=blocked))
    reports = []
    try:
        for index in range(rounds):
            print(f'连续会话 {index + 1}/{rounds}', flush=True)
            reports.append(_run_live_round(args, cfg, core, index + 1))
    finally:
        core.shutdown()
    code = 0 if all(report['exit_code'] == 0 for report in reports) else 1
    if rounds > 1:
        run = ROOT / 'validation/runs' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-local-live-series')
        run.mkdir(parents=True, exist_ok=False)
        summary = {'run_id': run.name, 'kind': 'local-live-series', 'shared_core_and_model': True,
                   'rounds': rounds, 'exit_code': code, 'cloud_calls': 0, 'clipboard_access': False,
                   'product_history_access': False, 'audio_saved': False,
                   'reports': [{'run_id': r['run_id'], 'state': r['state'], 'exit_code': r['exit_code'],
                                'path': '../' + r['run_id'] + '/report.json'} for r in reports]}
        (run / 'report.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'series_report': str(run / 'report.json'), 'exit_code': code}, ensure_ascii=False), flush=True)
    return code


def _run_live_round(args, cfg, core, round_index):
    seconds = float(args.seconds)
    source = getattr(args, 'file', None)
    engine = cfg['engine']
    started_utc = datetime.now(timezone.utc).isoformat()
    source_names = ['vdict/config.py', 'vdict/local_stream.py', 'vdict/providers.py',
                    'vdict/core.py', 'vdict/audio.py', 'validation/local_live.py', 'sm.py']
    manifest = [{'path': name, 'sha256': hashlib.sha256((ROOT/name).read_bytes()).hexdigest()}
                for name in source_names]
    started = time.perf_counter()
    events = []
    previews = []
    done = threading.Event()

    def emit(event):
        events.append(event)
        if event['type'] == 'preview':
            previews.append({'at_ms': round((time.perf_counter() - started) * 1000),
                             'text': event.get('text')})
            print(f"[{previews[-1]['at_ms']:>6} ms] {event.get('text')}", flush=True)
        elif event['type'] == 'complete':
            done.set()
    core.emit = emit
    pcm = b''
    microphone = None
    if source:
        pcm = read_wave(Path(source)).pcm()
        seconds = max(seconds, len(pcm) / 32000)
        microphone = patch('vdict.core.Microphone', file_microphone(pcm, cfg['blocksize_ms']))
        microphone.start()
    session = None
    error = None
    diagnostics = {}
    try:
        # The product loads the streaming model at startup; mirror that here so
        # the first preview timing reflects the steady state.
        preload = getattr(core.providers, 'preload_local', None)
        if preload and engine == 'local':
            preload(cfg).join(120)
        started = time.perf_counter()
        core._start(time.perf_counter())
        session = core.active
        if session is None:
            raise RuntimeError('麦克风启动失败')
        if source:
            print(f"回放 {source}（{len(pcm) / 32000:.1f} 秒），按实时节奏送入流式引擎……", flush=True)
        else:
            print(f"开始录音 {seconds:.0f} 秒，请现在说话……", flush=True)
        time.sleep(seconds)
        if source:
            deadline = time.perf_counter()+2
            while session.audio.size < len(pcm) and time.perf_counter() < deadline:
                time.sleep(.005)
        released_at = time.perf_counter()
        core._stop(released_at)
        if not done.wait(cfg['local_finish_timeout'] + 10):
            raise TimeoutError('现场流式识别未在时限内收尾')
        if engine == 'local': diagnostics = core.providers._local_engine(cfg).diagnostics()
    except Exception as exc:
        error = type(exc).__name__ + ': ' + str(exc)[:200]
    finally:
        if core.active and not core.active.finished:
            core._cancel(core.active)
        if microphone:
            microphone.stop()

    state = session.state if session else 'failed'
    timings = dict(session.timings) if session else {}
    first_preview = previews[0]['at_ms'] if previews else None
    report = {
        'kind': f'{engine}-live-microphone' if not source else f'{engine}-live-file-replay',
        'started_utc': started_utc,
        'finished_utc': datetime.now(timezone.utc).isoformat(),
        'manifest': manifest,
        'seconds': seconds,
        'round_index': round_index,
        'input_source': 'microphone' if not source else str(source),
        'state': state,
        'final_text': session.text if session else '',
        'error': error or (session.error if session else '启动失败'),
        'language': cfg['language'],
        'engine': engine,
        'diagnostics': diagnostics,
        'audio_metrics': dict(getattr(session.mic, 'metrics', {}) or {}) if session else {},
        'pcm_complete': session.audio.pcm() == pcm if source and session else None,
        'preview_count': len(previews),
        'first_preview_ms': first_preview,
        'previews': previews,
        'timings': timings,
        'attempts': [dict(a) for a in session.attempts] if session else [],
        'cloud_calls': 0,
        'clipboard_access': False, 'product_history_access': False, 'audio_saved': False,
        'product_version': __import__('vdict').__version__,
    }
    run = ROOT / 'validation' / 'runs' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-local-live')
    report.update(run_id=run.name, exit_code=0 if state in ('recovered', 'delivered') and not error else 1)
    run.mkdir(parents=True, exist_ok=False)
    (run / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'run_dir': str(run), 'state': state, 'preview_count': len(previews),
                      'first_preview_ms': first_preview, 'final_text': report['final_text'],
                      'cloud_calls': 0}, ensure_ascii=False), flush=True)
    return report
