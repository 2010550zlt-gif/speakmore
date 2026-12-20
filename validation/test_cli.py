"""独立 CLI 门禁：覆盖审查报告发现的退出码、隔离、凭证与空批次问题。

全部离线运行：不录麦克风、不发送按键、不调用云端、不触碰真实会话库与看板。
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bench_realtime
import bench_warm
import miccheck
import rescore
import sm
from validation.gate_index import scan


def run_sm(args, data_dir, timeout=120):
    env = {**os.environ, "VOICEDICT_DATA_DIR": str(data_dir), "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([PY, str(ROOT / "sm.py"), *args], cwd=str(ROOT), env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout)


def payload(proc):
    return json.loads(proc.stdout)


def make_db(path: Path, sessions=1, calls=1) -> None:
    base = 1760000000
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS sessions (created REAL, data TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS calls (created REAL, data TEXT)")
    con.execute("DELETE FROM sessions")
    con.execute("DELETE FROM calls")
    for index in range(sessions):
        item = {"id": f"s{index}", "created": base + index, "state": "delivered",
                "raw": "合成输入", "text": "合成输出", "error": "",
                "attempts": [{"model": "fixture", "audio_seconds": 1.5,
                              "release_to_done_ms": 200}]}
        con.execute("INSERT INTO sessions VALUES (?, ?)", (base + index, json.dumps(item)))
    for index in range(calls):
        con.execute("INSERT INTO calls VALUES (?, ?)",
                    (base + index, json.dumps({"model": "fixture", "usage": None})))
    con.commit()
    con.close()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="speakmore-cli-")
        self.tmp = Path(self._tmp.name)
        self.data = self.tmp / "data"
        self.data.mkdir()

    def tearDown(self):
        self._tmp.cleanup()


class TestDocsContract(TempCase):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / 'project'
        (self.root / 'desktop').mkdir(parents=True)
        (self.root / 'docs/history').mkdir(parents=True)
        from vdict import __version__
        for name, value in {
            'package.json': {'version': __version__},
            'package-lock.json': {'version': __version__, 'packages': {'': {'version': __version__}}},
        }.items():
            (self.root / 'desktop' / name).write_text(json.dumps(value), encoding='utf-8')
        with mock.patch.object(sm, 'ROOT', self.root):
            self.contract = sm.docs_contract()
        self.write_contract(self.contract)

    def write_contract(self, value):
        (self.root / 'docs/CLI.md').write_text(
            '<!-- sm-contract -->\n```json\n' + json.dumps(value) + '\n```\n', encoding='utf-8')

    def check(self):
        output = io.StringIO()
        with mock.patch.object(sm, 'ROOT', self.root), contextlib.redirect_stdout(output):
            code = sm.cmd_docs(sm.build_parser().parse_args(['docs', 'check', '--json']))
        return code, json.loads(output.getvalue())

    def test_contract_is_read_only_and_matches_source(self):
        from vdict.config import DEFAULTS
        from validation.verify import EXPECTED_LOGIC_COUNTS
        proc = run_sm(['docs', 'contract', '--json'], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = payload(proc)
        self.assertEqual(result['defaults']['engine'], DEFAULTS['engine'])
        self.assertEqual(result['logic']['total'], sum(EXPECTED_LOGIC_COUNTS.values()))
        self.assertEqual(result['commands']['docs'], ['check', 'contract'])
        self.assertEqual(result['commands']['local'], sorted(
            ['test', 'live', 'configure', 'ui-check', 'launch', 'server-start', 'server-stop', 'server-status']))
        self.assertEqual(list(self.data.iterdir()), [])

    def test_capabilities_covers_registered_commands_and_examples_parse(self):
        result = payload(run_sm(['capabilities', '--json'], self.data))
        self.assertTrue(result['read_only'])
        parser = sm.build_parser()
        commands = {}
        for topic in result['topics'].values():
            self.assertTrue(commands.keys().isdisjoint(topic['commands']))
            commands.update(topic['commands'])
            parser.parse_args(topic['example'].split()[2:])
        self.assertEqual(commands, self.contract['commands'])
        self.assertEqual(list(self.data.iterdir()), [])

    def test_capability_topic_filters_without_opening_product_data(self):
        (self.data / 'config.json').write_text('{broken', encoding='utf8')
        result = payload(run_sm(['capabilities', '--topic', 'latency', '--json'], self.data))
        self.assertEqual(list(result['topics']), ['latency'])
        self.assertIn('stats', result['topics']['latency']['commands']['trace'])
        self.assertEqual(run_sm(['capabilities', '--topic', 'missing'], self.data).returncode, 2)

    def test_valid_contract_ignores_frozen_history(self):
        (self.root / 'docs/history/old.md').write_text('[old](missing.md)', encoding='utf-8')
        code, result = self.check()
        self.assertEqual(code, 0, result)
        self.assertEqual(result['contract_errors'], [])
        self.assertEqual(result['missing'], [])

    def test_contract_drift_is_rejected(self):
        for key in ('versions', 'defaults', 'logic', 'commands', 'extra'):
            with self.subTest(key=key):
                changed = {**self.contract, key: {}}
                self.write_contract(changed)
                code, result = self.check()
                self.assertEqual(code, 1)
                self.assertTrue(any(f'sm-contract.{key}' in error for error in result['contract_errors']))
        self.write_contract({key: value for key, value in self.contract.items() if key != 'commands'})
        self.assertEqual(self.check()[0], 1)

    def test_inconsistent_product_versions_fail_even_if_documented(self):
        for name in ('package.json', 'package-lock.json'):
            path = self.root / 'desktop' / name
            original = path.read_text(encoding='utf-8')
            for field in ('version', 'lock_package') if name == 'package-lock.json' else ('version',):
                with self.subTest(name=name, field=field):
                    value = json.loads(original)
                    if field == 'version':
                        value['version'] = '9.9.9'
                    else:
                        value['packages']['']['version'] = '9.9.9'
                    path.write_text(json.dumps(value), encoding='utf-8')
                    with mock.patch.object(sm, 'ROOT', self.root):
                        self.write_contract(sm.docs_contract())
                    code, result = self.check()
                    self.assertEqual(code, 1)
                    self.assertIn('核心、桌面与 lockfile 产品版本不一致', result['contract_errors'])
            path.write_text(original, encoding='utf-8')

    def test_missing_malformed_or_duplicate_contract_fails(self):
        path = self.root / 'docs/CLI.md'
        valid = path.read_text(encoding='utf-8')
        for text in ('', '<!-- sm-contract -->\n```json\n{bad}\n```',
                     '<!-- sm-contract -->\n```json\n[]\n```', valid + valid):
            with self.subTest(text=text[:30]):
                path.write_text(text, encoding='utf-8')
                code, result = self.check()
                self.assertEqual(code, 1)
                self.assertTrue(result['contract_errors'])
        path.unlink()
        self.assertEqual(self.check()[0], 1)

    def test_missing_links_and_invalid_source_lines_still_fail(self):
        (self.root / 'README.md').write_text('[missing](missing.md)\n`sm.py:20`', encoding='utf-8')
        (self.root / 'sm.py').write_text('pass\n', encoding='utf-8')
        code, result = self.check()
        self.assertEqual(code, 1)
        self.assertEqual(len(result['missing']), 2)
        self.assertEqual(result['contract_errors'], [])


class TestConfigAndBackground(TempCase):
    def test_hotword_status_is_read_only_and_hotkey_patch_preserves_modifiers(self):
        from vdict.config import Config, DEFAULTS
        path = self.data / 'config.json'
        hotkey = dict(ctrl=True, alt=True, shift=False, vk=86)
        original = json.dumps({'hotkey':hotkey}).encode()
        path.write_bytes(original)
        self.assertEqual(run_sm(['hotwords','status'], self.data).returncode, 0)
        self.assertEqual(run_sm(['hotwords','sync'], self.data).returncode, 2)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(Config(self.data).values['hotkey'], DEFAULTS['hotkey'])
        with mock.patch.object(sm, 'DATA_ROOT', self.data):
            sm.save_config_patch({'hotkey':hotkey})
            self.assertEqual(Config(self.data).values['hotkey'], hotkey)
            saved, _ = sm.save_config_patch({'hotkey':{'vk':80}})
            self.assertEqual(saved['hotkey'], {**hotkey, 'vk':80})

    def test_explicit_local_only_disables_remote_text_processing(self):
        path = self.data / 'config.json'
        for engine in ('local', 'local-http'):
            original = b'{"mode":"organize","local_cloud_fallback":true,"mic_warm":true}'
            path.write_bytes(original)
            args = ['local','configure','--engine',engine]
            self.assertTrue(payload(run_sm(args, self.data))['remote_polish_enabled'])
            before_offline = path.read_bytes()
            result = run_sm(args + ['--no-cloud-fallback','--no-refine'], self.data)
            self.assertEqual(result.returncode, 0, result.stderr)
            saved = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(payload(result)['mode'], 'quick')
            self.assertFalse(payload(result)['remote_polish_enabled'])
            self.assertEqual(saved['mode'], 'quick')
            self.assertFalse(saved['local_cloud_fallback'])
            self.assertTrue(saved['mic_warm'])
            self.assertEqual(Path(payload(result)['backup']).read_bytes(), before_offline)

    def test_retries_and_key_codes_require_actual_integers(self):
        from vdict.config import validate
        for bad in (0.0, 1.0, True, False, -1, 2, '1'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate({'retries':bad})
        for good in (0, 1):
            self.assertEqual(validate({'retries':good})['retries'], good)
        with self.assertRaises(ValueError):
            validate({'hotkey':{'vk':True}})
        proc = run_sm(['config','set','--set','retries=0.0'], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(list(self.data.iterdir()), [])

    def test_get_defaults_does_not_create_product_files(self):
        proc = run_sm(['config', 'get', '--key', 'engine'], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(payload(proc), 'stream')
        self.assertEqual(list(self.data.iterdir()), [])

    def test_patch_backs_up_exact_bytes_and_preserves_history(self):
        original = b'{"engine":"local", "local_cloud_fallback":true, "language":"en"}\n'
        (self.data / 'config.json').write_bytes(original)
        db = self.data / 'history.sqlite3'
        db.write_bytes(b'untouched-history')
        proc = run_sm(['config', 'set', '--set', 'local_cloud_fallback=false'], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = payload(proc)
        self.assertTrue(result['saved'])
        self.assertTrue(result['restart_required'])
        self.assertFalse(result['runtime_applied'])
        self.assertEqual(Path(result['backup']).read_bytes(), original)
        cfg = json.loads((self.data / 'config.json').read_text(encoding='utf-8'))
        self.assertEqual(cfg['language'], 'en')
        self.assertFalse(cfg['local_cloud_fallback'])
        self.assertEqual(db.read_bytes(), b'untouched-history')
        self.assertFalse((self.data / 'config.tmp').exists())

    def test_invalid_patch_changes_nothing(self):
        path = self.data / 'config.json'
        path.write_bytes(b'{"engine":"local"}')
        original = path.read_bytes()
        for assignment in ('unknown=true', 'local_cloud_fallback=1', 'local_threads=0'):
            with self.subTest(assignment=assignment):
                proc = run_sm(['config', 'set', '--set', assignment], self.data)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(list(self.data.glob('config.before-cli-*')), [])

    def test_noop_does_not_backup_or_request_restart(self):
        path = self.data / 'config.json'
        path.write_bytes(b'{"engine":"local"}')
        proc = run_sm(['config', 'set', '--set', 'engine="local"'], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = payload(proc)
        self.assertFalse(result['saved'])
        self.assertFalse(result['restart_required'])
        self.assertIsNone(result['backup'])
        self.assertEqual(path.read_bytes(), b'{"engine":"local"}')

    def test_first_save_creates_config_even_when_default_value(self):
        proc = run_sm(['config', 'set', '--set', 'engine="local"'], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(payload(proc)['saved'])
        self.assertTrue((self.data / 'config.json').is_file())
        self.assertFalse((self.data / 'history.sqlite3').exists())

    def test_configure_http_preserves_unspecified_switches(self):
        (self.data / 'config.json').write_text(json.dumps({
            'local_refine': True, 'local_cloud_fallback': False, 'language': 'en'}), encoding='utf-8')
        proc = run_sm(['local', 'configure', '--engine', 'local-http', '--model', 'Qwen3-ASR-1.7B-Q8_0'], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        cfg = json.loads((self.data / 'config.json').read_text(encoding='utf-8'))
        self.assertEqual(cfg['engine'], 'local-http')
        self.assertEqual(cfg['language'], 'en')
        self.assertTrue(cfg['local_refine'])
        self.assertFalse(cfg['local_cloud_fallback'])

    def test_reused_pid_is_never_killed(self):
        from vdict import operations
        old = {'ProcessId':123, 'Created':'old', 'ExecutablePath':str(self.tmp/'python.exe')}
        with mock.patch.object(operations, 'processes', return_value=[{**old, 'Created':'new'}]), \
             mock.patch.object(operations.subprocess, 'run') as command:
            with self.assertRaises(ValueError): operations.kill_owned(old)
            command.assert_not_called()

    def test_unmanaged_listening_port_is_not_taken_over(self):
        from vdict import operations
        args = sm.build_parser().parse_args(['local', 'server-start'])
        with mock.patch.object(operations, 'processes', return_value=[]), \
             mock.patch('socket.create_connection') as connection, \
             mock.patch.object(operations.subprocess, 'Popen') as launch:
            with self.assertRaisesRegex(ValueError, '未托管'): operations.server_command(args, self.data)
            launch.assert_not_called()
            connection.assert_called_once()

    def test_server_stop_does_not_kill_unowned_process(self):
        from vdict import operations
        args = sm.build_parser().parse_args(['local', 'server-stop'])
        with mock.patch.object(operations, 'processes', return_value=[]), \
             mock.patch.object(operations, 'probe_server', return_value=True), \
             mock.patch.object(operations, 'kill_owned') as stop:
            result = operations.server_command(args, self.data)
            self.assertFalse(result['stopped'])
            self.assertTrue(result['healthy'])
            stop.assert_not_called()

    def test_app_status_writes_helper_result_without_stopping(self):
        from vdict import operations
        app = self.tmp / 'SpeakMore.exe'
        app.touch()
        resolved = str(app.resolve())
        result_file = self.tmp / 'result.json'
        args = sm.build_parser().parse_args(['app', 'status', '--app', str(app), '--result-file', str(result_file)])
        row = {'ProcessId':123, 'ParentProcessId':1, 'Name':'SpeakMore.exe',
               'ExecutablePath':resolved, 'Created':'2026-10-30'}
        with mock.patch.object(operations, 'processes', return_value=[row]), \
             mock.patch.object(operations, 'kill_owned') as stop:
            result = operations.app_command(args, ROOT, self.data)
            self.assertTrue(result['running'])
            self.assertFalse(result['runtime_config_verified'])
            self.assertEqual(json.loads(result_file.read_text(encoding='utf-8')), result)
            result_file.write_text('keep')
            with self.assertRaises(ValueError):
                operations.app_command(args, ROOT, self.data)
            self.assertEqual(result_file.read_text(), 'keep')
            stop.assert_not_called()

    def test_guard_status_requires_task_autostart_and_verified_runtime(self):
        from vdict import operations
        app = self.tmp / 'SpeakMore.exe'
        app.touch()
        resolved = str(app.resolve())
        args = sm.build_parser().parse_args(['guard', 'status', '--app', str(app), '--json'])
        system = json.dumps({'guardians':[{'ProcessId':42, 'CommandLine':f'-File guardian.ps1 -AppPath "{resolved}"'}],
                             'stop_requested':False, 'login_item':f'"{resolved}" --silent', 'login_service':f'"{resolved}" --silent'})
        runtime = {'running':True, 'runtime_config_verified':True,
                   'runtime':{'hotkey_ready':True, 'active_session':None}}
        completed = type('Completed', (), {'returncode':0, 'stdout':system, 'stderr':''})()
        with mock.patch.object(operations.subprocess, 'run', return_value=completed), \
             mock.patch.object(operations, 'app_command', return_value=runtime):
            self.assertEqual(sm.cmd_guard(args), 0)
        completed.stdout = json.dumps({'guardians':[], 'stop_requested':True, 'login_item':''})
        with mock.patch.object(operations.subprocess, 'run', return_value=completed), \
             mock.patch.object(operations, 'app_command', return_value=runtime):
            self.assertEqual(sm.cmd_guard(args), 1)


class TestHealth(TempCase):
    def test_trace_queries_ignore_unrelated_malformed_rows(self):
        db = self.data / 'history.sqlite3'
        make_db(db, sessions=2)
        con = sqlite3.connect(db)
        try:
            con.execute('ALTER TABLE sessions ADD COLUMN id TEXT')
            con.execute("UPDATE sessions SET id=json_extract(data, '$.id')")
            con.execute("UPDATE sessions SET data='invalid' WHERE id='s0'")
            now = time.time()
            con.execute("UPDATE sessions SET created=?, data=json_set(data,'$.created',?) WHERE id='s1'", (now,now))
            con.execute("UPDATE calls SET data='invalid'")
            con.commit()
        finally:
            con.close()
        before = digest(db)
        for cmd in (['trace','get','--session-id','s1'], ['trace','list','--limit','1'],
                    ['trace','stats','--window','24h'], ['history','list','--limit','1']):
            with self.subTest(cmd=cmd):
                proc = run_sm([*cmd,'--json'], self.data)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                if cmd[1] == 'stats':
                    self.assertEqual(payload(proc)['sessions'], 1)
                else:
                    self.assertIn('s1' if cmd[0] == 'trace' else '合成输出', proc.stdout)
        for cmd in (['trace','get','--session-id','s0'], ['trace','list','--limit','0'],
                    ['history','list','--limit','-1']):
            proc = run_sm([*cmd,'--json'], self.data)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(proc.stdout, '')
        self.assertEqual(digest(db), before)

    def test_export_uses_exclusive_files_even_on_timestamp_collision(self):
        db = self.data / 'history.sqlite3'
        make_db(db)
        with mock.patch.object(sm, 'DB', db), mock.patch.object(sm.time, 'time_ns', return_value=123), \
             mock.patch.object(sm.time, 'strftime', return_value='same'), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            for fmt in ('json','csv'):
                out = self.tmp / ('history-same-123.' + fmt)
                out.write_bytes(b'keep')
                self.assertEqual(sm.main(['export','--format',fmt,'--out',str(self.tmp)]), 2)
                self.assertEqual(out.read_bytes(), b'keep')

    def test_version_json(self):
        proc = run_sm(["version", "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(payload(proc)["product"], "SpeakMore")

    def test_doctor_absent_db_is_not_failure(self):
        proc = run_sm(["doctor", "--json"], self.data)
        report = payload(proc)
        check = next(c for c in report["checks"] if c["name"] == "history_db")
        self.assertTrue(check["ok"])
        self.assertEqual(report["history"]["state"], "absent")
        self.assertNotIn("history_db", report["failures"])

    def test_doctor_corrupt_db_exits_2(self):
        (self.data / "history.sqlite3").write_bytes(b"not a sqlite database")
        proc = run_sm(["doctor", "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        report = payload(proc)
        self.assertIn("history_db", report["failures"])
        self.assertIn(report["history"]["state"], ("corrupt", "invalid", "unreadable"))

    def test_status_corrupt_db_exits_2(self):
        (self.data / "history.sqlite3").write_bytes(b"garbage")
        proc = run_sm(["status", "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        report = payload(proc)
        self.assertFalse(report["health"]["ok"])

    def test_history_check_reports_corruption(self):
        db = self.data / "history.sqlite3"
        db.write_bytes(b"garbage")
        proc = run_sm(["history", "check", "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertNotEqual(payload(proc)["state"], "ok")

    def test_history_check_ok(self):
        make_db(self.data / "history.sqlite3")
        proc = run_sm(["history", "check", "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = payload(proc)
        self.assertEqual(report["state"], "ok")
        self.assertEqual(report["sessions"], 1)
        self.assertEqual(report["calls"], 1)

    def test_history_usage_reads_isolated_data_dir(self):
        make_db(self.data / "history.sqlite3")
        proc = run_sm(["history", "usage", "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = payload(proc)
        self.assertEqual(report["sessions"], 1)
        self.assertEqual(Path(report["db"]).resolve(), (self.data / "history.sqlite3").resolve())

    def test_export_does_not_modify_database(self):
        db = self.data / "history.sqlite3"
        make_db(db)
        before = digest(db)
        out = self.tmp / "exports"
        proc = run_sm(["export", "--format", "both", "--out", str(out), "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(digest(db), before)
        result = payload(proc)
        self.assertEqual(result["sessions"], 1)
        self.assertEqual(len(result["files"]), 2)
        for name in result["files"]:
            self.assertTrue(Path(name).is_file())
        con = sqlite3.connect(db)
        item = json.loads(con.execute('SELECT data FROM sessions').fetchone()[0])
        item.update(timings={'release_to_input_ms': 800},
                    text_processing={'candidate': '合成输出', 'outcome': 'accepted', 'key': 'secret-fixture'})
        item['attempts'].append({'model': 'repair-fixture', 'first_token_ms': 300,
                                 'elapsed_ms': 550, 'key': 'secret-fixture', 'headers': 'secret-fixture'})
        con.execute('UPDATE sessions SET data=?', (json.dumps(item),))
        con.commit(); con.close()
        before = digest(db)
        proc = run_sm(['history', 'list', '--limit', '1', '--details', '--json'], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        row = payload(proc)[0]
        self.assertEqual(row['id'], 's0')
        self.assertEqual(row['timings']['release_to_input_ms'], 800)
        self.assertEqual(row['release_to_done_ms'], 200)
        self.assertEqual(row['attempts'][1]['first_token_ms'], 300)
        self.assertEqual(row['text_processing']['outcome'], 'accepted')
        self.assertNotIn('secret-fixture', proc.stdout)
        self.assertEqual(digest(db), before)
        proc = run_sm(['history', 'list', '--limit', '1', '--json'], self.data)
        self.assertNotIn('timings', payload(proc)[0])


    def test_history_chain_review_is_offline_read_only_and_preserves_unknowns(self):
        db = self.data / 'history.sqlite3'
        make_db(db, sessions=3, calls=3)
        con = sqlite3.connect(db)
        for rowid, data in con.execute('SELECT rowid, data FROM sessions').fetchall():
            item = json.loads(data)
            item.update(raw='7天', text='7天', text_processing={
                'operation': 'repair', 'candidate': '七天', 'outcome': 'fallback', 'reason': 'protected_content_changed'})
            item['attempts'].append({'operation': 'text_repair', 'status': 'complete', 'finish_reason': 'stop'})
            con.execute('UPDATE sessions SET data=? WHERE rowid=?', (json.dumps(item), rowid))
        con.commit(); con.close()
        before = digest(db)
        out = self.tmp / 'review'
        proc = run_sm(['history', 'review', '--out', str(out), '--json'], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = payload(proc)
        self.assertEqual(report['repair_sessions'], 3)
        self.assertEqual(report['offline_guard_changes'], 3)
        self.assertEqual(report['missing_delivery_payloads'], 3)
        self.assertEqual(report['missing_request_ids'], 3)
        self.assertEqual(len(report['rounds']), 3)
        self.assertEqual(digest(db), before)
        self.assertTrue((out / 'sessions.json').is_file())
        self.assertEqual(run_sm(['history', 'review', '--out', str(out)], self.data).returncode, 2)


class TestReport(TempCase):
    def test_report_uses_isolated_db(self):
        make_db(self.data / "history.sqlite3")
        out = self.tmp / "report"
        proc = run_sm(["report", "--out", str(out), "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = payload(proc)
        self.assertEqual(Path(result["db"]).resolve(), (self.data / "history.sqlite3").resolve())
        data = json.loads((out / "data.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data["sessions"]), 1)
        self.assertTrue((out / "dist" / "index.html").is_file())

    def test_report_never_crosses_data_directories(self):
        first = self.tmp / "alpha"
        second = self.tmp / "beta"
        first.mkdir()
        second.mkdir()
        make_db(first / "history.sqlite3", sessions=1, calls=1)
        make_db(second / "history.sqlite3", sessions=4, calls=3)
        before_second = digest(second / "history.sqlite3")
        out = self.tmp / "report-alpha"
        proc = run_sm(["report", "--out", str(out), "--json"], first)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = payload(proc)
        self.assertEqual(Path(result["db"]).resolve(), (first / "history.sqlite3").resolve())
        data = json.loads((out / "data.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data["sessions"]), 1)
        self.assertEqual(len(data["calls"]), 1)
        self.assertEqual(data["sources"]["db"]["path"], str(first / "history.sqlite3"))
        self.assertEqual(digest(second / "history.sqlite3"), before_second)

    def test_report_missing_db_does_not_fall_back(self):
        out = self.tmp / "report"
        proc = run_sm(["report", "--out", str(out), "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertFalse((out / "dist" / "index.html").exists())

    def test_report_corrupt_db_exits_2(self):
        (self.data / "history.sqlite3").write_bytes(b"garbage")
        proc = run_sm(["report", "--out", str(self.tmp / "report"), "--json"], self.data)
        self.assertEqual(proc.returncode, 2)


class TestHistorySafety(TempCase):
    def test_backup_writes_a_consistent_snapshot(self):
        make_db(self.data / "history.sqlite3", sessions=3, calls=2)
        out = self.tmp / "backup"
        proc = run_sm(["history", "backup", "--out", str(out), "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = payload(proc)
        self.assertTrue(result["verification"]["consistent_snapshot"])
        self.assertEqual(result["verification"]["quick_check"], "ok")
        self.assertEqual(result["verification"]["sessions"], 3)
        snapshot = out / "history.sqlite3"
        self.assertTrue(snapshot.is_file())
        con = sqlite3.connect(snapshot)
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 3)
        finally:
            con.close()

    def test_recover_keeps_source_untouched(self):
        db = self.data / "history.sqlite3"
        make_db(db, sessions=2, calls=1)
        raw = db.read_bytes()
        db.write_bytes(raw[: len(raw) // 2])          # 模拟外部截断
        damaged = digest(db)
        target = self.tmp / "recovered.sqlite3"
        proc = run_sm(["history", "recover", "--out", str(target), "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = payload(proc)
        self.assertEqual(digest(db), damaged)           # 原库没有被修改
        self.assertTrue(target.is_file())
        self.assertEqual(result["quick_check"], "ok")
        self.assertLessEqual(result["recovered"]["sessions"], 2)

    def test_recover_requires_output_path(self):
        make_db(self.data / "history.sqlite3")
        proc = run_sm(["history", "recover", "--json"], self.data)
        self.assertEqual(proc.returncode, 2)

    def test_diagnose_is_read_only(self):
        db = self.data / "history.sqlite3"
        make_db(db, sessions=1, calls=1)
        before = digest(db)
        proc = run_sm(["history", "diagnose", "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = payload(proc)
        self.assertEqual(report["state"], "ok")
        self.assertEqual(report["pragmas"]["journal_mode"], "wal")
        self.assertEqual(digest(db), before)


class TestAccounting(TempCase):
    def fixture(self, now):
        from vdict.accounting import TZ
        from datetime import datetime, timedelta
        db = self.data / 'history.sqlite3'
        make_db(db, sessions=0, calls=0)
        start = datetime.combine(now.date(), datetime.min.time(), TZ)
        rows = [
            (-1, {'id': 'a', 'session_id': 's1', 'model': 'fun-asr-realtime', 'kind': 'asr',
                  'audio_seconds': 2.5, 'usage': {'duration': 3, 'secret': 'PRIVATE_FIXTURE'}, 'status': 'complete'}),
            (1, {'id': 'retry', 'session_id': 's1', 'model': 'fun-asr-realtime', 'kind': 'asr',
                 'audio_seconds': 2.5, 'usage': None, 'status': 'failed'}),
            (2, {'id': 'zero', 'session_id': 's2', 'model': 'fun-asr-realtime', 'kind': 'asr',
                 'audio_seconds': 1, 'usage': {'duration': 0}, 'status': 'complete'}),
            (3, {'id': 'local', 'session_id': 's3', 'model': 'native', 'kind': 'local',
                 'audio_seconds': 10, 'cost_basis': 'local', 'status': 'complete'}),
            (4, {'id': 'unknown', 'session_id': 's4', 'model': 'unpriced', 'kind': 'asr',
                 'usage': {'duration': True}, 'status': 'failed'}),
        ]
        con = sqlite3.connect(db)
        for seconds, row in rows:
            row['text'] = 'PRIVATE_FIXTURE'
            con.execute('INSERT INTO calls VALUES (?, ?)',
                        ((start + timedelta(seconds=seconds)).timestamp(), json.dumps(row)))
        con.commit(); con.close()
        return db

    def test_receipts_retries_zero_local_unknown_and_shanghai_days(self):
        from datetime import datetime
        from vdict.accounting import TZ, build_report
        now = datetime(2026, 11, 3, 12, tzinfo=TZ)
        db = self.fixture(now)
        before = digest(db)
        report = build_report(db, days=2, model='fun-asr-realtime', now=now)
        s = report['summary']
        self.assertEqual(s['calls'], 3)
        self.assertEqual(s['linked_asr_sessions'], 2)
        self.assertEqual(s['session_audio_seconds'], 3.5)
        self.assertEqual(s['attempt_audio_seconds'], 6)
        self.assertEqual(s['receipt_seconds'], 3)
        self.assertEqual(s['receipt_calls'], 2)  # explicit zero receipt is known
        self.assertAlmostEqual(s['estimated_total_cny'], 0.001815)
        self.assertEqual(s['audio_fallback_calls'], 1)
        self.assertEqual(report['daily'][0]['calls'], 1)
        self.assertEqual(report['daily'][1]['calls'], 2)
        self.assertEqual(report['windows']['1']['calls'], 2)
        self.assertEqual(report['windows']['7']['observed_calendar_days'], 2)
        all_models = build_report(db, days=2, now=now)
        self.assertEqual(all_models['summary']['unknown_cost_calls'], 1)
        self.assertIsNone(all_models['windows']['7']['monthly_30_day_reference_cny'])
        self.assertEqual(all_models['models']['native']['estimated_total_cny'], 0)
        self.assertFalse(all_models['all_recorded_audio_scenario']['metadata_complete'])
        self.assertIsNone(all_models['all_recorded_audio_scenario']['estimate_cny'])
        self.assertNotIn('PRIVATE_FIXTURE', json.dumps(report))
        self.assertEqual(digest(db), before)

    def test_cli_archive_is_metadata_only_and_never_overwrites(self):
        from datetime import datetime
        from vdict.accounting import TZ
        db = self.fixture(datetime.now(TZ))
        before = digest(db)
        out = self.tmp / 'accounting'
        proc = run_sm(['history', 'costs', '--days', '2', '--model', 'fun-asr-realtime',
                       '--out', str(out), '--json'], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = payload(proc)
        self.assertEqual(report['summary']['calls'], 3)
        self.assertEqual(len(report['files']), 3)
        for file in out.iterdir():
            self.assertNotIn('PRIVATE_FIXTURE', file.read_text(encoding='utf-8-sig'))
        saved = digest(out / 'report.json')
        proc = run_sm(['history', 'costs', '--out', str(out)], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(digest(out / 'report.json'), saved)
        self.assertEqual(digest(db), before)

    def test_invalid_days_missing_db_and_empty_window_preserve_unknown(self):
        from datetime import datetime
        from vdict.accounting import TZ, build_report
        proc = run_sm(['history', 'costs', '--days', '0'], self.data)
        self.assertEqual(proc.returncode, 2)
        proc = run_sm(['history', 'costs'], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(list(self.data.iterdir()), [])
        now = datetime(2026, 11, 3, 12, tzinfo=TZ)
        db = self.fixture(now)
        empty = build_report(db, model='absent-model', now=now)
        self.assertEqual(empty['summary']['calls'], 0)
        self.assertIsNone(empty['summary']['estimated_total_cny'])
        self.assertIsNone(empty['windows']['7']['monthly_30_day_reference_cny'])


class TestBudget(TempCase):
    def test_reserve_writes_ledger_and_respects_limits(self):
        from validation.budget import Budget, BudgetError

        ledger = self.tmp / "budget.jsonl"
        budget = Budget(ledger=ledger)
        amount = budget.reserve("fun-asr-realtime", seconds=6, label="unit")
        self.assertGreater(amount, 0)
        rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["model"], "fun-asr-realtime")
        self.assertEqual(rows[0]["price_date"], "2026-11-03")
        self.assertIn("source", rows[0])
        self.assertEqual(budget.spent()["total_cny"], amount)

    def test_unknown_model_is_refused(self):
        from validation.budget import Budget, BudgetError

        budget = Budget(ledger=self.tmp / "budget.jsonl")
        with self.assertRaises(BudgetError):
            budget.reserve("model-without-price", seconds=1)

    def test_exhausted_budget_is_refused(self):
        from validation.budget import Budget, BudgetError

        pricing = {"source": "test", "price_date": "2026-10-20",
                   "limits_cny": {"total": 0.0005, "asr": 0.0005},
                   "models": {"fun-asr-realtime": {"kind": "asr", "unit": "second", "price_cny": 0.00033}}}
        budget = Budget(ledger=self.tmp / "budget.jsonl", pricing=pricing)
        budget.reserve("fun-asr-realtime", seconds=1)
        with self.assertRaises(BudgetError):
            budget.reserve("fun-asr-realtime", seconds=1)

    def test_cli_budget_reports_ledger(self):
        proc = run_sm(["budget", "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = payload(proc)
        self.assertIn("limits_cny", report)
        self.assertIn("price_date", report)

    def test_frozen_snapshot_ledger_is_anchored_to_workspace(self):
        """冻结运行的代码在快照目录里，台账必须记在工作区，否则限额各算各的。"""
        import importlib
        import os

        from validation import budget as budget_mod

        workspace = self.tmp / "workspace"
        (workspace / "validation").mkdir(parents=True)
        previous = os.environ.get("SPEAKMORE_WORKSPACE")
        os.environ["SPEAKMORE_WORKSPACE"] = str(workspace)
        try:
            reloaded = importlib.reload(budget_mod)
            self.assertEqual(reloaded.LEDGER, workspace / "validation" / "budget.jsonl")
            reloaded.Budget().reserve("fun-asr-realtime", seconds=1, label="frozen")
            self.assertTrue((workspace / "validation" / "budget.jsonl").is_file())
        finally:
            if previous is None:
                os.environ.pop("SPEAKMORE_WORKSPACE", None)
            else:
                os.environ["SPEAKMORE_WORKSPACE"] = previous
            importlib.reload(budget_mod)


class TestGateForwarding(TempCase):
    def test_logic_rejects_evidence(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = sm.main(["gate", "logic", "--evidence", str(self.tmp)])
        self.assertEqual(code, 2)

    def test_missing_evidence_dir_exits_2(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = sm.main(["gate", "synthetic", "--evidence", str(self.tmp / "missing")])
        self.assertEqual(code, 2)

    def test_evidence_is_forwarded(self):
        evidence = self.tmp / "evidence"
        evidence.mkdir()
        captured = {}

        def fake_run(cmd, cwd=ROOT):
            captured["cmd"] = [str(x) for x in cmd]
            return 0

        with mock.patch.object(sm, "run", side_effect=fake_run), \
             contextlib.redirect_stdout(io.StringIO()):
            code = sm.main(["gate", "device", "--evidence", str(evidence)])
        self.assertEqual(code, 0)
        self.assertIn("--evidence", captured["cmd"])
        self.assertIn(str(evidence.resolve()), captured["cmd"])
        self.assertIn("device", captured["cmd"])


class TestClipboardConfirmation(TempCase):
    def test_clipboard_test_requires_confirmation_before_side_effects(self):
        out = self.tmp / "clipboard.json"
        proc = run_sm(["clipboard", "test", "--json", "--run-dir", str(out)], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--yes", proc.stderr)
        self.assertFalse(out.exists())

    def test_clipboard_test_runs_only_after_confirmation(self):
        report = {"exit_code": 0, "status": "PASS"}
        with mock.patch("validation.clipboard_integration.run", return_value=report) as run_test, \
             contextlib.redirect_stdout(io.StringIO()):
            code = sm.main(["clipboard", "test", "--yes", "--json"])
        self.assertEqual(code, 0)
        run_test.assert_called_once_with(None)


class TestLocalCommandIsolation(TempCase):
    def test_file_replay_ignores_saved_warm_mic_and_rejects_override(self):
        from validation import local_integration as replay
        from validation import polish_test

        class FakeProvider:
            async def local_stream(self, session, preview):
                preview('fixture', session.id)
                while not session.release_signal.is_set() and not session.cancel.is_set():
                    await asyncio.sleep(.01)
                return 'fixture'

            async def shutdown(self):
                pass

        wav = self.tmp / 'fixture.wav'
        with wave.open(str(wav), 'wb') as audio:
            audio.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            audio.writeframes(bytes(32000))
        corpus = self.tmp / 'corpus.json'
        corpus.write_text(json.dumps({'items':[{'index':123, 'text':'fixture', 'path':str(wav)}]}))
        config = self.data / 'config.json'
        original = json.dumps({'mic_warm':True, 'mode':'organize', 'local_finish_timeout':2})
        config.write_text(original)
        out = self.tmp / 'validation/runs/replay'
        args = ['local','test','--limit','1','--corpus',str(corpus),'--run-dir',str(out)]
        with mock.patch.object(sm, 'DATA_ROOT', self.data), \
             mock.patch.object(replay, 'Providers', return_value=FakeProvider()), \
             mock.patch('vdict.audio.sounddevice', side_effect=AssertionError('device')) as device, \
             mock.patch('httpx.AsyncClient.send', side_effect=AssertionError('network')) as network, \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sm.main(args + ['--set', 'mic_warm=true']), 2)
            self.assertFalse(out.exists())
            self.assertEqual(sm.main(args), 0)
            device.assert_not_called()
            network.assert_not_called()
        self.assertEqual(config.read_text(), original)
        path = out / 'report.json'
        report = json.loads(path.read_text(encoding='utf-8'))
        self.assertFalse(report['microphone_access'])
        self.assertFalse(report['warm_microphone_blocked'])
        self.assertEqual(report['input_source'], 'custom_corpus_file')
        self.assertEqual(report['rows'][0]['text'], 'fixture')
        with mock.patch.object(polish_test, 'ROOT', self.tmp), self.assertRaises(ValueError):
            polish_test._input_report(path)

    def test_live_rounds_reuse_core_and_keep_failure_exit_code(self):
        from validation import local_live
        args = sm.build_parser().parse_args(['local', 'live', '--rounds', '3'])
        with mock.patch.object(local_live, 'Core') as core, \
             mock.patch.object(local_live, 'ROOT', self.tmp), \
             mock.patch.object(local_live, '_run_live_round', side_effect=[
                 {'run_id': f'round-{i}', 'state': 'recovered' if i != 2 else 'no_speech',
                  'exit_code': 0 if i != 2 else 1} for i in range(1, 4)]) as sample:
            from vdict.config import validate
            self.assertEqual(local_live.run_live(args, validate({'engine': 'local'})), 1)
        self.assertEqual(core.call_count, 1)
        self.assertEqual(sample.call_count, 3)
        self.assertTrue(all(call.args[2] is core.return_value for call in sample.call_args_list))
        core.return_value.shutdown.assert_called_once()
        args.rounds = 0
        with mock.patch.object(local_live, 'Core') as core:
            with self.assertRaises(ValueError): local_live.run_live(args, {})
            core.assert_not_called()

    def test_ui_check_does_not_parse_product_config(self):
        (self.data / "config.json").write_text("{broken", encoding="utf-8")
        with mock.patch.object(sm, "DATA_ROOT", self.data), \
             mock.patch.object(sm, "run", return_value=0) as run_build:
            code = sm.main(["local", "ui-check"])
        self.assertEqual(code, 0)
        self.assertEqual(run_build.call_count, 2)
        self.assertEqual(run_build.call_args_list[0].args[0], ['node', '--test', 'hud.test.cjs', 'lifecycle.test.cjs'])
        self.assertEqual(run_build.call_args_list[1].args[0][-2:], ['run', 'build'])


class TestMic(TempCase):
    def _call(self, argv, **patches):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(miccheck, "list_inputs", return_value=[]), \
             mock.patch.object(sys, "argv", ["miccheck.py", *argv]), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with contextlib.ExitStack() as stack:
                for name, value in patches.items():
                    stack.enter_context(mock.patch.object(miccheck, name, value))
                return miccheck.main()

    def test_list_devices_only_without_options(self):
        record = mock.Mock()
        code = self._call([], record=record)
        self.assertEqual(code, 0)
        record.assert_not_called()

    def test_save_asr_without_duration_records_default(self):
        record = mock.Mock(return_value=(b"\0\0" * 80000, []))
        code = self._call(["--save", str(self.tmp / "a.wav"), "--asr"],
                          record=record,
                          write_wav=mock.Mock(),
                          asr=mock.Mock(return_value={"returncode": 0, "stdout": "ok", "stderr": ""}))
        self.assertEqual(code, 0)
        record.assert_called_once()
        self.assertEqual(record.call_args.args[1], 5.0)

    def test_asr_failure_exits_nonzero(self):
        code = self._call(["--save", str(self.tmp / "a.wav"), "--asr"],
                          record=mock.Mock(return_value=(b"\0\0" * 80000, [])),
                          write_wav=mock.Mock(),
                          asr=mock.Mock(return_value={"returncode": 2, "stdout": "", "stderr": "fail"}))
        self.assertEqual(code, 2)

    def test_invalid_duration_and_device_exit_2(self):
        self.assertEqual(self._call(["-s", "0"]), 2)
        self.assertEqual(self._call(["-s", "nan"]), 2)
        self.assertEqual(self._call(["-d", "abc"]), 2)


class TestBench(TempCase):
    def _run(self, argv, one_run=None):
        stdout = io.StringIO()
        patches = [mock.patch.object(sys, "argv", ["bench_realtime.py", *argv]),
                   mock.patch.object(bench_realtime, "OUT", self.tmp)]
        if one_run is not None:
            patches.append(mock.patch.object(bench_realtime, "one_run", side_effect=one_run))
        with contextlib.ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                return asyncio.run(bench_realtime.main())

    def test_zero_rounds_exits_2(self):
        self.assertEqual(self._run(["--rounds", "0", "--no-budget"]), 2)
        self.assertFalse(list(self.tmp.glob("realtime-*.json")))

    def test_missing_audio_exits_2(self):
        self.assertEqual(self._run(["--audio", str(self.tmp / "missing.wav"), "--no-budget"]), 2)

    def test_all_failed_batch_exits_1(self):
        async def failed(model, mode, pcm, rate, vad):
            return {"model": model, "mode": mode, "errors": ["simulated"], "text": "",
                    "connect_ms": None, "task_started_ms": None, "first_partial_ms": None}

        audio = self.tmp / "fixture.wav"
        with wave.open(str(audio), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\0\0" * 1600)
        code = self._run(["--audio", str(audio), "--rounds", "1", "--models", "fixture", "--modes", "burst", "--no-budget"],
                         one_run=failed)
        self.assertEqual(code, 1)


class TestWarmBench(TempCase):
    class _Dummy:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    def _assets(self):
        directory = self.tmp / "assets"
        directory.mkdir()
        for name in ("ref_16k.wav", "ref2_16k.wav"):
            with wave.open(str(directory / name), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(16000)
                handle.writeframes(b"\0\0" * 1600)
        return directory

    def _run(self, argv, one_task=None):
        patches = [mock.patch.object(sys, "argv", ["bench_warm.py", *argv]),
                   mock.patch.object(bench_warm, "AUDIO_DIR", self._assets()),
                   mock.patch.object(bench_warm, "api_key", return_value="fixture"),
                   mock.patch.object(bench_warm.websockets, "connect", return_value=self._Dummy())]
        if one_task is not None:
            patches.append(mock.patch.object(bench_warm, "one_task", side_effect=one_task))
        with contextlib.ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return asyncio.run(bench_warm.main())

    def test_negative_idle_exits_2(self):
        self.assertEqual(self._run(["--model", "-1"]), 2)

    def test_missing_assets_exit_2(self):
        with mock.patch.object(bench_warm, "AUDIO_DIR", self.tmp / "missing"):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(asyncio.run(bench_warm.main()), 2)

    def test_failed_tasks_exit_1(self):
        async def failed(ws, model, pcm, label, idle_before=0.0):
            return {"label": label, "error": "simulated", "text": "",
                    "started_overhead_ms": None, "tail_after_release_ms": None, "total_ms": None}

        self.assertEqual(self._run(["fixture", "5", "--no-budget"], one_task=failed), 1)


class TestRescore(TempCase):
    def test_no_samples_exits_2(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.assertEqual(rescore.main(["--dir", str(self.tmp)]), 2)

    def test_cer_uses_reference_and_reports_validity(self):
        rows = [
            {"model": "m", "mode": "stream", "reference": "今天把35000块预算定下来",
             "text": "今天把三万五千块预算定下来", "errors": [], "audio_seconds": 5,
             "tail_after_release_ms": 120},
            {"model": "m", "mode": "stream", "reference": "今天把35000块预算定下来",
             "text": "", "errors": ["task-failed"], "audio_seconds": 5},
        ]
        (self.tmp / "realtime-fixture.json").write_text(json.dumps(rows, ensure_ascii=False),
                                                        encoding="utf-8")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(rescore.main(["--dir", str(self.tmp), "--json"]), 0)
        result = json.loads(stdout.getvalue())
        group = result["groups"][0]
        self.assertEqual((result["samples"], result["valid"], result["failed"]), (2, 1, 1))
        self.assertEqual(group["failure_rate"], 0.5)
        self.assertGreater(group["raw_cer_median"], 0)
        self.assertEqual(group["normalized_cer_median"], 0.0)


class TestGateIndex(TempCase):
    def test_strict_evidence_needs_four_current_successful_reports(self):
        source = self.tmp / 'fixture.txt'
        source.write_text('frozen')
        manifest = [{'path':source.name, 'sha256':digest(source)}]
        good = {'functional':{'status':'PASS','exit_code':0}, 'manifest':manifest}

        def check():
            with mock.patch.object(sm, 'RUNS', self.tmp), mock.patch.object(sm, 'ROOT', self.tmp), \
                 contextlib.redirect_stdout(io.StringIO()):
                return sm.main(['evidence','--strict','--json'])

        self.assertEqual(check(), 1)
        for layer in sm.LAYERS:
            path = self.tmp / layer / 'report.json'
            path.parent.mkdir()
            path.write_text(json.dumps({**good, 'layer':layer}))
            self.assertEqual(check(), 0 if layer == sm.LAYERS[-1] else 1)
        for change in ({'manifest':[]}, {'manifest':[{}]}, {'functional':{'status':'PASS'}},
                       {'exit_code':1}, {'exit_code':False}, {'exit_code':0.0},
                       {'functional':{'status':'PASS','exit_code':1}}, {'functional':{'status':'FAIL','exit_code':0}}):
            with self.subTest(change=change):
                path.write_text(json.dumps({**good,'layer':layer,**change}))
                self.assertEqual(check(), 1)
        path.write_text(json.dumps({**good,'layer':layer}))
        source.write_text('changed')
        self.assertEqual(check(), 1)

    def _report(self, name, layer, started, manifest=None):
        directory = self.tmp / name
        directory.mkdir()
        data = {"run_id": name, "layer": layer, "started_utc": started,
                "functional": {"status": "PASS", "scenario_count": 1},
                "manifest": manifest or []}
        (directory / "report.json").write_text(json.dumps(data), encoding="utf-8")

    def test_selects_by_started_time_not_directory_name(self):
        self._report("z-old", "logic", "2026-10-01T00:00:00+00:00")
        self._report("a-new", "logic", "2026-10-19T00:00:00+00:00")
        latest, invalid = scan(self.tmp, ROOT)
        self.assertEqual(invalid, [])
        self.assertEqual(latest["logic"]["run_id"], "a-new")

    def test_detects_source_mismatch_and_broken_report(self):
        source = self.tmp / "sample.txt"
        source.write_text("v1", encoding="utf-8")
        wanted = digest(source)
        self._report("run", "synthetic", "2026-10-19T00:00:00+00:00",
                     manifest=[{"path": "sample.txt", "sha256": wanted}])
        latest, invalid = scan(self.tmp, self.tmp)
        self.assertEqual(invalid, [])
        self.assertTrue(latest["synthetic"]["source_match"])
        source.write_text("v2", encoding="utf-8")
        latest, _ = scan(self.tmp, self.tmp)
        self.assertFalse(latest["synthetic"]["source_match"])
        broken = self.tmp / "broken"
        broken.mkdir()
        (broken / "report.json").write_text("{", encoding="utf-8")
        _, invalid = scan(self.tmp, self.tmp)
        self.assertEqual(len(invalid), 1)


class TextRepairTests(unittest.IsolatedAsyncioTestCase):
    async def test_paid_input_is_bound_to_bundled_manifest_reference_and_audio(self):
        from validation import polish_test, polish_eval
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            corpus = root / 'validation/20261019-corpus/corpus/corpus.json'
            audio = corpus.parent / 'audio/clip-00.wav'
            audio.parent.mkdir(parents=True)
            audio.write_bytes(b'fixture')
            corpus.write_text(json.dumps({'items':[{'index':0,'text':'fixture'}]}))
            path = root / 'validation/runs/fixture/report.json'
            path.parent.mkdir(parents=True)
            row = {'index':0,'reference':'fixture','text':'transcript','status':'PASS','audio_sha256':digest(audio)}
            report = {'kind':'local-core-file-replay', 'engine':'local', 'human_evidence':False,
                      'cloud_calls':0, 'product_history_access':False, 'microphone_access':False,
                      'input_source':'existing_tts_corpus_file', 'corpus_sha256':digest(corpus), 'rows':[row]}
            path.write_text(json.dumps(report))
            args = SimpleNamespace(yes=True, limit=1, input=str(path))
            with mock.patch.object(polish_test, 'ROOT', root), \
                 mock.patch.object(polish_test, 'KeyStore') as keys, \
                 mock.patch.object(polish_eval, 'KeyStore') as eval_keys:
                self.assertEqual(polish_test._input_report(path), report)
                for change in ({'corpus_sha256':'mismatch'}, {'input_source':'custom_corpus_file'},
                               {'microphone_access':True}, {'warm_microphone_blocked':True},
                               {'rows':[row, row]}, {'rows':[{**row, 'reference':'untrusted'}]},
                               {'rows':[{**row,'index':98765}]}, {'rows':[{**row,'audio_sha256':'wrong'}]}):
                    path.write_text(json.dumps({**report, **change}))
                    for run in (polish_test.run, polish_eval.run):
                        with self.subTest(change=change, command=run.__module__), self.assertRaises(ValueError):
                            await run(args)
                keys.assert_not_called()
                eval_keys.assert_not_called()

    async def test_paid_command_requires_consent_and_valid_limit_before_reading_input(self):
        from types import SimpleNamespace
        from validation.polish_test import run
        for yes, limit in ((False, 10), (True, 0), (True, 41), (True, 120)):
            with self.subTest(yes=yes, limit=limit), self.assertRaises(ValueError):
                await run(SimpleNamespace(yes=yes, limit=limit, input="validation/runs/missing-report.json"))
        from validation.polish_eval import run as run_eval
        with self.assertRaises(ValueError):
            await run_eval(SimpleNamespace(yes=False, input="missing-report.json"))

    async def _stream(self, finish):
        import httpx
        from validation.polish_test import _repair
        def response(request):
            self.request_body = json.loads(request.content)
            packet = {"model": "qwen3.7-flash-2026-07-15", "choices": [
                {"delta": {"content": "请保留 128.50 元，不要修改。"}, "finish_reason": finish}]}
            return httpx.Response(200, text="data: " + json.dumps(packet) + "\n\ndata: [DONE]\n\n")
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            return await _repair(client, "fake-offline-key", "请保留 128.50 元，不要修改。", 1, context="Windows 工具")

    async def test_text_only_stream_preserves_data_and_disables_thinking(self):
        result = await self._stream("stop")
        self.assertEqual(result["text"], "请保留 128.50 元，不要修改。")
        self.assertFalse(self.request_body["enable_thinking"])
        self.assertTrue(self.request_body["stream"])
        self.assertNotIn("reference", self.request_body)
        self.assertTrue(all(isinstance(m["content"], str) for m in self.request_body["messages"]))
        self.assertEqual(result["finish_reason"], "stop")

    async def test_truncated_stream_is_rejected_even_when_content_exists(self):
        with self.assertRaises(RuntimeError):
            await self._stream("length")

    async def test_disconnected_stream_is_rejected_even_when_content_exists(self):
        with self.assertRaises(RuntimeError):
            await self._stream(None)

    async def test_prompt_selection_prefers_preserving_correct_sentences_and_rejects_partial_runs(self):
        from validation.polish_eval import DEV_INDICES, select_prompt
        base = {"completed": len(DEV_INDICES), "failed": 0, "clean_corrupted": 0,
                "number_changed": 0, "negation_changed": 0, "after": {"edits": 5}, "worsened": 0}
        choices = {"baseline": {**base, "clean_corrupted": 1, "after": {"edits": 1}}, "minimal": base,
                   "phonetic_examples": {**base, "completed": 1, "failed": 1, "after": {"edits": 0}}}
        self.assertEqual(select_prompt(choices), "minimal")
        with self.assertRaises(RuntimeError):
            select_prompt({"baseline": {**base, "failed": 1}})

    async def test_eval_scoring_counts_clean_sentence_damage_and_numeric_negation_changes(self):
        from validation.polish_eval import grade, summarize
        source = "不要把金额12元改成20元。"
        damaged = grade(source, source, "把金额12元改成30元。")
        self.assertTrue(damaged["clean_corrupted"])
        self.assertTrue(damaged["number_changed"])
        self.assertTrue(damaged["negation_changed"])
        unchanged = grade(source, source, source)
        self.assertFalse(unchanged["clean_corrupted"])
        self.assertFalse(unchanged["number_changed"])
        stats = summarize([{"status": "failed"}])
        self.assertEqual(stats["failed"], 1)
        self.assertIsNone(stats["after"])


class TestHistoryManage(TempCase):
    def _manage_db(self, config=None):
        path = self.data / "history.sqlite3"
        now = time.time()
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE sessions(id TEXT PRIMARY KEY, created REAL NOT NULL, data TEXT NOT NULL)")
        con.execute("CREATE TABLE calls(id TEXT PRIMARY KEY, session_id TEXT, created REAL NOT NULL, data TEXT NOT NULL)")
        for sid in ("s0", "s1"):
            con.execute("INSERT INTO sessions VALUES(?,?,?)",
                        (sid, now, json.dumps({"id": sid, "created": now, "raw": "原文",
                                               "text": "成品", "state": "delivered"})))
        for cid, sid in (("c0", "s0"), ("c1", "s1")):
            con.execute("INSERT INTO calls VALUES(?,?,?,?)",
                        (cid, sid, now, json.dumps({"id": cid, "session_id": sid, "model": "fixture"})))
        con.commit()
        con.close()
        (self.data / "config.json").write_text(
            json.dumps({"history_days": 3650, **(config or {})}), encoding="utf-8")
        return path

    def test_audio_exports_retained_wav_without_touching_database(self):
        sid = "0123456789abcdef0123456789abcdef"
        folder = self.data / "recovery-audio"
        folder.mkdir()
        (folder / f"{sid}.wav").write_bytes(b"RIFFfixture-pcm")
        out = self.tmp / "exported.wav"
        proc = run_sm(["history", "audio", "--session-id", sid, "--out", str(out), "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out.read_bytes(), b"RIFFfixture-pcm")
        self.assertEqual(payload(proc)["session_id"], sid)
        self.assertFalse((self.data / "history.sqlite3").exists())

    def test_audio_missing_or_invalid_session_exits_2(self):
        self.assertEqual(run_sm(["history", "audio"], self.data).returncode, 2)
        proc = run_sm(["history", "audio", "--session-id", "0" * 32,
                       "--out", str(self.tmp / "x.wav"), "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        proc = run_sm(["history", "audio", "--session-id", "../escape",
                       "--out", str(self.tmp / "x.wav")], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertFalse((self.tmp / "x.wav").exists())

    def test_audio_refuses_to_overwrite_existing_file(self):
        sid = "0" * 32
        folder = self.data / "recovery-audio"
        folder.mkdir()
        (folder / f"{sid}.wav").write_bytes(b"new")
        out = self.tmp / "existing.wav"
        out.write_bytes(b"old")
        proc = run_sm(["history", "audio", "--session-id", sid, "--out", str(out), "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(out.read_bytes(), b"old")

    def test_delete_requires_confirmation_and_changes_nothing(self):
        path = self._manage_db()
        before = digest(path)
        proc = run_sm(["history", "delete", "--session-id", "s0", "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--yes", proc.stderr)
        self.assertEqual(digest(path), before)

    def test_delete_single_removes_session_and_its_calls_only(self):
        self._manage_db()
        proc = run_sm(["history", "delete", "--session-id", "s0", "--yes", "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = payload(proc)
        self.assertEqual(result["deleted_sessions"], 1)
        self.assertEqual(result["deleted_calls"], 1)
        con = sqlite3.connect(self.data / "history.sqlite3")
        self.assertEqual([r[0] for r in con.execute("SELECT id FROM sessions")], ["s1"])
        self.assertEqual([r[0] for r in con.execute("SELECT id FROM calls")], ["c1"])
        con.close()

    def test_delete_all_clears_history_and_retained_audio(self):
        self._manage_db()
        folder = self.data / "recovery-audio"
        folder.mkdir()
        (folder / ("a" * 32 + ".wav")).write_bytes(b"pcm")
        proc = run_sm(["history", "delete", "--all", "--yes", "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = payload(proc)
        self.assertEqual(result["deleted_sessions"], 2)
        self.assertEqual(result["deleted_calls"], 2)
        self.assertFalse(list(folder.glob("*.wav")))

    def test_delete_refuses_corrupt_database_without_writing(self):
        path = self.data / "history.sqlite3"
        path.write_bytes(b"not a sqlite database")
        before = digest(path)
        proc = run_sm(["history", "delete", "--all", "--yes", "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(digest(path), before)

    def test_delete_unknown_session_exits_2(self):
        self._manage_db()
        proc = run_sm(["history", "delete", "--session-id", "nope", "--yes", "--json"], self.data)
        self.assertEqual(proc.returncode, 2)

    def test_delete_requires_exactly_one_target(self):
        self._manage_db()
        self.assertEqual(run_sm(["history", "delete", "--yes"], self.data).returncode, 2)
        self.assertEqual(run_sm(["history", "delete", "--session-id", "s0", "--all", "--yes"],
                                self.data).returncode, 2)

    def test_organize_requires_confirmation_before_any_cloud_call(self):
        self._manage_db()
        proc = run_sm(["history", "organize", "--session-id", "s0", "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--yes", proc.stderr)

    def _organize(self, candidate, config=None):
        from vdict.providers import Providers
        from vdict.storage import KeyStore
        self._manage_db(config)

        async def fake_organize(providers, session, raw):
            providers.call({"id": "org-1", "session_id": session.id, "model": "fixture",
                            "kind": "organize", "status": "complete", "usage": {"total_tokens": 10}})
            return candidate

        stdout = io.StringIO()
        with mock.patch.object(sm, "DATA_ROOT", self.data), \
             mock.patch.object(sm, "DB", self.data / "history.sqlite3"), \
             mock.patch.object(KeyStore, "available", return_value=True), \
             mock.patch.object(Providers, "organize", fake_organize), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            code = sm.main(["history", "organize", "--session-id", "s0", "--yes", "--json"])
        return code, stdout.getvalue()

    def test_organize_success_writes_text_and_records_usage(self):
        code, out = self._organize("原文整理稿")
        self.assertEqual(code, 0, out)
        result = json.loads(out)
        self.assertEqual(result["text"], "原文整理稿")
        self.assertFalse(result["delivered"])
        con = sqlite3.connect(self.data / "history.sqlite3")
        item = json.loads(con.execute("SELECT data FROM sessions WHERE id='s0'").fetchone()[0])
        calls = [json.loads(r[0]) for r in con.execute("SELECT data FROM calls")]
        con.close()
        self.assertEqual(item["text"], "原文整理稿")
        self.assertIn("reorganized_at", item)
        self.assertTrue(any(c.get("id") == "org-1" for c in calls))

    def test_organize_gate_block_keeps_original_text(self):
        code, out = self._organize("整理稿", config={"protected_terms": ["原文"]})
        self.assertEqual(code, 2)
        con = sqlite3.connect(self.data / "history.sqlite3")
        item = json.loads(con.execute("SELECT data FROM sessions WHERE id='s0'").fetchone()[0])
        con.close()
        self.assertEqual(item["text"], "成品")
        self.assertNotIn("reorganized_at", item)


class TestKeyManage(TempCase):
    def test_key_set_from_file_stores_dpapi_and_never_echoes_secret(self):
        secret = "sk-offline-fixture-12345"
        keyfile = self.tmp / "key.txt"
        keyfile.write_text(secret + "\n", encoding="utf-8")
        proc = run_sm(["key", "set", "--file", str(keyfile), "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn(secret, proc.stdout)
        from vdict.storage import KeyStore
        store = KeyStore(self.data)
        self.assertTrue(store.path.exists())
        self.assertEqual(store.get(), secret)

    def test_key_set_stdin_works_and_arguments_are_validated(self):
        from vdict.storage import KeyStore
        stdout = io.StringIO()
        with mock.patch.object(sm, "DATA_ROOT", self.data), \
             mock.patch.object(sys, "stdin", io.StringIO("sk-stdin-fixture")), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sm.main(["key", "set", "--stdin", "--json"]), 0)
        self.assertEqual(KeyStore(self.data).get(), "sk-stdin-fixture")
        self.assertNotIn("sk-stdin-fixture", stdout.getvalue())
        with mock.patch.object(sm, "DATA_ROOT", self.data), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sm.main(["key", "set"]), 2)
            self.assertEqual(sm.main(["key", "set", "--file", "x", "--stdin"]), 2)

    def test_key_forget_requires_yes_then_removes_store(self):
        from vdict.storage import KeyStore
        store = KeyStore(self.data)
        store.set("sk-offline-fixture")
        proc = run_sm(["key", "forget", "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertTrue(store.path.exists())
        proc = run_sm(["key", "forget", "--yes", "--json"], self.data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(store.path.exists())

    def test_key_import_legacy_reads_bailian_config(self):
        legacy_dir = self.tmp / "home" / ".bailian"
        legacy_dir.mkdir(parents=True)
        (legacy_dir / "config.json").write_text(json.dumps({"api_key": "sk-legacy-fixture"}), encoding="utf-8")
        with mock.patch.object(sm, "DATA_ROOT", self.data), \
             mock.patch.object(Path, "home", return_value=self.tmp / "home"), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sm.main(["key", "import-legacy", "--json"]), 0)
        from vdict.storage import KeyStore
        self.assertEqual(KeyStore(self.data).get(), "sk-legacy-fixture")

    def test_key_import_legacy_missing_file_exits_2(self):
        with mock.patch.object(sm, "DATA_ROOT", self.data), \
             mock.patch.object(Path, "home", return_value=self.tmp / "empty-home"), \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sm.main(["key", "import-legacy"]), 2)


class TestUiaProbe(TempCase):
    def _probe(self, result):
        import vdict.uia as uia
        bridge = mock.Mock()
        bridge.probe.return_value = result
        stdout = io.StringIO()
        with mock.patch.object(uia, "UiaBridge", return_value=bridge) as cls, \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            code = sm.main(["uia", "info", "--json"])
        cls.assert_called_once_with(True)
        bridge.close.assert_called_once()
        return code, json.loads(stdout.getvalue())

    def test_uia_info_is_read_only_probe(self):
        code, result = self._probe({"available": True, "ok": True})
        self.assertEqual(code, 0)
        self.assertTrue(result["read_only"])
        self.assertTrue(result["available"])

    def test_uia_unavailable_exits_1(self):
        code, result = self._probe({"available": False, "error": "offline"})
        self.assertEqual(code, 1)

    def test_uia_non_windows_exits_2(self):
        with mock.patch("os.name", "posix"), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sm.main(["uia", "info"]), 2)


class TestSessionControl(TempCase):
    @unittest.skipIf(os.name != "nt", "Windows 路径大小写语义")
    def test_pipe_name_is_stable_case_insensitive_and_root_isolated(self):
        from vdict.control import pipe_name
        self.assertEqual(pipe_name(self.data), pipe_name(str(self.data).upper()))
        self.assertNotEqual(pipe_name(self.data), pipe_name(self.tmp))

    def test_dispatch_whitelist_forwards_only_session_actions(self):
        from vdict.control import dispatch
        service = mock.Mock()
        service.request.return_value = {"ok": True}
        for action in ("status", "start", "stop", "cancel"):
            self.assertEqual(dispatch(service, {"protocol": 1, "id": "x", "action": action}), {"ok": True})
        self.assertEqual(service.request.call_count, 4)
        for req in ({"protocol": 1, "action": "config.set"}, {"protocol": 2, "action": "status"}, "not-a-dict"):
            self.assertFalse(dispatch(service, req)["ok"])
        self.assertEqual(service.request.call_count, 4)

    @unittest.skipIf(os.name != "nt", "Windows 命名管道")
    def test_session_without_instance_exits_2(self):
        proc = run_sm(["session", "status", "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("实例", proc.stderr)

    @unittest.skipIf(os.name != "nt", "Windows 命名管道")
    def test_session_start_requires_yes_before_connecting(self):
        proc = run_sm(["session", "start", "--json"], self.data)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--yes", proc.stderr)

    @unittest.skipIf(os.name != "nt", "Windows 命名管道")
    def test_pipe_roundtrip_and_clean_stop(self):
        from vdict.control import ControlServer, request
        service = mock.Mock()
        service.request.side_effect = lambda req: {"protocol": 1, "id": req.get("id"), "ok": True,
                                                   "result": {"state": "idle", "action": req["action"]}}
        server = ControlServer(service, self.data)
        server.start()
        try:
            deadline = time.time() + 3
            while time.time() < deadline:
                try:
                    result = request(self.data, "status", timeout=1)
                    break
                except RuntimeError:
                    time.sleep(0.05)
            else:
                self.fail("control pipe never became available")
            self.assertTrue(result["ok"])
            self.assertEqual(result["result"]["action"], "status")
        finally:
            server.stop()
        self.assertFalse(server.thread.is_alive())


class TestBenchExtensions(TempCase):
    def _forward(self, argv):
        with mock.patch.object(sm, "run", return_value=0) as runner, \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = sm.main(argv)
        self.assertEqual(code, 0)
        return runner.call_args.args[0]

    def test_bench_http_plan_mode_never_forwards_yes(self):
        cmd = self._forward(["bench", "http", "--model", "fixture-model", "--limit", "2"])
        self.assertEqual(cmd[:2], [sm.PY, str(sm.ROOT / "bench_asr_http.py")])
        self.assertNotIn("--yes", cmd)
        self.assertEqual(cmd[cmd.index("--limit") + 1], "2")

    def test_bench_http_forwards_consent_and_caps(self):
        cmd = self._forward(["bench", "http", "--yes", "--max-calls", "2", "--max-cost", "0.5",
                             "--fresh", "--mode", "async", "--model", "x-filetrans"])
        self.assertIn("--yes", cmd)
        self.assertEqual(cmd[cmd.index("--max-calls") + 1], "2")
        self.assertEqual(cmd[cmd.index("--max-cost") + 1], "0.5")
        self.assertIn("--fresh", cmd)
        self.assertEqual(cmd[cmd.index("--mode") + 1], "async")

    def test_bench_local_validates_model_and_interpreter_then_forwards(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sm.main(["bench", "local"]), 2)
            self.assertEqual(sm.main(["bench", "local", "--model", "sensevoice",
                                      "--python", str(self.tmp / "missing.exe")]), 2)
        python = self.tmp / "python.exe"
        python.write_bytes(b"fixture")
        cmd = self._forward(["bench", "local", "--model", "sensevoice", "--python", str(python),
                             "--threads", "2", "--limit", "5"])
        self.assertEqual(cmd[:3], [str(python), str(sm.ROOT / "bench_local.py"), "--model"])
        self.assertEqual(cmd[cmd.index("--threads") + 1], "2")
        self.assertEqual(cmd[cmd.index("--limit") + 1], "5")

    def test_bench_compare_local_forwards_offline_script(self):
        cmd = self._forward(["bench", "compare-local"])
        self.assertEqual(cmd, [sm.PY, str(sm.ROOT / "validation" / "compare_local.py")])


if __name__ == "__main__":
    unittest.main()
