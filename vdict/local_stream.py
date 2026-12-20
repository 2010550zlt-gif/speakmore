"""Native local streaming ASR: audio in continuously, text out continuously.

SenseVoice decodes speech segments that silero VAD has closed, and the still
open utterance is decoded again on a timer so the caller can show text while
the user is still speaking.
"""
from __future__ import annotations

import array
import queue
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

SAMPLE_RATE = 16000
VAD_WINDOW = 512
_STOP = object()


def refinement_issue(primary, candidate):
    """Reject structural failures and conservative factual changes; not a confidence score."""
    if not candidate.strip(): return 'empty'
    if re.findall(r'\d+(?:[.,]\d+)*', primary) != re.findall(r'\d+(?:[.,]\d+)*', candidate):
        return 'protected_token'
    candidate_words = re.findall(r'[A-Za-z]{2,}', candidate.lower())
    if any(token not in candidate_words for token in re.findall(r'[A-Za-z]{2,}', primary.lower())):
        return 'protected_token'
    for token in ('不', '没', '别'):
        if primary.count(token) != candidate.count(token): return 'negation_changed'
    return None


def samples_from_pcm(pcm: bytes) -> list:
    return [value / 32768.0 for value in array.array("h", pcm)]


@dataclass
class SpeechSegment:
    start: int
    samples: list


class QwenRefiner:
    def __init__(self, model_dir, threads=4):
        import sherpa_onnx
        root = Path(model_dir)
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
            conv_frontend=str(root / 'conv_frontend.onnx'), encoder=str(root / 'encoder.int8.onnx'),
            decoder=str(root / 'decoder.int8.onnx'), tokenizer=str(root / 'tokenizer'),
            num_threads=threads, provider='cpu', feature_dim=128,
            max_total_len=1024, max_new_tokens=256, hotwords='')

    def decode(self, samples):
        stream = self.recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        self.recognizer.decode_stream(stream)
        return stream.result.text.strip()


class SenseVoiceBackend:
    """sherpa-onnx SenseVoice decoder with silero VAD segmentation."""

    def __init__(self, model_dir, vad_model, threads=4, itn=True, max_speech_seconds=15., language='zh'):
        import sherpa_onnx

        directory = Path(model_dir)
        model = next((path for path in (directory / "model.int8.onnx", directory / "model.onnx")
                      if path.exists()), None)
        tokens = directory / "tokens.txt"
        if model is None or not tokens.exists():
            raise RuntimeError("本地流式模型缺失：" + str(directory))
        if not Path(vad_model).exists():
            raise RuntimeError("本地 VAD 模型缺失：" + str(vad_model))
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model), tokens=str(tokens), num_threads=threads, provider="cpu",
            use_itn=itn, language=language if language in ('zh', 'en', 'ja', 'ko', 'yue') else '')
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(vad_model)
        config.sample_rate = SAMPLE_RATE
        config.silero_vad.max_speech_duration = max_speech_seconds
        config.num_threads = 1
        self.vad = sherpa_onnx.VoiceActivityDetector(config, 120)
        self._vad_pending = []
        self._vad_windows = self._speech_windows = 0

    def reset(self):
        self.vad.reset()
        self._vad_pending = []
        self._vad_windows = self._speech_windows = 0

    def accept(self, samples):
        self._vad_pending.extend(samples)
        while len(self._vad_pending) >= VAD_WINDOW:
            self.vad.accept_waveform(self._vad_pending[:VAD_WINDOW])
            self._vad_windows += 1
            self._speech_windows += int(self.vad.is_speech_detected())
            del self._vad_pending[:VAD_WINDOW]

    def speech_active(self):
        return self.vad.is_speech_detected()

    def diagnostics(self):
        return {'windows': self._vad_windows, 'speech_windows': self._speech_windows,
                'speech_detected': self._speech_windows > 0}

    def flush(self):
        if self._vad_pending:
            self.vad.accept_waveform(self._vad_pending + [0.] * (VAD_WINDOW-len(self._vad_pending)))
            self._vad_pending = []
        self.vad.flush()

    def pop_segment(self):
        if self.vad.empty():
            return None
        segment = self.vad.front
        samples = SpeechSegment(int(segment.start), list(segment.samples))
        self.vad.pop()
        return samples

    def decode(self, samples):
        if not samples:
            return ""
        return self.decode_result(samples)['text']

    def decode_result(self, samples):
        stream = self.recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        self.recognizer.decode_stream(stream)
        result = stream.result
        return {'text': result.text.strip(), 'event': result.event}


class LocalStreamEngine:
    """Owns one streaming session; the model is loaded once and reused."""

    def __init__(self, cfg, backend=None, refiner=None):
        self.cfg = cfg
        self.backend = backend
        self.refiner = refiner
        self._load_lock = threading.Lock()
        self._lock = threading.Lock()
        self._queue = queue.Queue()
        self._worker = None
        self._final = ""
        self._chunks = []
        self._interim = ""
        self._segments = 0
        self._interim_interval = float(cfg.get("local_interim_interval") or .3)
        self.changed = lambda: None
        self.takeover = threading.Event()
        self.metrics = {}
        self.load_ms = None
        self.loading = False
        self._error = None
        self._abort = threading.Event()
        self._diagnostics = []
        self._recovery = {'status': 'not_needed'}
        self._refine_load_error = None
        self._refine_worker = None
        self._refine_queue = queue.Queue()

    def health(self):
        return dict(loaded=self.backend is not None, loading=self.loading, load_ms=self.load_ms,
                    decoding=bool(self._worker and self._worker.is_alive()), backlog=self._queue.qsize())

    def load(self):
        with self._load_lock:
            if self.backend is None:
                begin = time.perf_counter()
                self.backend = SenseVoiceBackend(
                    self.cfg["local_model_dir"], self.cfg["local_vad_model"],
                    threads=int(self.cfg.get("local_threads") or 4),
                    itn=bool(self.cfg.get("local_itn", True)), language=self.cfg['language'])
                self.load_ms = round((time.perf_counter()-begin)*1000)
            if self.cfg.get('local_refine') and self.refiner is None and self._refine_load_error is None:
                try:
                    self.refiner = QwenRefiner(self.cfg['local_refine_model_dir'], self.cfg['local_threads'])
                except Exception:
                    self._refine_load_error = 'model_unavailable'
        return self.backend

    def start(self):
        self.stop()
        with self._lock:
            self._final = ""
            self._chunks = []
            self._interim = ""
            self._segments = 0
            self._diagnostics = []
            self._recovery = {'status': 'not_needed'}
            self._error = None
        self.metrics = {}
        self._abort.clear()
        self._queue = queue.Queue()
        self.load().reset()
        self._refine_queue = queue.Queue()
        if self.cfg.get('local_refine') and self.refiner is not None:
            self._refine_worker = threading.Thread(target=self._refine_loop, name='local-refine', daemon=True)
            self._refine_worker.start()
        self._worker = threading.Thread(target=self._run, name="local-asr", daemon=True)
        self._worker.start()

    def feed(self, pcm: bytes):
        if pcm:
            self._queue.put(pcm)

    def text(self) -> str:
        with self._lock:
            if self._error: raise RuntimeError('本地解码线程失败') from self._error
            return self._final + self._interim

    def text_parts(self) -> tuple[str, str]:
        with self._lock:
            if self._error: raise RuntimeError('本地解码线程失败') from self._error
            return self._final, self._interim

    def diagnostics(self):
        with self._lock:
            return {'refine_enabled': bool(self.cfg.get('local_refine')),
                    'refine_load_error': self._refine_load_error,
                    'vad': getattr(self.backend, 'diagnostics', lambda: {})(),
                    'empty_recovery': dict(self._recovery),
                    'segments': [dict(row) for row in self._diagnostics]}

    def segments(self) -> int:
        with self._lock:
            return self._segments

    def finish(self, timeout=60.) -> str:
        deadline = time.perf_counter() + timeout
        self._queue.put(_STOP)
        worker = self._worker
        if worker:
            worker.join(timeout)
            if worker.is_alive(): raise TimeoutError('本地解码线程尚未收尾')
        if self._refine_worker:
            self._refine_worker.join(max(0, deadline-time.perf_counter()))
            if self._refine_worker.is_alive(): raise TimeoutError('本地复核线程尚未收尾')
        with self._lock:
            if self._error: raise RuntimeError('本地解码线程失败') from self._error
            return self._final

    def stop(self):
        self._abort.set()
        worker = self._worker
        if worker and worker.is_alive():
            self._queue.put(_STOP)
            worker.join(5)
            if worker.is_alive(): raise RuntimeError('本地解码仍在退出，请稍后重试')
        self._worker = None
        refiner = self._refine_worker
        if refiner and refiner.is_alive():
            self._refine_queue.put(_STOP)
            refiner.join(5)
            if refiner.is_alive(): raise RuntimeError('本地复核仍在退出，请稍后重试')
        self._refine_worker = None

    def _publish(self, final_text="", interim_text=""):
        with self._lock:
            if final_text:
                # 折叠在“已积累终稿 + 新段”整体上进行，跨段的"。。"才能合并；
                # _chunks 只存相对增量，保证 ''.join(_chunks) == _final。
                from .providers import collapse_repeated_punct
                merged = collapse_repeated_punct(self._final + final_text)
                head = len(self._final)
                while head and (head > len(merged) or self._final[:head] != merged[:head]):
                    head -= 1
                delta = merged[head:]
                self._final = merged
                if delta:
                    self._chunks.append(delta)
                    self._segments += 1
                else:
                    self._chunks.append('')
            self._interim = interim_text
        self.changed()

    def _decode(self, samples):
        begin = time.perf_counter()
        self.metrics.setdefault('first_decode_at', begin)
        text = self.backend.decode(samples)
        self.metrics['decode_ms'] = self.metrics.get('decode_ms', 0) + (time.perf_counter()-begin)*1000
        return text

    def _commit(self, samples):
        primary = self._decode(samples)
        with self._lock: index = len(self._chunks)
        from .providers import tail_junk_issue
        junk = tail_junk_issue(primary, self._final) if primary else None
        if junk:
            # 垃圾尾巴段不进预览也不进终稿，但保留段位（index）供复核线程对齐。
            with self._lock:
                self._chunks.append('')
                self._diagnostics.append({'audio_seconds': len(samples)/SAMPLE_RATE, 'primary': primary,
                                          'text': '', 'tail_junk': junk, 'refine_status': 'disabled',
                                          'refine_ms': 0.})
            return
        self._publish(primary)
        if not primary:
            with self._lock: self._chunks.append('')
        row = {'audio_seconds': len(samples)/SAMPLE_RATE, 'primary': primary, 'text': primary,
               'refine_status': 'disabled', 'refine_ms': 0.}
        if self.cfg.get('local_refine'):
            row['refine_status'] = self._refine_load_error or 'skipped_short'
            if self.refiner is not None and len(samples) >= SAMPLE_RATE * 1.2 and not self._abort.is_set():
                row['refine_status'] = 'pending'
                with self._lock: self._diagnostics.append(row)
                self._refine_queue.put((index, samples, row))
                return
        with self._lock: self._diagnostics.append(row)

    def _refine_loop(self):
        while True:
            item = self._refine_queue.get()
            if item is _STOP: return
            index, samples, row = item
            if self._abort.is_set():
                with self._lock: row['refine_status'] = 'cancelled'
                continue
            else:
                started = time.perf_counter()
                try:
                    text = self.refiner.decode(samples)
                    from .providers import local_quality_issue
                    issue = local_quality_issue(text, len(samples)/SAMPLE_RATE) or refinement_issue(row['primary'], text)
                    if issue:
                        with self._lock:
                            row.update(refine_status=issue, candidate=text)
                    elif not self._abort.is_set():
                        with self._lock:
                            self._chunks[index] = text
                            self._final = ''.join(self._chunks)
                            row.update(text=text, refine_status='complete')
                        self.changed()
                except Exception:
                    with self._lock: row['refine_status'] = 'failed'
                with self._lock: row['refine_ms'] = round((time.perf_counter()-started)*1000, 1)

    def _run(self):
        try:
            self._decode_loop()
        except Exception as exc:
            with self._lock: self._error = exc
            self.changed()
        finally:
            self._refine_queue.put(_STOP)

    def _recover_empty(self, pcm):
        """Recheck raw context locally; never promote an interim or decode silence."""
        from .providers import local_quality_issue
        if local_quality_issue(self._final, len(pcm) / 32000) not in ('empty', 'no_text'):
            return
        decode = getattr(self.backend, 'decode_result', None)
        if decode is None:
            return
        rows, texts = [], []
        block = SAMPLE_RATE * 15 * 2
        for offset in range(0, len(pcm), block):
            if self._abort.is_set(): return
            samples = samples_from_pcm(pcm[offset:offset + block])
            if not samples: continue
            rms = (sum(x*x for x in samples) / len(samples)) ** .5
            peak = max(abs(x) for x in samples)
            row = {'start_seconds': offset / 32000, 'audio_seconds': len(samples)/SAMPLE_RATE,
                   'rms': round(rms, 6), 'peak': round(peak, 6)}
            rows.append(row)
            if rms < .001 or peak < .005:
                row['status'] = 'low_signal'
                continue
            result = decode(samples)
            if self._abort.is_set(): return
            text = result['text']
            row['event'] = result['event']
            issue = local_quality_issue(text, len(samples)/SAMPLE_RATE)
            row['status'] = issue or ('accepted' if result['event'] in ('<|Speech|>', '<|Speech_Noise|>') else 'non_speech_event')
            if row['status'] == 'accepted': texts.append(text)
        text = ''.join(texts)
        accepted = bool(text) and local_quality_issue(text, len(pcm)/32000) is None
        with self._lock:
            self._recovery = {'status': 'accepted' if accepted else 'no_usable_text', 'chunks': rows}
            if accepted:
                self._final = text
                self._chunks = [text]
                self._segments = 1

    def _decode_loop(self):
        backend = self.load()
        pending = []
        recorded = bytearray()
        pending_start = 0
        last_interim = 0
        last_decode = time.perf_counter()
        def commit(segment):
            nonlocal pending, pending_start
            if isinstance(segment, SpeechSegment):
                end = segment.start + len(segment.samples)
                samples = segment.samples
                remove = min(len(pending), max(0, end-pending_start))
            else:
                samples = segment
                remove = min(len(pending), len(samples))
            self._commit(samples)
            pending = pending[remove:]
            pending_start += remove

        while not self._abort.is_set():
            # A timeout keeps the interim decode on schedule while the speaker
            # pauses mid-sentence.
            try:
                item = self._queue.get(timeout=.2)
            except queue.Empty:
                item = None
            if item is _STOP:
                break
            if item is not None:
                recorded.extend(item)
                samples = samples_from_pcm(item)
                pending.extend(samples)
                backend.accept(samples)
                while True:
                    segment = backend.pop_segment()
                    if segment is None:
                        break
                    commit(segment)
                    last_interim = len(recorded)
            active = getattr(backend, 'speech_active', lambda: True)()
            if active and item is not None:
                self.metrics.setdefault('speech_at', time.perf_counter())
            if not active and len(pending) > SAMPLE_RATE:
                remove = len(pending)-SAMPLE_RATE
                pending = pending[remove:]
                pending_start += remove
            interval = max(self._interim_interval, .6 if len(recorded) > 64000 else .3)
            if (pending and active and not self.takeover.is_set() and self._queue.empty()
                    and len(recorded) > last_interim
                    and (len(recorded)-last_interim >= interval*32000 or
                         item is None and time.perf_counter()-last_decode >= interval)):
                last_decode = time.perf_counter()
                last_interim = len(recorded)
                self._publish(interim_text=self._decode(pending))
        if self._abort.is_set(): return
        backend.flush()
        decoded = 0
        while True:
            segment = backend.pop_segment()
            if segment is None:
                break
            commit(segment)
            decoded += 1
        if not decoded and pending and getattr(backend, 'speech_active', lambda: True)():
            self._commit(pending)
        if self._refine_worker:
            self._refine_queue.put(_STOP)
            self._refine_worker.join()
        if self._abort.is_set(): return
        self._recover_empty(recorded)
        with self._lock: self._interim = ''
