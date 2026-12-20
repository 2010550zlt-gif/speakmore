"""Remote text correction toggle: no cloud, microphone or real clipboard."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import sm
from vdict.config import Config, validate
from vdict.service import Service
from vdict.storage import History
from vdict.runtime_status import write_receipt
from validation import test_product as fixtures
from validation import test_cli as cli


class PolishSwitchTests(unittest.TestCase):
    def test_cli_on_off_changes_only_mode_and_preserves_user_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); db = root/'history.sqlite3'
            cli.make_db(db, sessions=2, calls=1)
            cfg = validate({'polish_model': 'qwen3.7-flash-2026-07-15', 'local_cloud_fallback': False})
            path = root/'config.json'; path.write_text(json.dumps(cfg), encoding='utf-8')
            before = cli.digest(db)
            for action, mode in [('on', 'organize'), ('off', 'quick')]:
                proc = cli.run_sm(['polish', action, '--json'], root)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                result = json.loads(proc.stdout)
                current = json.loads(path.read_text(encoding='utf-8'))
                self.assertEqual(current, {**cfg, 'mode': mode})
                self.assertEqual(result['remote_polish_enabled'], action == 'on')
                self.assertFalse(result['runtime_applied'])
                self.assertTrue(result['restart_required'])
                self.assertEqual(cli.digest(db), before)

    def test_cli_status_is_read_only_and_marks_unverified_runtime_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = cli.run_sm(['polish', 'status', '--json'], root)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads(proc.stdout)
            self.assertFalse(result['remote_polish_enabled'])
            self.assertIsNone(result['runtime_remote_polish_enabled'])
            self.assertFalse(result['runtime_verified'])
            self.assertEqual(list(root.iterdir()), [])

    def harness(self):
        h = fixtures.CoreTests(methodName='runTest'); h.setUp(); self.addCleanup(h.doCleanups)
        return h

    def test_off_never_calls_text_model_and_logs_skipped(self):
        h = self.harness()
        class Provider(fixtures.FakeProviders):
            async def organize(self, *args): raise AssertionError('remote request while off')
        core, delivery = h.make_core(h.temp.name, providers=Provider('预算128.5元，不是1285。'))
        core.cfg = validate({'engine': 'local', 'mode': 'quick', 'local_cloud_fallback': False, 'min_seconds': .05, 'history_enabled': False})
        core.key = lambda: False
        h.start(core); session = core.active; core.hotkey('stop', time.perf_counter())
        self.assertTrue(fixtures.wait_for(lambda: core.active is None))
        row = core.history.get(session.id)
        self.assertEqual(delivery.calls[0][1], row['raw'])
        self.assertEqual(row['text_processing']['outcome'], 'skipped')
        self.assertEqual(row['text_processing']['reason'], 'remote_polish_disabled')
        self.assertFalse(row['text_processing']['remote_polish_enabled'])
        self.assertNotIn('request_payload', row['text_processing'])

    def test_switch_affects_next_session_and_preserves_active_snapshot(self):
        h = self.harness()
        class Provider(fixtures.FakeProviders):
            remote_calls = 0
            async def organize(self, session, raw):
                self.remote_calls += 1
                return raw+'，校对。'
        provider = Provider('保存日志')
        core, delivery = h.make_core(h.temp.name, providers=provider)
        core.cfg = validate({'engine': 'local', 'mode': 'quick', 'min_seconds': .05, 'history_enabled': False})
        h.start(core); first = core.active
        core.cfg = {**core.cfg, 'mode': 'organize'}
        core.hotkey('stop', time.perf_counter())
        self.assertTrue(fixtures.wait_for(lambda: core.active is None))
        self.assertEqual(first.cfg['mode'], 'quick'); self.assertEqual(provider.remote_calls, 0)
        h.start(core); second = core.active; core.hotkey('stop', time.perf_counter())
        self.assertTrue(fixtures.wait_for(lambda: core.active is None))
        self.assertEqual(provider.remote_calls, 1)
        self.assertTrue(core.history.get(second.id)['text_processing']['remote_polish_enabled'])
        self.assertNotEqual(delivery.calls[0][1], delivery.calls[1][1])

    def test_panel_config_set_updates_shared_mode_without_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); history = History(root, enabled=False)
            try:
                svc = object.__new__(Service)
                svc.config = Config(root); svc.core = SimpleNamespace(cfg=svc.config.values)
                svc.history, svc.focus, svc.hotkey = history, None, None
                with patch.object(svc, '_receipt'):
                    for mode in ['organize', 'quick']:
                        result = svc.request({'action': 'config.set', 'args': {'mode': mode}})
                        self.assertTrue(result['ok'], result)
                        self.assertEqual(svc.core.cfg['mode'], mode)
                        self.assertEqual(json.loads((root/'config.json').read_text(encoding='utf-8'))['mode'], mode)
            finally: history.close()

    def test_cli_refuses_active_instance_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sm, 'DATA_ROOT', Path(tmp)):
            args = SimpleNamespace(action='off', app='fake-app', elevated=False, json=True)
            observed = {'runtime_config_verified': True, 'runtime': {'active_session': 'busy', 'config': {'mode': 'organize'}}}
            with patch('vdict.operations.app_command', return_value=observed), patch.object(sm, 'save_config_patch') as save:
                with self.assertRaisesRegex(ValueError, '正在听写'): sm.cmd_polish(args)
                save.assert_not_called()

    def test_runtime_receipt_exposes_real_switch_state(self):
        with tempfile.TemporaryDirectory() as tmp, patch('vdict.runtime_status.process_birth', return_value='offline-birth'):
            for mode, enabled in [('quick', False), ('organize', True)]:
                write_receipt(Path(tmp), validate({'mode': mode}))
                receipt = json.loads((Path(tmp)/'runtime-status.json').read_text(encoding='utf-8'))
                self.assertEqual(receipt['remote_polish_enabled'], enabled)
                self.assertEqual(receipt['polish_switch_version'], 'mode-toggle-v1')
