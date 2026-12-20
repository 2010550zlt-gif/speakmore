"""会话库损坏来源实验：只在临时目录内操作，不读取真实库。

目的：确认哪些并发/维护动作会让 WAL 库出现 `database disk image is malformed`
或 `PRAGMA quick_check` 失败，并区分“SQLite 一致性保全”与“文件拷贝保全”的差别。

每个场景独立目录、独立数据库，结果写入 validation/runs/<ts>-db-lab/。
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RUN = ROOT / "validation" / "runs" / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-db-lab"


def make_db(path: Path, rows: int = 40, journal: str = "wal") -> None:
    con = sqlite3.connect(path)
    con.execute(f"PRAGMA journal_mode={journal}")
    con.execute("CREATE TABLE sessions(id TEXT PRIMARY KEY, created REAL NOT NULL, data TEXT NOT NULL)")
    con.execute("CREATE TABLE calls(id TEXT PRIMARY KEY, session_id TEXT, created REAL NOT NULL, data TEXT NOT NULL)")
    con.executemany("INSERT INTO sessions VALUES(?,?,?)",
                    [(f"s{i}", 1760000000.0 + i, json.dumps({"id": f"s{i}", "text": f"合成正文 {i}"}, ensure_ascii=False))
                     for i in range(rows)])
    con.executemany("INSERT INTO calls VALUES(?,?,?,?)",
                    [(f"c{i}", f"s{i}", 1760000000.0 + i, json.dumps({"id": f"c{i}", "model": "fixture"}))
                     for i in range(rows)])
    con.commit()
    con.close()


def inspect(path: Path) -> dict:
    """Read-only probe: quick_check plus a real row read, both reported separately."""
    result = {"quick_check": None, "read_error": None, "rows": None}
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            result["quick_check"] = str(con.execute("PRAGMA quick_check(1)").fetchone()[0])
            try:
                result["rows"] = con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            except sqlite3.DatabaseError as exc:
                result["read_error"] = f"{type(exc).__name__}: {exc}"
        finally:
            con.close()
    except sqlite3.DatabaseError as exc:
        result["quick_check"] = f"{type(exc).__name__}: {exc}"
    result["files"] = {suffix: (Path(str(path) + suffix).stat().st_size
                                 if Path(str(path) + suffix).exists() else 0)
                       for suffix in ("", "-wal", "-shm")}
    return result


def scenario_two_writers(work: Path) -> dict:
    """Two connections write the same WAL database, as core + voicedict.py --file do."""
    path = work / "two-writers.sqlite3"
    make_db(path)
    first = sqlite3.connect(path, check_same_thread=False)
    second = sqlite3.connect(path, check_same_thread=False)
    first.execute("PRAGMA journal_mode=WAL")
    second.execute("PRAGMA journal_mode=WAL")
    first.execute("PRAGMA secure_delete=ON")
    second.execute("PRAGMA secure_delete=ON")
    first.execute("INSERT INTO sessions VALUES('a',1,'{}')")
    first.commit()
    second.execute("DELETE FROM sessions WHERE created<1")
    second.commit()
    first.execute("INSERT INTO sessions VALUES('b',2,'{}')")
    first.commit()
    second.close()
    first.close()
    outcome = inspect(path)
    outcome.update({"name": "two_writers", "steps": "两连接各自 PRAGMA journal_mode=WAL + secure_delete=ON，交错 INSERT/DELETE"})
    return outcome


def scenario_checkpoint_with_reader(work: Path) -> dict:
    """TRUNCATE checkpoint while another connection holds an open read transaction."""
    path = work / "checkpoint-reader.sqlite3"
    make_db(path)
    writer = sqlite3.connect(path, check_same_thread=False)
    reader = sqlite3.connect(path, check_same_thread=False)
    writer.execute("PRAGMA journal_mode=WAL")
    reader.execute("BEGIN")
    reader.execute("SELECT COUNT(*) FROM sessions").fetchone()
    writer.execute("INSERT INTO sessions VALUES('x',3,'{}')")
    writer.commit()
    try:
        writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        checkpoint = "ok"
    except sqlite3.DatabaseError as exc:
        checkpoint = f"{type(exc).__name__}: {exc}"
    reader.execute("COMMIT")
    reader.close()
    writer.close()
    outcome = inspect(path)
    outcome.update({"name": "checkpoint_with_reader", "steps": "读者 BEGIN 保持事务 → 写者 wal_checkpoint(TRUNCATE)",
                    "checkpoint": checkpoint})
    return outcome


def scenario_vacuum_with_open_connection(work: Path) -> dict:
    """VACUUM while a second connection is open (the desktop 'clear history' path)."""
    path = work / "vacuum-open.sqlite3"
    make_db(path)
    owner = sqlite3.connect(path, check_same_thread=False)
    owner.execute("PRAGMA journal_mode=WAL")
    owner.execute("PRAGMA secure_delete=ON")
    other = sqlite3.connect(path, check_same_thread=False)
    other.execute("SELECT COUNT(*) FROM sessions").fetchone()
    owner.execute("DELETE FROM sessions")
    owner.commit()
    try:
        owner.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        owner.execute("VACUUM")
        vacuum = "ok"
    except sqlite3.DatabaseError as exc:
        vacuum = f"{type(exc).__name__}: {exc}"
    try:
        other.execute("SELECT COUNT(*) FROM sessions").fetchone()
        other_read = "ok"
    except sqlite3.DatabaseError as exc:
        other_read = f"{type(exc).__name__}: {exc}"
    other.close()
    owner.close()
    outcome = inspect(path)
    outcome.update({"name": "vacuum_with_open_connection", "steps": "第二连接保持打开 → 清空并 checkpoint(TRUNCATE)+VACUUM",
                    "vacuum": vacuum, "other_connection_read": other_read})
    return outcome


def scenario_file_copy_while_writing(work: Path) -> dict:
    """Naive file-level preservation of a live WAL database (the old 'backup')."""
    path = work / "file-copy.sqlite3"
    make_db(path)
    writer = sqlite3.connect(path, check_same_thread=False)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("INSERT INTO sessions VALUES('late',4,'{}')")
    writer.commit()
    copy = work / "file-copy-copy.sqlite3"
    shutil.copy2(path, copy)
    writer.close()
    outcome = inspect(copy)
    outcome.update({"name": "file_copy_while_writing",
                    "steps": "写者仍有未 checkpoint 的 WAL 时 shutil.copy2 主文件",
                    "note": "主文件不含 WAL 中的最新提交，副本缺少 -wal，读取结果与原库不同"})
    return outcome


def scenario_product_history_sequence(work: Path) -> dict:
    """Replay the product's own sequence: History() opens and purges, then clear-all."""
    from vdict.storage import History

    root = work / "product"
    root.mkdir(parents=True, exist_ok=True)
    path = root / "history.sqlite3"
    make_db(path)
    first = History(root, enabled=True, days=30)
    first.put({"id": "x", "created": time.time(), "state": "delivered", "text": "核心写入"})
    second = History(root, enabled=True, days=30)      # 第二个进程再开一次连接并 purge
    second.put({"id": "y", "created": time.time(), "state": "delivered", "text": "探针写入"})
    first.delete()                                     # 清空历史：DELETE + checkpoint(TRUNCATE) + VACUUM
    error = None
    try:
        second.list()
    except sqlite3.DatabaseError as exc:
        error = f"{type(exc).__name__}: {exc}"
    second.close()
    first.close()
    outcome = inspect(path)
    outcome.update({"name": "product_history_sequence",
                    "steps": "History()×2（各自 purge）+ delete() 全清 + checkpoint/VACUUM",
                    "second_connection_error": error})
    return outcome


def scenario_stale_main_file_with_live_wal(work: Path) -> dict:
    """Restore a stale main file while a newer -wal is still beside it."""
    path = work / "stale-main.sqlite3"
    make_db(path)
    writer = sqlite3.connect(path, check_same_thread=False)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("INSERT INTO sessions VALUES('late',4,'{}')")
    writer.commit()
    stale = work / "stale-copy.sqlite3"
    shutil.copy2(path, stale)                    # 只复制主文件，WAL 里的最新提交没跟过来
    shutil.copy2(stale, path)                    # 把陈旧主文件覆盖回原位，旁边的 -wal 仍是新的
    writer.close()
    outcome = inspect(path)
    outcome.update({"name": "stale_main_file_with_live_wal",
                    "steps": "复制主文件（不含 WAL）→ 再覆盖回原位，-wal 保持新版本",
                    "note": "模拟“用文件级备份回滚、主库与 WAL 不配套”"})
    return outcome


def scenario_partial_file_overwrite(work: Path) -> dict:
    """A copy that was interrupted leaves a truncated main file behind."""
    path = work / "partial.sqlite3"
    make_db(path)
    writer = sqlite3.connect(path, check_same_thread=False)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("INSERT INTO sessions VALUES('late',4,'{}')")
    writer.commit()
    writer.close()
    raw = path.read_bytes()
    path.write_bytes(raw[: len(raw) // 2])        # 复制被中断：主文件只剩一半
    outcome = inspect(path)
    outcome.update({"name": "partial_file_overwrite",
                    "steps": "把主文件截断到一半（模拟复制中断/同步冲突）",
                    "note": "截断的主文件会直接触发 malformed 类错误"})
    return outcome


def scenario_replace_under_open_connection(work: Path) -> dict:
    """The main file is overwritten while another connection still has it open."""
    path = work / "replace-open.sqlite3"
    make_db(path)
    holder = sqlite3.connect(path, check_same_thread=False)
    holder.execute("SELECT COUNT(*) FROM sessions").fetchone()
    replacement = work / "replacement.sqlite3"
    make_db(replacement, rows=10)
    shutil.copy2(replacement, path)               # 覆盖被打开的库
    error = None
    try:
        holder.execute("INSERT INTO sessions VALUES('z',9,'{}')")
        holder.commit()
        holder.execute("SELECT COUNT(*) FROM sessions").fetchone()
    except sqlite3.DatabaseError as exc:
        error = f"{type(exc).__name__}: {exc}"
    holder.close()
    outcome = inspect(path)
    outcome.update({"name": "replace_under_open_connection",
                    "steps": "连接保持打开时用另一份库覆盖同一路径",
                    "open_connection_error": error})
    return outcome


def scenario_page_level_overwrite(work: Path) -> dict:
    """One btree page overwritten with garbage, file length unchanged.

    This is the signature the 2026-10-20 audit saw: quick_check returns
    "Tree N page M: btreeInitPage() returns error code 11" and reads report
    "database disk image is malformed".
    """
    path = work / "page-clobber.sqlite3"
    make_db(path, rows=2000, journal="delete")
    con = sqlite3.connect(path)
    page_size = con.execute("PRAGMA page_size").fetchone()[0]
    page_count = con.execute("PRAGMA page_count").fetchone()[0]
    con.close()
    raw = bytearray(path.read_bytes())
    attempts = []
    for target_page in (3, 4, 5, 2):
        if target_page > page_count:
            continue
        candidate = work / f"page-clobber-{target_page}.sqlite3"
        candidate.write_bytes(bytes(raw))
        clobbered = bytearray(candidate.read_bytes())
        offset = (target_page - 1) * page_size
        clobbered[offset: offset + page_size] = b"\xa5" * page_size
        candidate.write_bytes(bytes(clobbered))
        probe = inspect(candidate)
        attempts.append({"page": target_page, "quick_check": probe["quick_check"],
                         "read_error": probe["read_error"], "rows": probe["rows"]})
        if probe["quick_check"] != "ok" or probe["read_error"]:
            break
    outcome = inspect(path)
    outcome.update({"name": "page_level_overwrite",
                    "steps": f"依次把第 N 页（{page_size} 字节）整页覆盖为垃圾字节，文件长度不变（共 {page_count} 页）",
                    "attempts": attempts,
                    "note": "对应审查报告里的 Tree 4 page 8 / btreeInitPage 错误码 11"})
    return outcome


SCENARIOS = (scenario_two_writers, scenario_checkpoint_with_reader, scenario_vacuum_with_open_connection,
             scenario_file_copy_while_writing, scenario_product_history_sequence,
             scenario_stale_main_file_with_live_wal, scenario_partial_file_overwrite,
             scenario_replace_under_open_connection, scenario_page_level_overwrite)


def main() -> int:
    RUN.mkdir(parents=True, exist_ok=False)
    results = []
    with tempfile.TemporaryDirectory(prefix="speakmore-db-lab-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        for scenario in SCENARIOS:
            folder = work / scenario.__name__
            folder.mkdir()
            try:
                outcome = scenario(folder)
            except Exception as exc:  # noqa: BLE001
                outcome = {"name": scenario.__name__, "steps": "", "error": f"{type(exc).__name__}: {exc}"}
            broken = bool(outcome.get("read_error")) or (
                isinstance(outcome.get("quick_check"), str) and outcome["quick_check"].lower() != "ok")
            attempts = outcome.get("attempts") or []
            if not broken:
                broken = any(item["quick_check"] != "ok" or item["read_error"] for item in attempts)
            signature = "none"
            texts = [str(outcome.get("quick_check")), str(outcome.get("read_error"))]
            texts += [f"{item['quick_check']} {item['read_error']}" for item in attempts]
            joined = " ".join(texts)
            if "btreeInitPage" in joined:
                signature = "btreeInitPage error code 11（与审查报告同签名）"
            elif "malformed" in joined:
                signature = "database disk image is malformed（与审查报告同签名）"
            outcome["verdict"] = "reproduced_corruption" if broken else "not_reproduced"
            outcome["signature"] = signature
            results.append(outcome)
            keep = RUN / f"{scenario.__name__}.sqlite3"
            source = next(folder.glob("*.sqlite3"), None)
            if source is not None:
                shutil.copy2(source, keep)
                outcome["kept_copy"] = str(keep.relative_to(ROOT))
    report = {
        "run_id": RUN.name,
        "at": datetime.now(timezone.utc).isoformat(),
        "scope": "临时目录内的离线实验；未读取或修改真实会话库",
        "scenarios": results,
        "conclusion": "见 scenarios[].verdict：只有被复制出来的场景会被判为 reproduced_corruption",
    }
    (RUN / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"run_dir": str(RUN),
                      "reproduced": [r["name"] for r in results if r["verdict"] == "reproduced_corruption"],
                      "clean": [r["name"] for r in results if r["verdict"] != "reproduced_corruption"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
