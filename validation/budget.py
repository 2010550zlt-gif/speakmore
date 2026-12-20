"""请求前预算预留：append-only 台账 + 跨进程锁 + 带来源与日期的价目表。

价目来自 validation/pricing.json（冻结的官方价目页快照）。没有已验证单价的模型
一律拒绝调用，不做“零成本”假设。台账只追加，不退款：失败的请求同样计费。
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from vdict.costs import reservation
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 冻结运行的代码在快照目录里，但账本、锁与历史台账必须指向工作区：
# 否则每个快照各算各的限额，护栏失效，sm budget 也看不到真实花费。
WORKSPACE = Path(os.environ.get("SPEAKMORE_WORKSPACE") or ROOT)
LEDGER = WORKSPACE / "validation" / "budget.jsonl"
LOCK = WORKSPACE / "validation" / "budget.lock"
PRICING = ROOT / "validation" / "pricing.json"
RUNS = WORKSPACE / "validation" / "runs"


def ledgers() -> list[Path]:
    """Every ledger holding reservations: the default one plus the per-run ledgers.

    The acceptance tools used their own per-run ledger, so a limit that only looked
    at the default file would let the real spend run past the advertised ceiling.
    Snapshot-local ledgers are included too: they are where a frozen run used to
    write before the ledger was anchored to the workspace.
    """
    found = [LEDGER]
    if RUNS.is_dir():
        found += sorted(RUNS.glob("*/budget.jsonl"))
        found += sorted(RUNS.glob("*/snapshots/*/validation/budget.jsonl"))
    return found


class BudgetError(RuntimeError):
    """Raised when a request is refused: unknown price or exhausted budget."""


@contextmanager
def process_lock(path: Path):
    """Cross-process lock so parallel runs cannot overspend the same budget."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    try:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        if os.name == "nt":
            import msvcrt

            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(.1)
        yield
    finally:
        if os.name == "nt":
            try:
                handle.seek(0)
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        handle.close()


def load_pricing(path: Path | None = None) -> dict:
    return json.loads(Path(path or PRICING).read_text(encoding="utf-8"))


class Budget:
    def __init__(self, ledger: Path | None = None, pricing: dict | None = None):
        self.path = Path(ledger or LEDGER)
        self.read_paths = [self.path] if ledger else ledgers()
        self.pricing = pricing or load_pricing()
        self.lock = threading.Lock()

    # ---------------------------------------------------------------- pricing
    def price_for(self, model: str) -> dict:
        entry = (self.pricing.get("models") or {}).get(model)
        if not entry:
            raise BudgetError(f"没有已验证单价的模型：{model}；先在 validation/pricing.json 补价目")
        return entry

    def estimate(self, model: str, seconds: float = 0.0) -> float:
        entry = self.price_for(model)
        return reservation(entry, seconds)

    # ---------------------------------------------------------------- ledger
    def entries(self) -> list[dict]:
        """Every reservation, de-duplicated.

        A run directory may be a copy of another one, so the same reservation can
        appear in two ledgers; charging it twice would understate the remaining
        budget.
        """
        rows = []
        seen = set()
        for path in self.read_paths:
            if not path.exists():
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                identity = (row.get("at"), row.get("session_id") or row.get("label"),
                            row.get("kind"), row.get("model"), row.get("reserved_cny"))
                if identity in seen:
                    continue
                seen.add(identity)
                row["ledger"] = path.parent.name if path.parent.parent == RUNS else "budget.jsonl"
                rows.append(row)
        return rows

    def spent(self) -> dict:
        rows = self.entries()
        by_kind: dict[str, float] = {}
        by_model: dict[str, float] = {}
        by_ledger: dict[str, float] = {}
        for row in rows:
            amount = row.get("reserved_cny")
            if not isinstance(amount, (int, float)):
                continue
            by_kind[row.get("kind", "unknown")] = round(by_kind.get(row.get("kind", "unknown"), 0) + amount, 6)
            by_model[row.get("model", "unknown")] = round(by_model.get(row.get("model", "unknown"), 0) + amount, 6)
            by_ledger[row.get("ledger", "unknown")] = round(by_ledger.get(row.get("ledger", "unknown"), 0) + amount, 6)
        total = round(sum(by_kind.values()), 6)
        limits = self.pricing.get("limits_cny") or {}
        remaining = {kind: round(float(limit) - by_kind.get(kind, 0.0), 6) for kind, limit in limits.items() if kind != "total"}
        return {"entries": len(rows), "total_cny": total, "by_kind_cny": by_kind, "by_model_cny": by_model,
                "by_ledger_cny": by_ledger,
                "limits_cny": limits, "remaining_cny": remaining,
                "source": self.pricing.get("source"), "price_date": self.pricing.get("price_date")}

    def reserve(self, model: str, seconds: float = 0.0, kind: str | None = None, label: str = "") -> float:
        """Reserve budget for one request; refuses unknown prices and exhausted limits."""
        entry = self.price_for(model)
        category = kind or entry.get("kind", "asr")
        amount = self.estimate(model, seconds)
        limits = self.pricing.get("limits_cny") or {}
        with self.lock, process_lock(LOCK):
            rows = self.entries()
            total = sum(x.get("reserved_cny", 0) for x in rows if isinstance(x.get("reserved_cny"), (int, float)))
            by_kind: dict[str, float] = {}
            for row in rows:
                value = row.get("reserved_cny")
                if isinstance(value, (int, float)):
                    by_kind[row.get("kind", "unknown")] = by_kind.get(row.get("kind", "unknown"), 0) + value
            if limits.get("total") is not None and total + amount > float(limits["total"]):
                raise BudgetError(f"预算上限已用尽：本次需要 {amount} 元，总额上限 {limits['total']} 元")
            kind_limit = limits.get(category)
            if kind_limit is not None and by_kind.get(category, 0.0) + amount > float(kind_limit):
                raise BudgetError(f"{category} 类别预算上限已用尽：本次需要 {amount} 元，上限 {kind_limit} 元")
            record = {"at": time.time(), "kind": category, "model": model,
                      "reserved_cny": amount, "label": label,
                      "seconds": round(float(seconds), 2) if seconds else None,
                      "source": entry.get("source", self.pricing.get("source")),
                      "price_date": entry.get("price_date", self.pricing.get("price_date")),
                      "price_note": entry.get("note")}
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            return amount
