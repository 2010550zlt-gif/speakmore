from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

LOCAL_MODEL_DIRNAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
LOCAL_VAD_FILENAME = "silero_vad_v5.onnx"
LOCAL_REFINE_DIRNAME = "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25"


def data_root() -> Path:
    return Path(os.environ.get("VOICEDICT_DATA_DIR") or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Voicedict")


def _defaults() -> dict:
    root = data_root()
    models = root / "models"
    return {
        "schema_version": 4, "hotkey": {"ctrl": True, "alt": False, "shift": True, "vk": 86},
        "cancel_vk": 27, "trigger": "hold", "hotkey_hold_ms": 400, "mode": "quick", "engine": "stream",
        "stream_model": "qwen-audio-3.1-asr-flash-message", "sync_model": "qwen3-asr-flash",
        "local_model": "Qwen3-ASR-1.7B-Q8_0", "local_asr_url": "http://127.0.0.1:8080/v1/chat/completions",
        "local_api_key_file": str(root / "api_key.txt"), "local_finish_timeout": 120.,
        "local_cloud_fallback": True,
        "local_stream_model": "sensevoice-int8-zh-2024-07-17",
        "local_model_dir": str(models / LOCAL_MODEL_DIRNAME),
        "local_vad_model": str(models / LOCAL_VAD_FILENAME),
        "local_threads": 4, "local_itn": True, "local_interim_interval": .3,
        "local_refine": False,
        "local_refine_model_dir": str(models / LOCAL_REFINE_DIRNAME),
        "asr_context": "实例 创建 部署 配置 接口 仓库 分支 提交 命令行 进程 服务 Git CLI ASR Qoder Codex SpeakMore",
        "asr_hotwords": {}, "asr_vocabulary_id": None,
        "polish_model": "qwen-flash", "numeric_guard": "equivalent", "language": "zh", "vad_ms": 800,
        "disfluency_removal": True, "warm": True, "sample_rate": 16000,
        "input_device": None, "blocksize_ms": 40, "max_seconds": 120,
        "mic_warm": False, "mic_preroll_ms": 150, "mic_tail_ms": 200,
        "hud_hide_delay_ms": 150,
        "min_seconds": .35, "connect_timeout": 3., "ready_timeout": 3.,
        "finish_timeout": 8., "polish_timeout": 2., "retries": 1, "retry_max_seconds": 8.,
        "clipboard_restore_delay_ms": 150, "require_focus": True, "auto_focus_input": True,
        "history_enabled": True, "history_days": 30, "retain_failed_audio": False,
        "failed_audio_days": 7, "protected_terms": [], "autostart": False,
        "onboarding": {"key": False, "microphone": False, "hotkey": False, "received": False},
    }


DEFAULTS = _defaults()


def validate(values: dict) -> dict:
    defaults = _defaults()
    cfg = copy.deepcopy(defaults)
    unknown = set(values) - set(defaults) - {"commit", "polish", "polish_structured", "hud", "e2e_log", "recv_timeout"}
    if unknown:
        raise ValueError("不支持的设置：" + ", ".join(sorted(unknown)))
    cfg.update({k: v for k, v in values.items() if k in defaults})
    cfg["schema_version"] = defaults["schema_version"]
    cfg["hotkey"] = {**defaults["hotkey"], **values.get("hotkey", {})}
    cfg["onboarding"] = {**defaults["onboarding"], **values.get("onboarding", {})}
    if values.get("commit") == "live":
        raise ValueError("逐句上屏 live 已移除。请确认迁移为实时预览、松手一次投递（commit=release）。")
    if "mode" not in values and values.get("polish"):
        cfg["mode"] = "organize"
    if cfg["mode"] not in ("quick", "organize") or cfg["trigger"] not in ("hold", "toggle") or cfg["engine"] not in ("stream", "sync", "local", "local-http"):
        raise ValueError("mode / trigger / engine 无效")
    if cfg['numeric_guard'] not in ('equivalent', 'warn', 'strict'):
        raise ValueError('numeric_guard 须为 equivalent / warn / strict')
    for key, low, high in [("max_seconds", 1, 120), ("min_seconds", .05, 2), ("blocksize_ms", 10, 200),
                           ("connect_timeout", .01, 3), ("ready_timeout", .01, 3), ("finish_timeout", .01, 8),
                           ("local_finish_timeout", 1, 120), ("local_interim_interval", .3, 10),
                           ("polish_timeout", .01, 8), ("history_days", 1, 3650), ("failed_audio_days", 1, 30),
                           ("retry_max_seconds", 0, 120), ("hotkey_hold_ms", 200, 2000),
                           ("clipboard_restore_delay_ms", 50, 2000), ("vad_ms", 200, 6000),
                           ("mic_preroll_ms", 0, 500), ("mic_tail_ms", 0, 500), ("hud_hide_delay_ms", 0, 1000)]:
        if isinstance(cfg[key], bool) or not isinstance(cfg[key], (int, float)) or not low <= cfg[key] <= high:
            raise ValueError(f"{key} 必须在 {low}–{high} 之间")
    if type(cfg["sample_rate"]) is not int or cfg["sample_rate"] != 16000:
        raise ValueError("服务采样率固定为整数 16000")
    if type(cfg["retries"]) is not int or cfg["retries"] not in (0, 1):
        raise ValueError("retries 必须是整数 0 或 1")
    if isinstance(cfg["local_threads"], bool) or not isinstance(cfg["local_threads"], int) or not 1 <= cfg["local_threads"] <= 8:
        raise ValueError("local_threads 必须是 1–8 的整数")
    for key in ("history_enabled", "retain_failed_audio", "warm", "require_focus", "auto_focus_input", "disfluency_removal", "autostart", "local_cloud_fallback", "local_itn", "local_refine", "mic_warm"):
        if not isinstance(cfg[key], bool): raise ValueError(f"{key} 必须是布尔值")
    hk = cfg["hotkey"]
    if set(hk) != {"ctrl", "alt", "shift", "vk"} or type(hk["vk"]) is not int or not 1 <= hk["vk"] <= 254:
        raise ValueError("快捷键无效")
    if any(not isinstance(hk[k], bool) for k in ("ctrl", "alt", "shift")) or hk["vk"] in (16, 17, 18, 27):
        raise ValueError("快捷键须包含有效主键")
    if hk == {'ctrl': False, 'alt': False, 'shift': False, 'vk': 32} and cfg['trigger'] != 'hold':
        raise ValueError('单独空格仅支持长按说话（trigger=hold）')
    if not isinstance(cfg["protected_terms"], list) or any(not isinstance(s, str) or len(s) > 100 for s in cfg["protected_terms"]):
        raise ValueError("protected_terms 须为词语列表")
    if not isinstance(cfg["input_device"], (type(None), str, int, dict)):
        raise ValueError("input_device 无效")
    if isinstance(cfg["input_device"], dict) and set(cfg["input_device"]) != {"name", "hostapi"}:
        raise ValueError("设备须包含 name 和 hostapi")
    for k in ("stream_model", "sync_model", "local_model", "polish_model", "language"):
        if not isinstance(cfg[k], str) or not cfg[k] or len(cfg[k]) > 150: raise ValueError(f"{k} 无效")
    if not isinstance(cfg["local_asr_url"], str) or len(cfg["local_asr_url"]) > 300:
        raise ValueError("local_asr_url 无效")
    local_url = urlsplit(cfg["local_asr_url"])
    if (local_url.scheme != "http" or local_url.hostname not in ("127.0.0.1", "localhost", "::1")
            or local_url.username or local_url.password or local_url.query or local_url.fragment
            or local_url.path.rstrip("/") != "/v1/chat/completions"):
        raise ValueError("local_asr_url 必须是本机 HTTP /v1/chat/completions 端点")
    if (not isinstance(cfg["local_api_key_file"], str) or len(cfg["local_api_key_file"]) > 300
            or not Path(cfg["local_api_key_file"]).is_absolute()):
        raise ValueError("local_api_key_file 必须是绝对路径")
    for key in ("local_model_dir", "local_vad_model", "local_stream_model", "local_refine_model_dir"):
        if not isinstance(cfg[key], str) or not cfg[key] or len(cfg[key]) > 300:
            raise ValueError(f"{key} 无效")
    if not isinstance(cfg["asr_context"], str) or len(cfg["asr_context"]) > 400:
        raise ValueError("asr_context 须为不超过 400 字符的文本")
    hot = cfg["asr_hotwords"]
    if not isinstance(hot, dict) or len(hot) > 2000:
        raise ValueError("asr_hotwords 须为热词字典")
    for word, weight in hot.items():
        if not isinstance(word, str) or not word.strip() or len(word) > 15:
            raise ValueError("热词须为 1–15 字符的文本")
        if isinstance(weight, bool) or not isinstance(weight, int) or weight not in (1, 2, 3, 4, 5, 50):
            raise ValueError("热词权重须为 1–5 或 50")
    if not isinstance(cfg["asr_vocabulary_id"], (type(None), str)) or len(cfg["asr_vocabulary_id"] or "") > 64:
        raise ValueError("asr_vocabulary_id 须为不超过 64 字符的文本")
    return cfg


def startup_config(saved):
    """Apply the paired legacy preview defaults in memory only."""
    if (saved.get('blocksize_ms'), saved.get('local_interim_interval')) == (100, 1.2):
        return {**saved, 'blocksize_ms': DEFAULTS['blocksize_ms'],
                'local_interim_interval': DEFAULTS['local_interim_interval']}
    return saved


class Config:
    def __init__(self, root: Path, legacy: Path | None = None):
        self.root, self.path = root, root / "config.json"
        root.mkdir(parents=True, exist_ok=True)
        self.migration = None
        if not self.path.exists() and legacy and legacy.exists():
            raw = legacy.read_text(encoding="utf-8-sig")
            (root / "legacy-config.backup.json").write_text(raw, encoding="utf-8")
            stored = json.loads(raw)
            self.values = validate(stored)
            self.migration = "旧配置已备份并迁移；旧测试和正文日志未导入。"
            self.save(self.values)
        else:
            stored = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
            self.values = validate(stored)
        old_hotkey = {"ctrl": True, "alt": True, "shift": False, "vk": 86}
        if stored.get("schema_version", 0) in (0, 1, 2, 3) and self.values["hotkey"] == old_hotkey:
            self.values["hotkey"] = copy.deepcopy(DEFAULTS["hotkey"])
            self.values["schema_version"] = DEFAULTS["schema_version"]
            self.migration = "快捷键已从 Ctrl+Alt+V 迁移为 Ctrl+Shift+V（避免系统按键冲突）。"
            self.save(self.values)

    def save(self, changes: dict) -> dict:
        values = validate({**getattr(self, "values", {}), **changes})
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.path)
        self.values = values
        return copy.deepcopy(values)
