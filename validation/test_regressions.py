from __future__ import annotations
import asyncio
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.server import serve

from vdict.audio import AudioBuffer, Converter
from vdict.config import Config, DEFAULTS, validate
from vdict.providers import ProtocolError, check_pong, event
from vdict.storage import History
from vdict.core import Core
from vdict.native import ClipboardManager


class RegressionTests(unittest.TestCase):
    def test_audio_subscription_atomic_at_append_boundary(self):
        b=AudioBuffer(1); b.append(b'old')
        snap,q=b.subscribe(); b.append(b'new')
        self.assertEqual(b''.join(x.pcm for x in snap),b'old')
        next_frame=q.get_nowait()
        self.assertEqual(next_frame.pcm,b'new')
        self.assertGreater(next_frame.sequence,snap[-1].sequence)

    def test_resample_stereo_44100_streaming(self):
        import numpy as np
        c=Converter(44100,2); t=np.arange(4410,dtype=np.float32)/44100
        a=np.column_stack((np.sin(t*440*6.28),np.sin(t*440*6.28)))
        chunks=[c.convert(x) for x in np.array_split(a,7)]; chunks.append(c.convert(np.empty((0,2)),last=True))
        self.assertTrue(1550 <= len(b''.join(chunks))//2 <= 1650)

    def test_actual_websockets_ping_pong(self):
        async def scenario():
            async def handler(ws):
                async for _ in ws: pass
            async with serve(handler, '127.0.0.1', 0) as server:
                port=server.sockets[0].getsockname()[1]
                import websockets
                async with websockets.connect(f'ws://127.0.0.1:{port}',ping_interval=None) as ws:
                    await check_pong(ws,.5)
        asyncio.run(scenario())

    def test_mismatched_task_id_fails(self):
        with self.assertRaises(ProtocolError): event(json.dumps({'header':{'event':'task-finished','task_id':'other'}}),'expected')

    def test_live_mode_rejected_and_legacy_polish_migrates(self):
        with self.assertRaises(ValueError): validate({'commit':'live'})
        self.assertEqual(validate({'polish':True})['mode'],'organize')

    def test_legacy_config_is_backed_up_before_migration(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'new'; legacy=Path(d)/'old.json'; legacy.write_text(json.dumps({'trigger':'hold','polish':False}))
            c=Config(root,legacy)
            self.assertTrue((root/'legacy-config.backup.json').exists()); self.assertEqual(c.values['mode'],'quick')

    def test_usage_unknown_is_not_zero_and_history_off_keeps_memory_only(self):
        with tempfile.TemporaryDirectory() as d:
            h=History(Path(d),enabled=False)
            h.put({'id':'x','raw':'secret','text':'secret'})
            h.call({'id':'a','session_id':'x','model':'m','kind':'asr','usage':None,'status':'complete'})
            self.assertEqual(h.get('x')['text'],'secret'); self.assertEqual(h.usage()['unknown_usage'],1)
            h.close()

    def test_cancelled_session_cannot_finish_over_new_session(self):
        class Mic:
            def __init__(self,cfg,audio): self.error=None
            def start(self): pass
            def stop(self): pass
        class Provider:
            def __init__(self,key,call): self.count=0
            async def stream(self,s,preview):
                self.count+=1
                if self.count==1: await asyncio.sleep(.12); return 'old'
                await asyncio.Future()
            async def shutdown(self): pass
        with tempfile.TemporaryDirectory() as d, patch('vdict.core.Microphone',Mic):
            history=History(Path(d),enabled=False); core=Core({**DEFAULTS,'engine':'stream'},object(),history,provider_factory=Provider)
            try:
                core._start(time.perf_counter()); first=core.active
                time.sleep(.02); core._cancel(first)
                core._start(time.perf_counter()); second=core.active
                time.sleep(.15)
                self.assertIs(core.active,second); self.assertEqual(second.state,'recording'); self.assertEqual(second.text,'')
            finally: core.shutdown()

    def test_recording_watchdog_ends_session_without_sending_empty_audio(self):
        class Mic:
            def __init__(self,cfg,audio): self.error=None; self.stopped=False
            def start(self): pass
            def stop(self): self.stopped=True
        class Provider:
            def __init__(self,key,call): self.called=False
            async def stream(self,s,preview):
                while not s.release_signal.is_set(): await asyncio.sleep(.01)
                self.called=True; return 'unexpected'
            async def shutdown(self): pass
        with tempfile.TemporaryDirectory() as d, patch('vdict.core.Microphone',Mic):
            history=History(Path(d),enabled=False); core=Core({**DEFAULTS,'engine':'stream','max_seconds':1},object(),history,provider_factory=Provider)
            try:
                core._start(time.perf_counter()); first=core.active
                time.sleep(1.15)
                self.assertIsNone(core.active)
                self.assertEqual(first.state,'too_short')
                self.assertFalse(core.providers.called)
            finally: core.shutdown()

    def test_clipboard_snapshot_failure_fails_closed(self):
        class Driver:
            hwnd=1
            def __init__(self): self.writes=0; self.pastes=0; self.freed=0
            def prepare(self,text): return [(13,'mem',1)]
            def free(self,items): self.freed+=len(items); items.clear()
            def open(self): pass
            def close(self): pass
            def sequence(self): return 1
            def snapshot(self): raise OSError('unreadable format')
            def write(self,items): self.writes+=1
            def modifiers(self): return False
            def paste(self): self.pastes+=1
        d=Driver(); clipboard=ClipboardManager(d)
        with self.assertRaises(OSError): clipboard.deliver('new',lambda:True)
        self.assertEqual((d.writes,d.pastes,d.freed),(0,0,1))

    def test_stale_restore_timer_cannot_restore_new_delivery_early(self):
        class Driver:
            hwnd=None
            def __init__(self): self.seq=0; self.writes=[]
            def prepare(self,text): return [(13,'mem',text)]
            def free(self,items): items.clear()
            def open(self): pass
            def close(self): pass
            def sequence(self): return self.seq
            def snapshot(self): return [(13,'mem','original')]
            def write(self,items): self.writes.append(list(items)); self.seq+=1; items.clear()
            def modifiers(self): return False
            def paste(self): pass
        d=Driver(); manager=ClipboardManager(d)
        manager.deliver('first',lambda:True,5000); old=manager.restore_generation
        manager.deliver('second',lambda:True,5000)
        writes_after_second=d.writes.copy()
        manager.restore(old)
        self.assertEqual(d.writes,writes_after_second)
        self.assertIsNotNone(manager.pending)
        manager.close()


class RealValidationRegressionTests(unittest.TestCase):
    def test_pong_exchange_has_one_total_timeout(self):
        class SlowWS:
            async def ping(self):
                await asyncio.sleep(.03)
                async def response(): await asyncio.sleep(.04)
                return asyncio.create_task(response())
        async def scenario():
            with self.assertRaises(asyncio.TimeoutError): await check_pong(SlowWS(), .05)
        asyncio.run(scenario())

    def test_dead_idle_connection_cannot_double_connect_timeout(self):
        from vdict.providers import Providers
        async def scenario():
            class WS:
                transport=None
                async def close(self): pass
            p=Providers(lambda:'key',lambda a:None); p.idle_ws=WS()
            async def no_pong(ws,timeout):
                await asyncio.sleep(timeout); raise TimeoutError()
            with patch('vdict.providers.check_pong',no_pong), patch('vdict.providers.websockets.connect') as connect:
                with self.assertRaises(TimeoutError): await p._take_connection(validate({}), .02)
                connect.assert_not_called()
            await p.shutdown()
        asyncio.run(scenario())

    def test_partial_and_duplicate_performance_evidence_fail_closed(self):
        from validation.evidence_gate import performance
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'warm.jsonl'
            row={'id':'same','input_source':'tts_file_paced_1x','key_source':'programmatic_release','attempts':[{'connection_reused':True}],'status':'complete','text':'ok','delivery':{'received':True,'received_text':'ok'},'release_to_received_ms':100}
            path.write_text(json.dumps(row)+'\n',encoding='utf-8')
            self.assertFalse(performance('warm-test',path)['evidence_complete'])
            path.write_text((json.dumps(row)+'\n')*100,encoding='utf-8')
            self.assertFalse(performance('warm-test',path)['pass'])

    def test_invalid_json_evidence_is_not_silently_discarded(self):
        from validation.effects_report import read_rows
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'bad.jsonl'; path.write_text('{}\ninvalid',encoding='utf-8')
            with self.assertRaises(ValueError): read_rows(path)

    def test_recognition_failure_stops_microphone_and_finish_is_idempotent(self):
        from validation.test_product import FakeMic, FakeProviders, wait_for
        class FailingProvider(FakeProviders):
            async def stream(self,s,preview):
                self.session=s
                raise ConnectionError('injected transport failure while recording')
        with tempfile.TemporaryDirectory() as d, patch('vdict.core.Microphone',FakeMic):
            events=[]; history=History(Path(d),enabled=False)
            core=Core(validate({'engine':'stream'}),lambda:'key',history,events.append,provider_factory=lambda k,c:FailingProvider())
            try:
                core._start(time.perf_counter())
                self.assertTrue(wait_for(lambda:core.active is None))
                s=core.providers.session
                self.assertTrue(s.mic.stopped)
                core._finish(s)
                self.assertEqual(sum(e['type']=='complete' for e in events),1)
            finally: core.shutdown()

    def test_organize_guard_rejects_executed_instruction_and_missing_recipient(self):
        self.assertTrue(Core._changes_protected('把结果写成 JSON。','{"result":"text"}',[]))
        self.assertTrue(Core._changes_protected('请把报告发给我。','请发送报告。',[]))
        self.assertTrue(Core._changes_protected('请记录按下和松手时间点。','按下时间点：\n松手时间点：',[]))
        self.assertFalse(Core._changes_protected('预算是 10 元，不是 100 元。','预算是 10 元，不是 100 元。',[]))
        self.assertFalse(Core._changes_protected('1百。一00起码。你看7天。', '一百。一零零起码。你看七天。', []))
        self.assertTrue(Core._changes_protected('预算是 10 元，不是 100 元。', '预算是 20 元，不是 100 元。', []))
        for raw, output in [('金额128.5元', '金额一百二十八点五元'), ('7天', '七天'), ('一本书，一己之力', '一本书。一己之力')]:
            with self.subTest(raw=raw): self.assertFalse(Core._changes_protected(raw, output, []))
        for raw, output in [('128.5元', '1285元'), ('10元100元', '100元10元'), ('10元', '10元10元'),
                            ('001号', '1号'), ('1,000元', '1元'), ('23元', '二三十元'), ('七天', '八天')]:
            with self.subTest(raw=raw): self.assertTrue(Core._changes_protected(raw, output, []))

    def test_sendinput_native_size(self):
        import ctypes
        from vdict.native import INPUT
        self.assertEqual(ctypes.sizeof(INPUT),40 if ctypes.sizeof(ctypes.c_void_p)==8 else 28)

    def test_provider_preview_uses_session_id_and_reuses_connection(self):
        from validation.test_product import FakeSession, ASRServer, sentence
        from vdict.providers import Providers
        async def scenario():
            server=ASRServer(results=[sentence('预览','one')]); seen=[]
            async def ping(ws):
                return asyncio.get_running_loop().create_future()
            async def pong(ws):
                f=asyncio.get_running_loop().create_future(); f.set_result(None); return f
            from validation.test_product import FakeWS
            with patch('vdict.providers.websockets.connect',server.connect), patch.object(FakeWS,'ping',pong,create=True):
                provider=Providers(lambda:'key',lambda a:None)
                try:
                    for identity in ('session-a','session-b'):
                        s=FakeSession(id=identity); s.audio.append(b'\0\0'*1600); s.audio.finish()
                        self.assertEqual(await provider.stream(s,lambda text,sid:seen.append((text,sid))),'预览')
                        self.assertEqual(s.attempts[0]['connection_reused'],identity=='session-b')
                    self.assertEqual(len(server.connections),1)
                    self.assertEqual([sid for _,sid in seen],['session-a','session-b'])
                finally: await provider.shutdown()
                self.assertTrue(server.connections[0].closed)
        asyncio.run(scenario())

    def test_stop_event_records_completion_after_slow_stop(self):
        from validation.test_product import FakeMic, FakeProviders, Delivery, wait_for
        from vdict.native import Target
        class SlowMic(FakeMic):
            def stop(self): time.sleep(.08); super().stop()
        with tempfile.TemporaryDirectory() as d, patch('vdict.core.Microphone',SlowMic):
            events=[]; h=History(Path(d),enabled=False)
            core=Core(validate({'min_seconds':.05}),lambda:'key',h,events.append,Delivery(Target(1,2,'control')),lambda k,c:FakeProviders())
            try:
                core.hotkey('start'); self.assertTrue(wait_for(lambda:core.active is not None))
                released=time.perf_counter(); core.hotkey('stop',released)
                self.assertTrue(wait_for(lambda:any(e['type']=='released' for e in events)))
                e=next(e for e in events if e['type']=='released')
                self.assertGreaterEqual(e['stop_ms'],75)
                self.assertEqual(e['released_at'],released)
            finally: core.shutdown()


if __name__=='__main__': unittest.main(verbosity=2)
