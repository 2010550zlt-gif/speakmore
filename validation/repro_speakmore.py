"""Deterministic reproductions for the 2026-10-20 SpeakMore reliability round.

Runs entirely against the workspace product with fakes: no network, microphone,
clipboard, Tk window or hotkey installation. Each test is expected to FAIL on the
unfixed product and PASS after the corresponding fix. Exit codes follow the
project rule: 0 all pass, 1 at least one FAIL, 2 harness error.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import queue
import sys
import threading
import time
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8")
SPEC = importlib.util.spec_from_file_location("repro_voicedict", ROOT / "voicedict.py")
v = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(v)


def frame(n: int, byte: int = 65) -> bytes:
    return bytes([byte]) * n


class Server:
    """Minimal DashScope duplex server double; echoes task_id unless told otherwise."""

    def __init__(self, *, silent_ready=False, wrong_task=False, duplicate_end=False,
                 result_delay=0.0):
        self.events = asyncio.Queue()
        self.audio: list[bytes] = []
        self.sent: list[dict] = []
        self.task_id = None
        self.silent_ready = silent_ready
        self.wrong_task = wrong_task
        self.duplicate_end = duplicate_end
        self.result_delay = result_delay
        self.saw_audio = threading.Event()
        self.saw_finish = threading.Event()

    def tid(self) -> str:
        return "wrong-task-id" if self.wrong_task else (self.task_id or "")

    async def send(self, data):
        if not isinstance(data, str):
            self.audio.append(bytes(data))
            self.saw_audio.set()
            return
        msg = json.loads(data)
        header = msg.get("header") or {}
        self.sent.append(header)
        action = header.get("action")
        if action == "run-task":
            self.task_id = header.get("task_id")
            if not self.silent_ready:
                self.events.put_nowait(json.dumps(
                    {"header": {"event": "task-started", "task_id": self.tid()}}
                ))
        elif action == "finish-task":
            self.saw_finish.set()
            if self.result_delay:
                await asyncio.sleep(self.result_delay)
            if self.duplicate_end:
                payload = {"output": {"sentence": {
                    "sentence_id": 7, "sentence_end": True, "text": "你好"}}}
                self.events.put_nowait(json.dumps(
                    {"header": {"event": "result-generated", "task_id": self.tid()}, "payload": payload}
                ))
            self.events.put_nowait(json.dumps(
                {"header": {"event": "result-generated", "task_id": self.tid()},
                 "payload": {"output": {"sentence": {
                     "sentence_id": 7, "sentence_end": True, "text": "你好"}}}}
            ))
            self.events.put_nowait(json.dumps(
                {"header": {"event": "task-finished", "task_id": self.tid()}}
            ))

    async def recv(self):
        return await self.events.get()

    async def close(self):
        pass


def cfg(**changes):
    return {**v.DEFAULT_CONFIG, "e2e_log": True, "hud": False, **changes}


def real_mic():
    """Only the .q attribute stream_recognize consumes; no PortAudio involved."""
    return SimpleNamespace(q=queue.Queue())


def run_stream(server, mic, seconds=0.0, **config):
    """Run stream_recognize with optional paced frames, then the end sentinel."""
    stop = threading.Event()

    def feed():
        for _ in range(max(0, int(seconds / 0.1))):
            time.sleep(0.1)
            mic.q.put(frame(3200))
        mic.q.put(None)

    threading.Thread(target=feed, daemon=True).start()
    return asyncio.run(asyncio.wait_for(v.stream_recognize(
        mic, cfg(**config), stop, lambda _: None, lambda _: None, {}, ws=server
    ), 8))


def test_long_recording_not_cut_at_finish_timeout():
    server = Server()
    mic = real_mic()
    t0 = time.perf_counter()
    try:
        out = run_stream(server, mic, seconds=0.8, finish_timeout=0.3, ready_timeout=0.3, recv_timeout=3)
        elapsed = time.perf_counter() - t0
        return out == "你好" and elapsed >= 0.75, {
            "kind": "0.8s recording with finish_timeout=0.3s", "text": out,
            "elapsed_s": round(elapsed, 3), "audio_frames": len(server.audio),
        }
    except Exception as exc:
        return False, {"kind": "0.8s recording with finish_timeout=0.3s",
                       "error": f"{type(exc).__name__}: {exc}",
                       "elapsed_s": round(time.perf_counter() - t0, 3)}


def test_old_retry_cannot_clear_new_session_text():
    class OldWarm:
        def recognize(self, mic, stop, on_sentence, on_partial, timers, on_retry=None):
            if on_retry:
                on_retry()
            return "旧会话结果"

    d = v.Dictator(cfg(), v.Hud(False))
    d.warm = OldWarm()
    d.mic = real_mic()
    d.session = 2
    d.state = "busy"
    d.text_parts = ["新会话文本"]
    d._timers = {"session": 2}
    d._stop_requested = threading.Event()
    d._run_stream(1)
    return d.text_parts == ["新会话文本"], {
        "kind": "stale sid=1 recognition invokes on_retry after sid=2 started",
        "text_parts_after": d.text_parts,
    }


def test_replay_subscribes_to_original_stream():
    m = v.MicStream(16000)
    m.active = True
    m._cb(frame(3200, 65), 1600, None, None)
    r = m.replay()
    m._cb(frame(3200, 66), 1600, None, None)
    out = b"".join(x for x in r._drain_list() if x is not None)
    return out == frame(3200, 65) + frame(3200, 66), {
        "kind": "replay after the first frame, then one live frame",
        "replayed_bytes": len(out), "expected_bytes": 6400,
        "first_byte": out[0] if out else None, "last_byte": out[-1] if out else None,
    }


def test_replay_handoff_is_atomic():
    m = v.MicStream(16000)
    m.active = True
    m._cb(frame(3200, 65), 1600, None, None)

    class SlowSinks(list):
        def append(self, value):
            time.sleep(0.12)
            super().append(value)

    m.sinks = SlowSinks(m.sinks)
    t = threading.Thread(target=lambda: (time.sleep(0.02), m._cb(frame(3200, 66), 1600, None, None)))
    t.start()
    r = m.replay()
    t.join(1)
    time.sleep(0.05)
    out = b"".join(x for x in r._drain_list() if x is not None)
    return out == frame(3200, 65) + frame(3200, 66), {
        "kind": "capture callback during snapshot-to-subscribe window",
        "replayed_bytes": len(out), "expected_bytes": 6400,
        "lost_live_frame": frame(3200, 66) not in out,
    }


def test_clipboard_open_failure_refuses_overwrite():
    with patch.object(v, "_open_clipboard", return_value=False):
        g = v.ClipboardGuard()
        g.begin()
    return g.refused is True, {"kind": "OpenClipboard always fails during backup", "refused": g.refused}


def test_clipboard_allocation_failure_keeps_original():
    state = {"empty_calls": 0, "set_calls": 0}
    fake_user = SimpleNamespace(
        OpenClipboard=lambda *a: 1,
        CloseClipboard=lambda: 1,
        EmptyClipboard=lambda: state.__setitem__("empty_calls", state["empty_calls"] + 1) or 1,
        SetClipboardData=lambda *a: state.__setitem__("set_calls", state["set_calls"] + 1) or 1,
    )
    fake_kernel = SimpleNamespace(
        GlobalAlloc=lambda *a: 0,
        GlobalLock=lambda *a: 0,
        GlobalUnlock=lambda *a: 1,
        GlobalFree=lambda *a: 0,
    )
    with patch.object(v, "user32", fake_user), patch.object(v, "kernel32", fake_kernel):
        ok = v.clipboard_write("听写文本")
    return ok is False and state["empty_calls"] == 0 and state["set_calls"] == 0, {
        "kind": "GlobalAlloc returns 0 after EmptyClipboard would have run",
        "write_returned": ok, **state,
    }


def test_key_up_timestamp_precedes_mic_stop():
    class SlowMic:
        first_frame_at = time.perf_counter()
        buf = bytearray(frame(3200))
        rate = 16000
        device = None

        def stop(self):
            time.sleep(0.25)
            return 1.0

    d = v.Dictator(cfg(min_seconds=0.05), v.Hud(False))
    d.mic = SlowMic()
    d.state = "recording"
    d.session = 1
    d._timers = {"session": 1, "press_at": time.perf_counter()}
    d._stop_requested = threading.Event()
    d._watchdog = None
    with patch.object(v.winsound, "MessageBeep"), patch.object(v, "record_e2e", lambda *a, **k: None):
        t0 = time.perf_counter()
        d._stop()
    key_up = d._timers["key_up_at"]
    stopped = d._timers["mic_stopped_at"]
    return key_up - t0 < 0.05 and stopped - key_up >= 0.2, {
        "kind": "mic.stop() blocks 250ms", "key_up_after_entry_ms": round((key_up - t0) * 1000, 1),
        "stop_after_key_up_ms": round((stopped - key_up) * 1000, 1),
    }


def test_response_task_id_mismatch_is_rejected():
    server = Server(wrong_task=True)
    mic = real_mic()
    mic.q.put(None)
    error = None
    out = None
    try:
        out = asyncio.run(asyncio.wait_for(v.stream_recognize(
            mic, cfg(finish_timeout=1, ready_timeout=1, recv_timeout=1),
            threading.Event(), lambda _: None, lambda _: None, {}, ws=server), 3))
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    return out is None and error is not None and "task_id" in error, {
        "kind": "server returns task-started with a different task_id",
        "returned_text": out, "error": error,
    }


def test_duplicate_sentence_end_is_deduped():
    server = Server(duplicate_end=True)
    mic = real_mic()
    mic.q.put(None)
    parts = []
    out = asyncio.run(asyncio.wait_for(v.stream_recognize(
        mic, cfg(finish_timeout=1, ready_timeout=1, recv_timeout=1),
        threading.Event(), parts.append, lambda _: None, {}, ws=server), 3))
    return out == "你好" and parts == ["你好"], {
        "kind": "two result-generated events with the same sentence_id",
        "returned_text": out, "sentence_callbacks": parts,
    }


def test_ready_timeout_is_bounded():
    server = Server(silent_ready=True)
    mic = real_mic()
    mic.q.put(None)
    t0 = time.perf_counter()
    error = None
    try:
        asyncio.run(asyncio.wait_for(v.stream_recognize(
            mic, cfg(finish_timeout=1, ready_timeout=0.2, recv_timeout=1),
            threading.Event(), lambda _: None, lambda _: None, {}, ws=server), 1.2))
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    elapsed = time.perf_counter() - t0
    return error is not None and "RecognitionIncomplete" in error and elapsed < 0.8, {
        "kind": "server never sends task-started; ready_timeout=0.2s",
        "error": error, "elapsed_s": round(elapsed, 3),
    }


def test_old_stream_cannot_consume_new_session_audio():
    server = Server()
    old_q, new_q = queue.Queue(), queue.Queue()
    mic = SimpleNamespace(q=old_q)

    async def scenario():
        task = asyncio.create_task(v.stream_recognize(
            mic, cfg(finish_timeout=2, ready_timeout=1, recv_timeout=2),
            threading.Event(), lambda _: None, lambda _: None, {}, ws=server))
        await asyncio.sleep(0.05)
        old_q.put(frame(3200, 65))
        await asyncio.to_thread(server.saw_audio.wait, 1)
        mic.q = new_q
        new_q.put(frame(3200, 66))
        new_q.put(None)
        old_q.put(None)
        return await asyncio.wait_for(task, 4)

    out = asyncio.run(scenario())
    audio = b"".join(server.audio)
    return out == "你好" and frame(3200, 66) not in audio, {
        "kind": "old coroutine sees mic.q replaced by a new session",
        "old_frame_sent": frame(3200, 65) in audio,
        "new_frame_stolen": frame(3200, 66) in audio,
        "audio_frames": len(server.audio),
    }


def test_retry_detaches_replay_source_and_replays_all_pcm():
    pcm = b"".join(bytes([i + 1]) * 3200 for i in range(4))
    state = {"attempts": 0, "audio": [[], []], "retries": 0}

    class FlakyWS:
        def __init__(self): self.received = asyncio.Queue(); self.task_id = None
        async def send(self, data):
            if not isinstance(data, str):
                state["audio"][state["attempts"] - 1].append(bytes(data))
                return
            msg = json.loads(data); action = msg["header"]["action"]
            if action == "run-task":
                state["attempts"] += 1
                self.task_id = msg["header"]["task_id"]
                self.received.put_nowait(json.dumps(
                    {"header": {"event": "task-started", "task_id": self.task_id}}))
            elif action == "finish-task":
                if state["attempts"] == 1:
                    raise ConnectionResetError("injected drop before result")
                self.received.put_nowait(json.dumps(
                    {"header": {"event": "result-generated", "task_id": self.task_id},
                     "payload": {"output": {"sentence": {
                         "sentence_id": 1, "sentence_end": True, "text": "重放完成"}}}}))
                self.received.put_nowait(json.dumps(
                    {"header": {"event": "task-finished", "task_id": self.task_id}}))
        async def recv(self): return await self.received.get()
        async def close(self): pass

    def factory(): return asyncio.sleep(0, result=FlakyWS())

    mic = v.MicStream(16000)
    mic.active = True
    for i in range(4):
        mic._cb(frame(3200, i + 1), 1600, None, None)
    mic.stop()
    warm = v.WarmLink({**cfg(), "retries": 1}, reuse=True)
    out = None; error = None
    try:
        with patch.object(v, "connect_ws", factory):
            warm.start()
            out = warm.recognize(mic, threading.Event(), lambda _: None, lambda _: None, {},
                                 on_retry=lambda: state.__setitem__("retries", state["retries"] + 1))
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        warm.shutdown()
    replayed = b"".join(state["audio"][1]) if len(state["audio"]) > 1 else b""
    return (error is None and out == "重放完成" and state["attempts"] == 2
            and replayed == pcm and state["retries"] == 1 and len(mic.sinks) == 1), {
        "kind": "warm retry after finish-task send failure", "attempts": state["attempts"],
        "replayed_bytes": len(replayed), "full_pcm_bytes": len(pcm),
        "retry_callbacks": state["retries"], "sinks_left_on_mic": len(mic.sinks),
        "text": out, "error": error}


TESTS = [
    ("R01", "Long recording is not cut by finish_timeout", test_long_recording_not_cut_at_finish_timeout),
    ("R02", "Stale retry cannot clear new session text", test_old_retry_cannot_clear_new_session_text),
    ("R03", "Replay subscribes to the original capture stream", test_replay_subscribes_to_original_stream),
    ("R04", "Replay handoff is atomic", test_replay_handoff_is_atomic),
    ("R05", "Clipboard backup failure refuses overwrite", test_clipboard_open_failure_refuses_overwrite),
    ("R06", "Clipboard allocation failure keeps original", test_clipboard_allocation_failure_keeps_original),
    ("R07", "Key-up timestamp precedes mic stop", test_key_up_timestamp_precedes_mic_stop),
    ("R08", "Response task_id mismatch is rejected", test_response_task_id_mismatch_is_rejected),
    ("R09", "Duplicate sentence_end is deduped", test_duplicate_sentence_end_is_deduped),
    ("R10", "Ready timeout is bounded", test_ready_timeout_is_bounded),
    ("R11", "Old stream cannot consume new session audio", test_old_stream_cannot_consume_new_session_audio),
    ("R12", "Retry replays all PCM and detaches its replay source", test_retry_detaches_replay_source_and_replays_all_pcm),
]


def main() -> int:
    only = sys.argv[1] if len(sys.argv) > 1 else None
    rows = []
    for key, label, fn in TESTS:
        if only and key != only:
            continue
        try:
            ok, details = fn()
            status = "PASS" if ok else "FAIL"
        except Exception as exc:
            status = "FAIL"
            details = {"error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()}
        rows.append({"id": key, "label": label, "status": status, "details": details})
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    passed = sum(r["status"] == "PASS" for r in rows)
    print(f"summary: {passed}/{len(rows)} pass", flush=True)
    return 0 if rows and passed == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
