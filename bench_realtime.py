#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""实时 ASR 延迟基准：同一音频喂给 Paraformer / Fun-ASR 实时模型。

两种喂法：
  stream  按 1.0 倍实时节奏边说边发（模拟按住热键说话），关注「松手到出最终文本」的尾延迟
  burst   先把整段音频攒着，一次性发完再 finish-task（模拟说完才发），关注总延迟

用法：
    python bench_realtime.py                          # 两个模型都跑，两种喂法都跑
    python bench_realtime.py --models paraformer-realtime-v2 --modes stream
    python bench_realtime.py --vad 400                # VAD 静音阈值(ms)，默认 800
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import statistics
import sys
import uuid
import wave
from datetime import datetime
from pathlib import Path

from vdict.audio import PCM16Resampler
from vdict.providers import stream_sample_rate

import websockets

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WS_URL = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
CONFIG = Path.home() / ".bailian" / "config.json"
OUT = Path(__file__).resolve().parent / "bench"
RUNS = Path(__file__).resolve().parent / "validation" / "runs"
AUDIO_DEFAULT = str(Path(__file__).resolve().parent / "validation" / "assets" / "ref_16k.wav")
GROUND_TRUTH = "帮我记一下明天下午三点和产品组对齐语音输入功能的验收标准"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def make_budget(ledger=None, enabled=True):
    if not enabled:
        return None
    from validation.budget import Budget

    return Budget(ledger)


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


def read_pcm(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as w:
        assert w.getnchannels() == 1 and w.getsampwidth() == 2, "需要 16bit 单声道 wav"
        return w.readframes(w.getnframes()), w.getframerate()


def run_task(model: str, sample_rate: int, vad_ms: int, task_id: str) -> str:
    # task_id 由调用方生成并一路传到 finish-task；两边必须同一个 ID
    if model.startswith("qwen-audio"):
        # 与产品 run_message 一致：qwen-audio 系走 vad_model 参数，不收 language_hints。
        parameters = {"format": "pcm", "sample_rate": sample_rate, "vad_model": "near_meeting_16k",
            "intermediate_result_enabled": True, "max_sentence_silence": vad_ms}
    else:
        parameters = {
            "format": "pcm",
            "sample_rate": sample_rate,
            "language_hints": ["zh"],
            "semantic_punctuation_enabled": False,   # 用 VAD 断句，延迟更低
            "max_sentence_silence": vad_ms,
            "punctuation_prediction_enabled": True,
            "inverse_text_normalization_enabled": True,
            "disfluency_removal_enabled": True,
        }
    return json.dumps(
        {
            "header": {"action": "run-task", "task_id": task_id, "streaming": "duplex"},
            "payload": {
                "task_group": "audio",
                "task": "asr",
                "function": "recognition",
                "model": model,
                "input": {},
                "parameters": parameters,
            },
        }
    )


def finish_task(task_id: str) -> str:
    return json.dumps(
        {
            "header": {"action": "finish-task", "task_id": task_id, "streaming": "duplex"},
            "payload": {"input": {}},
        }
    )


async def one_run(model: str, mode: str, pcm: bytes, rate: int, vad_ms: int) -> dict:
    source_rate = rate
    rate = stream_sample_rate(model)
    pcm = PCM16Resampler(source_rate, rate).convert(pcm, last=True)
    chunk = int(rate * 0.1) * 2  # 100 ms
    t_start = datetime.now().timestamp() * 1000.0
    metrics = {
        "model": model, "mode": mode, "vad_ms": vad_ms, "reference": GROUND_TRUTH,
        "sample_rate": rate, "source_sample_rate": source_rate, "pcm_bytes": len(pcm),
        "connect_ms": None, "task_started_ms": None, "first_partial_ms": None,
        "partial_lags": [], "release_at_ms": None, "final_ms": None,
        "task_finished_ms": None, "text": "", "sentences": 0, "errors": [],
    }
    task_id = uuid.uuid4().hex
    headers = {"Authorization": f"Bearer {api_key()}"}
    started = None
    sent_bytes = 0
    final_text_parts: list[str] = []
    partials: list[tuple[float, float, str]] = []  # (wall_ms, audio_pos_ms, text)

    try:
        ver = tuple(int(x) for x in websockets.__version__.split(".")[:2])
        kw = "additional_headers" if ver >= (13, 0) else "extra_headers"
        ctx = websockets.connect(WS_URL, **{kw: headers}, max_size=None)
        async with ctx as ws:
            metrics["connect_ms"] = datetime.now().timestamp() * 1000.0 - t_start
            await ws.send(run_task(model, rate, vad_ms, task_id))
        # 连接内继续收发
            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=30)
                if isinstance(raw, (bytes, bytearray)):
                    continue
                evt = json.loads(raw)
                name = evt.get("header", {}).get("event")
                if name == "task-started":
                    started = datetime.now().timestamp() * 1000.0
                    metrics["task_started_ms"] = round(started - t_start, 1)
                    break
                if name == "task-failed":
                    metrics["errors"].append(json.dumps(evt)[:300])
                    return metrics
            await asyncio.sleep(0.05)

            async def sender() -> None:
                nonlocal sent_bytes
                for i in range(0, len(pcm), chunk):
                    piece = pcm[i:i + chunk]
                    await ws.send(piece)
                    sent_bytes += len(piece)
                    audio_pos_ms = sent_bytes / 2 / rate * 1000.0
                    if mode == "stream":
                        # 实时节奏：只在领先于真实时间时才等待
                        target = started + audio_pos_ms
                        now = datetime.now().timestamp() * 1000.0
                        if target > now:
                            await asyncio.sleep((target - now) / 1000.0)
                    partials.append((datetime.now().timestamp() * 1000.0, audio_pos_ms, ""))
                metrics["release_at_ms"] = round(datetime.now().timestamp() * 1000.0 - t_start, 1)
                await ws.send(finish_task(task_id))

            async def receiver() -> None:
                while True:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=30)
                    except asyncio.TimeoutError:
                        metrics["errors"].append("recv timeout")
                        return
                    if isinstance(raw, (bytes, bytearray)):
                        continue
                    evt = json.loads(raw)
                    hdr = evt.get("header", {})
                    name = hdr.get("event")
                    if name == "result-generated":
                        sent = evt.get("payload", {}).get("output", {}).get("sentence", {})
                        text = (sent.get("text") or "").strip()
                        if text:
                            now = datetime.now().timestamp() * 1000.0
                            pos = sent.get("end_time") or sent.get("time") or 0
                            if sent.get("sentence_end"):
                                final_text_parts.append(text)
                                metrics["sentences"] += 1
                            else:
                                if metrics["first_partial_ms"] is None:
                                    metrics["first_partial_ms"] = round(now - t_start, 1)
                                if pos:
                                    metrics["partial_lags"].append(round(now - started - pos, 1))
                    elif name == "task-finished":
                        metrics["task_finished_ms"] = round(datetime.now().timestamp() * 1000.0 - t_start, 1)
                        if final_text_parts and metrics["final_ms"] is None:
                            pass
                        return
                    elif name == "task-failed":
                        metrics["errors"].append(json.dumps(evt)[:300])
                        return

            send_task = asyncio.create_task(sender())
            recv_task = asyncio.create_task(receiver())
            await asyncio.gather(send_task, recv_task)
    except Exception as exc:  # noqa: BLE001
        metrics["errors"].append(f"{type(exc).__name__}: {exc}"[:300])
        return metrics

    metrics["text"] = "".join(final_text_parts)
    ref = "".join(ch for ch in GROUND_TRUTH)
    got = "".join(ch for ch in metrics["text"] if ch.strip())
    common = sum(1 for ch in ref if ch in got)
    metrics["char_accuracy"] = round(common / max(len(ref), 1), 3)
    from rescore import cer, norm
    metrics["normalized_cer"] = cer(norm(GROUND_TRUTH), norm(metrics["text"]))
    lags = [v for v in metrics["partial_lags"] if v >= 0]
    metrics["partial_lag_median_ms"] = round(statistics.median(lags), 1) if lags else None
    metrics["partial_lag_p95_ms"] = round(sorted(lags)[int(len(lags) * 0.95) - 1], 1) if len(lags) >= 5 else None
    if metrics["release_at_ms"] and metrics["task_finished_ms"]:
        metrics["tail_after_release_ms"] = round(metrics["task_finished_ms"] - metrics["release_at_ms"], 1)
    metrics["audio_seconds"] = round(len(pcm) / 2 / rate, 2)
    return metrics


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", default=AUDIO_DEFAULT)
    ap.add_argument("--models", nargs="*", default=["fun-asr-realtime"])
    ap.add_argument("--modes", nargs="*", default=["stream"], choices=["stream", "burst"])
    ap.add_argument("--vad", type=int, default=800)
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--run-dir", help="逐次结果目录，默认 validation/runs/<时间戳>-bench")
    ap.add_argument("--budget-ledger", help="预算台账路径，默认 validation/budget.jsonl")
    ap.add_argument("--no-budget", action="store_true", help="跳过请求前预算预留（仅离线演练）")
    args = ap.parse_args()

    if args.rounds < 1:
        print("--rounds 必须大于 0；空批次不算验收。")
        return 2
    if not args.models or not args.modes:
        print("至少需要一个模型和一种喂音方式。")
        return 2
    path = Path(args.audio)
    if not path.is_file():
        print(f"参考音频不存在：{path}")
        return 2
    try:
        pcm, rate = read_pcm(path)
    except Exception as exc:
        print(f"参考音频不可用：{path} ({type(exc).__name__}: {exc})")
        return 2
    audio_seconds = len(pcm) / 2 / rate
    budget = None
    if not args.no_budget:
        try:
            budget = make_budget(Path(args.budget_ledger) if args.budget_ledger else None)
        except Exception as exc:
            print(f"预算台账不可用：{type(exc).__name__}: {exc}")
            return 2
    OUT.mkdir(exist_ok=True)
    results = []
    reserved = []
    print(f"音频 {path.name} {audio_seconds:.2f}s @{rate}Hz  VAD={args.vad}ms\n")
    for model in args.models:
        for mode in args.modes:
            for rnd in range(args.rounds):
                if budget is not None:
                    try:
                        reserved.append(budget.reserve(model, seconds=audio_seconds,
                                                       label=f"{model}/{mode}#{rnd + 1}"))
                    except Exception as exc:
                        print(f"预算拒绝（{model}/{mode}#{rnd + 1}）：{exc}")
                        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                        (OUT / f"realtime-{stamp}.json").write_text(
                            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
                        return 2
                m = await one_run(model, mode, pcm, rate, args.vad)
                m["audio_sha256"] = sha256_file(path)
                m["audio_path"] = str(path)
                m["reserved_cny"] = reserved[-1] if reserved else None
                results.append(m)
                flag = "OK " if not m["errors"] else "ERR"
                print(
                    f"[{flag}] {model:<24} {mode:<6} #{rnd+1} "
                    f"建连 {m['connect_ms']} / 就绪 {m['task_started_ms']} / "
                    f"首中间 {m['first_partial_ms']} / 尾延迟 {m.get('tail_after_release_ms')} / "
                    f"字准 {m.get('char_accuracy')} / 预留 {m['reserved_cny']}"
                )
                if m["errors"]:
                    print("      ", m["errors"][0][:200])
                elif m["text"]:
                    print("       文本:", m["text"][:60])
            print()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = OUT / f"realtime-{stamp}.json"
    target.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(1 for m in results if not m["errors"] and m["text"])
    failed = len(results) - ok
    run_dir = Path(args.run_dir) if args.run_dir else RUNS / f"{datetime.now().strftime('%Y%m%dT%H%M%S')}-bench"
    run_dir.mkdir(parents=True, exist_ok=True)
    detail = {
        "run_id": run_dir.name,
        "at": datetime.now().isoformat(timespec="seconds"),
        "audio": {"path": str(path), "sha256": sha256_file(path), "seconds": round(audio_seconds, 2), "rate": rate},
        "reference": GROUND_TRUTH,
        "models": args.models, "modes": args.modes, "rounds": args.rounds, "vad_ms": args.vad,
        "credential_source": "product-key-store",
        "budget": {"ledger": str(budget.path) if budget else None,
                   "reserved_cny": round(sum(reserved), 6) if reserved else None,
                   "entries": len(reserved)},
        "results": results,
        "summary": {"ok": ok, "failed": failed, "total": len(results)},
        "note": "逐次结果：每轮明细、参考稿、音频哈希与预留费用都记录在此。",
    }
    (run_dir / "result.json").write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"汇总：{ok} 成功 / {failed} 失败 / {len(results)} 总数；明细 {target}")
    print(f"逐次结果 {run_dir / 'result.json'}"
          + (f"；预留费用 {detail['budget']['reserved_cny']} 元" if reserved else ""))
    if not results or failed:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
