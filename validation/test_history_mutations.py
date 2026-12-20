"""Offline history mutation regression tests; all data and pipe instances are isolated."""
import asyncio
import contextlib
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import sm
from vdict.config import validate
from vdict.control import ControlError, ControlServer, dispatch
from vdict.history_ops import HistoryMutationError, mutate
from vdict.native import SingleInstance
from vdict.providers import Providers
from vdict.service import Service
from vdict.storage import History


class HistoryMutationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='speakmore-mutations-')
        self.root = Path(self.tmp.name)
        self.cfg = validate({'history_days': 30, 'protected_terms': ['keep']})
        self.history = History(self.root, purge_on_open=False)
        self.sid, self.other = 'a' * 32, 'b' * 32
        for sid, age in ((self.sid, 0), (self.other, 40)):
            self.history.put({'id': sid, 'created': time.time() - age * 86400,
                              'raw': 'keep original', 'text': 'original', 'state': 'delivered'})
            self.history.call({'id': sid, 'session_id': sid, 'model': 'fixture'})
            self.history.db.execute('UPDATE calls SET created=? WHERE session_id=?', (time.time() - age * 86400, sid))
            self.history.db.commit()
        audio = self.root / 'recovery-audio'
        audio.mkdir()
        for sid in (self.sid, self.other):
            path = audio / (sid + '.wav'); path.write_bytes(b'fixture-audio')
            os.utime(path, (time.time() - 10 * 86400,) * 2)
        self.events = []
        self.keys = Mock(); self.keys.available.return_value = True

    def tearDown(self):
        self.history.close()
        self.tmp.cleanup()

    def options(self, *, all=False):
        return {'confirmed': True, 'all': all, 'session_id': None if all else self.sid}

    def delete(self, **kwargs):
        return mutate(self.history, self.cfg, self.keys, 'history.delete',
                      self.options(all=kwargs.pop('all', False)), emit=self.events.append, **kwargs)

    def organize(self, candidate='keep revised', during=None):
        async def fake(providers, session, raw):
            if during: during()
            providers.call({'id': 'organize-call', 'session_id': session.id,
                            'model': 'fixture', 'kind': 'organize', 'status': 'complete'})
            return candidate
        with patch.object(Providers, 'organize', fake):
            return mutate(self.history, self.cfg, self.keys, 'history.organize',
                          self.options(), emit=self.events.append)

    def cli(self, argv, **kwargs):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sm, 'DATA_ROOT', self.root), patch.object(sm, 'DB', self.root / 'history.sqlite3'), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = sm.main(['history', *argv, '--json', *kwargs.get('extra', [])])
        return code, json.loads(stdout.getvalue()) if stdout.getvalue() else None, stderr.getvalue()

    def service(self):
        service = Service.__new__(Service)
        service.history, service.keys = self.history, self.keys
        service.core = SimpleNamespace(cfg=self.cfg, active=None)
        service.emit = self.events.append
        return service

    def test_delete_only_target_preserves_expired_other_and_backs_up_audio(self):
        result = self.delete()
        self.assertEqual((result['deleted_sessions'], result['deleted_calls'], result['deleted_audio']), (1, 1, 1))
        self.assertIsNotNone(self.history.get(self.other))
        self.assertTrue(self.history.recovery_audio_path(self.other).exists())
        backup = Path(result['backup'])
        con = sqlite3.connect(backup / 'history.sqlite3')
        try: self.assertEqual(con.execute('SELECT COUNT(*) FROM sessions').fetchone()[0], 2)
        finally: con.close()
        self.assertEqual((backup / 'recovery-audio' / (self.sid + '.wav')).read_bytes(), b'fixture-audio')
        self.assertFalse((backup / 'recovery-audio' / (self.other + '.wav')).exists())
        self.assertEqual(self.events, [{'type': 'history-changed', 'action': 'delete'}])

    def test_open_without_purge_preserves_expired_sessions_calls_and_audio(self):
        self.history.close()
        self.history = History(self.root, purge_on_open=False)
        self.assertIsNotNone(self.history.get(self.other))
        self.assertEqual(self.history.usage()['calls'], 2)
        self.assertTrue(self.history.recovery_audio_path(self.other).exists())

    def test_default_open_still_applies_retention(self):
        self.history.close()
        self.history = History(self.root)
        self.assertIsNone(self.history.get(self.other))
        self.assertEqual(self.history.usage()['calls'], 1)
        self.assertFalse(self.history.recovery_audio_path(self.other).exists())

    def test_organize_preserves_unrelated_expired_rows_audio_and_updates_cache(self):
        result = self.organize()
        self.assertTrue(result['persisted'])
        self.assertEqual(self.history.get(self.sid)['text'], 'keep revised')
        self.assertIsNotNone(self.history.get(self.other))
        self.assertTrue(self.history.recovery_audio_path(self.other).exists())

    def test_gate_block_keeps_text_and_records_usage_without_retention_cleanup(self):
        with self.assertRaisesRegex(ValueError, '保护规则'): self.organize('revised')
        self.assertEqual(self.history.get(self.sid)['text'], 'original')
        self.assertIsNotNone(self.history.get(self.other))
        self.assertTrue(self.history.recovery_audio_path(self.other).exists())
        self.assertEqual(self.history.usage()['calls'], 3)

    def test_cloud_failure_keeps_rows_and_notifies_usage_refresh(self):
        async def fail(*args): raise RuntimeError('offline fixture failure')
        with patch.object(Providers, 'organize', fail), self.assertRaises(RuntimeError): self.organize_without_patch()
        self.assertIsNotNone(self.history.get(self.other))
        self.assertEqual(self.history.get(self.sid)['text'], 'original')
        self.assertEqual(self.events[-1]['type'], 'history-changed')

    def organize_without_patch(self):
        return mutate(self.history, self.cfg, self.keys, 'history.organize', self.options(), emit=self.events.append)

    def test_backup_failure_prevents_database_and_audio_deletion(self):
        with patch.object(self.history, 'backup_for_delete', side_effect=OSError('backup full')), self.assertRaises(OSError):
            self.delete()
        self.assertIsNotNone(self.history.get(self.sid))
        self.assertTrue(self.history.recovery_audio_path(self.sid).exists())
        self.assertFalse(self.events)

    def test_actual_backup_copy_failure_prevents_deletion(self):
        with patch('vdict.storage.shutil.copy2', side_effect=OSError('backup full')), self.assertRaises(OSError): self.delete()
        self.assertIsNotNone(self.history.get(self.sid))
        self.assertTrue(self.history.recovery_audio_path(self.sid).exists())

    def test_sql_delete_failure_rolls_back_calls_and_cache_and_preserves_audio(self):
        self.history.db.executescript("CREATE TRIGGER deny_delete BEFORE DELETE ON calls BEGIN SELECT RAISE(ABORT,'denied'); END;")
        with self.assertRaises(HistoryMutationError) as cm: self.delete()
        self.assertFalse(cm.exception.result['db_committed'])
        self.assertTrue(Path(cm.exception.result['backup']).is_dir())
        self.assertIsNotNone(self.history.get(self.sid))
        self.assertEqual(self.history.db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0], 2)
        self.assertEqual(self.history.usage()['calls'], 2)
        self.assertTrue(self.history.recovery_audio_path(self.sid).exists())

    def test_audio_partial_failure_reports_database_commit_and_backup(self):
        unlink = Path.unlink
        def fail(path, *args, **kwargs):
            if path == self.history.recovery_audio_path(self.sid): raise PermissionError('locked fixture')
            return unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', fail), self.assertRaises(HistoryMutationError) as cm: self.delete()
        result = cm.exception.result
        self.assertTrue(result['db_committed'])
        self.assertEqual(result['deleted_sessions'], 1)
        self.assertEqual(result['audio_failures'], [str(self.history.recovery_audio_path(self.sid))])
        self.assertIsNone(self.history.get(self.sid))
        self.assertTrue(Path(result['backup']).exists())

    def test_organize_sql_update_failure_keeps_database_and_cache(self):
        self.history.db.executescript("CREATE TRIGGER deny_update BEFORE UPDATE ON sessions BEGIN SELECT RAISE(ABORT,'denied'); END;")
        with self.assertRaises(sqlite3.DatabaseError): self.organize()
        self.assertEqual(self.history.get(self.sid)['text'], 'original')
        self.assertEqual(self.history.usage()['calls'], 3)

    def test_organize_usage_failure_prevents_text_write(self):
        self.history.db.executescript("CREATE TRIGGER deny_call BEFORE INSERT ON calls BEGIN SELECT RAISE(ABORT,'denied'); END;")
        with self.assertRaises(sqlite3.DatabaseError): self.organize()
        self.assertEqual(self.history.get(self.sid)['text'], 'original')
        self.assertEqual(self.history.usage()['calls'], 2)

    def test_commit_failure_keeps_cache_and_rolls_back(self):
        item, revision = self.history.snapshot(self.sid)
        item['text'] = 'new value'
        real = self.history.db
        proxy = Mock(wraps=real); proxy.commit.side_effect = sqlite3.OperationalError('commit failed')
        with patch.object(self.history, 'db', proxy), self.assertRaises(sqlite3.DatabaseError):
            self.history.update_existing(item, revision)
        self.assertEqual(self.history.get(self.sid)['text'], 'original')
        self.assertEqual(json.loads(real.execute('SELECT data FROM sessions WHERE id=?', (self.sid,)).fetchone()[0])['text'], 'original')

    def test_delete_during_organize_cannot_resurrect_cache_or_database(self):
        cached = self.history.get(self.sid)
        with self.assertRaisesRegex(ValueError, '删除或被修改'): self.organize(during=self.delete)
        self.history.put(cached)
        self.assertIsNone(self.history.get(self.sid))
        self.assertFalse(any(row['id'] == self.sid for row in self.history.list()))

    def test_concurrent_change_is_preserved(self):
        def change():
            item, revision = self.history.snapshot(self.sid)
            item['text'] = 'newer edit'; self.history.update_existing(item, revision)
        with self.assertRaisesRegex(ValueError, '删除或被修改'): self.organize(during=change)
        self.assertEqual(self.history.get(self.sid)['text'], 'newer edit')

    def test_active_target_and_clear_all_are_refused_before_backup(self):
        active = lambda: SimpleNamespace(id=self.sid)
        with patch.object(self.history, 'backup_for_delete') as backup:
            with self.assertRaises(ValueError): self.delete(active=active)
            with self.assertRaises(ValueError): self.delete(all=True, active=active)
            backup.assert_not_called()

    def test_pipe_and_service_both_require_confirmation_and_unique_target(self):
        service = self.service()
        for action, args in [('history.delete', {'session_id': self.sid}),
                             ('history.delete', {'confirmed': True, 'session_id': self.sid, 'all': True}),
                             ('history.organize', {'confirmed': True, 'all': True})]:
            req = {'protocol': 1, 'id': 'fixture', 'action': action, 'args': args}
            self.assertFalse(dispatch(service, req)['ok'])
            self.assertFalse(service.request(req)['ok'])
        self.assertIsNotNone(self.history.get(self.sid))

    def test_ui_service_deletion_updates_cache_and_emits_no_body(self):
        service = self.service()
        result = service.request({'id': 'fixture', 'action': 'history.delete', 'args': self.options()})
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['result']['execution'], 'runtime')
        self.assertIsNone(self.history.get(self.sid))
        self.assertFalse(any('text' in event or 'raw' in event for event in self.events))

    def test_service_organize_uses_loaded_configuration(self):
        seen = []
        async def fake(providers, session, raw):
            seen.append(session.cfg['polish_model']); return 'keep revised'
        self.cfg['polish_model'] = 'loaded-model'
        service = self.service()
        with patch.object(Providers, 'organize', fake):
            result = service.request({'action': 'history.organize', 'args': self.options()})
        self.assertTrue(result['ok'], result)
        self.assertEqual(seen, ['loaded-model'])

    def test_cli_refusals_do_not_acquire_lease_or_connect(self):
        with patch('vdict.native.SingleInstance') as lease, patch('vdict.control.request') as request:
            for argv in (['delete', '--all'], ['delete', '--yes'], ['organize', '--yes'],
                         ['delete', '--all', '--yes', '--timeout', 'nan']):
                self.assertEqual(self.cli(argv)[0], 2)
            lease.assert_not_called(); request.assert_not_called()

    def test_runtime_errors_never_fall_back_to_database(self):
        lease = Mock(existing=True)
        for error in (ControlError('timeout'), ControlError('access denied'), ControlError('missing pipe')):
            with patch('vdict.native.SingleInstance', return_value=lease), \
                 patch('vdict.control.request', side_effect=error) as request, patch.object(sm, 'db_status') as db:
                code, payload, _ = self.cli(['delete', '--all', '--yes'])
            self.assertEqual(code, 2)
            self.assertIn('结果未知', payload['error']['message'])
            self.assertEqual(request.call_count, 1); db.assert_not_called()

    def test_legacy_core_rejection_never_falls_back(self):
        with patch('vdict.native.SingleInstance', return_value=Mock(existing=True)), \
             patch('vdict.control.request', return_value={'ok': False, 'error': {'message': 'unsupported'}}), \
             patch.object(sm, 'db_status') as db:
            code, result, _ = self.cli(['organize', '--session-id', self.sid, '--yes'])
        self.assertEqual(code, 2); self.assertEqual(result['execution'], 'runtime'); db.assert_not_called()

    def test_cli_offline_delete_keeps_lease_through_write_and_returns_backup(self):
        lease = Mock(existing=False)
        original = History.delete_checked
        def checked(history, sid):
            lease.close.assert_not_called()
            return original(history, sid)
        with patch('vdict.native.SingleInstance', return_value=lease), patch.object(History, 'delete_checked', checked):
            code, result, _ = self.cli(['delete', '--session-id', self.sid, '--yes'])
        self.assertEqual(code, 0, result)
        self.assertEqual(result['execution'], 'offline')
        self.assertTrue(Path(result['backup']).exists())
        lease.close.assert_called_once()
        # The offline owner cannot coexist with this fixture's simulated live cache.
        self.history.memory.clear()
        self.assertIsNone(self.history.get(self.sid)); self.assertIsNotNone(self.history.get(self.other))

    def test_cli_write_failure_returns_nonzero_instead_of_success(self):
        self.history.db.executescript("CREATE TRIGGER deny_update BEFORE UPDATE ON sessions BEGIN SELECT RAISE(ABORT,'denied'); END;")
        async def fake(*args): return 'keep revised'
        with patch('vdict.native.SingleInstance', return_value=Mock(existing=False)), \
             patch('vdict.storage.KeyStore.available', return_value=True), patch.object(Providers, 'organize', fake):
            code, result, _ = self.cli(['organize', '--session-id', self.sid, '--yes'])
        self.assertEqual(code, 2); self.assertFalse(result['ok'])
        self.assertEqual(self.history.get(self.sid)['text'], 'original')

    def test_single_instance_scopes_and_release_exclude_competing_owner(self):
        first = SingleInstance(self.root)
        try:
            second = SingleInstance(self.root)
            try: self.assertTrue(second.existing)
            finally: second.close()
            other = SingleInstance(self.root / 'other-root')
            try: self.assertFalse(other.existing)
            finally: other.close()
        finally: first.close()
        third = SingleInstance(self.root)
        try: self.assertFalse(third.existing)
        finally: third.close()

    def test_core_competing_with_offline_owner_cannot_open_history(self):
        lease = SingleInstance(self.root)
        try:
            with patch('vdict.service.History') as storage, self.assertRaises(RuntimeError): Service(self.root)
            storage.assert_not_called()
        finally: lease.close()

    def test_core_failed_initialization_releases_lease(self):
        with patch('vdict.service.Config', side_effect=ValueError('fixture config')):
            with self.assertRaises(ValueError): Service(self.root)
        lease = SingleInstance(self.root)
        try: self.assertFalse(lease.existing)
        finally: lease.close()

    def test_real_pipe_cli_delete_uses_live_cache_and_no_offline_open(self):
        service, lease = self.service(), SingleInstance(self.root)
        server = ControlServer(service, self.root); server.start()
        try:
            from vdict.control import request
            deadline = time.monotonic() + 3
            # Unsupported status on the minimal service is enough to establish readiness.
            while True:
                try: request(self.root, 'status', timeout=1); break
                except ControlError:
                    if time.monotonic() > deadline: self.fail('pipe never became available')
                    time.sleep(.02)
            with patch.object(sm, 'db_status') as db:
                code, result, _ = self.cli(['delete', '--session-id', self.sid, '--yes'])
            self.assertEqual(code, 0, result); self.assertEqual(result['execution'], 'runtime')
            db.assert_not_called(); self.assertIsNone(self.history.get(self.sid))
        finally:
            server.stop(); lease.close()
        self.assertFalse(server.thread.is_alive())

    def test_pipe_shutdown_waits_for_admitted_mutation(self):
        from vdict.control import request
        entered, release, stopped = threading.Event(), threading.Event(), threading.Event()
        def process(req):
            entered.set(); release.wait(5)
            return {'protocol': 1, 'id': req['id'], 'ok': True, 'result': {}}
        server = ControlServer(SimpleNamespace(request=process), self.root)
        server.start()
        def client():
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                try: request(self.root, 'history.delete', self.options(), timeout=5); return
                except ControlError:
                    if entered.is_set(): return
                    time.sleep(.02)
        worker = threading.Thread(target=client)
        stopper = threading.Thread(target=lambda: (server.stop(), stopped.set()))
        worker.start()
        try:
            self.assertTrue(entered.wait(3))
            stopper.start()
            self.assertFalse(stopped.wait(2.2), 'must not close storage while a mutation is executing')
        finally:
            release.set()
            if stopper.ident is not None: stopper.join(3)
            else: server.stop()
            worker.join(3)
        self.assertFalse(server.thread.is_alive())


if __name__ == '__main__': unittest.main()
