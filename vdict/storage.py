from __future__ import annotations

import base64
import ctypes
import json
import os
import sqlite3
import threading
import time
import shutil
import uuid
from pathlib import Path


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(data: bytes, decrypt: bool = False) -> bytes:
    if os.name != "nt": raise RuntimeError("凭证存储需要 Windows DPAPI")
    raw = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(raw, ctypes.POINTER(ctypes.c_ubyte)))
    dest = Blob()
    fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(Blob)]
    fn.restype = ctypes.c_int
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)):
        raise OSError("Windows 无法读取当前用户凭证")
    try: return ctypes.string_at(dest.data, dest.size)
    finally:
        ctypes.windll.kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        ctypes.windll.kernel32.LocalFree(dest.data)


def user_env(name: str):
    """Read a persisted user/machine env var even if Explorer's snapshot is stale."""
    if os.name != "nt": return None
    try:
        import winreg
        for hive, path in ((winreg.HKEY_CURRENT_USER, "Environment"),
                           (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
            try:
                with winreg.OpenKey(hive, path) as key:
                    value, _ = winreg.QueryValueEx(key, name)
                    if isinstance(value, str) and value.strip(): return value.strip()
            except OSError:
                continue
    except Exception:
        return None
    return None


class KeyStore:
    ENV_KEYS = ("DASHSCOPE_API_KEY", "BAILIAN_API_KEY")
    def __init__(self, root: Path): self.path = root / "credential.bin"
    def _env(self):
        for name in self.ENV_KEYS:
            value = os.environ.get(name) or user_env(name)
            if value and value.strip(): return name, value.strip()
        return None, None
    def source(self):
        if self.path.exists(): return "store"
        name, _ = self._env()
        return f"env:{name}" if name else None
    def get(self) -> str:
        if self.path.exists(): return dpapi(self.path.read_bytes(), True).decode("utf-8")
        name, value = self._env()
        if value: return value
        raise RuntimeError("请先在设置中添加百炼 API Key，或设置 DASHSCOPE_API_KEY 环境变量")
    def set(self, key: str):
        if not isinstance(key, str) or not key.strip() or len(key) > 4096: raise ValueError("API Key 不能为空")
        encrypted = dpapi(key.strip().encode())
        temp = self.path.with_suffix(".tmp"); temp.write_bytes(encrypted); temp.replace(self.path)
    def forget(self): self.path.unlink(missing_ok=True)
    def available(self): return self.path.exists() or self._env()[0] is not None
    __call__ = get
    def import_legacy(self):
        path = Path.home() / ".bailian/config.json"
        self.set(json.loads(path.read_text(encoding="utf-8"))["api_key"])


class History:
    def __init__(self, root: Path, enabled=True, days=30, retain_failed_audio=False, audio_days=7, *, purge_on_open=True):
        self.root, self.enabled, self.days = root, enabled, days
        self.retain_failed_audio, self.audio_days = retain_failed_audio, audio_days
        self.lock = threading.RLock(); self.memory = {}; self.deleted = set()
        self.db = None; self.corrupt = False; self.error = None
        try:
            self.db = sqlite3.connect(root / "history.sqlite3", check_same_thread=False)
            # Check before any write: a damaged file must not be written into again.
            check = self.integrity()
            if check != "ok":
                self.corrupt = True; self.error = f"integrity check: {check}"; self._close_db(); return
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA secure_delete=ON")
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, created REAL NOT NULL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY, session_id TEXT, created REAL NOT NULL, data TEXT NOT NULL);
                PRAGMA user_version=1;
            """)
        except sqlite3.DatabaseError as exc:
            self.corrupt = True; self.error = f"{type(exc).__name__}: {exc}"; self._close_db(); return
        if purge_on_open:
            self.purge()
            self.purge_audio()

    def _close_db(self):
        if self.db is not None:
            try: self.db.close()
            except sqlite3.Error: pass
        self.db = None

    def integrity(self) -> str:
        if self.db is None: return "unavailable"
        try:
            row = self.db.execute("PRAGMA quick_check(1)").fetchone()
        except sqlite3.DatabaseError as exc:
            return f"{type(exc).__name__}: {exc}"
        return str(row[0]) if row else "unknown"

    def _fail(self, exc: Exception):
        self.corrupt = True; self.error = f"{type(exc).__name__}: {exc}"; self._close_db()
        if self.enabled:
            for item in self.memory.values(): self._pending('sessions',item)

    def _pending(self, table, item):
        """A failed database must not silently turn saved history into RAM only."""
        import hashlib
        try:
            folder=self.root/'history-pending';folder.mkdir(exist_ok=True)
            name=table+'-'+hashlib.sha256(str(item['id']).encode()).hexdigest()+'.json'
            path=folder/name;temp=path.with_suffix('.'+uuid.uuid4().hex+'.tmp')
            temp.write_text(json.dumps({'table':table,'data':item},ensure_ascii=False),encoding='utf-8')
            temp.replace(path)
        except OSError as exc:
            self.error=f'{self.error}; emergency save failed: {exc}'

    def status(self):
        with self.lock:
            return {'state':'corrupt' if self.corrupt else 'ok' if self.db is not None else 'unavailable',
                    'path':str(self.root/'history.sqlite3'),'enabled':self.enabled,'error':self.error,
                    'memory_sessions':len(self.memory),'pending_path':str(self.root/'history-pending')}

    def save_recovery_audio(self, sid: str, pcm: bytes):
        if not self.retain_failed_audio or not pcm: return False
        import wave
        folder=self.root/'recovery-audio'; folder.mkdir(parents=True,exist_ok=True)
        path=folder/(sid+'.wav')
        with wave.open(str(path),'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000); wav.writeframes(pcm)
        return True

    def recovery_audio(self, sid: str):
        path=self.recovery_audio_path(sid)
        try: return path.read_bytes() if path else None
        except OSError: return None

    def recovery_audio_path(self, sid: str):
        import re
        if not re.fullmatch(r"[0-9a-f]{32}",sid): return None
        return self.root/'recovery-audio'/(sid+'.wav')

    def purge_audio(self):
        folder=self.root/'recovery-audio'
        if not folder.exists(): return
        cutoff=time.time()-self.audio_days*86400
        for path in folder.glob('*.wav'):
            try:
                if path.stat().st_mtime < cutoff: path.unlink()
            except OSError: pass

    def put(self, item: dict):
        item = dict(item); item.setdefault("created", time.time())
        with self.lock:
            if item["id"] in self.deleted: return
            self.memory[item["id"]] = item
            if not self.enabled: return
            if self.db is None:
                self._pending('sessions',item); return
            try:
                self.db.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?)", (item["id"], item["created"], json.dumps(item, ensure_ascii=False)))
                self.db.commit()
            except sqlite3.DatabaseError as exc:
                self._fail(exc)

    def get(self, sid: str):
        with self.lock:
            if sid in self.memory: return dict(self.memory[sid])
            if not self.enabled or self.db is None: return None
            try:
                row = self.db.execute("SELECT data FROM sessions WHERE id=?", (sid,)).fetchone()
            except sqlite3.DatabaseError as exc:
                self._fail(exc); return None
            return json.loads(row[0]) if row else None

    def list(self, query="", limit=100):
        with self.lock:
            rows = {i: dict(x) for i, x in self.memory.items()}
            if self.enabled and self.db is not None:
                try:
                    for row in self.db.execute("SELECT data FROM sessions ORDER BY created DESC"):
                        x = json.loads(row[0]); rows.setdefault(x["id"], x)
                except sqlite3.DatabaseError as exc:
                    self._fail(exc)
            return [x for x in sorted(rows.values(), key=lambda x: x["created"], reverse=True)
                    if query.lower() in ((x.get("raw") or "") + (x.get("text") or "") + (x.get("error") or "")).lower()][:max(1, min(int(limit), 500))]

    def call(self, item: dict, *, strict=False):
        # No transcript, audio, credentials or full request/response enters the usage table.
        # Usage rows are kept even when transcript history is off.
        safe = {k: item.get(k) for k in ("id", "session_id", "model", "kind", "audio_seconds", "usage", "elapsed_ms", "release_to_done_ms", "status", "estimate_cny", "price_source", "price_date", "cost_basis",
                'operation', 'reason', 'prompt_version', 'prompt_sha256', 'first_token_ms', 'finish_reason',
                'response_model', 'http_status', 'request_id', 'response_id', 'input_sha256', 'output_sha256', 'response_sha256', 'chunk_count')}
        safe["created"] = time.time()
        with self.lock:
            if self.db is None:
                self._pending('calls',safe)
                if strict: raise RuntimeError("会话库不可写，用量未保存")
                return
            try:
                self.db.execute("INSERT OR REPLACE INTO calls VALUES(?,?,?,?)", (safe["id"], safe["session_id"], safe["created"], json.dumps(safe)))
                self.db.commit()
            except sqlite3.DatabaseError as exc:
                if strict:
                    self.db.rollback()
                    raise
                self._fail(exc)
                self._pending('calls',safe)

    def snapshot(self, sid):
        """Read an authoritative row and its revision for an explicit mutation."""
        with self.lock:
            if not self.enabled or self.db is None:
                raise RuntimeError("历史未启用或会话库不可写")
            row = self.db.execute("SELECT data FROM sessions WHERE id=?", (sid,)).fetchone()
            if row is None: raise ValueError("会话不存在或已被删除")
            return json.loads(row[0]), row[0]

    def update_existing(self, item, expected):
        """Commit before publishing cache; a stale edit can never insert a row."""
        with self.lock:
            if self.db is None: raise RuntimeError("会话库不可写")
            try:
                cursor = self.db.execute("UPDATE sessions SET data=? WHERE id=? AND data=?",
                                         (json.dumps(item, ensure_ascii=False), item["id"], expected))
                if cursor.rowcount != 1:
                    raise ValueError("会话已删除或被修改，整理结果未写回；请重新查询")
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
            self.memory[item["id"]] = dict(item)

    def backup_for_delete(self, sid):
        """Verified SQLite snapshot plus precisely the audio about to be removed."""
        with self.lock:
            if self.db is None or self.integrity() != "ok":
                raise RuntimeError("会话库不可用，拒绝备份和删除")
            folder = self.root / "backups" / ("history-delete-" + uuid.uuid4().hex)
            folder.mkdir(parents=True, exist_ok=False)
            dest = sqlite3.connect(folder / "history.sqlite3")
            try:
                self.db.backup(dest)
                if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("删除前备份校验失败")
            finally:
                dest.close()
            audio = self._delete_audio_paths(sid)
            for path in audio:
                target = folder / "recovery-audio" / path.name
                target.parent.mkdir(exist_ok=True)
                shutil.copy2(path, target)
                if target.read_bytes() != path.read_bytes():
                    raise RuntimeError("删除前录音备份校验失败")
            (folder / "manifest.json").write_text(json.dumps({
                "consistent_snapshot": True, "scope": sid or "all", "audio_files": len(audio),
                "created": time.time()}, ensure_ascii=False), encoding="utf-8")
            return str(folder)

    def _delete_audio_paths(self, sid):
        if sid is not None:
            path = self.recovery_audio_path(sid)
            return [path] if path and path.is_file() else []
        return sorted((self.root / "recovery-audio").glob("*.wav"))

    def delete_checked(self, sid=None):
        """Strict scoped deletion; the caller holds lock across backup and delete."""
        with self.lock:
            if self.db is None: raise RuntimeError("会话库不可写")
            audio = self._delete_audio_paths(sid)
            try:
                self.db.execute("BEGIN IMMEDIATE")
                ids = [r[0] for r in self.db.execute("SELECT id FROM sessions" if sid is None else
                                                    "SELECT id FROM sessions WHERE id=?", () if sid is None else (sid,))]
                if sid is not None and not ids: raise ValueError("会话不存在或已被删除")
                sessions = self.db.execute("DELETE FROM sessions" if sid is None else
                                           "DELETE FROM sessions WHERE id=?", () if sid is None else (sid,)).rowcount
                calls = self.db.execute("DELETE FROM calls" if sid is None else
                                        "DELETE FROM calls WHERE session_id=?", () if sid is None else (sid,)).rowcount
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
            self.deleted.update(ids)
            if sid is None: self.deleted.update(self.memory); self.memory.clear()
            else: self.memory.pop(sid, None)
            removed, failures = 0, []
            for path in audio:
                try:
                    path.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    failures.append(str(path))
            return {"deleted_sessions": sessions, "deleted_calls": calls,
                    "deleted_audio": removed, "audio_failures": failures, "db_committed": True}

    def usage(self):
        with self.lock:
            rows = []
            if self.db is not None:
                try:
                    rows = [json.loads(r[0]) for r in self.db.execute("SELECT data FROM calls ORDER BY created DESC")]
                except sqlite3.DatabaseError as exc:
                    self._fail(exc)
        estimates=[x["estimate_cny"] for x in rows if isinstance(x.get("estimate_cny"),(int,float))]
        return {"calls": len(rows), "unknown_usage": sum(x.get("usage") is None for x in rows),
                "estimated_cny": round(sum(estimates),6) if estimates else None,
                "unknown_costs": sum(not isinstance(x.get("estimate_cny"),(int,float)) for x in rows),
                "billing_note": "仅在有价格来源和日期时显示估算；未知用量或价格不计为零，估算不等于账单",
                "rows": rows[:500]}

    def delete(self, sid: str | None = None):
        with self.lock:
            if sid:
                self.memory.pop(sid, None)
                if self.db is not None:
                    try:
                        self.db.execute("DELETE FROM sessions WHERE id=?", (sid,))
                        self.db.execute("DELETE FROM calls WHERE session_id=?", (sid,))
                        self.db.commit()
                    except sqlite3.DatabaseError as exc:
                        self._fail(exc)
                path=self.recovery_audio_path(sid)
                if path: path.unlink(missing_ok=True)
            else:
                self.memory.clear()
                if self.db is not None:
                    try:
                        self.db.execute("DELETE FROM sessions"); self.db.execute("DELETE FROM calls")
                        self.db.commit()
                    except sqlite3.DatabaseError as exc:
                        self._fail(exc)
                folder=self.root/'recovery-audio'
                if folder.exists():
                    for path in folder.glob('*.wav'): path.unlink(missing_ok=True)
            if not sid and self.db is not None:
                # Reclaiming space is optional; a failure here must not break the deletion itself.
                try:
                    self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)"); self.db.execute("VACUUM")
                except sqlite3.DatabaseError as exc:
                    self.error = f"vacuum skipped: {type(exc).__name__}: {exc}"

    def purge(self):
        with self.lock:
            cutoff = time.time() - self.days * 86400
            self.memory = {k: v for k, v in self.memory.items() if v["created"] >= cutoff}
            if self.db is None: return
            try:
                self.db.execute("DELETE FROM sessions WHERE created<?", (cutoff,))
                self.db.execute("DELETE FROM calls WHERE created<?", (cutoff,)); self.db.commit()
            except sqlite3.DatabaseError as exc:
                self._fail(exc)

    def close(self):
        with self.lock:
            self.memory.clear()
            self._close_db()
