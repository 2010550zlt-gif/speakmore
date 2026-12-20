"""Owner-window lifecycle and latency regression; all Windows calls are mocked."""
import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import sm
from vdict import native
from vdict.trace import view
from validation.test_product import FakeDriver


class ClipboardOwnerTests(unittest.TestCase):
    def owner_api(self, create=101):
        calls, messages, dispatched = [], queue.Queue(), threading.Event()
        def create_window(*args):
            calls.append(('create', threading.get_ident()))
            return create
        def destroy(hwnd): calls.append(('destroy', threading.get_ident()))
        def get_message(*args): return messages.get(timeout=2)
        def translate(*args): calls.append(('translate', threading.get_ident()))
        def dispatch(*args):
            calls.append(('dispatch', threading.get_ident())); dispatched.set()
        def post(*args): messages.put(0); return True
        api = SimpleNamespace(CreateWindowExW=create_window, DestroyWindow=destroy, GetMessageW=get_message,
                              TranslateMessage=translate, DispatchMessageW=dispatch, PostThreadMessageW=post)
        return api, calls, messages, dispatched

    def test_window_pumps_and_is_destroyed_on_its_own_thread(self):
        api, calls, messages, dispatched = self.owner_api()
        with patch.object(native, 'user32', api), patch.object(native, 'kernel32', SimpleNamespace(GetCurrentThreadId=threading.get_ident)):
            owner = native.ClipboardOwnerWindow()
            try:
                messages.put(1)
                self.assertTrue(dispatched.wait(1))
                self.assertNotEqual(owner.thread_id, threading.get_ident())
            finally: owner.close()
        self.assertFalse(owner.thread.is_alive())
        self.assertIsNone(owner.hwnd)
        self.assertEqual([name for name, _ in calls], ['create', 'translate', 'dispatch', 'destroy'])
        self.assertEqual({tid for _, tid in calls}, {owner.thread_id})

    def test_window_creation_failure_propagates_without_clipboard_operations(self):
        api, calls, _, _ = self.owner_api(create=0)
        with patch.object(native, 'user32', api), patch.object(native, 'kernel32', SimpleNamespace(GetCurrentThreadId=threading.get_ident)):
            with self.assertRaisesRegex(OSError, '事务窗口'): native.ClipboardOwnerWindow()
        self.assertEqual([name for name, _ in calls], ['create'])

    def test_message_loop_error_destroys_window(self):
        api, calls, messages, _ = self.owner_api()
        with patch.object(native, 'user32', api), patch.object(native, 'kernel32', SimpleNamespace(GetCurrentThreadId=threading.get_ident)):
            owner = native.ClipboardOwnerWindow()
            messages.put(-1); owner.thread.join(1); owner.close()
        self.assertIn('消息循环失败', owner.error)
        self.assertIsNone(owner.hwnd)
        self.assertEqual(calls[-1][0], 'destroy')

    def test_driver_disposal_joins_owner_instead_of_cross_thread_destroy(self):
        owner = SimpleNamespace(hwnd=101, close=lambda: closed.append(True))
        closed = []
        with patch.object(native, 'ClipboardOwnerWindow', return_value=owner):
            driver = native.WinClipboard(); driver.dispose()
        self.assertEqual(closed, [True]); self.assertIsNone(driver.hwnd)

    def test_write_keeps_handle_transfer_and_records_empty_set_separately(self):
        calls = []
        api = SimpleNamespace(EmptyClipboard=lambda: calls.append('empty') or 1,
                              SetClipboardData=lambda fmt, h: calls.append((fmt, h)) or h)
        driver = object.__new__(native.WinClipboard)
        items = [(13, 'mem', 7), (1, 'mem', 8)]
        with patch.object(native, 'user32', api): driver.write(items)
        self.assertEqual(items, [])
        self.assertEqual(calls, ['empty', (13, 7), (1, 8)])
        self.assertEqual([name for name, _ in driver.write_phases], ['empty', 'set'])

    def test_write_detail_does_not_double_count_delivery_phases(self):
        driver = FakeDriver(); driver.write_phases = [['empty', .3], ['set', .1]]
        reports = []
        manager = native.ClipboardManager(driver, lambda *args: reports.append(args))
        try:
            self.assertEqual(manager.deliver('中文', lambda: True, 60000), 'paste_issued')
            detail = next(value for name, value in reports if name == 'clipboard_write_detail')
            phases = next(value for name, value in reports if name == 'delivery_phases')
            self.assertEqual(detail, [['empty', .3], ['set', .1]])
            self.assertNotIn('empty', [name for name, _ in phases])
        finally: manager.close()

    def test_cli_owner_check_records_only_diagnostic_without_confirmation(self):
        report = {'status': 'PASS', 'exit_code': 0, 'clipboard_written': False, 'injected_keys': False}
        with tempfile.TemporaryDirectory() as tmp, patch('validation.clipboard_owner.check', return_value=report), patch.object(sm, 'emit'):
            out = Path(tmp)/'diagnostic'
            self.assertEqual(sm.main(['clipboard', 'owner-check', '--json', '--run-dir', str(out)]), 0)
            self.assertEqual(json.loads((out/'report.json').read_text(encoding='utf-8')), report)

    def test_trace_retains_new_timing_but_never_fills_old_records(self):
        self.assertNotIn('write_phases', view({'id': 'old'})['delivery'])
        row = view({'id': 'new', 'delivery': {'write_phases': [['empty', 1], ['set', .2]]}})
        self.assertEqual(row['delivery']['write_phases'], [['empty', 1], ['set', .2]])
