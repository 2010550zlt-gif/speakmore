"""Offline transport, billing and latency regressions. No paid calls."""
import asyncio
import json
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from validation.test_product import ASRServer, FakeSession, run_stream, sentence
from vdict.config import validate
from vdict.costs import estimate, pricing, reservation
from vdict.providers import Cancelled, FinishTimeout, Providers, ProtocolError, extract_text, sync_payload


class OptimizationTests(unittest.TestCase):
    def test_existing_qwen_receipts_parse_without_guessing(self):
        root = Path(__file__).resolve().parents[1]
        for path in sorted((root / 'bench').glob('asr-http-*.raw.json')):
            data = json.loads(path.read_text(encoding='utf-8'))
            if data.get('transcripts') or data.get('output', {}).get('choices') or data.get('output', {}).get('output', {}).get('sentence'):
                self.assertTrue(extract_text(data), path.name)
        with self.assertRaises(ProtocolError): extract_text({'output': {}})
        cfg = validate({'sync_model': 'qwen-audio-3.1-asr-flash'})
        self.assertIn('input_audio', sync_payload(cfg, 'data:audio/wav;base64,AA==')['input']['messages'][0]['content'][0])

    def test_cost_uses_receipt_tokens_and_reservation_covers_output(self):
        model = 'qwen-audio-3.1-asr-flash'
        usage = {'input_tokens': 4609, 'output_tokens': 570}
        self.assertAlmostEqual(estimate(model, usage)['estimate_cny'], .0052262, places=8)
        self.assertIsNone(estimate(model, {'input_tokens': 100})['estimate_cny'])
        self.assertIsNone(estimate('unknown-model', usage)['estimate_cny'])
        self.assertGreater(reservation(pricing()['models'][model], 5), 5 * .00002)
        self.assertAlmostEqual(estimate('fun-asr-realtime', {'duration': 3})['estimate_cny'], .00099)

    def test_long_audio_connection_failure_is_not_replayed(self):
        async def scenario():
            s = FakeSession(cfg=validate({'retries': 1, 'retry_max_seconds': .1}))
            s.audio.append(b'a' * 32000); s.audio.finish()
            server = ASRServer(results=[sentence('完成', 'a')], finish_failure=1)
            provider = Providers(lambda: 'key', lambda a: None)
            with self.assertRaises(ConnectionError): await run_stream(s, server, provider)
            await provider.shutdown()
            self.assertEqual(len(server.connections), 1)
            self.assertEqual(s.attempts[0]['retry_skipped'], 'long_audio')
        asyncio.run(scenario())

    def test_slow_final_result_does_not_trigger_duplicate_request(self):
        async def scenario():
            now = time.perf_counter()
            s = FakeSession(cfg=validate({'retries': 1}), released_at=now-2.1, deadline=now+.5)
            s.audio.append(b'a' * 3200); s.audio.finish()
            server = ASRServer(finished=False)
            provider = Providers(lambda: 'key', lambda a: None)
            async def delayed():
                while not server.connections or not server.connections[0].audio: await asyncio.sleep(.005)
                await asyncio.sleep(.05)
                ws = server.connections[0]
                ws.inbox.put_nowait(ws.event('result-generated', ws.task_id, sentence('完整结果', 'a')[1]))
                ws.inbox.put_nowait(ws.event('task-finished', ws.task_id))
            task = asyncio.create_task(delayed())
            self.assertEqual(await run_stream(s, server, provider), '完整结果')
            await task; await provider.shutdown()
            self.assertEqual(len(server.connections), 1)
        asyncio.run(scenario())

    def test_async_transcription_one_call_no_key_on_result_url(self):
        async def scenario():
            calls = []; records = []
            def transport(request):
                calls.append(request)
                if request.url.path.endswith('/transcription'):
                    return httpx.Response(200, json={'output': {'task_id': 'task'}})
                if request.url.path.endswith('/task'):
                    return httpx.Response(200, json={'output': {'task_status': 'SUCCEEDED', 'output': {'results': [{'transcription_url': 'https://results.example/result'}]}}})
                return httpx.Response(200, json={'transcripts': [{'text': 'Git 分支提交。'}], 'usage': {'input_tokens': 25, 'output_tokens': 5}})
            client = httpx.AsyncClient(transport=httpx.MockTransport(transport))
            s = FakeSession(cfg=validate({'sync_model': 'qwen-audio-3.1-asr-flash-filetrans'}))
            provider = Providers(lambda: 'test-key', records.append)
            with patch.object(provider, '_client', return_value=client):
                self.assertEqual(await provider.sync(s), 'Git 分支提交。')
            await client.aclose()
            self.assertEqual(len(calls), 3)
            self.assertNotIn('authorization', calls[-1].headers)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]['cost_basis'], 'receipt_tokens')
        asyncio.run(scenario())

    def test_async_polling_uses_one_deadline_and_cancellation(self):
        async def scenario():
            def transport(request):
                return httpx.Response(200, json={'output': {'task_id': 'task', 'task_status': 'RUNNING'}})
            client = httpx.AsyncClient(transport=httpx.MockTransport(transport))
            provider = Providers(lambda: 'key', lambda a: None)
            s = FakeSession(cfg=validate({'sync_model': 'qwen-audio-3.1-asr-flash-filetrans', 'finish_timeout': .03}))
            started = time.perf_counter()
            with patch.object(provider, '_client', return_value=client):
                with self.assertRaises(FinishTimeout): await provider.sync(s)
                self.assertLess(time.perf_counter()-started, .3)
                s.cancel.set()
                with self.assertRaises(Cancelled): await provider.sync(s)
            await client.aclose()
            self.assertEqual([a['status'] for a in s.attempts], ['failed', 'cancelled'])
        asyncio.run(scenario())

    def test_http_timeout_is_total_and_pool_is_reused(self):
        async def scenario():
            records = []
            async def transport(request):
                await asyncio.sleep(.2)
                return httpx.Response(200, json={})
            provider = Providers(lambda: 'key', records.append)
            client = httpx.AsyncClient(transport=httpx.MockTransport(transport))
            s = FakeSession()
            with patch.object(provider, '_client', return_value=client):
                with self.assertRaises(RuntimeError):
                    await provider.request(s, 'asr', {'model': 'qwen-audio-3.1-asr-flash'}, '/test', .02)
            await client.aclose()
            self.assertEqual(records[0]['status'], 'failed')
            self.assertIsNone(records[0]['estimate_cny'])
            # Pool identity must not depend on the host's proxy environment or registry.
            with patch('httpx._client.get_environment_proxies', return_value={}):
                self.assertIs(provider._client(), provider._client())
            await provider.shutdown()
        asyncio.run(scenario())
