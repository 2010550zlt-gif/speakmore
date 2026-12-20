"""本地剪贴板恢复探针：验证产品 ClipboardGuard 对纯文本 / 富格式的跨线程延迟恢复。

不联网、不录音、不改产品文件。`--keep` 直接快照当前剪贴板（用于真实应用复制的富内容）。
"""
import ctypes
from ctypes import wintypes
import importlib.util
import json
import os
import struct
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
BASE = Path(__file__).resolve().parent
_pointer = (BASE / "current-run.txt").read_text(encoding="utf-8").strip()
RUN = Path(os.environ.get("VOICEDICT_PROBE_RUN")
           or (_pointer if Path(_pointer).is_absolute() else BASE.parent / _pointer))
MODULE_DIR = Path(os.environ.get("VOICEDICT_PROBE_MODULE") or RUN)
SPEC = importlib.util.spec_from_file_location("probe_voicedict", MODULE_DIR / "voicedict.py")
v = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(v)

CF_DIB = 8


def clipboard_formats() -> list:
    out = []
    if not v._open_clipboard():
        return ["<open failed>"]
    try:
        fmt = 0
        while True:
            fmt = v.user32.EnumClipboardFormats(fmt)
            if not fmt:
                break
            buf = ctypes.create_unicode_buffer(256)
            n = v.user32.GetClipboardFormatNameW(fmt, buf, 256)
            out.append({"id": fmt, "name": buf.value if n else ""})
    finally:
        v.user32.CloseClipboard()
    return out


def set_dib_sentinel() -> None:
    header = struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 24, 0, 4, 0, 0, 0, 0)
    raw = header + b"\x20\x40\x80\x00"
    assert v.user32.OpenClipboard(None), "OpenClipboard failed"
    try:
        v.user32.EmptyClipboard()
        h = v.kernel32.GlobalAlloc(v.GMEM_MOVEABLE, len(raw))
        p = v.kernel32.GlobalLock(h)
        ctypes.memmove(p, raw, len(raw))
        v.kernel32.GlobalUnlock(h)
        assert v.user32.SetClipboardData(CF_DIB, h), "SetClipboardData CF_DIB failed"
    finally:
        v.user32.CloseClipboard()


def text_roundtrip() -> dict:
    v.clipboard_write("ORIGINAL-TEXT-SENTINEL")
    guard = v.save_clipboard()
    started = {"refused": guard.refused}
    v.clipboard_write("DICTATION-UNDER-TEST")
    guard.note_written()
    v.schedule_restore(guard, 150)
    drained = v.drain_clipboard_restores(3.0)
    return {
        "case": "text_only",
        **started,
        "drained": drained,
        "text_restored": v.clipboard_read() == "ORIGINAL-TEXT-SENTINEL",
    }


def dib_roundtrip() -> dict:
    set_dib_sentinel()
    before = clipboard_formats()
    guard = v.save_clipboard()
    started = {"refused": guard.refused}
    v.clipboard_write("DICTATION-UNDER-TEST")
    guard.note_written()
    v.schedule_restore(guard, 150)
    drained = v.drain_clipboard_restores(3.0)
    after = clipboard_formats()
    return {
        "case": "win32_dib",
        **started,
        "formats_before": before,
        "drained": drained,
        "formats_after": after,
        "dib_restored": v.clipboard_has_format(CF_DIB),
        "text_restored_not_dictation": v.clipboard_read() != "DICTATION-UNDER-TEST",
    }


def keep_roundtrip() -> dict:
    before = clipboard_formats()
    guard = v.save_clipboard()
    v.clipboard_write("DICTATION-UNDER-TEST")
    guard.note_written()
    time.sleep(0.2)
    status = guard.restore()
    after = clipboard_formats()
    return {
        "case": "keep_current",
        "refused": guard.refused,
        "formats_before": before,
        "restore_status": status,
        "formats_after": after,
        "major_formats_restored": {f["id"] for f in before if f["name"] not in ("DataObject", "Ole Private Data")}
        <= {f["id"] for f in after},
    }


def user_new_content_guard() -> dict:
    v.clipboard_write("ORIGINAL-TEXT-SENTINEL")
    guard = v.save_clipboard()
    assert not guard.refused
    v.clipboard_write("DICTATION-UNDER-TEST")
    guard.note_written()
    v.clipboard_write("USER-COPIED-SOMETHING-NEW")
    v.schedule_restore(guard, 200)
    v.drain_clipboard_restores(3.0)
    return {
        "case": "user_new_content",
        "kept_new_content": v.clipboard_read() == "USER-COPIED-SOMETHING-NEW",
    }


if __name__ == "__main__":
    if "--keep" in sys.argv:
        print(json.dumps(keep_roundtrip(), ensure_ascii=False, indent=2))
        raise SystemExit(0)
    original = v.clipboard_read()
    results = []
    try:
        results.append(text_roundtrip())
        results.append(dib_roundtrip())
        results.append(user_new_content_guard())
    finally:
        if original:
            v.clipboard_write(original)
    print(json.dumps({"module": str(MODULE_DIR), "results": results}, ensure_ascii=False, indent=2))
