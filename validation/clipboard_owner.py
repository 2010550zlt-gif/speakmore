"""Clipboard owner message-loop probe. No clipboard reads/writes or input."""
import ctypes
import os
import time
from ctypes import wintypes


def probe(hwnd):
    from vdict.native import user32, kernel32
    row = {'hwnd': int(hwnd or 0), 'pid': None, 'thread_id': None,
           'responsive': None, 'elapsed_ms': None, 'windows_error': None}
    if not hwnd: return row
    pid = wintypes.DWORD()
    row['thread_id'] = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    row['pid'] = pid.value
    user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
        wintypes.LPARAM, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
    result = ctypes.c_size_t()
    kernel32.SetLastError(0)
    started = time.perf_counter()
    # WM_NULL has no application action; do not send clipboard notification messages.
    sent = user32.SendMessageTimeoutW(hwnd, 0, 0, 0, 0x2 | 0x20, 200, ctypes.byref(result))
    row.update(responsive=bool(sent), elapsed_ms=round((time.perf_counter()-started)*1000, 2),
               windows_error=kernel32.GetLastError() if not sent else 0)
    return row


def check():
    if os.name != 'nt': raise ValueError('剪贴板窗口诊断只支持 Windows')
    from vdict.native import WinClipboard, user32
    sequence = user32.GetClipboardSequenceNumber()
    current = probe(user32.GetClipboardOwner())
    user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowExW.restype = wintypes.HWND
    existing = []
    previous = None
    for _ in range(16):
        hwnd = user32.FindWindowExW(-3, previous, 'STATIC', 'Voicedict Clipboard')
        if not hwnd: break
        existing.append(probe(hwnd))
        previous = hwnd
    driver = WinClipboard()
    try:
        own = probe(driver.hwnd)
        after = user32.GetClipboardSequenceNumber()
    finally: driver.dispose()
    return {'kind': 'clipboard-owner-message-loop', 'read_only': True,
            'clipboard_opened': False, 'clipboard_written': False, 'injected_keys': False,
            'current_owner': current, 'existing_product_windows': existing, 'new_owner_window': own,
            'sequence_before': sequence, 'sequence_after': after,
            'sequence_unchanged': sequence == after,
            'status': 'PASS' if own['responsive'] and sequence == after else 'FAIL',
            'note': '旧所有者响应失败也可能是权限/窗口消失；用windows_error区分，不据失败推断唯一原因。',
            'exit_code': 0 if own['responsive'] and sequence == after else 1}
