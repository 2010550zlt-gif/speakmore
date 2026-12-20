"""Read-only evidence gate for device, synthetic and human layers.

It never runs paid calls and never accepts a manual completion flag. Each layer
passes only when the recorded artifacts contain the required automated evidence.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from validation.effects_report import accuracy, corpus_records, organize_effect, read_rows  # noqa: E402

DEFAULT_EVIDENCE = ROOT / "validation/runs/20261020-real"
PERF_LABELS = ("cold-50d", "warm-50c", "idle-50b")
TARGET = {"p50": 500, "p95": 1000, "samples": 50}
# 每类证据的批次前缀与旧名兜底：判定只认最新一批，旧批次留在盘上当历史。
BATCHES = (("corpus", "corpus-v", "corpus-v1.jsonl"),
           ("organize", "organize-", "organize-40.jsonl"),
           ("silence", "silence-", "silence-v3.jsonl"),
           ("cold", "cold-", "cold-50d.jsonl"),
           ("warm", "warm-", "warm-50c.jsonl"),
           ("idle", "idle-", "idle-50b.jsonl"))


def latest_batches(evidence: Path) -> dict:
    chosen = {}
    for key, prefix, fallback in BATCHES:
        files = sorted((p for p in evidence.glob(f"{prefix}*.jsonl") if not p.name.endswith("-prime.jsonl")),
                       key=lambda p: p.stat().st_mtime)
        chosen[key] = files[-1].name if files else fallback
    return chosen


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None


def digest(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def percentile(values, q):
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, math.ceil(len(values) * q) - 1)]


def performance(label, path: Path):
    rows = read_rows(path)
    unique = len({r.get('id') for r in rows if r.get('id')}) == len(rows)
    conditions = all(r.get('input_source') == 'tts_file_paced_1x' and r.get('key_source') == 'programmatic_release' for r in rows)
    if label.startswith('idle'):
        conditions = conditions and all(r.get('idle_seconds', 0) >= 300 and r.get('attempts') and r['attempts'][0].get('connection_reused') for r in rows)
    elif label.startswith('warm'):
        conditions = conditions and all(r.get('attempts') and r['attempts'][0].get('connection_reused') for r in rows)
    elif label.startswith('cold'):
        conditions = conditions and all(r.get('attempts') and not r['attempts'][0].get('connection_reused') for r in rows)
    receipts_valid = all(not r.get('delivery', {}).get('received') or r['delivery'].get('received_text') == r.get('text') for r in rows)
    received = [r["release_to_received_ms"] for r in rows if r.get("delivery", {}).get("received") and r.get("release_to_received_ms") is not None]
    asr = [r["release_to_asr_ms"] for r in rows if r.get("release_to_asr_ms") is not None]
    result = {"label": label, "path": str(path), "sha256": digest(path), "samples": len(rows),
              "complete": sum(1 for r in rows if r.get("status") == "complete"),
              "received": len(received), "failed_or_unreceived": len(rows) - len(received),
              "p50_release_to_asr_ms": percentile(asr, .5), "p95_release_to_asr_ms": percentile(asr, .95),
              "p50_release_to_received_ms": percentile(received, .5), "p95_release_to_received_ms": percentile(received, .95)}
    result['evidence_complete'] = len(rows) >= TARGET['samples'] and unique and conditions and receipts_valid
    result['latency_scope'] = 'successful receipts only; failures remain in denominator'
    result["pass"] = (result['evidence_complete'] and len(received) == len(rows)
                      and (result["p50_release_to_received_ms"] or 1e9) <= TARGET["p50"]
                      and (result["p95_release_to_received_ms"] or 1e9) <= TARGET["p95"])
    return result


def synthetic(evidence: Path):
    names = latest_batches(evidence)
    corpus_rows = read_rows(evidence / names["corpus"])
    _, records = corpus_records()
    asr = accuracy(corpus_rows, records)
    organize_rows = read_rows(evidence / names["organize"])
    organize = organize_effect(organize_rows, records)
    silence_rows = read_rows(evidence / names["silence"])
    silence_valid = [r for r in silence_rows if r.get("status") in ("complete", "empty")]
    performance_rows = {key: performance(key, evidence / names[key]) for key in ("cold", "warm", "idle")}
    checks = {
        "corpus_count": {"actual": asr["items"], "required": 40, "pass": asr["items"] == 40},
        "corpus_completed": {"actual": asr["completed"], "required": 40, "pass": asr["completed"] == 40},
        "organize_execution": {"items": organize["items"], "pass": organize["items"] == 40},
        "silence": {"valid": len(silence_valid), "empty": sum(1 for r in silence_valid if not r.get("text", "").strip()), "pass": len(silence_valid) >= 2 and all(not r.get("text", "").strip() for r in silence_valid)},
        "performance": {label: {"pass": row["pass"], "samples": row["samples"], "received": row["received"],
                                "p50": row["p50_release_to_received_ms"], "p95": row["p95_release_to_received_ms"]}
                        for label, row in performance_rows.items()},
    }
    checks["performance_pass"] = {"pass": all(x["pass"] for x in performance_rows.values())}
    checks["pass"] = all(v.get("pass") is True for k, v in checks.items() if k != "performance")
    missing = [str(evidence / names[key]) for key in ("corpus", "organize", "silence", "cold", "warm", "idle")
               if not (evidence / names[key]).is_file()]
    incomplete = missing or asr['items'] != 40 or organize['items'] != 40 or any(not p['evidence_complete'] for p in performance_rows.values())
    status = "INCOMPLETE" if incomplete else ("PASS" if checks["pass"] and checks["performance_pass"]["pass"] else "FAIL")
    return {"layer": "synthetic", "status": status, "missing": missing,
            "input_source": "TTS corpus + real cloud ASR + controlled receiver", "human_evidence": False,
            "effects_status": "AWAITING_HUMAN_EXPERIENCE", "accuracy_threshold": None,
            "checks": checks, "metrics": {"asr": {k: asr[k] for k in ("normalized_cer", "raw_cer", "sentence_accuracy", "numbers", "names", "negations", "punctuation_end_present", "per_voice")},
                                          "organize": {k: organize[k] for k in ("items", "fact_accuracy", "artifact_ok", "negations_preserved")}},
            "performance": performance_rows, "artifacts": {**{names[key]: digest(evidence / names[key]) for key in ("corpus", "organize", "silence", "cold", "warm", "idle")},
                                                           "effects-report.json": digest(evidence / "effects-report.json")}}


def device(evidence: Path):
    matrix = load_json(evidence / "device-matrix-v2.json") or {}
    speech_files = sorted(evidence.glob("device-speech-v*.jsonl"), key=lambda p: p.stat().st_mtime)
    speech_file = speech_files[-1] if speech_files else evidence / "device-speech-v1.jsonl"
    rows = read_rows(speech_file)
    rates = matrix.get("rate_matrix") or []
    rate_ok = all(x.get("supported") and (x.get("captured_seconds") or 0) >= 1.8 for x in rates if x.get("channels") == 1) and {x.get("rate") for x in rates if x.get("channels") == 1} >= {16000, 44100, 48000}
    invalid = (matrix.get("invalid_device") or {}).get("failed_closed") is True
    captures = read_rows(evidence / 'devices-v1.jsonl')
    capture_ok = {20,40,120} <= {r.get('requested_seconds') for r in captures if r.get('status') == 'PASS' and r.get('capture_seconds',0) >= r.get('requested_seconds',0)-.5}
    stereo_ok = any(r.get('channels') == 2 and r.get('captured_seconds',0) >= 1.8 and r.get('downmixed_channels') == 1 for r in rates)
    loop = [r for r in rows if r.get("status") == "PASS" and r.get("received") and (r.get('normalized_edits') == 0 or r.get('reference_coverage', 0) >= .9) and r.get('normalized_reference_chars', 0) > 0]
    checks = {"native_rate_capture": {"pass": bool(rate_ok), "rates": [{k: x.get(k) for k in ("rate", "channels", "supported", "captured_seconds")} for x in rates]},
              "invalid_device_fails_closed": {"pass": invalid},
              "long_device_capture": {"pass": capture_ok, "samples": len(captures)},
              "stereo_downmix": {"pass": stereo_ok},
              "acoustic_loopback": {"runs": len(rows), "passed": len(loop), "pass": len(loop) >= 1},
              "microphone_evidence": {"pass": len(rows) >= 1, "note": "TTS acoustic loopback, not human speech"}}
    status = "PASS" if all(v.get("pass") for v in checks.values()) else ("FAIL" if rows else "INCOMPLETE")
    return {"layer": "device", "status": status, "human_evidence": False, "checks": checks,
            "rows": [{k: r.get(k) for k in ("label", "status", "reference_coverage", "baseline_rms", "captured_rms", "received", "text", "normalized_edits", "normalized_reference_chars", "error")} for r in rows],
            "artifacts": {name: digest(evidence/name) for name in ('device-matrix-v2.json','devices-v1.jsonl',speech_file.name,'speaker-calibration.json')}}


def human(evidence: Path):
    files = sorted(evidence.glob("human-v*.jsonl"), key=lambda p: p.stat().st_mtime)
    speech_file = files[-1] if files else evidence / "human-v1.jsonl"
    rows = read_rows(speech_file)
    physical = [r for r in rows if r.get("mode") == "human_speech_physical_key" and r.get("human_evidence") and r.get("received") and r.get("physical_key")]
    physical = [r for r in physical if {'start','stop'} <= {e.get('action') for e in r.get('keyboard_events',[]) if e.get('source') == 'low_level_hook_non_injected'}]
    speech = physical + [r for r in rows if r.get("mode") == "human_speech_programmatic_control" and r.get("human_evidence") and r.get("received") and (r.get('normalized_edits') == 0 or r.get('reference_coverage', 0) >= .9) and r.get('normalized_reference_chars', 0) > 0]
    checks = {"physical_key": {"rows": len(physical), "pass": len(physical) >= 1 and sum(len(r.get("keyboard_events") or []) for r in physical) >= 2, "non_injected_events": sum(len(r.get("keyboard_events") or []) for r in physical)},
              "human_speech": {"rows": len(speech), "pass": any((r.get('normalized_edits') == 0 or r.get('reference_coverage', 0) >= .9) and r.get('normalized_reference_chars', 0) > 0 and r.get('speech_detected') for r in rows if r.get('received')), "speech_detected": any(r.get("speech_detected") for r in speech)},
              "receiver_readback": {"pass": any(r.get("received") for r in physical + speech)}}
    status = "PASS" if all(v.get("pass") for v in checks.values()) else ("INCOMPLETE" if not rows else "FAIL")
    return {"layer": "human", "status": status, "human_evidence": bool(speech), "checks": checks,
            "rows": [{k: r.get(k) for k in ("mode", "status", "physical_key", "speech_detected", "received", "reference", "received_text", "normalized_edits", "typing_latency_ms", "error")} for r in rows],
            "artifacts": {speech_file.name: digest(speech_file)}}


def evaluate(layer: str, evidence: Path | None = None):
    evidence = Path(evidence or DEFAULT_EVIDENCE)
    if layer == "synthetic":
        return synthetic(evidence)
    if layer == "device":
        return device(evidence)
    if layer == "human":
        return human(evidence)
    raise ValueError("logic layer is executed by verify.py, not evidence_gate")


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("layer", choices=("device", "synthetic", "human"))
    parser.add_argument("--evidence", type=Path, default=DEFAULT_EVIDENCE)
    args = parser.parse_args()
    result = evaluate(args.layer, args.evidence)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else (2 if result["status"] == "INCOMPLETE" else 1)


if __name__ == "__main__":
    raise SystemExit(main())
