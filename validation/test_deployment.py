"""Isolated deployment contracts: no installer, registry, shell or product side effects."""
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from vdict import __version__, deployment


class DeploymentTests(unittest.TestCase):
    def test_login_requires_both_views_and_no_development_entry(self):
        command = '"C:\\Programs\\SpeakMore\\SpeakMore.exe" --silent'
        self.assertTrue(deployment.login_consistent(command, command, command, None, None))
        self.assertFalse(deployment.login_consistent(command, command, '"D:\\old\\SpeakMore.exe" --silent', None, None))
        self.assertFalse(deployment.login_consistent(command, command, command, None, 'electron.exe --silent'))

    def test_login_rejects_substring_match(self):
        command = '"C:\\Programs\\SpeakMore\\SpeakMore.exe" --silent'
        self.assertFalse(deployment.login_consistent(command, command + ' --other', command, None, None))

    def test_missing_or_tampered_package_is_rejected_before_stopping(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError): deployment.checked_package(root)
            exe = root / 'SpeakMore-0.2.5-setup-x64.exe'
            exe.write_bytes(b'changed')
            (root / 'SHA256SUMS.txt').write_text('0' * 64 + '  ' + exe.name + '\n')
            with self.assertRaises(ValueError): deployment.checked_package(root)

    def test_package_checks_core_shell_and_installer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = ['SpeakMore-0.2.5-setup-x64.exe', 'win-unpacked/SpeakMore.exe',
                     'win-unpacked/resources/app.asar', 'win-unpacked/resources/core/voicedict-core.exe',
                     'win-unpacked/resources/recovery.ps1']
            lines = []
            for name in files:
                p = root / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(name.encode())
                lines.append(hashlib.sha256(p.read_bytes()).hexdigest() + '  ' + name)
            (root / 'SHA256SUMS.txt').write_text('\n'.join(lines))
            installer, hashes = deployment.checked_package(root)
            self.assertEqual(installer.name, files[0])
            self.assertEqual(len(hashes), 4)
            (root / files[-1]).write_bytes(b'tampered')
            with self.assertRaises(ValueError): deployment.checked_package(root)

    def test_check_is_read_only_and_detects_entry_drift(self):
        with patch.object(deployment, 'installation', return_value=Path('C:/SpeakMore/SpeakMore.exe')), \
             patch.object(deployment, 'entry_status', return_value={'consistent':False}), \
             patch.object(deployment, 'guardian_status', return_value={'ok':True}), \
             patch.object(deployment, 'installed_files', return_value={'ok':True}), \
             patch.object(deployment, 'runtime_matches', return_value=True), \
             patch.object(deployment, 'sync_entries') as change:
            self.assertFalse(deployment.check(Path('data'))['ok'])
            change.assert_not_called()

    def test_space_runtime_requires_verified_hotkey_implementation(self):
        from vdict.config import validate
        saved = validate({'hotkey':{'ctrl':False,'alt':False,'shift':False,'vk':32}, 'trigger':'hold', 'hotkey_hold_ms':400})
        result = {'runtime_config_verified':True, 'runtime':{'version':__version__, 'hotkey_version':'space-hold-v2',
                  'updated_at':time.time(), 'hotkey_ready':True, 'config':saved, 'hotkey_diagnostics':{'thread_alive':True}}}
        self.assertTrue(deployment.runtime_matches(result, saved))
        result['runtime']['config'] = {**saved, 'hotkey_hold_ms':800}
        self.assertFalse(deployment.runtime_matches(result, saved))
        result['runtime_config_verified'] = False
        self.assertFalse(deployment.runtime_matches(result, saved))

    def test_deployment_checks_every_receipt_setting_and_freshness(self):
        from vdict.config import validate
        from vdict.runtime_status import write_receipt
        saved = validate({})
        with tempfile.TemporaryDirectory() as tmp, patch('vdict.runtime_status.process_birth', return_value='birth'):
            write_receipt(tmp, saved, hotkey_ready=True, hotkey_diagnostics={'thread_alive':True})
            runtime = json.loads((Path(tmp) / 'runtime-status.json').read_text(encoding='utf-8'))
        observed = {'runtime_config_verified':True, 'runtime':runtime}
        self.assertTrue(deployment.runtime_matches(observed, saved))
        legacy = {**saved, 'blocksize_ms':100, 'local_interim_interval':1.2}
        self.assertTrue(deployment.runtime_matches(observed, legacy))
        self.assertEqual(legacy['blocksize_ms'], 100)
        self.assertFalse(deployment.runtime_matches(observed, {**legacy, 'blocksize_ms':80}))
        for key in runtime['config'].copy():
            with self.subTest(key=key):
                original = runtime['config'].pop(key)
                self.assertFalse(deployment.runtime_matches(observed, saved))
                runtime['config'][key] = 'unexpected'
                self.assertEqual(deployment.config_differences(runtime, saved), [key])
                self.assertFalse(deployment.runtime_matches(observed, saved))
                runtime['config'][key] = original
        runtime['updated_at'] -= 60
        self.assertFalse(deployment.runtime_matches(observed, saved))

    def test_verify_rejects_unknown_stale_busy_unreachable_or_replaced_core(self):
        import sm
        from vdict.control import ControlError
        app = str(deployment.installation())
        args = sm.build_parser().parse_args(['guard','verify','--app',app,'--target','core','--yes'])
        core = {'ProcessId':41, 'ParentProcessId':40, 'ExecutablePath':'core.exe'}
        receipt = {'pid':41, 'process_birth':'original', 'updated_at':time.time()}
        idle = {**receipt, 'active_session':None}
        with patch('vdict.operations.processes', return_value=[core]), \
             patch('vdict.operations.kill_owned') as kill, \
             patch('vdict.runtime_status.process_birth', return_value='replacement'), \
             patch('vdict.control.request') as live:
            for bad in (receipt, {**idle, 'updated_at':time.time()-86400}, {**idle, 'active_session':'busy'}):
                with patch.object(deployment, 'check', return_value={'ok':True,'runtime':bad}):
                    with self.assertRaises(ValueError): sm.cmd_guard(args)
            live.assert_not_called()
            with patch.object(deployment, 'check', return_value={'ok':True,'runtime':idle}):
                for response in ({'ok':False}, {'ok':True, 'result':{'state':'recording'}},
                                 {'ok':True, 'result':{'state':'idle','active':None}}):
                    live.return_value = response
                    with self.assertRaises(ValueError): sm.cmd_guard(args)
                live.side_effect = ControlError('offline')
                with self.assertRaises(ControlError): sm.cmd_guard(args)
            kill.assert_not_called()

    def test_launch_refuses_mismatched_entry_before_shell_dispatch(self):
        with patch.object(deployment, 'installation', return_value=Path('C:/SpeakMore/SpeakMore.exe')), \
             patch.object(deployment, 'entry_status', return_value={'consistent':False}), \
             patch.object(deployment, 'ps_json') as shell:
            with self.assertRaises(ValueError): deployment.launch('desktop', Path('data'))
            shell.assert_not_called()
        import sm
        app = str(deployment.installation())
        args = sm.build_parser().parse_args(['guard','verify','--app',app])
        for action in ('enable', 'disable'):
            task = sm.build_parser().parse_args(['guard',action,'--app',app])
            with patch('vdict.operations.recovery_task', return_value={'ok':True}) as change:
                with self.assertRaises(ValueError): sm.cmd_guard(task)
                change.assert_not_called()
                task.yes = True
                self.assertEqual(sm.cmd_guard(task), 0)
                change.assert_called_once_with(app, sm.DATA_ROOT, action)
        with patch.object(deployment, 'check') as inspect, patch('vdict.operations.kill_owned') as kill:
            with self.assertRaises(ValueError): sm.cmd_guard(args)
            inspect.assert_not_called()
            kill.assert_not_called()
        args.yes = True
        for before in ({'ok':False}, {'ok':True, 'runtime':{'active_session':'active'}}):
            with patch.object(deployment, 'check', return_value=before), patch('vdict.operations.kill_owned') as kill:
                with self.assertRaises(ValueError): sm.cmd_guard(args)
                kill.assert_not_called()

    def test_process_inventory_keeps_command_line_for_guardian_identity(self):
        from vdict import operations
        from types import SimpleNamespace
        completed = SimpleNamespace(stdout='[]')
        with patch.object(operations.os, 'name', 'nt'), \
             patch.object(operations.subprocess, 'run', return_value=completed) as run:
            self.assertEqual(operations.processes(), [])
            self.assertIn('ExecutablePath,CommandLine,', run.call_args.args[0][-1])
        import sm
        import contextlib
        import io
        app = str(deployment.installation())
        args = sm.build_parser().parse_args(['guard','verify','--app',app,'--target','core','--yes'])
        wrapper = {'ProcessId':40, 'ExecutablePath':'core.exe'}
        core = {'ProcessId':41, 'ParentProcessId':40, 'ExecutablePath':'core.exe'}
        before = {'ok':True, 'runtime':{'pid':41,'process_birth':'old','active_session':None,'updated_at':time.time()}}
        after = {'ok':True, 'runtime':{'pid':51,'process_birth':'new'}}
        with patch.object(deployment, 'check', side_effect=[before, after]), \
             patch.object(operations, 'processes', return_value=[wrapper,core]), \
             patch('vdict.runtime_status.process_birth', return_value='old'), \
             patch('vdict.control.request', return_value={'ok':True,'result':{'active':None,'state':'idle'}}) as live, \
             patch.object(operations, 'kill_owned') as kill, \
             patch.object(deployment, 'launch') as launch, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sm.cmd_guard(args), 0)
            live.assert_called_once_with(sm.DATA_ROOT, 'status', timeout=2)
            kill.assert_called_once_with(wrapper)
            launch.assert_not_called()


if __name__ == '__main__': unittest.main()
