"""Build the self-contained SpeakMore report page from local history + evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parents[1]
sys.path.insert(0, str(PROJECT))

from validation.gate_index import scan  # noqa: E402

RUNS = PROJECT / "validation" / "runs"


def default_data_root() -> Path:
    try:
        from vdict.config import data_root

        return Path(data_root())
    except Exception:
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Voicedict"


DB = default_data_root() / "history.sqlite3"


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


def sha256(path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def iso(epoch):
    if not epoch:
        return ""
    try:
        return datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")
    except (OSError, OverflowError, TypeError, ValueError):
        return ""


def sessions(path=None):
    db = Path(path or DB)
    if not db.exists():
        raise FileNotFoundError(f"找不到会话库：{db}")
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            rows = [json.loads(r[0]) for r in con.execute("SELECT data FROM sessions ORDER BY created")]
            calls = [json.loads(r[0]) for r in con.execute("SELECT data FROM calls ORDER BY created")]
        finally:
            con.close()
    except sqlite3.DatabaseError as exc:
        raise RuntimeError(f"会话库不可读（{db}）：{exc}。先运行 sm history check / backup，不要删库。") from exc
    out = []
    for item in rows:
        attempts = item.get("attempts") or []
        attempt = attempts[0] if attempts else {}
        total = attempt.get("release_to_done_ms")
        phase = None
        if total and attempt.get("asr_done_at") and attempt.get("audio_sent_at"):
            release = attempt["asr_done_at"] - total / 1000
            phase = {
                "release_to_sent_ms": round((attempt["audio_sent_at"] - release) * 1000),
                "sent_to_done_ms": round((attempt["asr_done_at"] - attempt["audio_sent_at"]) * 1000),
            }
        out.append({
            "id": item.get("id"),
            "created": item.get("created"),
            "time": iso(item.get("created")),
            "state": item.get("state") or "unknown",
            "raw": item.get("raw") or "",
            "text": item.get("text") or "",
            "error": item.get("error") or "",
            "audio_seconds": round(attempt.get("audio_seconds") or 0, 2),
            "release_to_done_ms": round(total) if isinstance(total, (int, float)) else None,
            "phase": phase,
            "model": attempt.get("model") or "fun-asr-realtime",
            "usage": attempt.get("usage"),
            "connection_reused": bool(attempt.get("connection_reused")),
            "elapsed_ms": round(attempt.get("elapsed_ms") or 0),
        })
    return out, calls


def evidence_sources(db=None):
    """Record which files actually fed the dashboard, with hashes for auditing."""
    used = [
        "20261020-real/effects-report.json", "20261020-asr-models/compare.json",
        "20261020-asr-models/blocksize-ab.json", "20261020-uia/autofill.json",
        "20261020-real/current-effect.json", "20261020-real/_cost_estimate.json",
        "20261020-silent/silent-e2e.json",
    ]
    files = []
    for relative in used:
        path = RUNS / relative
        if not path.is_file():
            continue
        files.append({"path": relative, "bytes": path.stat().st_size, "sha256": sha256(path)})
    source = Path(db) if db else DB
    return {
        "db": {"path": str(source), "exists": source.exists(),
               "bytes": source.stat().st_size if source.exists() else 0,
               "sha256": sha256(source) if source.exists() else None},
        "evidence": files,
        "note": "db 哈希只覆盖主库文件；WAL 中的新提交不在其中，一致副本请用 sm history backup。",
    }


def build_data(db=None):
    rows, calls = sessions(db)
    effects = load(RUNS / "20261020-real/effects-report.json") or {}
    asr = effects.get("asr") or {}
    organize = effects.get("organize") or {}
    perf = effects.get("performance") or {}
    compare = load(RUNS / "20261020-asr-models/compare.json") or []
    ab = (load(RUNS / "20261020-asr-models/blocksize-ab.json") or {}).get("summary") or {}
    autofill = load(RUNS / "20261020-uia/autofill.json") or {}
    latest, invalid = scan(RUNS, PROJECT)
    gate = latest.get("logic") or {}
    current = load(RUNS / "20261020-real/current-effect.json") or {}
    spot = current.get("summary") or {}
    cost = load(RUNS / "20261020-real/_cost_estimate.json") or {}
    silent = load(RUNS / "20261020-silent/silent-e2e.json") or {}

    cases = []
    for case in compare:
        cases.append({"label": case.get("label"), "clip": case.get("clip"), "model": case.get("model"),
                      "text": case.get("text"), "exact": bool(case.get("exact")),
                      "release_to_done_ms": round(case.get("release_to_done_ms") or 0),
                      "network": "qwen" if "qwen" in (case.get("model") or "") else "fun"})
    fun = sorted(c["release_to_done_ms"] for c in cases if c["network"] == "fun")
    qwen = sorted(c["release_to_done_ms"] for c in cases if c["network"] == "qwen")

    def median(values):
        return values[len(values) // 2] if values else None

    data = {
        "generated_at": iso(__import__("time").time()),
        "sources": evidence_sources(db),
        "product": {
            "name": "SpeakMore", "hotkey": "Ctrl + Shift + V", "model": "fun-asr-realtime",
            "blocksize_ms": 100, "vad_ms": 800, "auto_focus_input": True, "retention_days": 30,
        },
        "sessions": rows,
        "calls": [{"created": c.get("created"), "time": iso(c.get("created")),
                   "model": c.get("model"), "kind": c.get("kind"), "status": c.get("status"),
                   "audio_seconds": c.get("audio_seconds"), "elapsed_ms": round(c.get("elapsed_ms") or 0),
                   "release_to_done_ms": round(c["release_to_done_ms"]) if isinstance(c.get("release_to_done_ms"), (int, float)) else None,
                   "usage": c.get("usage")} for c in calls],
        "corpus": {
            "items": asr.get("items"), "completed": asr.get("completed"),
            "normalized_cer": asr.get("normalized_cer"), "sentence_accuracy": asr.get("sentence_accuracy"),
            "p50_release_to_asr_ms": asr.get("p50_release_to_asr_ms"), "p95_release_to_asr_ms": asr.get("p95_release_to_asr_ms"),
            "numbers": (asr.get("numbers") or {}).get("accuracy"),
            "names": (asr.get("names") or {}).get("accuracy"),
            "negations": (asr.get("negations") or {}).get("accuracy"),
            "organize_items": organize.get("items"), "fact_accuracy": organize.get("fact_accuracy"),
        },
        "perf": [{"label": k, "samples": v.get("samples"), "received": v.get("received"),
                  "p50": round(v.get("p50_release_to_received_ms") or 0),
                  "p95": round(v.get("p95_release_to_received_ms") or 0),
                  "target": bool(v.get("target_pass"))} for k, v in perf.items()],
        "compare": {"cases": cases, "exact": sum(1 for c in cases if c["exact"]), "total": len(cases),
                    "fun_median": median(fun), "qwen_median": median(qwen)},
        "blocksize": {
            "100": {"p50": (ab.get("100") or {}).get("p50_ms"), "min": (ab.get("100") or {}).get("min_ms"),
                    "max": (ab.get("100") or {}).get("max_ms"), "sent": (ab.get("100") or {}).get("p50_release_to_sent_ms")},
            "50": {"p50": (ab.get("50") or {}).get("p50_ms"), "min": (ab.get("50") or {}).get("min_ms"),
                   "max": (ab.get("50") or {}).get("max_ms"), "sent": (ab.get("50") or {}).get("p50_release_to_sent_ms")},
        },
        "autofocus": {
            "status": autofill.get("status"), "release_to_value_ms": autofill.get("release_to_value_ms"),
            "target": (autofill.get("target") or {}).get("name"),
            "target_class": (autofill.get("target") or {}).get("class"),
            "focus_before": (autofill.get("focused_before") or {}).get("type"),
            "cleared": autofill.get("cleared"),
        },
        "gate": {"run": gate.get("run_id"), "status": gate.get("status"),
                 "scenarios": gate.get("scenario_count"), "started_at": gate.get("started_at"),
                 "judgement_mode": gate.get("judgement_mode"), "source_match": gate.get("source_match"),
                 "source_mismatch": gate.get("source_mismatch") or [],
                 "invalid_reports": len(invalid)},
        "spot": {"run": spot.get("run"), "at": spot.get("at"), "count": spot.get("count"),
                 "itn_exact": spot.get("itn_exact"), "strict_exact": spot.get("strict_exact"),
                 "delivered": spot.get("delivered"), "mean_cer": spot.get("mean_cer"),
                 "p50": (spot.get("release_to_received_ms") or {}).get("p50"),
                 "p95": (spot.get("release_to_received_ms") or {}).get("p95")},
        "cost": {"attempts": cost.get("attempts"), "estimate_cny": cost.get("estimate_cny"),
                 "reserved_cny": cost.get("reserved_cny")},
        "silent": {"reserved": silent.get("reserved"), "visible_windows": silent.get("visible_windows"),
                   "focus_stolen": silent.get("focus_stolen"), "probe_v": silent.get("probe_v")},
        "limits": effects.get("limits") or [],
    }
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description="生成 SpeakMore 识别与延迟看板")
    parser.add_argument("--db", help="会话库路径；默认使用 VOICEDICT_DATA_DIR 或产品数据目录")
    parser.add_argument("--out", help="输出目录；默认写入本目录")
    args = parser.parse_args(argv)
    db = Path(args.db) if args.db else DB
    out = Path(args.out) if args.out else ROOT
    if not db.exists():
        print(f"找不到会话库：{db}。不会回退到个人默认库。", file=sys.stderr)
        return 2
    try:
        data = build_data(db)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    (out / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    template = (ROOT / "src" / "index.template.html").read_text(encoding="utf-8")
    html = template.replace("__SPEAKMORE_DATA__", payload)
    (out / "dist").mkdir(exist_ok=True)
    (out / "dist" / "index.html").write_text(html, encoding="utf-8")
    print(json.dumps({"db": str(db), "out": str(out), "sessions": len(data["sessions"]),
                      "calls": len(data["calls"]), "exact": data["compare"]["exact"],
                      "gate": data["gate"]["status"], "bytes": len(html.encode("utf-8"))}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
