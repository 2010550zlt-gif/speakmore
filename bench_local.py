"""Local ASR benchmark on the labeled TTS corpus, same CER normalization as the cloud baseline.

Run with the isolated venv, e.g.
  python bench_local.py --model sensevoice --threads 1
"""
from __future__ import annotations

import argparse
import array
import ctypes
import ctypes.wintypes
import glob
import json
import statistics
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "validation"))
from effects_report import distance, normalize  # noqa: E402
from vdict.config import data_root  # noqa: E402

MODELS_DIR = data_root() / "models"
TAGS = {
    "sensevoice": ("sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09", "sense_voice"),
    "sensevoice-zh": ("sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17", "sense_voice"),
    "funasr-nano": ("sherpa-onnx-funasr-nano-int8-2025-12-30", "funasr_nano"),
    "firered-ctc": ("sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25", "fire_red_asr_ctc"),
    "qwen3-asr": ("sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25", "qwen3_asr"),
}


def peak_rss_mb():
    class PMC(ctypes.Structure):
        _fields_ = [("cb", ctypes.wintypes.DWORD), ("PageFaultCount", ctypes.wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t)] + \
                   [("Q%u" % i, ctypes.c_size_t) for i in range(4)] + \
                   [("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    info = PMC()
    info.cb = ctypes.sizeof(PMC)
    for lib, fn in (("kernel32", "K32GetProcessMemoryInfo"), ("psapi", "GetProcessMemoryInfo")):
        try:
            if getattr(ctypes.WinDLL(lib), fn)(ctypes.c_void_p(-1), ctypes.byref(info), info.cb):
                return info.PeakWorkingSetSize / 1048576
        except AttributeError:
            continue
    return None


def read_wav(path):
    with wave.open(str(path), "rb") as w:
        rate, ch, width, frames = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(frames)
    if width != 2:
        raise ValueError(f"unsupported sample width {width}")
    samples = array.array("h", raw)
    if ch > 1:
        samples = array.array("h", [sum(samples[i:i + ch]) / ch for i in range(0, len(samples), ch)])
    return [s / 32768.0 for s in samples], rate


def find(dir_path, *patterns):
    for pat in patterns:
        hits = sorted(glob.glob(str(Path(dir_path) / pat)))
        if hits:
            return hits[0]
    raise SystemExit(f"missing file for {patterns} in {dir_path}")


def build(tag, threads, provider, itn=True, hotwords="", model_dir="", language=""):
    import sherpa_onnx
    R = sherpa_onnx.OfflineRecognizer
    root, kind = TAGS[tag]
    d = Path(model_dir) if model_dir else MODELS_DIR / root
    if not d.is_dir():
        raise SystemExit(f"model directory not extracted: {d}")
    if kind == "sense_voice":
        return R.from_sense_voice(model=find(d, "model.int8.onnx", "model.onnx"), tokens=find(d, "tokens.txt"),
                                  num_threads=threads, provider=provider, use_itn=itn, language=language)
    if kind == "fire_red_asr_ctc":
        return R.from_fire_red_asr_ctc(model=find(d, "model.int8.onnx", "model.onnx"), tokens=find(d, "tokens.txt"),
                                       num_threads=threads, provider=provider)
    if kind == "funasr_nano":
        return R.from_funasr_nano(encoder_adaptor=find(d, "*encoder_adaptor*int8*", "*encoder_adaptor*"),
                                  llm=find(d, "*llm*int8*", "*llm*"), embedding=find(d, "*embedding*int8*", "*embedding*"),
                                  tokenizer=find(d, "Qwen3-0.6B", "tokenizer*", "*.model"), num_threads=threads, provider=provider,
                                  itn=itn, language="")
    if kind == "qwen3_asr":
        return R.from_qwen3_asr(conv_frontend=find(d, "conv_frontend.onnx", "*conv_frontend*onnx"),
                                encoder=find(d, "encoder.int8.onnx", "encoder*onnx"),
                                decoder=find(d, "decoder.int8.onnx", "decoder*onnx"),
                                tokenizer=find(d, "tokenizer", "tokenizer*"),
                                num_threads=threads, provider=provider, feature_dim=128,
                                max_total_len=1024, max_new_tokens=256,
                                hotwords=hotwords)
    raise SystemExit("unknown model kind")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, choices=sorted(TAGS))
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--provider", default="cpu")
    ap.add_argument("--itn", choices=("on", "off"), default="on")
    ap.add_argument("--hotwords", default="", help="comma-separated hotwords (qwen3-asr only)")
    ap.add_argument("--model-dir", default="", help="override the extracted model directory")
    ap.add_argument("--language", default="", choices=("", "auto", "zh", "en", "ja", "ko", "yue"),
                    help="forced language for sense_voice ('' or auto = detector)")
    ap.add_argument("--hotwords-from", default="", help="json file with asr_hotwords; fuzzy post-process before scoring")
    ap.add_argument("--corpus", default=str(ROOT / "validation" / "20261019-corpus" / "corpus" / "corpus.json"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    import re as _re
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from vdict.hotword_post import apply_hotwords

    post_terms = None
    if args.hotwords_from:
        doc = json.loads(Path(args.hotwords_from).read_text(encoding="utf-8"))
        post_terms = doc.get("asr_hotwords", doc)

    items = json.loads(Path(args.corpus).read_text(encoding="utf-8"))
    if isinstance(items, dict):
        items = items.get("items") or next(iter(items.values()))
    if args.limit:
        items = items[: args.limit]

    language = "" if args.language in ("", "auto") else args.language
    t0 = time.perf_counter()
    rec = build(args.model, args.threads, args.provider, args.itn == "on", args.hotwords, args.model_dir, language)
    load_s = time.perf_counter() - t0

    def fold_digits(text):
        return _re.sub(r"\d+(?:[.,]\d+)*", "#", text)

    def run(path):
        samples, rate = read_wav(path)
        stream = rec.create_stream()
        stream.accept_waveform(rate, samples)
        at = time.perf_counter()
        rec.decode_stream(stream)
        return stream.result.text, (time.perf_counter() - at) * 1000, len(samples) / rate

    run(items[0]["path"])  # warm the runtime; excluded from metrics

    rows = []
    for it in items:
        try:
            hyp, ms, secs = run(it["path"])
            err = None
        except Exception as exc:
            hyp, ms, secs, err = "", 0.0, float(it.get("seconds") or 0.0), f"{type(exc).__name__}: {exc}"
        hyp_raw = hyp
        if post_terms:
            hyp = apply_hotwords(hyp, post_terms)
        rows.append({"index": it["index"], "tags": it.get("tags") or ["legacy"], "ref": it["text"],
                     "hyp_raw": hyp_raw, "hyp": hyp,
                     "audio_seconds": round(secs, 3), "decode_ms": round(ms, 1), "rtf": round(ms / 1000 / secs, 4) if secs else None,
                     "error": err})
        print(f"[{it['index']:>2}] {ms:7.1f}ms | {hyp_raw}", flush=True)

    def scored_rows(post: bool):
        out_rows = []
        for r in rows:
            hyp = r["hyp"] if post else r["hyp_raw"]
            ref_n, hyp_n = normalize(r["ref"]), normalize(hyp)
            ed = distance(ref_n, hyp_n)
            fd = distance(fold_digits(ref_n), fold_digits(hyp_n))
            ref_terms = [t for t in (post_terms or {}) if t.lower() in ref_n.lower()]
            hits = sum(1 for t in ref_terms if t.lower() in hyp_n.lower())
            out_rows.append({**r, "ref_chars": len(ref_n), "edits": ed,
                             "folded_edits": fd, "term_hits": hits, "ref_term_count": len(ref_terms),
                             "exact": ref_n == hyp_n and bool(ref_n)})
        return out_rows

    def aggregate(rs):
        chars = sum(r["ref_chars"] for r in rs)
        terms = sum(r["ref_term_count"] for r in rs)
        return {"n": len(rs),
                "cer": round(sum(r["edits"] for r in rs) / max(1, chars), 4),
                "folded_cer": round(sum(r["folded_edits"] for r in rs) / max(1, chars), 4),
                "sentence_exact": sum(1 for r in rs if r["exact"]),
                "term_recall": round(sum(r["term_hits"] for r in rs) / terms, 4) if terms else None}

    def stratified(scored):
        out = aggregate(scored)
        by_tag = {}
        for tag in sorted({t for r in scored for t in r["tags"]}):
            by_tag[tag] = aggregate([r for r in scored if tag in r["tags"]])
        out["by_tag"] = by_tag
        return out

    scored = scored_rows(False)
    lat = sorted(r["decode_ms"] for r in rows)
    summary = {
        "model": args.model, "threads": args.threads, "itn": args.itn, "hotwords": args.hotwords,
        "model_dir": args.model_dir or None, "language": args.language, "provider": args.provider,
        "load_seconds": round(load_s, 3), "peak_rss_mb": round(peak_rss_mb() or 0, 1),
        "audio_seconds_total": round(sum(r["audio_seconds"] for r in rows), 2),
        "decode_ms_p50": lat[len(lat) // 2], "decode_ms_p95": lat[min(len(lat) - 1, int(len(lat) * .95))],
        "decode_ms_max": lat[-1], "decode_ms_min": lat[0],
        "mean_rtf": round(statistics.mean(r["rtf"] for r in rows if r["rtf"]), 4),
        "errors": sum(1 for r in rows if r["error"]),
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "corpus": args.corpus,
    }
    summary.update(stratified(scored))
    if post_terms:
        summary["postprocess_effects"] = stratified(scored_rows(True))
    out = Path(args.out or (ROOT / "bench" / f"local-{args.model}-t{args.threads}.jsonl"))
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        for r in scored:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        fh.write(json.dumps({"summary": summary}, ensure_ascii=False) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("wrote", out)


if __name__ == "__main__":
    main()
