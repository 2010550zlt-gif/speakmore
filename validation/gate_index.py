"""Index gate reports by run time and compare their frozen manifest with the workspace."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

LAYERS = ("logic", "synthetic", "device", "human")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def started_at(report: dict, path: Path) -> float:
    raw = report.get("started_utc")
    if raw:
        try:
            return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    return path.stat().st_mtime


def source_match(report: dict, root: Path) -> tuple[bool | None, list[str]]:
    manifest = report.get("manifest") or []
    checked = 0
    mismatch: list[str] = []
    for item in manifest:
        relative, wanted = item.get("path"), item.get("sha256")
        if not relative or not wanted:
            continue
        path = Path(root) / relative
        checked += 1
        if not path.is_file():
            mismatch.append(relative)
        elif sha256(path) != wanted:
            mismatch.append(relative)
    if not checked:
        return None, []
    return not mismatch, mismatch


def _read_report(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("报告必须是 JSON 对象")
    if data.get("layer") not in LAYERS:
        return data
    functional = data.get("functional", {})
    if not isinstance(functional, dict):
        raise ValueError("functional 必须是 JSON 对象")
    if "exit_code" in data and "exit_code" in functional and (
            type(functional["exit_code"]) is not int or data["exit_code"] != functional["exit_code"]):
        raise ValueError("报告退出码与功能验收退出码不一致")
    manifest = data.get("manifest", [])
    if not isinstance(manifest, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("path"), str)
            or not item["path"] or not item.get("sha256") for item in manifest):
        raise ValueError("源码清单格式不完整")
    return data


def history(runs_dir: Path, root: Path, limit: int = 10) -> dict:
    """Recent runs per layer, newest first, with the source fingerprint verdict."""
    rows: dict[str, list[dict]] = {}
    for path in sorted(Path(runs_dir).glob("*/report.json")):
        try:
            data = _read_report(path)
        except Exception:
            continue
        layer = data.get("layer")
        if layer not in LAYERS:
            continue
        matched, mismatch = source_match(data, root)
        rows.setdefault(layer, []).append({
            "run_id": data.get("run_id") or path.parent.name,
            "status": (data.get("functional") or {}).get("status") or data.get("status") or "UNKNOWN",
            "started_at": data.get("started_utc"),
            "updated": datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
            "judgement_mode": data.get("judgement_mode"),
            "source_match": matched,
            "source_mismatch": mismatch[:10],
            "path": str(path),
            "_order": started_at(data, path),
        })
    for layer, items in rows.items():
        items.sort(key=lambda item: item["_order"], reverse=True)
        for item in items:
            item.pop("_order", None)
        rows[layer] = items[:limit]
    return rows


def scan(runs_dir: Path, root: Path) -> tuple[dict, list[dict]]:
    """Return the latest parsed report per layer and the reports that could not be parsed."""
    latest: dict[str, dict] = {}
    invalid: list[dict] = []
    for path in sorted(Path(runs_dir).glob("*/report.json")):
        try:
            data = _read_report(path)
        except Exception as exc:
            invalid.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
            continue
        layer = data.get("layer")
        if layer is None:
            # Not a gate report (for example a database lab or audit run): skip it silently.
            continue
        if layer not in LAYERS:
            invalid.append({"path": str(path), "error": f"未知层：{layer}"})
            continue
        matched, mismatch = source_match(data, root)
        entry = {
            "layer": layer,
            "run_id": data.get("run_id") or path.parent.name,
            "status": (data.get("functional") or {}).get("status") or data.get("status") or "UNKNOWN",
            "exit_code": data.get("exit_code", (data.get("functional") or {}).get("exit_code")),
            "scenario_count": (data.get("functional") or {}).get("scenario_count"),
            "started_at": data.get("started_utc"),
            "updated": datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
            "path": str(path),
            "judgement_mode": data.get("judgement_mode"),
            "source_match": matched,
            "source_mismatch": mismatch[:20],
            "_order": (started_at(data, path), path.stat().st_mtime),
        }
        current = latest.get(layer)
        if current is None or entry["_order"] > current["_order"]:
            latest[layer] = entry
    for entry in latest.values():
        entry.pop("_order", None)
    return latest, invalid
