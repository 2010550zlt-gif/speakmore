"""Paced-file Core integration with real API and Win32 paste receipt."""
from __future__ import annotations
import json, sys, threading, time
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'validation'))
from vdict.core import Core
from vdict.config import validate
from vdict.audio import read_wave
from vdict.providers import Providers
from vdict.storage import History
from device_speech import CoreBudget, EphemeralKey
from human_probe import Receiver
import real_acceptance as real

def run():
    label='core-replay-v2'; real.RUN.mkdir(parents=True,exist_ok=True)
    with real.process_lock('receiver'):
        if (real.RUN/(label+'.jsonl')).exists(): raise RuntimeError('Refusing to append a replacement run')
        snapshot=real.freeze(label); results=[]
        receiver=Receiver(''); keep_alive=[]
        for index, mode in ((0,'quick'),(3,'quick'),(1,'organize')):
            item=real.corpus()[index]; pcm=read_wave(Path(item['path'])).pcm()
            class FileMicrophone:
                def __init__(self,cfg,audio):
                    self.audio=audio; self.error=None; self.last_frame=time.perf_counter(); self.done=threading.Event(); self.metrics={'source':'paced_file','samples':0}
                def start(self):
                    def feed():
                        start=time.perf_counter()
                        for offset in range(0,len(pcm),3200):
                            if self.done.wait(max(0,start+offset/32000-time.perf_counter())): break
                            self.audio.append(pcm[offset:offset+3200]); self.last_frame=time.perf_counter()
                            self.metrics['samples']+=len(pcm[offset:offset+3200])//2
                    self.thread=threading.Thread(target=feed,daemon=True); self.thread.start()
                def stop(self):
                    self.done.set()
                    if hasattr(self,'thread'): self.thread.join(1)
                    self.audio.finish()
            receiver.reference.config(text=item['text']); folder=real.RUN/label; folder.mkdir(exist_ok=True)
            history=History(folder,enabled=False); events=[]; budget=CoreBudget()
            core=None; row={'label':f'{mode}-{index}','reference':item['text'],'input_source':'tts_file_paced_1x_core_microphone_substitution','key_source':'programmatic_start_stop','human_evidence':False,'snapshot':snapshot,'snapshot_execution':False,'mode':mode}
            try:
                with patch('vdict.core.Microphone',FileMicrophone):
                    core=Core(validate({'mode':mode,'max_seconds':20,'history_enabled':False,'warm':False}),EphemeralKey(real.key()),history,events.append,receiver,lambda k,c:Providers(k,c,authorize=budget.authorize))
                    receiver.prepare(); core.hotkey('start'); until=time.perf_counter()+3
                    while not any(e['type']=='recording' for e in events) and time.perf_counter()<until: receiver.pump(.01)
                    session=core.active
                    if session is None: raise RuntimeError('Core did not start')
                    receiver.pump(len(pcm)/32000+.05); core.hotkey('stop')
                    until=time.perf_counter()+20
                    while core.active is not None and time.perf_counter()<until: receiver.pump(.01)
                    receiver.pump(.2)
                    row.update(id=session.id,attempts=session.attempts,raw=session.raw,text=session.text,events=events,state=session.state,received=receiver.received_at is not None,received_text=receiver.text())
                    row['preview_count']=sum(e['type']=='preview' for e in events)
                    released=next((e['released_at'] for e in events if e['type']=='released'),None)
                    row['release_to_received_ms']=(receiver.received_at-released)*1000 if receiver.received_at and released else None
                    row['recovery_saved']=bool(history.get(session.id))
                    row['status']='PASS' if row['received'] and row['received_text']==session.text and row['raw'] and row['preview_count']>0 and row['recovery_saved'] else 'FAIL'
            except Exception as exc: row.update(status='FAIL',error=f'{type(exc).__name__}: {exc}')
            finally:
                if core:
                    core.shutdown()
                    keep_alive.append(core)
            real.append(label,row); results.append(row)
            print(json.dumps({k:row.get(k) for k in ('label','status','raw','text','received','preview_count','release_to_received_ms','error')},ensure_ascii=False),flush=True)
        receiver.close()
        real.dump(real.RUN/(label+'-report.json'),{'rows':results,'source':'paced file through real Core, API, clipboard and receiver; not device/human evidence','snapshot':snapshot})
        return 0 if len(results)==3 and all(r['status']=='PASS' for r in results) else 1

if __name__=='__main__': raise SystemExit(run())
