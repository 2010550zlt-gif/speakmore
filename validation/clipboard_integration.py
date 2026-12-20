"""Controlled real Windows receiver; preserve all original clipboard formats."""
import ctypes
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from vdict import native

ROOT = Path(__file__).resolve().parents[1]


def fingerprint(driver):
    """Only used on our own memory-format fixture; never serialize user data."""
    result = []
    fmt = 0
    while True:
        native.kernel32.SetLastError(0)
        fmt = native.user32.EnumClipboardFormats(fmt)
        if not fmt:
            if native.kernel32.GetLastError(): raise OSError('format enumeration failed')
            return sorted(result)
        handle = native.user32.GetClipboardData(fmt)
        if not handle:
            result.append((fmt, None))
            continue
        size = native.kernel32.GlobalSize(handle)
        ptr = native.kernel32.GlobalLock(handle)
        if not ptr: raise OSError('fixture lock failed')
        try: digest = hashlib.sha256(ctypes.string_at(ptr, size)).hexdigest()
        finally: native.kernel32.GlobalUnlock(handle)
        result.append((fmt, digest))


def allocated(fmt, raw):
    handle = native.kernel32.GlobalAlloc(2, len(raw))
    ptr = native.kernel32.GlobalLock(handle)
    if not ptr: raise MemoryError('fixture allocation failed')
    try: ctypes.memmove(ptr, raw, len(raw))
    finally: native.kernel32.GlobalUnlock(handle)
    return (fmt, 'mem', handle)


class Receiver:
    def __init__(self):
        import tkinter as tk
        self.root = tk.Tk()
        self.root.title('SpeakMore clipboard compatibility — controlled test')
        self.root.attributes('-topmost', True)
        self.box = tk.Text(self.root, width=76, height=5)
        self.box.pack()
        self.root.update()

    def focus(self):
        self.box.delete('1.0', 'end')
        self.root.lift()
        self.box.focus_force()
        self.root.update()
        hwnd = int(self.root.frame(), 0)
        widget = self.box.winfo_id()
        until = time.perf_counter()+2
        while time.perf_counter() < until:
            foreground = native.user32.GetForegroundWindow()
            thread = native.user32.GetWindowThreadProcessId(foreground, None)
            current = native.kernel32.GetCurrentThreadId()
            attached = thread != current and native.user32.AttachThreadInput(current, thread, True)
            try:
                native.user32.SetForegroundWindow(hwnd)
                native.user32.SetFocus(widget)
            finally:
                if attached: native.user32.AttachThreadInput(current, thread, False)
            self.root.update()
            observed = native.target()
            if observed.window == hwnd and observed.control == widget and self.root.focus_get() == self.box:
                return observed
            time.sleep(.01)
        raise RuntimeError('receiver focus not verified')

    def read(self, expected):
        until = time.perf_counter()+2
        while time.perf_counter() < until:
            self.root.update()
            if self.box.get('1.0', 'end-1c') == expected: return True
            time.sleep(.005)
        return False


def run(folder=None):
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder = folder or ROOT/'validation/runs'/f'{stamp}-clipboard-compat'
    folder.mkdir(parents=True, exist_ok=False)
    report = {'kind': 'controlled-windows-clipboard-input', 'four_layer_gate': False,
              'cloud_calls': 0, 'microphone': False, 'user_history': False, 'cases': [],
              'status': 'FAIL', 'exit_code': 1, 'original_restored': False}
    report['sources'] = {p: hashlib.sha256((ROOT/p).read_bytes()).hexdigest()
                         for p in ('vdict/native.py', 'vdict/core.py', 'validation/clipboard_integration.py')}
    driver = native.WinClipboard()
    manager = native.ClipboardManager(driver)
    saved = None
    fixture_sequence = None
    receiver = None
    try:
        driver.open()
        try:
            saved = driver.snapshot()  # if incomplete, never seed or clear user content
            fixture_sequence = driver.sequence()
        finally: driver.close()
        receiver = Receiver()
        native.user32.RegisterClipboardFormatW.argtypes = [ctypes.c_wchar_p]
        native.user32.RegisterClipboardFormatW.restype = ctypes.c_uint
        html = native.user32.RegisterClipboardFormatW('HTML Format')
        binary = native.user32.RegisterClipboardFormatW('SpeakMore.Test.Binary')
        delayed = native.user32.RegisterClipboardFormatW('SpeakMore.Test.Delayed')
        for opaque in (False, True):
            expected_target = receiver.focus()
            driver.open()
            try:
                if driver.sequence() != fixture_sequence: raise RuntimeError('clipboard changed externally; seed aborted')
                items = driver.prepare('SpeakMore clipboard sentinel')
                items += [allocated(html, b'<b>SpeakMore fixture</b>\0'), allocated(binary, b'\x00\x01\xffSpeakMore\x00')]
                try: driver.write(items)
                finally: driver.free(items)
                if opaque:
                    native.kernel32.SetLastError(0)
                    native.user32.SetClipboardData(delayed, None)
                    if native.kernel32.GetLastError() or not native.user32.IsClipboardFormatAvailable(delayed):
                        raise RuntimeError('delayed format fixture not registered')
            finally: driver.close()
            driver.open()
            try:
                before = fingerprint(driver)
                fixture_sequence = driver.sequence()
            finally: driver.close()
            text = '中文兼容输入 ABC123，测试。\n第二行。'
            text += '😀'
            events = []
            manager.report = lambda *args: events.append([*args, {'sequence': driver.sequence()}])
            status = manager.deliver(text, lambda: native.target() == expected_target, delay_ms=2500)
            pending_sequence = manager.pending[0] if manager.pending else None
            sent_sequence = driver.sequence()
            received = receiver.read(text)
            # Finish the ordinary paste restore immediately after receiver readback.
            manager.restore()
            if manager.timer: manager.timer.cancel()
            driver.open()
            try:
                after = fingerprint(driver)
                sequence = driver.sequence()
            finally: driver.close()
            same_sequence = sequence == fixture_sequence
            before_sequence = fixture_sequence
            fixture_sequence = sequence
            row = {'opaque_format': opaque, 'delivery_status': status, 'receiver_exact': received,
                   'all_fixture_formats_preserved': before == after,
                   'clipboard_unchanged': same_sequence if opaque else None,
                   'normal_path_restored_formats': before == after if not opaque else None,
                   'unicode_fallback_reported': any(e[0] == 'unicode_fallback' for e in events)}
            row['fixture_before'] = before
            row['fixture_after'] = after
            row['events'] = events
            row['sequences'] = {'before': before_sequence, 'pending': pending_sequence, 'sent': sent_sequence, 'after': sequence}
            row['pass'] = received and before == after and status == ('typed_unicode' if opaque else 'paste_issued') and (not opaque or same_sequence)
            report['cases'].append(row)
        if all(row['pass'] for row in report['cases']): report.update(status='PASS', exit_code=0)
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        if manager.timer: manager.timer.cancel()
        manager.restore()
        if saved is not None:
            try:
                driver.open()
                try:
                    if driver.sequence() == fixture_sequence:
                        driver.write(saved)
                        report['original_restored'] = True
                    else:
                        report['restore_skipped_for_new_user_content'] = True
                finally: driver.close()
            except Exception as exc:
                report['restore_error'] = str(exc)
                report.update(status='FAIL', exit_code=1)
            finally: driver.free(saved)
        if receiver: receiver.root.destroy()
        driver.dispose()
    (folder/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return {**report, 'report': str(folder/'report.json')}
