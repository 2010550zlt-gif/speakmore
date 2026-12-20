#!/usr/bin/env python
"""SpeakMore compatibility entry point; the maintained product core is vdict."""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
import uuid
from pathlib import Path

from vdict.audio import read_wave
from vdict.config import Config, data_root
from vdict.providers import Providers
from vdict.storage import History, KeyStore


def main():
    parser=argparse.ArgumentParser(description="SpeakMore Windows voice dictation")
    parser.add_argument("--stdio",action="store_true",help="run the desktop JSON Lines service")
    parser.add_argument("--probe",action="store_true",help="list available input microphones")
    parser.add_argument("--file",type=Path,help="transcribe an uncompressed PCM WAV file")
    parser.add_argument("--device",help="persistent microphone name/backend or index")
    parser.add_argument("--trigger",choices=("hold","toggle"))
    parser.add_argument("--engine",choices=("stream","sync"))
    parser.add_argument("--commit",choices=("release","live"))
    parser.add_argument("--polish",action="store_true",help="use organize mode")
    args=parser.parse_args()
    if args.commit=="live": parser.error("逐句 live 已移除；结果只在结束后投递一次")
    if args.probe:
        from vdict.audio import devices
        for item in devices(): print(f"{item['index']}  {item['name']}  [{item['hostapi']}]  {item['rate']}Hz/{item['channels']}ch")
        return 0
    if args.file:
        root=data_root(); cfg=Config(root,Path(__file__).resolve().parent/'config.json').values
        if args.engine: cfg['engine']=args.engine
        if args.polish: cfg['mode']='organize'
        history=History(root,cfg['history_enabled'],cfg['history_days']); keys=KeyStore(root)
        try:
            class Source:
                def __init__(self): self.cfg=cfg; self.id=uuid.uuid4().hex; self.audio=read_wave(args.file,cfg['max_seconds']); self.attempts=[]; self.deadline=time.perf_counter()+cfg['finish_timeout']
            session=Source(); provider=Providers(keys.get,history.call)
            raw=asyncio.run(provider.sync(session)); text=raw
            if cfg['mode']=='organize':
                try: text=asyncio.run(provider.organize(session,raw))
                except Exception: print("整理失败，保留原文",file=sys.stderr)
            print(text); return 0 if text.strip() else 2
        except Exception as exc: print(f"转写失败：{type(exc).__name__}: {exc}",file=sys.stderr); return 1
        finally: history.close()
    if args.trigger or args.device:
        parser.error("快捷键和设备设置请在 SpeakMore 桌面应用中修改")
    if args.stdio:
        from vdict.service import main as service_main
        return service_main()
    from vdict.service import Service
    service=Service(stdio=False)
    try:
        service.hotkey=__import__('vdict.native',fromlist=['HotkeyThread']).HotkeyThread(service.core.cfg,service.core.hotkey,lambda:bool(service.core.active))
        print("SpeakMore 热键服务已启动；关闭此窗口退出。",file=sys.stderr)
        while True: time.sleep(1)
    except KeyboardInterrupt: return 0
    finally: service.close()


if __name__=="__main__": raise SystemExit(main())
