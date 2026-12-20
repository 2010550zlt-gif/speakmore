"""Physical-key human evidence with an owned native Win32 edit receiver.

Tk widgets lose widget focus when Alt is pressed; a native EDIT control keeps it.
The product path is unchanged: real low-level hook, real microphone, real cloud
ASR, real Win32 clipboard + SendInput, evidence read back from the edit control.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import sys
import time
import unicodedata
import uuid
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "validation"))
RUN = ROOT / "validation/runs/20261020-real"

from vdict.config import validate  # noqa: E402
from vdict.core import Core  # noqa: E402
from vdict.native import ClipboardManager, HotkeyThread, target  # noqa: E402
from vdict.providers import Providers  # noqa: E402
from vdict.storage import History  # noqa: E402

import real_acceptance  # noqa: E402
from device_speech import CoreBudget, EphemeralKey  # noqa: E402

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
WM_DESTROY = 0x0002
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WS_VSCROLL = 0x00200000
ES_MULTILINE = 0x0004
ES_AUTOVSCROLL = 0x0040
ES_LEFT = 0x0000
WS_EX_CLIENTEDGE = 0x00000200

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
                ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt", wintypes.POINT),
                ("lPrivate", wintypes.DWORD)]


user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                   wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p]


class NativeReceiver:
    def __init__(self, reference, title="SpeakMore physical receiver"):
        self.instance = kernel32.GetModuleHandleW(None)
        self.closed = False
        self.hwnd = None
        name = f"SpeakMoreNativeReceiver{uuid.uuid4().hex[:8]}"
        def proc(hwnd, msg, wp, lp):
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wp, lp)
        self.proc = WNDPROC(proc)
        wc = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, self.proc, 0, 0, self.instance, None,
                         None, None, None, name, None)
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            raise ctypes.WinError()
        self.hwnd = user32.CreateWindowExW(0x00000008, name, title, WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                                           80, 80, 940, 260, None, None, self.instance, None)
        if not self.hwnd:
            raise ctypes.WinError()
        self.edit = user32.CreateWindowExW(WS_EX_CLIENTEDGE, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_VSCROLL |
                                           ES_MULTILINE | ES_AUTOVSCROLL | ES_LEFT,
                                           12, 44, 900, 160, self.hwnd, None, self.instance, None)
        if not self.edit:
            raise ctypes.WinError()
        self.label = user32.CreateWindowExW(0, "STATIC", "请按住 Ctrl+Shift+V 朗读：" + reference + "（松手后不要动）", WS_CHILD | WS_VISIBLE,
                                            12, 8, 900, 32, self.hwnd, None, self.instance, None)
        user32.ShowWindow(self.hwnd, 5); user32.UpdateWindow(self.hwnd)
        self.force_foreground()
        user32.SetFocus(self.edit)
        self.pump(.1)
    def force_foreground(self):
        hwnd = self.hwnd
        foreground = user32.GetForegroundWindow()
        tid = user32.GetWindowThreadProcessId(foreground, None)
        current = kernel32.GetCurrentThreadId()
        attached = False
        if tid and tid != current:
            attached = bool(user32.AttachThreadInput(current, tid, True))
        try:
            user32.BringWindowToTop(hwnd); user32.SetForegroundWindow(hwnd); user32.SetFocus(self.edit)
        finally:
            if attached:
                user32.AttachThreadInput(current, tid, False)
    def prepare(self):
        self.force_foreground(); user32.SetFocus(self.edit); self.pump(.05)
    def pump(self, seconds):
        end = time.perf_counter() + seconds
        message = MSG()
        while time.perf_counter() < end:
            while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(message)); user32.DispatchMessageW(ctypes.byref(message))
            time.sleep(.005)
    def text(self):
        length = user32.SendMessageW(self.edit, WM_GETTEXTLENGTH, 0, None)
        buffer = ctypes.create_unicode_buffer(int(length) + 1)
        user32.SendMessageW(self.edit, WM_GETTEXT, length + 1, ctypes.cast(buffer, ctypes.c_void_p))
        return buffer.value
    def close(self):
        if not self.closed:
            self.closed = True
            user32.DestroyWindow(self.hwnd)
            self.pump(.1)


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


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference", default="请在周五之前把测试报告发给我，抄送项目组。")
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument("--label", default="human-v1")
    args = parser.parse_args()
    receiver = NativeReceiver(args.reference)
    history = History(RUN / "human-data", enabled=False)
    key = EphemeralKey(real_acceptance.key())
    budget = CoreBudget()
    cfg = validate({"warm": False, "retries": 0, "mode": "quick", "max_seconds": 30, "min_seconds": .3,
                    "history_enabled": False, "retain_failed_audio": False})
    events, keyboard = [], []
    clipboard = ClipboardManager()
    row = {"id": uuid.uuid4().hex, "mode": "human_speech_physical_key", "human_evidence": True,
           "physical_key": True, "audio_retained": False, "reference": args.reference, "receiver": "native_win32_edit",
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    core = None
    hook = None
    try:
        def deliver(expected, text, valid):
            issued = time.perf_counter()
            status = clipboard.deliver(text, lambda: valid() and target() == expected, 500)
            row["paste_issued_at"] = issued; row["delivery_status"] = status
            return status
        def emit(event):
            events.append(dict(event))
        def submit(action, at):
            keyboard.append({"action": action, "at": at, "source": "low_level_hook_non_injected"})
            core.on_hotkey(action, at)
        core = Core(cfg, key, history, emit=emit, deliver=deliver,
                    provider_factory=lambda k, call: Providers(k, call, authorize=budget.authorize))
        receiver.prepare()
        hook = HotkeyThread(cfg, submit, lambda: bool(core.active))
        row["hook_ready"] = hook.ready.is_set(); row["hook_error"] = hook.error
        receiver.pump(1.5)
        until = time.perf_counter() + args.timeout
        while core.active is None and time.perf_counter() < until:
            receiver.pump(.02)
        if core.active is None:
            row.update(status="INCOMPLETE", error="no physical hotkey event within timeout")
            return row
        started = time.perf_counter()
        while not any(x["action"] in ("stop", "toggle") for x in keyboard) and time.perf_counter() - started < args.timeout:
            receiver.pump(.02)
        row["hold_seconds"] = time.perf_counter() - started
        until = time.perf_counter() + 20
        while core.active is not None and time.perf_counter() < until:
            receiver.pump(.02)
        receiver.pump(.5)
        text = receiver.text()
        row.update(keyboard_events=keyboard, received_text=text, speech_detected=any(e.get("type")=="result" and e.get("raw") for e in events),
                   received=bool(text), normalized_edits=distance(normalize(args.reference), normalize(text)),
                   normalized_reference_chars=len(normalize(args.reference)),
                   delivered_ok=bool(text) and normalize(text) == normalize(args.reference),
                   events=[e for e in events if e.get("type") in ("result", "delivery", "complete", "error")],
                   status="PASS" if text and normalize(text) == normalize(args.reference) else "FAIL")
        if not text:
            row["error"] = "native receiver did not observe the pasted text"
        return row
    except Exception as exc:
        row.update(status="FAIL", error=f"{type(exc).__name__}: {exc}")
        return row
    finally:
        if hook:
            try: hook.close()
            except Exception: pass
        if core:
            try: core.shutdown()
            except Exception: pass
        try: clipboard.close()
        except Exception: pass
        receiver.close()
        with (RUN / f"{args.label}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        (RUN / f"{args.label}-native-report.json").write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({k: row.get(k) for k in ("mode", "status", "physical_key", "hold_seconds", "received",
                                                   "received_text", "normalized_edits", "error")}, ensure_ascii=False))


if __name__ == "__main__":
    raise SystemExit(main())
