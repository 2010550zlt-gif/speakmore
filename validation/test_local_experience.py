"""Offline invariants for live local dictation; real acoustics are checked separately."""
import asyncio
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from vdict.config import validate
from vdict.local_stream import LocalStreamEngine, SenseVoiceBackend, SpeechSegment, refinement_issue
from vdict.providers import Providers
from validation.test_product import FakeLocalBackend, FakeSession


class LiveExperienceTests(unittest.TestCase):
    def engine(self, backend, refiner=None, **changes):
        cfg = validate({'local_interim_interval': .3, **changes})
        return LocalStreamEngine(cfg, backend=backend, refiner=refiner)

    def test_vad_receives_full_windows_and_flush_pads_tail(self):
        backend = object.__new__(SenseVoiceBackend)
        windows = []
        backend.vad = SimpleNamespace(accept_waveform=lambda x: windows.append(x), flush=lambda: None,
                                      is_speech_detected=lambda: False)
        backend._vad_pending = []
        backend._vad_windows = backend._speech_windows = 0
        backend.accept([.1] * 1600)
        backend.accept([.2] * 1600)
        self.assertEqual([len(x) for x in windows], [512] * 6)
        self.assertEqual(len(backend._vad_pending), 128)
        backend.flush()
        self.assertEqual(len(windows[-1]), 512)
        self.assertEqual(windows[-1][:128], [.2] * 128)
        self.assertEqual(windows[-1][128:], [0.] * 384)

    def test_closed_segment_keeps_following_audio_for_tail(self):
        class Backend(FakeLocalBackend):
            def __init__(self): super().__init__([SpeechSegment(0, [.1] * 800)])
            def decode(self, samples): return str(len(samples)) + '|'
        engine = self.engine(Backend())
        engine.start(); engine.feed(b'\x01\x00' * 1600)
        self.assertEqual(engine.finish(2), '800|800|')

    def test_segment_absolute_offset_accounts_for_silence(self):
        class Backend(FakeLocalBackend):
            def __init__(self): super().__init__([SpeechSegment(300, [.1] * 500)])
            def decode(self, samples): return str(len(samples)) + '|'
        engine = self.engine(Backend())
        engine.start(); engine.feed(b'\x01\x00' * 1600)
        self.assertEqual(engine.finish(2), '500|800|')

    def test_decode_exception_is_reported_instead_of_partial_success(self):
        class Backend(FakeLocalBackend):
            def decode(self, samples): raise ValueError('decode failed')
        engine = self.engine(Backend([[.1] * 100]))
        engine.start(); engine.feed(b'\x01\x00' * 1600)
        with self.assertRaisesRegex(RuntimeError, '解码线程失败'): engine.finish(2)
        engine.stop()

    def test_finish_timeout_does_not_return_incomplete_text(self):
        entered, release = threading.Event(), threading.Event()
        class Backend(FakeLocalBackend):
            def decode(self, samples):
                entered.set(); release.wait(2); return '完整文本'
        engine = self.engine(Backend([[.1] * 100]))
        engine.start(); engine.feed(b'\x01\x00' * 1600)
        self.assertTrue(entered.wait(1))
        try:
            with self.assertRaises(TimeoutError): engine.finish(.01)
        finally: release.set(); engine.stop()

    def test_refiner_receives_audio_and_updates_final_once(self):
        seen = []
        refiner = SimpleNamespace(decode=lambda samples: seen.append(samples) or '本地复核定稿')
        engine = self.engine(FakeLocalBackend([[.2] * 32000]), refiner, local_refine=True)
        engine.start(); engine.feed(b'\x01\x00' * 32000)
        self.assertEqual(engine.finish(2), '本地复核定稿')
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0], [.2] * 32000)
        self.assertEqual(engine.diagnostics()['segments'][0]['primary'], '片段')

    def test_failed_or_empty_refinement_preserves_primary(self):
        def fail(samples): raise RuntimeError('offline failure')
        for decode in [fail, lambda samples: '']:
            engine = self.engine(FakeLocalBackend([[.2] * 32000]), SimpleNamespace(decode=decode), local_refine=True)
            engine.start(); engine.feed(b'\x01\x00' * 32000)
            self.assertEqual(engine.finish(2), '片段')
            self.assertNotEqual(engine.diagnostics()['segments'][0]['refine_status'], 'complete')

    def test_refinement_keeps_primary_preview_during_slow_decode(self):
        entered, release = threading.Event(), threading.Event()
        def decode(samples): entered.set(); release.wait(2); return '复核'
        engine = self.engine(FakeLocalBackend([[.2] * 32000]), SimpleNamespace(decode=decode), local_refine=True)
        engine.start(); engine.feed(b'\x01\x00' * 32000)
        self.assertTrue(entered.wait(1))
        try: self.assertEqual(engine.text(), '片段')
        finally: release.set()
        self.assertEqual(engine.finish(2), '复核')

    def test_no_speech_does_not_decode_silence(self):
        class Backend(FakeLocalBackend):
            def speech_active(self): return False
            def decode(self, samples): raise AssertionError('silent audio decoded')
        engine = self.engine(Backend())
        engine.start(); engine.feed(b'\x00\x00' * 16000)
        time.sleep(.35)
        self.assertEqual(engine.finish(2), '')

    def test_model_language_and_preview_settings_invalidate_cached_engine(self):
        provider = Providers(lambda: None, lambda a: None)
        cfg = validate({})
        first = provider._local_engine(cfg)
        self.assertIs(first, provider._local_engine(cfg))
        for change in [{'language': 'en'}, {'local_interim_interval': .6}, {'local_refine': True}]:
            self.assertIsNot(first, provider._local_engine(validate({**cfg, **change})))

    def test_provider_notices_worker_failure_before_release(self):
        class Engine:
            def start(self): pass
            def feed(self, pcm): pass
            def text(self): raise RuntimeError('worker failed')
            def stop(self): pass
        async def scenario():
            session = FakeSession(cfg=validate({'local_cloud_fallback': False}))
            session.release_signal = threading.Event()
            session.audio.append(b'\x01\x00' * 100)
            provider = Providers(lambda: None, lambda a: None)
            with patch.object(provider, '_local_engine', return_value=Engine()):
                with self.assertRaisesRegex(RuntimeError, '本地流式识别失败'):
                    await asyncio.wait_for(provider.local_stream(session, lambda *a: None), .5)
            self.assertEqual(session.attempts[0]['status'], 'failed')
            self.assertEqual(session.audio.sinks, set())
        asyncio.run(scenario())

    def test_refine_switch_rejects_non_boolean(self):
        with self.assertRaises(ValueError): validate({'local_refine': 'yes'})

    def test_refinement_protects_numbers_negations_and_english(self):
        for primary, candidate in [('预算100元', '预算1000元'), ('没有来过', '来过'),
                                   ('two hours later', '两小时以后')]:
            self.assertIsNotNone(refinement_issue(primary, candidate))
        self.assertIsNone(refinement_issue('预算100元，不是200元', '预算100元，不是200元。'))

    def test_short_utterance_is_not_replaced(self):
        def decode(samples): raise AssertionError('short segment refined')
        engine = self.engine(FakeLocalBackend([[.2] * 16000]), SimpleNamespace(decode=decode), local_refine=True)
        engine.start(); engine.feed(b'\x01\x00' * 16000)
        self.assertEqual(engine.finish(2), '片段')
        self.assertEqual(engine.diagnostics()['segments'][0]['refine_status'], 'skipped_short')

    def test_background_refinement_keeps_later_primary_segments_visible(self):
        entered, release = threading.Event(), threading.Event()
        def decode(samples): entered.set(); release.wait(2); return '复核'
        engine = self.engine(FakeLocalBackend([[.2] * 32000, [.1] * 32000]),
                             SimpleNamespace(decode=decode), local_refine=True)
        engine.start(); engine.feed(b'\x01\x00' * 64000)
        self.assertTrue(entered.wait(1))
        try:
            deadline = time.perf_counter()+1
            while engine.segments() < 2 and time.perf_counter() < deadline: time.sleep(.01)
            self.assertEqual(engine.text(), '片段片段')
        finally: release.set()
        self.assertEqual(engine.finish(2), '复核复核')

    def test_loading_passes_configured_language(self):
        engine = LocalStreamEngine(validate({'language': 'zh'}))
        with patch('vdict.local_stream.SenseVoiceBackend', return_value=FakeLocalBackend()) as factory:
            engine.load()
        self.assertEqual(factory.call_args.kwargs['language'], 'zh')

    def test_native_failure_waits_for_release_and_keeps_complete_audio(self):
        async def scenario():
            session = FakeSession(cfg=validate({}))
            session.release_signal = threading.Event()
            session.notify = lambda event: None
            session.audio.append(b'\x01\x00' * 100)
            provider = Providers(lambda: None, lambda a: None)
            async def fail(*args): raise RuntimeError('offline decoder failure')
            seen = []
            async def cloud(s): seen.append(s.audio.pcm()); return '回退结果'
            with patch.object(provider, '_local_stream_attempt', side_effect=fail), patch.object(provider, 'sync', side_effect=cloud):
                task = asyncio.create_task(provider.local_stream(session, lambda *a: None))
                await asyncio.sleep(.03)
                self.assertFalse(task.done()); self.assertEqual(seen, [])
                session.audio.append(b'\x02\x00' * 100)
                session.release_signal.set()
                self.assertEqual(await task, '回退结果')
                self.assertEqual(seen, [b'\x01\x00' * 100 + b'\x02\x00' * 100])
        asyncio.run(scenario())

    def test_native_cancel_never_falls_back(self):
        async def scenario():
            from vdict.providers import Cancelled
            session = FakeSession(cfg=validate({}))
            session.release_signal = threading.Event()
            provider = Providers(lambda: None, lambda a: None)
            async def fail(*args): raise RuntimeError('offline failure')
            async def cloud(*args): raise AssertionError('cancelled audio uploaded')
            with patch.object(provider, '_local_stream_attempt', side_effect=fail), patch.object(provider, 'sync', side_effect=cloud):
                task = asyncio.create_task(provider.local_stream(session, lambda *a: None))
                await asyncio.sleep(.03); session.cancel.set()
                with self.assertRaises(Cancelled): await task
        asyncio.run(scenario())

    def test_native_bad_text_falls_back_and_healthy_text_stays_local(self):
        async def scenario():
            session = FakeSession(cfg=validate({}))
            session.release_signal = threading.Event(); session.release_signal.set()
            events = []; session.notify = events.append
            provider = Providers(lambda: None, lambda a: None)
            async def cloud(*args): return '云端结果'
            with patch.object(provider, '_local_stream_attempt', return_value='正常本地文字'), patch.object(provider, 'sync', side_effect=AssertionError('healthy audio uploaded')):
                self.assertEqual(await provider.local_stream(session, lambda *a: None), '正常本地文字')
            with patch.object(provider, '_local_stream_attempt', return_value='。。。'), patch.object(provider, 'sync', side_effect=cloud):
                self.assertEqual(await provider.local_stream(session, lambda *a: None), '云端结果')
            self.assertEqual(events[0]['reason'], 'no_text')
        asyncio.run(scenario())

    def test_failed_start_unsubscribes_and_records_attempt(self):
        async def scenario():
            session = FakeSession(cfg=validate({'local_cloud_fallback': False}))
            provider = Providers(lambda: None, lambda a: None)
            def fail(): raise RuntimeError('missing model')
            engine = SimpleNamespace(start=fail, stop=lambda: None)
            with patch.object(provider, '_local_engine', return_value=engine):
                with self.assertRaises(RuntimeError): await provider.local_stream(session, lambda *a: None)
            self.assertEqual(session.audio.sinks, set())
            self.assertEqual(session.attempts[0]['status'], 'failed')
        asyncio.run(scenario())

    def recovery_backend(self, result=None):
        class Backend(FakeLocalBackend):
            def speech_active(self): return False
            def decode_result(self, samples):
                return result or {'text': '环境中播放的人声。', 'event': '<|Speech|>'}
        return Backend()

    def test_empty_vad_recovers_raw_context_only_after_release(self):
        backend = self.recovery_backend()
        engine = self.engine(backend)
        with patch.object(backend, 'decode_result', wraps=backend.decode_result) as decode:
            engine.start(); engine.feed(b'\x00\x08' * 32000)
            time.sleep(.05)
            decode.assert_not_called()
            self.assertEqual(engine.finish(2), '环境中播放的人声。')
            self.assertEqual(len(decode.call_args.args[0]), 32000)
        self.assertEqual(engine.diagnostics()['empty_recovery']['status'], 'accepted')

    def test_empty_recovery_never_decodes_silence(self):
        backend = self.recovery_backend()
        engine = self.engine(backend)
        with patch.object(backend, 'decode_result', side_effect=AssertionError('silence decoded')):
            engine.start(); engine.feed(b'\x00\x00' * 32000)
            self.assertEqual(engine.finish(2), '')
        self.assertEqual(engine.diagnostics()['empty_recovery']['chunks'][0]['status'], 'low_signal')

    def test_empty_recovery_rejects_music_event_and_punctuation(self):
        for result in ({'text': '幻觉文字', 'event': '<|BGM|>'},
                       {'text': '。', 'event': '<|Speech|>'}):
            engine = self.engine(self.recovery_backend(result))
            engine.start(); engine.feed(b'\x00\x08' * 32000)
            self.assertEqual(engine.finish(2), '')
            self.assertEqual(engine.diagnostics()['empty_recovery']['status'], 'no_usable_text')

    def test_empty_recovery_resets_between_three_sessions(self):
        engine = self.engine(self.recovery_backend())
        for pcm, expected in [(b'\x00\x08', '环境中播放的人声。'), (b'\x00\x00', ''),
                              (b'\x00\x08', '环境中播放的人声。')]:
            engine.start(); engine.feed(pcm * 32000)
            self.assertEqual(engine.finish(2), expected)

    def test_cancel_during_empty_recovery_does_not_publish(self):
        entered, release = threading.Event(), threading.Event()
        backend = self.recovery_backend()
        def decode(samples):
            entered.set(); release.wait(2)
            return {'text': '禁止投递', 'event': '<|Speech|>'}
        backend.decode_result = decode
        engine = self.engine(backend)
        engine.start(); engine.feed(b'\x00\x08' * 32000)
        engine._queue.put(__import__('vdict.local_stream', fromlist=['_STOP'])._STOP)
        self.assertTrue(entered.wait(1))
        engine._abort.set(); release.set(); engine.stop()
        self.assertEqual(engine.text(), '')

    def test_empty_recovery_limits_each_decode_to_fifteen_seconds(self):
        backend = self.recovery_backend()
        engine = self.engine(backend)
        with patch.object(backend, 'decode_result', wraps=backend.decode_result) as decode:
            engine.start(); engine.feed(b'\x00\x08' * (16000 * 31))
            self.assertTrue(engine.finish(3))
            self.assertEqual([len(call.args[0]) for call in decode.call_args_list], [240000, 240000, 16000])

    def test_normal_final_never_uses_empty_recovery(self):
        backend = self.recovery_backend()
        backend.segments = [[.1] * 1000]
        engine = self.engine(backend)
        with patch.object(backend, 'decode_result', side_effect=AssertionError('healthy final replaced')):
            engine.start(); engine.feed(b'\x00\x08' * 32000)
            self.assertEqual(engine.finish(2), '片段')

    def test_no_speech_keeps_failure_diagnostics_in_attempt(self):
        from vdict.providers import NoSpeech
        async def scenario():
            session = FakeSession(cfg=validate({'local_cloud_fallback': False}))
            session.audio.append(b'\x00\x00' * 32000); session.audio.finish()
            engine = self.engine(self.recovery_backend())
            provider = Providers(lambda: None, lambda a: None)
            with patch.object(provider, '_local_engine', return_value=engine):
                with self.assertRaises(NoSpeech): await provider.local_stream(session, lambda *a: None)
            attempt = session.attempts[0]
            self.assertEqual(attempt['status'], 'no_speech')
            self.assertEqual(attempt['local_diagnostics']['empty_recovery']['status'], 'no_usable_text')
        asyncio.run(scenario())

