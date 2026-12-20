"""Minimal human evidence capture.

Two modes:
  speech   - the harness starts/stops the real session; the person only reads the
             sentence shown in the focused receiver window.
  physical - the person holds the real global hotkey and reads the sentence; only
             non-injected key events can reach the product hook.

No audio is retained. Evidence is the real microphone metrics, transcript, paste
receipt and reference-comparison; it is never a manually filled pass flag.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import sys
import time
import unicodedata
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RUN = ROOT / "validation/runs/20261020-real"
HOTKEY = {"ctrl": True, "alt": False, "shift": True, "vk": 86}

from vdict.config import validate  # noqa: E402
from vdict.core import Core  # noqa: E402
from vdict.native import ClipboardManager, HotkeyThread, target  # noqa: E402
from vdict.providers import Providers  # noqa: E402
from vdict.storage import History  # noqa: E402

import real_acceptance  # noqa: E402
from device_speech import CoreBudget, EphemeralKey  # noqa: E402


class Receiver:
    def __init__(self, reference):
        import tkinter as tk
        self.tk = tk
        self.root = tk.Tk()
        self.root.title("SpeakMore human evidence")
        self.root.geometry("980x300+60+60")
        self.root.attributes("-topmost", True)
        self.status = tk.Label(self.root, text="准备", font=("Microsoft YaHei", 14, "bold"), fg="#1f4e79")
        self.status.pack(fill="x", padx=14, pady=(12, 2))
        self.reference = tk.Label(self.root, text=reference, font=("Microsoft YaHei", 18), wraplength=930, justify="left")
        self.reference.pack(fill="x", padx=14, pady=8)
        self.box = tk.Text(self.root, width=100, height=7, font=("Microsoft YaHei", 13))
        self.box.pack(fill="both", expand=True, padx=14, pady=10)
        self.expected = None
        self.paste_issued_at = None
        self.received_at = None
        self.box.bind("<<Modified>>", self._changed)
        self.root.update()
        self.events = []
        self.clipboard = ClipboardManager(report=lambda status, detail=None: self.events.append(
            {"type": "clipboard", "status": status, "detail": detail, "at": time.perf_counter()}))
    def _changed(self, _event=None):
        if self.box.edit_modified():
            text = self.box.get("1.0", "end-1c")
            if self.expected is not None and text == self.expected:
                self.received_at = time.perf_counter()
            self.box.edit_modified(False)
    def set_status(self, text):
        self.status.config(text=text)
        self.root.update()
    def prepare(self):
        self.expected = None
        self.paste_issued_at = self.received_at = None
        self.box.delete("1.0", "end")
        self.box.edit_modified(False)
        self.root.deiconify(); self.root.lift(); self.root.attributes("-topmost", True)
        self.box.focus_force(); self.root.update()
    def refocus(self):
        self.box.focus_force(); self.root.update()
    def show_live(self, level, label="录音中"):
        n = min(20, max(0, int(float(level or 0) * 120)))
        self.set_status(f"● {label}  " + "▮" * n + "▯" * (20 - n))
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
            time.sleep(.005)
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


class SpeechVad:
    def __init__(self, baseline):
        self.floor = max(.008, baseline * 1.8)
        self.speech_threshold = max(.02, baseline * 2.5)
        self.speech_started = None
        self.last_speech = None
        self.peak = baseline
    def update(self, level, now):
        self.peak = max(self.peak, level)
        if level >= self.speech_threshold:
            if self.speech_started is None:
                self.speech_started = now
            self.last_speech = now
        return self.speech_started is not None and self.last_speech is not None and now - self.last_speech >= 1.2


def evidence_base(mode, reference):
    return {"id": uuid.uuid4().hex, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "mode": mode,
            "reference": reference, "human_evidence": False, "audio_retained": False,
            "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def finish_evidence(core, receiver, row):
    row["received"] = receiver.received_at is not None
    row["received_text"] = receiver.text()
    row["received_at"] = receiver.received_at
    row["paste_issued_at"] = receiver.paste_issued_at
    row["typing_latency_ms"] = (receiver.received_at - receiver.paste_issued_at) * 1000 if receiver.received_at and receiver.paste_issued_at else None
    norm_ref, norm_text = normalize(row["reference"]), normalize(row["received_text"])
    row["normalized_edits"] = distance(norm_ref, norm_text)
    row["normalized_reference_chars"] = len(norm_ref)
    row["delivered_ok"] = row["received"] and norm_text == norm_ref
    matched = sum(b.size for b in difflib.SequenceMatcher(None, norm_ref, norm_text, autojunk=False).get_matching_blocks())
    row["reference_coverage"] = matched / len(norm_ref) if norm_ref else 0.0
    row["human_evidence"] = bool(row["received"] and row.get("input_source") == "real_microphone_human_speech" and row["reference_coverage"] >= .9)
    if not row["received"] and row.get("error") is None:
        row["error"] = "receiver did not observe the pasted text"
    return row


def speech_mode(receiver, timeout):
    (RUN / 'human-data').mkdir(parents=True, exist_ok=True)
    history = History(RUN / "human-data", enabled=False)
    key = EphemeralKey(real_acceptance.key())
    calls = []
    budget = CoreBudget()
    cfg = validate({"warm": False, "retries": 0, "mode": "quick", "max_seconds": 20, "min_seconds": .3,
                    "history_enabled": False, "retain_failed_audio": False, "hotkey": HOTKEY})
    events = []
    def emit(event): events.append(dict(event))
    core = Core(cfg, key, history, emit=emit, deliver=receiver,
                provider_factory=lambda k, call: Providers(k, call, authorize=budget.authorize))
    row = evidence_base("human_speech_programmatic_control", receiver.reference.cget("text"))
    row.update(input_source="real_microphone_human_speech", physical_key=False)
    try:
        receiver.set_status("3 秒后开始录音，请朗读上方句子")
        for n in (3, 2, 1):
            receiver.set_status(str(n)); receiver.pump(1.0)
        receiver.prepare()
        receiver.set_status("录音中，请朗读")
        core.hotkey("start")
        until = time.perf_counter() + 3
        while (core.active is None or core.active.state != "recording") and time.perf_counter() < until:
            receiver.pump(.01)
        if core.active is None:
            row.update(status="FAIL", error="microphone did not start")
            return row
        session = core.active
        baseline_start = time.perf_counter()
        baseline_levels = []
        while time.perf_counter() - baseline_start < .45:
            receiver.pump(.01)
            baseline_levels.append(float(session.mic.metrics.get("level", 0.0)))
        baseline = sorted(baseline_levels)[len(baseline_levels) // 2] if baseline_levels else 0.0
        vad = SpeechVad(baseline)
        row["baseline_level"] = baseline
        started = time.perf_counter()
        status = "timeout"
        while time.perf_counter() - started < timeout:
            receiver.pump(.03)
            level = float(session.mic.metrics.get("level", 0.0))
            receiver.show_live(level)
            if vad.update(level, time.perf_counter()):
                status = "silence_after_speech"; break
        core.hotkey("stop")
        row.update(vad_status=status, peak_level=vad.peak, speech_detected=vad.speech_started is not None,
                   hold_seconds=time.perf_counter() - started, mic_metrics=dict(session.mic.metrics))
        until = time.perf_counter() + 15
        while core.active is not None and time.perf_counter() < until:
            receiver.pump(.02)
        receiver.pump(1.2)
        row["events"] = [e for e in events if e.get("type") in ("result", "delivery", "complete", "fallback", "error")]
        finish_evidence(core, receiver, row)
        row["status"] = "PASS" if row.get("received") and row.get("reference_coverage", 0) >= .9 else "FAIL"
        receiver.set_status(("已输入" if row.get("received") else "未实收") + " / " + row["status"])
        return row
    except Exception as exc:
        row.update(status="FAIL", error=f"{type(exc).__name__}: {exc}")
        return row
    finally:
        try: core.shutdown()
        except Exception: pass
        receiver.pump(.1)


def physical_mode(receiver, timeout):
    (RUN / 'human-data').mkdir(parents=True, exist_ok=True)
    history = History(RUN / "human-data", enabled=False)
    key = EphemeralKey(real_acceptance.key())
    budget = CoreBudget()
    cfg = validate({"warm": False, "retries": 0, "mode": "quick", "max_seconds": 30, "min_seconds": .3,
                    "history_enabled": False, "retain_failed_audio": False, "hotkey": HOTKEY})
    events = []
    keyboard = []
    core = None
    hook = None
    row = evidence_base("human_speech_physical_key", receiver.reference.cget("text"))
    row.update(input_source="real_microphone_human_speech", physical_key=True, key="Ctrl+Shift+V", proof="product low-level hook ignores LLKHF_INJECTED")
    def emit(event): events.append(dict(event))
    def submit(action, at):
        keyboard.append({"action": action, "at": at, "source": "low_level_hook_non_injected"})
        core.on_hotkey(action, at)
    def released():
        """True when the latest start already carries its own stop/toggle."""
        starts = [i for i, x in enumerate(keyboard) if x["action"] == "start"]
        if not starts:
            return False
        return any(x["action"] in ("stop", "toggle") for x in keyboard[starts[-1] + 1:])
    try:
        core = Core(cfg, key, history, emit=emit, deliver=receiver,
                    provider_factory=lambda k, call: Providers(k, call, authorize=budget.authorize))
        receiver.prepare()
        hook = HotkeyThread(cfg, submit, lambda: bool(core.active))
        row["hook_ready"] = True
        deadline = time.perf_counter() + timeout
        attempts = []
        while time.perf_counter() < deadline:
            receiver.prepare()
            receiver.set_status("请按住 Ctrl+Shift+V，朗读上方句子，然后松手")
            while core.active is None and time.perf_counter() < deadline:
                receiver.pump(.02)
            if core.active is None:
                break
            started = time.perf_counter()
            levels = []
            while core.active is not None and not released() and time.perf_counter() < deadline:
                level = float(core.active.mic.metrics.get("level", 0.0)) if core.active.mic else 0.0
                levels.append(level)
                receiver.show_live(level, "录音中，松开结束")
                receiver.pump(.02)
            # 说话可能从按键那一刻就开始，基线取最低十分位，避免把语音算进底噪。
            if levels:
                ordered = sorted(levels)
                floor = ordered[max(0, len(ordered) // 10)]
                row["baseline_level"] = round(floor, 5)
                row["peak_level"] = round(max(levels), 5)
                row["speech_detected"] = max(levels) >= max(.02, floor * 2.0)
            hold = time.perf_counter() - started
            receiver.set_status("识别中…")
            until = time.perf_counter() + 15
            while core.active is not None and time.perf_counter() < until:
                receiver.refocus()
                receiver.pump(.02)
            receiver.pump(1.2)
            row["error"] = None
            finish_evidence(core, receiver, row)
            attempts.append({"hold_seconds": round(hold, 2), "received": row.get("received"),
                             "reference_coverage": row.get("reference_coverage"),
                             "text": row.get("received_text")})
            row["attempts"] = attempts
            if row.get("received") and row.get("reference_coverage", 0) >= .9:
                break
            receiver.set_status("没收到，请按住 Ctrl+Shift+V 再读一次")
            receiver.pump(.6)
        row["keyboard_events"] = keyboard
        row["hold_seconds"] = attempts[-1]["hold_seconds"] if attempts else 0.0
        row["events"] = [e for e in events if e.get("type") in ("result", "delivery", "complete", "error", "clipboard")] + list(receiver.events)
        if not attempts:
            row.update(status="INCOMPLETE", error="no physical hotkey event within timeout")
            return row
        row["status"] = "PASS" if row.get("received") and row.get("reference_coverage", 0) >= .9 else "FAIL"
        receiver.set_status(("已输入" if row.get("received") else "未实收") + " / " + row["status"])
        return row
    except Exception as exc:
        row.update(status="FAIL", error=f"{type(exc).__name__}: {exc}")
        return row
    finally:
        if hook: hook.close()
        if core:
            try: core.shutdown()
            except Exception: pass
        receiver.pump(.1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("speech", "physical"), default="speech")
    parser.add_argument("--reference", default="请在周五之前把测试报告发给我，抄送项目组。")
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--label", default="human-v1")
    parser.add_argument("--keep-open", type=float, default=2)
    parser.add_argument("--hotkey", choices=("ctrl+shift+v",), default="ctrl+shift+v")
    args = parser.parse_args()
    global HOTKEY
    HOTKEY = {"ctrl": True, "alt": False, "shift": True, "vk": 86}
    RUN.mkdir(parents=True, exist_ok=True)
    receiver = Receiver(args.reference)
    row = {}
    try:
        row = speech_mode(receiver, args.timeout) if args.mode == "speech" else physical_mode(receiver, args.timeout)
        receiver.set_status("完成：" + str(row.get("status")) + "  接收=" + str(row.get("received")))
        receiver.pump(args.keep_open)
    finally:
        try:
            receiver.close()
        except Exception:
            pass
    with (RUN / f"{args.label}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    out = RUN / f"{args.label}-report.json"
    out.write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: row.get(k) for k in ("mode", "status", "physical_key", "speech_detected", "received", "reference", "received_text", "normalized_edits", "typing_latency_ms", "error")}, ensure_ascii=False))
    return 0 if row.get('status')=='PASS' else (2 if row.get('status')=='INCOMPLETE' else 1)


if __name__ == "__main__":
    raise SystemExit(main())
