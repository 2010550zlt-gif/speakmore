from __future__ import annotations
import ctypes
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
WM_KEYDOWN, WM_KEYUP = 0x100, 0x101
WM_HOTKEY = 0x0312
WM_TIMER = 0x0113
KEYEVENTF_KEYUP = 2
KEYEVENTF_UNICODE = 4
GMEM_MOVEABLE = 2
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x4000
HOTKEY_ALREADY_REGISTERED = 1409
HOTKEY_RESERVE_ID = 0x5D01
CF_TEXT, CF_BITMAP, CF_METAFILEPICT = 1, 2, 3
CF_OEMTEXT, CF_DIB, CF_PALETTE = 7, 8, 9
CF_UNICODETEXT, CF_ENHMETAFILE, CF_HDROP, CF_LOCALE, CF_DIBV5 = 13, 14, 15, 16, 17
WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0104, 0x0105   # 按住 Alt 时按键走系统键消息
LLKHF_EXTENDED = 0x01
LLKHF_INJECTED = 0x10                         # 注入事件标志（旧命名 LLKFS_REPEAT 是错的）
INJECT_TAG = 0x56444943                       # 只忽略本产品注入的键；远端桌面/辅助输入也应能触发
VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
VK_LSHIFT, VK_RSHIFT = 0xA0, 0xA1
VK_LCONTROL, VK_RCONTROL = 0xA2, 0xA3
VK_LMENU, VK_RMENU = 0xA4, 0xA5
MODIFIER_KEYS = {
    VK_SHIFT: (VK_SHIFT, VK_LSHIFT, VK_RSHIFT),
    VK_CONTROL: (VK_CONTROL, VK_LCONTROL, VK_RCONTROL),
    VK_MENU: (VK_MENU, VK_LMENU, VK_RMENU),
}

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
gdi32 = ctypes.windll.gdi32
# 所有 64 位指针相关的签名必须在首次调用前声明：GlobalLock 默认 restype 是 c_int，
# 而首次「读剪贴板」发生在写之前，截断指针只会在某些地址上偶发崩溃。
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
user32.EnumClipboardFormats.restype = wintypes.UINT
user32.GetClipboardFormatNameW.argtypes = [wintypes.UINT, wintypes.LPWSTR, ctypes.c_int]
user32.GetClipboardFormatNameW.restype = ctypes.c_int
user32.CopyImage.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.CopyImage.restype = wintypes.HANDLE
kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.restype = wintypes.HGLOBAL
gdi32.CopyEnhMetaFileW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR]
gdi32.CopyEnhMetaFileW.restype = wintypes.HANDLE
gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
gdi32.DeleteObject.restype = wintypes.BOOL
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.GetClipboardOwner.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_ulong]
user32.keybd_event.restype = None
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.HMODULE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
user32.KillTimer.restype = wintypes.BOOL

class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt_x", wintypes.LONG), ("pt_y", wintypes.LONG),
    ]


user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.restype = ctypes.c_ssize_t
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL



gdi32.DeleteEnhMetaFile.argtypes = [wintypes.HANDLE]
gdi32.DeleteEnhMetaFile.restype = wintypes.BOOL
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]
class INPUT(ctypes.Structure): _fields_ = [("type", wintypes.DWORD), ("union", INPUTUNION)]
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT


class ClipboardSnapshotError(OSError):
    """The original clipboard cannot be fully preserved; never overwrite it."""


def unicode_inputs(text):
    """Literal UTF-16 input, including LF; never inject a Return shortcut."""
    events = []
    for char in text.replace('\r\n', '\n').replace('\r', '\n'):
        raw = char.encode('utf-16-le')
        for offset in range(0, len(raw), 2):
            unit = int.from_bytes(raw[offset:offset+2], 'little')
            events.extend(INPUT(1, INPUTUNION(KEYBDINPUT(0, unit, flags, 0, INJECT_TAG)))
                          for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    return events


def _dup_clipboard_handle(fmt: int, h: int) -> tuple[str, int] | None:
    """把剪贴板里的一个格式复制成自有句柄。复制不了就返回 None（调用方会拒绝粘贴）。"""
    if fmt == CF_BITMAP:
        copy = user32.CopyImage(h, 0, 0, 0, 0)      # IMAGE_BITMAP，原尺寸
        return ("gdi", copy) if copy else None
    if fmt == CF_ENHMETAFILE:
        copy = gdi32.CopyEnhMetaFileW(h, None)
        return ("enh", copy) if copy else None
    if fmt in (CF_METAFILEPICT, CF_PALETTE):
        return None                                  # 内部还嵌着 GDI 句柄，重建成本高，直接拒绝
    size = kernel32.GlobalSize(h)
    if not size:
        return None
    src = kernel32.GlobalLock(h)
    if not src:
        return None
    copy = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
    dst = kernel32.GlobalLock(copy) if copy else None
    try:
        if not dst:
            if copy:
                kernel32.GlobalFree(copy)
            return None
        ctypes.memmove(dst, src, size)
        return ("mem", copy)
    finally:
        kernel32.GlobalUnlock(h)
        if dst:
            kernel32.GlobalUnlock(copy)


def _free_clipboard_items(items: list[tuple[int, str, int]]) -> None:
    for _, kind, h in items:
        try:
            if kind == "enh":
                gdi32.DeleteEnhMetaFile(h)
            elif kind == "gdi":
                gdi32.DeleteObject(h)
            else:
                kernel32.GlobalFree(h)
        except OSError:  # pragma: no cover
            pass


class Hotkey:
    """低位键盘钩子，支持 hold（按下开始/抬起结束）与 toggle（抬起切换）两种触发。"""

    WH_KEYBOARD_LL = 13
    HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
        ]

    def __init__(self, cfg: dict, on_press, on_release, on_toggle, on_cancel=None, is_active=None) -> None:
        self.cfg = cfg
        self.on_press = on_press
        self.on_release = on_release
        self.on_toggle = on_toggle
        self.on_cancel = on_cancel
        self.is_active = is_active or (lambda: False)
        self._hook = None
        self._proc = self.HOOKPROC(self._handler)
        self._pressed = False   # 我们捕获过的那次按下；兼作自动重复去重
        self._cancelled_press = False   # 本次按下已被 Esc 取消：keyup 不再派发 release/toggle
        self._cancel_down = False
        self._cancel_consumed = False
        # 钩子看到的物理修饰键状态优先于 GetAsyncKeyState：同一次按键里
        # Shift 的异步状态可能还没更新，只靠轮询会把 Ctrl+Shift+V 误判成 Ctrl+V。
        self._mod_down = {key: None for keys in MODIFIER_KEYS.values() for key in keys}
        self.registered = False
        self.reserve_error = None
        self.space_hold = (cfg['hotkey'] == {'ctrl': False, 'alt': False, 'shift': False, 'vk': 32}
                           and cfg['trigger'] == 'hold')
        self._space_timer = None
        self._space_window = None
        self._space_started = False
        self._space_passthrough = False
        self.diagnostics = {'sequence': 0, 'state': 'ready', 'space_down_count': 0,
                            'start_count': 0, 'release_count': 0, 'last_event_at': None}

    def _note_space(self, state, **counts):
        # Immutable snapshots let the publisher read without blocking the keyboard hook.
        current = self.diagnostics
        self.diagnostics = {**current, 'sequence': current['sequence'] + 1,
                            'state': state, 'last_event_at': time.time(),
                            **{key: current[key] + value for key, value in counts.items()}}

    def _clear_space_timer(self):
        if self._space_timer:
            user32.KillTimer(None, self._space_timer)
            self._space_timer = None

    def _space_mods_ok(self):
        return self._mods_ok() and not any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x5B, 0x5C))

    def _replay_space(self, key_up=True):
        # Replay a real virtual key, rather than Unicode, so IME candidate selection still works.
        events = [INPUT(1, INPUTUNION(KEYBDINPUT(32, 0, 0, 0, INJECT_TAG)))]
        if key_up:
            events.append(INPUT(1, INPUTUNION(KEYBDINPUT(32, 0, KEYEVENTF_KEYUP, 0, INJECT_TAG))))
        packet = (INPUT * len(events))(*events)
        user32.SendInput(len(events), packet, ctypes.sizeof(INPUT))

    def _space_timeout(self):
        # Runs on the hook's message-loop thread: no timer worker can race with keyup.
        self._clear_space_timer()
        if not self._pressed or self._cancelled_press or self._space_started:
            return
        # Swallowing keydown can leave GetAsyncKeyState(Space) unset. The matching
        # hook events (_pressed) are authoritative; keyup and cancellation disarm us.
        reason = ('focus_changed' if user32.GetForegroundWindow() != self._space_window else
                  'modifiers_changed' if not self._space_mods_ok() else
                  'session_active' if self.is_active() else None)
        if reason:
            self._cancelled_press = True
            self._note_space(reason)
            return
        self._space_started = True
        self._note_space('recording_started', start_count=1)
        self._fire(self.on_press)

    def _handle_space(self, down):
        if self._space_passthrough:
            if not down:
                self._space_passthrough = False
            return False
        if down:
            if self._pressed:
                return True
            self._note_space('space_down', space_down_count=1)
            if not self._space_mods_ok() or self.is_active():
                # Keep this whole press ordinary even if a modifier is released first.
                self._space_passthrough = True
                self._note_space('ordinary_space')
                return False
            self._pressed = True
            self._cancelled_press = self._space_started = False
            self._space_window = user32.GetForegroundWindow()
            self._space_timer = user32.SetTimer(None, 0, int(self.cfg.get('hotkey_hold_ms', 400)), None)
            if not self._space_timer:
                self._pressed = False
                self._space_passthrough = True
                self._note_space('timer_failed')
                return False
            self._note_space('waiting_for_hold')
            return True
        if self._pressed:
            self._clear_space_timer()
            self._pressed = False
            if not self._cancelled_press:
                if self._space_started:
                    self._note_space('recording_released', release_count=1)
                    self._fire(self.on_release)
                elif user32.GetForegroundWindow() == self._space_window and self._space_mods_ok():
                    self._replay_space()
                    self._note_space('short_tap')
                else:
                    self._note_space('tap_discarded_focus_or_modifiers')
            self._space_started = self._cancelled_press = False
            return True
        return False

    def _mod_state(self, vk: int) -> bool:
        keys = MODIFIER_KEYS.get(vk, (vk,))
        tracked = [self._mod_down[key] for key in keys if self._mod_down.get(key) is not None]
        if any(tracked):
            return True
        if len(tracked) == len(keys):
            return False
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)

    def _mods_ok(self) -> bool:
        hk = self.cfg["hotkey"]
        return (
            self._mod_state(VK_CONTROL) == hk["ctrl"]
            and self._mod_state(VK_MENU) == hk["alt"]
            and self._mod_state(VK_SHIFT) == hk["shift"]
        )

    def _reserve(self) -> None:
        hk = self.cfg["hotkey"]
        mods = ((MOD_CONTROL if hk["ctrl"] else 0) | (MOD_ALT if hk["alt"] else 0)
                | (MOD_SHIFT if hk["shift"] else 0))
        kernel32.SetLastError(0)
        self.registered = bool(mods and user32.RegisterHotKey(
            None, HOTKEY_RESERVE_ID, mods | MOD_NOREPEAT, int(hk["vk"])))
        self.reserve_error = None if self.registered else (kernel32.GetLastError() or 0)

    def _release_reservation(self) -> None:
        if self.registered:
            user32.UnregisterHotKey(None, HOTKEY_RESERVE_ID)
            self.registered = False

    def _fire(self, fn) -> None:
        # 不再共用防抖：结束/切换事件被防抖吞掉就是「松手停不下来」的根因。
        fn(time.perf_counter())

    def _handler(self, code, wparam, lparam) -> int:
        if code >= 0 and wparam in (WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP):
            info = self.KBDLLHOOKSTRUCT.from_address(lparam)
            # 只忽略本产品自己合成的粘贴按键。远端桌面、屏幕键盘和辅助输入
            # 也会带 INJECTED 标志；一律忽略会让这些用户的快捷键完全失灵。
            if (info.flags & LLKHF_INJECTED) and info.dwExtraInfo == INJECT_TAG:
                return int(user32.CallNextHookEx(self._hook, code, wparam, lparam))
            down = wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)
            if info.vkCode in self._mod_down:
                self._mod_down[info.vkCode] = down
            cancel_vk = int(self.cfg.get("cancel_vk", 27) or 0)
            if cancel_vk and info.vkCode == cancel_vk:
                if down:
                    if not self._cancel_down:
                        self._cancel_down = True
                        if self.on_cancel is not None and (self.is_active() or (self.space_hold and self._pressed)):
                            self._cancel_consumed = True
                            self._cancelled_press = self._pressed
                            if self.is_active() or self._space_started:
                                self._fire(self.on_cancel)
                            self._clear_space_timer()
                            if self.space_hold:
                                self._note_space('cancelled')
                            return 1
                    if self._cancel_consumed:   # 消费自动重复，别让 Esc 漏进前台程序
                        return 1
                else:
                    self._cancel_down = False
                    if self._cancel_consumed:
                        self._cancel_consumed = False
                        return 1
                return int(user32.CallNextHookEx(self._hook, code, wparam, lparam))
            if self.space_hold:
                if info.vkCode == 32:
                    if self._handle_space(down):
                        return 1
                elif down and self._pressed and not self._space_started and not self._cancelled_press:
                    # Flush before the following character to preserve typing order.
                    self._clear_space_timer()
                    if user32.GetForegroundWindow() == self._space_window:
                        self._replay_space(key_up=False)
                        self._space_passthrough = True
                        self._pressed = False
                        self._note_space('typing_interrupted_hold')
                    else:
                        self._cancelled_press = True
                        self._note_space('focus_changed')
                return int(user32.CallNextHookEx(self._hook, code, wparam, lparam))
            if info.vkCode == self.cfg["hotkey"]["vk"]:
                if down and self._pressed:
                    # 按住期间的键盘自动重复：既不重开会话，也不能漏进前台
                    # （先松 Alt 后剩下的 Ctrl+V 重复会直接触发粘贴）
                    return 1
                if down and not self._pressed and self._mods_ok():
                    self._pressed = True
                    self._cancelled_press = False
                    if self.cfg["trigger"] == "hold":
                        self._fire(self.on_press)
                    return 1
                if not down and self._pressed:
                    # 抬起只比主键：先松 Alt/Ctrl 也必须能结束本次听写
                    self._pressed = False
                    if self._cancelled_press:   # Esc 已取消，toggle 不能再开一轮
                        self._cancelled_press = False
                        return 1
                    if self.cfg["trigger"] == "hold":
                        self._fire(self.on_release)
                    else:
                        self._fire(self.on_toggle)
                    return 1
        return int(user32.CallNextHookEx(self._hook, code, wparam, lparam))

    def install(self) -> None:
        self._reserve()
        self._hook = user32.SetWindowsHookExW(
            self.WH_KEYBOARD_LL, ctypes.cast(self._proc, ctypes.c_void_p), None, 0
        )
        if not self._hook:
            self._release_reservation()
            raise RuntimeError(f"全局热键安装失败（GetLastError={kernel32.GetLastError()}）")

    def run(self) -> None:
        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x8000 + 73:
                self.last_ping = time.monotonic()
                continue
            if msg.message == WM_TIMER and msg.wParam == self._space_timer:
                self._space_timeout()
                continue
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def uninstall(self) -> None:
        self._clear_space_timer()
        self._pressed = False
        self._cancelled_press = True
        if self._hook:
            user32.UnhookWindowsHookEx(self._hook)
            self._hook = None
        self._release_reservation()


class GUIInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                *[(name, wintypes.HWND) for name in ("active", "focus", "capture", "menu", "move", "caret")],
                ("rect", wintypes.RECT)]


user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUIInfo)]
user32.GetGUIThreadInfo.restype = wintypes.BOOL


@dataclass(frozen=True)
class Target:
    window: int
    control: int
    protection: str


def target():
    hwnd = user32.GetForegroundWindow()
    info = GUIInfo(); info.cbSize = ctypes.sizeof(info)
    thread = user32.GetWindowThreadProcessId(hwnd, None)
    if hwnd and user32.GetGUIThreadInfo(thread, ctypes.byref(info)) and info.focus:
        return Target(int(hwnd), int(info.focus), "control")
    return Target(int(hwnd or 0), 0, "window")


class ClipboardOwnerWindow:
    """Keep ownership notifications responsive while the service blocks on stdin.

    EmptyClipboard notifies the previous owner synchronously. A window created
    on the stdio thread has no message pump and stalls subsequent worker writes.
    Only window creation, message dispatch and destruction belong to this thread;
    clipboard transactions remain serialized by ClipboardManager.
    """
    def __init__(self):
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                          ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                          wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
        user32.CreateWindowExW.restype = wintypes.HWND
        self.hwnd = None
        self.thread_id = None
        self.error = None
        self.ready = threading.Event()
        self.stopping = threading.Event()
        def run():
            try:
                self.thread_id = kernel32.GetCurrentThreadId()
                self.hwnd = user32.CreateWindowExW(0, 'STATIC', 'Voicedict Clipboard', 0, 0, 0, 0, 0, -3, None, None, None)
                if not self.hwnd: raise OSError('无法建立剪贴板事务窗口')
                self.ready.set()
                message = MSG()
                while not self.stopping.is_set():
                    result = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
                    if result == -1: raise OSError('剪贴板窗口消息循环失败')
                    if result == 0: break
                    user32.TranslateMessage(ctypes.byref(message))
                    user32.DispatchMessageW(ctypes.byref(message))
            except Exception as exc:
                self.error = str(exc)
            finally:
                if self.hwnd:
                    user32.DestroyWindow(self.hwnd)
                    self.hwnd = None
                self.ready.set()
        self.thread = threading.Thread(target=run, daemon=True, name='clipboard-owner')
        self.thread.start()
        if not self.ready.wait(3):
            self.stopping.set()
            raise OSError('剪贴板事务窗口启动超时')
        if self.error: raise OSError(self.error)

    def close(self):
        self.stopping.set()
        if self.thread.is_alive() and self.thread_id:
            if not user32.PostThreadMessageW(self.thread_id, 0x12, 0, 0):
                raise OSError('剪贴板窗口退出请求失败')
            self.thread.join(timeout=2)
            if self.thread.is_alive(): raise OSError('剪贴板窗口未及时退出')


class WinClipboard:
    """All methods between open/close run in one OS clipboard transaction."""
    def __init__(self):
        self.owner = ClipboardOwnerWindow()
        self.hwnd = self.owner.hwnd
        self.write_phases = []

    def dispose(self):
        self.owner.close()
        self.hwnd = None

    def open(self):
        if not self.owner.thread.is_alive() or self.owner.error:
            raise OSError('剪贴板窗口消息循环不可用，识别文字已保留')
        for _ in range(8):
            if user32.OpenClipboard(self.hwnd): return
            time.sleep(.01)
        raise OSError("剪贴板被占用")

    def close(self):
        if not user32.CloseClipboard(): raise OSError("关闭剪贴板失败")
        # Windows may add synthesized TEXT/OEM/LOCALE entries on close. Take
        # the committed sequence before paste, but only while we still own it.
        seq = self.sequence()
        return seq if user32.GetClipboardOwner() == self.hwnd else None

    def sequence(self): return user32.GetClipboardSequenceNumber()

    def prepare(self, text):
        raw = text.encode("utf-16-le") + b"\0\0"
        h = kernel32.GlobalAlloc(2, len(raw))
        if not h: raise MemoryError("剪贴板内存分配失败")
        p = kernel32.GlobalLock(h)
        if not p:
            kernel32.GlobalFree(h); raise MemoryError("剪贴板内存锁定失败")
        try: ctypes.memmove(p, raw, len(raw))
        finally: kernel32.GlobalUnlock(h)
        return [(13, "mem", h)]

    def snapshot(self):
        items = []
        try:
            fmt = 0
            while True:
                ctypes.windll.kernel32.SetLastError(0)
                fmt = user32.EnumClipboardFormats(fmt)
                if not fmt:
                    if ctypes.windll.kernel32.GetLastError(): raise ClipboardSnapshotError("枚举剪贴板失败，原内容未覆盖")
                    return items
                kernel32.SetLastError(0)
                handle = user32.GetClipboardData(fmt)
                error = kernel32.GetLastError()
                if not handle:
                    name = ctypes.create_unicode_buffer(256)
                    user32.GetClipboardFormatNameW(fmt, name, len(name))
                    raise ClipboardSnapshotError(f"无法备份剪贴板格式 {name.value or fmt}（{fmt}，Windows {error}），原内容未覆盖")
                item = _dup_clipboard_handle(fmt, handle)
                if item is None: raise ClipboardSnapshotError(f"无法安全备份剪贴板格式 {fmt}，原内容未覆盖")
                items.append((fmt, *item))
        except Exception:
            self.free(items); raise

    def write(self, items):
        self.write_phases = []
        started = time.perf_counter()
        if not user32.EmptyClipboard(): raise OSError("清空剪贴板失败")
        self.write_phases.append(['empty', round((time.perf_counter()-started)*1000, 1)])
        started = time.perf_counter()
        while items:
            fmt, kind, handle = items[0]
            if not user32.SetClipboardData(fmt, handle): raise OSError("写入剪贴板失败")
            items.pop(0)  # transferred handles belong to Windows
        self.write_phases.append(['set', round((time.perf_counter()-started)*1000, 1)])

    def free(self, items):
        _free_clipboard_items(items); items.clear()

    def paste(self):
        events=[INPUT(1,INPUTUNION(KEYBDINPUT(vk,0,flags,0,INJECT_TAG))) for vk,flags in ((17,0),(86,0),(86,2),(17,2))]
        sent=user32.SendInput(len(events),(INPUT*len(events))(*events),ctypes.sizeof(INPUT))
        if sent != len(events): raise OSError("Ctrl+V 输入事件发送失败")

    def type_text(self, text, valid):
        # Keep every OS call small, and recheck the exact target before each
        # batch. Never replay a partial batch: it could duplicate text.
        text = text.replace('\r\n', '\n').replace('\r', '\n')
        for offset in range(0, len(text), 16):
            if self.modifiers() or not valid():
                raise OSError('兼容输入已停止：输入位置变化或修饰键按下，识别文字已保留')
            events = unicode_inputs(text[offset:offset+16])
            sent = user32.SendInput(len(events), (INPUT*len(events))(*events), ctypes.sizeof(INPUT))
            if sent != len(events):
                # If Windows accepted a down event alone, release that unit;
                # never resend any text from a partially accepted batch.
                if sent and not events[sent-1].union.ki.dwFlags & KEYEVENTF_KEYUP:
                    key = events[sent-1].union.ki
                    release = INPUT(1, INPUTUNION(KEYBDINPUT(key.wVk, key.wScan, key.dwFlags | KEYEVENTF_KEYUP, 0, INJECT_TAG)))
                    user32.SendInput(1, ctypes.byref(release), ctypes.sizeof(INPUT))
                raise OSError('兼容输入未完整发送，识别文字已保留；请检查目标窗口权限')
        if not valid(): raise OSError('兼容输入结束时输入位置变化，请核对已输入文字')

    def modifiers(self): return any(user32.GetAsyncKeyState(v) & 0x8000 for v in (16, 17, 18))


class ClipboardManager:
    def __init__(self, driver=None, report=lambda *args: None):
        self.driver = driver or WinClipboard()
        self.report = report
        self.lock = threading.RLock()
        self.pending = None
        self.timer = None
        self.restore_generation = 0

    def capture(self): return target()

    def _restore_open(self):
        if not self.pending: return
        seq, items = self.pending
        # Keep backup if restoration fails; the next transaction retries it.
        if self.driver.sequence() == seq:
            self.driver.write(items)
            self.report("restored")
        else:
            self.driver.free(items); self.report("skipped_new_content")
        self.pending = None

    def restore(self, generation=None):
        with self.lock:
            if generation is not None and generation != self.restore_generation: return
            try:
                self.driver.open()
                try: self._restore_open()
                finally: self.driver.close()
            except Exception as exc: self.report("restore_failed", str(exc))

    def _mark(self, marks, name, since):
        now = time.perf_counter()
        marks.append([name, round((now - since) * 1000, 1)])
        return now

    def deliver(self, text, valid, delay_ms=150):
        import hashlib
        self.report('delivery_input', {'sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(), 'chars': len(text)})
        with self.lock:
            self.restore_generation += 1
            generation=self.restore_generation
            if self.timer: self.timer.cancel()
            marks = []
            since = time.perf_counter()
            # 转写可能很快，用户这时也许还没松开 Ctrl/Shift。带着物理修饰键
            # 注入 Ctrl+V 会变成另一种组合键（例如 Ctrl+Shift+V 无格式粘贴）。
            deadline = since + 1.0
            while self.driver.modifiers() and time.perf_counter() < deadline: time.sleep(.01)
            since = self._mark(marks, "modifiers", since)
            if self.driver.modifiers(): raise OSError("修饰键仍按下，结果已保留")
            prepared = self.driver.prepare(text)
            since = self._mark(marks, "prepare", since)
            backup = None
            wrote = False
            try:
                self.driver.open()
                since = self._mark(marks, "open", since)
                try:
                    self._restore_open()
                    since = self._mark(marks, "restore_pending", since)
                    seq = self.driver.sequence()
                    backup = self.driver.snapshot()
                    since = self._mark(marks, "snapshot", since)
                    if not valid() or self.driver.sequence() != seq: raise OSError("投递位置或剪贴板已改变")
                    try: self.driver.write(prepared)
                    except Exception:
                        self.pending = (self.driver.sequence(), backup); backup = None
                        self._restore_open(); raise
                    since = self._mark(marks, "write", since)
                    if getattr(self.driver, 'write_phases', None):
                        self.report('clipboard_write_detail', list(self.driver.write_phases))
                    self.pending = (self.driver.sequence(), backup); backup = None
                    wrote = True
                finally:
                    committed = self.driver.close()
                    if wrote and committed is not None:
                        self.pending = (committed, self.pending[1])
                    since = self._mark(marks, "close", since)
                if not valid():
                    self.restore(); raise OSError("投递位置已改变，结果已保留")
                self.driver.paste()
                since = self._mark(marks, "paste", since)
                self.timer = threading.Timer(delay_ms / 1000, self.restore, args=(generation,))
                self.timer.daemon = True; self.timer.start()
                # 逐段耗时走既有事件通道：投递卡顿时能直接看出卡在哪一段。
                return "paste_issued"
            except ClipboardSnapshotError as exc:
                if not valid() or self.driver.modifiers(): raise OSError('输入位置已变化，识别文字已保留') from exc
                self.report('unicode_fallback', str(exc))
                self.driver.type_text(text, valid)
                self._mark(marks, 'unicode_input', since)
                return 'typed_unicode'
            finally:
                self.report('delivery_phases', marks)
                self.driver.free(prepared)
                if backup is not None: self.driver.free(backup)

    def close(self):
        self.restore_generation += 1
        if self.timer: self.timer.cancel()
        self.restore()
        dispose = getattr(self.driver, 'dispose', None)
        if dispose: dispose()


class HotkeyThread:
    def __init__(self, cfg, submit, active, on_diagnostic=None):
        self.error = None
        self.reserved = False
        self.reserve_error = None
        self.ready = threading.Event()
        self.thread_id = None
        self.hook = None
        self._closing = threading.Event()
        self._publisher = None
        def run():
            self.thread_id = kernel32.GetCurrentThreadId()
            hook = Hotkey(cfg, lambda at: submit("start", at), lambda at: submit("stop", at),
                          lambda at: submit("toggle", at), lambda at: submit("cancel", at), active)
            self.hook = hook
            try:
                hook.install()
                self.reserved, self.reserve_error = hook.registered, hook.reserve_error
                hook.last_ping = time.monotonic()
                self.ready.set(); hook.run()
            except Exception as exc: self.error = str(exc); self.ready.set()
            finally: hook.uninstall()
        self.thread = threading.Thread(target=run, daemon=True, name="hotkey")
        self.thread.start(); self.ready.wait(3)
        if self.error: raise RuntimeError(self.error)
        if on_diagnostic:
            def publish():
                sequence = 0
                while not self._closing.wait(.15):
                    snapshot = self.diagnostics()
                    if snapshot.get('sequence', 0) != sequence:
                        sequence = snapshot['sequence']
                        on_diagnostic(snapshot)
            self._publisher = threading.Thread(target=publish, daemon=True, name='hotkey-diagnostics')
            self._publisher.start()

    def diagnostics(self):
        return {**(self.hook.diagnostics if self.hook else {}), 'thread_alive': self.thread.is_alive(),
                'reserved': self.reserved, 'reserve_error': self.reserve_error,
                'heartbeat_age_ms': round(1000*(time.monotonic()-getattr(self.hook, 'last_ping', 0)))}

    def probe(self):
        return bool(self.thread.is_alive() and self.thread_id and
                    user32.PostThreadMessageW(self.thread_id, 0x8000 + 73, 0, 0) and
                    self.diagnostics()['heartbeat_age_ms'] < 11000)

    def close(self):
        self._closing.set()
        if self._publisher: self._publisher.join(timeout=1)
        if self.thread_id: user32.PostThreadMessageW(self.thread_id, 0x12, 0, 0)
        self.thread.join(timeout=2)


class SingleInstance:
    def __init__(self, root=None):
        import getpass, hashlib, os
        from pathlib import Path
        from .config import data_root
        root = os.path.normcase(os.path.abspath(str(root or data_root())))
        default = os.path.normcase(os.path.abspath(str(Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'Voicedict')))
        # Keep the legacy name for installed cores; custom roots are isolated test/deployment instances.
        suffix = '' if root == default else '-' + hashlib.sha256(root.encode('utf-8')).hexdigest()[:16]
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        self.handle = kernel32.CreateMutexW(None, False, "Local\\Voicedict-Core-" + getpass.getuser() + suffix)
        if not self.handle: raise OSError("无法建立单实例互斥")
        self.existing = kernel32.GetLastError() == 183

    def close(self):
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None


