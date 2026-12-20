#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""HTTP（非实时）ASR 模型在 40 条 TTS 语料上的横向基准。

用途：把 qwen-audio-3.0/3.1-asr-flash、qwen3-asr-flash 这类走普通调用
（multimodal-generation）的模型，与既有的 fun-asr-realtime 语料结果放在同一
口径下比较：归一 CER、整句一致率、端到端延迟、实际 usage 与折算费用。

只读语料，不投递、不碰剪贴板、不写会话库；每次调用前按 validation/budget.py
预留预算，结果写入 bench/ 目录。默认只跑少量样本，确认请求体形状后再放大。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import statistics
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from validation.budget import Budget  # noqa: E402
from validation.effects_report import distance, normalize  # noqa: E402
from vdict.providers import extract_text  # noqa: E402

CORPUS = ROOT / "validation/20261019-corpus/corpus/corpus.json"
BASELINE = ROOT / "validation/runs/20261020-real/corpus-v1.jsonl"
ENDPOINT = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
ASYNC_ENDPOINT = "https://dashscope.aliyuncs.com/api/v1/services/audio/asr/transcription"
TASK_ENDPOINT = "https://dashscope.aliyuncs.com/api/v1/tasks/"
KEY_ENV = ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY")


def api_key() -> str:
    for name in KEY_ENV:
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()
    from vdict.config import data_root
    from vdict.storage import KeyStore
    return KeyStore(data_root()).get()


def audio_data_url(path: Path) -> str:
    return "data:audio/wav;base64," + base64.b64encode(path.read_bytes()).decode()


def build_payload(model: str, data_url: str, style: str) -> dict:
    if model.startswith("qwen3-asr-flash"):
        content = [{"audio": data_url}]
        parameters = {"asr_options": {"language": "zh", "enable_itn": True}}
    elif style == "input_audio":
        content = [{"type": "input_audio", "input_audio": {"data": data_url}}]
        parameters = {"format": "wav", "sample_rate": 16000}
    else:
        content = [{"audio": data_url}]
        parameters = {"format": "wav", "sample_rate": 16000}
    return {"model": model, "input": {"messages": [{"role": "user", "content": content}]},
            "parameters": parameters}


def legacy_extract_text(data: dict) -> str:
    out = data.get("output") or {}
    text = ""
    choices = out.get("choices") or []
    if choices:
        content = (choices[0].get("message") or {}).get("content")
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            text = "".join(x.get("text", "") for x in content if isinstance(x, dict))
    if not text:
        text = out.get("text") or ""
    if not text and isinstance(out.get("results"), list):
        text = "".join(x.get("text", "") for x in out["results"] if isinstance(x, dict))
    return text.strip()


def call(client: httpx.Client, model: str, data_url: str, style: str, timeout: float) -> tuple[str, dict, float]:
    payload = build_payload(model, data_url, style)
    start = time.perf_counter()
    response = client.post(ENDPOINT, json=payload,
                           headers={"Authorization": f"Bearer {api_key()}",
                                    "Content-Type": "application/json"})
    elapsed = (time.perf_counter() - start) * 1000
    response.raise_for_status()
    return extract_text(response.json()), response.json(), elapsed


def call_async(client: httpx.Client, model: str, data_url: str, timeout: float) -> tuple[str, dict, float]:
    """异步转写任务：提交 → 轮询 → 拉取 transcription_url。"""
    headers = {"Authorization": f"Bearer {api_key()}", "Content-Type": "application/json",
               "X-DashScope-Async": "enable"}
    body = {"model": model, "input": {"file_urls": [data_url]},
            "parameters": {"language_hints": ["zh"]}}
    start = time.perf_counter()
    submit = client.post(ASYNC_ENDPOINT, json=body, headers=headers, timeout=timeout)
    submit.raise_for_status()
    task_id = (submit.json().get("output") or {}).get("task_id")
    if not task_id:
        return "", submit.json(), (time.perf_counter() - start) * 1000
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        time.sleep(0.2)
        query = client.get(TASK_ENDPOINT + task_id, headers={"Authorization": f"Bearer {api_key()}"}, timeout=30).json()
        state = (query.get("output") or {}).get("task_status")
        if state in ("SUCCEEDED", "FAILED", "UNKNOWN"):
            break
    else:
        return "", query, (time.perf_counter() - start) * 1000
    if state != "SUCCEEDED":
        return "", query, (time.perf_counter() - start) * 1000
    results = ((query.get("output") or {}).get("output") or {}).get("results") or []
    url = results[0].get("transcription_url") if results else None
    if not url:
        return "", query, (time.perf_counter() - start) * 1000
    payload = client.get(url, timeout=60).json()
    text = "".join(item.get("text", "") for item in payload.get("transcripts") or [])
    payload["_async_task"] = {"task_id": task_id, "elapsed_ms": (time.perf_counter() - start) * 1000}
    return text.strip(), payload, (time.perf_counter() - start) * 1000


def metrics(rows: list[dict]) -> dict:
    valid = [r for r in rows if r.get("reference")]
    if not valid:
        return {"items": 0}
    edits = sum(distance(normalize(r["reference"]), normalize(r.get("text") or "")) for r in valid)
    chars = sum(len(normalize(r["reference"])) for r in valid)
    exact = sum(1 for r in valid if normalize(r["reference"]) == normalize(r.get("text") or ""))
    lat = sorted(r["elapsed_ms"] for r in valid if isinstance(r.get("elapsed_ms"), (int, float)))
    usage_in = sum((r.get("usage") or {}).get("input_tokens", 0) or 0 for r in valid)
    usage_out = sum((r.get("usage") or {}).get("output_tokens", 0) or 0 for r in valid)
    return {
        "items": len(valid),
        "empty": sum(1 for r in valid if not normalize(r.get("text") or "")),
        "normalized_cer": round(edits / chars, 4) if chars else None,
        "sentence_exact": round(exact / len(valid), 4),
        "p50_ms": round(statistics.median(lat), 1) if lat else None,
        "p95_ms": round(lat[min(len(lat) - 1, int(len(lat) * 0.95))], 1) if lat else None,
        "input_tokens": usage_in,
        "output_tokens": usage_out,
    }


def baseline_rows() -> list[dict]:
    rows = []
    if not BASELINE.exists():
        return rows
    for line in BASELINE.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        attempts = row.get("attempts") or []
        asr = next((a for a in attempts if a.get("kind") == "asr"), {})
        rows.append({
            "reference": row.get("reference"),
            "text": row.get("text") or (row.get("previews") or [{}])[-1].get("text") or "",
            "elapsed_ms": asr.get('release_to_done_ms'),
            "usage": asr.get("usage") or {},
        })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="qwen-audio-3.1-asr-flash")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument('--yes', action='store_true', help='明确执行付费请求；默认只显示计划')
    parser.add_argument('--max-calls', type=int, default=3, help='本批最多新增付费请求')
    parser.add_argument('--max-cost', type=float, default=.01, help='本批最高预留费用，元')
    parser.add_argument('--fresh', action='store_true', help='绕过相同音频和参数的成功缓存')
    parser.add_argument("--style", default="input_audio", choices=["input_audio", "audio"])
    parser.add_argument("--mode", default="sync", choices=["sync", "async"])
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    if args.limit < 1 or args.max_calls < 1 or args.max_cost <= 0:
        parser.error('limit/max-calls/max-cost 必须大于零')
    if args.model.endswith('-filetrans') != (args.mode == 'async'):
        parser.error('filetrans 模型必须使用 --mode async，普通模型使用 sync')

    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))["items"][: args.limit]
    budget = Budget()
    plan_cost = sum(budget.estimate(args.model, float(item['seconds'])) for item in corpus)
    if not args.yes:
        print(json.dumps({'mode': 'plan_only', 'items': len(corpus), 'reservation_cny': plan_cost, 'max_calls': args.max_calls, 'max_cost': args.max_cost, 'note': '复用历史分析优先；执行需 --yes，无自动扩轮'}, ensure_ascii=False))
        return 0
    cache = {}
    for path in sorted((ROOT / 'bench').glob('asr-http-*.jsonl')):
        for line in path.read_text(encoding='utf-8').splitlines():
            try: row = json.loads(line)
            except ValueError: continue
            if row.get('cache_key') and row.get('status') == 'complete' and row.get('text'):
                cache[row['cache_key']] = row
    rows: list[dict] = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(args.out or ROOT / "bench" / f"asr-http-{args.model}-{stamp}.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    raw_dump = out.with_suffix(".raw.json")

    paid_calls = 0
    reserved = 0.0
    with httpx.Client(timeout=90) as client:
        for item in corpus:
            path = Path(item["path"])
            seconds = float(item["seconds"])
            cache_key = hashlib.sha256(path.read_bytes() + json.dumps([args.model, args.mode, args.style, 'provider-parser-v2'], ensure_ascii=True).encode()).hexdigest()
            if not args.fresh and cache_key in cache:
                row = {**cache[cache_key], 'cached': True}
                rows.append(row)
                with out.open('a', encoding='utf-8') as handle:
                    handle.write(json.dumps(row, ensure_ascii=False) + '\n')
                continue
            amount = budget.estimate(args.model, seconds)
            if paid_calls >= args.max_calls or reserved + amount > args.max_cost:
                print('本批请求数或预算已达到上限；未发送剩余音频。', file=sys.stderr)
                return 2
            budget.reserve(model=args.model, seconds=seconds, kind="asr")
            paid_calls += 1
            reserved += amount
            try:
                if args.mode == "async":
                    text, data, elapsed = call_async(client, args.model, audio_data_url(path), 90)
                else:
                    text, data, elapsed = call(client, args.model, audio_data_url(path), args.style, 90)
                status, error = ('complete', None) if text else ('failed', 'empty transcript')
            except Exception as exc:  # noqa: BLE001 - 基准脚本需要记录失败原因
                text, data, elapsed, status, error = "", {}, 0.0, "failed", f"{type(exc).__name__}: {exc}"[:300]
            row = {"label": f"corpus-{item['index']}", "index": item["index"],
                   "reference": item["text"], "text": text, "model": args.model,
                   "audio_seconds": seconds, "elapsed_ms": round(elapsed, 1), "status": status,
                   "error": error, "usage": data.get("usage") or {}}
            row.update(cache_key=cache_key, cached=False)
            rows.append(row)
            with out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            if not raw_dump.exists():
                raw_dump.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {"model": args.model, "style": args.style, 'paid_calls': paid_calls, 'reserved_cny': reserved,
               "result": metrics(rows), "out": str(out)}
    base = baseline_rows()
    if base:
        summary["baseline_fun_asr_realtime"] = metrics(base)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if rows and all(r.get('status') == 'complete' for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
