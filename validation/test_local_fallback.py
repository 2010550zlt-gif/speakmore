"""Offline fault injection through real local/sync providers; no external transport."""
from __future__ import annotations

import asyncio
import base64
import copy
import contextlib
import io
import json
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import httpx
from vdict.config import validate
from vdict.core import Core
from vdict.providers import Cancelled, Providers, ProtocolError, local_quality_issue
from validation.local_integration import MemoryHistory
from validation.test_product import FakeSession, FakeMic, Delivery, wait_for


class LocalFallbackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        key = Path(self.tmp.name) / 'key.txt'
        key.write_text('offline-local-secret', encoding='utf-8')
        self.cfg = validate({'local_api_key_file': str(key), 'warm': False})
        self.content = '本地识别成功'
        self.local_error = None
        self.local_status = 200
        self.local_body = None
        self.local_delay = 0
        self.cloud_error = None
        self.cloud_delay = 0
        self.cloud_text = '云端回退成功'
        self.local_requests, self.cloud_requests, self.records, self.events = [], [], [], []
        self.keys = 0
        owner = self

        class LocalClient:
            def __init__(self, **kwargs):
                owner.client_options = kwargs
                assert kwargs['trust_env'] is False
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def post(self, url, **kwargs):
                owner.local_requests.append((url, kwargs))
                if owner.local_delay: await asyncio.sleep(owner.local_delay)
                if owner.local_error: raise owner.local_error
                body = owner.local_body if owner.local_body is not None else {
                    'choices': [{'finish_reason': 'stop', 'message': {'content': owner.content}}]}
                return httpx.Response(owner.local_status, request=httpx.Request('POST', url), json=body)

        class CloudClient:
            async def post(self, url, **kwargs):
                owner.cloud_requests.append((url, kwargs))
                if owner.cloud_delay: await asyncio.sleep(owner.cloud_delay)
                if owner.cloud_error: raise owner.cloud_error
                return httpx.Response(200, request=httpx.Request('POST', url), json={
                    'output': {'choices': [{'message': {'content': owner.cloud_text}}]},
                    'usage': {'audio_seconds': 1}})

        self.client_patch = patch('vdict.providers.httpx.AsyncClient', LocalClient)
        self.client_patch.start(); self.addCleanup(self.client_patch.stop)
        self.cloud_patch = patch.object(Providers, '_client', lambda _: CloudClient())
        self.cloud_patch.start(); self.addCleanup(self.cloud_patch.stop)
        self.provider = Providers(self.key, lambda a: self.records.append(copy.deepcopy(a)))
        self.session = FakeSession(cfg=self.cfg, released_at=time.perf_counter())
        self.session.audio.append(b'\x01\x00' * 16000)
        self.session.audio.finish()
        self.session.deadline = time.perf_counter() + self.cfg['local_finish_timeout']

    def key(self):
        self.keys += 1
        return 'offline-cloud-secret'

    async def recognize(self):
        return await self.provider.local_first(self.session, self.events.append)

    def assert_fallback(self, reason):
        self.assertEqual(len(self.local_requests), 1)
        self.assertEqual(len(self.cloud_requests), 1)
        self.assertEqual(self.keys, 1)
        self.assertEqual(self.events, [reason])
        cloud = self.records[-1]
        self.assertEqual(cloud['fallback_from'], 'local')
        self.assertEqual(cloud['fallback_reason'], reason)
        serialized = json.dumps(self.records)
        self.assertNotIn('secret', serialized)
        self.assertNotIn('base64', serialized)

    async def test_healthy_local_never_reads_cloud_key(self):
        self.assertEqual(await self.recognize(), self.content)
        self.assertEqual((len(self.cloud_requests), self.keys, self.events), (0, 0, []))
        self.assertEqual(self.records[0]['estimate_cny'], 0)

    async def test_connection_refused_falls_back_once(self):
        self.local_error = ConnectionRefusedError()
        self.assertEqual(await self.recognize(), self.cloud_text)
        self.assert_fallback('local_unavailable')

    async def test_auth_failure_falls_back(self):
        self.local_status = 401
        self.assertEqual(await self.recognize(), self.cloud_text)
        self.assert_fallback('local_unavailable')

    async def test_missing_local_key_falls_back_without_leaking_path_or_key(self):
        Path(self.cfg['local_api_key_file']).unlink()
        self.assertEqual(await self.recognize(), self.cloud_text)
        self.assertEqual(self.local_requests, [])
        self.assertEqual(len(self.cloud_requests), 1)
        self.assertEqual(self.events, ['local_unavailable'])
        self.assertNotIn('secret', json.dumps(self.records))

    async def test_cloud_timeout_is_bounded_and_does_not_retry(self):
        self.local_error = ConnectionRefusedError()
        self.cloud_delay = 1
        self.session.cfg['finish_timeout'] = .02
        started = time.perf_counter()
        with self.assertRaises(RuntimeError): await self.recognize()
        self.assertLess(time.perf_counter() - started, .5)
        self.assert_fallback('local_unavailable')
        self.assertEqual(self.records[-1]['status'], 'failed')

    async def test_cloud_empty_output_is_not_delivered(self):
        self.local_error = ConnectionRefusedError(); self.cloud_text = ''
        events, history, delivery = [], MemoryHistory(), Delivery('offline-target')
        with patch('vdict.core.Microphone', FakeMic):
            core = Core({**self.cfg, 'engine': 'local-http'}, self.key, history, events.append, delivery)
            try:
                core._start(time.perf_counter()); session = core.active
                core._stop(time.perf_counter())
                self.assertTrue(await asyncio.to_thread(wait_for, lambda: core.active is None))
                self.assertEqual(session.state, 'failed')
                self.assertEqual(delivery.calls, [])
                self.assertFalse(any(e['type'] == 'result' for e in events))
            finally: core.shutdown()

    async def test_malformed_response_falls_back(self):
        self.local_body = {'unexpected': 'response'}
        self.assertEqual(await self.recognize(), self.cloud_text)
        self.assert_fallback('local_unavailable')

    async def test_truncated_response_falls_back(self):
        self.local_body = {'choices': [{'finish_reason': 'length', 'message': {'content': '半句话'}}]}
        self.assertEqual(await self.recognize(), self.cloud_text)
        self.assert_fallback('local_unavailable')

    async def test_timeout_gives_cloud_fresh_bounded_deadline(self):
        self.session.deadline = time.perf_counter() + .02
        self.local_delay = .2
        self.assertEqual(await self.recognize(), self.cloud_text)
        self.assert_fallback('timeout')
        self.assertGreater(self.session.deadline - time.perf_counter(), 7)
        self.assertLessEqual(self.cloud_requests[0][1]['timeout'], 8)
        self.assertEqual(self.records[0]['status'], 'failed')

    async def test_empty_output_falls_back_with_durable_reason(self):
        self.content = ' '
        self.assertEqual(await self.recognize(), self.cloud_text)
        self.assert_fallback('empty')
        self.assertEqual(self.records[0]['quality_issue'], 'empty')
        self.assertEqual(self.records[0]['status'], 'failed')

    async def test_punctuation_output_falls_back(self):
        self.content = '，。！？'
        self.assertEqual(await self.recognize(), self.cloud_text)
        self.assert_fallback('no_text')

    async def test_repetition_falls_back(self):
        self.content = '这是一句重复内容' * 6
        self.assertEqual(await self.recognize(), self.cloud_text)
        self.assert_fallback('repetition')

    async def test_invalid_tokens_fall_back(self):
        self.content = '你好<|im_end|>'
        self.assertEqual(await self.recognize(), self.cloud_text)
        self.assert_fallback('invalid_tokens')

    async def test_implausibly_long_output_falls_back(self):
        self.content = ''.join(chr(0x4e00 + i) for i in range(90))
        self.assertEqual(await self.recognize(), self.cloud_text)
        self.assert_fallback('implausible_length')

    async def test_mixed_language_numbers_and_normal_errors_stay_local(self):
        for text in ['明天15:30部署 SpeakMore v2.1，预算100元。', '不对，不对，改到星期五。', '语音识别普通错字无法自动知道']:
            with self.subTest(text=text): self.assertIsNone(local_quality_issue(text, 5))
        self.content = 'language Chinese<asr_text>明天部署 SpeakMore v2.1'
        self.assertEqual(await self.recognize(), '明天部署 SpeakMore v2.1')
        self.assertEqual(self.keys, 0)

    async def test_disabled_fallback_never_uploads_on_failure_or_bad_quality(self):
        self.session.cfg['local_cloud_fallback'] = False
        for error, text in [(ConnectionRefusedError(), '你好'), (None, '')]:
            self.local_error, self.content = error, text
            with self.assertRaises((RuntimeError, ProtocolError)): await self.recognize()
        self.assertEqual((self.keys, len(self.cloud_requests)), (0, 0))

    async def test_cancel_before_local_does_not_request(self):
        self.session.cancel.set()
        with self.assertRaises(Cancelled): await self.recognize()
        self.assertEqual(self.local_requests + self.cloud_requests, [])

    async def test_cancel_during_local_does_not_fallback(self):
        self.local_delay = 1
        task = asyncio.create_task(self.recognize())
        await asyncio.sleep(.02)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(self.records[0]['status'], 'cancelled')
        self.assertEqual(self.cloud_requests, [])

    async def test_cancel_at_transition_blocks_upload(self):
        self.local_error = ConnectionRefusedError()
        with self.assertRaises(Cancelled):
            await self.provider.local_first(self.session, lambda _: self.session.cancel.set())
        self.assertEqual((self.keys, len(self.cloud_requests)), (0, 0))

    async def test_cancel_during_cloud_is_recorded_without_retry(self):
        self.local_error = ConnectionRefusedError(); self.cloud_delay = 1
        task = asyncio.create_task(self.recognize())
        for _ in range(40):
            if self.cloud_requests: break
            await asyncio.sleep(.005)
        self.assertEqual(len(self.cloud_requests), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(self.records[-1]['status'], 'cancelled')
        self.assert_fallback('local_unavailable')

    async def test_fallback_reuses_identical_pcm_and_cloud_failure_does_not_retry(self):
        self.local_error = ConnectionRefusedError()
        self.cloud_error = ConnectionError('offline')
        with self.assertRaises(RuntimeError): await self.recognize()
        self.assert_fallback('local_unavailable')
        local_pcm = self.local_requests[0][1]['json']['messages'][0]['content'][1]['input_audio']['data']
        cloud_pcm = self.cloud_requests[0][1]['json']['input']['messages'][0]['content'][0]['audio'].split(',', 1)[1]
        for data in [local_pcm, cloud_pcm]:
            with wave.open(io.BytesIO(base64.b64decode(data)), 'rb') as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), self.session.audio.pcm())

    async def test_real_core_fallback_delivers_once_and_failure_delivers_nothing(self):
        for fail in [False, True]:
            self.local_error = ConnectionRefusedError()
            self.cloud_error = ConnectionError() if fail else None
            events, history, delivery = [], MemoryHistory(), Delivery('offline-target')
            with patch('vdict.core.Microphone', FakeMic):
                core = Core({**self.cfg, 'engine': 'local-http'}, self.key, history, events.append, delivery)
                try:
                    core._start(time.perf_counter()); session = core.active
                    self.assertEqual(session.attempts, [])
                    core._stop(time.perf_counter())
                    self.assertTrue(await asyncio.to_thread(wait_for, lambda: core.active is None))
                    self.assertEqual(len(delivery.calls), 0 if fail else 1)
                    self.assertEqual(sum(e['type'] == 'result' for e in events), 0 if fail else 1)
                    self.assertEqual(sum(e['type'] == 'complete' for e in events), 1)
                    self.assertEqual(sum(e['type'] == 'asr_fallback' for e in events), 1)
                    self.assertEqual(session.state, 'failed' if fail else 'delivered')
                    self.assertEqual(history.calls[-1]['fallback_from'], 'local')
                finally: core.shutdown()

    async def test_default_local_and_switch_validation(self):
        self.assertEqual(validate({})['engine'], 'stream')
        self.assertEqual(validate({})['stream_model'], 'qwen-audio-3.1-asr-flash-message')
        self.assertTrue(validate({})['local_cloud_fallback'])
        with self.assertRaises(ValueError): validate({'local_cloud_fallback': 'yes'})

    async def test_cli_configure_preserves_original_config_and_history(self):
        import sm
        root = Path(self.tmp.name)
        raw = json.dumps({'engine': 'stream', 'asr_context': '保留这个术语'})
        (root / 'config.json').write_text(raw, encoding='utf-8')
        (root / 'history.sqlite3').write_bytes(b'untouched corrupt fixture')
        with patch.object(sm, 'DATA_ROOT', root), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(sm.main(['local', 'configure']), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(Path(result['backup']).read_text(encoding='utf-8'), raw)
        config = json.loads((root / 'config.json').read_text(encoding='utf-8'))
        self.assertEqual(config['engine'], 'local')
        self.assertTrue(config['local_cloud_fallback'])
        self.assertEqual(config['asr_context'], '保留这个术语')
        self.assertEqual((root / 'history.sqlite3').read_bytes(), b'untouched corrupt fixture')
        self.assertTrue(result['restart_required'])

    async def test_cli_rejects_invalid_sample_count_before_network(self):
        import sm
        root = Path(self.tmp.name)
        for limit in ['0', '41']:
            with patch.object(sm, 'DATA_ROOT', root), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(sm.main(['local', 'test', '--limit', limit]), 2)
        self.assertEqual(self.local_requests + self.cloud_requests, [])

    async def test_cli_local_test_routes_to_cloud_blocked_runner(self):
        import sm
        root = Path(self.tmp.name)
        with patch.object(sm, 'DATA_ROOT', root), patch('validation.local_integration.run_local', return_value=0) as runner:
            self.assertEqual(sm.main(['local', 'test', '--engine', 'local', '--limit', '2']), 0)
        args, config = runner.call_args.args
        self.assertEqual(args.limit, 2)
        self.assertEqual(config['engine'], 'local')

