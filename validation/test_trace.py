"""Offline gate/trace invariants. Isolated DB, mocked transport and OS delivery."""
import asyncio
import hashlib
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import sm
from vdict.config import validate
from vdict.gating import evaluate, numeric_mentions
from vdict.trace import view, active_view
from vdict.service import Service
from vdict.storage import History
from vdict.providers import Providers
from validation import test_product as fixtures
from validation import test_cli as cli


class GateTraceTests(unittest.TestCase):
    def test_equivalent_quantity_formats(self):
        for a, b in [('100种', '一百种'), ('1,000元', '一千块'), ('10000', '一万'),
                     ('128.50元', '一百二十八点五元'), ('7天', '七天'), ('20%', '百分之二十'),
                     ('1百。一00起码', '一百。一零零起码')]:
            with self.subTest(a=a): self.assertEqual(evaluate(a, b)['decision'], 'pass')

    def test_actual_numeric_changes_block(self):
        for a, b in [('128.5元', '1285元'), ('100种', '一千种'), ('1,000', '1'), ('23', '二三十'), ('20%', '二十')]:
            with self.subTest(a=a): self.assertEqual(evaluate(a, b)['reason'], 'numeric_changed')

    def test_signed_values_and_negation_scope(self):
        for a, b in [('-10元', '10元'), ('负十元', '十元'), ('-10', '+10')]:
            self.assertEqual(evaluate(a, b)['decision'], 'block')
        self.assertEqual(evaluate('-10元', '负十块')['decision'], 'pass')
        # Explicit limitation: semantic negation is NOT proven by numeric checks.
        self.assertEqual(evaluate('不要发送', '要发送')['decision'], 'pass')

    def test_identifiers_and_versions_preserve_precision(self):
        for a, b in [('0012', '12'), ('版本1.02', '版本1.2'), ('v3.7.01', 'v3.7.1')]:
            self.assertEqual(evaluate(a, b)['decision'], 'block')
        self.assertEqual(evaluate('0012号', '零零一二号')['decision'], 'pass')

    def test_colloquial_large_units_remain_ambiguous(self):
        for a, b in [('一万二', '12000'), ('一万二', '10002'), ('一百二', '120')]:
            self.assertEqual(evaluate(a, b)['decision'], 'block')
        self.assertEqual(evaluate('一万零二', '10002')['decision'], 'pass')

    def test_numeric_policy_modes(self):
        self.assertEqual(evaluate('100种', '一百种', policy='strict')['decision'], 'block')
        gate = evaluate('100种', '200种', policy='warn')
        self.assertEqual(gate['decision'], 'pass')
        self.assertEqual(next(c for c in gate['checks'] if c['name'] == 'numbers')['status'], 'warning')
        self.assertEqual(evaluate('发给我100元', '发给你200元', policy='warn')['decision'], 'block')
        with self.assertRaises(ValueError): validate({'numeric_guard': 'off'})

    def test_order_count_and_protected_terms(self):
        for a, b in [('3种5个', '5种3个'), ('2人2次', '2人'), ('SenseVoice', 'Sense Voice')]:
            self.assertEqual(evaluate(a, b, terms=['SenseVoice'])['decision'], 'block')
        self.assertEqual([r['value'] for r in numeric_mentions('一段文字，一起看看')], [])

    def test_structure_and_empty_output(self):
        for candidate in ['', '{"text":"你好"}', '```你好```', '标题：\n你好']:
            self.assertEqual(evaluate('你好', candidate)['decision'], 'block')

    def test_old_trace_does_not_reconstruct_request(self):
        row = view({'id': 'old', 'raw': '100种', 'text': '100种'})
        self.assertIn('actual_model_request', row['missing'])
        self.assertIn('asr_input_metadata', row['missing'])
        self.assertNotIn('request_payload', row['text_processing'])
        self.assertIsNone(row['integrity']['selected_equals_delivery'])

    def test_trace_integrity_detects_disagreement_and_receiver_scope(self):
        row = view({'text_processing': {'selected_text': '甲'}, 'delivery': {
            'input_text': '乙', 'service_input_sha256': hashlib.sha256('乙'.encode()).hexdigest(),
            'native_input': {'sha256': 'wrong'}, 'receiver_observation': {'text': '丙'}}})
        self.assertFalse(row['integrity']['selected_equals_delivery'])
        self.assertTrue(row['integrity']['service_equals_delivery'])
        self.assertFalse(row['integrity']['native_equals_delivery'])
        self.assertFalse(row['integrity']['receiver_equals_delivery'])

    def test_trace_filters_credentials_audio_and_headers(self):
        secret = 'secret-fixture'
        row = view({'raw': '安全原文', 'key': secret, 'timings': {'phase': secret, 'delivery_ms': 10},
            'text_processing': {'request_payload': {'model': 'm', 'headers': secret,
                'stream_options': {'include_usage': True, 'secret': secret},
                'messages': [{'role': 'user', 'content': '安全输入', 'headers': secret}]},
                'gate': {'checks': [{'headers': secret, 'status': 'pass'}]}},
            'attempts': [{'input_info': {'pcm': b'raw-audio', 'pcm_bytes': 10, 'key': secret}, 'headers': secret}],
            'delivery': {'native_input': {'sha256': 'ok', 'headers': secret}}})
        self.assertNotIn(secret, json.dumps(row))
        self.assertNotIn('raw-audio', json.dumps(row))
        self.assertEqual(row['timings'], {'delivery_ms': 10})

    def test_trace_surfaces_cloud_request_and_intermediate_metrics(self):
        row = view({'id': 's', 'raw': '云端最终稿。', 'text': '云端最终稿。',
            'timings': {'first_preview_ms': 1200., 'first_preview_source': 'local-draft',
                        'first_local_draft_ms': 1100., 'first_cloud_preview_ms': 1200.,
                        'cloud_superseded_draft_ms': 1200., 'phase': 'secret-string'},
            'attempts': [{'id': 'a', 'model': 'qwen-audio-3.1-asr-flash-message', 'kind': 'asr', 'status': 'complete',
                'model_request': {'action': 'run-task', 'model': 'qwen-audio-3.1-asr-flash-message',
                                  'parameters': {'intermediate_result_enabled': True, 'vocabulary_count': 2},
                                  'context_present': False},
                'first_result_ms': 1150., 'first_intermediate_ms': 1150., 'intermediate_count': 3, 'sentence_count': 1,
                'input_info': {'transport': 'websocket_pcm_stream', 'pcm_bytes': 100}}]})
        self.assertNotIn('actual_model_request', row['missing'])
        attempt = row['attempts'][0]
        self.assertEqual(attempt['intermediate_count'], 3)
        self.assertEqual(attempt['sentence_count'], 1)
        self.assertEqual(attempt['first_intermediate_ms'], 1150.)
        self.assertTrue(attempt['model_request']['parameters']['intermediate_result_enabled'])
        self.assertEqual(attempt['model_request']['parameters']['vocabulary_count'], 2)
        self.assertEqual(row['timings']['first_preview_source'], 'local-draft')
        self.assertEqual(row['timings']['first_cloud_preview_ms'], 1200.)
        self.assertNotIn('phase', row['timings'])

    def test_trace_request_record_filters_sensitive_keys(self):
        row = view({'attempts': [{'id': 'a', 'kind': 'asr', 'model_request': {'model': 'm',
            'parameters': {'intermediate_result_enabled': True, 'key': 'secret-fixture', 'headers': 'secret-fixture'},
            'context_present': True}}]})
        self.assertNotIn('secret-fixture', json.dumps(row, ensure_ascii=False))
        self.assertNotIn('actual_model_request', row['missing'])
        self.assertTrue(row['attempts'][0]['model_request']['parameters']['intermediate_result_enabled'])

    def test_active_snapshot_preserves_live_data_without_mutation(self):
        session = SimpleNamespace(id='live', created_at=123., state='organizing', cfg=validate({}),
            raw='原文', raw_preview='预览', text='', timings={}, text_processing={'candidate': '候选'}, delivery={}, attempts=[])
        row = active_view(session)
        row['text_processing']['candidate'] = '修改投影'
        self.assertEqual(session.text_processing['candidate'], '候选')
        self.assertEqual(row['raw'], '原文')

    def service(self, history):
        svc = object.__new__(Service)
        svc.history = history
        svc.core = SimpleNamespace(active=None, cfg=validate({}))
        return svc

    def test_trace_routes_list_get_are_read_only(self):
        with tempfile.TemporaryDirectory() as tmp, closing(History(Path(tmp))) as history:
            history.put({'id': 'one', 'created': time.time(), 'raw': '样本', 'text': '样本'})
            svc = self.service(history)
            before = history.db.total_changes
            result = svc.request({'action': 'trace.list'})
            self.assertTrue(result['ok'])
            self.assertEqual(result['result']['sessions'][0]['id'], 'one')
            result = svc.request({'action': 'trace.get', 'args': {'session_id': 'one'}})
            self.assertEqual(result['result']['raw'], '样本')
            self.assertEqual(history.db.total_changes, before)

    def test_receiver_rejects_missing_expired_or_undelivered(self):
        with tempfile.TemporaryDirectory() as tmp, closing(History(Path(tmp), enabled=False)) as history:
            svc = self.service(history)
            for sid, age, delivery in [('old', 181, {'status': 'paste_issued', 'input_text': '文字'}), ('pending', 0, {})]:
                history.put({'id': sid, 'created': time.time()-age, 'delivery': delivery})
            for sid in ['missing', 'old', 'pending']:
                self.assertFalse(svc.request({'action': 'trace.receiver', 'args': {'session_id': sid, 'text': '文字', 'input_type': 'insertFromPaste'}})['ok'])

    def test_receiver_persists_only_scoped_current_trial_observation(self):
        with tempfile.TemporaryDirectory() as tmp, closing(History(Path(tmp), enabled=False)) as history:
            history.put({'id': 'trial', 'created': time.time(), 'delivery': {'status': 'paste_issued', 'input_text': '文字'}})
            svc = self.service(history)
            result = svc.request({'action': 'trace.receiver', 'args': {'session_id': 'trial', 'text': '文字', 'input_type': 'insertFromPaste', 'surface': 'external'}})
            self.assertTrue(result['ok'])
            row = view(history.get('trial'))
            self.assertEqual(row['delivery']['receiver_observation']['surface'], 'speakmore_test_input')
            self.assertTrue(row['integrity']['receiver_equals_delivery'])
            self.assertEqual(history.db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0], 0)

    def test_cli_trace_preserves_database_and_missing_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); db = root/'history.sqlite3'
            cli.make_db(db, sessions=2, calls=1)
            before = hashlib.sha256(db.read_bytes()).hexdigest()
            result = cli.run_sm(['trace', 'list', '--json'], root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)['read_only'])
            result = cli.run_sm(['trace', 'get', '--session-id', 's0', '--json'], root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('actual_model_request', json.loads(result.stdout)['missing'])
            self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)

    def test_cli_gate_is_explicit_offline_evaluation(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = cli.run_sm(['trace', 'gate', '--raw', '100种', '--candidate', '一百种', '--json'], Path(tmp))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['scope'], 'offline_gate_evaluation')
            self.assertEqual(json.loads(result.stdout)['decision'], 'pass')

    def test_actual_core_records_gate_and_delivers_its_selection(self):
        h = fixtures.CoreTests(methodName='runTest'); h.setUp(); self.addCleanup(h.doCleanups)
        for policy, candidate, expected in [('equivalent', '一百种', '一百种'), ('strict', '一百种', '100种'), ('warn', '200种', '200种')]:
            with self.subTest(policy=policy), tempfile.TemporaryDirectory() as tmp:
                class Provider(fixtures.FakeProviders):
                    async def organize(self, session, raw): return candidate
                core, delivery = h.make_core(tmp, providers=Provider('100种'))
                core.cfg = validate({'engine': 'local', 'mode': 'organize', 'numeric_guard': policy,
                    'min_seconds': .05, 'history_enabled': False, 'polish_model': 'qwen3.7-flash-2026-07-15'})
                h.start(core); session = core.active; core.hotkey('stop', time.perf_counter())
                self.assertTrue(fixtures.wait_for(lambda: core.active is None))
                row = core.history.get(session.id)
                self.assertEqual(delivery.calls[0][1], expected)
                self.assertEqual(row['text_processing']['gate']['numeric_policy'], policy)
                self.assertEqual(row['delivery']['input_text'], expected)
                core.shutdown()


class InputTraceTests(unittest.IsolatedAsyncioTestCase):
    async def test_logged_model_request_matches_transport_and_usage_excludes_body(self):
        import httpx
        from vdict.text_repair import repair, MODEL
        metrics, seen = {}, []
        def respond(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, text='data: '+json.dumps({'choices': [{'delta': {'content': '保存日志'}, 'finish_reason': 'stop'}]})+'\n\n')
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            await repair(client, 'offline-secret', '宝存日志', 2, metrics=metrics)
        self.assertEqual(metrics['request_payload'], seen[0])
        self.assertEqual(metrics['request_payload']['model'], MODEL)
        self.assertNotIn('offline-secret', json.dumps(metrics))
        with tempfile.TemporaryDirectory() as tmp:
            history = History(Path(tmp), enabled=False)
            try:
                history.call({'id': 'req', **metrics})
                self.assertNotIn('宝存日志', json.dumps(history.usage(), ensure_ascii=False))
                self.assertNotIn('request_payload', json.dumps(history.usage()))
            finally: history.close()

    async def test_native_input_metadata_hashes_only_frames_fed_to_engine(self):
        session = fixtures.FakeSession(cfg=validate({'local_cloud_fallback': False, 'asr_context': '不应发送'}))
        session.release_signal = threading.Event(); session.release_signal.set()
        data = b'\x01\x00' * 1600
        session.audio.append(data); session.audio.finish()
        fed = []
        engine = SimpleNamespace(start=lambda: None, feed=fed.append, text=lambda: '', finish=lambda t: '本地文字', segments=lambda: [], stop=lambda: None)
        provider = Providers(lambda: None, lambda a: None)
        with patch.object(provider, '_local_engine', return_value=engine):
            self.assertEqual(await provider.local_stream(session, lambda *a: None), '本地文字')
        info = session.attempts[0]['input_info']
        self.assertEqual(fed, [data])
        self.assertEqual(info['pcm_sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual((info['pcm_bytes'], info['frames'], info['sample_rate']), (3200, 1, 16000))
        self.assertFalse(info['context_applied']); self.assertFalse(info['hotwords_applied'])
        self.assertTrue(info['started'])
        self.assertNotIn('不应发送', json.dumps(info, ensure_ascii=False))

    async def test_manual_candidate_requires_vad_and_failure(self):
        for speech in (True, False):
            provider = Providers(lambda: None, lambda a: None)
            session = fixtures.FakeSession()
            async def draft(s, preview, draft_only):
                s.draft_speech = speech
                return '候选'
            async def cloud(s, preview):
                raise TimeoutError()
            provider._local_stream_attempt = draft
            provider.stream = cloud
            with self.assertRaises(TimeoutError):
                await provider.message_with_local_draft(session, lambda *a: None)
            self.assertEqual(getattr(session, 'local_candidate', None), '候选' if speech else None)

    def test_recovery_requires_idle_and_has_budget(self):
        from vdict.health import Recovery
        policy = Recovery()
        self.assertEqual([policy.observe('hotkey', False, t, t != 10)
                          for t in (0,5,10,15,20,25,45,90,620)],
                         [False,False,False,True,False,True,True,False,True])

    def test_stats_missing_is_unknown(self):
        from vdict.health import stats
        with tempfile.TemporaryDirectory() as tmp:
            rows = [dict(created=time.time(), state='failed', timings=t)
                    for t in ({}, {'first_preview_ms':1200}, {'first_preview_ms':500})]
            result = stats(rows, Path(tmp), '24h')
            self.assertEqual(result['preview_over_1s'], .5)
            self.assertIsNone(result['health'])
            self.assertEqual(result['timings']['first_preview_ms']['n'], 2)

    async def test_cloud_does_not_wait_for_cold_or_failed_engine(self):
        for fail in (False, True):
            provider = Providers(lambda: None, lambda a: None)
            session = fixtures.FakeSession()
            gate = threading.Event()
            started = threading.Event()
            stopped = threading.Event()
            def start():
                started.set()
                if fail: raise RuntimeError()
                gate.wait(2)
            engine = SimpleNamespace(start=start, stop=stopped.set)
            async def cloud(s, preview):
                await asyncio.to_thread(started.wait, 1)
                preview('。', s.id)
                preview('旧', 'old')
                preview('新', s.id)
                return '定稿'
            provider.stream = cloud
            seen = []
            with patch.object(provider, '_local_engine', return_value=engine):
                try:
                    result = await asyncio.wait_for(provider.message_with_local_draft(
                        session, lambda text, sid: seen.append(text)), 1)
                    self.assertEqual((result, seen), ('定稿', ['新']))
                finally:
                    gate.set()
                self.assertTrue(await asyncio.to_thread(stopped.wait, 1))

    def test_upgrade_preserves_running_or_exited_state(self):
        from vdict import deployment as dep
        for running in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                exe = root / 'program' / 'SpeakMore.exe'
                installer = root / 'setup.exe'
                installer.write_bytes(b'fake')
                rows = [dict(Name=exe.name, ProcessId=1, ParentProcessId=0, ExecutablePath=str(exe)),
                        dict(Name='voicedict-core.exe', ProcessId=2, ParentProcessId=1,
                             ExecutablePath='core')] if running else []
                live = dict(pid=2, process_birth='123', active_session=None, hotkey_ready=True,
                            config=dict(mic_warm=False), health=dict(healthy=True, mic_open=False))
                with (patch.object(dep, 'installation', return_value=exe),
                      patch.object(dep, 'checked_package', return_value=(installer, {})),
                      patch.object(dep, 'processes', return_value=rows),
                      patch.object(dep, 'entry_status', return_value=dict(
                          consistent=True, shortcuts_consistent=True, installed_version=dep.__version__)),
                      patch.object(dep, 'sync_entries'), patch.object(dep, 'app_command') as stop,
                      patch.object(dep, 'elevated', return_value=False),
                      patch('vdict.control.request', return_value=dict(ok=True, result=dict(state='idle'))),
                      patch('vdict.runtime_status.verified_receipt', return_value=live if running else None),
                      patch.object(dep.subprocess, 'run', return_value=SimpleNamespace(returncode=0)),
                      patch.object(dep.subprocess, 'Popen') as launch, patch.object(dep.time, 'sleep'),
                      patch.object(dep, 'check', return_value=dict(ok=True, runtime=live))):
                    result = dep.install(root, root, root)
                    self.assertTrue(result['ok'])
                    self.assertEqual(stop.called, running)
                    self.assertEqual(launch.called, running)
                    self.assertEqual(result.get('restored', False), running)

    def test_hotkey_probe_detects_dead_or_unresponsive_pump(self):
        from vdict.native import HotkeyThread
        fake = SimpleNamespace(thread=SimpleNamespace(is_alive=lambda: False), thread_id=1,
                               diagnostics=lambda: dict(heartbeat_age_ms=15000))
        self.assertFalse(HotkeyThread.probe(fake))
        fake.thread.is_alive = lambda: True
        with patch('vdict.native.user32.PostThreadMessageW', return_value=True):
            self.assertFalse(HotkeyThread.probe(fake))

    def test_warm_conversion_stall_reaches_session_watchdog(self):
        from vdict.audio import WarmMicHandle
        now = time.perf_counter()
        handle = WarmMicHandle(SimpleNamespace(last_frame=now, last_conversion=now-3), None)
        self.assertLess(handle.last_frame, now-2)
