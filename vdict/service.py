from __future__ import annotations

import json
import hashlib
import base64
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from .config import Config, data_root, startup_config
from .core import Core
from .gating import VERSION as GUARD_VERSION
from .native import ClipboardManager, HotkeyThread, SingleInstance, target
from .storage import History, KeyStore
from .uia import UiaBridge
from .runtime_status import write_receipt

PROTOCOL = 1


def json_line(payload):
    # Windows 管道默认按 ANSI 代码页编码；协议行必须保持纯 ASCII，
    # 否则 Electron 按 UTF-8 解析时中文事件会整条丢失。
    return json.dumps(payload, ensure_ascii=True)


class Delivery:
    """Core needs capture() at start and a call at delivery; Service exposes both through here."""

    def __init__(self, send, prepare=None):
        self.send = send
        self.prepare = prepare

    def capture(self):
        point = target()
        if self.prepare:
            try: self.prepare(point)
            except Exception: pass
        return point

    def __call__(self, expected, text, valid):
        return self.send(expected, text, valid)


class Service:
    def __init__(self, root=None, stdio=False):
        self.root = Path(root or data_root()); self.root.mkdir(parents=True, exist_ok=True)
        self.instance = SingleInstance(self.root) if os.name == "nt" else None
        if self.instance and self.instance.existing:
            self.instance.close()
            raise RuntimeError("SpeakMore 已在运行或离线历史操作正在执行")
        try:
            self._initialize(stdio)
        except Exception:
            self.close()
            raise

    def _initialize(self, stdio):
        self.config = Config(self.root, Path(__file__).resolve().parents[1] / "config.json")
        self.config.values = startup_config(self.config.values)
        self.keys = KeyStore(self.root); self.history = History(self.root, self.config.values["history_enabled"], self.config.values["history_days"],
                                                                  self.config.values["retain_failed_audio"], self.config.values["failed_audio_days"])
        self.write_lock = threading.Lock(); self.seq = 0; self.stdio = stdio
        self.delivery_trace = threading.local()
        self.clipboard = ClipboardManager(report=self._clipboard_report) if os.name == "nt" else None
        self.focus_lock = threading.Lock(); self.focus_plan = None
        self.focus = UiaBridge(self.config.values.get("auto_focus_input", True)) if os.name == "nt" else None
        self.core = Core(self.config.values, self.keys, self.history, self.emit, Delivery(self.deliver, self._prepare_focus))
        if self.core.cfg['engine'] == 'local' or (self.core.cfg['engine'] == 'stream' and
                self.core.cfg['stream_model'] == 'qwen-audio-3.1-asr-flash-message'):
            preload = getattr(self.core.providers, "preload_local", None)
            if preload: preload(self.config.values)
        self.hotkey = None
        self.control = None
        self.health = {}
        self.monitor_stop = threading.Event()
        self.monitor_wake = threading.Event()
        self.hotkey_lock = threading.RLock()
        self._receipt()

    def _receipt(self, completed=False):
        try:
            driver = getattr(getattr(self, 'clipboard', None), 'driver', None)
            owner = getattr(driver, 'owner', None)
            write_receipt(self.root, self.core.cfg,
                          active=self.core.active.id if self.core.active and not completed else None,
                          hotkey_ready=bool(self.hotkey), health=getattr(self, "health", None),
                          hotkey_diagnostics=self.hotkey.diagnostics() if self.hotkey else None,
                          history_status=self.history.status(),
                          clipboard_owner={'hwnd': driver.hwnd, 'thread_id': owner.thread_id}
                              if owner else None)
        except OSError:
            pass  # Receipt failures never interrupt dictation or delivery.

    def emit(self, event):
        if event.get('type') in ('recording', 'complete', 'hotkey-diagnostic') and hasattr(self, 'hotkey'):
            self._receipt(completed=event.get('type') == 'complete')
        if not self.stdio: return
        with self.write_lock:
            self.seq += 1
            print(json_line({"protocol": PROTOCOL, "seq": self.seq, **event}), flush=True)

    @staticmethod
    def hotkey_name(cfg):
        hk = cfg["hotkey"]
        parts = [name for name, on in (("Ctrl", hk["ctrl"]), ("Alt", hk["alt"]), ("Shift", hk["shift"])) if on]
        parts.append('空格' if hk['vk'] == 32 else chr(hk["vk"]).upper() if 65 <= hk["vk"] <= 90 else f"VK{hk['vk']}")
        return "+".join(parts)

    def install_hotkey(self):
        with self.hotkey_lock:
            return self._install_hotkey()

    def _install_hotkey(self):
        if self.hotkey:
            self.hotkey.close()
            if self.hotkey.thread.is_alive():
                raise RuntimeError('热键线程尚未退出')
            self.hotkey = None
        self.hotkey = HotkeyThread(self.core.cfg, self.core.on_hotkey, lambda: bool(self.core.active),
                                  lambda state: self.emit({'type': 'hotkey-diagnostic', **state}))
        warning = None
        space_hold = (self.core.cfg['hotkey'] == {'ctrl': False, 'alt': False, 'shift': False, 'vk': 32}
                      and self.core.cfg['trigger'] == 'hold')
        if not self.hotkey.reserved and not space_hold:
            name = self.hotkey_name(self.core.cfg)
            if self.hotkey.reserve_error == 1409:
                warning = f"{name} 已被其他程序全局占用；听写仍由键盘钩子捕获，但建议在设置中换一个组合键。"
            else:
                warning = f"{name} 未能向系统预留（错误码 {self.hotkey.reserve_error}）；仅由键盘钩子捕获。"
        if warning:
            self.emit({"type": "hotkey_warning", "message": warning})
        self._receipt()
        return {"installed": True, "reserved": self.hotkey.reserved,
                'capture_mode': 'space_hold' if space_hold else 'shortcut',
                "reserve_error": self.hotkey.reserve_error, "warning": warning}

    def _prepare_focus(self, point):
        if not self.focus or not self.focus.enabled or not point.window:
            return
        plan = (point.window, self.focus.resolve(point.window))
        with self.focus_lock: self.focus_plan = plan

    def _take_plan(self):
        with self.focus_lock:
            plan, self.focus_plan = self.focus_plan, None
        return plan

    def deliver(self, expected, text, valid):
        session = self.core.active
        self.delivery_trace.session = session
        if session:
            session.delivery.update(service_input_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest(),
                                    service_input_chars=len(text))
        try:
            return self._deliver(expected, text, valid)
        finally:
            self.delivery_trace.session = None

    def _clipboard_report(self, status, detail=None):
        session = getattr(self.delivery_trace, 'session', None)
        if session and status == 'delivery_phases': session.delivery['phases'] = detail
        if session and status == 'clipboard_write_detail': session.delivery['write_phases'] = detail
        if session and status == 'delivery_input': session.delivery['native_input'] = detail
        if session and status == 'unicode_fallback':
            session.delivery.update(unicode_fallback=True, unicode_reason=detail)
        self.emit({'type': 'clipboard', 'status': status, 'detail': detail,
                   'session_id': session.id if session else None})

    def _deliver(self, expected, text, valid):
        if not self.clipboard: return "clipboard_only"
        runtime = None
        plan = self._take_plan()
        if plan and expected and plan[0] == expected.window and self.focus and self.focus.enabled:
            try: resolved = plan[1].result(timeout=.6)
            except Exception: resolved = None
            chosen = (resolved or {}).get("chosen")
            if chosen and chosen.get("runtime"):
                if not self.focus.focus(expected.window, chosen["runtime"]):
                    self.emit({"type": "focus", "status": "failed", "name": chosen.get("name", "")})
                    return "focus_failed_recover_text"
                runtime = chosen["runtime"]
        current = target()
        if expected:
            if current.window != expected.window:
                return "target_changed_recover_text"
            if not runtime and expected.protection == "control" and current.control != expected.control:
                return "target_changed_recover_text"
        return self.clipboard.deliver(text, lambda: valid() and self._same_target(expected, runtime),
                                      self.core.cfg["clipboard_restore_delay_ms"])

    def _same_target(self, expected, runtime=None):
        current = target()
        if not expected or current.window != expected.window:
            return False
        if runtime:
            return bool(self.focus and self.focus.matches(runtime))
        return current.control == expected.control

    def request(self, req):
        rid = req.get("id"); action = req.get("action"); args = req.get("args") or {}
        try:
            if action == "status": result = {**self.core.status(), "migration": self.config.migration, "protocol": PROTOCOL, 'history_status':self.history.status()}
            elif action == "hud.rendered":
                active = self.core.active
                if active and active.id == args.get('session_id') and 'first_preview_ms' in active.timings:
                    active.timings.setdefault('first_hud_ms', (time.perf_counter()-active.started_at)*1000)
                result = {}
            elif action == "health.restart":
                with self.history.lock:
                    if self.core.active or self.control.dispatching.is_set():
                        raise RuntimeError('会话或控制请求进行中')
                    self.monitor_stop.set()
                    self.core.retiring = True
                    result = {'retiring': True}
            elif action == "health.wake":
                self.monitor_wake.set()
                result = {"queued": True}
            elif action == "start": self.core.hotkey("start"); result = {"queued": True}
            elif action == "stop": self.core.hotkey("stop"); result = {"queued": True}
            elif action == "cancel": self.core.hotkey("cancel"); result = {"queued": True}
            elif action == "config.get": result = {k:v for k,v in self.config.values.items() if k not in ("api_key",)}
            elif action == "config.set":
                self.config.values = self.config.save(args); self.core.cfg = self.config.values
                self.history.enabled=self.config.values["history_enabled"]; self.history.days=self.config.values["history_days"]
                self.history.retain_failed_audio=self.config.values["retain_failed_audio"]; self.history.audio_days=self.config.values["failed_audio_days"]
                self.history.purge(); self.history.purge_audio(); result = {"saved": True}
                self._receipt()
                if self.focus and "auto_focus_input" in args:
                    self.focus.set_enabled(self.config.values["auto_focus_input"])
                if self.hotkey and ("hotkey" in args or "trigger" in args or 'hotkey_hold_ms' in args):
                    result["hotkey"] = self.install_hotkey()
            elif action == "uia.info":
                result = self.focus.probe() if self.focus and self.focus.enabled else {"available": False, "disabled": True}
            elif action == "devices":
                from .audio import devices
                result = devices()
            elif action == "history.list": result = self.history.list(args.get("query", ""), args.get("limit",100))
            elif action == "history.get": result = self.history.get(str(args.get("session_id", "")))
            elif action in ('trace.list', 'trace.get'):
                from .trace import view, active_view, summary
                active = self.core.active
                if action == 'trace.get':
                    sid = str(args.get('session_id', ''))
                    result = active_view(active) if active and active.id == sid else view(self.history.get(sid))
                else:
                    rows = self.history.list(str(args.get('query', '')), min(500, max(1, int(args.get('limit', 50)))))
                    if active:
                        snapshot = active_view(active)
                        if not args.get('query') or str(args['query']).lower() in str(snapshot).lower():
                            rows = [snapshot, *[r for r in rows if r['id'] != active.id]]
                    result = {'sessions': [summary(r) for r in rows], 'active': active.id if active else None,
                              'guard_version': GUARD_VERSION,
                              'numeric_policy': self.core.cfg['numeric_guard'], 'history_enabled': self.history.enabled,
                              'history_status':self.history.status()}
            elif action == 'trace.receiver':
                sid = str(args.get('session_id', ''))
                active = self.core.active
                item = self.history.get(sid)
                if not item and (not active or active.id != sid): raise ValueError('接收回执会话不存在')
                created = active.created_at if active and active.id == sid else item['created']
                if time.time() - created > 180: raise ValueError('仅接收当前试录会话的即时回执')
                text = args.get('text')
                if not isinstance(text, str) or len(text) > 40000: raise ValueError('接收回执正文无效')
                delivery = active.delivery if active and active.id == sid else item.get('delivery', {})
                if delivery.get('status') not in ('started', 'paste_issued', 'typed_unicode') or not isinstance(delivery.get('input_text'), str):
                    raise ValueError('该会话尚无可关联的投递')
                if args.get('input_type') not in ('insertFromPaste', 'insertText', 'insertReplacementText'):
                    raise ValueError('接收回执事件无效')
                observation = {'surface': 'speakmore_test_input', 'source': 'renderer_trusted_input_event',
                               'text': text, 'observed_at': time.time(), 'input_type': str(args.get('input_type', ''))[:40]}
                if active and active.id == sid:
                    active.delivery['receiver_observation'] = observation
                else:
                    item.setdefault('delivery', {})['receiver_observation'] = observation
                    self.history.put(item)
                result = {'recorded': True, 'scope': 'speakmore_test_input_only'}
            elif action in ("history.organize", "history.delete"):
                from .history_ops import mutate
                result = {**mutate(self.history, self.core.cfg, self.keys, action, args,
                                   active=lambda: self.core.active, emit=self.emit), "execution": "runtime"}
            elif action == "history.audio":
                data=self.history.recovery_audio(str(args.get("session_id", "")))
                result={"audio":base64.b64encode(data).decode("ascii")} if data else None
            elif action == "usage": result = self.history.usage()
            elif action == "key.available": result = {"available": self.keys.available(), "source": self.keys.source()}
            elif action == "key.import_legacy": self.keys.import_legacy(); result = {"imported": True}
            elif action == "key.set": self.keys.set(args.get("value", "")); result = {"saved": True}
            elif action == "key.forget": self.keys.forget(); result = {"forgotten": True}
            elif action == "shutdown": result = {"stopping": True}
            elif action == "hotkey.install": result = self.install_hotkey()
            else: raise ValueError("不支持的操作")
            return {"protocol": PROTOCOL, "id": rid, "ok": True, "result": result}
        except Exception as exc:
            return {"protocol": PROTOCOL, "id": rid, "ok": False,
                    "error": {"type": type(exc).__name__, "message": str(exc)[:300]},
                    "result": {**getattr(exc, "result", {}), "execution": "runtime"}}

    def run(self):
        if self.config.migration: self.emit({"type": "migration", "message": self.config.migration})
        if os.name == "nt":
            from .control import ControlServer
            self.control = ControlServer(self, self.root)
            self.control.start()
            from .health import monitor
            threading.Thread(target=monitor, args=(self,), daemon=True, name='health').start()
        for line in sys.stdin:
            try:
                req = json.loads(line)
                if req.get("protocol") != PROTOCOL: raise ValueError("不支持的协议版本")
                response = self.request(req)
                with self.write_lock: print(json_line(response), flush=True)
                if req.get("action") == "shutdown" or getattr(self.core, 'retiring', False): break
            except Exception as exc:
                print(json_line({"protocol": PROTOCOL,"id":None,"ok":False,"error":{"type":type(exc).__name__,"message":str(exc)[:200]}}), flush=True)
        self.close()

    def close(self):
        try:
            if hasattr(self, 'monitor_stop'):
                self.monitor_stop.set()
                self.monitor_wake.set()
            for name in ('control', 'hotkey', 'clipboard', 'focus'):
                resource = getattr(self, name, None)
                if resource:
                    resource.stop() if name == 'control' else resource.close()
            if getattr(self, 'core', None): self.core.shutdown()
            elif getattr(self, 'history', None): self.history.close()
        finally:
            if self.instance: self.instance.close()


def main():
    if "--stdio" not in sys.argv: print("Voicedict Python core: --stdio required", file=sys.stderr); return 2
    try: Service(stdio=True).run(); return 0
    except Exception:
        traceback.print_exc(file=sys.stderr); return 2


if __name__ == "__main__": raise SystemExit(main())
