"""Explicit history mutations shared by the desktop, control pipe and offline CLI."""
from __future__ import annotations

import asyncio
import copy
import time
from types import SimpleNamespace

from .gating import evaluate
from .providers import Providers


class HistoryMutationError(RuntimeError):
    def __init__(self, message, result=None):
        super().__init__(message)
        self.result = result or {}


def validate_mutation(action, args):
    if not isinstance(args, dict) or args.get("confirmed") is not True:
        raise ValueError("历史变更需要明确确认（CLI 使用 --yes）")
    sid = args.get("session_id")
    if sid is not None and (not isinstance(sid, str) or not sid.strip()):
        raise ValueError("session_id 必须为非空字符串")
    if action == "history.delete":
        if not isinstance(args.get("all", False), bool) or bool(sid) == bool(args.get("all", False)):
            raise ValueError("delete 需要 --session-id 或 --all 之一")
    elif action == "history.organize":
        if not sid or args.get("all", False): raise ValueError("organize 需要单条 session_id")
    else:
        raise ValueError("不支持的历史变更")
    return sid


def mutate(history, cfg, keys, action, args, *, active=lambda: None, emit=lambda event: None):
    sid = validate_mutation(action, args)
    cfg = copy.deepcopy(cfg)
    with history.lock:
        current = active()
        if current is not None and (sid is None or sid == current.id):
            raise ValueError("不能变更活动会话或在听写期间清空历史")
        if history.db is None or history.integrity() != "ok":
            raise RuntimeError("会话库不可用；先 history check / diagnose / backup")
        if action == "history.delete":
            if sid is not None:
                row = history.db.execute("SELECT 1 FROM sessions WHERE id=?", (sid,)).fetchone()
                if row is None: raise ValueError("会话不存在或已被删除")
            backup = history.backup_for_delete(sid)
            try:
                result = {"scope": sid or "all", "backup": backup, "deleted": True, **history.delete_checked(sid)}
            except Exception as exc:
                raise HistoryMutationError(str(exc), {"backup": backup, "db_committed": False}) from exc
            emit({"type": "history-changed", "action": "delete"})
            if result["audio_failures"]:
                raise HistoryMutationError("数据库已删除，但部分录音未能删除；详见回执和备份", result)
            return result
        if not cfg["history_enabled"]: raise ValueError("history_enabled 已关闭，不能整理历史")
        item, revision = history.snapshot(sid)
    if not item.get("raw"): raise ValueError("没有可整理的逐字稿")
    if not keys.available(): raise ValueError("没有可用的凭证，无法调用云端整理")

    # Dedicated clients belong to this operation's event loop, not the live ASR loop.
    providers = Providers(keys, lambda attempt: history.call(attempt, strict=True))
    session = SimpleNamespace(id=sid, cfg=cfg, audio=SimpleNamespace(size=0), attempts=[])

    async def revise():
        try:
            return await asyncio.wait_for(providers.organize(session, item["raw"]), cfg["polish_timeout"])
        finally:
            await providers.close_http()

    try:
        revised = asyncio.run(revise())
        if evaluate(item["raw"], revised, cfg["protected_terms"], cfg["numeric_guard"])["decision"] == "block":
            raise ValueError("整理结果未通过保护规则，未写回；已发生的调用用量保留")
        item.update(text=revised, reorganized_at=time.time())
        history.update_existing(item, revision)
    finally:
        # A failed/blocked request may still have recorded usage.
        emit({"type": "history-changed", "action": "organize"})
    return {"session_id": sid, "text": revised, "delivered": False, "persisted": True,
            "note": "属正常产品调用，不走 bench 预算；历史与运行缓存已同步。"}
