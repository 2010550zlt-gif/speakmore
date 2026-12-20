"""Compare local ASR benchmark runs against the frozen cloud baseline on the same corpus.

Reports raw CER and numeral-form-insensitive CER, because models differ in whether they
emit "三点" or "3点"; the corpus references are written with Chinese numerals.

  python -X utf8 validation/compare_local.py
"""
from __future__ import annotations

import glob
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from validation.effects_report import distance, normalize  # same normalization as the frozen cloud gate

NUMERALS = "〇零一二两三四五六七八九十百千万点亿"
FOLD = re.compile(f"[0-9{NUMERALS}]+")


def fold_numerals(text: str) -> str:
    return FOLD.sub("#", text)


def corpus_refs():
    data = json.loads((ROOT / "validation/20261019-corpus/corpus/corpus.json").read_text(encoding="utf-8"))
    items = data.get("items") if isinstance(data, dict) else data
    if items is None:
        items = next(iter(data.values()))
    return {int(i["index"]): i["text"] for i in items}


def score(pairs):
    raw_ref = sum(len(normalize(r)) for r, _ in pairs)
    raw_e = sum(distance(normalize(r), normalize(h)) for r, h in pairs)
    fold_ref = sum(len(fold_numerals(normalize(r))) for r, _ in pairs)
    fold_e = sum(distance(fold_numerals(normalize(r)), fold_numerals(normalize(h))) for r, h in pairs)
    exact = sum(1 for r, h in pairs if normalize(r) == normalize(h) and normalize(r))
    return {"ref_chars": raw_ref, "cer": round(raw_e / raw_ref, 4), "cer_numeral_folded": round(fold_e / fold_ref, 4),
            "edits": raw_e, "edits_folded": fold_e, "sentence_exact": exact, "n": len(pairs)}


def cloud():
    rows = [json.loads(l) for l in (ROOT / "validation/runs/20261020-real/corpus-v1.jsonl").read_text(encoding="utf-8").splitlines()]
    by = {int(r["label"].split("-")[1]): r for r in rows}
    refs = corpus_refs()
    pairs = [(refs[i], by[i]["text"]) for i in sorted(by)]
    out = score(pairs)
    lat = sorted(float(r["release_to_asr_ms"]) for r in rows)
    out.update({"name": "cloud fun-asr-realtime (WebSocket)", "p50_ms": round(lat[len(lat) // 2], 1),
                "p95_ms": round(lat[int(len(lat) * .95)], 1)})
    return out


def local(path):
    rows = [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines()]
    s = next(r["summary"] for r in rows if "summary" in r)
    data = [r for r in rows if "summary" not in r]
    out = score([(r["ref"], r["hyp"]) for r in data])
    empty = sum(1 for r in data if not r["hyp"].strip())
    name = f"local {s['model']} t{s['threads']} itn={s.get('itn', 'on')}"
    if s.get("hotwords"):
        name += " +hotwords"
    if empty:
        name += f" (empty={empty}/{len(data)})"
    out.update({"name": name, "p50_ms": round(s["decode_ms_p50"], 1),
                "p95_ms": round(s["decode_ms_p95"], 1), "rtf": s["mean_rtf"], "load_s": s["load_seconds"], "rss_mb": s["peak_rss_mb"]})
    return out


def main():
    runs = [cloud()] + [local(p) for p in sorted(glob.glob(str(ROOT / "bench/local-*.jsonl")))]
    cols = ("name", "n", "cer", "cer_numeral_folded", "sentence_exact", "p50_ms", "p95_ms", "rtf", "load_s", "rss_mb")
    print("| " + " | ".join(cols) + " |")
    print("|" + "---|" * len(cols))
    for r in runs:
        print("| " + " | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols) + " |")
    out = ROOT / "reports/local-vs-cloud.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(runs, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\nwrote", out)


if __name__ == "__main__":
    main()
