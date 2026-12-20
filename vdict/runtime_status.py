"""Non-sensitive runtime receipt, bound to the OS process creation identity."""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from pathlib import Path

from . import __version__
from .text_repair import MODEL, PROMPT_VERSION, PROMPT_SHA256
from .gating import VERSION as GUARD_VERSION
from .providers import stream_sample_rate

RECEIPT_CONFIG_KEYS = (
    'engine', 'stream_model', 'mode', 'polish_model', 'polish_timeout',
    'local_cloud_fallback', 'local_refine', 'history_enabled', 'history_days', 'numeric_guard',
    'mic_warm', 'mic_preroll_ms', 'mic_tail_ms', 'hud_hide_delay_ms', 'autostart',
    'blocksize_ms', 'local_interim_interval', 'hotkey', 'trigger', 'hotkey_hold_ms',
)


def recent_receipt(runtime):
    # The core normally refreshes this every five seconds.
    updated = runtime.get('updated_at')
    return type(updated) in (int, float) and 0 <= time.time() - updated < 20


def process_birth(pid):
    if os.name != 'nt': return None
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle: return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)): return None
        return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
    finally:
        kernel.CloseHandle(handle)


def write_receipt(root, cfg, *, active=None, hotkey_ready=False, clipboard_owner=None, hotkey_diagnostics=None, history_status=None, health=None):
    receipt = {'pid': os.getpid(), 'process_birth': process_birth(os.getpid()),
               'executable': sys.executable, 'version': __version__, 'updated_at': time.time(),
               'active_session': active, 'hotkey_ready': hotkey_ready,
               'chain_trace_version': 'trace-panel-v4', 'guard_version': GUARD_VERSION,
               'config': {k: cfg[k] for k in RECEIPT_CONFIG_KEYS}}
    receipt.update(polish_switch_version='mode-toggle-v1', remote_polish_enabled=cfg['mode'] == 'organize')
    receipt.update(clipboard_owner_version='owner-pump-v1', clipboard_owner_window=clipboard_owner)
    receipt['local_stream_version'] = 'empty-recovery-v1'
    receipt['cloud_stream_version'] = 'message-intermediate-v1'
    receipt['stream_sample_rate'] = stream_sample_rate(cfg['stream_model'])
    receipt['hotkey_version'] = 'space-hold-v2'
    receipt['hotkey_diagnostics'] = hotkey_diagnostics
    receipt['health'] = health
    receipt['history_status'] = history_status
    if cfg['mode'] == 'organize' and cfg['polish_model'] == MODEL:
        receipt.update(prompt_version=PROMPT_VERSION, prompt_sha256=PROMPT_SHA256)
    path = Path(root) / 'runtime-status.json'
    temp = path.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.tmp')
    temp.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


def verified_receipt(root, family):
    try:
        receipt = json.loads((Path(root) / 'runtime-status.json').read_text(encoding='utf-8'))
        core = next((r for r in family if r['ProcessId'] == receipt['pid'] and
                     r['Name'].lower() == 'voicedict-core.exe'), None)
        if core is None or not receipt.get('process_birth'): return None
        if receipt['process_birth'] != process_birth(core['ProcessId']): return None
        return receipt
    except (OSError, ValueError, KeyError, TypeError):
        return None
