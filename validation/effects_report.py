"""Post-run effect metrics for the labeled TTS corpus.

Reads the raw JSONL produced by real_acceptance.py; never fabricates samples.
Accuracy is synthetic-TTS-only and is reported separately from human speech.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "validation/20261019-corpus/corpus/corpus.json"
RUN = ROOT / "validation/runs/20261020-real"

# Each concept lists acceptable surface forms. ITN may turn Chinese numerals into digits.
NUMBERS = {
    0: [("三点", "3点")],
    3: [("周五", "星期五", "礼拜五")],
    4: [("星期三", "周三", "礼拜三"), ("十点半", "10点半", "10:30"), ("三号", "3号")],
    6: [("一二三四五", "12345", "1 2 3 4 5", "1、2、3、4、5", "一、二、三、四、五"), ("十月十八号", "10月18号", "10月18日")],
    19: [("九十五分位", "95分位", "95%分位")],
    28: [("二点三点一", "2.3.1")],
    35: [("四种", "4种")],
}
NAMES = {
    9: [("Alt", "alt"), ("V", "v")],
    10: [("Esc", "esc")],
    12: [("微信",)],
    13: [("浏览器",), ("记事本",), ("代码编辑器",)],
    25: [("UIPI", "uipi")],
    26: [("微信",)],
    37: [("JSON", "json")],
}
NEGATIONS = {
    8: ["不应该", "不应"],
    11: ["不能", "不可"],
    14: ["不要", "保持原意不变", "不改变"],
    15: ["不能", "也不能", "不得"],
    22: ["放弃"],
    23: ["不把", "不将"],
    24: ["不要", "不得"],
    26: ["不要", "不得"],
    33: ["不支持", "无法"],
    39: ["没有", "也没有"],
}
ENGLISH = {9, 25, 37}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(c for c in text if not unicodedata.category(c).startswith(("P", "Z", "C")))


def distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        nxt = [i]
        for j, y in enumerate(b, 1):
            nxt.append(min(nxt[-1] + 1, row[j] + 1, row[j - 1] + (x != y)))
        row = nxt
    return row[-1]


def percentile(values, q):
    values = sorted(values)
    if not values:
        return None
    return values[min(len(values) - 1, math.ceil(len(values) * q) - 1)]


def read_rows(path: Path):
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f'Invalid JSON evidence in {path}: {exc}') from exc
    return rows


def surface_hit(text: str, alternatives) -> bool:
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or "")).lower()
    return any(re.sub(r"\s+", "", a).lower() in compact for a in alternatives)


def raw_digits(text: str):
    return set(re.findall(r"\d+(?:[.,]\d+)*", unicodedata.normalize("NFKC", text or "")))


def corpus_records():
    data = json.loads(CORPUS.read_text(encoding="utf-8"))
    records = []
    for item in data["items"]:
        path = Path(item["path"])
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
        fmt = None
        if path.exists():
            import wave
            with wave.open(str(path), "rb") as wav:
                fmt = [wav.getframerate(), wav.getnchannels(), wav.getsampwidth()]
        records.append({**item, "sha256": digest, "exists": path.exists(), "format": fmt})
    return data, records


def accuracy(rows, records):
    by_index = {item["index"]: item for item in records}
    valid = []
    for row in rows:
        label = str(row.get("label", ""))
        match = re.search(r"-(\d+)$", label)
        index = int(match.group(1)) if match else None
        reference = row.get("reference") or (by_index.get(index, {}).get("text") if index is not None else None)
        if reference is None:
            continue
        text = row.get("text") or ""
        raw_d = distance(reference, text)
        norm_ref, norm_text = normalize(reference), normalize(text)
        norm_d = distance(norm_ref, norm_text)
        valid.append({"index": index, "row": row, "reference": reference, "text": text,
                      "raw_edits": raw_d, "reference_chars": len(reference),
                      "normalized_edits": norm_d, "normalized_reference_chars": len(norm_ref),
                      "normalized_exact": norm_ref == norm_text, "received": bool(row.get("delivery", {}).get("received"))})
    received = [v for v in valid if v["received"]]
    result = {
        "items": len(valid),
        "completed": sum(1 for v in valid if v["row"].get("status") == "complete"),
        "received": len(received),
        "empty": sum(1 for v in valid if not normalize(v["text"])),
        "raw_cer": sum(v["raw_edits"] for v in valid) / sum(v["reference_chars"] for v in valid) if valid else None,
        "normalized_cer": sum(v["normalized_edits"] for v in valid) / sum(v["normalized_reference_chars"] for v in valid) if valid else None,
        "sentence_accuracy": sum(1 for v in valid if v["normalized_exact"]) / len(valid) if valid else None,
        "received_rate": len(received) / len(valid) if valid else None,
        "p50_release_to_asr_ms": percentile([v["row"].get("release_to_asr_ms") for v in valid if v["row"].get("release_to_asr_ms") is not None], .5),
        "p95_release_to_asr_ms": percentile([v["row"].get("release_to_asr_ms") for v in valid if v["row"].get("release_to_asr_ms") is not None], .95),
        "p50_release_to_received_ms": percentile([v["row"].get("release_to_received_ms") for v in received if v["row"].get("release_to_received_ms") is not None], .5),
        "p95_release_to_received_ms": percentile([v["row"].get("release_to_received_ms") for v in received if v["row"].get("release_to_received_ms") is not None], .95),
        "normalization": "NFKC, lowercase, punctuation/space/control removed for normalized CER",
        "raw_punct_counts": {"reference": sum(1 for c in "".join(v["reference"] for v in valid) if unicodedata.category(c).startswith("P")),
                             "output": sum(1 for c in "".join(v["text"] for v in valid) if unicodedata.category(c).startswith("P"))},
    }

    number_concepts = []
    for index, concepts in NUMBERS.items():
        v = next((x for x in valid if x["index"] == index), None)
        if not v:
            continue
        for alternatives in concepts:
            number_concepts.append({"index": index, "expected": alternatives[0], "hit": surface_hit(v["text"], alternatives)})
    result["numbers"] = {"concepts": len(number_concepts), "correct": sum(1 for x in number_concepts if x["hit"]),
                         "accuracy": (sum(1 for x in number_concepts if x["hit"]) / len(number_concepts)) if number_concepts else None,
                         "detail": number_concepts}

    name_concepts = []
    for index, names in NAMES.items():
        v = next((x for x in valid if x["index"] == index), None)
        if not v:
            continue
        for alternatives in names:
            name_concepts.append({"index": index, "expected": alternatives[0], "hit": surface_hit(v["text"], alternatives)})
    result["names"] = {"concepts": len(name_concepts), "correct": sum(1 for x in name_concepts if x["hit"]),
                       "accuracy": (sum(1 for x in name_concepts if x["hit"]) / len(name_concepts)) if name_concepts else None,
                       "detail": name_concepts}

    neg_concepts = []
    for index, markers in NEGATIONS.items():
        v = next((x for x in valid if x["index"] == index), None)
        if not v:
            continue
        neg_concepts.append({"index": index, "expected": markers[0], "hit": any(m in v["text"] for m in markers)})
    result["negations"] = {"concepts": len(neg_concepts), "correct": sum(1 for x in neg_concepts if x["hit"]),
                           "accuracy": (sum(1 for x in neg_concepts if x["hit"]) / len(neg_concepts)) if neg_concepts else None,
                           "detail": neg_concepts}

    punctuation = [v for v in valid if v["reference"].rstrip()[-1:] in "。！？!?."]
    result["punctuation_end_present"] = (sum(1 for v in punctuation if v["text"].rstrip()[-1:] in "。！？!?.") / len(punctuation)) if punctuation else None

    voices = defaultdict(list)
    for v in valid:
        index = v["index"]
        if index is not None and index in by_index:
            voices[by_index[index]["voice"]].append(v)
    result["per_voice"] = {voice: {"items": len(vs),
                                   "normalized_cer": sum(x["normalized_edits"] for x in vs) / sum(x["normalized_reference_chars"] for x in vs) if sum(x["normalized_reference_chars"] for x in vs) else None}
                           for voice, vs in sorted(voices.items())}
    result["detail"] = [{k: v[k] for k in ("index", "reference", "text", "normalized_edits", "normalized_reference_chars", "normalized_exact", "received")} for v in valid]
    return result


def organize_effect(rows, records=None):
    by_reference = {item["text"]: item["index"] for item in (records or [])}
    valid = []
    for row in rows:
        if row.get("status") != "complete" or not row.get("text"):
            continue
        reference = row.get("reference") or ""
        text = row["text"]
        match = re.search(r"-(\d+)$", str(row.get("label", "")))
        index = int(match.group(1)) if match else by_reference.get(reference)
        number_ok = True
        number_detail = []
        if index in NUMBERS:
            for alternatives in NUMBERS[index]:
                hit = surface_hit(text, alternatives)
                number_detail.append({"expected": alternatives[0], "hit": hit})
                number_ok = number_ok and hit
        else:
            # For unannotated rows, every Arabic number in the input must remain.
            missing = [x for x in raw_digits(reference) if x not in raw_digits(text)]
            number_detail.append({"missing_digits": missing})
            number_ok = not missing
        name_ok = True
        if index in NAMES:
            name_ok = all(surface_hit(text, alternatives) for alternatives in NAMES[index])
        neg_ok = True
        if index in NEGATIONS:
            neg_ok = any(m in text for m in NEGATIONS[index])
        new_numbers = set() if index in NUMBERS else raw_digits(text) - raw_digits(reference)
        artifact_ok = not ("{" in text and "{" not in reference) and not ("```" in text and "```" not in reference)
        input_len, output_len = len(normalize(reference)), len(normalize(text))
        valid.append({"index": index, "reference": reference, "text": text, "number_ok": number_ok,
                      "name_ok": name_ok, "negation_ok": neg_ok, "artifact_ok": artifact_ok,
                      "new_numbers": sorted(new_numbers),
                      "length_ratio": output_len / input_len if input_len else None,
                      "numbers": number_detail})
    fact_ok = lambda x: x["number_ok"] and x["name_ok"] and x["negation_ok"] and x["artifact_ok"] and not x["new_numbers"]
    return {
        "items": len(valid),
        "numbers_preserved": sum(1 for x in valid if x["number_ok"]),
        "names_preserved": sum(1 for x in valid if x["name_ok"]),
        "negations_preserved": sum(1 for x in valid if x["negation_ok"]),
        "artifact_ok": sum(1 for x in valid if x["artifact_ok"]),
        "fact_preserved": sum(1 for x in valid if fact_ok(x)),
        "fact_accuracy": (sum(1 for x in valid if fact_ok(x)) / len(valid)) if valid else None,
        "metric_limit": "Legacy fact_accuracy is surface-check pass rate only; it does not establish semantic fidelity or editing quality",
        "new_number_items": [{"index": x["index"], "new_numbers": x["new_numbers"]} for x in valid if x["new_numbers"]],
        "artifact_items": [{"index": x["index"], "text": x["text"]} for x in valid if not x["artifact_ok"]],
        "length_ratio": {"min": min((x["length_ratio"] for x in valid if x["length_ratio"] is not None), default=None),
                         "max": max((x["length_ratio"] for x in valid if x["length_ratio"] is not None), default=None)},
        "detail": valid,
    }


def performance(rows):
    successful = [r for r in rows if r.get("status") == "complete" and r.get("delivery", {}).get("received")]
    asr = [r["release_to_asr_ms"] for r in rows if r.get("release_to_asr_ms") is not None]
    received = [r["release_to_received_ms"] for r in successful if r.get("release_to_received_ms") is not None]
    return {"samples": len(rows), "complete": sum(1 for r in rows if r.get("status") == "complete"),
            "received": len(successful), "failed_or_unreceived": len(rows) - len(successful),
            "success_rate": len(successful) / len(rows) if rows else None,
            "p50_release_to_asr_ms": percentile(asr, .5), "p95_release_to_asr_ms": percentile(asr, .95),
            "p50_release_to_received_ms": percentile(received, .5), "p95_release_to_received_ms": percentile(received, .95),
            "target_pass": len(rows) >= 50 and len(successful) == len(rows) and (percentile(received, .5) or 1e9) <= 500 and (percentile(received, .95) or 1e9) <= 1000}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", type=Path, default=RUN)
    parser.add_argument("--corpus-label", default="corpus-v1")
    parser.add_argument("--organize-label", default="organize-40")
    parser.add_argument("--silence-label", default="silence-v3")
    parser.add_argument("--performance-labels", nargs="*", default=["cold-50d", "warm-50c", "idle-50b"])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data, records = corpus_records()
    corpus_rows = read_rows(args.run_dir / f"{args.corpus_label}.jsonl")
    organize_rows = read_rows(args.run_dir / f"{args.organize_label}.jsonl")
    silence_rows = read_rows(args.run_dir / f"{args.silence_label}.jsonl")
    report = {
        "generated_utc": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        "corpus": {"path": str(CORPUS.relative_to(ROOT)), "count": len(records), "total_seconds": sum(x["seconds"] for x in records),
                   "all_exist": all(x["exists"] for x in records), "all_16k_mono": all(x["format"] == [16000, 1, 2] for x in records),
                   "sha256": hashlib.sha256(CORPUS.read_bytes()).hexdigest(), "note": data.get("note"),
                   "audio_sha256": {str(x["index"]): x["sha256"] for x in records}},
        "asr": accuracy(corpus_rows, records),
        "organize": organize_effect(organize_rows, records),
        "silence": {"items": len(silence_rows),
                    "valid": sum(1 for r in silence_rows if r.get("status") in ("complete", "empty")),
                    "empty": sum(1 for r in silence_rows if r.get("status") in ("complete", "empty") and not normalize(r.get("text", ""))),
                    "nospeech": sum(1 for r in silence_rows if r.get("status") in ("skipped_noisy_room", "skipped")),
                    "pass": bool([r for r in silence_rows if r.get("status") in ("complete", "empty")]) and all(not normalize(r.get("text", "")) for r in silence_rows if r.get("status") in ("complete", "empty")),
                    "details": [{"label": r.get("label"), "status": r.get("status"), "text": r.get("text"), "rms": r.get("rms"), "received": r.get("delivery", {}).get("received")} for r in silence_rows]},
        "performance": {label: performance(read_rows(args.run_dir / f"{label}.jsonl")) for label in args.performance_labels},
        "limits": ["TTS corpus is synthetic, not human speech", "number/name/negation checks are surface-form checks, not semantic review",
                   "no human accent, room noise or receiver-app matrix is included"],
    }
    out = args.output or (args.run_dir / "effects-report.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        "corpus_items": report["asr"]["items"], "received": report["asr"]["received"],
        "normalized_cer": report["asr"]["normalized_cer"], "sentence_accuracy": report["asr"]["sentence_accuracy"],
        "numbers": report["asr"]["numbers"]["accuracy"], "names": report["asr"]["names"]["accuracy"],
        "negations": report["asr"]["negations"]["accuracy"], "punctuation_end": report["asr"]["punctuation_end_present"],
        "organize_items": report["organize"]["items"], "organize_fact_accuracy": report["organize"]["fact_accuracy"],
        "silence_empty": report["silence"]["empty"], "performance": {k: {"samples": v["samples"], "received": v["received"],
            "p50": v["p50_release_to_received_ms"], "p95": v["p95_release_to_received_ms"], "pass": v["target_pass"]}
            for k, v in report["performance"].items()},
        "output": str(out),
    }
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
