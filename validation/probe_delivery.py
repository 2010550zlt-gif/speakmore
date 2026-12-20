#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""D 系列复测：真实音频 → 产品 controller(_run_stream) → 真实剪贴板 + Ctrl+V。

与 sweep_paid.py 共用冻结快照；音频按 1x 实时节奏喂入，HUD 关闭，目标窗口需在前台。
不修改产品代码，只替换输入源（文件 PCM 替代麦克风）。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.stdout.reconfigure(encoding="utf-8")

BASE = Path(__file__).resolve().parent
RUN = Path(os.environ.get("VOICEDICT_VERIFY_RUN") or (BASE / "current-run.txt").read_text(encoding="utf-8").strip())
SPEC = importlib.util.spec_from_file_location("tested_voicedict", RUN / "voicedict.py")
v = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(v)


def read_wav(path: Path) -> tuple[bytes, int, float]:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes()), w.getframerate(), w.getnframes() / w.getframerate()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--target-hwnd", help="十六进制或十进制；默认取当前前台窗口")
    ap.add_argument("--block-ms", type=int, default=100)
    ap.add_argument("--vad-ms", type=int, default=800)
    ap.add_argument("--out")
    args = ap.parse_args()

    fixture = Path(args.fixture)
    if not fixture.is_absolute():
        fixture = RUN / "fixtures" / fixture
    pcm, rate, secs = read_wav(fixture)
    target = int(args.target_hwnd, 0) if args.target_hwnd else int(v.user32.GetForegroundWindow())
    foreground = int(v.user32.GetForegroundWindow())
    if target != foreground:
        print(json.dumps({"error": f"target {target:#x} != foreground {foreground:#x}"}, ensure_ascii=False))
        return 2

    cfg = v.load_config()
    cfg.update({
        "engine": "stream", "warm": True, "hud": False, "polish": False,
        "commit": "release", "require_focus": True,
        "blocksize_ms": args.block_ms, "vad_ms": args.vad_ms,
    })

    hud = v.Hud(False)
    hud.create()
    warm = v.WarmLink(cfg, reuse=True)
    warm.start()
    d = v.Dictator(cfg, hud, warm)
    mic = v.MicStream(rate, blocksize_ms=args.block_ms)
    mic.buf = bytearray(pcm)
    d.mic = mic
    d.target_hwnd = target
    d.session = 1
    d.state = "busy"
    timers: dict = {
        "session": 1, "feed_kind": "file_paced", "press_at": time.perf_counter(),
        "target_hwnd": target,
    }
    d._timers = timers

    orig_guard = v.save_clipboard()
    sentinel = f"VD-PROBE-SENTINEL-{datetime.now().strftime('%H%M%S')}"
    sentinel_ready = False
    if orig_guard.refused:
        print("[warn] 原剪贴板含无法完整保存的格式，探针跳过投递")
        orig_guard.restore()
        warm.shutdown()
        return 3
    if v.clipboard_write(sentinel):
        sentinel_ready = True
    else:
        print("[warn] 无法写入 sentinel，继续投递但不校验恢复")

    block_bytes = max(16, int(rate * args.block_ms / 1000)) * 2

    def feeder() -> None:
        deadline = time.perf_counter() + 20
        while timers.get("ready_at") is None and time.perf_counter() < deadline:
            time.sleep(0.005)
        t0 = time.perf_counter()
        for off in range(0, len(pcm), block_bytes):
            delta = t0 + off / (rate * 2) - time.perf_counter()
            if delta > 0:
                time.sleep(delta)
            mic.q.put(pcm[off:off + block_bytes])
        timers["key_up_at"] = time.perf_counter()
        timers["mic_stopped_at"] = timers["key_up_at"]
        timers["record_seconds"] = round(secs, 3)
        mic.q.put(None)

    status_box: dict = {}
    orig_paste = d._paste

    def paste_capture(text: str, ts: dict) -> str:
        status = orig_paste(text, ts)
        status_box["status"] = status
        return status

    d._paste = paste_capture
    thread = threading.Thread(target=feeder, daemon=True, name="probe-feeder")
    thread.start()
    error = None
    try:
        d._run_stream(1)
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    finally:
        thread.join(timeout=3)
        v.drain_clipboard_restores(timeout=3)
        warm.shutdown()

    after = v.clipboard_read()
    clipboard_ok = (after == sentinel) if sentinel_ready else None
    if sentinel_ready:
        restore_status = orig_guard.restore()
        v.drain_clipboard_restores(timeout=2)
    else:
        restore_status = orig_guard.restore()
    text = "".join(d.text_parts)
    rel = timers.get("released_at")
    result = {
        "at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "id": args.label,
        "fixture": fixture.name,
        "audio_s": round(secs, 2),
        "target_hwnd": hex(target),
        "deliver_status": status_box.get("status"),
        "status_name": {
            v.DELIVER_PASTED: "DELIVER_PASTED", v.DELIVER_COPIED: "DELIVER_COPIED",
            v.DELIVER_FAILED: "DELIVER_FAILED", v.DELIVER_REFUSED: "DELIVER_REFUSED",
            v.DELIVER_FOCUS_CHANGED: "DELIVER_FOCUS_CHANGED",
        }.get(status_box.get("status"), status_box.get("status")),
        "delivered": bool(d.delivered),
        "state_after": d.state,
        "text": text,
        "error": error,
        "record_seconds": timers.get("record_seconds"),
        "ready_ms": timers.get("ready_ms"),
        "last_audio_ms": timers.get("last_audio_sent_ms"),
        "first_partial_ms": timers.get("first_partial_ms"),
        "finished_ms": timers.get("finished_ms"),
        "tail_ms": None if not (timers.get("finished_at") and timers.get("last_audio_sent_at"))
        else round((timers["finished_at"] - timers["last_audio_sent_at"]) * 1000, 1),
        "paste_call_ms": None if not (timers.get("paste_start_at") and timers.get("paste_end_at"))
        else round((timers["paste_end_at"] - timers["paste_start_at"]) * 1000, 1),
        "release_to_paste_ms": None if not (rel and timers.get("paste_start_at"))
        else round((timers["paste_start_at"] - rel) * 1000, 1),
        "release_to_return_ms": None if not (rel and timers.get("delivery_returned_at"))
        else round((timers["delivery_returned_at"] - rel) * 1000, 1),
        "clipboard_sentinel_ok": clipboard_ok,
        "clipboard_after": None if after is None else after[:60],
        "original_clipboard_restore": restore_status,
        "task_id": timers.get("task_id"),
        "timers": {k: (round(x, 4) if isinstance(x, float) else x) for k, x in timers.items()},
    }
    out = Path(args.out) if args.out else RUN / f"{args.label}.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: x for k, x in result.items() if k != "timers"}, ensure_ascii=False))
    return 0 if (result["delivered"] and status_box.get("status") == v.DELIVER_PASTED) else 1


if __name__ == "__main__":
    raise SystemExit(main())
