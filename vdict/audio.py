from __future__ import annotations

import queue
import threading
import time
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soxr


@dataclass(frozen=True)
class Frame:
    sequence: int
    pcm: bytes


class AudioBuffer:
    """Snapshot and subscription share one lock: every frame has exactly one owner."""
    def __init__(self, seconds=120):
        self.limit = int(seconds * 32000)
        self.lock = threading.RLock()
        self.frames: list[Frame] = []
        self.size = 0
        self.closed = False
        self.finished = threading.Event()
        self.sinks = set()

    def append(self, pcm: bytes):
        with self.lock:
            if self.closed: return
            pcm = pcm[:max(0, self.limit - self.size)]
            if not pcm: return
            if not self.frames: self.first_frame_at = time.perf_counter()
            f = Frame(len(self.frames), pcm)
            self.frames.append(f); self.size += len(pcm)
            for sink in self.sinks: sink.put_nowait(f)

    def bound_tail(self, milliseconds):
        """Bound audio retained after key-up even if the timer is scheduled late."""
        with self.lock:
            self.limit = min(self.limit, self.size + int(milliseconds * 16) * 2)
            return self.size

    def subscribe(self):
        with self.lock:
            sink = queue.Queue()  # total data bounded by the recording limit
            snapshot = tuple(self.frames)
            if self.closed: sink.put_nowait(None)
            else: self.sinks.add(sink)
            return snapshot, sink

    def unsubscribe(self, sink):
        with self.lock: self.sinks.discard(sink)

    def finish(self):
        with self.lock:
            if self.closed: return
            self.closed = True
            for sink in self.sinks: sink.put_nowait(None)
            self.finished.set()

    def pcm(self):
        with self.lock: return b"".join(f.pcm for f in self.frames)

    def discard(self):
        with self.lock:
            self.finish(); self.frames.clear(); self.size = 0


class Converter:
    def __init__(self, rate: int, channels: int):
        if channels < 1 or rate < 8000 or rate > 192000: raise ValueError("不支持的音频格式")
        self.channels = channels
        self.resampler = soxr.ResampleStream(rate, 16000, 1, dtype="float32", quality="HQ") if rate != 16000 else None

    def convert(self, samples, last=False) -> bytes:
        samples = np.asarray(samples, dtype=np.float32).reshape(-1, self.channels).mean(axis=1)
        if self.resampler: samples = self.resampler.resample_chunk(samples, last=last)
        return (np.clip(samples, -1, 1) * 32767).round().astype("<i2").tobytes()


class PCM16Resampler:
    """Session-owned mono PCM conversion; flush delayed samples before finish."""
    def __init__(self, source_rate, target_rate):
        self.stream = (soxr.ResampleStream(source_rate, target_rate, 1, dtype="float32", quality="HQ")
                       if source_rate != target_rate else None)

    def convert(self, pcm, last=False):
        if self.stream is None:
            return pcm
        # Float conversion avoids SOXR's randomized int16 dither: retries must
        # send identical PCM for the same source and retain a stable trace hash.
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        output = self.stream.resample_chunk(samples, last=last)
        return np.clip(output.round(), -32768, 32767).astype("<i2").tobytes()


def sounddevice():
    from .sounddevice_compat import load

    return load()


def devices():
    sd = sounddevice()
    apis = sd.query_hostapis()
    return [{"index": i, "name": d["name"], "hostapi": apis[d["hostapi"]]["name"],
             "channels": int(d["max_input_channels"]), "rate": int(d["default_samplerate"]),
             "id": {"name": d["name"], "hostapi": apis[d["hostapi"]]["name"]}}
            for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]


def refresh_devices(sd) -> bool:
    """PortAudio 的设备列表按进程初始化时快照，热插拔后不会自动更新。

    强制重扫一次；返回 False 表示底层不支持或重扫失败，调用方按原错误处理。
    只允许在没有活动音频流时调用（会话启动失败路径满足该条件）。
    """
    try:
        # sounddevice 0.5 renamed the PortAudio teardown call.
        terminate = getattr(sd, "_exit", None) or getattr(sd, "_terminate", None)
        if terminate is None: return False
        terminate()
        sd._initialize()
        return True
    except Exception:
        return False


def resolve(spec):
    sd = sounddevice()
    available = devices()
    if spec is None:
        idx = int(sd.default.device[0])
        hits = [d for d in available if d["index"] == idx]
    elif isinstance(spec, dict):
        hits = [d for d in available if d["id"] == spec]
    elif isinstance(spec, int): hits = [d for d in available if d["index"] == spec]
    else: hits = [d for d in available if str(spec).lower() in d["name"].lower()]
    if len(hits) != 1: raise RuntimeError("设备不存在或名称不唯一，请重新选择设备及后端")
    return hits[0]


def negotiate_output(sd, device=None, rate=None, channels=None):
    """Pick an output format the device actually accepts."""
    if rate:
        rates = [int(rate)]
    else:
        try:
            native = int(sd.query_devices(device, "output")["default_samplerate"])
        except Exception:
            native = 0
        rates = ([native] if native else []) + [r for r in (44100, 48000, 32000, 22050, 16000) if r != native]
    wanted = [int(channels)] if channels else [1, 2]
    problems = []
    for candidate_rate in rates:
        for candidate_channels in wanted:
            try:
                sd.check_output_settings(device=device, samplerate=candidate_rate,
                                         channels=candidate_channels, dtype="float32")
                return candidate_rate, candidate_channels
            except Exception as exc:
                problems.append(f"{candidate_rate}Hz/{candidate_channels}ch: {exc}")
    raise RuntimeError("输出设备没有可用采样率：" + "; ".join(problems[:3]))


def play_pcm(pcm: bytes, gain: float = 1.0, device=None, rate=None, channels=None) -> float:
    """Play 16 kHz mono PCM on a real output device; returns the played seconds.

    sounddevice.play() registers a finished callback that deletes an attribute the
    playback path never assigns, so it raises inside the cffi callback and Windows
    shows a modal "Python-CFI error" dialog. Writing to an OutputStream avoids
    that callback entirely.
    """
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0 * gain
    samples = np.clip(samples, -1.0, 1.0)
    sd = sounddevice()
    target_rate, target_channels = negotiate_output(sd, device, rate, channels)
    audio = soxr.resample(samples, 16000, target_rate) if target_rate != 16000 else samples
    frames = audio[:, None] if target_channels == 1 else np.repeat(audio[:, None], target_channels, axis=1)
    frames = np.ascontiguousarray(frames, dtype=np.float32)
    stream = sd.OutputStream(device=device, samplerate=target_rate, channels=target_channels, dtype="float32")
    try:
        stream.start()
        stream.write(frames)
    finally:
        stream.stop()
        stream.close()
    return len(samples) / 16000.0


class Microphone:
    def __init__(self, cfg, buffer: AudioBuffer):
        self.cfg, self.buffer = cfg, buffer
        self.raw = queue.Queue(maxsize=256)
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.stream = None
        self.worker = None
        self.last_frame = time.perf_counter()
        self.metrics = {"overflows": 0, "dropped_blocks": 0, "clipped_samples": 0, "level": 0., "samples": 0}
        self.error = None

    def start(self):
        sd = sounddevice()
        try:
            self._open(sd)
        except Exception:
            # 常驻进程启动时设备缺席、之后才接入的场景：设备列表是旧快照，
            # 重扫一次再试，仍失败才把最新错误抛给会话层。
            if not refresh_devices(sd): raise
            self._reset()
            self._open(sd)

    def _reset(self):
        self.raw = queue.Queue(maxsize=256)
        self.done = threading.Event()
        self.stream = None
        self.worker = None
        self.error = None

    def _open(self, sd):
        device = resolve(self.cfg["input_device"])
        rate, channels = 16000, 1
        try: sd.check_input_settings(device=device["index"], samplerate=rate, channels=channels, dtype="float32")
        except sd.PortAudioError:
            rate = device["rate"]
            try: sd.check_input_settings(device=device["index"], samplerate=rate, channels=1, dtype="float32")
            except sd.PortAudioError:
                channels = min(2, device["channels"])
                sd.check_input_settings(device=device["index"], samplerate=rate, channels=channels, dtype="float32")
        self.metrics.update(device=device["id"], actual_rate=rate, channels=channels)
        self.converter = Converter(rate, channels)
        self.stream = sd.InputStream(device=device["index"], samplerate=rate, channels=channels, dtype="float32",
                                     blocksize=int(rate * self.cfg["blocksize_ms"] / 1000), callback=self._callback)
        self.worker = threading.Thread(target=self._process, name="audio-convert", daemon=True)
        self.worker.start()
        try: self.stream.start(); self.last_frame = time.perf_counter()
        except Exception:
            self.stop(); raise

    def _callback(self, data, frames, timing, status):
        self.last_frame = time.perf_counter()
        if status.input_overflow: self.metrics["overflows"] += 1
        try: self.raw.put_nowait(data.copy())
        except queue.Full:
            self.metrics["dropped_blocks"] += 1
            self.error = "音频处理积压，存在丢帧"

    def _process(self):
        try:
            while not self.done.is_set() or not self.raw.empty():
                try: data = self.raw.get(timeout=.05)
                except queue.Empty: continue
                self.metrics["level"] = float(np.sqrt(np.mean(data * data)))
                self.metrics["clipped_samples"] += int(np.sum(np.abs(data) >= .999))
                self.metrics["samples"] += len(data)
                self.buffer.append(self.converter.convert(data))
            self.buffer.append(self.converter.convert(np.empty((0, self.metrics["channels"])), last=True))
        except Exception as exc: self.error = f"音频转换失败：{type(exc).__name__}"
        finally: self.buffer.finish()

    def stop(self):
        with self.lock:
            if self.done.is_set(): return
            try:
                if self.stream:
                    self.stream.stop(); self.stream.close()
            finally:
                self.done.set()
                if self.worker: self.worker.join(timeout=2)
                if not self.worker: self.buffer.finish()


class WarmMicHandle:
    """Per-session view over the persistent stream; stop() detaches, never closes it."""
    def __init__(self, warm: "WarmMicrophone", audio: AudioBuffer):
        self._warm, self._audio = warm, audio
        self.stopped = False
        self.drain_error = None

    @property
    def metrics(self): return self._warm.metrics

    @property
    def last_frame(self): return min(self._warm.last_frame, self._warm.last_conversion)

    @property
    def error(self): return self.drain_error or self._warm.error

    def stop(self):
        if self.stopped: return
        self.stopped = True
        self._warm.detach(self._audio)
        # The marker follows queued PCM. Do not let whole-recording providers
        # take their snapshot before the conversion worker has consumed it.
        if not self._audio.finished.wait(.5):
            self.drain_error = '麦克风转换未及时完成，录音可能不完整'
            self._audio.finish()


class WarmMicrophone:
    """Persistent hot microphone with a bounded volatile pre-roll ring buffer.

    The stream runs continuously so a keypress attaches to live audio with no
    device-open latency. Privacy: converted audio only lives in an in-memory
    ring buffer (mic_preroll_ms); it enters a session buffer — and thus can be
    sent or saved — only while a session is attached via attach(). Nothing is
    persisted without an attached session.
    """
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.preroll_ms = max(0, int(cfg.get("mic_preroll_ms", 150)))
        self.ring: deque = deque()
        self.ring_bytes = 0
        self.attached: AudioBuffer | None = None
        self._pending_finish: AudioBuffer | None = None
        self.stream = None
        self.worker = None
        self.raw: queue.Queue = queue.Queue(maxsize=256)
        self.done = threading.Event()
        self.converter = None
        self.metrics = {"overflows": 0, "dropped_blocks": 0, "clipped_samples": 0, "level": 0., "samples": 0}
        self.last_frame = time.perf_counter()
        self.error = None
        self.opened = False
        self._stop_watch = threading.Event()
        self.last_conversion = time.perf_counter()
        self._watcher = None
        self.owner = None

    def open(self):
        sd = sounddevice()
        try:
            self._open(sd)
        except Exception:
            if not refresh_devices(sd): raise
            self._reset_stream()
            self._open(sd)

    def _reset_stream(self):
        self.stream = None
        self.worker = None
        self.raw = queue.Queue(maxsize=256)
        self.done = threading.Event()
        self.error = None

    def _open(self, sd):
        device = resolve(self.cfg["input_device"])
        rate, channels = 16000, 1
        try: sd.check_input_settings(device=device["index"], samplerate=rate, channels=channels, dtype="float32")
        except sd.PortAudioError:
            rate = device["rate"]
            try: sd.check_input_settings(device=device["index"], samplerate=rate, channels=1, dtype="float32")
            except sd.PortAudioError:
                channels = min(2, device["channels"])
                sd.check_input_settings(device=device["index"], samplerate=rate, channels=channels, dtype="float32")
        self.metrics.update(device=device["id"], actual_rate=rate, channels=channels)
        self.converter = Converter(rate, channels)
        self.stream = sd.InputStream(device=device["index"], samplerate=rate, channels=channels, dtype="float32",
                                     blocksize=int(rate * self.cfg["blocksize_ms"] / 1000), callback=self._callback)
        self.done.clear()
        self.worker = threading.Thread(target=self._process, name="warm-audio-convert", daemon=True)
        self.worker.start()
        try: self.stream.start(); self.last_frame = self.last_conversion = time.perf_counter(); self.opened = True
        except Exception:
            self.close(); raise
        if self._watcher is None or not self._watcher.is_alive():
            self._stop_watch.clear()
            self._watcher = threading.Thread(target=self._watch, name="warm-mic-watch", daemon=True)
            self._watcher.start()

    def _watch(self):
        # Re-open the persistent stream after device hot-plug while idle. An active
        # session is left to the session stall check / cold fallback.
        while not self._stop_watch.wait(1):
            with self.lock:
                idle = self.attached is None and self._pending_finish is None
                if idle and (time.perf_counter() - min(self.last_frame, self.last_conversion) > 2
                             or not self.worker or not self.worker.is_alive()):
                    self.opened = False
                else:
                    continue
            # One immediate rescan. The service monitor budgets subsequent retries.
            if not self.owner: return
            with self.owner.history.lock:
                if self.owner.active or self.owner.closed.is_set() or self._stop_watch.is_set():
                    continue
                try: self._restart()
                except Exception: self.opened = False
                if not self.opened: return

    def _restart(self):
        self.done.set()
        if self.stream:
            try: self.stream.stop(); self.stream.close()
            except Exception: pass
            self.stream = None
        if self.worker: self.worker.join(timeout=2)
        if self.worker and self.worker.is_alive():
            self.opened = False
            return
        if self._stop_watch.is_set(): return
        self.ring.clear()
        self.ring_bytes = 0
        self.last_conversion = time.perf_counter()
        self._reset_stream()
        sd = sounddevice()
        if not refresh_devices(sd):
            self.opened = False; return
        self._open(sd)

    def _callback(self, data, frames, timing, status):
        self.last_frame = time.perf_counter()
        if status.input_overflow: self.metrics["overflows"] += 1
        try: self.raw.put_nowait(data.copy())
        except queue.Full: self.metrics["dropped_blocks"] += 1

    def _process(self):
        # 16 kHz mono PCM16 => 32 bytes per millisecond of pre-roll.
        limit = self.preroll_ms * 32
        try:
            while not self.done.is_set():
                try: data = self.raw.get(timeout=.05)
                except queue.Empty: continue
                if data is None:
                    # Flush marker: drain queued pre-release frames into the session,
                    # then finish it. The persistent stream keeps running for pre-roll.
                    with self.lock:
                        buf = self._pending_finish
                        self._pending_finish = None
                        self.attached = None
                    if buf is not None: buf.finish()
                    continue
                self.metrics["level"] = float(np.sqrt(np.mean(data * data)))
                self.metrics["clipped_samples"] += int(np.sum(np.abs(data) >= .999))
                self.metrics["samples"] += len(data)
                pcm = self.converter.convert(data)
                self.last_conversion = time.perf_counter()
                if not pcm: continue
                with self.lock:
                    if limit > 0:
                        self.ring.append(pcm); self.ring_bytes += len(pcm)
                        while self.ring_bytes > limit:
                            cut = min(self.ring_bytes - limit, len(self.ring[0]))
                            head = self.ring.popleft()
                            if cut < len(head):
                                self.ring.appendleft(head[cut:])
                            self.ring_bytes -= cut
                    if self.attached is not None:
                        self.attached.append(pcm)
        except Exception as exc:
            self.error = f"音频转换失败：{type(exc).__name__}"

    def attach(self, audio: AudioBuffer) -> WarmMicHandle:
        with self.lock:
            if not self.opened: raise RuntimeError("热麦克风未就绪")
            if time.perf_counter() - min(self.last_frame, self.last_conversion) > 2: raise RuntimeError("热麦克风流已停滞")
            if self.attached is not None: raise RuntimeError("已有会话占用热麦克风")
            for pcm in self.ring: audio.append(pcm)
            self.attached = audio
        return WarmMicHandle(self, audio)

    def detach(self, audio: AudioBuffer):
        with self.lock:
            if self.attached is not audio: return
            self._pending_finish = audio
        try: self.raw.put_nowait(None)
        except queue.Full:
            with self.lock:
                self._pending_finish = None; self.attached = None
            audio.finish()

    def close(self):
        self.done.set()
        self._stop_watch.set()
        with self.lock:
            buf = self.attached or self._pending_finish
            self.attached = None; self._pending_finish = None
        if buf is not None: buf.finish()
        if self.stream:
            try: self.stream.stop(); self.stream.close()
            except Exception: pass
            self.stream = None
        if self.worker: self.worker.join(timeout=2)
        self.opened = False


def read_wave(path: Path, max_seconds=120) -> AudioBuffer:
    buffer = AudioBuffer(max_seconds)
    with wave.open(str(path), "rb") as wav:
        width, channels, rate = wav.getsampwidth(), wav.getnchannels(), wav.getframerate()
        if width not in (1, 2, 3, 4) or wav.getcomptype() != "NONE": raise ValueError("只支持未压缩 PCM WAV")
        if wav.getnframes() > max_seconds * rate: raise ValueError("文件超过录音时限")
        converter = Converter(rate, channels)
        while raw := wav.readframes(rate // 10):
            if width == 1: samples = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
            elif width == 3:
                b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
                x = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
                samples = ((x ^ 0x800000) - 0x800000).astype(np.float32) / 8388608
            else: samples = np.frombuffer(raw, dtype=f"<i{width}").astype(np.float32) / (2 ** (8 * width - 1))
            buffer.append(converter.convert(samples))
        buffer.append(converter.convert(np.empty((0, channels)), last=True))
    buffer.finish()
    if not buffer.size: raise ValueError("空音频")
    return buffer
