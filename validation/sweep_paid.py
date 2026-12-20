#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""P1 付费扫参：冻结快照 + 按 1x 实时节奏喂音，扫 blocksize_ms x vad_ms。

每次组合单独建一个 WarmLink（组合内两个夹具复用同一连接），任务数、音频秒数、
估算费用都写入 JSON。结果只用于延迟对比，不投递、不碰剪贴板。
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

PRICE_PER_SEC = 0.00033   # fun-asr-realtime 刊例价，仅用于记账


def read_wav(path: Path) -> tuple[bytes, int, float]:
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes()), w.getframerate(), w.getnframes() / w.getframerate()


def run_case(warm, cfg: dict, block_ms: int, wav_path: Path, session: int) -> dict:
    pcm, rate, secs = read_wav(wav_path)
    mic = v.MicStream(rate, blocksize_ms=block_ms)
    mic.buf = bytearray(pcm)
    block_bytes = max(16, int(rate * block_ms / 1000)) * 2
    stop = threading.Event()
    timers: dict = {"session": session, "feed_kind": "file_paced", "press_at": time.perf_counter()}
    parts: list[str] = []

    def feeder() -> None:
        deadline = time.perf_counter() + 20
        while timers.get("ready_at") is None and time.perf_counter() < deadline:
            time.sleep(0.005)
        t0 = time.perf_counter()
        for off in range(0, len(pcm), block_bytes):
            target = t0 + off / (rate * 2)
            delta = target - time.perf_counter()
            if delta > 0:
                time.sleep(delta)
            mic.q.put(pcm[off:off + block_bytes])
        timers["key_up_at"] = time.perf_counter()
        timers["record_seconds"] = round(secs, 3)
        mic.q.put(None)

    thread = threading.Thread(target=feeder, daemon=True, name="paid-feeder")
    thread.start()
    t0 = time.perf_counter()
    err = None
    text = ""
    try:
        text = warm.recognize(mic, stop, parts.append, lambda _: None, timers) or "".join(parts)
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"
    finally:
        thread.join(timeout=3)
    wall_ms = round((time.perf_counter() - t0) * 1000, 1)
    rel, fin = timers.get("released_ms"), timers.get("finished_ms")
    out = {
        "session": session,
        "fixture": wav_path.name,
        "audio_s": round(secs, 2),
        "blocksize_ms": block_ms,
        "vad_ms": int(cfg.get("vad_ms", 0)),
        "text": text,
        "error": err,
        "wall_ms": wall_ms,
        "released_ms": rel,
        "finished_ms": fin,
        "tail_ms": None if rel is None or fin is None else round(fin - rel, 1),
        "first_partial_ms": timers.get("first_partial_ms"),
        "ready_ms": timers.get("ready_ms"),
        "last_audio_ms": timers.get("last_audio_sent_ms"),
        "warm_reused": timers.get("warm"),
        "task_id": timers.get("task_id"),
        "incomplete": bool(timers.get("incomplete")),
    }
    v.record_e2e(timers, cfg, text, "paid_sweep")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--blocks", default="20,40,100")
    ap.add_argument("--vads", default="400,800")
    ap.add_argument("--fixtures", default="ref_16k.wav,ref2_16k.wav")
    ap.add_argument("--out")
    args = ap.parse_args()

    blocks = [int(x) for x in args.blocks.split(",") if x.strip()]
    vads = [int(x) for x in args.vads.split(",") if x.strip()]
    fixtures = [RUN / "fixtures" / name.strip() for name in args.fixtures.split(",") if name.strip()]
    stamp = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d-%H%M%S")
    out_path = Path(args.out) if args.out else RUN / f"paid-sweep-{stamp}.json"

    rows: list[dict] = []
    session = 0
    total_audio = 0.0
    failures = 0
    for block in blocks:
        cfg = v.load_config()
        cfg.update({
            "engine": "stream", "warm": True, "hud": False, "polish": False,
            "commit": "release", "blocksize_ms": block,
        })
        for vad in vads:
            cfg["vad_ms"] = vad
            warm = v.WarmLink(cfg, reuse=True)
            warm.start()
            try:
                for fixture in fixtures:
                    session += 1
                    total_audio += read_wav(fixture)[2]
                    row = run_case(warm, cfg, block, fixture, session)
                    if row["error"]:
                        failures += 1
                    rows.append(row)
                    print(f"[{block:3d}ms/{vad:3d}ms] {row['fixture']:14s} "
                          f"tail={row['tail_ms']}ms wall={row['wall_ms']}ms "
                          f"err={row['error'] or '-'} {row['text'][:24]}")
            finally:
                warm.shutdown()

    summary = {
        "at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "run": str(RUN),
        "model": "fun-asr-realtime",
        "tasks": len(rows),
        "failures": failures,
        "audio_seconds": round(total_audio, 2),
        "estimated_cost_yuan": round(total_audio * PRICE_PER_SEC, 4),
        "rows": rows,
    }
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved {out_path} tasks={len(rows)} audio={total_audio:.2f}s "
          f"estimated=¥{total_audio * PRICE_PER_SEC:.4f} failures={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
