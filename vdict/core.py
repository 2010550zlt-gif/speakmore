from __future__ import annotations

import asyncio
import copy
import queue
import re
import threading
import time
import uuid
from dataclasses import dataclass, field

from .audio import AudioBuffer, Microphone, WarmMicrophone
from .config import validate
from .providers import Cancelled, FinishTimeout, NoSpeech, Providers
from .storage import History
from .text_repair import MODEL as REPAIR_MODEL, PROMPT_VERSION
from .gating import VERSION as GUARD_VERSION, evaluate as evaluate_gate


@dataclass
class Session:
    id: str
    cfg: dict
    audio: AudioBuffer
    target: object
    notify: object
    cancel: threading.Event = field(default_factory=threading.Event)
    attempts: list = field(default_factory=list)
    raw: str = ""
    raw_preview: str = ""
    text: str = ""
    state: str = "recording"
    error: str | None = None
    started_at: float = field(default_factory=time.perf_counter)
    created_at: float = field(default_factory=time.time)
    released_at: float | None = None
    deadline: float | None = None
    release_signal: threading.Event = field(default_factory=threading.Event)
    mic: Microphone | None = None
    task: asyncio.Task | None = None
    watchdog: threading.Timer | None = None
    tail_timer: threading.Timer | None = None
    tail_start_bytes: int = 0
    stall_watchdog: threading.Timer | None = None
    finished: bool = False
    finish_lock: object = field(default_factory=threading.RLock)
    timings: dict = field(default_factory=dict)
    text_processing: dict = field(default_factory=dict)
    delivery: dict = field(default_factory=dict)


class Core:
    def __init__(self, cfg, key, history: History, emit=lambda event: None, deliver=None, provider_factory=Providers):
        self.cfg = validate(cfg); self.key = key; self.history = history; self.emit = emit; self.deliver = deliver
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self.loop.run_forever, daemon=True, name="provider-loop"); self.loop_thread.start()
        self.shutdown_lock = threading.Lock()
        self.control = queue.Queue(); self.closed = threading.Event(); self.active: Session | None = None
        self.sessions = {}; self.providers = provider_factory(key, self._usage)
        self.warm_mic = None
        if self.cfg.get("mic_warm"):
            try:
                self.warm_mic = WarmMicrophone(self.cfg)
                self.warm_mic.owner = self
                self.warm_mic.open()
            except Exception:
                self.warm_mic = None  # 热麦不可用时回退按会话冷启动，听写不中断
        self.controller = threading.Thread(target=self._control, daemon=True, name="session-control"); self.controller.start()

    def _event(self, name, s, **fields):
        self.emit({"type": name, "session_id": s.id, "at": time.perf_counter(), **fields})

    def _usage(self, attempt):
        self.history.call(attempt)

    def hotkey(self, action, at=None): self.control.put((action, at if at is not None else time.perf_counter(), None))

    def on_hotkey(self, action, at):
        # Only a hold key-up requests extra audio. UI/pipe "stop" stays immediate.
        self.hotkey("release" if action == "stop" else action, at)

    def _control(self):
        while not self.closed.is_set():
            try: action, at, sid = self.control.get(timeout=.1)
            except queue.Empty: continue
            try:
                if action in ("start", "toggle") and self.active is None: self._start(at)
                elif action == "release": self._release(at)
                elif action in ("stop", "toggle") and self.active and self.active.state == "recording": self._stop(at)
                elif action == "cancel" and self.active: self._cancel(self.active)
                elif action in ("limit", "tail_end") and self.active and self.active.id == sid and self.active.state == "recording": self._stop(at)
                elif action == "stall" and self.active and self.active.id == sid and self.active.state == "recording": self._check_stall(self.active)
            except Exception as exc: self.emit({"type": "error", "message": str(exc)})

    def _start(self, at):
        # Serialize session publication with history's active-session deletion check.
        with self.history.lock:
            if self.closed.is_set() or getattr(self, 'retiring', False) or self.active is not None: return
            s = Session(uuid.uuid4().hex, copy.deepcopy(self.cfg), AudioBuffer(self.cfg["max_seconds"]), self.deliver.capture() if self.deliver else None, self.emit)
            self.sessions[s.id] = s; self.active = s
        try:
            mic = None
            if self.warm_mic is not None and self.warm_mic.opened:
                try: mic = self.warm_mic.attach(s.audio)
                except Exception: mic = None
            if mic is None:
                s.mic = Microphone(s.cfg, s.audio); s.mic.start()
            else:
                s.mic = mic
        except Exception:
            s.state = "failed"; s.error = "麦克风启动失败，请检查设备和格式"; s.audio.discard()
            self._finish(s); return
        s.started_at = at; self._event("recording", s, config=copy.deepcopy(s.cfg))
        if s.cfg["engine"] == "local" or (s.cfg["engine"] == "stream" and
                s.cfg["stream_model"] == "qwen-audio-3.1-asr-flash-message"):
            preload = getattr(self.providers, "preload_local", None)
            if preload: preload(s.cfg)
        threading.Thread(target=self._levels, args=(s,), daemon=True, name="levels").start()
        s.watchdog = threading.Timer(s.cfg["max_seconds"], lambda: self.control.put(("limit", time.perf_counter(), s.id)))
        s.watchdog.daemon = True; s.watchdog.start()
        self._schedule_stall(s)
        s.task = asyncio.run_coroutine_threadsafe(self._recognize(s), self.loop)

    def _levels(self, s):
        while not self.closed.is_set() and self.active is s and s.state == "recording":
            level = float((getattr(s.mic, "metrics", None) or {}).get("level", 0.0))
            self._event("level", s, level=level)
            time.sleep(.06)

    def _schedule_stall(self, s):
        timer=threading.Timer(.5,lambda:self.control.put(("stall",time.perf_counter(),s.id)))
        timer.daemon=True; s.stall_watchdog=timer; timer.start()

    def _check_stall(self,s):
        last=getattr(s.mic,"last_frame",None)
        if last is not None and time.perf_counter()-last >= 2:
            s.state="failed"; s.error="麦克风连续 2 秒没有采集帧，请重新选择设备"
            if s.watchdog: s.watchdog.cancel()
            s.mic.stop()
            if s.task: s.task.cancel()
            self._finish(s)
        else: self._schedule_stall(s)

    def _release(self, at):
        s = self.active
        if not s or s.state != "recording" or s.released_at is not None: return
        tail = s.cfg['mic_tail_ms'] if s.cfg['trigger'] == 'hold' else 0
        # Never extend short taps or the recording limit. Count from the hook
        # timestamp, including time already spent in the controller queue.
        until = min(at + tail / 1000, s.started_at + s.cfg['max_seconds'])
        delay = until - time.perf_counter()
        if delay <= 0 or s.audio.size < s.cfg['min_seconds'] * 32000 or s.mic.error:
            self._stop(at)
            return
        s.released_at = at
        s.tail_start_bytes = s.audio.bound_tail(tail)
        s.timings['mic_tail_requested_ms'] = tail
        s.tail_timer = threading.Timer(delay, lambda: self.control.put(("tail_end", until, s.id)))
        s.tail_timer.daemon = True
        s.tail_timer.start()
        self._event("key_released", s, released_at=at, tail_ms=tail)

    def _stop(self, at):
        s = self.active
        if not s or s.state != "recording": return
        stop_at = at
        if s.tail_timer:
            s.tail_timer.cancel()
            at = s.released_at
            stop_at = time.perf_counter()
            s.timings['mic_tail_ms'] = (stop_at-at)*1000
        timeout = s.cfg["local_finish_timeout"] if s.cfg["engine"] in ("local", "local-http") else s.cfg["finish_timeout"]
        # Keep user-facing latency anchored to key-up, but don't spend the
        # recognition timeout on intentional capture.
        s.released_at = at; s.deadline = stop_at + timeout
        if s.watchdog: s.watchdog.cancel()
        if s.stall_watchdog: s.stall_watchdog.cancel()
        s.state = "processing"; s.mic.stop()
        stopped = time.perf_counter()
        if s.tail_timer:
            s.timings['mic_tail_audio_ms'] = (s.audio.size-s.tail_start_bytes)/32
        s.timings['release_to_mic_stopped_ms'] = (stopped-at)*1000
        s.release_signal.set()
        self._event("released", s, released_at=at, mic_stopped_at=stopped, stop_ms=(stopped-at)*1000)
        if s.mic.error:
            s.state = "failed"; s.error = s.mic.error
            if s.task: s.task.cancel()
            self._finish(s)
            return
        if s.audio.size / 32000 < s.cfg["min_seconds"]:
            s.state = "too_short"; s.error = "录音太短，请按住快捷键说完再松开"
            if s.task: s.task.cancel()
            self._finish(s)
            return

    def _cancel(self, s):
        # Publish the terminal decision before any stop/cancel can wake the
        # provider's finally block and persist the session.
        s.state = "cancelled"; s.error = "已取消"; s.audio.discard()
        s.cancel.set()
        if s.mic: s.mic.stop()
        if s.watchdog: s.watchdog.cancel()
        if s.stall_watchdog: s.stall_watchdog.cancel()
        if s.task: s.task.cancel()
        self._finish(s)

    async def _recognize(self, s):
        try:
            if s.cfg["engine"] == "local":
                s.raw = await self.providers.local_stream(
                    s, lambda text, sid: self._preview(s, text, sid))
            elif s.cfg["engine"] in ("sync", "local-http"):
                while not s.release_signal.is_set() and not s.cancel.is_set(): await asyncio.sleep(.01)
                if s.cancel.is_set(): raise Cancelled()
                if s.cfg["engine"] == "local-http":
                    s.raw = await self.providers.local_first(s, lambda reason: self._event(
                        'asr_fallback', s, reason=reason, model=s.cfg['sync_model']))
                else: s.raw = await self.providers.sync(s)
            elif s.cfg["engine"] == "stream" and s.cfg["stream_model"] == "qwen-audio-3.1-asr-flash-message":
                hybrid = getattr(self.providers, "message_with_local_draft", None)
                if hybrid:
                    s.raw = await hybrid(s, lambda text, sid, **parts: self._preview(s, text, sid, **parts))
                else:
                    s.raw = await self.providers.stream(s, lambda text, sid: self._preview(s, text, sid))
            else: s.raw = await self.providers.stream(s, lambda text, sid: self._preview(s, text, sid))
            if s.cancel.is_set() or s is not self.active: return
            if not s.raw.strip(): raise ValueError("未识别到文字")
            s.timings['release_to_asr_ms'] = (time.perf_counter()-s.released_at)*1000 if s.released_at else None
            s.text = s.raw
            if s.cfg["mode"] == "organize":
                operation = 'repair' if s.cfg['polish_model'] == REPAIR_MODEL else 'organize'
                s.text_processing.update(operation=operation, model=s.cfg['polish_model'], outcome='pending',
                                         guard_version=GUARD_VERSION)
                if operation == 'repair': s.text_processing['prompt_version'] = PROMPT_VERSION
                self._event("organizing", s, operation=operation)
                organize_started = time.perf_counter()
                try:
                    organized = await asyncio.wait_for(self.providers.organize(s, s.raw), s.cfg["polish_timeout"])
                    s.text_processing['candidate'] = organized
                    gate = evaluate_gate(s.raw, organized, s.cfg['protected_terms'], s.cfg['numeric_guard'])
                    s.text_processing['gate'] = gate
                    self._event('gate', s, decision=gate['decision'], reason=gate['reason'], checks=gate['checks'])
                    protection_reason = gate['reason']
                    if protection_reason:
                        s.text_processing['reason'] = protection_reason
                        s.text_processing['guard_violation'] = {
                            'reason': protection_reason,
                            'raw_numbers': self._numeric_signatures(s.raw),
                            'candidate_numbers': self._numeric_signatures(organized),
                            'missing_terms': [x for x in s.cfg['protected_terms'] if x and x in s.raw and x not in organized]}
                        raise ValueError("整理结果改动数字或专名")
                    s.text = organized
                    s.text_processing['outcome'] = 'unchanged' if organized == s.raw else 'accepted'
                    s.text_processing['selected_source'] = 'model_output'
                except asyncio.CancelledError:
                    s.text_processing.update(outcome='cancelled', reason='cancelled')
                    raise
                except Exception as exc:
                    s.text_processing['outcome'] = 'fallback'
                    s.text_processing.setdefault('reason', 'timeout' if isinstance(exc, TimeoutError) else getattr(exc, 'reason', type(exc).__name__))
                    s.text = s.raw
                    s.text_processing['selected_source'] = 'asr_raw_fallback'
                    self._event("fallback", s, reason=s.text_processing['reason'], operation=operation)
                finally:
                    s.timings['organize_ms'] = (time.perf_counter()-organize_started)*1000
            if s.cancel.is_set() or s is not self.active: return
            s.text_processing.setdefault('selected_source', 'asr_raw')
            s.text_processing['remote_polish_enabled'] = s.cfg['mode'] == 'organize'
            if s.cfg['mode'] == 'quick':
                s.text_processing.update(operation='passthrough', outcome='skipped', reason='remote_polish_disabled')
            s.text_processing.setdefault('gate', {'version': GUARD_VERSION, 'numeric_policy': s.cfg['numeric_guard'],
                'decision': 'not_run', 'reason': 'no_complete_candidate' if s.cfg['mode'] == 'organize' else 'quick_mode', 'checks': []})
            s.text_processing['selected_text'] = s.text
            self._event("result", s, raw=s.raw, text=s.text,
                        selected_source=s.text_processing['selected_source'])
            s.timings['release_to_result_ms'] = (time.perf_counter()-s.released_at)*1000 if s.released_at else None
            if self.deliver and s.target is not None:
                delivery_started = time.perf_counter()
                s.delivery.update(status='started', input_source=s.text_processing['selected_source'],
                                  input_text=s.text, evidence_scope='delivery_argument_only')
                try:
                    status = self.deliver(s.target, s.text, lambda: s is self.active and not s.cancel.is_set())
                except Exception as exc:
                    s.delivery.update(status='failed', error_type=type(exc).__name__)
                    raise
                finally:
                    s.timings['delivery_ms'] = (time.perf_counter()-delivery_started)*1000
                s.timings['release_to_paste_ms'] = (time.perf_counter()-s.released_at)*1000 if s.released_at and status == 'paste_issued' else None
                s.timings['release_to_input_ms'] = (time.perf_counter()-s.released_at)*1000 if s.released_at and status in ('paste_issued', 'typed_unicode') else None
                s.state = "delivered" if status in ('paste_issued', 'typed_unicode') else "recovered"
                s.delivery['status'] = status
                self._event("delivery", s, status=status,
                            input_source=s.delivery['input_source'], input_text=s.text)
            else:
                s.state = "recovered"
                s.delivery.update(status='not_attempted', reason='no_delivery_target')
        except Cancelled:
            if not s.cancel.is_set(): s.state = "cancelled"
        except NoSpeech as exc:
            s.state = 'no_speech'; s.error = str(exc)
        except FinishTimeout as exc:
            if not s.raw and not hasattr(s, 'cloud_active'): s.raw = s.raw_preview
            if s.raw: s.state = "timeout_recovered"
            else: s.state = "timeout"
            s.error = str(exc)
        except Exception as exc:
            s.state = "failed"; s.error = str(exc)[:300]
        finally:
            if s is self.active:
                if getattr(s, 'local_candidate', None) and not s.cancel.is_set() and not s.raw:
                    s.text = s.local_candidate
                    s.text_processing.update(selected_source='local_candidate', selected_text=s.text,
                                             reason=s.error, outcome='manual_only')
                    s.error = '云端识别失败，已保留本机候选'
                self._finish(s)

    def _preview(self, s, text, sid, *, committed_text=None, draft_text=None, preview_source=None):
        if sid == s.id and s is self.active and not s.cancel.is_set():
            if text:
                now = time.perf_counter()
                elapsed = (now - s.started_at) * 1000
                s.timings.setdefault('first_preview_ms', elapsed)
                s.timings['last_preview_at'] = now
                # Attribute the preview chain without changing the HUD event contract:
                # local draft carries committed_text; a plain preview is cloud for
                # stream engines and local for the standalone local engine.
                source = preview_source or ('local-draft' if committed_text is not None
                                            else ('local' if (getattr(s, 'cfg', None) or {}).get('engine') == 'local' else 'cloud'))
                s.timings.setdefault('first_preview_source', source)
                if source == 'local-draft':
                    s.timings['draft_updates'] = s.timings.get('draft_updates', 0)+1
                    s.timings.setdefault('first_local_draft_ms', elapsed)
                elif source == 'cloud':
                    s.timings.setdefault('first_cloud_preview_ms', elapsed)
                    if 'first_local_draft_ms' in s.timings:
                        s.timings.setdefault('cloud_superseded_draft_ms', elapsed)
            s.raw_preview = text
            fields = {"text": text}
            if committed_text is not None:
                fields.update(committed_text=committed_text, draft_text=draft_text or "",
                              preview_source=preview_source or "asr")
            self._event("preview", s, **fields)

    @staticmethod
    def _numeric_signatures(text):
        from .gating import numeric_mentions
        return [(x['value'], x['unit']) for x in numeric_mentions(text)]

    @staticmethod
    def _protection_reason(raw, output, terms):
        return evaluate_gate(raw, output, terms)['reason']

    @staticmethod
    def _changes_protected(raw, output, terms):
        return Core._protection_reason(raw, output, terms) is not None

    def _finish(self, s):
        with s.finish_lock:
            if s.finished: return
            s.finished = True
        if s.tail_timer: s.tail_timer.cancel()
        if s.mic: s.mic.stop()
        if s.watchdog: s.watchdog.cancel()
        if s.stall_watchdog: s.stall_watchdog.cancel()
        if s.state in ("cancelled",) : s.audio.discard()
        else:
            now = time.perf_counter()
            if hasattr(s.audio, 'first_frame_at'):
                s.timings['first_frame_ms'] = (s.audio.first_frame_at-s.started_at)*1000
            if 'speech_ms' in s.timings and 'first_preview_ms' in s.timings:
                s.timings['speech_to_preview_ms'] = s.timings['first_preview_ms']-s.timings['speech_ms']
            s.timings['release_to_complete_ms'] = (now-s.released_at)*1000 if s.released_at else None
            audio_retained = bool(s.cfg["retain_failed_audio"] and s.state in ("failed", "timeout") and self.history.save_recovery_audio(s.id, s.audio.pcm()))
            item = {"id": s.id, "created": time.time(), "raw": s.raw, "text": s.text, "state": s.state, "error": s.error,
                    "audio_retained": audio_retained, 'mode': s.cfg['mode'], 'engine': s.cfg['engine'],
                    'timings': dict(s.timings), 'audio_metrics': dict(getattr(s.mic, 'metrics', {}) or {}),
                    'text_processing': dict(s.text_processing),
                    'delivery': dict(s.delivery),
                    "attempts": [{k: v for k,v in a.items() if k not in ("key",)} for a in s.attempts]}
            self.history.put(item)
        self._event("complete", s, state=s.state, error=s.error, timings=dict(s.timings),
                    text=s.text if s.text_processing.get('selected_source') == 'local_candidate' else None)
        self.sessions.pop(s.id, None)
        if self.active is s: self.active = None

    def status(self): return {"active": self.active.id if self.active else None, "state": self.active.state if self.active else "idle", "key_available": bool(self.key.available())}

    def shutdown(self):
        with self.shutdown_lock:
            if self.closed.is_set(): return
            self.closed.set()
            if self.active: self._cancel(self.active)
            if self.warm_mic: self.warm_mic.close()
            asyncio.run_coroutine_threadsafe(self.providers.shutdown(), self.loop).result(2)
            self.loop.call_soon_threadsafe(self.loop.stop); self.loop_thread.join(2)
            if not self.loop.is_running(): self.loop.close()
            self.history.close()
