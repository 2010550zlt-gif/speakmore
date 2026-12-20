from __future__ import annotations

import concurrent.futures
import ctypes
import queue
import threading
import time
from ctypes import wintypes

# 焦点不在输入框时，按“记住的输入框 > 明确像聊天/评论的输入框 > 唯一候选”
# 选择目标；仍有歧义就放弃投递，避免把话填进搜索框或地址栏。
COMPOSER_WORDS = ("发送", "弹幕", "评论", "回复", "消息", "输入", "说点什么", "写点什么",
                  "发个", "message", "reply", "comment")
SEARCH_WORDS = ("搜索", "查找", "search", "query", "地址和搜索栏")
CHROME_CLASSES = ("OmniboxViewViews",)


def _text(item):
    return (str(item.get("name") or "") + " " + str(item.get("class") or "")).lower()


def choose(candidates, remembered=None):
    if not candidates:
        return None
    if remembered:
        for item in candidates:
            if item.get("runtime") == remembered:
                return item
    positive = [item for item in candidates
                if any(word in _text(item) for word in COMPOSER_WORDS)]
    if positive:
        return max(positive, key=lambda item: item["rect"][1])
    if len(candidates) == 1:
        return candidates[0]
    neutral = [item for item in candidates
               if not any(word in _text(item) for word in SEARCH_WORDS)]
    if len(neutral) == 1:
        return neutral[0]
    return None


class UiaBridge:
    """Runs UIA on one STA thread; callers get futures and never block the hotkey hook."""

    def __init__(self, enabled=True):
        self.enabled = bool(enabled)
        self.ready = threading.Event()
        self.jobs = queue.Queue()
        self.ok = False
        self.error = None
        self.uia = None
        self.UIA = None
        self._remember = {}
        self._elements = {}
        self.thread = None
        if self.enabled:
            self.thread = threading.Thread(target=self._run, daemon=True, name="uia")
            self.thread.start()

    def _run(self):
        try:
            import comtypes
            comtypes.CoInitialize()
            try:
                from comtypes.gen import UIAutomationClient as UIA
            except Exception:
                import comtypes.client
                comtypes.client.GetModule("UIAutomationCore.dll")
                from comtypes.gen import UIAutomationClient as UIA
            import comtypes.client
            self.UIA = UIA
            self.uia = comtypes.client.CreateObject(UIA.CUIAutomation)
            self.ok = True
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"[:200]
        finally:
            self.ready.set()
        while True:
            job = self.jobs.get()
            if job is None:
                return
            fn, args, future = job
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(fn(*args))
            except BaseException as exc:
                future.set_exception(exc)

    def submit(self, fn, *args):
        future = concurrent.futures.Future()
        if not self.enabled:
            future.set_exception(RuntimeError("UIA 已禁用"))
            return future
        self.jobs.put((fn, args, future))
        return future

    def resolve(self, window):
        return self.submit(self._resolve, int(window))

    def focus(self, window, runtime, timeout=1.5):
        if not runtime:
            return False
        try:
            return self.submit(self._focus, int(window), tuple(runtime)).result(timeout) is True
        except Exception:
            return False

    def matches(self, runtime, timeout=.4):
        if not runtime:
            return False
        try:
            return self.submit(self._matches, tuple(runtime)).result(timeout) is True
        except Exception:
            return False

    def probe(self, window=None):
        try:
            return self.submit(self._probe, int(window or 0)).result(2.5)
        except Exception as exc:
            return {"available": False, "ok": self.ok, "error": self.error or str(exc)[:120]}

    def close(self):
        if self.thread:
            self.jobs.put(None)
            self.thread.join(1)

    def set_enabled(self, enabled):
        enabled = bool(enabled)
        if enabled and self.thread is None:
            self.thread = threading.Thread(target=self._run, daemon=True, name="uia")
            self.thread.start()
        self.enabled = enabled

    def _describe(self, element):
        UIA = self.UIA
        item = {"type": None, "name": "", "class": "", "auto": "", "rect": [0, 0, 0, 0],
                "offscreen": True, "enabled": False, "focusable": False, "password": False,
                "editable": False, "runtime": None}
        try:
            rect = element.CurrentBoundingRectangle
            item.update(type=int(element.CurrentControlType), name=(element.CurrentName or "")[:80],
                        **{"class": (element.CurrentClassName or "")[:80]},
                        auto=(element.CurrentAutomationId or "")[:80],
                        rect=[int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)],
                        offscreen=bool(element.CurrentIsOffscreen), enabled=bool(element.CurrentIsEnabled),
                        focusable=bool(element.CurrentIsKeyboardFocusable),
                        password=bool(element.CurrentIsPassword))
            item["runtime"] = tuple(int(x) for x in element.GetRuntimeId())
        except Exception:
            return item, element
        if item["type"] in (UIA.UIA_EditControlTypeId, UIA.UIA_DocumentControlTypeId) and not item["password"]:
            try:
                pattern = element.GetCurrentPattern(UIA.UIA_ValuePatternId)
                value = pattern.QueryInterface(UIA.IUIAutomationValuePattern)
                item["editable"] = not bool(value.CurrentIsReadOnly)
            except Exception:
                item["editable"] = False
        return item, element

    def _runtime(self, element):
        try:
            return tuple(int(x) for x in element.GetRuntimeId())
        except Exception:
            return None

    def _usable(self, item, window_rect):
        if not item["editable"] or item["password"] or not item["focusable"]:
            return False
        if not item["enabled"] or item["offscreen"] or not item["runtime"]:
            return False
        if item["class"] in CHROME_CLASSES:
            return False
        left, top, right, bottom = item["rect"]
        if right - left < 24 or bottom - top < 10:
            return False
        if window_rect and (right <= window_rect[0] or left >= window_rect[2] or
                            bottom <= window_rect[1] or top >= window_rect[3]):
            return False
        return True

    def _window_rect(self, window):
        rect = wintypes.RECT()
        if ctypes.windll.user32.GetWindowRect(window, ctypes.byref(rect)):
            return [rect.left, rect.top, rect.right, rect.bottom]
        return None

    def _root(self, window, focused):
        UIA = self.UIA
        if focused is not None:
            try:
                if int(focused.CurrentControlType) == UIA.UIA_DocumentControlTypeId:
                    return focused
                current = focused
                walker = self.uia.RawViewWalker
                for _ in range(12):
                    current = walker.GetParentElement(current)
                    if not current:
                        break
                    if int(current.CurrentControlType) == UIA.UIA_DocumentControlTypeId:
                        return current
            except Exception:
                pass
        return self.uia.ElementFromHandle(window)

    def _pid(self, window):
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
        return int(pid.value)

    def _resolve(self, window):
        if not self.ok:
            return {"status": "unavailable", "error": self.error}
        focused_el = None
        try:
            focused_el = self.uia.GetFocusedElement()
            if focused_el is not None and int(focused_el.CurrentProcessId) != self._pid(window):
                focused_el = None
        except Exception:
            focused_el = None
        focused, focused_el = self._describe(focused_el) if focused_el is not None else (None, None)
        window_rect = self._window_rect(window)
        if focused and self._usable(focused, window_rect):
            self._remember[window] = focused["runtime"]
            self._elements[(window, focused["runtime"])] = focused_el
            return {"status": "focused", "chosen": focused, "candidates": [focused]}
        try:
            root = self._root(window, focused_el)
            condition = self.uia.CreateOrCondition(
                self.uia.CreatePropertyCondition(self.UIA.UIA_ControlTypePropertyId, self.UIA.UIA_EditControlTypeId),
                self.uia.CreatePropertyCondition(self.UIA.UIA_ControlTypePropertyId, self.UIA.UIA_DocumentControlTypeId))
            found = root.FindAll(self.UIA.TreeScope_Descendants, condition)
        except Exception as exc:
            return {"status": "unavailable", "error": f"{type(exc).__name__}: {exc}"[:160]}
        candidates = []
        for index in range(min(found.Length, 120)):
            try:
                element = found.GetElement(index)
                item, element = self._describe(element)
            except Exception:
                continue
            if not self._usable(item, window_rect):
                continue
            if any(item["runtime"] == other["runtime"] for other in candidates):
                continue
            self._elements[(window, item["runtime"])] = element
            candidates.append(item)
        chosen = choose(candidates, self._remember.get(window))
        if chosen:
            self._remember[window] = chosen["runtime"]
        return {"status": "chosen" if chosen else ("ambiguous" if candidates else "none"),
                "chosen": chosen, "candidates": candidates}

    def _focus(self, window, runtime):
        if not self.ok:
            return False
        if self._runtime(self.uia.GetFocusedElement()) == runtime:
            return True
        element = self._elements.get((window, runtime))
        if element is None:
            return False
        try:
            element.SetFocus()
            time.sleep(.04)
            return self._runtime(self.uia.GetFocusedElement()) == runtime
        except Exception:
            return False

    def _matches(self, runtime):
        if not self.ok:
            return False
        try:
            return self._runtime(self.uia.GetFocusedElement()) == runtime
        except Exception:
            return False

    def _probe(self, window):
        if not self.ok:
            return {"available": False, "error": self.error}
        if not window:
            window = ctypes.windll.user32.GetForegroundWindow()
        result = self._resolve(window)
        summary = {"available": True, "window": int(window), "status": result.get("status"),
                   "error": result.get("error"),
                   "chosen": {k: (result.get("chosen") or {}).get(k)
                              for k in ("name", "class", "rect", "type")} if result.get("chosen") else None,
                   "candidates": [{k: item.get(k) for k in ("name", "class", "rect", "type")}
                                  for item in result.get("candidates", [])]}
        return summary
