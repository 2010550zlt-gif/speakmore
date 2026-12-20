"""Invoke product insertion into an externally selected blank test document.

Window selection/focus and receiving-text verification are performed with computer-use.
The OLE object preserves all available original clipboard formats without logging them.
Pure --text runs make no cloud calls; --recognize-file does.
"""
import argparse
import ctypes
import json
import os
import time
import threading
import wave
from pathlib import Path

from verify import RUN, v, stamp

if os.environ.get("VOICEDICT_PROBE_DEBUG"):
    _orig_begin = v.ClipboardGuard.begin
    _orig_restore = v.ClipboardGuard.restore

    def _debug_begin(self):
        _orig_begin(self)
        print(f"[dbg] guard.begin ole={self.ole_used} refused={self.refused}", flush=True)

    def _debug_restore(self):
        status = _orig_restore(self)
        print(f"[dbg] guard.restore status={status} ole={self.ole_used}", flush=True)
        return status

    v.ClipboardGuard.begin = _debug_begin
    v.ClipboardGuard.restore = _debug_restore

ap = argparse.ArgumentParser()
ap.add_argument("--capture", action="store_true")
ap.add_argument("--label", required=True)
ap.add_argument("--text", required=True)
ap.add_argument("--recognize-file")
ap.add_argument("--warm", action="store_true")
ap.add_argument("--target-hwnd", type=lambda x: int(x, 0), default=None,
                help="hex/dec foreground window handle the delivery is expected to land in")
args = ap.parse_args()

ole = ctypes.OleDLL("ole32")
ole.OleInitialize.argtypes = [ctypes.c_void_p]
ole.OleGetClipboard.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
ole.OleSetClipboard.argtypes = [ctypes.c_void_p]
ole.OleFlushClipboard.argtypes = []
ole.OleInitialize(None)
original = ctypes.c_void_p()
result = {"at": stamp(), "id": args.label, "text": args.text,
          "mode": "actual _deliver, capturing=%s" % args.capture}
warm = None


def checkpoint(stage):
    result["stage"] = stage
    (RUN / f"{args.label}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(stage, flush=True)


def arm_session(cfg, hud_off=True):
    """Build a Dictator whose session fields match what press() would have produced."""
    d = v.Dictator(cfg, v.Hud(False))
    d.session += 1
    d.delivered = False
    d.text_parts = []
    d._stop_requested = threading.Event()
    d._timers = {"session": d.session, "feed_kind": "file_1x"}
    d.target_hwnd = args.target_hwnd if args.target_hwnd is not None else int(v.user32.GetForegroundWindow() or 0)
    result["target_hwnd"] = hex(d.target_hwnd)
    return d


try:
    ole.OleGetClipboard(ctypes.byref(original))
    checkpoint("original clipboard object retained")
    if not original.value:
        raise RuntimeError("Could not preserve original clipboard; skipped insertion")
    if not v.clipboard_write("VD_TEST_ORIGINAL_CLIPBOARD"):
        raise RuntimeError("Could not initialize test clipboard")
    checkpoint("sentinel clipboard written")
    v._capturing_flag["on"] = args.capture
    t0 = time.perf_counter()
    if args.recognize_file:
        with wave.open(args.recognize_file, "rb") as w:
            pcm = w.readframes(w.getnframes())
            if w.getframerate() != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
                raise ValueError("Expected 16k PCM16 mono file")
        cfg = v.load_config()
        warm = v.WarmLink(cfg, reuse=bool(args.warm))
        warm.start()
        d = arm_session(cfg)
        d.state = "recording"
        result["mode"] = "file PCM at 1x -> production _run_stream -> _deliver -> real Ctrl+V"
        timing = {}

        def feed():
            for i in range(0, len(pcm), 3200):
                d.mic.buf.extend(pcm[i:i + 3200])
                d.mic.q.put(pcm[i:i + 3200])
                time.sleep(len(pcm[i:i + 3200]) / 32000)
            timing["feed_ended_at"] = time.perf_counter()
            d._timers["key_up_at"] = timing["feed_ended_at"]
            d.state = "busy"
            d.mic.q.put(None)

        feeder = threading.Thread(target=feed, daemon=True)
        feeder.start()
        d._run_stream(d.session)
        feeder.join(timeout=1)
        result["state_after"] = d.state
        result["recognized_text"] = "".join(d.text_parts)
        result["timers"] = {k: val for k, val in d._timers.items()}
        result["warm_reused"] = d._timers.get("warm")
        if "feed_ended_at" in timing:
            result["feed_end_to_delivery_return_ms"] = round((time.perf_counter() - timing["feed_ended_at"]) * 1000, 2)
    elif args.capture:
        d = arm_session(v.load_config())
        d.state = "busy"
        result["delivered"] = d._deliver(args.text, {"session": d.session})
        result["state_after"] = d.state
    else:
        result["delivered"] = v.insert_text(args.text)
    result["insertion_call_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    checkpoint("product insertion returned")
    v.drain_clipboard_restores(timeout=3)   # 恢复现在延迟到后台，先等它落完再验后置条件
    result["clipboard_restored_by_product"] = v.clipboard_read() == "VD_TEST_ORIGINAL_CLIPBOARD"
    result["clipboard_contains_test_output"] = v.clipboard_read() == args.text
    result["capture_flag_after"] = v.is_capturing()
    checkpoint("clipboard postcondition read")
except Exception as e:
    result["error"] = f"{type(e).__name__}: {e}"
finally:
    v.drain_clipboard_restores(timeout=2)
    if original.value:
        restored = False
        last_error = None
        for attempt in range(60):
            try:
                ole.OleSetClipboard(original)
                ole.OleFlushClipboard()
                restored = True
                break
            except OSError as e:
                last_error = e
                time.sleep(0.1)
        result["original_clipboard_restored_by_fixture"] = restored
        if restored:
            checkpoint("original clipboard object restored")
        else:
            result["clipboard_restore_error"] = str(last_error)
        # The short-lived process releases remaining COM references on exit.
        checkpoint("clipboard cleanup finished")
    ole.OleUninitialize()
    if warm:
        warm.shutdown()
(RUN / f"{args.label}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({k: x for k, x in result.items() if k != "timers"}, ensure_ascii=False))
