"""CLI 可用性审查探针：逐条复查 CLI-SKILL-AVAILABILITY-AUDIT-20261020.md 里的失败复现。

全部离线：不录麦克风、不发送按键、不调用付费 API、不修改真实会话库。
每条探针给出「审查期望」与「当前结果」，由 validation/test_audit.py 纳入逻辑门禁。
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bench_realtime
import bench_warm
import miccheck
import rescore
import sm
from validation.gate_index import scan

PY = sys.executable

PROBE_NAMES = (
    "doctor_reports_corrupt_database",
    "status_reports_corrupt_database",
    "gate_requires_evidence_directory",
    "gate_forwards_evidence_directory",
    "report_honours_data_dir",
    "report_does_not_fall_back",
    "bench_rejects_zero_rounds",
    "bench_reports_failed_batch",
    "mic_records_with_default_duration",
    "mic_propagates_asr_failure",
    "rescore_marks_missing_samples",
    "rescore_reports_cer_not_best_similarity",
    "credential_source_matches_product",
    "latest_gate_selection_is_shared",
    "real_database_readonly_probe",
)


def run_sm(args, data_dir, timeout=120):
    env = {**os.environ, "VOICEDICT_DATA_DIR": str(data_dir), "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([PY, str(ROOT / "sm.py"), *args], cwd=str(ROOT), env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout)


def make_db(path: Path, sessions=2, calls=1) -> None:
    for suffix in ("", "-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE IF NOT EXISTS sessions (created REAL, data TEXT)")
        con.execute("CREATE TABLE IF NOT EXISTS calls (created REAL, data TEXT)")
        con.commit()
        for index in range(sessions):
            con.execute("INSERT INTO sessions VALUES (?, ?)", (1760000000.0 + index, json.dumps(
                {"id": f"s{index}", "created": 1760000000.0 + index, "state": "delivered",
                 "raw": "合成输入", "text": "合成输出",
                 "attempts": [{"model": "fixture", "audio_seconds": 1.0, "release_to_done_ms": 180}]})))
        for index in range(calls):
            con.execute("INSERT INTO calls VALUES (?, ?)", (1760000000.0 + index, json.dumps({"model": "fixture"})))
        con.commit()
    finally:
        con.close()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _mic_call(argv, patches):
    stdout, stderr = io.StringIO(), io.StringIO()
    with mock.patch.object(miccheck, "list_inputs", return_value=[]), \
         mock.patch.object(sys, "argv", ["miccheck.py", *argv]), \
         contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        with contextlib.ExitStack() as stack:
            for name, value in patches.items():
                stack.enter_context(mock.patch.object(miccheck, name, value))
            return miccheck.main()


def probes(work: Path) -> list[dict]:
    results: list[dict] = []

    def add(name, ok, expectation, detail):
        results.append({"name": name, "ok": bool(ok), "expectation": expectation, "detail": detail})

    data = work / "data"
    data.mkdir(parents=True, exist_ok=True)
    db = data / "history.sqlite3"

    # P1: 真实库损坏时 doctor/status 必须明确失败（审查里两者都退出 0）
    make_db(db)
    raw = db.read_bytes()
    db.write_bytes(raw[: len(raw) // 2])
    doctor = run_sm(["doctor", "--json"], data)
    report = json.loads(doctor.stdout) if doctor.stdout.strip() else {}
    add("doctor_reports_corrupt_database", doctor.returncode == 2 and "history_db" in report.get("failures", []),
        "损坏库时 doctor 退出 2 且 history_db 列入 failures",
        {"exit_code": doctor.returncode, "failures": report.get("failures")})
    status = run_sm(["status", "--json"], data)
    status_report = json.loads(status.stdout) if status.stdout.strip() else {}
    add("status_reports_corrupt_database", status.returncode == 2 and not status_report.get("health", {}).get("ok", True),
        "损坏库时 status 退出 2 且 health.ok 为假",
        {"exit_code": status.returncode, "health_ok": status_report.get("health", {}).get("ok")})

    # P1: 非逻辑层必须显式给出证据目录，且证据目录要透传给底层
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        missing = sm.main(["gate", "synthetic"])
    add("gate_requires_evidence_directory", missing == 2,
        "非逻辑层缺 --evidence 时退出 2", {"exit_code": missing})
    captured = {}

    def fake_run(cmd, cwd=ROOT):
        captured["cmd"] = [str(x) for x in cmd]
        return 0

    evidence_dir = work / "evidence"
    evidence_dir.mkdir(exist_ok=True)
    with mock.patch.object(sm, "run", side_effect=fake_run), contextlib.redirect_stdout(io.StringIO()):
        forwarded = sm.main(["gate", "device", "--evidence", str(evidence_dir)])
    add("gate_forwards_evidence_directory",
        forwarded == 0 and "--evidence" in captured.get("cmd", []) and str(evidence_dir.resolve()) in captured.get("cmd", []),
        "证据目录被透传给 verify.py", {"exit_code": forwarded, "cmd": captured.get("cmd")})

    # P1: 看板必须用隔离目录的库，缺库时不得回落到个人默认库
    make_db(db)
    out = work / "report"
    built = run_sm(["report", "--out", str(out), "--json"], data)
    built_report = json.loads(built.stdout) if built.stdout.strip() else {}
    add("report_honours_data_dir",
        built.returncode == 0 and Path(built_report.get("db", "")).resolve() == db.resolve(),
        "看板读取 VOICEDICT_DATA_DIR 指定的库", {"exit_code": built.returncode, "db": built_report.get("db")})
    empty = work / "empty-data"
    empty.mkdir(exist_ok=True)
    missing_report = run_sm(["report", "--out", str(work / "report-empty"), "--json"], empty)
    add("report_does_not_fall_back",
        missing_report.returncode == 2 and not (work / "report-empty" / "dist" / "index.html").exists(),
        "缺库时 report 退出 2 且不产出文件", {"exit_code": missing_report.returncode})

    # P1: 空批次与失败批次不能返回成功
    async def failed_run(model, mode, pcm, rate, vad):
        return {"model": model, "mode": mode, "errors": ["simulated"], "text": "",
                "connect_ms": None, "task_started_ms": None, "first_partial_ms": None}

    with mock.patch.object(sys, "argv", ["bench_realtime.py", "--rounds", "0", "--no-budget"]), \
         mock.patch.object(bench_realtime, "OUT", work / "bench"), \
         contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        zero = asyncio_run(bench_realtime.main())
    with mock.patch.object(sys, "argv", ["bench_realtime.py", "--rounds", "1", "--models", "fixture",
                                         "--modes", "burst", "--no-budget"]), \
         mock.patch.object(bench_realtime, "one_run", side_effect=failed_run), \
         mock.patch.object(bench_realtime, "OUT", work / "bench"), \
         contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        failed = asyncio_run(bench_realtime.main())
    add("bench_rejects_zero_rounds", zero != 0, "rounds=0 必须返回非零", {"exit_code": zero})
    add("bench_reports_failed_batch", failed != 0, "全部请求失败必须返回非零", {"exit_code": failed})

    # P2: mic 不能静默跳过；ASR 失败必须冒泡
    record = mock.Mock(return_value=(b"\0\0" * 80000, []))
    code = _mic_call(["--save", str(work / "mic.wav"), "--asr"],
                     {"record": record, "write_wav": mock.Mock(),
                      "asr": mock.Mock(return_value={"returncode": 0, "stdout": "ok", "stderr": ""})})
    entered = record.call_args is not None and record.call_args.args[1] == 5.0
    add("mic_records_with_default_duration", code == 0 and entered,
        "带 --save/--asr 时进入录音并用默认 5 秒",
        {"exit_code": code, "seconds": record.call_args.args[1] if record.call_args else None})
    failed_asr = _mic_call(["--save", str(work / "mic2.wav"), "--asr"],
                           {"record": mock.Mock(return_value=(b"\0\0" * 80000, [])), "write_wav": mock.Mock(),
                            "asr": mock.Mock(return_value={"returncode": 2, "stdout": "", "stderr": "fail"})})
    add("mic_propagates_asr_failure", failed_asr != 0, "ASR 失败必须返回非零", {"exit_code": failed_asr})

    # P2: rescore 不能用最高相似度代表整组，也不能在无样本时返回成功
    empty_dir = work / "no-bench"
    empty_dir.mkdir(exist_ok=True)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        no_samples = rescore.main(["--dir", str(empty_dir)])
    add("rescore_marks_missing_samples", no_samples != 0, "无样本时必须返回非零", {"exit_code": no_samples})
    bench_dir = work / "bench-results"
    bench_dir.mkdir(exist_ok=True)
    (bench_dir / "realtime-probe.json").write_text(json.dumps([
        {"model": "m", "mode": "stream", "reference": "今天把35000块预算定下来",
         "text": "今天把三万五千块预算定下来", "errors": [], "audio_seconds": 5},
        {"model": "m", "mode": "stream", "reference": "今天把35000块预算定下来",
         "text": "", "errors": ["task-failed"], "audio_seconds": 5}]), encoding="utf-8")
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        scored = rescore.main(["--dir", str(bench_dir), "--json"])
    payload = json.loads(stdout.getvalue()) if stdout.getvalue().strip() else {}
    group = (payload.get("groups") or [{}])[0]
    add("rescore_reports_cer_not_best_similarity",
        scored == 0 and group.get("valid") == 1 and group.get("failed") == 1
        and group.get("raw_cer_median", 0) > 0 and group.get("normalized_cer_median") == 0.0,
        "输出原始/归一 CER、有效数与失败率，而不是最高相似度",
        {"groups": payload.get("groups")})

    # P2: 凭证来源必须与产品一致，并区分“发现”和“可解密”
    from vdict.storage import KeyStore
    with mock.patch.dict(os.environ, {"DASHSCOPE_API_KEY": "probe-placeholder", "BAILIAN_API_KEY": ""}, clear=False):
        product = KeyStore(data)
        cli = sm.key_status(data)
        product_source = product.source() or "missing"
    add("credential_source_matches_product",
        cli["source"] == product_source and "readable" in cli,
        "CLI 与产品使用同一凭证来源解析",
        {"cli": cli, "product_source": product_source})

    # P2: CLI 与看板必须用同一套“最新门禁”选择规则
    latest, invalid = scan(sm.RUNS, ROOT)
    cli_latest, cli_invalid = sm.latest_reports()
    same = (cli_latest.get("logic", {}).get("run_id") == latest.get("logic", {}).get("run_id")
            and len(cli_invalid) == len(invalid))
    add("latest_gate_selection_is_shared", same,
        "CLI 与看板共用 validation/gate_index 的选择规则",
        {"cli": cli_latest.get("logic", {}).get("run_id"), "index": latest.get("logic", {}).get("run_id")})

    # 附带信息：真实库只读体检（不参与通过判定）
    info = sm.db_status()
    results.append({"name": "real_database_readonly_probe", "ok": True, "informational": True,
                    "expectation": "只读检查真实库，不作为门禁判定",
                    "detail": {"state": info["state"], "sessions": info["sessions"],
                               "calls": info["calls"], "error": info["error"]}})
    return results


def asyncio_run(coroutine):
    import asyncio

    return asyncio.run(coroutine)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="CLI 可用性审查探针")
    parser.add_argument("--run-dir", type=Path, help="结果目录；默认 validation/runs/<时间戳>-cli-audit")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run = args.run_dir or ROOT / "validation" / "runs" / f"{stamp}-cli-audit"
    run.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="speakmore-audit-", ignore_cleanup_errors=True) as tmp:
        results = probes(Path(tmp))
    failed = [item for item in results if not item["ok"]]
    report = {"run_id": run.name, "at": datetime.now(timezone.utc).isoformat(),
              "scope": "离线探针；未录音、未发按键、未调用付费 API、未修改真实会话库",
              "probes": results, "failed": [item["name"] for item in failed],
              "status": "PASS" if not failed else "FAIL"}
    (run / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps({"run_dir": str(run), "status": report["status"],
                          "failed": report["failed"], "probes": len(results)}, ensure_ascii=False))
    else:
        print(f"{'探针':<44}{'结果':<10}说明")
        for item in results:
            print(f"  {item['name']:<42}{'OK' if item['ok'] else 'FAIL':<10}{item['expectation']}")
        print(f"结果目录：{run}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
