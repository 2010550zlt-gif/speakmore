"""Controlled-variable AB matrix for SpeakMore local ASR optimisations.

Model layer  : bench_local.py raw-decode runs on corpus v2 (one process per model config,
               fuzzy-hotword post metrics measured in the same run as postprocess_effects).
Product layer: sm.py local test file replays through the real Core/VAD/tail pipeline with
               temporary --set config overrides (product config.json is never modified).

Run from the repository root:
  python -X utf8 validation/ab_matrix.py --layer model
  python -X utf8 validation/ab_matrix.py --layer product
  python -X utf8 validation/ab_matrix.py --only P2 P4
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vdict.config import data_root  # noqa: E402

CORPUS = ROOT / "validation/20261101-corpus/corpus.json"
PRODUCT_CONFIG = ROOT / "config.example.json"
MODEL_2025 = str(data_root() / "models" / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09")

MODEL_RUNS = [
    ("M-a1", ["--model", "sensevoice-zh", "--itn", "on"]),
    ("M-a2", ["--model", "sensevoice-zh", "--itn", "off"]),
    ("M-a3", ["--model", "sensevoice", "--itn", "on"]),
    ("M-a4", ["--model", "sensevoice", "--itn", "off"]),
    ("M-z1", ["--model", "sensevoice-zh", "--itn", "on", "--language", "zh"]),
    ("M-z2", ["--model", "sensevoice", "--itn", "off", "--language", "zh"]),
]
PRODUCT_RUNS = [
    ("P0", []),
    ("P1", ["--set", 'language=""']),
    ("P2", ["--set", "local_itn=false"]),
    ("P3", ["--set", 'local_model_dir="%s"' % MODEL_2025]),
    ("P4", ["--set", "local_threads=6"]),
]


def run_process(cmd, log_path: Path) -> int:
    with log_path.open("w", encoding="utf-8", errors="replace") as fh:
        return subprocess.run(cmd, cwd=str(ROOT), stdout=fh, stderr=subprocess.STDOUT).returncode


def tail_summary(jsonl: Path) -> dict:
    last = {}
    for line in jsonl.read_text(encoding="utf-8").splitlines():
        obj = json.loads(line)
        if "summary" in obj:
            last = obj["summary"]
    return last


def slim(summary: dict, layer: str) -> dict:
    keys = ("cer", "folded_cer", "sentence_exact", "term_recall", "n", "errors")
    out = {k: summary.get(k) for k in keys}
    out["by_tag_cer"] = {tag: block["cer"] for tag, block in (summary.get("by_tag") or {}).items()}
    out["by_tag_folded_cer"] = {tag: block["folded_cer"] for tag, block in (summary.get("by_tag") or {}).items()}
    post = summary.get("postprocess_effects")
    if post:
        out["post"] = {k: post.get(k) for k in ("cer", "folded_cer", "sentence_exact", "term_recall")}
        out["post_by_tag_cer"] = {tag: block["cer"] for tag, block in (post.get("by_tag") or {}).items()}
    if layer == "model":
        out["decode_ms_p50"] = summary.get("decode_ms_p50")
        out["decode_ms_p95"] = summary.get("decode_ms_p95")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--layer", choices=("model", "product", "all"), default="all")
    ap.add_argument("--only", nargs="*", default=None, help="run only these ids (M-*/P-*)")
    ap.add_argument("--limit", type=int, default=0, help="clip cap for both layers (0 = full corpus)")
    ap.add_argument("--out-dir", default="")
    args = ap.parse_args()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    outdir = Path(args.out_dir) if args.out_dir else ROOT / "validation/runs" / (stamp + "-ab-matrix")
    outdir.mkdir(parents=True, exist_ok=True)
    results, meta = {}, {"started_utc": stamp, "corpus": str(CORPUS), "limit": args.limit}

    selected_model = [r for r in MODEL_RUNS if not args.only or r[0] in args.only]
    selected_product = [r for r in PRODUCT_RUNS if not args.only or r[0] in args.only]

    if args.layer in ("model", "all") and selected_model:
        for mid, flags in selected_model:
            limit = ["--limit", str(args.limit)] if args.limit else []
            cmd = [sys.executable, "-X", "utf8", "bench_local.py", *flags, "--threads", "4",
                   "--hotwords-from", str(PRODUCT_CONFIG), "--corpus", str(CORPUS), *limit,
                   "--out", str(outdir / (mid + ".jsonl"))]
            t0 = time.perf_counter()
            code = run_process(cmd, outdir / (mid + ".log"))
            summary = tail_summary(outdir / (mid + ".jsonl"))
            results[mid] = {"cmd": cmd[3:], "exit": code, "seconds": round(time.perf_counter() - t0, 1),
                            **slim(summary, "model")}
            print(mid, json.dumps({k: results[mid][k] for k in ("cer", "folded_cer", "term_recall")}, ensure_ascii=False), flush=True)

    if args.layer in ("product", "all") and selected_product:
        limit = str(args.limit or 80)
        for pid, extra in selected_product:
            run_dir = outdir / pid
            cmd = [sys.executable, "-X", "utf8", "sm.py", "local", "test", "--engine", "local",
                   "--corpus", str(CORPUS), "--limit", limit, "--run-dir", str(run_dir), *extra]
            t0 = time.perf_counter()
            code = run_process(cmd, outdir / (pid + ".log"))
            report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
            strat = report.get("stratified") or {}
            results[pid] = {"cmd": cmd[3:], "exit": code, "seconds": round(time.perf_counter() - t0, 1),
                            "functional": report.get("functional", {}).get("status"),
                            "tail_p50_ms": (report.get("performance") or {}).get("p50_ms"),
                            "tail_p95_ms": (report.get("performance") or {}).get("p95_ms"),
                            "config_overrides": report.get("config_overrides"),
                            **slim({**strat.get("overall", {}), "by_tag": strat.get("by_tag", {})}, "product")}
            print(pid, json.dumps({k: results[pid][k] for k in ("cer", "folded_cer", "tail_p95_ms")}, ensure_ascii=False), flush=True)

        base = outdir / "P0"
        if base.exists() and "P0" not in results and (base / "report.json").exists():
            results["P0"] = {"note": "report reused from this run dir (P0 not re-executed)"}
        if base.exists():
            from vdict.hotword_post import apply_hotwords
            from validation.local_integration import stratify
            report = json.loads((base / "report.json").read_text(encoding="utf-8"))
            hw = json.loads(PRODUCT_CONFIG.read_text(encoding="utf-8")).get("asr_hotwords") or {}
            rows = [{**r, "text": apply_hotwords(r.get("text") or "", hw)} for r in report["rows"]]
            post = stratify(rows, hw)
            results["P0-post"] = {"derived_from": "P0 rows + fuzzy hotword post-process (latin only)",
                                  **slim({**post["overall"], "by_tag": post["by_tag"]}, "product")}

    matrix = {"meta": meta, "results": results}
    (outdir / "matrix-report.json").write_text(json.dumps(matrix, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote", outdir / "matrix-report.json")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.exit(main())
