"""Build evaluation corpus v2: stratified TTS clips on top of the 20261019 set.

Categories (item tags): legacy / eng_terms / numbers / long / mixed / plain.
Voices rotate through three cosyvoice-v3-flash system voices so acoustic
diversity is not tied to a single timbre.

Run:  python -X utf8 validation/build_corpus_v2.py            # all new clips
      python -X utf8 validation/build_corpus_v2.py --limit 3  # smoke test
Requires the `bl` CLI on PATH with a working DashScope key.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys

from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
OLD_CORPUS = ROOT / "validation/20261019-corpus/corpus"
OUT_DIR = ROOT / "validation/20261101-corpus"
MODEL = "cosyvoice-v3-flash"
VOICES = ["longxiaochun_v3", "longanyang", "longanhuan"]

TEXTS = [
    # eng_terms (12)
    ("用 git 提交这次的验收报告，然后推送到远端分支。", "eng_terms"),
    ("在命令行里执行 CLI 工具，先检查一下安装状态。", "eng_terms"),
    ("这个接口的 JSON 返回值需要加一个时间戳字段。", "eng_terms"),
    ("Electron 主进程和渲染进程之间通过 WebSocket 通信。", "eng_terms"),
    ("用 Python 脚本把模型批量转换成 ONNX 格式。", "eng_terms"),
    ("SDK 升级之后，HUD 的回调接口有轻微变化。", "eng_terms"),
    ("把验收标准写进 HTML 报告里发给产品组。", "eng_terms"),
    ("在 Qoder 里新建一个会话来跑本地 ASR 回归。", "eng_terms"),
    ("Codex 生成的补丁要先过一遍单元测试再合并。", "eng_terms"),
    ("SQLite 数据库加上 WAL 模式之后，并发写入稳定多了。", "eng_terms"),
    ("这个 skill 的配置文件放在用户目录的隐藏文件夹里。", "eng_terms"),
    ("重构 providers 层之前，先把热词接口冻结。", "eng_terms"),
    # numbers (8) — spoken-form numerals in the reference, raw CER penalises ITN flips
    ("下午三点一刻的评审改到三点四十五，地点在十八层幺零五会议室。", "numbers"),
    ("这笔支出是一万两千八百六十元，分摊到十二个月。", "numbers"),
    ("版本号从二点十三点七升到三点零点二，接口不兼容。", "numbers"),
    ("录音长度超过九十五秒会自动截断并弹出提示。", "numbers"),
    ("预算控制在每月四百元以内，超出就直接拒绝请求。", "numbers"),
    ("延迟中位数是一百五十六毫秒，第九十五分位是二百五十二毫秒。", "numbers"),
    ("这周累计听写四千八百三十二次，识别失败二十七次。", "numbers"),
    ("校验清单上一共五十七项，缺一项都不允许发布。", "numbers"),
    # long (6) — target 12-20s
    ("开始录音之后如果检测到环境噪声超过阈值，程序会在界面上给出提示，并自动降低麦克风增益避免削波，录音结束后再把增益恢复到默认值。", "long"),
    ("这次版本发布之前需要完成三件事，回归测试全部通过，安装包在实机上验证投递链路，把已知问题的绕行方案写进文档并通知所有使用者。", "long"),
    ("本地模型加载一次要花接近两秒钟，所以常驻进程并提前预热是必须的，否则每次按下快捷键都要重新加载，用户会明显感觉到卡顿。", "long"),
    ("数据库文件损坏的时候，程序拒绝自动回退到默认路径，而是弹出诊断命令让使用者先把旧库备份出来，再恢复到新的库文件里继续记录。", "long"),
    ("按住快捷键开始听写，松开按键之后文本会写回到开始录音时聚焦的那个输入框，中途切换窗口会触发焦点检查并放弃投递，避免打错地方。", "long"),
    ("热词列表现在只在云端识别链路里生效，本地识别这一侧还没有接入任何词表，这是接下来要验证的重点，测评矩阵会单独跑一组对照。", "long"),
    # mixed (8) — arabic digits + english terms, stresses ITN both ways
    ("把验收结论导出成 JSON，再发一份 HTML 报告给产品组。", "mixed"),
    ("git 仓库里这条分支落后主干 14 个提交，先拉取再合并。", "mixed"),
    ("WebSocket 断开后第 5 秒重连，最多重试 3 次。", "mixed"),
    ("用 Python 写个脚本，把这批 wav 全部转成 16kHz 单声道。", "mixed"),
    ("Electron 打包体积超过 120MB，需要把模型文件拆出去单独下载。", "mixed"),
    ("CLI 参数里 --limit 的默认值是 40。", "mixed"),
    ("API 密钥用 DPAPI 加密后存在当前用户目录下。", "mixed"),
    ("SQLite 这张表一共 11 列，索引加在时间戳和会话号上。", "mixed"),
    # plain (6)
    ("帮我记一下，明天上午和运营组对一下排期。", "plain"),
    ("把这段录音的背景噪声音量调低一点再发给我。", "plain"),
    ("会议改到小会议室，不用投屏了。", "plain"),
    ("这份文档的目录层级有点深，精简两层吧。", "plain"),
    ("验收的时候记得看一下弱网环境下的表现。", "plain"),
    ("先把这个问题记进待办，下周再统一处理。", "plain"),
]


def _bl_exe() -> str:
    import shutil
    for name in ("bl.cmd", "bl.exe", "bl"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("bl CLI not found on PATH")


def synthesize(text: str, voice: str, out_path: Path) -> None:
    cmd = [_bl_exe(), "speech", "synthesize", "--text", text, "--model", MODEL, "--voice", voice,
           "--format", "wav", "--sample-rate", "16000", "--out", str(out_path), "--quiet"]
    for attempt in (1, 2):
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode == 0 and out_path.exists():
            return
        if attempt == 1:
            print(f"  retrying after error: {proc.stderr.strip()[:200]}", flush=True)
    raise RuntimeError(f"synthesize failed for voice={voice}: {proc.stderr.strip()[:400]}")


def repair_wav(path: Path) -> float:
    """bl's streaming writer can leave placeholder sizes in the RIFF header; rewrite a clean 44-byte header."""
    data = path.read_bytes()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError(f"not a wav file: {path}")
    pos, rate, channels, bits, pcm = 12, None, None, None, None
    while pos + 8 <= len(data):
        size = int.from_bytes(data[pos + 4:pos + 8], "little")
        if data[pos:pos + 4] == b"fmt ":
            rate = int.from_bytes(data[pos + 12:pos + 16], "little")
            channels = int.from_bytes(data[pos + 10:pos + 12], "little")
            bits = int.from_bytes(data[pos + 22:pos + 24], "little")
        elif data[pos:pos + 4] == b"data":
            pcm = data[pos + 8:pos + 8 + min(size, len(data) - pos - 8) if size and pos + 8 + size <= len(data) else len(data)]
            break
        pos += 8 + size + (size % 2)
    if pcm is None or rate is None:
        raise ValueError(f"cannot parse wav chunks: {path}")
    if rate != 16000 or channels != 1 or bits != 16:
        raise ValueError(f"unexpected wav format: {path} rate={rate} ch={channels} bits={bits}")
    header = (b"RIFF" + (36 + len(pcm)).to_bytes(4, "little") + b"WAVE"
              + b"fmt " + (16).to_bytes(4, "little")
              + (1).to_bytes(2, "little") + channels.to_bytes(2, "little")
              + rate.to_bytes(4, "little") + (rate * channels * bits // 8).to_bytes(4, "little")
              + (channels * bits // 8).to_bytes(2, "little") + bits.to_bytes(2, "little")
              + b"data" + len(pcm).to_bytes(4, "little"))
    path.write_bytes(header + pcm)
    return len(pcm) / 2 / rate


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="only synthesize the first N new clips")
    ap.add_argument("--only-new", action="store_true", help="skip copying legacy clips")
    args = ap.parse_args()

    audio_dir = OUT_DIR / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    texts = TEXTS[: args.limit] if args.limit else TEXTS
    start_index = 40

    items = []
    if not args.only_new:
        old = json.loads((OLD_CORPUS / "corpus.json").read_text(encoding="utf-8"))
        for it in old["items"]:
            dst = audio_dir / ("clip-%02d.wav" % it["index"])
            if not dst.exists():
                src = Path(it["path"])
                if not src.exists():
                    src = OLD_CORPUS / "audio" / ("clip-%02d.wav" % it["index"])
                dst.write_bytes(src.read_bytes())
            item = dict(it)
            item["path"] = str(dst)
            item["tags"] = ["legacy"]
            items.append(item)
        print(f"legacy clips: {len(items)}", flush=True)

    for n, (text, tag) in enumerate(texts):
        index = start_index + n
        dst = audio_dir / ("clip-%02d.wav" % index)
        voice = VOICES[n % len(VOICES)]
        if dst.exists():
            seconds = repair_wav(dst)
            print(f"[{index}] cached {seconds:.2f}s", flush=True)
        else:
            print(f"[{index}] {voice} {tag}: {text[:24]}...", flush=True)
            synthesize(text, voice, dst)
            seconds = repair_wav(dst)
            print(f"[{index}] ok {seconds:.2f}s", flush=True)
        items.append({"index": index, "text": text, "voice": voice, "path": str(dst),
                      "seconds": round(seconds, 3), "tags": [tag]})

    (OUT_DIR / "corpus.json").write_text(json.dumps({
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "model": MODEL, "voices": VOICES, "items": items}, ensure_ascii=False, indent=1), encoding="utf-8")
    dist = {}
    for it in items:
        for t in it["tags"]:
            dist[t] = dist.get(t, 0) + 1
    print(f"corpus v2: {len(items)} items {dist} -> {OUT_DIR / 'corpus.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
