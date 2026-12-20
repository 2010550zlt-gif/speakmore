"""Read-only Windows process token diagnostics. Never inject into a terminal."""
import ctypes
import os
from ctypes import wintypes


def process_token(pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    advapi.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    advapi.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    row = {'pid': pid, 'integrity': None, 'elevated': None, 'ui_access': None}
    process = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION only
    token = wintypes.HANDLE()
    try:
        if not process or not advapi.OpenProcessToken(process, 8, ctypes.byref(token)):
            raise ctypes.WinError(ctypes.get_last_error())
        for label, kind in (('elevated', 20), ('ui_access', 26)):
            value, size = wintypes.DWORD(), wintypes.DWORD()
            if not advapi.GetTokenInformation(token, kind, ctypes.byref(value), ctypes.sizeof(value), ctypes.byref(size)):
                raise ctypes.WinError(ctypes.get_last_error())
            row[label] = bool(value.value)
        needed = wintypes.DWORD()
        advapi.GetTokenInformation(token, 25, None, 0, ctypes.byref(needed))
        if not needed.value: raise ctypes.WinError(ctypes.get_last_error())
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(token, 25, buffer, needed, ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        count = advapi.GetSidSubAuthorityCount(sid)[0]
        rid = advapi.GetSidSubAuthority(sid, count-1)[0]
        row['integrity_rid'] = rid
        row['integrity'] = ('system' if rid >= 0x4000 else 'high' if rid >= 0x3000 else
                            'medium' if rid >= 0x2000 else 'low' if rid >= 0x1000 else 'untrusted')
    except OSError as exc:
        row['error'] = str(exc)
        row['winerror'] = exc.winerror
    finally:
        if token: kernel.CloseHandle(token)
        if process: kernel.CloseHandle(process)
    return row


def check(pids):
    if os.name != 'nt': raise ValueError('hotkey check 只支持 Windows')
    if any(pid <= 0 for pid in pids): raise ValueError('--pid 必须为正整数')
    return {'read_only': True, 'injected_keys': False, 'hotkey_registration_checked': False,
            'current': process_token(os.getpid()),
            'processes': [process_token(pid) for pid in dict.fromkeys(pids)]}
