"""Offline delivery guards: no real clipboard, focus, keys or cloud."""
import ctypes
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from validation.test_product import FakeDriver
from vdict import native
from validation import test_product as product


class CompatDriver(FakeDriver):
    def __init__(self):
        super().__init__()
        self.snapshot_error = native.ClipboardSnapshotError('opaque format')
        self.typed = []

    def type_text(self, text, valid):
        self.typed.append(text)


class ClipboardCompatibilityTests(unittest.TestCase):
    def test_commit_sequence_after_close_is_used_for_restore(self):
        driver = FakeDriver()
        driver.close = lambda: setattr(driver, 'seq', driver.seq+3) or driver.seq
        manager = native.ClipboardManager(driver)
        self.assertEqual(manager.deliver('中文', lambda: True, 60000), 'paste_issued')
        self.assertEqual(manager.pending[0], driver.seq)
        manager.close()
        self.assertEqual(driver.writes[-1], [(1, 'mem', 'backup')])

    def test_new_user_content_after_commit_is_preserved(self):
        driver = FakeDriver()
        driver.close = lambda: setattr(driver, 'seq', driver.seq+3) or driver.seq
        manager = native.ClipboardManager(driver)
        manager.deliver('中文', lambda: True, 60000)
        driver.seq += 1
        manager.close()
        self.assertEqual(len(driver.writes), 1)

    def test_core_marks_unicode_delivery_success_and_records_input_time(self):
        # Reuse the isolated Core harness; its providers/mic/history are fakes.
        harness = product.CoreTests()
        harness.setUp()
        try:
            core, delivery = harness.make_core(harness.temp.name)
            delivery.__class__ = type('UnicodeDelivery', (product.Delivery,), {
                '__call__': lambda self, expected, text, valid: 'typed_unicode'})
            harness.start(core)
            core.hotkey('stop', time.perf_counter())
            self.assertTrue(product.wait_for(lambda: core.active is None))
            complete = next(e for e in harness.events if e['type'] == 'complete')
            self.assertEqual(complete['state'], 'delivered')
            self.assertIsNone(complete['timings']['release_to_paste_ms'])
            self.assertGreaterEqual(complete['timings']['release_to_input_ms'], complete['timings']['release_to_asr_ms'])
        finally: harness.doCleanups()

    def test_opaque_format_inputs_without_overwrite(self):
        driver = CompatDriver()
        manager = native.ClipboardManager(driver)
        self.assertEqual(manager.deliver('中文', lambda: True), 'typed_unicode')
        self.assertEqual(driver.typed, ['中文'])
        self.assertEqual(driver.writes, [])
        self.assertEqual(driver.pastes, 0)
        self.assertEqual(driver.seq, 0)
        self.assertEqual(len(driver.closes), 1)
        self.assertIsNone(manager.pending)
        self.assertIn((13, 'mem', 'prepared'), driver.freed)

    def test_target_change_aborts_before_unicode_input(self):
        driver = CompatDriver()
        with self.assertRaises(OSError): native.ClipboardManager(driver).deliver('中文', lambda: False)
        self.assertEqual(driver.typed, [])
        self.assertEqual(driver.writes, [])

    def test_snapshot_failure_does_not_mask_close_failure(self):
        driver = CompatDriver()
        driver.close = lambda: (_ for _ in ()).throw(OSError('close failed'))
        with self.assertRaisesRegex(OSError, 'close failed'):
            native.ClipboardManager(driver).deliver('中文', lambda: True)
        self.assertEqual(driver.typed, [])

    def test_unicode_failure_is_not_retried_as_paste(self):
        driver = CompatDriver()
        driver.type_text = lambda *args: (_ for _ in ()).throw(OSError('partial'))
        with self.assertRaisesRegex(OSError, 'partial'):
            native.ClipboardManager(driver).deliver('中文', lambda: True)
        self.assertEqual(driver.writes, [])
        self.assertEqual(driver.pastes, 0)

    def test_unicode_events_include_surrogate_pairs_and_tag(self):
        events = native.unicode_inputs('中😀')
        self.assertEqual([e.union.ki.wScan for e in events[::2]], [0x4e2d, 0xd83d, 0xde00])
        self.assertTrue(all(e.union.ki.wVk == 0 and e.union.ki.dwExtraInfo == native.INJECT_TAG for e in events))
        self.assertEqual([e.union.ki.dwFlags for e in events], [4, 6]*3)

    def send(self, text, valid=lambda: True, modifier=lambda: False, accepted=None):
        batches = []
        def send(count, events, size):
            batch = ctypes.cast(events, ctypes.POINTER(native.INPUT))
            batches.append([(batch[i].union.ki.wScan, batch[i].union.ki.dwFlags) for i in range(count)])
            return count if accepted is None else accepted(len(batches), count)
        driver = object.__new__(native.WinClipboard)
        driver.modifiers = modifier
        with patch.object(native, 'user32', SimpleNamespace(SendInput=send)):
            driver.type_text(text, valid)
        return batches

    def test_crlf_across_batch_boundary_is_one_literal_lf(self):
        batches = self.send('a'*15+'\r\n中')
        units = [unit for batch in batches for unit, flags in batch if flags == 4]
        self.assertEqual(units, [97]*15+[10, 0x4e2d])

    def test_target_lost_between_batches_stops(self):
        checks = iter([True, False])
        with self.assertRaises(OSError): self.send('中'*33, valid=lambda: next(checks))

    def test_modifier_pressed_during_input_stops(self):
        checks = iter([False, True])
        with self.assertRaises(OSError): self.send('中'*33, modifier=lambda: next(checks))

    def test_partial_os_input_does_not_replay_text(self):
        counts = []
        def accepted(call, count):
            counts.append(count)
            return 1
        with self.assertRaisesRegex(OSError, '未完整发送'): self.send('中'*33, accepted=accepted)
        self.assertEqual(counts, [32, 1])  # one failed batch, then key-up cleanup only

    def test_blocked_os_input_stops_after_one_attempt(self):
        counts = []
        def accepted(call, count):
            counts.append(count)
            return 0
        with self.assertRaises(OSError): self.send('中'*33, accepted=accepted)
        self.assertEqual(counts, [32])
