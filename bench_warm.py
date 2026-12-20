#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""连接复用实验：全局热键场景下，一次 WS 连接能否连续跑多个识别任务。

若可复用，热键按下时省掉 ~200-250ms 的建连+握手开销，直接影响「松开手到上屏」的总延迟。
场景：
  task1  连接后立刻发起（模拟冷启动）
  task2  task1 结束后立即发起（模拟连续两次听写）
  task3  空闲 idle 秒后发起（模拟用户按了一次、隔了一会儿再按）
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
import wave
from datetime import datetime
from pathlib import Path

import websockets
from rescore import REF1, REF2, cer, norm
from vdict.config import validate
from vdict.providers import run_message

if not sys.stdout.isatty():
    sys.stdout.reconfigure(encoding="utf-8")

WS_URL = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
CONFIG = Path.home() / ".bailian" / "config.json"
VAD_MS = 800
AUDIO_DIR = Path(__file__).resolve().parent / "validation" / "assets"
RUNS = Path(__file__).resolve().parent / "validation" / "runs"


def api_key() -> str:
    for name in ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY"):
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()
    try:
        from vdict.config import data_root
        from vdict.storage import KeyStore

        return KeyStore(data_root()).get()
    except Exception:
        pass
    if CONFIG.exists():
        return json.loads(CONFIG.read_text(encoding="utf-8"))["api_key"]
    raise RuntimeError("缺少百炼 API Key：设置 DASHSCOPE_API_KEY 或配置凭证")


def read_pcm(path: str) -> bytes:
    with wave.open(path, "rb") as w:
        return w.readframes(w.getnframes())


def run_task(model: str) -> tuple[str, str]:
    tid = uuid.uuid4().hex
    return tid, run_message(validate({"stream_model": model, "vad_ms": VAD_MS}), tid)


async def one_task(ws, model: str, pcm: bytes, label: str, reference: str,
                   idle_before: float = 0.0) -> dict:
    rate = 16000
    chunk = int(rate * 0.1) * 2
    out = {"label": label, "idle_s": idle_before, "started_overhead_ms": None,
           "tail_after_release_ms": None, "total_ms": None, "text": "", "error": None}
    if idle_before:
        await asyncio.sleep(idle_before)
    tid, msg = run_task(model)
    t0 = datetime.now().timestamp() * 1000.0
    await ws.send(msg)
    loop = asyncio.get_running_loop()

    async def reader():
        while True:
            raw = await ws.recv()
            now = datetime.now().timestamp() * 1000.0
            if isinstance(raw, (bytes, bytearray)):
                continue
            evt = json.loads(raw)
            name = evt.get("header", {}).get("event")
            if name == "task-started" and out["started_overhead_ms"] is None:
                out["started_overhead_ms"] = round(now - t0, 1)
                return
            if name == "task-failed":
                out["error"] = json.dumps(evt)[:200]
                return

    start_reader = loop.create_task(reader())
    try:
        await asyncio.wait_for(start_reader, timeout=15)
    except asyncio.TimeoutError:
        start_reader.cancel()
        out["error"] = "task-started timeout"
        return out
    if out["error"]:
        return out

    # 按 1.0x 实时节奏喂音频
    async def pump():
        for i in range(0, len(pcm), chunk):
            await ws.send(pcm[i:i + chunk])
            await asyncio.sleep(0.1)
        release = datetime.now().timestamp() * 1000.0
        await ws.send(json.dumps({
            "header": {"action": "finish-task", "task_id": tid, "streaming": "duplex"},
            "payload": {"input": {}},
        }))
        return release

    release_at = await pump()
    parts, finished = [], None
    try:
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=15)
            if isinstance(raw, (bytes, bytearray)):
                continue
            evt = json.loads(raw)
            name = evt.get("header", {}).get("event")
            if name == "result-generated":
                sent = evt.get("payload", {}).get("output", {}).get("sentence", {})
                if sent.get("sentence_end") and sent.get("text"):
                    parts.append(sent["text"])
            elif name == "task-finished":
                finished = datetime.now().timestamp() * 1000.0
                break
            elif name == "task-failed":
                out["error"] = json.dumps(evt)[:200]
                break
    except asyncio.TimeoutError:
        out["error"] = out["error"] or "finish timeout"

    out["text"] = "".join(parts)
    out["reference"] = reference
    out["normalized_cer"] = cer(norm(reference), norm(out["text"]))
    out["total_ms"] = round((finished or datetime.now().timestamp() * 1000.0) - t0, 1)
    if finished:
        out["tail_after_release_ms"] = round(finished - release_at, 1)
    return out


async def main() -> int:
    model = sys.argv[1] if len(sys.argv) > 1 else "fun-asr-realtime"
    try:
        idle = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
    except ValueError:
        print("空闲秒数必须是数字。")
        return 2
    if idle < 0:
        print("空闲秒数不能为负。")
        return 2
    try:
        a1 = read_pcm(str(AUDIO_DIR / "ref_16k.wav"))
        a2 = read_pcm(str(AUDIO_DIR / "ref2_16k.wav"))
        key = api_key()
    except Exception as exc:  # noqa: BLE001
        print(f"无法开始：{type(exc).__name__}: {exc}")
        return 2

    budget = None
    if "--no-budget" not in sys.argv[3:]:
        try:
            from validation.budget import Budget

            budget = Budget()
        except Exception as exc:  # noqa: BLE001
            print(f"预算台账不可用：{type(exc).__name__}: {exc}")
            return 2

    ver = tuple(int(x) for x in websockets.__version__.split(".")[:2])
    kw = "additional_headers" if ver >= (13, 0) else "extra_headers"
    t0 = datetime.now().timestamp() * 1000.0
    failed = 0
    results = []
    reserved = []
    try:
        async with websockets.connect(WS_URL, **{kw: {"Authorization": f"Bearer {key}"}},
                                      max_size=None) as ws:
            print(f"[建连] {round(datetime.now().timestamp() * 1000.0 - t0, 1)}ms")
            plan = [("task1 紧接建连", a1, REF1, 0.0), ("task2 复用连接·立即", a2, REF2, 0.0),
                    (f"task3 复用连接·空闲{idle:g}s", a1, REF1, idle)]
            for label, pcm, reference, gap in plan:
                if budget is not None:
                    try:
                        reserved.append(budget.reserve(model, seconds=len(pcm) / 2 / 16000, label=label))
                    except Exception as exc:  # noqa: BLE001
                        print(f"预算拒绝（{label}）：{exc}")
                        return 2
                res = await one_task(ws, model, pcm, label, reference, gap)
                res["reserved_cny"] = reserved[-1] if reserved else None
                results.append(res)
                print(f"[{res['label']}] started={res['started_overhead_ms']}ms "
                      f"tail={res['tail_after_release_ms']}ms total={res['total_ms']}ms "
                      f"CER={res['normalized_cer']} "
                      f"err={res['error']}")
                if res["text"]:
                    print(f"    {res['text'][:44]}")
                if res["error"] or not res["text"]:
                    failed += 1
    except Exception as exc:  # noqa: BLE001
        print(f"连接失败：{type(exc).__name__}: {exc}")
        return 1
    run_dir = RUNS / f"{datetime.now().strftime('%Y%m%dT%H%M%S')}-bench-warm"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "result.json").write_text(json.dumps({
        "run_id": run_dir.name, "at": datetime.now().isoformat(timespec="seconds"),
        "model": model, "idle_s": idle, "results": results,
        "budget": {"ledger": str(budget.path) if budget else None,
                   "reserved_cny": round(sum(reserved), 6) if reserved else None},
        "summary": {"ok": len(results) - failed, "failed": failed, "total": len(results)},
        "note": "连接复用实验的逐次结果；预留费用按请求前价目计算，失败不退款。",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"逐次结果 {run_dir / 'result.json'}")
    if failed:
        print(f"复用实验未完成：{failed}/{len(results)} 个任务失败或无文本。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
