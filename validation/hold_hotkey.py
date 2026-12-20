"""Hold Ctrl+Shift+V with synthetic keys until a stop file appears or timeout."""
import ctypes
import json
import sys
import time
from pathlib import Path

VK_CONTROL, VK_SHIFT, VK_V = 0x11, 0x10, 0x56
KEYEVENTF_KEYUP = 0x0002
user32 = ctypes.windll.user32

stop_file = Path(sys.argv[1])
out_file = Path(sys.argv[2])
max_s = float(sys.argv[3]) if len(sys.argv) > 3 else 240.0


def down(vk: int) -> None:
    user32.keybd_event(vk, 0, 0, 0)


def up(vk: int) -> None:
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


user32.keybd_event(VK_CONTROL, 0, 0, 0)
time.sleep(0.02)
user32.keybd_event(VK_SHIFT, 0, 0, 0)
time.sleep(0.02)
user32.keybd_event(VK_V, 0, 0, 0)
t_down = time.perf_counter()
# 触发后立刻松开修饰键，只留 V 按住，避免用户打字时 Ctrl/Alt 干扰前台
time.sleep(0.05)
up(VK_SHIFT)
up(VK_CONTROL)

reason = "timeout"
while time.perf_counter() - t_down < max_s:
    if stop_file.exists():
        reason = "stop_file"
        break
    time.sleep(0.05)

up(VK_V)
up(VK_SHIFT)
up(VK_CONTROL)
t_up = time.perf_counter()
out_file.write_text(json.dumps({
    "reason": reason,
    "hold_s": round(t_up - t_down, 3),
    "stopped_at": time.strftime("%Y-%m-%d %H:%M:%S"),
}, ensure_ascii=False), encoding="utf-8")
