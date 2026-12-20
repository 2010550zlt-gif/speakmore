#!/usr/bin/env python3
"""SpeakMore developer and operations CLI."""
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import importlib.metadata
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = sys.executable
RUNS = ROOT / "validation" / "runs"
REPORT_DIR = ROOT / "reports" / "speakmore-report"
LAYERS = ("logic", "synthetic", "device", "human")
DEPS = ("numpy", "sounddevice", "soxr", "websockets", "httpx", "comtypes")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def default_data_root() -> Path:
    try:
        from vdict.config import data_root

        return Path(data_root())
    except Exception:
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Voicedict"


DATA_ROOT = default_data_root()
DB = DATA_ROOT / "history.sqlite3"


def emit(payload, as_json):
    if as_json:
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        try:
            print(text)
        except UnicodeEncodeError:
            print(json.dumps(payload, ensure_ascii=True, indent=2))
        return
    if isinstance(payload, str):
        print(payload)
        return
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def run(cmd, cwd=ROOT):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run(cmd, cwd=str(cwd), env=env)
    return proc.returncode if proc.returncode >= 0 else 1


def iso(epoch):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch)) if epoch else ""


def quantile(values, q):
    data = sorted(v for v in values if isinstance(v, (int, float)))
    if not data:
        return None
    pos = (len(data) - 1) * q
    base = int(pos)
    rest = pos - base
    if base + 1 < len(data):
        return data[base] + (data[base + 1] - data[base]) * rest
    return data[base]


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def db_path(root=None):
    return Path(root or DATA_ROOT) / "history.sqlite3"


def db_status(path=None):
    path = Path(path or DB)
    info = {"path": str(path), "state": "absent", "sessions": None, "calls": None,
            "error": None, "sizes": {"db": 0, "wal": 0, "shm": 0}}
    for label, suffix in (("db", ""), ("wal", "-wal"), ("shm", "-shm")):
        candidate = Path(str(path) + suffix)
        info["sizes"][label] = candidate.stat().st_size if candidate.exists() else 0
    if not path.exists():
        return info
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            rows = con.execute("PRAGMA quick_check(1)").fetchall()
            result = str(rows[0][0]) if rows else "unknown"
            if result.lower() != "ok":
                raise sqlite3.DatabaseError(f"quick_check: {result}")
            info["sessions"] = con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            info["calls"] = con.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
            info["state"] = "ok"
        finally:
            con.close()
    except sqlite3.DatabaseError as exc:
        message = str(exc)
        info["state"] = "invalid" if "no such table" in message else "corrupt"
        info["error"] = f"{type(exc).__name__}: {message}"
    except Exception as exc:
        info["state"] = "unreadable"
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


def db_diagnose(path=None):
    """Read-only diagnostics: never writes to the inspected file."""
    path = Path(path or DB)
    info = db_status(path)
    detail = {
        "path": str(path), "state": info["state"], "error": info["error"],
        "sessions": info["sessions"], "calls": info["calls"],
        "files": {}, "pragmas": {},
    }
    for label, suffix in (("db", ""), ("wal", "-wal"), ("shm", "-shm")):
        candidate = Path(str(path) + suffix)
        detail["files"][label] = {
            "exists": candidate.exists(),
            "bytes": candidate.stat().st_size if candidate.exists() else 0,
            "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(candidate.stat().st_mtime))
            if candidate.exists() else None,
        }
    if info["state"] != "ok":
        detail["note"] = "库不可读时只能给出文件级信息；恢复前先做保全。"
        return detail
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            for name in ("journal_mode", "page_size", "page_count", "freelist_count", "user_version"):
                detail["pragmas"][name] = con.execute(f"PRAGMA {name}").fetchone()[0]
        finally:
            con.close()
    except sqlite3.DatabaseError as exc:
        detail["pragmas_error"] = f"{type(exc).__name__}: {exc}"
    detail["note"] = "只读诊断；未对原库做任何写入。"
    return detail


def backup_db(out=None):
    """Consistent snapshot via the SQLite backup API, plus the raw side files."""
    info = db_status()
    if info["state"] == "absent":
        raise FileNotFoundError(f"没有可备份的会话库：{DB}")
    target = Path(out) if out else DATA_ROOT / "backups" / time.strftime("history-%Y%m%d-%H%M%S")
    target.mkdir(parents=True, exist_ok=False)
    files = []
    consistent = False
    snapshot = target / "history.sqlite3"
    if info["state"] == "ok":
        try:
            source = sqlite3.connect(DB)
            destination = sqlite3.connect(snapshot)
            try:
                source.backup(destination)
            finally:
                destination.close()
                source.close()
            consistent = True
        except sqlite3.DatabaseError as exc:
            info["error"] = f"{info['error']} | snapshot failed: {type(exc).__name__}: {exc}"
    for suffix in ("", "-wal", "-shm"):
        source = Path(str(DB) + suffix)
        if source.exists():
            destination = target / f"raw{source.name}"
            shutil.copy2(source, destination)
            files.append({"path": str(destination), "bytes": destination.stat().st_size,
                          "sha256": sha256(destination), "role": "raw copy for forensics"})
    verification = {"consistent_snapshot": consistent}
    if consistent:
        try:
            con = sqlite3.connect(f"file:{snapshot.as_posix()}?mode=ro", uri=True)
            try:
                verification["quick_check"] = str(con.execute("PRAGMA quick_check(1)").fetchone()[0])
                verification["sessions"] = con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
                verification["calls"] = con.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
            finally:
                con.close()
            files.append({"path": str(snapshot), "bytes": snapshot.stat().st_size,
                          "sha256": sha256(snapshot), "role": "consistent snapshot"})
        except sqlite3.DatabaseError as exc:
            verification["error"] = f"{type(exc).__name__}: {exc}"
    manifest = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "source": str(DB),
                "state": info["state"], "error": info["error"], "files": files,
                "verification": verification,
                "note": "主文件用 SQLite backup API 导出一致快照，raw* 是原始主库与 WAL/SHM 的取证副本；原库未被修改。"}
    (target / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return target, files, verification


def recover_db(out, path=None, exports=()):
    """Salvage validated rows into a new database without writing the source."""
    from vdict.history_recovery import recover
    return recover(Path(path or DB), out, exports)


def session_rows(path=None, details=False, *, include_calls=True, session_id=None, newest=None, since=None):
    db = Path(path or DB)
    if not db.exists():
        raise FileNotFoundError(f"找不到会话库：{db}")
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            sql, params = "SELECT data FROM sessions", ()
            if session_id is not None:
                if any(col[1] == 'id' for col in con.execute('PRAGMA table_info(sessions)')):
                    sql += " WHERE id = ?"
                else:  # Older databases have the identifier only in the JSON.
                    sql += " WHERE CASE WHEN json_valid(data) THEN json_extract(data, '$.id') END = ?"
                params = (session_id,)
            elif since is not None:
                sql += " WHERE created >= ?"
                params = (since,)
            sql += " ORDER BY created"
            if newest is not None:
                sql += " DESC LIMIT ?"
                params += (newest,)
            sessions = [json.loads(r[0]) for r in con.execute(sql, params)]
            if newest is not None:
                sessions.reverse()
            calls = ([json.loads(r[0]) for r in con.execute("SELECT data FROM calls ORDER BY created")]
                     if include_calls else [])
        finally:
            con.close()
    except json.JSONDecodeError as exc:
        raise RuntimeError("查询范围内有损坏的 JSON 记录，请先备份并诊断历史库。") from exc
    except sqlite3.DatabaseError as exc:
        raise RuntimeError(f"会话库不可读（{db}）：{exc}。先运行 sm history check / backup，不要删库。") from exc
    rows = []
    for item in sessions:
        attempts = item.get("attempts") or []
        attempt = attempts[0] if attempts else {}
        rows.append({
            "created": item.get("created"),
            "time": iso(item.get("created") or 0),
            "state": item.get("state") or "unknown",
            "raw": item.get("raw") or "",
            "text": item.get("text") or "",
            "error": item.get("error") or "",
            "audio_seconds": round(attempt.get("audio_seconds") or 0, 2),
            "release_to_done_ms": round(attempt["release_to_done_ms"]) if isinstance(attempt.get("release_to_done_ms"), (int, float)) else None,
            "model": attempt.get("model") or "",
            "connection_reused": bool(attempt.get("connection_reused")),
        })
        if details:
            from vdict.trace import view
            rows[-1].update(view(item))
    return rows, calls


def latest_reports():
    try:
        from validation.gate_index import scan
    except Exception as exc:
        return {}, [{"path": "validation/gate_index.py", "error": f"{type(exc).__name__}: {exc}"}]
    return scan(RUNS, ROOT)


def key_verification_path(root=None):
    return Path(root or DATA_ROOT) / "key-verification.json"


def save_key_verification(result, root=None):
    """Keep the last cloud handshake outcome so status stops claiming 'not_verified'."""
    path = key_verification_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"at": result.get("at") or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
              "auth": result.get("auth"), "source": result.get("source"),
              "event": result.get("event"), "code": result.get("code")}
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def key_status(root=None):
    """Credential state without ever revealing the key.

    state: missing | unreadable | readable. env_scope says whether the value came
    from the process environment or the persisted user/machine environment.
    """
    root = Path(root or DATA_ROOT)
    info = {"source": "unknown", "state": "missing", "readable": False, "available": False,
            "env_scope": None, "error": None, "cloud_auth": "not_verified", "cloud_auth_at": None}
    record = key_verification_path(root)
    if record.is_file():
        try:
            saved = json.loads(record.read_text(encoding="utf-8"))
            if saved.get("auth"):
                info["cloud_auth"] = saved["auth"]
                info["cloud_auth_at"] = saved.get("at")
        except Exception:
            pass
    try:
        from vdict.storage import KeyStore

        store = KeyStore(root)
        source = store.source() or "missing"
        info["source"] = source
        info["available"] = bool(store.available())
        if source.startswith("env:"):
            name = source.split(":", 1)[1]
            if (os.environ.get(name) or "").strip():
                info["env_scope"] = "process"
            else:
                try:
                    from vdict.storage import user_env

                    info["env_scope"] = "registry" if user_env(name) else "unknown"
                except Exception:
                    info["env_scope"] = "unknown"
        if source == "missing":
            info["state"] = "missing"
            return info
        try:
            store.get()
            info["readable"] = True
            info["state"] = "readable"
        except Exception as exc:
            info["state"] = "unreadable"
            info["error"] = f"{type(exc).__name__}: {exc}"
    except Exception as exc:
        info["state"] = "unknown"
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


def cloud_auth_probe(key: str, timeout: float = 10.0) -> dict:
    """Minimal authenticated handshake against the ASR endpoint; sends no audio."""
    import asyncio
    import json as jsonlib
    import uuid

    import websockets

    url = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"

    async def run():
        version = tuple(int(x) for x in websockets.__version__.split(".")[:2])
        header_key = "additional_headers" if version >= (13, 0) else "extra_headers"
        task_id = uuid.uuid4().hex
        message = jsonlib.dumps({
            "header": {"action": "run-task", "task_id": task_id, "streaming": "duplex"},
            "payload": {"task_group": "audio", "task": "asr", "function": "recognition",
                        "model": "fun-asr-realtime", "input": {},
                        "parameters": {"format": "pcm", "sample_rate": 16000}},
        })
        async with websockets.connect(url, **{header_key: {"Authorization": f"Bearer {key}"}},
                                      max_size=None) as socket:
            await socket.send(message)
            raw = await asyncio.wait_for(socket.recv(), timeout=timeout)
            event = jsonlib.loads(raw)
            header = event.get("header", {}) or {}
            return {"event": header.get("event"), "code": header.get("code"),
                    "message": header.get("message")}

    try:
        result = asyncio.run(run())
    except Exception as exc:  # noqa: BLE001
        return {"auth": "unknown", "error": f"{type(exc).__name__}: {exc}"}
    event = result.get("event")
    if event == "task-started":
        return {"auth": "accepted", "event": event, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    if event == "task-failed":
        return {"auth": "rejected", "event": event, "code": result.get("code"),
                "message": result.get("message"), "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    return {"auth": "unknown", "event": event, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}


def budget_status():
    try:
        from validation.budget import Budget

        return Budget().spent()
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def key_source(root=None):
    return key_status(root)["source"]


def cmd_version(args):
    version = json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8")).get("version")
    payload = {"product": "SpeakMore", "version": version, "python": sys.version.split()[0]}
    emit(payload if args.json else f"SpeakMore {version} · Python {sys.version.split()[0]}", args.json)
    return 0


def cmd_doctor(args):
    checks = []

    def add(name, ok, detail, required=True):
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "required": required})

    add("python", sys.version_info >= (3, 11), sys.version.split()[0])
    for name in DEPS:
        try:
            add(f"pip:{name}", True, importlib.metadata.version(name))
        except importlib.metadata.PackageNotFoundError:
            add(f"pip:{name}", False, "未安装")
    add("node", bool(shutil.which("node")), shutil.which("node") or "未安装", required=False)
    add("npm", bool(shutil.which("npm")), shutil.which("npm") or "未安装", required=False)
    add("data_dir", DATA_ROOT.exists(), str(DATA_ROOT), required=False)
    database = db_status()
    if database["state"] == "ok":
        add("history_db", True, f"{database['sessions']} 会话 / {database['calls']} 调用")
    elif database["state"] == "absent":
        add("history_db", True, "尚无数据库（首次使用）", required=False)
    else:
        add("history_db", False, f"{database['state']}: {database['error']}")
    keys = key_status()
    key_detail = keys["source"]
    if keys["state"] == "readable":
        key_detail += "（可读）"
    elif keys["state"] == "unreadable":
        key_detail += f"（不可读：{keys['error']}）"
    if keys.get("env_scope"):
        key_detail += f"（来源域 {keys['env_scope']}）"
    add("key", keys["state"] == "readable", key_detail, required=False)
    inputs = None
    try:
        import sounddevice as sd
        inputs = sum(1 for d in sd.query_devices() if d.get("max_input_channels", 0) > 0)
        add("audio_input", inputs > 0, f"{inputs} 个输入设备", required=False)
    except Exception as exc:
        add("audio_input", False, f"{type(exc).__name__}: {exc}", required=False)
    latest, invalid = latest_reports()
    gates = {k: {"status": v["status"], "run_id": v["run_id"], "source_match": v["source_match"]}
             for k, v in latest.items()}
    payload = {
        "checks": checks, "history": database, "gates": gates, "key": keys,
        "data_root": str(DATA_ROOT), "invalid_reports": invalid,
        "warnings": [c["name"] for c in checks if not c["ok"] and not c["required"]],
        "failures": [c["name"] for c in checks if not c["ok"] and c["required"]],
    }
    if args.json:
        emit(payload, True)
    else:
        print(f"项目根目录  {ROOT}")
        print(f"数据目录    {DATA_ROOT}")
        print(f"会话库      {database['path']} [{database['state']}]")
        if database["state"] not in ("ok", "absent"):
            print(f"            错误：{database['error']}")
            print("            先运行 python sm.py history check，再运行 python sm.py history backup；不要删库。")
        print(f"凭证来源    {keys['source']}（{keys['state']}"
              + (f"，域 {keys['env_scope']}" if keys.get("env_scope") else "")
              + "；云端鉴权未验证）")
        print("检查项")
        for c in checks:
            mark = "OK  " if c["ok"] else ("WARN" if not c["required"] else "FAIL")
            print(f"  [{mark}] {c['name']:<18} {c['detail']}")
        print("最新门禁")
        for layer in LAYERS:
            entry = gates.get(layer)
            match = "" if not entry or entry["source_match"] is None else (" 源码匹配" if entry["source_match"] else " 源码不匹配")
            print(f"  {layer:<10} {entry['status'] if entry else 'NO_DATA':<12}{match} {entry['run_id'] if entry else '-'}")
    return 2 if payload["failures"] else 0


def cmd_status(args):
    database = db_status()
    latest, invalid = latest_reports()
    keys = key_status()
    report = REPORT_DIR / "dist" / "index.html"
    version = json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8")).get("version")
    unhealthy = database["state"] not in ("ok", "absent")
    payload = {
        "version": version,
        "health": {"ok": not unhealthy, "database": database, "invalid_reports": invalid},
        "gates": latest,
        "report": {
            "path": str(report.relative_to(ROOT)), "exists": report.exists(),
            "updated": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(report.stat().st_mtime)) if report.exists() else None,
        },
        "key": keys, "data_root": str(DATA_ROOT),
    }
    if args.json:
        emit(payload, True)
        return 2 if unhealthy else 0
    print(f"SpeakMore {version}")
    print(f"数据目录 {DATA_ROOT}")
    print(f"会话库   {database['path']} [{database['state']}]")
    if unhealthy:
        print(f"         错误：{database['error']}")
        print("         先运行 python sm.py history check / backup；不要删库。")
    else:
        print(f"会话 {database['sessions'] if database['sessions'] is not None else '—'} / 调用 {database['calls'] if database['calls'] is not None else '—'} · 凭证 {keys['source']}")
    for layer in LAYERS:
        entry = latest.get(layer)
        if not entry:
            print(f"  {layer:<10} NO_DATA")
            continue
        match = "源码匹配" if entry["source_match"] is True else ("源码不匹配" if entry["source_match"] is False else "指纹未知")
        print(f"  {layer:<10} {entry['status']:<10} {match:<10} {entry['run_id']}")
    if invalid:
        print(f"无法解析的报告 {len(invalid)} 个；运行 python sm.py evidence --json 查看")
    state = "已生成" if payload["report"]["exists"] else "未生成"
    print(f"看板 {state}  {payload['report']['path']}  {payload['report']['updated'] or ''}")
    return 2 if unhealthy else 0


def cmd_gate(args):
    evidence = None
    if args.layer == "logic":
        if args.evidence:
            print("logic 层不接受 --evidence；它执行当前工作区的测试套件。", file=sys.stderr)
            return 2
        print("执行模式：当前工作区逻辑测试（自动冻结快照）")
    else:
        if not args.evidence:
            print(f"{args.layer} 层必须显式指定 --evidence <证据目录>：该命令只判定已有证据，不会采集设备、"
                  "调用云端或等待真人操作。", file=sys.stderr)
            return 2
        evidence = Path(args.evidence).resolve()
        if not evidence.is_dir():
            print(f"证据目录不存在：{evidence}", file=sys.stderr)
            return 2
        print("执行模式：证据判定（不采集设备、不调用云端、不等待真人操作）")
        print(f"证据目录：{evidence}")
        print("产品快照：由 verify.py 冻结当前工作区；证据来源以运行目录 manifest 为准。")
    cmd = [PY, str(ROOT / "validation" / "verify.py"), "--layer", args.layer]
    if args.run_dir:
        cmd += ["--run-dir", str(Path(args.run_dir).resolve())]
    if evidence:
        cmd += ["--evidence", str(evidence)]
    return run(cmd)


def cmd_report(args):
    db = Path(args.db) if args.db else DB
    out = Path(args.out) if args.out else REPORT_DIR
    state = db_status(db)
    if state["state"] != "ok":
        print(f"会话库不可用：{db} [{state['state']}] {state['error'] or ''}", file=sys.stderr)
        print("不会回退到个人默认库；先运行 python sm.py history check / backup。", file=sys.stderr)
        return 2
    cmd = [PY, str(REPORT_DIR / "build.py"), "--db", str(db), "--out", str(out)]
    if args.json:
        proc = subprocess.run(cmd, cwd=str(ROOT), env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        code = proc.returncode if proc.returncode >= 0 else 1
        if code != 0:
            print((proc.stdout or "") + (proc.stderr or ""), file=sys.stderr)
            return 2
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        if args.open:
            target = Path(payload["out"]) / "dist" / "index.html"
            if target.exists():
                webbrowser.open(target.resolve().as_uri())
        emit(payload, True)
        return 0
    code = run(cmd)
    target = out / "dist" / "index.html"
    if code == 0:
        print(f"看板已生成：{target}")
        print(f"数据来源：{db}")
        if args.open and target.exists():
            webbrowser.open(target.resolve().as_uri())
    return code


def cmd_mic(args):
    if args.seconds is not None and (not math.isfinite(args.seconds) or args.seconds <= 0):
        print("录音秒数必须是大于 0 的有限数。", file=sys.stderr)
        return 2
    if args.device not in (None, "") and not str(args.device).isdigit():
        print("设备参数必须是设备序号。", file=sys.stderr)
        return 2
    if args.asr and not args.save:
        print("--asr 需要同时提供 --save，避免临时音频被静默丢弃。", file=sys.stderr)
        return 2
    cmd = [PY, str(ROOT / "miccheck.py")]
    if args.device is not None:
        cmd += ["-d", str(args.device)]
    if args.seconds is not None:
        cmd += ["-s", str(args.seconds)]
    if args.save:
        cmd += ["--save", args.save]
    if args.asr:
        cmd += ["--asr"]
    return run(cmd)


def cmd_bench(args):
    if args.kind in ("realtime", "warm") and not args.yes:
        print("基准会调用百炼实时识别并产生费用；确认后加 --yes 运行。", file=sys.stderr)
        return 2
    if args.kind == "http":
        cmd = [PY, str(ROOT / "bench_asr_http.py")]
        if args.model: cmd += ["--model", args.model]
        if args.limit is not None: cmd += ["--limit", str(args.limit)]
        if args.max_calls is not None: cmd += ["--max-calls", str(args.max_calls)]
        if args.max_cost is not None: cmd += ["--max-cost", str(args.max_cost)]
        if args.fresh: cmd.append("--fresh")
        if args.style: cmd += ["--style", args.style]
        if args.mode: cmd += ["--mode", args.mode]
        if args.out: cmd += ["--out", args.out]
        if args.yes:
            cmd.append("--yes")
        else:
            print("http 基准未传 --yes：仅显示请求计划，不发送音频、不产生费用。")
        return run(cmd)
    if args.kind == "local":
        if not args.model:
            print("bench local 需要 --model（bench_local.py 的模型标签）。", file=sys.stderr)
            return 2
        python = Path(args.python or (Path.home() / "asr-local" / "venv" / "Scripts" / "python.exe"))
        if not python.is_file():
            print(f"隔离 venv 解释器不存在：{python}；用 --python 指定。", file=sys.stderr)
            return 2
        cmd = [str(python), str(ROOT / "bench_local.py"), "--model", args.model]
        if args.threads is not None: cmd += ["--threads", str(args.threads)]
        if args.limit is not None: cmd += ["--limit", str(args.limit)]
        if args.corpus: cmd += ["--corpus", args.corpus]
        if args.out: cmd += ["--out", args.out]
        return run(cmd)
    if args.kind == "compare-local":
        return run([PY, str(ROOT / "validation" / "compare_local.py")])
    if args.kind == "realtime":
        rounds = 1 if args.rounds is None else args.rounds
        models = args.models if args.models is not None else ["fun-asr-realtime"]
        modes = args.modes if args.modes is not None else ["stream"]
        audio = Path(args.audio) if args.audio else ROOT / "validation" / "assets" / "ref_16k.wav"
        if rounds < 1:
            print("--rounds 必须大于 0；空批次不算验收。", file=sys.stderr)
            return 2
        if not models or not modes:
            print("至少需要一个模型和一种喂音方式。", file=sys.stderr)
            return 2
        if not audio.is_file():
            print(f"参考音频不存在：{audio}", file=sys.stderr)
            return 2
        if args.vad is not None and args.vad <= 0:
            print("--vad 必须大于 0。", file=sys.stderr)
            return 2
        status = budget_status()
        if not status.get("error"):
            print(f"预算台账：已预留 {status.get('total_cny')} 元，"
                  f"剩余 {status.get('remaining_cny')}（价目 {status.get('price_date')}）")
        before = set((ROOT / "bench").glob("realtime-*.json"))
        cmd = [PY, str(ROOT / "bench_realtime.py"), "--audio", str(audio),
               "--models", *models, "--modes", *modes, "--rounds", str(rounds)]
        if args.vad is not None:
            cmd += ["--vad", str(args.vad)]
        code = run(cmd)
        after = sorted(set((ROOT / "bench").glob("realtime-*.json")) - before)
        if code == 0:
            if not after:
                print("基准没有生成结果文件，判为失败。", file=sys.stderr)
                return 1
            rows = json.loads(after[-1].read_text(encoding="utf-8"))
            if not rows or any(r.get("errors") or not r.get("text") for r in rows):
                print(f"基准结果不完整：{after[-1]}", file=sys.stderr)
                return 1
            print(f"结果文件：{after[-1]}")
        return code
    idle = 5.0 if args.idle is None else args.idle
    model = (args.model or "fun-asr-realtime").strip()
    if not model:
        print("warm 基准需要非空模型名。", file=sys.stderr)
        return 2
    if not math.isfinite(idle) or idle < 0:
        print("--idle 必须是非负有限数。", file=sys.stderr)
        return 2
    return run([PY, str(ROOT / "bench_warm.py"), model, str(idle)])


def cmd_rescore(args):
    cmd = [PY, str(ROOT / "rescore.py")]
    if args.dir:
        cmd += ["--dir", args.dir]
    if args.json:
        cmd += ["--json"]
    return run(cmd)


def cmd_history(args):
    if args.action == 'restore':
        if not args.yes or not args.source: raise ValueError('history restore 需要 --from FILE --yes；先停止核心')
        from vdict.history_recovery import restore
        result=restore(args.source, DATA_ROOT)
        emit(result, True)
        return 0 if result['ok'] else 1
    if args.action == 'costs':
        from vdict.accounting import build_report, export_report, format_report
        try:
            report = build_report(DB, days=args.days, model=args.model)
            if args.out:
                report['files'] = export_report(report, args.out)
        except (OSError, ValueError, sqlite3.Error) as exc:
            print(f'费用核算失败：{exc}', file=sys.stderr)
            return 2
        if args.json:
            emit(report, True)
        else:
            print(format_report(report))
            for file in report.get('files', []):
                print(f'已归档：{file}')
        return 0
    if args.action == "check":
        info = db_status()
        if args.json:
            emit(info, True)
        else:
            print(f"{info['path']} [{info['state']}]")
            if info["error"]:
                print(f"错误：{info['error']}")
            if info["state"] == "ok":
                print(f"{info['sessions']} 条会话 / {info['calls']} 条调用")
            if info["state"] not in ("ok", "absent"):
                print("先运行 python sm.py history backup 保全数据库及 WAL/SHM；不要删库重建。")
        return 0 if info["state"] in ("ok", "absent") else 2
    if args.action == "diagnose":
        detail = db_diagnose()
        if args.json:
            emit(detail, True)
        else:
            print(f"{detail['path']} [{detail['state']}]")
            if detail["error"]:
                print(f"错误：{detail['error']}")
            for label, info in detail["files"].items():
                print(f"  {label:<4} {info['bytes']:>9} bytes  {info['mtime'] or '-'}")
            for name, value in detail["pragmas"].items():
                print(f"  {name:<16} {value}")
            print(detail["note"])
        return 0 if detail["state"] in ("ok", "absent") else 2
    if args.action == "backup":
        try:
            target, files, verification = backup_db(args.out)
        except FileExistsError as exc:
            print(f"备份目录已存在：{exc}", file=sys.stderr)
            return 2
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if args.json:
            emit({"target": str(target), "files": files, "verification": verification}, True)
        else:
            print(f"已保全到 {target}")
            for item in files:
                print(f"  {item['role']:<28} {item['path']}  {item['bytes']} bytes  {item['sha256'][:16]}…")
            if verification.get("consistent_snapshot"):
                print(f"一致快照校验：quick_check={verification.get('quick_check')} "
                      f"会话 {verification.get('sessions')} / 调用 {verification.get('calls')}")
            else:
                print("未能导出一致快照，只保留原始文件副本。")
            print("未修改原库；恢复前请先确认损坏根因。")
        return 0
    if args.action == "recover":
        if not args.out:
            print("恢复必须指定 --out <新文件>；原库不会被修改。", file=sys.stderr)
            return 2
        try:
            result = recover_db(args.out, exports=args.from_export or ())
        except (FileNotFoundError, FileExistsError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if args.json:
            emit(result, True)
        else:
            print(f"恢复库：{result['target']}")
            print(f"可读行：会话 {result['recovered']['sessions']} / 调用 {result['recovered']['calls']}")
            if any(value for value in result["lost"].values()):
                print(f"无法读出的行：{result['lost']}")
            print(f"新库 quick_check={result['quick_check']}；原库未被修改。")
        return 0
    if args.action == "audio":
        if not args.session_id or not args.out:
            print("history audio 需要 --session-id 与 --out <新 wav 文件>。", file=sys.stderr)
            return 2
        from vdict.storage import History
        # 只读导出：不走 History.__init__，避免建库、WAL 与保留期清理副作用。
        store = History.__new__(History)
        store.root = DATA_ROOT
        source = store.recovery_audio_path(args.session_id)
        if source is None or not source.is_file():
            print("该会话没有保留的失败录音（仅开启 retain_failed_audio 时的失败会话会保留）。", file=sys.stderr)
            return 2
        target = Path(args.out)
        if target.exists():
            print(f"输出文件已存在，拒绝覆盖：{target}", file=sys.stderr)
            return 2
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as handle:
            handle.write(source.read_bytes())
        emit({"session_id": args.session_id, "file": str(target), "bytes": target.stat().st_size,
              "note": "原始录音仅导出到指定本地文件，不进入日志、文档或看板。"}, args.json)
        return 0
    if args.action in ("delete", "organize"):
        return cmd_history_mutation(args)
    listing = args.action == 'list'
    if listing and args.limit < 1:
        raise ValueError('history list --limit 必须为正整数')
    try:
        rows, calls = session_rows(details=args.action == 'review' or (listing and args.details),
                                   include_calls=not listing, newest=args.limit if listing and not args.query else None)
    except (FileNotFoundError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.action == 'review':
        if not args.out: raise ValueError('回顾必须指定 --out <新目录>；包含转写正文，仅保存本地')
        from validation.chain_review import review
        result = review(rows, calls, args.out, DB)
        emit({k: v for k, v in result.items() if k not in ('sessions', 'code_sha256')}, True)
        return 0 if not result['historical_selection_mismatches'] else 1
    if args.action == "list":
        query = (args.query or "").lower()
        selected = [r for r in rows if not query or query in
                    " ".join((r["raw"], r["text"], r["error"], r["state"], r["model"])).lower()]
        selected.sort(key=lambda r: r["created"] or 0, reverse=True)
        selected = selected[:args.limit]
        if args.json:
            emit(selected, True)
            return 0
        print(f"{'时间':<20}{'状态':<12}{'松手→结果':>10}{'音频':>8}  文本")
        for r in selected:
            ms = f"{r['release_to_done_ms']} ms" if r["release_to_done_ms"] is not None else "-"
            text = (r["text"] or r["raw"] or r["error"]).replace("\n", " ")[:60]
            print(f"{r['time']:<20}{r['state']:<12}{ms:>10}{r['audio_seconds']:>7}s  {text}")
        return 0
    latencies = [r["release_to_done_ms"] for r in rows if r["release_to_done_ms"] is not None]
    states = {}
    for r in rows:
        states[r["state"]] = states.get(r["state"], 0) + 1
    audio = sum(r["audio_seconds"] or 0 for r in rows)
    payload = {
        "sessions": len(rows), "calls": len(calls), "states": states,
        "audio_seconds": round(audio, 1),
        "release_to_done_ms": {"n": len(latencies), "p50": quantile(latencies, .5),
                               "p95": quantile(latencies, .95), "max": max(latencies) if latencies else None},
        "db": str(DB),
    }
    if args.json:
        emit(payload, True)
        return 0
    print(f"会话 {payload['sessions']} · 调用 {payload['calls']} · 音频 {payload['audio_seconds']} s")
    print("状态 " + "  ".join(f"{k}={v}" for k, v in sorted(states.items())))
    lat = payload["release_to_done_ms"]
    if lat["n"]:
        print(f"松手→结果 n={lat['n']} p50={lat['p50']:.0f} ms p95={lat['p95']:.0f} ms max={lat['max']} ms")
    else:
        print("松手→结果 无有效样本")
    return 0


def cmd_history_mutation(args):
    from vdict.history_ops import mutate, validate_mutation
    from vdict.storage import History, KeyStore
    from vdict.native import SingleInstance
    from vdict.control import ControlError, request as control_request
    action = "history." + args.action
    options = {"session_id": args.session_id, "all": args.all, "confirmed": args.yes}
    lease, history, execution = None, None, "offline"
    try:
        validate_mutation(action, options)
        if not math.isfinite(args.timeout) or args.timeout <= 0:
            raise ValueError("--timeout 必须是正的有限秒数")
        if os.name != "nt": raise RuntimeError("历史变更占位只支持 Windows")
        lease = SingleInstance(DATA_ROOT)
        if lease.existing:
            lease.close(); lease = None
            execution = "runtime"
            try:
                response = control_request(DATA_ROOT, action, options, timeout=args.timeout)
            except (ControlError, ValueError, OSError) as exc:
                raise RuntimeError(f"核心通道不可用或响应中断（{exc}），操作结果未知；请查询历史，勿自动重试。未回退直写数据库。") from exc
            if not response.get("ok"):
                emit({"ok": False, "error": response.get("error"),
                      "execution": execution, **response.get("result", {})}, args.json)
                return 2
            emit({**response["result"], "execution": execution, "db": str(DB)}, args.json)
            return 0
        state = db_status()
        if state["state"] != "ok":
            raise RuntimeError("会话库缺失或损坏；先 history check / diagnose / backup，不要删库重建")
        cfg = read_config()
        history = History(DATA_ROOT, cfg["history_enabled"], cfg["history_days"],
                          cfg["retain_failed_audio"], cfg["failed_audio_days"], purge_on_open=False)
        result = mutate(history, cfg, KeyStore(DATA_ROOT), action, options)
        emit({**result, "execution": execution, "db": str(DB)}, args.json)
        return 0
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        if args.json:
            emit({"ok": False, "error": {"type": type(exc).__name__, "message": str(exc)},
                  "execution": execution, **getattr(exc, "result", {})}, True)
        return 2
    finally:
        if history is not None: history.close()
        if lease is not None: lease.close()


def cmd_export(args):
    try:
        rows, calls = session_rows()
    except (FileNotFoundError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else ROOT / "reports" / "exports"
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + str(time.time_ns())
    written = []
    if args.format in ("json", "both"):
        path = out / f"history-{stamp}.json"
        with path.open("x", encoding="utf-8") as handle:
            json.dump({"exported_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                       "sessions": rows, "calls": calls}, handle, ensure_ascii=False, indent=2)
        written.append(str(path))
    if args.format in ("csv", "both"):
        path = out / f"history-{stamp}.csv"
        fields = ["time", "state", "raw", "text", "error", "audio_seconds", "release_to_done_ms", "model", "connection_reused"]
        with path.open("x", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows({k: r.get(k) for k in fields} for r in rows)
        written.append(str(path))
    if args.json:
        emit({"files": written, "sessions": len(rows), "calls": len(calls)}, True)
    else:
        for path in written:
            print(f"已导出 {path}")
    return 0


def cmd_evidence(args):
    latest, invalid = latest_reports()
    payload = {layer: latest[layer] for layer in LAYERS if layer in latest}
    recent = {}
    if args.history:
        try:
            from validation.gate_index import history as gate_history

            recent = gate_history(RUNS, ROOT, limit=args.limit)
        except Exception as exc:
            recent = {"_error": f"{type(exc).__name__}: {exc}"}
    if args.json:
        emit({"reports": payload, "invalid": invalid, "history": recent}, True)
    else:
        print(f"{'层':<10}{'状态':<12}{'场景':>6}  {'源码':<10}{'更新时间':<20}运行编号")
        for layer in LAYERS:
            entry = payload.get(layer)
            if not entry:
                print(f"{layer:<10}{'NO_DATA':<12}{'-':>6}  {'-':<10}{'-':<20}-")
                continue
            match = "匹配" if entry["source_match"] is True else ("不匹配" if entry["source_match"] is False else "未知")
            print(f"{layer:<10}{entry['status']:<12}{str(entry['scenario_count'] or '-'):>6}  {match:<10}{entry['updated']:<20}{entry['run_id']}")
        for item in invalid:
            print(f"无法解析 {item['path']}: {item['error']}")
        if args.history:
            print("\n历史运行（每层最近若干次）")
            for layer, items in recent.items():
                if layer.startswith("_"):
                    print(f"  {items}")
                    continue
                for item in items:
                    match = "匹配" if item["source_match"] is True else ("不匹配" if item["source_match"] is False else "未知")
                    mode = item.get("judgement_mode") or "-"
                    print(f"  {layer:<10}{item['status']:<10}{match:<8}{mode:<20}{item['updated']:<20}{item['run_id']}")
    if args.strict:
        bad = bool(invalid) or len(payload) != len(LAYERS) or any(
            e["status"] != "PASS" or e["source_match"] is not True
            or type(e["exit_code"]) is not int or e["exit_code"] != 0
            for e in payload.values())
        return 1 if bad else 0
    return 0


def cmd_key(args):
    from vdict.storage import KeyStore
    if args.action == "set":
        if bool(args.file) == bool(args.stdin):
            print("key set 需要 --file <密钥文件> 或 --stdin 之一；不要把密钥作为命令行参数（进程列表可见）。", file=sys.stderr)
            return 2
        value = Path(args.file).read_text(encoding="utf-8-sig") if args.file else sys.stdin.read()
        KeyStore(DATA_ROOT).set(value)
        emit({"saved": True, "source": "store",
              "note": "密钥已用 DPAPI 加密保存；命令行输出与日志不含密钥内容。"}, args.json)
        return 0
    if args.action == "forget":
        if not args.yes:
            print("forget 会删除本机保存的凭证；确认后加 --yes。", file=sys.stderr)
            return 2
        store = KeyStore(DATA_ROOT)
        store.forget()
        emit({"forgotten": True, "source": store.source() or "missing"}, args.json)
        return 0
    if args.action == "import-legacy":
        legacy = Path.home() / ".bailian/config.json"
        if not legacy.is_file():
            print(f"找不到旧版凭证文件：{legacy}", file=sys.stderr)
            return 2
        KeyStore(DATA_ROOT).import_legacy()
        emit({"imported": True, "source": "store", "from": str(legacy)}, args.json)
        return 0
    status = key_status()
    if args.action == "status":
        if args.json:
            emit(status, True)
        else:
            print(f"来源   {status['source']}")
            print(f"状态   {status['state']}")
            if status.get("env_scope"):
                print(f"来源域 {status['env_scope']}")
            print(f"云端鉴权 {status['cloud_auth']}"
                  + (f"（{status['cloud_auth_at']} 验证）" if status.get("cloud_auth_at") else ""))
            if status["error"]:
                print(f"错误   {status['error']}")
            print("说明：本地可读不等于云端鉴权通过；verify 会发起一次真实请求（不发音频）。")
        return 0 if status["state"] == "readable" else 2
    if not args.yes:
        print("云端鉴权验证会发起一次真实请求（不发送音频）；确认后加 --yes。", file=sys.stderr)
        return 2
    if status["state"] != "readable":
        print("没有可用的凭证，无法验证云端鉴权。", file=sys.stderr)
        return 2
    from vdict.storage import KeyStore

    result = cloud_auth_probe(KeyStore(DATA_ROOT).get())
    result["source"] = status["source"]
    result["state"] = status["state"]
    save_key_verification(result)
    if args.json:
        emit(result, True)
    else:
        print(f"鉴权结果 {result.get('auth')}"
              + (f"（{result.get('code')} {result.get('message')}）" if result.get("code") else "")
              + (f" 错误：{result['error']}" if result.get("error") else ""))
        print(f"已记录：{key_verification_path()}")
    return 0 if result.get("auth") == "accepted" else 1


def cmd_uia(args):
    if os.name != "nt":
        print("UIA 探针只支持 Windows。", file=sys.stderr)
        return 2
    from vdict.uia import UiaBridge
    bridge = UiaBridge(True)
    try:
        result = bridge.probe()
    finally:
        bridge.close()
    emit({"read_only": True, **result}, args.json)
    return 0 if result.get("available") else 1


def cmd_budget(args):
    status = budget_status()
    if args.json:
        emit(status, True)
        return 0
    if status.get("error"):
        print(f"预算台账不可用：{status['error']}", file=sys.stderr)
        return 2
    print(f"台账条目 {status['entries']}，已预留 {status['total_cny']} 元"
          f"（价目 {status.get('price_date')}，来源 {status.get('source')}）")
    for kind, amount in sorted(status.get("by_kind_cny", {}).items()):
        print(f"  {kind:<10}{amount} 元")
    for kind, amount in sorted(status.get("remaining_cny", {}).items()):
        print(f"  剩余 {kind:<9}{amount} 元")
    return 0


def cmd_hotwords(args):
    """管理定制热词列表：把配置里的 asr_hotwords 同步为云端预编译词表并保存 vocabulary_id。"""
    from vdict.storage import KeyStore
    from vdict import vocab

    cfg = read_config()
    words = cfg.get("asr_hotwords") or {}
    model = cfg.get("stream_model")
    vid = cfg.get("asr_vocabulary_id")
    if args.action == "status":
        print(f"热词 {len(words)} 个（权重分布：", end="")
        from collections import Counter
        print(", ".join(f"{w}级×{n}" for w, n in sorted(Counter(words.values()).items())) + ")")
        print(f"当前模型 {model}；vocabulary_id {vid or '未配置'}")
        if model.startswith("qwen-audio"):
            print("说明：千问系模型走请求内联热词，无需预编译词表。")
        return 0
    if not args.yes:
        print("sync 会调用云端热词接口创建/更新词表（不产生识别费用）；确认后加 --yes。", file=sys.stderr)
        return 2
    if not words:
        print("配置里没有 asr_hotwords，先在设置或 config.json 中填写热词。", file=sys.stderr)
        return 2
    if model.startswith("qwen-audio"):
        print("千问系模型使用内联热词，无需预编译词表。", file=sys.stderr)
        return 2
    status = key_status()
    if status["state"] != "readable":
        print("没有可用凭证。", file=sys.stderr)
        return 2
    key = KeyStore(DATA_ROOT).get()
    target = [(w, words[w]) for w in words]
    # 优先更新配置里已保存的 ID；没有配置时按 ID 前缀找回已有列表，避免重复创建。
    if vid:
        vocab.update(key, model, vid, target)
        action = "更新"
    else:
        existing = vocab.find(key, model)
        if existing:
            vocab.update(key, model, existing["id"], target)
            vid = existing["id"]
            action = "更新"
        else:
            vid = vocab.create(key, model, target)
            action = "创建"
    save_config_patch({"asr_vocabulary_id": vid})
    print(f"已{action}热词列表 {vid}（target_model={model}，{len(target)} 词），并写入配置。")
    print("注意：更新已有词表需间隔约 5 分钟才会生效。")
    return 0


# Keep the task map here and read actual command actions from argparse. The
# first step in each group is a read-only example, never executed by the guide.
CAPABILITIES = {
    'health': ('客户端与后台健康', ('app', 'guard', 'status', 'doctor', 'deploy'),
               'deploy check --json',
               '核对安装、热键、守护、定时巡检、麦克风帧和历史库。启停、升级、注册或移除巡检及故障模拟均需授权。'),
    'dictation': ('快捷键、听写与尾音', ('session', 'config', 'mic', 'hotkey'),
                  'config get --key mic_tail_ms',
                  '按住说话，松手后补录尾音，Esc 取消。配置写盘后需重启。录音、常开麦克风、云端和输入分别授权。'),
    'latency': ('预览、定稿与输入延迟', ('trace', 'clipboard', 'uia'),
                'trace stats --window 24h --json',
                '分别看 first_hud_ms、mic_tail_ms、release_to_asr_ms 和 release_to_input_ms。详情可能含正文，剪贴板测试会注入输入。'),
    'models': ('引擎、热词与校对', ('local', 'polish', 'hotwords', 'key'),
               'config get --key engine',
               '默认 Message 并行本机草稿和云端定稿。可选本机流式、本机 HTTP 和云端同步。注意云端回退、远端校对与凭证保护。'),
    'history': ('历史、费用与数据恢复', ('history', 'export', 'budget', 'report'),
                'history costs --days 7 --json',
                '先只读检查，损坏时先备份再恢复到新库。导出可能含正文，删除、还原和付费重整理需单独授权。'),
    'evaluation': ('回归、基准与验收证据', ('gate', 'test', 'evidence', 'bench', 'rescore', 'polish-test', 'polish-eval'),
                   'evidence --json',
                   '核对报告、退出码与源码指纹。逻辑测试不代表设备或真人验收。云端评测需先确认数据范围和费用。'),
    'project': ('版本、文档与构建', ('version', 'docs', 'capabilities', 'build'),
                'docs contract --json',
                '源码默认值、磁盘配置、运行回执分开核对。构建写入新目录，安装另用 deploy install。'),
}


def cmd_capabilities(args):
    contract = docs_contract()
    topics = {}
    for key, (title, names, example, note) in CAPABILITIES.items():
        if args.topic and args.topic != key:
            continue
        topics[key] = dict(title=title, example='python sm.py ' + example, note=note,
                           commands={name: contract['commands'][name] for name in names})
    guide = dict(source_version=contract['versions']['core'], read_only=True, topics=topics,
                 reference='docs/CLI.md', skill='.agents/skills/speakmore/SKILL.md')
    if args.json:
        emit(guide, True)
        return 0
    print(f"SpeakMore {guide['source_version']}  |  源码能力索引，仅展示命令")
    for key, topic in topics.items():
        print(f"\n[{key}] {topic['title']}    {topic['example']}")
        print('  ' + topic['note'])
        if args.topic:
            for name, actions in topic['commands'].items():
                print('  ' + name + ('  ' + ' / '.join(actions) if actions else ''))
        else:
            print('  ' + ' · '.join(topic['commands']))
    print(f"\n按主题展开  python sm.py capabilities --topic latency\n参数与副作用  {guide['reference']}    Skill  {guide['skill']}")
    return 0


def docs_contract():
    from vdict import __version__
    from vdict.config import DEFAULTS
    from validation.verify import EXPECTED_LOGIC_COUNTS

    package = json.loads((ROOT / 'desktop/package.json').read_text(encoding='utf-8'))
    lock = json.loads((ROOT / 'desktop/package-lock.json').read_text(encoding='utf-8'))
    parser = build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    commands = {}
    for name, command in sorted(sub.choices.items()):
        commands[name] = sorted(str(value) for action in command._actions
                                if not action.option_strings and action.choices
                                for value in action.choices)
    keys = ('engine', 'stream_model', 'sync_model', 'mode', 'polish_model', 'polish_timeout',
            'local_cloud_fallback', 'local_refine', 'language', 'sample_rate', 'blocksize_ms',
            'vad_ms', 'max_seconds', 'mic_warm', 'mic_preroll_ms', 'mic_tail_ms', 'hud_hide_delay_ms', 'local_interim_interval',
            'history_days', 'retain_failed_audio', 'numeric_guard')
    return {
        'versions': {'core': __version__, 'desktop': package['version'],
                     'lock': lock['version'], 'lock_package': lock['packages']['']['version']},
        'defaults': {key: DEFAULTS[key] for key in keys},
        'logic': {'total': sum(EXPECTED_LOGIC_COUNTS.values()), 'suites': EXPECTED_LOGIC_COUNTS},
        'commands': commands,
    }


def cmd_docs(args):
    contract = docs_contract()
    if args.action == 'contract':
        emit(contract, True)
        return 0
    contract_errors = []
    if len(set(contract['versions'].values())) != 1:
        contract_errors.append('核心、桌面与 lockfile 产品版本不一致')
    cli_doc = ROOT / 'docs/CLI.md'
    text = cli_doc.read_text(encoding='utf-8') if cli_doc.is_file() else ''
    blocks = re.findall(r'<!-- sm-contract -->\s*```json\s*\n(.*?)\n```', text, re.S)
    if len(blocks) != 1:
        contract_errors.append('docs/CLI.md 必须包含唯一的 sm-contract JSON 块')
    else:
        try:
            documented = json.loads(blocks[0])
        except ValueError:
            documented = None
        if not isinstance(documented, dict):
            contract_errors.append('sm-contract 必须是有效 JSON 对象')
        else:
            for key in sorted(set(contract) | set(documented)):
                if key not in contract or key not in documented or documented[key] != contract[key]:
                    contract_errors.append(f'sm-contract.{key} 与源码不一致；用 sm docs contract 查看当前值')
    # 历史报告是冻结证据，不纳入当前文档检查。
    files = [ROOT / "README.md", ROOT / "AGENTS.md"]
    if (ROOT / "docs").is_dir():
        files += sorted((ROOT / "docs").glob("*.md"))
    for folder in ('.qoder', '.agents'):
        files += sorted((ROOT / folder / 'skills').rglob('SKILL.md'))
    files = [p for p in files if p.is_file()]
    missing = []
    checked = 0
    link_re = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
    code_re = re.compile(r"`([^`]+)`")
    path_re = re.compile(r"^((?:vdict|desktop|validation|reports|docs|scratch|tools|\.(?:qoder|agents)/skills)/[^:*<>]+|"
                         r"core_entry\.py|miccheck\.py|bench_asr_http\.py|bench_local\.py|bench_realtime\.py|"
                         r"bench_warm\.py|rescore\.py|sm\.py|build-windows\.ps1|README\.md|AGENTS\.md)(?::(\d+))?$")
    for path in files:
        text = path.read_text(encoding="utf-8")
        for raw in link_re.findall(text):
            target = raw.strip().split()[0].strip("<>\"'")
            if not target or target.startswith(("#", "http://", "https://", "mailto:", "file://")):
                continue
            target = target.split("#", 1)[0]
            if not target:
                continue
            checked += 1
            if not (path.parent / target).exists():
                missing.append(f"{path.relative_to(ROOT)} -> {raw}")
        for token in code_re.findall(text):
            match = path_re.match(token.strip())
            if not match:
                continue
            target = ROOT / match.group(1)
            checked += 1
            if not target.exists():
                missing.append(f"{path.relative_to(ROOT)} -> `{token}`")
                continue
            if match.group(2):
                count = sum(1 for _ in target.open(encoding="utf-8", errors="ignore"))
                if int(match.group(2)) > count:
                    missing.append(f"{path.relative_to(ROOT)} -> `{token}` (超出 {count} 行)")
    if args.json:
        emit({"files": len(files), "checked": checked, "missing": missing,
              "contract_errors": contract_errors, "contract": contract}, True)
    else:
        print(f"检查 {len(files)} 个文档，{checked} 处引用")
        for item in missing:
            print(f"  缺失 {item}")
        for item in contract_errors:
            print(f"  契约 {item}")
        print("文档引用与核心契约完整" if not missing and not contract_errors
              else f"发现 {len(missing)} 处引用缺失、{len(contract_errors)} 处契约不一致")
    return 1 if missing or contract_errors else 0


def cmd_clipboard(args):
    if args.action == 'owner-check':
        from validation.clipboard_owner import check
        report = check()
        if args.run_dir:
            folder = Path(args.run_dir)
            folder.mkdir(parents=True, exist_ok=False)
            (folder/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2), encoding='utf-8')
        emit(report, args.json)
        return report['exit_code']
    if args.action == 'test':
        if not args.yes:
            print('clipboard test 会临时改写剪贴板并注入受控输入；请显式传 --yes。', file=sys.stderr)
            return 2
        from validation.clipboard_integration import run
        report = run(Path(args.run_dir) if args.run_dir else None)
        emit(report, args.json)
        return report['exit_code']
    if os.name != 'nt':
        raise ValueError('剪贴板诊断只支持 Windows')
    import ctypes
    from ctypes import wintypes
    from vdict.native import WinClipboard, user32, kernel32, _dup_clipboard_handle, _free_clipboard_items
    names = {1:'CF_TEXT', 2:'CF_BITMAP', 3:'CF_METAFILEPICT', 7:'CF_OEMTEXT', 8:'CF_DIB',
             9:'CF_PALETTE', 13:'CF_UNICODETEXT', 14:'CF_ENHMETAFILE', 15:'CF_HDROP',
             16:'CF_LOCALE', 17:'CF_DIBV5', 128:'CF_OWNERDISPLAY'}
    user32.GetClipboardOwner.restype = wintypes.HWND
    owner = user32.GetClipboardOwner()
    owner_pid = wintypes.DWORD()
    if owner: user32.GetWindowThreadProcessId(owner, ctypes.byref(owner_pid))
    report = {'read_only': True, 'owner_pid': owner_pid.value, 'formats': [], 'error': None,
              'sequence_before': user32.GetClipboardSequenceNumber()}
    driver = WinClipboard()
    opened = False
    try:
        driver.open(); opened = True
        report['open_ok'] = True
        fmt = 0
        while True:
            kernel32.SetLastError(0)
            fmt = user32.EnumClipboardFormats(fmt)
            error = kernel32.GetLastError()
            if not fmt:
                if error: raise OSError(error, '枚举剪贴板失败')
                break
            name = ctypes.create_unicode_buffer(256)
            user32.GetClipboardFormatNameW(fmt, name, len(name))
            row = {'id': fmt, 'name': names.get(fmt, name.value or 'unknown')}
            kernel32.SetLastError(0)
            handle = user32.GetClipboardData(fmt)
            row.update(readable=bool(handle), read_error=kernel32.GetLastError())
            if handle:
                kernel32.SetLastError(0)
                copy = _dup_clipboard_handle(fmt, handle)
                row.update(backup_ok=copy is not None, backup_error=kernel32.GetLastError())
                if copy: _free_clipboard_items([(fmt, *copy)])
            else: row['backup_ok'] = False
            report['formats'].append(row)
        report['snapshot_ok'] = all(row['backup_ok'] for row in report['formats'])
    except OSError as exc:
        report['error'] = str(exc)
    finally:
        if opened: driver.close()
        driver.dispose()
    report['sequence_after'] = user32.GetClipboardSequenceNumber()
    report['exit_code'] = 0 if report.get('snapshot_ok') and not report['error'] else 1
    if args.run_dir:
        folder = Path(args.run_dir)
        folder.mkdir(parents=True, exist_ok=False)
        (folder/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2), encoding='utf-8')
    emit(report, args.json)
    return report['exit_code']


def cmd_hotkey(args):
    from validation.hotkey_diagnostics import check
    report = check(args.pid or [])
    if args.run_dir:
        folder = Path(args.run_dir)
        folder.mkdir(parents=True, exist_ok=False)
        (folder/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    emit(report, args.json)
    return 2 if any(row.get('error') for row in [report['current'], *report['processes']]) else 0


def cmd_build(args):
    if os.name != "nt":
        print("安装包构建只支持 Windows。", file=sys.stderr)
        return 2
    command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "build-windows.ps1")]
    if getattr(args, 'offline', False): command.append('-Offline')
    if getattr(args, 'output', None): command.extend(['-Output', str(Path(args.output).resolve())])
    if getattr(args, 'checksums_only', False): command.append('-ChecksumsOnly')
    if getattr(args, 'icons_only', False): command.append('-IconsOnly')
    return run(command)


def cmd_local(args):
    path = DATA_ROOT / 'config.json'
    if args.action.startswith('server-'):
        from vdict.operations import server_command
        result = server_command(args, DATA_ROOT)
        emit(result, True)
        return 0 if result.get('ok', True) else 1
    if args.action == 'launch':
        app = Path(args.app or '').resolve()
        if os.name != 'nt' or app.name.lower() != 'speakmore.exe' or not app.is_file():
            raise ValueError('--app 必须指向已构建的 SpeakMore.exe')
        env = dict(os.environ)
        env.pop('ELECTRON_RUN_AS_NODE', None)
        launch_arg = '--silent' if getattr(args, 'background', False) else '--show'
        launch_args = [launch_arg, '--resume'] if launch_arg == '--silent' else [launch_arg]
        if getattr(args, 'elevated', False):
            import ctypes
            from ctypes import wintypes
            shell = ctypes.WinDLL('shell32', use_last_error=True)
            shell.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                           wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
            shell.ShellExecuteW.restype = ctypes.c_ssize_t
            previous_node_mode = os.environ.pop('ELECTRON_RUN_AS_NODE', None)
            try:
                result = shell.ShellExecuteW(None, 'runas', str(app), subprocess.list2cmdline(launch_args), str(app.parent), 0 if launch_arg == '--silent' else 1)
            finally:
                if previous_node_mode is not None: os.environ['ELECTRON_RUN_AS_NODE'] = previous_node_mode
            if result <= 32:
                raise OSError(f'管理员启动未完成（ShellExecute={result}）；请检查是否取消了 UAC')
            emit({'app': str(app), 'launch_requested': True, 'elevation_requested': True,
                  'background': launch_arg == '--silent', 'verification_required': True}, True)
            return 0
        process = subprocess.Popen([str(app), *launch_args], cwd=app.parent, env=env,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        emit({'app': str(app), 'pid': process.pid, 'launched': True}, True)
        return 0
    if args.action == 'configure':
        changes = {'engine': args.engine or 'local'}
        if args.model: changes['local_model'] = args.model
        if getattr(args, 'refine', None) is not None: changes['local_refine'] = args.refine
        if getattr(args, 'cloud_fallback', None) is not None: changes['local_cloud_fallback'] = args.cloud_fallback
        if changes.get('local_cloud_fallback') is False:
            changes['mode'] = 'quick'
        values, backup = save_config_patch(changes)
        emit({'engine':values['engine'],'local_cloud_fallback':values['local_cloud_fallback'],
              'mode':values['mode'], 'remote_polish_enabled':values['mode'] == 'organize',
              'local_model':values['local_model'], 'local_refine':values['local_refine'],
              'backup':str(backup) if backup else None,'restart_required':True}, True)
        return 0
    if args.action == 'test':
        from vdict.config import validate
        cfg = validate(json.loads(path.read_text(encoding='utf-8')) if path.exists() else {})
        if args.engine:
            cfg['engine'] = args.engine
        elif cfg['engine'] not in ('local', 'local-http'):
            cfg['engine'] = 'local'
        from validation.local_integration import run_local
        return run_local(args, cfg)
    if args.action == 'live':
        from vdict.config import validate
        cfg = validate(json.loads(path.read_text(encoding='utf-8')) if path.exists() else {})
        if args.engine:
            cfg['engine'] = args.engine
        elif cfg['engine'] not in ('local', 'local-http'):
            cfg['engine'] = 'local'
        from validation.local_live import run_live
        return run_live(args, cfg)
    if args.action == 'ui-check':
        code = run(['node', '--test', 'hud.test.cjs', 'lifecycle.test.cjs'], cwd=ROOT/'desktop')
        if code: return code
        return run(['npm.cmd' if os.name=='nt' else 'npm', 'run', 'build'], cwd=ROOT/'desktop')


def cmd_polish_test(args):
    from validation.polish_test import run as run_polish_test
    return asyncio.run(run_polish_test(args))


def cmd_polish_eval(args):
    from validation.polish_eval import run as run_polish_eval
    return asyncio.run(run_polish_eval(args))


def read_config():
    from vdict.config import validate
    path = DATA_ROOT / 'config.json'
    return validate(json.loads(path.read_text(encoding='utf-8')) if path.exists() else {})


def save_config_patch(changes):
    from vdict.config import Config, DEFAULTS, validate
    if not isinstance(changes, dict) or not changes:
        raise ValueError('配置补丁须为非空 JSON 对象')
    unknown = set(changes) - set(DEFAULTS)
    if unknown: raise ValueError('不支持的设置：' + ', '.join(sorted(unknown)))
    current = read_config()
    if 'hotkey' in changes:
        if not isinstance(changes['hotkey'], dict):
            raise ValueError('hotkey 必须为 JSON 对象')
        changes = {**changes, 'hotkey': {**current['hotkey'], **changes['hotkey']}}
    values = validate({**current, **changes})
    if values == current and (DATA_ROOT / 'config.json').exists():
        return values, None
    # Validate before creating a backup or modifying any file.
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    path = DATA_ROOT / 'config.json'
    backup = None
    if path.exists():
        backup = path.with_name('config.before-cli-' + str(time.time_ns()) + '.json')
        with backup.open('xb') as handle: handle.write(path.read_bytes())
    config = Config.__new__(Config)
    config.root, config.path, config.values = DATA_ROOT, path, current
    return config.save(changes), backup


def cmd_config(args):
    from vdict.config import DEFAULTS
    if args.action == 'get':
        values = read_config()
        if args.key:
            if args.key not in DEFAULTS: raise ValueError('未知配置字段')
            values = values[args.key]
        emit(values, True)
        return 0
    patch = {}
    if args.file:
        patch = json.loads(Path(args.file).read_text(encoding='utf-8-sig'))
        if not isinstance(patch, dict): raise ValueError('--file 须包含 JSON 对象')
    for assignment in args.assignments or []:
        key, sep, raw = assignment.partition('=')
        if not sep or not key: raise ValueError('--set 使用 KEY=JSON；字符串须加 JSON 引号')
        patch[key] = json.loads(raw)
    existed = (DATA_ROOT / 'config.json').exists()
    before = read_config()
    values, backup = save_config_patch(patch)
    emit({'saved':not existed or values != before, 'path':str(DATA_ROOT/'config.json'),
          'changed':{k:values[k] for k in patch}, 'backup':str(backup) if backup else None,
          'restart_required':values != before, 'runtime_applied':False}, True)
    return 0


def cmd_polish(args):
    """One mode-backed switch. Never performs a model request."""
    from types import SimpleNamespace
    from vdict.operations import app_command
    if args.elevated and not args.app: raise ValueError('--elevated 需要 --app')
    before = read_config()
    runtime = None
    if args.app:
        observed = app_command(SimpleNamespace(app=args.app, action='status', elevated=False, result_file=None), ROOT, DATA_ROOT)
        if observed.get('runtime_config_verified'): runtime = observed['runtime']
        if args.action != 'status' and (runtime is None or runtime.get('active_session')):
            raise ValueError('指定实例未验证或正在听写；待空闲后重试，配置未修改')
    values, backup = before, None
    if args.action != 'status':
        values, backup = save_config_patch({'mode': 'organize' if args.action == 'on' else 'quick'})
    enabled = values['mode'] == 'organize'
    applied = runtime is not None and runtime.get('config', {}).get('mode') == values['mode']
    restarted = False
    if args.action != 'status' and args.app and not applied:
        result = app_command(SimpleNamespace(app=args.app, action='restart', elevated=args.elevated, result_file=None), ROOT, DATA_ROOT)
        if not result.get('ok'): raise RuntimeError('配置已保存，但实例重启失败；使用 sm polish status --app PATH 检查')
        restarted = True
        for _ in range(16):
            observed = app_command(SimpleNamespace(app=args.app, action='status', elevated=False, result_file=None), ROOT, DATA_ROOT)
            runtime = observed.get('runtime') if observed.get('runtime_config_verified') else None
            applied = runtime is not None and runtime.get('config', {}).get('mode') == values['mode']
            if applied: break
            time.sleep(.25)
    emit({'remote_polish_enabled': enabled, 'mode': values['mode'], 'model': values['polish_model'],
          'saved': values != before, 'backup': str(backup) if backup else None,
          'runtime_verified': runtime is not None,
          'runtime_remote_polish_enabled': runtime.get('config', {}).get('mode') == 'organize' if runtime else None,
          'runtime_applied': applied, 'restart_required': not applied, 'restarted': restarted,
          'note': '开关仅控制识别后的远端文字校对；不改变 ASR 引擎或云端失败回退。面板切换对下一次听写直接生效；CLI 仅写盘时需重启。'}, True)
    return 1 if restarted and not applied else 0


def cmd_app(args):
    from vdict.operations import app_command
    result = app_command(args, ROOT, DATA_ROOT)
    emit(result, True)
    return 0 if result.get('ok', True) else 1


def cmd_guard(args):
    from vdict.operations import guardian_status, recovery_task
    if args.result_file and (args.result_file.exists() or not args.result_file.parent.is_dir()):
        raise ValueError('--result-file 必须为已有目录中的新文件')
    if args.action in ('enable', 'disable'):
        if not args.yes:
            raise ValueError('注册或移除当前用户的每分钟巡检，授权后加 --yes')
        result = recovery_task(args.app, DATA_ROOT, args.action)
    elif args.action == 'verify':
        if not args.yes:
            raise ValueError('guard verify 会模拟空闲进程故障；授权后加 --yes')
        from vdict import deployment, operations
        from vdict.control import request
        from vdict.runtime_status import process_birth, recent_receipt
        if not operations.same_path(args.app, deployment.installation()):
            raise ValueError('guard verify 只验证统一安装路径')
        before = deployment.check(DATA_ROOT)
        runtime = before.get('runtime') or {}
        if (not before['ok'] or not recent_receipt(runtime) or not runtime.get('process_birth')
                or 'active_session' not in runtime or runtime['active_session'] is not None):
            raise ValueError('安装、守护或近期空闲回执未通过核验，拒绝故障验证')
        rows = operations.processes()
        old_pid = before['runtime']['pid']
        target = next((r for r in rows if r['ProcessId'] == old_pid), None)
        if args.target == 'desktop':
            candidates = [r for r in rows if operations.same_path(r.get('ExecutablePath'), args.app)
                          and '--type=' not in (r.get('CommandLine') or '')]
            if len(candidates) != 1: raise ValueError('桌面主进程身份不唯一')
            target = candidates[0]
        elif target:
            parent = next((r for r in rows if r['ProcessId'] == target['ParentProcessId']), None)
            if parent and operations.same_path(parent.get('ExecutablePath'), target.get('ExecutablePath')):
                target = parent  # PyInstaller one-file wrapper owns the live core child.
        if target is None: raise ValueError('目标进程已经退出')
        live = request(DATA_ROOT, 'status', timeout=2)
        status = live.get('result') or {}
        if (live.get('ok') is not True or status.get('state') != 'idle' or status.get('active') is not None
                or not recent_receipt(runtime) or process_birth(old_pid) != runtime['process_birth']):
            raise ValueError('实时控制通道未确认原核心空闲，拒绝故障验证')
        started = time.monotonic()
        operations.kill_owned(target)
        deadline = started + 60
        after = None
        while time.monotonic() < deadline:
            after = deployment.check(DATA_ROOT)
            if (after['ok'] and after['runtime']['process_birth'] != before['runtime']['process_birth']): break
            time.sleep(.5)
        result = {'ok':bool(after and after['ok'] and
                          after['runtime']['process_birth'] != before['runtime']['process_birth']),
                  'target':args.target, 'terminated_pid':target['ProcessId'], 'old_core_pid':old_pid,
                  'elapsed_seconds':round(time.monotonic()-started, 2), 'check':after}
    else:
        result = guardian_status(args.app, DATA_ROOT)
    if args.result_file:
        with args.result_file.open('x', encoding='utf-8') as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
    emit(result, True)
    return 0 if result['ok'] else 1


def cmd_deploy(args):
    from vdict import deployment
    if args.result_file and (args.result_file.exists() or not args.result_file.parent.is_dir()):
        raise ValueError('--result-file 必须为已有目录中的新文件')
    try:
        if args.action == 'install':
            if not args.package_dir: raise ValueError('deploy install 需要 --package-dir')
            result = deployment.install(args.package_dir, ROOT, DATA_ROOT)
        elif args.action == 'launch':
            result = deployment.launch(args.entry, DATA_ROOT)
        else:
            result = deployment.check(DATA_ROOT)
    except Exception as exc:
        result = {'ok':False, 'action':args.action, 'error':type(exc).__name__+': '+str(exc)}
    if args.result_file:
        target = Path(args.result_file)
        with target.open('x', encoding='utf-8') as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
    emit(result, True)
    return 0 if result['ok'] else 1


def cmd_session(args):
    if os.name != "nt":
        print("会话控制只支持 Windows。", file=sys.stderr)
        return 2
    if args.action == "start" and not args.yes:
        print("session start 会启动麦克风采集；确认后加 --yes。", file=sys.stderr)
        return 2
    from vdict.control import ControlError, request as control_request
    try:
        result = control_request(DATA_ROOT, args.action, timeout=args.timeout)
    except ControlError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    emit(result, True)
    return 0 if result.get("ok") else 1


def cmd_trace(args):
    """Read-only persisted traces or pure offline gate evaluation."""
    from vdict.gating import evaluate, VERSION
    from vdict.trace import summary
    if args.action == 'gate':
        if args.raw is None or args.candidate is None: raise ValueError('trace gate 需要 --raw 与 --candidate；不调用远端模型')
        emit({'scope': 'offline_gate_evaluation', **evaluate(args.raw, args.candidate, args.term or [], args.policy)}, True)
        return 0
    if args.action == 'stats':
        from vdict.health import stats, window_cutoff
        cutoff = window_cutoff(args.window)
        rows, _ = session_rows(args.db, details=True, include_calls=False, since=cutoff)
        emit(stats(rows, Path(args.db or DB).parent, args.window, cutoff=cutoff), True)
        return 0
    if args.action == 'get':
        if not args.session_id: raise ValueError('trace get 需要 --session-id')
        rows, _ = session_rows(args.db, details=True, include_calls=False, session_id=args.session_id)
        row = next((r for r in rows if r['id'] == args.session_id), None)
        if row is None: raise ValueError('未找到该会话')
        emit(row, True)
    else:
        if args.limit < 1: raise ValueError('trace list --limit 必须为正整数')
        limit = min(args.limit, 500)
        rows, _ = session_rows(args.db, details=True, include_calls=False, newest=None if args.query else limit)
        rows = [r for r in reversed(rows) if not args.query or args.query.lower() in json.dumps(r, ensure_ascii=False).lower()]
        emit({'source': str(Path(args.db or DB)), 'read_only': True, 'current_offline_guard_version': VERSION,
              'sessions': [summary(r) for r in rows[:limit]]}, True)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="sm", description="SpeakMore 开发与运维 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser('capabilities', help='按任务查能力、只读示例与操作边界，不访问用户数据')
    p.add_argument('--topic', choices=tuple(CAPABILITIES), help='展开一个主题下的命令与动作')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_capabilities)

    p = sub.add_parser('polish', help='远端文字校对开关：off 低延迟原文 / on 校对 / status 查询；不调用模型')
    p.add_argument('action', choices=('off', 'on', 'status'))
    p.add_argument('--app', help='运行中的 SpeakMore.exe；切换时验证空闲、重启并核实运行配置')
    p.add_argument('--elevated', action='store_true', help='重启管理员实例时通过系统 UAC 执行')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_polish)

    p = sub.add_parser('trace', help='只读链路日志或离线校验门控；不录音、不投递、不调用云端')
    p.add_argument('action', choices=('list', 'get', 'gate', 'stats'))
    p.add_argument('--window', choices=('24h', '7d', '30d'), default='24h')
    p.add_argument('--db', type=Path)
    p.add_argument('--session-id')
    p.add_argument('--query', default='')
    p.add_argument('--limit', type=int, default=20)
    p.add_argument('--raw')
    p.add_argument('--candidate')
    p.add_argument('--policy', choices=('equivalent', 'warn', 'strict'), default='equivalent')
    p.add_argument('--term', action='append')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_trace)

    p = sub.add_parser('config', help='读取或校验、备份、原子写入全部产品配置；写盘后需重启')
    p.add_argument('action', choices=('get', 'set'))
    p.add_argument('--key', help='get 只读取指定字段')
    p.add_argument('--set', dest='assignments', action='append', help='KEY=JSON，可重复')
    p.add_argument('--file', help='JSON 对象配置补丁文件')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_config)

    p = sub.add_parser('app', help='后台查询、停止或重启指定 SpeakMore 进程树；停止/重启会中断当前会话')
    p.add_argument('action', choices=('status', 'stop', 'restart'))
    p.add_argument('--app', required=True, help='SpeakMore.exe 绝对路径')
    p.add_argument('--elevated', action='store_true', help='通过 Windows UAC 以管理员执行停止/重启')
    p.add_argument('--json', action='store_true')
    p.add_argument('--result-file', help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_app)

    p = sub.add_parser('guard', help='检查守护，启停当前用户的每分钟巡检，或验证故障恢复')
    p.add_argument('action', choices=('status', 'enable', 'disable', 'verify'))
    p.add_argument('--app', required=True, help='SpeakMore.exe 绝对路径')
    p.add_argument('--target', choices=('desktop','core'), default='desktop', help='verify 模拟故障的空闲进程')
    p.add_argument('--yes', action='store_true', help='确认注册或移除巡检，或确认故障验证会终止目标进程')
    p.add_argument('--result-file', type=Path, help='将守护回执写入已有目录的新文件')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_guard)

    p = sub.add_parser('deploy', help='统一用户安装版、快捷方式、真实登录项和守护目标；install/launch 有副作用')
    p.add_argument('action', choices=('install', 'check', 'launch'))
    p.add_argument('--package-dir', type=Path, help='install 的已构建目录，含 setup 和 SHA256SUMS.txt')
    p.add_argument('--entry', choices=('desktop', 'start-menu', 'login'), default='desktop', help='launch 的 Windows 实际启动入口')
    p.add_argument('--result-file', type=Path, help='将无正文部署回执写入新文件，拒绝覆盖')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_deploy)

    p = sub.add_parser('session', help='经仅限当前用户的控制管道查询或控制运行中实例；start 会启动录音')
    p.add_argument('action', choices=('status', 'start', 'stop', 'cancel'))
    p.add_argument('--yes', action='store_true', help='确认 start 启动麦克风采集')
    p.add_argument('--timeout', type=float, default=5.0, help='连接与响应超时秒数')
    p.add_argument('--json', action='store_true')
    p.set_defaults(func=cmd_session)

    p = sub.add_parser('hotkey', help='只读检查进程权限，排查管理员终端热键/输入差异')
    p.add_argument('action', choices=('check',))
    p.add_argument('--pid', type=int, action='append', help='需要比较的进程 PID，可重复')
    p.add_argument('--json', action='store_true')
    p.add_argument('--run-dir', help='新的只读诊断证据目录')
    p.set_defaults(func=cmd_hotkey)

    p = sub.add_parser('clipboard', help='剪贴板只读诊断或受控窗口兼容输入测试，不输出用户正文')
    p.add_argument('action', choices=('check', 'owner-check', 'test'))
    p.add_argument('--json', action='store_true')
    p.add_argument('--run-dir', help='将无正文诊断写入新的证据目录')
    p.add_argument('--yes', action='store_true', help='确认临时改写剪贴板并向受控窗口注入输入')
    p.set_defaults(func=cmd_clipboard)

    p = sub.add_parser('local', help='本地 ASR 回放、采集、配置、构建与进程管理；test/live 禁用云端，启动产品遵守其配置')
    p.add_argument('action', choices=('test', 'live', 'configure', 'ui-check', 'launch',
                                    'server-start', 'server-status', 'server-stop'))
    p.add_argument('--engine', choices=('local', 'local-http'), help='configure/test/live 本地引擎；configure 默认 local，test/live 在当前非本地引擎时选 local')
    p.add_argument('--model', help='configure 本地 HTTP 模型标识；server-start 使用 0.6b 或 1.7b')
    p.add_argument('--server-root', default=None, help='已有 Qwen 代理部署目录，默认 ~/qwen-asr')
    p.add_argument('--wait', type=float, default=45, help='后台服务就绪等待秒数（1–60）')
    p.add_argument('--json', action='store_true')
    p.add_argument('--app', help='launch 的 SpeakMore.exe 绝对路径')
    p.add_argument('--elevated', action='store_true', help='launch 显式请求管理员权限，UAC 由用户确认')
    p.add_argument('--background', action='store_true', help='launch 以托盘后台模式启动')
    p.add_argument('--limit', type=int, default=40, help='test 语料数，1–语料条数，默认40')
    p.add_argument('--corpus', help='test 语料 corpus.json 路径（默认 20261019 集）')
    p.add_argument('--set', action='append', metavar='KEY=VALUE',
                   help='test 临时覆盖配置键（JSON 值解析），可多次；engine/mode/隔离相关键禁止')
    p.add_argument('--run-dir', help='test 的新结果目录')
    p.add_argument('--seconds', type=float, default=20., help='live 录音时长（秒），默认 20')
    p.add_argument('--rounds', type=int, default=1, help='live 在同一 Core/模型上连续采集轮数（1–10），默认1')
    p.add_argument('--file', help='live 改为按实时节奏回放该 wav 文件（不占用麦克风）')
    p.add_argument('--refine', action=argparse.BooleanOptionalAction, default=None,
                   help='live/configure 启用本地 Qwen 分段复核；--no-refine 关闭')
    p.add_argument('--cloud-fallback', action=argparse.BooleanOptionalAction, default=None,
                   help='configure 设置云端回退；--no-cloud-fallback 同时关闭远端校对（quick），省略保留原设置')
    p.set_defaults(func=cmd_local)

    p = sub.add_parser("version", help="打印产品与 Python 版本")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_version)

    p = sub.add_parser("doctor", help="检查依赖、数据库、设备、凭证与数据目录")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("status", help="汇总版本、健康、门禁与看板状态")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("gate", help="运行逻辑测试或判定指定证据目录")
    p.add_argument("layer", choices=LAYERS)
    p.add_argument("--run-dir", help="指定新的结果目录")
    p.add_argument("--evidence", help="device/synthetic/human 的证据目录（必填；只判定，不采集）")
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser("test", help="运行逻辑测试（等价 gate logic）")
    p.add_argument("--run-dir", help="指定新的结果目录")
    p.set_defaults(func=lambda a: cmd_gate(argparse.Namespace(layer="logic", run_dir=a.run_dir, evidence=None)))

    p = sub.add_parser("report", help="重新生成识别与延迟看板")
    p.add_argument("--db", help="显式指定会话库；默认遵守 VOICEDICT_DATA_DIR")
    p.add_argument("--out", help="输出目录；默认 reports/speakmore-report")
    p.add_argument("--open", action="store_true", help="生成后用浏览器打开")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("mic", help="麦克风设备、电平与识别自检")
    p.add_argument("-d", "--device", help="设备序号；缺省为系统默认")
    p.add_argument("-s", "--seconds", type=float, help="录音秒数")
    p.add_argument("--save", help="保存 wav 路径")
    p.add_argument("--asr", action="store_true", help="录音后送云端识别，必须同时 --save")
    p.set_defaults(func=cmd_mic)

    p = sub.add_parser("bench", help="延迟与识别基准：realtime/warm/http 走云端（http 无 --yes 仅显示计划）；local/compare-local 离线")
    p.add_argument("kind", choices=("realtime", "warm", "http", "local", "compare-local"))
    p.add_argument("--yes", action="store_true", help="确认产生云端费用")
    p.add_argument("--audio", help="realtime 参考音频路径")
    p.add_argument("--models", nargs="*", help="realtime 模型列表")
    p.add_argument("--modes", nargs="*", choices=("stream", "burst"), help="realtime 喂音方式")
    p.add_argument("--rounds", type=int, help="realtime 轮数")
    p.add_argument("--vad", type=int, help="realtime VAD 毫秒")
    p.add_argument("--model", help="warm/http 模型；local 模型标签（必填）")
    p.add_argument("--idle", type=float, help="warm 空闲秒数")
    p.add_argument("--limit", type=int, help="http/local 语料条数")
    p.add_argument("--max-calls", type=int, help="http 本批最多新增付费请求")
    p.add_argument("--max-cost", type=float, help="http 本批最高预留费用（元）")
    p.add_argument("--fresh", action="store_true", help="http 绕过相同音频与参数的成功缓存")
    p.add_argument("--style", choices=("input_audio", "audio"), help="http 音频载荷风格")
    p.add_argument("--mode", choices=("sync", "async"), help="http 调用方式；filetrans 模型须用 async")
    p.add_argument("--out", help="http/local 结果输出路径")
    p.add_argument("--python", help="local 基准的隔离 venv 解释器；默认 ~/asr-local/venv/Scripts/python.exe")
    p.add_argument("--threads", type=int, help="local 推理线程数")
    p.add_argument("--corpus", help="local 语料 corpus.json 路径")
    p.set_defaults(func=cmd_bench)

    p = sub.add_parser("rescore", help="按参考稿与 CER 重新评估历史识别结果")
    p.add_argument("--dir", help="结果目录，默认 bench")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_rescore)

    p = sub.add_parser("history", help="会话查询、健康保全、录音导出；delete/organize 为破坏性或付费操作，需 --yes")
    p.add_argument("action", choices=("list", "review", "usage", "costs", "check", "diagnose", "backup", "recover",
                                      "audio", "delete", "organize", "restore"))
    p.add_argument('--from-export', action='append', help='recover 合并已确认的本地历史详情 JSON；可重复')
    p.add_argument('--from', dest='source', help='restore 的已验证恢复库；需离线和 --yes')
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--query", help="按原文/成品/错误/状态/模型搜索")
    p.add_argument("--details", action="store_true", help="list 的 JSON 包含时序、校对结果及调用详情；只读")
    p.add_argument("--session-id", help="audio/delete/organize 的会话 id")
    p.add_argument("--all", action="store_true", help="delete 清空全部会话与调用")
    p.add_argument("--yes", action="store_true", help="确认删除（不可撤销）或云端整理（产生费用）")
    p.add_argument("--timeout", type=float, default=30, help="delete/organize 等待核心响应的秒数（默认 30），超时不自动重试")
    p.add_argument("--out", help="backup/review/costs 的新目录；recover 的新数据库路径；audio 的新 wav 文件")
    p.add_argument("--days", type=int, default=30, help="costs 的北京时间自然日数（含今天，默认 30）")
    p.add_argument("--model", help="costs 仅核算指定模型；默认全部模型")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("export", help="导出会话为 JSON/CSV")
    p.add_argument("--format", choices=("json", "csv", "both"), default="both")
    p.add_argument("--out", help="输出目录，默认 reports/exports")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("evidence", help="查看各验收层最新证据与源码指纹")
    p.add_argument("--json", action="store_true")
    p.add_argument("--strict", action="store_true", help="要求四层齐全、最新均 PASS、退出码 0、源码明确匹配且无坏报告，否则退出 1")
    p.add_argument("--history", action="store_true", help="同时列出每层最近若干次运行")
    p.add_argument("--limit", type=int, default=5, help="--history 每层显示的条数")
    p.set_defaults(func=cmd_evidence)

    p = sub.add_parser("hotwords", help="定制热词列表管理（sync 会调用云端热词接口）")
    p.add_argument("action", choices=("status", "sync"))
    p.add_argument("--yes", action="store_true", help="确认执行云端词表操作")
    p.set_defaults(func=cmd_hotwords)

    p = sub.add_parser("docs", help="文档引用与核心契约检查；contract 输出源码版本、默认值、门禁与命令清单")
    p.add_argument("action", choices=("check", "contract"))
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_docs)

    p = sub.add_parser("key", help="凭证状态、保存、删除、旧版导入与云端鉴权；密钥只经文件或 stdin")
    p.add_argument("action", choices=("status", "verify", "set", "forget", "import-legacy"))
    p.add_argument("--file", help="set 从该文件读取密钥（UTF-8）")
    p.add_argument("--stdin", action="store_true", help="set 从标准输入读取密钥")
    p.add_argument("--yes", action="store_true", help="verify 确认一次真实请求；forget 确认删除凭证")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_key)

    p = sub.add_parser("uia", help="只读探测 UI Automation 可用性；不触碰剪贴板、不注入输入")
    p.add_argument("action", choices=("info",))
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_uia)

    p = sub.add_parser("budget", help="查看请求前预算台账")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_budget)

    p = sub.add_parser("polish-test", help="用百炼固定 Qwen 快照评估 SenseVoice 文本纠错；仅发送本地测试转写")
    p.add_argument("--input", required=True, help="validation/runs 下 local test 的 report.json")
    p.add_argument("--context", default="", help="固定领域背景与术语；不传入参考答案")
    p.add_argument("--limit", type=int, default=10, help="最多测试样本数（1–40），默认 10")
    p.add_argument("--yes", action="store_true", help="确认发送识别文本到百炼并产生费用")
    p.set_defaults(func=cmd_polish_test)

    p = sub.add_parser("polish-eval", help="三版提示词交错对照、保留集验证与重复一致性评测；最多76次真实文本请求")
    p.add_argument("--input", required=True, help="40条 SenseVoice local test 的 report.json")
    p.add_argument("--yes", action="store_true", help="确认真实百炼文本请求与费用")
    p.set_defaults(func=cmd_polish_eval)

    p = sub.add_parser("build", help="重建核心、界面与安装包")
    p.add_argument('--offline', action='store_true', help='复用已安装构建依赖与 Electron，不下载依赖')
    p.add_argument('--output', help='新的打包输出目录；默认带时间戳的独立目录')
    p.add_argument('--checksums-only', action='store_true', help='仅为已生成的 --output 目录补全 SHA-256 清单')
    p.add_argument('--icons-only', action='store_true', help='生成 1024 px PNG 和多尺寸 Windows ICO，不安装')
    p.set_defaults(func=cmd_build)
    return parser


def main(argv=None):
    if not sys.stdout.isatty():
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"sm: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
