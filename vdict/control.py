"""Same-user named-pipe control channel for the running core.

The core's stdio belongs to Electron; this channel lets the CLI query and
control a live instance without touching that pipe. Session controls and two
confirmed history mutations are exposed; the DACL is restricted to the user's SID.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import threading
import time
from ctypes import wintypes

PROTOCOL = 1
ALLOWED_ACTIONS = ("status", "start", "stop", "cancel", "history.delete", "history.organize")
MAX_REQUEST_BYTES = 1024 * 1024


class ControlError(RuntimeError):
    def __init__(self, message, winerror=None):
        super().__init__(message)
        self.winerror = winerror


def pipe_name(root):
    normalized = os.path.normcase(os.path.abspath(str(root)))
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return f"\\\\.\\pipe\\SpeakMore-ctl-{digest}"


def dispatch(service, request):
    rid = request.get("id") if isinstance(request, dict) else None
    if not isinstance(request, dict) or request.get("protocol") != PROTOCOL:
        return {"protocol": PROTOCOL, "id": rid, "ok": False,
                "error": {"type": "ValueError", "message": "不支持的协议版本"}}
    if request.get("action") not in ALLOWED_ACTIONS:
        return {"protocol": PROTOCOL, "id": rid, "ok": False,
                "error": {"type": "ValueError", "message": "不支持的控制通道动作"}}
    if request["action"].startswith("history."):
        from .history_ops import validate_mutation
        try:
            validate_mutation(request["action"], request.get("args"))
        except ValueError as exc:
            return {"protocol": PROTOCOL, "id": rid, "ok": False,
                    "error": {"type": "ValueError", "message": str(exc)}}
    return service.request(request)


if os.name == "nt":
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    PIPE_ACCESS_DUPLEX = 0x3
    PIPE_REJECT_REMOTE_CLIENTS = 0x8
    GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
    OPEN_EXISTING = 3
    ERROR_FILE_NOT_FOUND, ERROR_PIPE_BUSY, ERROR_OPERATION_ABORTED = 2, 231, 995
    ERROR_BROKEN_PIPE, ERROR_MORE_DATA, ERROR_PIPE_CONNECTED = 109, 234, 535
    INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD),
                    ("lpSecurityDescriptor", ctypes.c_void_p),
                    ("bInheritHandle", wintypes.BOOL)]

    kernel32.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                          wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
    kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.ConnectNamedPipe.restype = wintypes.BOOL
    kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    kernel32.DisconnectNamedPipe.restype = wintypes.BOOL
    kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                  ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel32.ReadFile.restype = wintypes.BOOL
    kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                   ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel32.WriteFile.restype = wintypes.BOOL
    kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    kernel32.FlushFileBuffers.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.CancelIoEx.restype = wintypes.BOOL
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    kernel32.WaitNamedPipeW.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                             wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.ULONG)]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL

    def _current_user_sid():
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
            raise ControlError("无法读取当前进程令牌")
        try:
            size = wintypes.DWORD()
            advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
            buffer = (ctypes.c_byte * size.value)()
            if not advapi32.GetTokenInformation(token, 1, buffer, size.value, ctypes.byref(size)):
                raise ControlError("无法读取令牌用户 SID")
            sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p)).contents
            text = wintypes.LPWSTR()
            if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
                raise ControlError("无法转换 SID 字符串")
            try:
                return text.value
            finally:
                kernel32.LocalFree(text)
        finally:
            kernel32.CloseHandle(token)

    def _security_attributes():
        # 默认 DACL 来自进程令牌，可能附带管理员组；显式只授予当前用户。
        sddl = f"D:(A;;GA;;;{_current_user_sid()})"
        descriptor = ctypes.c_void_p()
        if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
            raise ControlError("无法构建管道安全描述符")
        attrs = SECURITY_ATTRIBUTES()
        attrs.nLength = ctypes.sizeof(SECURITY_ATTRIBUTES)
        attrs.lpSecurityDescriptor = descriptor
        attrs.bInheritHandle = False
        return attrs, descriptor

    def _read_line(handle, limit=MAX_REQUEST_BYTES):
        chunks = []
        total = 0
        buffer = (ctypes.c_byte * 8192)()
        received = wintypes.DWORD()
        while True:
            if not kernel32.ReadFile(handle, buffer, len(buffer), ctypes.byref(received), None):
                error = ctypes.get_last_error()
                if error == ERROR_BROKEN_PIPE and chunks:
                    break
                raise ControlError(f"管道读取失败（错误码 {error}）", error)
            if received.value == 0:
                break
            chunk = bytes(buffer[:received.value])
            total += len(chunk)
            if total > limit:
                raise ControlError("控制请求过大")
            chunks.append(chunk)
            if b"\n" in chunk:
                break
        return b"".join(chunks).split(b"\n", 1)[0]

    def _write_line(handle, payload):
        data = json.dumps(payload, ensure_ascii=True).encode("ascii") + b"\n"
        written = wintypes.DWORD()
        if not kernel32.WriteFile(handle, data, len(data), ctypes.byref(written), None) or written.value != len(data):
            raise ControlError(f"管道写入失败（错误码 {ctypes.get_last_error()}）", ctypes.get_last_error())
        kernel32.FlushFileBuffers(handle)


class ControlServer:
    """One client at a time; a channel failure never interrupts dictation."""

    def __init__(self, service, root):
        self.service = service
        self.name = pipe_name(root)
        self.stop_event = threading.Event()
        self.dispatching = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True, name="control-pipe")
        self._handle = None

    def start(self):
        if os.name == "nt":
            self.thread.start()

    def stop(self):
        self.stop_event.set()
        deadline = time.monotonic() + 2
        while os.name == "nt" and self.thread.is_alive() and time.monotonic() < deadline:
            handle = self._handle
            if handle: kernel32.CancelIoEx(handle, None)
            # Cancellation can race with the next synchronous ConnectNamedPipe.
            # An empty connection wakes that accept without dispatching any action.
            wake = kernel32.CreateFileW(self.name, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
            if wake != INVALID_HANDLE_VALUE: kernel32.CloseHandle(wake)
            self.thread.join(.02)
        # Keep the core's storage and instance lease alive until an admitted
        # mutation has finished its bounded provider/SQLite work.
        if self.dispatching.is_set(): self.thread.join()

    def _run(self):
        try:
            attrs, descriptor = _security_attributes()
        except ControlError:
            return
        try:
            while not self.stop_event.is_set():
                handle = kernel32.CreateNamedPipeW(
                    self.name, PIPE_ACCESS_DUPLEX, PIPE_REJECT_REMOTE_CLIENTS, 1,
                    65536, 65536, 0, ctypes.byref(attrs))
                if handle == INVALID_HANDLE_VALUE:
                    return
                self._handle = handle
                try:
                    while not self.stop_event.is_set():
                        connected = kernel32.ConnectNamedPipe(handle, None)
                        if not connected and ctypes.get_last_error() != ERROR_PIPE_CONNECTED:
                            break
                        if self.stop_event.is_set():
                            break
                        try:
                            raw = _read_line(handle)
                            request = json.loads(raw.decode("utf-8")) if raw else {}
                        except (ValueError, UnicodeDecodeError, ControlError):
                            request = {}
                        self.dispatching.set()
                        try:
                            result = dispatch(self.service, request)
                        finally:
                            self.dispatching.clear()
                        if not self.stop_event.is_set():
                            try:
                                _write_line(handle, result)
                            except ControlError:
                                pass
                        kernel32.DisconnectNamedPipe(handle)
                finally:
                    self._handle = None
                    kernel32.DisconnectNamedPipe(handle)
                    kernel32.CloseHandle(handle)
        finally:
            kernel32.LocalFree(descriptor)


def request(root, action, args=None, timeout=5.0):
    if os.name != "nt":
        raise ControlError("会话控制只支持 Windows")
    if action not in ALLOWED_ACTIONS:
        raise ControlError("不支持的控制通道动作")
    name = pipe_name(root)
    deadline = time.monotonic() + timeout
    while True:
        handle = kernel32.CreateFileW(name, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
        if handle != INVALID_HANDLE_VALUE:
            break
        error = ctypes.get_last_error()
        if error == ERROR_FILE_NOT_FOUND:
            raise ControlError("没有正在运行的 SpeakMore 实例（控制管道不存在）")
        if error != ERROR_PIPE_BUSY or time.monotonic() >= deadline:
            raise ControlError(f"无法连接控制管道（错误码 {error}）")
        kernel32.WaitNamedPipeW(name, max(1, int((deadline - time.monotonic()) * 1000)))
    timer = threading.Timer(timeout, lambda: kernel32.CancelIoEx(handle, None))
    timer.start()
    try:
        payload = {"protocol": PROTOCOL, "id": "cli", "action": action, "args": args or {}}
        _write_line(handle, payload)
        raw = _read_line(handle)
        if not raw:
            raise ControlError("控制通道未返回响应")
        result = json.loads(raw.decode("utf-8"))
        if not isinstance(result, dict) or result.get("protocol") != PROTOCOL or result.get("id") != "cli" or not isinstance(result.get("ok"), bool):
            raise ControlError("核心未返回可信的控制响应；操作结果未知")
        return result
    except ControlError as exc:
        if exc.winerror == ERROR_OPERATION_ABORTED:
            raise ControlError("控制通道响应超时") from exc
        raise
    finally:
        timer.cancel()
        kernel32.CloseHandle(handle)
