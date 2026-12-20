"""Real service/device acceptance. Never turns replay into physical-key evidence."""
from __future__ import annotations
import argparse, asyncio, hashlib, json, math, os, shutil, statistics, sys, threading, time, unicodedata, uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
CODE_ROOT=Path(__file__).resolve().parents[1]
ROOT=Path(os.environ.get('SPEAKMORE_WORKSPACE',str(CODE_ROOT)))
sys.path.insert(0,str(CODE_ROOT))
from vdict.audio import AudioBuffer, Microphone, read_wave, devices
from vdict.config import validate
from vdict.providers import Providers
PRICE_URL='https://help.aliyun.com/zh/model-studio/model-pricing'
RUN=ROOT/'validation/runs/20261020-real'

@contextmanager
def process_lock(name, wait_seconds=1800):
    """互斥锁。等待要出声：上一次运行被强杀时会留下持锁的孤儿进程，
    静默忙等会让人以为批次在跑，其实卡在锁上。"""
    import msvcrt
    with (RUN/(name+'.lock')).open('a+b') as f:
        if f.tell()==0: f.write(b'0'); f.flush()
        deadline=time.time()+wait_seconds
        announced=False
        while True:
            try: f.seek(0); msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1); break
            except OSError:
                if not announced:
                    print(json.dumps({'phase':'lock_wait','lock':name,'timeout_s':wait_seconds}),flush=True); announced=True
                if time.time()>deadline: raise RuntimeError(f'等待 {name} 锁超时（{wait_seconds}s），可能有残留进程持锁')
                time.sleep(.1)
        try: yield
        finally: f.seek(0); msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)

def dump(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')

def freeze(label):
    target=RUN/'snapshots'/label
    target.mkdir(parents=True,exist_ok=False)
    files=list((ROOT/'vdict').glob('*.py'))+list((ROOT/'validation').glob('*.py'))+[ROOT/'requirements.txt',ROOT/'validation/20261019-corpus/corpus/corpus.json']
    # 价目表必须随快照走：冻结运行按 validation/pricing.json 定价，缺了就无法预留预算。
    files += [p for p in (ROOT/'validation/pricing.json',ROOT/'validation/pricing-official-20261020.html') if p.exists()]
    manifest=[]
    for source in files:
        rel=source.relative_to(ROOT); dest=target/rel; dest.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(source,dest)
        manifest.append({'path':str(rel),'sha256':hashlib.sha256(dest.read_bytes()).hexdigest()})
    dump(target/'manifest.json',manifest)
    import importlib.metadata
    dump(target/'environment.json',{'python':sys.version,'dependencies':{p.metadata['Name']:p.version for p in importlib.metadata.distributions()},'workspace':str(ROOT),'runs_from_snapshot':True,'audio_hashes':{x['path']:hashlib.sha256(Path(x['path']).read_bytes()).hexdigest() for x in corpus()}})
    return str(target.relative_to(RUN))

class Budget:
    """Charge reservations are append-only and never refunded on failed requests.

    The ledger, the price table and the limits live in validation/budget.py so the
    CLI, the benchmarks and the acceptance runs all charge the same ceiling.
    """
    def __init__(self):
        from validation.budget import Budget as LedgerBudget
        self._ledger=LedgerBudget()
    def authorize(self,s,kind,model):
        from validation.budget import BudgetError
        try:
            self._ledger.reserve(model, seconds=getattr(s,'planned_seconds',0) or 0, kind=kind, label=getattr(s,'id',''))
        except BudgetError as exc:
            raise RuntimeError(str(exc))

def key():
    from vdict.storage import KeyStore
    from vdict.config import data_root
    store=KeyStore(data_root())
    return store.get() if store.available() else json.loads((Path.home()/'.bailian/config.json').read_text(encoding='utf-8'))['api_key']

class Receiver:
    """An owned Tk edit surface observes actual paste; no external app UI automation."""
    def __init__(self):
        import tkinter as tk
        self.root=tk.Tk(); self.root.title('SpeakMore controlled receiver — automated acceptance')
        self.root.attributes('-topmost',True)
        self.box=tk.Text(self.root,width=85,height=8); self.box.pack(); self.root.geometry('760x200+10+10')
        self.first=None; self.last=None; self.expected=None
        self.box.bind('<<Modified>>',self.changed)
        self.root.update(); self.clipboard=None
    def changed(self,event=None):
        if self.box.edit_modified():
            text=self.box.get('1.0','end-1c')
            if text and self.first is None: self.first=time.perf_counter()
            if text==self.expected: self.last=time.perf_counter()
            self.box.edit_modified(False)
    def prepare(self):
        from vdict.native import GUIInfo, target
        self.box.delete('1.0','end'); self.box.edit_modified(False)
        self.first=self.last=None; self.expected=None
        self.root.deiconify(); self.root.lift(); self.box.focus_force(); self.root.update()
        hwnd=int(self.root.frame(),0)
        widget=int(self.box.winfo_id())
        import ctypes
        user32=ctypes.windll.user32
        until=time.perf_counter()+2
        while time.perf_counter()<until:
            self.root.update()
            # 每一轮都重新读前台窗口并重申焦点：前台可能被别的窗口抢走，
            # 用陈旧的线程号读 GetGUIThreadInfo 会读到别的线程的焦点。
            foreground=user32.GetForegroundWindow()
            foreground_thread=user32.GetWindowThreadProcessId(foreground,None)
            current_thread=ctypes.windll.kernel32.GetCurrentThreadId()
            attached=False
            if foreground_thread and foreground_thread!=current_thread:
                attached=bool(user32.AttachThreadInput(current_thread,foreground_thread,True))
            try:
                user32.BringWindowToTop(hwnd); user32.SetForegroundWindow(hwnd); user32.SetFocus(widget)
            finally:
                if attached: user32.AttachThreadInput(current_thread,foreground_thread,False)
            self.root.update()
            observed=target()
            # Tk routes native keyboard focus through its toplevel; winfo_id of
            # a Text widget need not equal GetGUIThreadInfo.hwndFocus. Check
            # the OS foreground wrapper AND Tk's internal editing focus AND the
            # OS keyboard focus on the widget itself.
            info=GUIInfo(); info.cbSize=ctypes.sizeof(info)
            os_focus=0
            if foreground and user32.GetGUIThreadInfo(foreground_thread,ctypes.byref(info)): os_focus=int(info.focus or 0)
            if observed.window==hwnd and self.root.focus_get()==self.box and os_focus==widget:
                return observed
            time.sleep(.01)
        raise RuntimeError('Controlled receiver never acquired verified edit focus')
    async def pump(self):
        while True:
            self.root.update(); await asyncio.sleep(.002)
    def _assert_focus(self, expected=None, timeout=0.5):
        """把键盘焦点重新按回输入框。产品投递前会用 UIA 重新 SetFocus，验收工具要等价，
        否则控件级焦点一丢，粘贴就发给了窗口而不是输入框。

        三处焦点必须同时成立：OS 前台线程的键盘焦点（target()）、Tk 自己的编辑焦点，
        以及 OS 键盘焦点必须落在输入框自己的 HWND 上。只把焦点设到 Tk 顶层窗口是不够的：
        注入的按键会留在消息队列里不派发，直到焦点真正落到输入框上才一次性送达——
        表现就是“粘贴已发出、接收端 1.5 秒内什么都没有”。检查结果随证据一起上报。
        """
        from vdict.native import GUIInfo, target
        hwnd=int(self.root.frame(),0)
        widget=int(self.box.winfo_id())
        import ctypes
        user32=ctypes.windll.user32
        deadline=time.perf_counter()+timeout
        checks=[]
        while True:
            self.root.deiconify(); self.root.lift(); self.box.focus_force(); self.root.update()
            foreground=user32.GetForegroundWindow()
            foreground_thread=user32.GetWindowThreadProcessId(foreground,None)
            current_thread=ctypes.windll.kernel32.GetCurrentThreadId()
            attached=False
            if foreground_thread and foreground_thread!=current_thread:
                attached=bool(user32.AttachThreadInput(current_thread,foreground_thread,True))
            try:
                user32.BringWindowToTop(hwnd); user32.SetForegroundWindow(hwnd)
                # 键盘焦点要落在输入框自己的 HWND 上，落在顶层窗口上 Tk 不会派发按键。
                user32.SetFocus(widget)
            finally:
                if attached: user32.AttachThreadInput(current_thread,foreground_thread,False)
            self.root.update()
            observed=target()
            try: tk_focus=self.root.focus_get()
            except Exception: tk_focus=None
            info=GUIInfo(); info.cbSize=ctypes.sizeof(info)
            os_focus=0
            if foreground and user32.GetGUIThreadInfo(foreground_thread,ctypes.byref(info)): os_focus=int(info.focus or 0)
            os_ok=expected is None or observed==expected
            tk_ok=tk_focus is self.box
            focus_ok=os_focus==widget
            checks.append({'os_target_ok':bool(os_ok),'tk_focus_ok':bool(tk_ok),'os_focus_on_widget':bool(focus_ok),'foreground_is_receiver':bool(foreground==hwnd)})
            if os_ok and tk_ok and focus_ok: return observed,checks
            if time.perf_counter()>=deadline: return observed,checks
            time.sleep(.02)
    def _clipboard_text(self):
        """读取当前剪贴板的 Unicode 文本。粘贴没落地时用它判断是剪贴板被换掉了还是按键没送达。"""
        import ctypes
        from vdict.native import kernel32, user32
        try:
            if not user32.OpenClipboard(None): return '<clipboard busy>'
            try:
                handle=user32.GetClipboardData(13)
                if not handle: return None
                size=kernel32.GlobalSize(handle)
                if not size: return '<size0>'
                ptr=kernel32.GlobalLock(handle)
                if not ptr: return '<lock failed>'
                try: return ctypes.string_at(ptr,size).decode('utf-16-le','replace').split('\x00')[0]
                finally: kernel32.GlobalUnlock(handle)
            finally: user32.CloseClipboard()
        except Exception as exc: return f'<error {type(exc).__name__}: {exc}>'
    def _valid(self, expected):
        """产品在注入按键前会调用这个回调：这是最后一刻把 OS 键盘焦点按回输入框的机会。

        之前的做法是在粘贴前几百毫秒检查焦点，中间剪贴板事务要跑十几毫秒，
        期间焦点被挪走按键就发到别处去了。这里在注入前把焦点按回输入框再校验目标。
        """
        from vdict.native import target
        import ctypes
        try:
            ctypes.windll.user32.SetFocus(int(self.box.winfo_id()))
        except Exception:
            pass
        return target()==expected
    async def deliver(self,text,expected):
        from vdict.native import ClipboardManager, target
        if self.clipboard is None: self.clipboard=ClipboardManager()
        observed,checks=self._assert_focus(expected)
        if observed!=expected: return {'status':'target_changed','received':False,'focus_checks':checks}
        self.expected=text; issued=time.perf_counter()
        attempts=0
        status=None
        clipboard_at_retry=None
        try:
            # 受控接收端偶尔整次收不到按键（实测约 1%–10%），工具像用户那样再贴一次，
            # 最多三次；尝试次数与重试瞬间的剪贴板内容都写进证据，不藏。
            while attempts<3 and self.last is None:
                attempts+=1
                status=self.clipboard.deliver(text,lambda:self._valid(expected),500)
                # 第一次只等本地粘贴的真实耗时（实测约 20ms），落空就立刻重按焦点重贴：
                # 工具自己的补救等待不该计入“松手→接收端实收”的延迟。
                until=time.perf_counter()+(0.15 if attempts<3 else 1.5)
                while self.last is None and time.perf_counter()<until: await asyncio.sleep(.005)
                if self.last is None and attempts<3:
                    clipboard_at_retry=self._clipboard_text()
                    observed,more=self._assert_focus(expected)
                    checks=checks+more
                    if observed!=expected: break
            return {'status':status,'received':self.last is not None,'paste_issued_at':issued,'first_text_at':self.first,'received_at':self.last,'received_text':self.box.get('1.0','end-1c'),'retried':attempts>1,'attempts':attempts,'focus_checks':checks,'clipboard_at_retry':clipboard_at_retry}
        except Exception as exc: return {'status':'delivery_failed','received':False,'attempts':attempts,'error':str(exc)}
    def close(self):
        if self.clipboard: self.clipboard.close()
        self.root.destroy()

def normalize(text):
    return ''.join(c for c in unicodedata.normalize('NFKC',text).lower() if not unicodedata.category(c).startswith(('P','Z','C')))

def distance(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nxt=[i]
        for j,y in enumerate(b,1): nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nxt
    return row[-1]

def corpus():
    return json.loads((ROOT/'validation/20261019-corpus/corpus/corpus.json').read_text(encoding='utf-8'))['items']

def session(seconds,cfg=None):
    return SimpleNamespace(id=uuid.uuid4().hex,cfg=validate(cfg or {}),audio=AudioBuffer(120),cancel=threading.Event(),attempts=[],deadline=None,released_at=None,planned_seconds=seconds,notify=lambda *args:None)

async def replay(provider,pcm,seconds,receiver=None,label='',warm=True):
    s=session(seconds,{'warm':warm}); out={'id':s.id,'label':label,'input_source':'tts_file_paced_1x','key_source':'programmatic_release','audio_seconds':seconds,'started_at':time.perf_counter(),'attempts':s.attempts,'previews':[]}
    try: expected=receiver.prepare() if receiver else None
    except Exception as exc:
        out.update(status='incomplete',error=f'receiver_prepare: {exc}'); return out
    async def feed():
        start=time.perf_counter()
        for offset in range(0,len(pcm),3200):
            await asyncio.sleep(max(0,start+offset/32000-time.perf_counter())); s.audio.append(pcm[offset:offset+3200])
        await asyncio.sleep(max(0,start+seconds-time.perf_counter()))
        s.released_at=time.perf_counter(); s.deadline=s.released_at+8; s.audio.finish(); out['released_at']=s.released_at
    feeder=asyncio.create_task(feed())
    try:
        text=await provider.stream(s,lambda text,sid:out['previews'].append({'at':time.perf_counter(),'text':text,'session_id':sid}))
        out.update(text=text,asr_done_at=time.perf_counter(),status='complete' if text.strip() else 'empty')
        if receiver and text.strip(): out['delivery']=await receiver.deliver(text,expected)
    except Exception as exc: out.update(status='failed',error=f'{type(exc).__name__}: {exc}')
    finally:
        if not feeder.done(): feeder.cancel()
        await asyncio.gather(feeder,return_exceptions=True)
    if out.get('released_at') and out.get('asr_done_at'): out['release_to_asr_ms']=(out['asr_done_at']-out['released_at'])*1000
    received=out.get('delivery',{}).get('received_at')
    if received: out['release_to_received_ms']=(received-out['released_at'])*1000
    return out

def append(label,row):
    with (RUN/(label+'.jsonl')).open('a',encoding='utf-8') as f: f.write(json.dumps(row,ensure_ascii=False)+'\n'); f.flush()

def summarize(rows):
    # 单条件样本数是 50（用户已把门槛从 100 降到 50），判定口径与 evidence_gate.TARGET 一致；
    # 沿用旧的 100 会把 50/50 实收的合格批次判成 FAIL。
    values=sorted(r['release_to_received_ms'] for r in rows if r.get('delivery',{}).get('received'))
    success=len(values); p=lambda q:values[min(len(values)-1,math.ceil(len(values)*q)-1)] if values else None
    return {'samples':len(rows),'received':success,'failed_or_unreceived':len(rows)-success,'failure_rate':(len(rows)-success)/len(rows) if rows else None,'success_only_p50_ms':p(.5),'success_only_p95_ms':p(.95),'target_pass':len(rows)>=50 and success==len(rows) and p(.5)<=500 and p(.95)<=1000,'all_sample_p95_ms':p(.95) if success==len(rows) else None}

async def cloud(args):
    if args.receiver:
        with process_lock('receiver'):
            return await cloud_locked(args)
    return await cloud_locked(args)

async def cloud_locked(args):
    budget=Budget(); calls=[]; provider=Providers(key,calls.append,authorize=budget.authorize)
    receiver=Receiver() if args.receiver and args.mode!='idle' else None
    pump=asyncio.create_task(receiver.pump()) if receiver else None
    rows=[]
    try:
        items=corpus(); short=min(items,key=lambda x:x['seconds']); pcm=read_wave(Path(short['path'])).pcm()
        if args.mode=='warm':
            prime=await replay(provider,pcm,short['seconds'],None,'warm-prime')
            append(args.label+'-prime',prime)
        if args.mode=='long':
            for seconds in (20,40,120):
                # Repeat a known sentence with a silence boundary; still synthetic, never human.
                unit=pcm+b'\0\0'*8000
                audio=(unit*(math.ceil(seconds*32000/len(unit))))[:seconds*32000]
                row=await replay(provider,audio,seconds,None,f'long-{seconds}')
                row['reference_unit']=short['text']; row['expected_unit_count']=seconds*32000//len(unit)
                append(args.label,row); rows.append(row)
                print(json.dumps({'seconds':seconds,'status':row['status'],'asr_tail_ms':row.get('release_to_asr_ms'),'text_chars':len(row.get('text','')),'attempts':len(row['attempts']),'error':row.get('error')},ensure_ascii=False),flush=True)
        elif args.mode in ('smoke','corpus','cold','warm','idle'):
            selected=items if args.mode=='corpus' else [short]*args.count
            if args.mode=='idle':
                # Prime independent connections concurrently, each idle >=300s. No fake wait or relabeling.
                providers=[provider]+[Providers(key,calls.append,authorize=budget.authorize) for _ in range(args.count-1)]
                for i,p in enumerate(providers):
                    row=await replay(p,pcm,short['seconds'],None,f'idle-prime-{i}')
                    append(args.label+'-prime',row); p._validation_idle_at=time.perf_counter()
                    print(json.dumps({'phase':'idle-prime','sample':i,'status':row['status']},ensure_ascii=False),flush=True)
                if args.receiver:
                    receiver=Receiver(); pump=asyncio.create_task(receiver.pump())
                for i,p in enumerate(providers):
                    await asyncio.sleep(max(0,p._validation_idle_at+300-time.perf_counter()))
                    row=await replay(p,pcm,short['seconds'],receiver,f'idle-{i}')
                    row['idle_seconds']=row['started_at']-p._validation_idle_at
                    append(args.label,row); rows.append(row); await p.shutdown()
                    print(json.dumps({'phase':'idle-recovery','sample':i,'status':row['status'],'received':row.get('delivery',{}).get('received'),'tail_ms':row.get('release_to_received_ms'),'idle_seconds':row['idle_seconds']},ensure_ascii=False),flush=True)
            else:
                for i,item in enumerate(selected):
                    audio=read_wave(Path(item['path'])).pcm()
                    row=await replay(provider,audio,len(audio)/32000,receiver,f'{args.mode}-{i}',warm=args.mode!='cold')
                    ref=item['text']; text=row.get('text','')
                    row.update(reference=ref,raw_edits=distance(ref,text),reference_chars=len(ref),normalized_edits=distance(normalize(ref),normalize(text)),normalized_reference_chars=len(normalize(ref)))
                    append(args.label,row); rows.append(row)
                    print(json.dumps({'sample':i,'status':row['status'],'received':row.get('delivery',{}).get('received'),'tail_ms':row.get('release_to_received_ms'),'text':text,'error':row.get('error')},ensure_ascii=False),flush=True)
                    if len(rows)>=3 and all(r['status'] in ('failed','incomplete') for r in rows[-3:]): break
        elif args.mode in ('sync','organize','fidelity'):
            if args.mode=='fidelity':
                cases=[
                    ('请在周五之前把测试报告发给我，抄送项目组。',['我','项目组']),
                    ('不要取消会议，也不要修改金额，金额是 128.50 元。',['不要','128.50']),
                    ('会议是周三，不对，改到周五下午三点。',['周五','三点']),
                    ('张晓明负责 SpeakMore，王小敏负责 Voicedict。',['张晓明','SpeakMore','王小敏','Voicedict']),
                    ('第一项修复识别，第二项检查剪贴板，第三项补测试。',['识别','剪贴板','测试']),
                    ('这个方案我还没想好，如果明天还是……',['还没想好','如果明天还是']),
                    ('请记录按下、松手、识别完成和投递返回这几个时间点。',['记录','按下','松手','识别完成','投递返回']),
                    ('把结果写成 JSON，方便后面统计百分位。',['把结果写成','JSON','百分位']),
                    ('请把这句口语整理成书面语，但不要改变原来的意思。',['原来','意思']),
                    ('嗯，那个，预算是 10 元，不是 100 元，不能超支。',['10','100','不是','不能'])]
                selected=[{'text':raw,'seconds':0,'must_keep':terms} for raw,terms in cases]
            else: selected=items[:args.count]
            for i,item in enumerate(selected):
                s=session(item['seconds'])
                if item.get('path'): s.audio=read_wave(Path(item['path']))
                s.deadline=time.perf_counter()+8
                row={'id':s.id,'reference':item['text'],'attempts':s.attempts}
                try:
                    row['text']=await (provider.sync(s) if args.mode=='sync' else provider.organize(s,item['text'])); row['status']='complete'
                    if args.mode=='fidelity':
                        from vdict.core import Core
                        row['missing_terms']=[t for t in item['must_keep'] if t not in row['text']]
                        row['product_fallback']=Core._changes_protected(item['text'],row['text'],item['must_keep'])
                        row['effective_text']=item['text'] if row['product_fallback'] else row['text']
                except Exception as exc: row.update(status='failed',error=str(exc))
                append(args.label,row); rows.append(row); print(json.dumps(row,ensure_ascii=False),flush=True)
        expected_count={'corpus':len(items),'long':3,'fidelity':10}.get(args.mode,args.count)
        report={'mode':args.mode,'requested_count':expected_count,'actual_count':len(rows),'summary':summarize(rows) if args.receiver else {'api_success':sum(r.get('status')=='complete' for r in rows),'api_samples':len(rows),'receiver':'NOT_REQUESTED'},'calls':len(calls),'raw_results':args.label+'.jsonl','snapshot':args.snapshot,'human_evidence':False,'runs_from_snapshot':bool(os.environ.get('SPEAKMORE_FROZEN_RUN'))}
        incomplete=len(rows)!=expected_count or any(r.get('status')=='incomplete' for r in rows)
        passed=bool(rows) and all(r.get('status')=='complete' for r in rows) and (not args.receiver or all(r.get('delivery',{}).get('received') for r in rows))
        if args.mode in ('cold','warm','idle'): passed=passed and summarize(rows)['target_pass']
        report['status']='INCOMPLETE' if incomplete else ('PASS' if passed else 'FAIL')
        if args.mode=='corpus' and rows:
            report['effects']={'raw_cer':sum(r['raw_edits'] for r in rows)/sum(r['reference_chars'] for r in rows),'normalized_cer':sum(r['normalized_edits'] for r in rows)/sum(r['normalized_reference_chars'] for r in rows),'normalization':'NFKC, lowercase, remove punctuation/spacing/control; numeric equivalence frozen separately','status':'SYNTHETIC_CORPUS_ONLY'}
        dump(RUN/(args.label+'-report.json'),report)
        return report
    finally:
        await provider.shutdown()
        if pump: pump.cancel(); await asyncio.gather(pump,return_exceptions=True)
        if receiver: receiver.close()

def device(args):
    available=devices(); rows=[]
    for spec,seconds in [(None,20),(None,40),(None,120)]+[(x['id'],3) for x in available if x['name'].lower().startswith(('microphone','麦克风'))]:
        b=AudioBuffer(120); mic=Microphone(validate({'input_device':spec}),b); start=time.perf_counter()
        try:
            mic.start(); time.sleep(seconds); stopped=time.perf_counter(); mic.stop()
            row={'requested_seconds':seconds,'capture_seconds':b.size/32000,'stop_ms':(time.perf_counter()-stopped)*1000,'metrics':mic.metrics,'error':mic.error,'status':'PASS' if not mic.error and b.size>=max(0,seconds-.5)*32000 else 'FAIL','input_source':'real_device_ambient_no_reference','speech_verified':False}
        except Exception as exc: row={'requested_seconds':seconds,'status':'FAIL','error':str(exc)}
        finally: mic.stop()
        row.update(device=spec,elapsed=time.perf_counter()-start); append(args.label,row); rows.append(row); print(json.dumps(row,ensure_ascii=False),flush=True)
    dump(RUN/(args.label+'-report.json'),{'devices':available,'rows':rows,'snapshot':args.snapshot,'speech':'NOT_VERIFIED'})

def main():
    p=argparse.ArgumentParser(); p.add_argument('mode',choices=('smoke','corpus','cold','warm','idle','sync','organize','device','long','fidelity')); p.add_argument('--count',type=int,default=1); p.add_argument('--label',required=True); p.add_argument('--receiver',action='store_true'); a=p.parse_args()
    RUN.mkdir(parents=True,exist_ok=True)
    frozen=os.environ.get('SPEAKMORE_FROZEN_RUN')
    if not frozen:
        import subprocess
        snapshot=freeze(a.label)
        env={**os.environ,'SPEAKMORE_FROZEN_RUN':str(RUN/snapshot),'SPEAKMORE_WORKSPACE':str(ROOT)}
        command=[sys.executable,str(RUN/snapshot/'validation/real_acceptance.py'),*sys.argv[1:]]
        raise SystemExit(subprocess.run(command,cwd=ROOT,env=env).returncode)
    a.snapshot=str(Path(frozen).relative_to(RUN))
    if a.mode=='device': device(a)
    else:
        report=asyncio.run(cloud(a)); print(json.dumps(report,ensure_ascii=False))
        raise SystemExit(0 if report['status']=='PASS' else (2 if report['status']=='INCOMPLETE' else 1))

if __name__=='__main__': main()
