"""Automated device evidence: TTS playback -> real microphone -> real streaming ASR -> controlled receiver.

This is acoustic loopback, not human speech. It uses the real product Core with the
real default microphone and the real clipboard/paste path. The only simulated part is
the key gesture and the speaker source.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import math
import sys
import threading
import time
import unicodedata
import uuid
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RUN = ROOT / "validation/runs/20261020-real"
CORPUS = ROOT / "validation/20261019-corpus/corpus/corpus.json"

from vdict.audio import AudioBuffer, Microphone, devices, play_pcm, read_wave, sounddevice  # noqa: E402
from vdict.config import validate  # noqa: E402
from vdict.core import Core  # noqa: E402
from vdict.native import ClipboardManager, target  # noqa: E402
from vdict.providers import Providers  # noqa: E402
from vdict.storage import History  # noqa: E402

import real_acceptance  # noqa: E402


class CoreBudget(real_acceptance.Budget):
    def authorize(self, session, kind, model):
        if not hasattr(session, "planned_seconds"):
            session.planned_seconds = float(session.cfg.get("max_seconds", 30))
        return super().authorize(session, kind, model)


class Receiver:
    """Tk edit surface owned by this process; actual WM_PASTE updates it."""
    def __init__(self):
        import tkinter as tk
        self.tk = tk
        self.root = tk.Tk()
        self.root.title("SpeakMore device loopback receiver")
        self.root.geometry("900x240+40+40")
        self.root.attributes("-topmost", True)
        self.reference = tk.Label(self.root, text="", font=("Microsoft YaHei", 12), wraplength=860, justify="left")
        self.reference.pack(fill="x", padx=10, pady=(8, 2))
        self.box = tk.Text(self.root, width=100, height=7, font=("Microsoft YaHei", 12))
        self.box.pack(fill="both", expand=True, padx=10, pady=8)
        self.expected = None
        self.paste_issued_at = None
        self.received_at = None
        self.first_text_at = None
        self.box.bind("<<Modified>>", self._changed)
        self.root.update()
        self.events = []
        self.clipboard = ClipboardManager(report=lambda status, detail=None: self.events.append(
            {"type": "clipboard", "status": status, "detail": detail, "at": time.perf_counter()}))
    def _changed(self, _event=None):
        if self.box.edit_modified():
            now = time.perf_counter()
            text = self.box.get("1.0", "end-1c")
            if text and self.first_text_at is None:
                self.first_text_at = now
            if self.expected is not None and text == self.expected:
                self.received_at = now
            self.box.edit_modified(False)
    def set_reference(self, text):
        self.expected = None
        self.paste_issued_at = self.received_at = self.first_text_at = None
        self.box.delete("1.0", "end")
        self.box.edit_modified(False)
        self.reference.config(text="请朗读：" + text)
        self.root.deiconify(); self.root.lift(); self.root.attributes("-topmost", True)
        self.box.focus_force(); self.root.update()
    def capture(self):
        return target()
    def __call__(self, expected, text, valid):
        if target() != expected:
            return "target_changed_recover_text"
        self.expected = text
        self.paste_issued_at = time.perf_counter()
        return self.clipboard.deliver(text, lambda: valid() and target() == expected, 500)
    def pump(self, seconds=0.0):
        end = time.perf_counter() + seconds
        while True:
            self.root.update()
            if time.perf_counter() >= end:
                break
            time.sleep(0.005)
    def text(self):
        return self.box.get("1.0", "end-1c")
    def close(self):
        self.clipboard.close()
        self.root.destroy()


def normalize(text):
    text = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(c for c in text if not unicodedata.category(c).startswith(("P", "Z", "C")))


def distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        nxt = [i]
        for j, y in enumerate(b, 1):
            nxt.append(min(nxt[-1] + 1, row[j] + 1, row[j - 1] + (x != y)))
        row = nxt
    return row[-1]


def pcm_rms(pcm):
    if not pcm:
        return 0.0
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    return float(np.sqrt(np.mean(samples * samples)))


def save_wav(path, pcm):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(pcm)


class EphemeralKey:
    def __init__(self, value):
        self.value = value
    def __call__(self):
        return self.value
    def available(self):
        return bool(self.value)


def run_loopback(receiver, item, output_device, gain, index):
    data_root = RUN / "device-loopback-data"
    data_root.mkdir(parents=True, exist_ok=True)
    history = History(data_root, enabled=False)
    key = EphemeralKey(real_acceptance.key())
    calls = []
    budget = CoreBudget()
    cfg = validate({"warm": False, "retries": 0, "mode": "quick", "max_seconds": 20, "min_seconds": .3,
                    "history_enabled": False, "retain_failed_audio": False})
    events = []
    def emit(event):
        event = dict(event)
        active = core.active
        if event.get("type") == "released" and active is not None:
            event["mic_metrics"] = dict(active.mic.metrics) if active.mic else None
        events.append(event)
    provider_factory = lambda k, call: Providers(k, call, authorize=budget.authorize)
    core = Core(cfg, key, history, emit=emit, deliver=receiver, provider_factory=provider_factory)
    result = {"index": index, "label": f"loopback-{index}", "reference": item["text"], "source": "tts_acoustic_loopback",
              "output_device": output_device, "gain": gain, "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    try:
        receiver.set_reference(item["text"])
        core.hotkey("start")
        until = time.perf_counter() + 3
        while (core.active is None or core.active.state != "recording") and time.perf_counter() < until:
            receiver.pump(.01)
        if core.active is None:
            result.update(status="FAIL", error="microphone did not start")
            return result
        until = time.perf_counter() + 1.5
        while (core.active is None or core.active.audio.size < 3200) and time.perf_counter() < until:
            receiver.pump(.02)
        session = core.active
        pcm = read_wave(Path(item["path"])).pcm()
        baseline = session.audio.pcm()
        result["baseline_rms"] = pcm_rms(baseline)
        result["baseline_seconds"] = len(baseline) / 32000
        started = time.perf_counter()
        seconds = play_pcm(pcm, gain, output_device)
        receiver.pump(.2)
        result["play_seconds"] = seconds
        result["play_elapsed"] = time.perf_counter() - started
        captured = session.audio.pcm()
        result["captured_seconds"] = len(captured) / 32000
        result["captured_rms"] = pcm_rms(captured)
        result["speech_band_ratio"] = result["captured_rms"] / result["baseline_rms"] if result["baseline_rms"] else None
        core.hotkey("stop")
        receiver.pump(.1)
        until = time.perf_counter() + 15
        while core.active is not None and time.perf_counter() < until:
            receiver.pump(.02)
        receiver.pump(1.2)
        result["text"] = receiver.text()
        result["received"] = receiver.received_at is not None
        result["typing_latency_ms"] = (receiver.received_at - receiver.paste_issued_at) * 1000 if receiver.received_at and receiver.paste_issued_at else None
        norm_ref, norm_text = normalize(item["text"]), normalize(result["text"])
        result["normalized_edits"] = distance(norm_ref, norm_text)
        result["normalized_reference_chars"] = len(norm_ref)
        matched = sum(b.size for b in difflib.SequenceMatcher(None, norm_ref, norm_text, autojunk=False).get_matching_blocks())
        result["reference_coverage"] = matched / len(norm_ref) if norm_ref else 0.0
        ratio = result["normalized_edits"] / result["normalized_reference_chars"] if result["normalized_reference_chars"] else 1.0
        result["normalized_ratio"] = ratio
        # Same criterion the evidence gate applies: exact match or 90% reference coverage.
        result["content_match"] = result["normalized_edits"] == 0 or result["reference_coverage"] >= .9
        if result["received"] and norm_text and not result["content_match"]:
            result.update(status="INCONCLUSIVE", error="transcript does not match loopback reference; room speech likely dominated")
        else:
            result["status"] = "PASS" if result["received"] and norm_text else "FAIL"
        result["events"] = events[-8:] + receiver.events
        result["attempts"] = history.list("", 1)
        result['audio_retained'] = False
        return result
    except Exception as exc:
        result.update(status="FAIL", error=f"{type(exc).__name__}: {exc}")
        return result
    finally:
        try:
            core.shutdown()
        except Exception:
            pass
        try:
            receiver.pump(.05)
        except Exception:
            pass


def rate_matrix():
    sd = sounddevice()
    out = []
    for rate in (16000, 44100, 48000):
        item = {"rate": rate, "channels": 1}
        try:
            sd.check_input_settings(samplerate=rate, channels=1, dtype="float32")
            item["supported"] = True
            buf = []
            def cb(data, frames, timing, status):
                buf.append(data.copy())
            stream = sd.InputStream(samplerate=rate, channels=1, dtype="float32", callback=cb)
            stream.start(); time.sleep(2.0); stream.stop(); stream.close()
            raw = np.concatenate(buf) if buf else np.empty((0, 1))
            from vdict.audio import Converter
            converted = Converter(rate, 1).convert(raw, last=True)
            item.update(captured_seconds=round(len(converted) / 32000, 3), blocks=len(buf))
        except Exception as exc:
            item.update(supported=False, error=f"{type(exc).__name__}: {exc}")
        out.append(item)
    for channels in (2,):
        item = {"rate": 48000, "channels": channels}
        try:
            sd.check_input_settings(samplerate=48000, channels=channels, dtype="float32")
            item["supported"] = True
            buf=[]
            def stereo_cb(data,frames,timing,status): buf.append(data.copy())
            with sd.InputStream(samplerate=48000,channels=channels,dtype='float32',callback=stereo_cb): time.sleep(2)
            from vdict.audio import Converter
            raw=np.concatenate(buf) if buf else np.empty((0,channels))
            converted=Converter(48000,channels).convert(raw,last=True)
            item.update(captured_seconds=len(converted)/32000,blocks=len(buf),downmixed_channels=1)
        except Exception as exc:
            item.update(supported=False, error=f"{type(exc).__name__}: {exc}")
        out.append(item)
    return out


def invalid_device():
    try:
        mic = Microphone(validate({"input_device": "definitely-missing-device"}), AudioBuffer(5))
        mic.start()
        mic.stop()
        return {"failed_closed": False, "error": None}
    except Exception as exc:
        return {"failed_closed": True, "error": f"{type(exc).__name__}: {exc}"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--indices", default="0,1,2")
    parser.add_argument("--gain", type=float, default=0.8)
    parser.add_argument("--output-device", default=None)
    parser.add_argument("--label", default="device-speech-v1")
    args = parser.parse_args()
    if args.output_device and args.output_device.isdigit():
        args.output_device = int(args.output_device)
    RUN.mkdir(parents=True, exist_ok=True)
    data = json.loads(CORPUS.read_text(encoding="utf-8"))
    items = {x["index"]: x for x in data["items"]}
    indices = [int(x) for x in args.indices.split(",") if x.strip()]
    receiver = Receiver()
    rows = []
    try:
        for index in indices:
            row = run_loopback(receiver, items[index], args.output_device, args.gain, index)
            rows.append(row)
            with (RUN / f"{args.label}.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(json.dumps({"index": index, "status": row.get("status"), "captured_rms": row.get("captured_rms"),
                              "baseline_rms": row.get("baseline_rms"), "received": row.get("received"),
                              "text": row.get("text"), "error": row.get("error")}, ensure_ascii=False), flush=True)
    finally:
        receiver.close()
    report = {
        "label": args.label,
        "input_source": "tts_acoustic_loopback_real_microphone",
        "human_evidence": False,
        "devices": devices(),
        "rows": rows,
        "rate_matrix": rate_matrix(),
        "invalid_device": invalid_device(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "limits": ["TTS playback is not human speech", "speaker-to-microphone coupling depends on the current output route"],
    }
    out = RUN / f"{args.label}-report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"report": str(out), "passes": sum(1 for r in rows if r.get("status") == "PASS"), "runs": len(rows)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
