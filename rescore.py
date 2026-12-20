"""重新给 bench/realtime-*.json 里的识别结果打分。

口径：
  - 逐项绑定参考稿（结果文件里的 reference 优先，旧文件按音频时长回退并标注）
  - 同时输出原始 CER 与归一 CER（数字转中文，避免 ITN 被误判）
  - 组级指标用有效样本的 CER 中位数/均值，另报有效数与失败率
  - 最高相似度只标为「最佳样本」，不代表整组准确率

用法：
    python rescore.py              # 汇总所有历史结果
    python rescore.py --json       # 输出机器可读结果
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

REF1 = "帮我记一下明天下午三点和产品组对齐语音输入功能的验收标准"
REF2 = "今天下午我们复盘一下三季度的目标把三万五千块预算和接口接入方案定下来另外记得给小赵同步一下进度"

CN = "零一二三四五六七八九"
UNIT = ["", "十", "百", "千"]
BIG = ["", "万", "亿", "万亿"]


def _four(s: str) -> str:
    out, zero = "", False
    for i, ch in enumerate(s):
        d, pos = int(ch), len(s) - 1 - i
        if d == 0:
            if out:
                zero = True
            continue
        if zero:
            out += "零"
            zero = False
        if not (d == 1 and pos == 1 and not out):
            out += CN[d]
        out += UNIT[pos]
    return out


def num_to_cn(n: int) -> str:
    """把非负整数写成中文读法，只用于归一化比较。"""
    if n == 0:
        return "零"
    chunks, parts = [], []
    while n:
        chunks.append(n % 10000)
        n //= 10000
    for idx, c in enumerate(chunks):
        if c:
            parts.append(_four(str(c)) + BIG[idx])
        elif parts and not parts[-1].endswith("零"):
            parts.append("零")
    return "".join(reversed(parts))


def norm(text: str) -> str:
    text = re.sub(r"[，。、！？；：\s,.\!?;:\"'（）()《》\-—…]+", "", text or "")
    text = re.sub(r"\d+", lambda m: num_to_cn(int(m.group())), text)
    text = text.replace("畕", "亩")
    return text


def distance(a: str, b: str) -> int:
    """Levenshtein 编辑距离（字符级）。"""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(ref: str, got: str) -> float | None:
    ref = ref or ""
    if not ref:
        return None
    return round(distance(ref, got or "") / len(ref), 3)


def pick_ref(seconds: float) -> tuple[str, str]:
    if seconds and seconds > 7.5:
        return REF2, "duration-heuristic"
    return REF1, "duration-heuristic"


ASSETS = Path(__file__).resolve().parent / "validation" / "assets"
CORPUS = Path(__file__).resolve().parent / "validation" / "20261019-corpus" / "corpus" / "corpus.json"
STRONG_SOURCES = ("recorded", "asset-hash", "corpus-hash")


def reference_registry() -> tuple[dict, list[dict]]:
    """sha256 → reference text, plus the duration fallback table."""
    registry: dict[str, dict] = {}
    fallback: list[dict] = []
    manifest = ASSETS / "manifest.json"
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        for name, item in (data.get("assets") or {}).items():
            registry[item["sha256"]] = {"reference": item["reference"], "source": "asset-hash",
                                        "origin": name, "seconds": item.get("seconds")}
            if item.get("seconds"):
                fallback.append({"seconds": float(item["seconds"]), "reference": item["reference"],
                                 "origin": name, "source": "asset-hash"})
    if CORPUS.is_file():
        corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
        for item in corpus.get("items") or []:
            path = Path(item.get("path") or "")
            if not path.is_file():
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            registry[digest] = {"reference": item.get("text") or "", "source": "corpus-hash",
                                "origin": path.name, "seconds": item.get("seconds")}
    return registry, fallback


def bind_reference(item: dict, registry: dict, fallback: list[dict]) -> dict:
    """Bind a sample to a reference: recorded first, then sha256, then duration fallback."""
    if item.get("reference"):
        return {"reference": item["reference"], "source": "recorded", "origin": item.get("_src", "")}
    digest = item.get("audio_sha256")
    if not digest and item.get("audio_path"):
        path = Path(item["audio_path"])
        if path.is_file():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest and digest in registry:
        entry = registry[digest]
        return {"reference": entry["reference"], "source": entry["source"], "origin": entry["origin"]}
    seconds = item.get("audio_seconds")
    if seconds:
        matches = [entry for entry in fallback
                   if abs(float(entry["seconds"]) - float(seconds)) <= 0.25]
        if len(matches) == 1:
            entry = matches[0]
            return {"reference": entry["reference"], "source": "duration-fallback",
                    "origin": entry["origin"]}
    return {"reference": "", "source": "none", "origin": ""}


def load_rows(directory=None) -> list[dict]:
    base = Path(directory).resolve() if directory else Path(__file__).parent / "bench"
    rows = []
    for path in sorted(base.glob("realtime-*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data if isinstance(data, list) else data.get("rows", []):
            item["_src"] = path.name
            rows.append(item)
    return rows


def score(item: dict, registry: dict, fallback: list[dict]) -> dict:
    binding = bind_reference(item, registry, fallback)
    ref = binding["reference"]
    text = item.get("text") or ""
    errors = item.get("errors") or []
    valid = not errors and bool(text.strip())
    raw = cer(ref, text)
    normalized = cer(norm(ref), norm(text)) if ref else None
    return {
        "source": item.get("_src"), "model": item.get("model"), "mode": item.get("mode"),
        "reference": ref, "reference_source": binding["source"], "reference_origin": binding["origin"],
        "bound": binding["source"] in STRONG_SOURCES,
        "valid": valid, "errors": errors,
        "raw_cer": raw, "normalized_cer": normalized,
        "char_accuracy_similarity": item.get("char_accuracy"),
        "tail_after_release_ms": item.get("tail_after_release_ms"),
        "text": text,
    }


def summarize(scored: list[dict]) -> list[dict]:
    groups: dict[tuple[str, str], list[dict]] = {}
    for item in scored:
        groups.setdefault((item["model"], item["mode"]), []).append(item)
    out = []
    for (model, mode), items in sorted(groups.items()):
        valid = [x for x in items if x["valid"]]
        strong = [x for x in valid if x["bound"]]
        weak = [x for x in valid if not x["bound"]]
        raws = sorted(x["raw_cer"] for x in strong if x["raw_cer"] is not None)
        norms = sorted(x["normalized_cer"] for x in strong if x["normalized_cer"] is not None)
        weak_norms = sorted(x["normalized_cer"] for x in weak if x["normalized_cer"] is not None)
        tails = sorted(x["tail_after_release_ms"] for x in valid
                       if x["tail_after_release_ms"] is not None)
        out.append({
            "model": model, "mode": mode, "samples": len(items), "valid": len(valid),
            "failed": len(items) - len(valid),
            "bound": len(strong), "weak_binding": len(weak),
            "failure_rate": round((len(items) - len(valid)) / len(items), 3) if items else None,
            "raw_cer_median": round(statistics.median(raws), 3) if raws else None,
            "raw_cer_mean": round(statistics.fmean(raws), 3) if raws else None,
            "normalized_cer_median": round(statistics.median(norms), 3) if norms else None,
            "normalized_cer_mean": round(statistics.fmean(norms), 3) if norms else None,
            "weak_normalized_cer_median": round(statistics.median(weak_norms), 3) if weak_norms else None,
            "best_sample_cer": round(min(norms), 3) if norms else None,
            "tail_p50_ms": round(statistics.median(tails)) if tails else None,
        })
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="复评 bench/realtime-*.json")
    ap.add_argument("--dir", help="结果目录，默认项目 bench/")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = ap.parse_args(argv)

    if args.dir and not Path(args.dir).is_dir():
        print(f"结果目录不存在：{args.dir}", file=sys.stderr)
        return 2
    rows = load_rows(args.dir)
    if not rows:
        print("没有历史结果：无法评估（视为未完成）。", file=sys.stderr)
        return 2
    registry, fallback = reference_registry()
    scored = [score(r, registry, fallback) for r in rows]
    groups = summarize(scored)
    valid = sum(1 for x in scored if x["valid"])
    bound = sum(1 for x in scored if x["valid"] and x["bound"])

    if args.json:
        print(json.dumps({"samples": len(scored), "valid": valid, "bound": bound,
                          "failed": len(scored) - valid, "groups": groups,
                          "items": scored}, ensure_ascii=False, indent=2))
        return 0 if valid else 2

    print(f"样本 {len(scored)}，有效 {valid}，强绑定 {bound}，失败 {len(scored) - valid}")
    print(f"{'模型':<26}{'模式':<7}{'n':>3}{'有效':>5}{'强绑定':>7}{'失败率':>8}{'原始CER中位':>12}"
          f"{'归一CER中位':>12}{'弱绑定CER':>10}{'最佳样本':>9}{'尾延迟中位':>11}")
    print("-" * 108)
    for g in groups:
        tail = f"{g['tail_p50_ms']}ms" if g["tail_p50_ms"] else "-"
        print(f"{g['model']:<26}{g['mode']:<7}{g['samples']:>3}{g['valid']:>5}{g['bound']:>5}"
              f"{g['failure_rate']:>8.3f}{g['raw_cer_median'] if g['raw_cer_median'] is not None else '-':>12}"
              f"{g['normalized_cer_median'] if g['normalized_cer_median'] is not None else '-':>12}"
              f"{g['weak_normalized_cer_median'] if g['weak_normalized_cer_median'] is not None else '-':>10}"
              f"{g['best_sample_cer'] if g['best_sample_cer'] is not None else '-':>9}"
              f"{tail:>11}")

    print("\n逐项结果（原始CER / 归一CER；参考稿绑定方式）")
    labels = {"recorded": "文件内记录", "asset-hash": "素材哈希", "corpus-hash": "语料哈希",
              "duration-fallback": "时长回退(弱)", "none": "未绑定"}
    for item in scored:
        flag = "OK " if item["valid"] else "ERR"
        ref = labels.get(item["reference_source"], item["reference_source"])
        print(f"  [{flag}] {item['source']:<31}{item['model']:<24}{item['mode']:<7}"
              f"{item['raw_cer'] if item['raw_cer'] is not None else '-':<6}"
              f"{item['normalized_cer'] if item['normalized_cer'] is not None else '-':<6}"
              f"参考={ref}  {item['text'][:30]}"
              + (f"  错误={item['errors'][0][:60]}" if item["errors"] else ""))

    print("\n注：最佳样本只代表该组单条最高分，不能作为整组准确率；组级看 CER 与失败率。")
    if bound == 0 and valid:
        print("警告：没有强绑定样本，组级 CER 不可用；只有按时长回退的弱绑定参考稿。")
    return 0 if valid else 2


if __name__ == "__main__":
    raise SystemExit(main())
