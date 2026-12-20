"""独立麦克风测试：不依赖听写产品，只验证「这个输入设备能不能录到人声」。

用法：
    python miccheck.py                  # 列出输入设备
    python miccheck.py -d 1             # 录 5 秒并打印电平/频谱
    python miccheck.py -d 1 -s 8        # 录 8 秒
    python miccheck.py -d 1 --save a.wav          # 额外保存录音
    python miccheck.py -d 1 --asr       # 录音后送云端识别（复用 voicedict.py --file）

默认不保存音频。16 kHz 单声道，与产品采集格式一致。
"""

import argparse
import math
import statistics
import subprocess
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def list_inputs():
    import sounddevice as sd
    api = [h["name"] for h in sd.query_hostapis()]
    default = sd.query_devices(kind="input")["name"]
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] < 1:
            continue
        out.append({"index": i, "name": d["name"], "api": api[d["hostapi"]],
                    "default": d["name"] == default})
    return out


def stats(pcm, rate=16000):
    import numpy as np
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float64)
    if not len(x):
        return None
    p = np.abs(np.fft.rfft(x)) ** 2
    hz = np.fft.rfftfreq(len(x), 1 / rate)
    band = p[hz >= 80].sum() or 1.0
    top = hz[np.argsort(p * (hz >= 80))[-3:]][::-1]
    return {
        "seconds": round(len(x) / rate, 2),
        "rms": round(float(np.sqrt((x ** 2).mean())), 1),
        "peak": int(np.abs(x).max()),
        "clip_pct": round(float((np.abs(x) >= 32000).mean()) * 100, 2),
        "speech_300_3k": round(float(p[(hz >= 300) & (hz < 3000)].sum() / band), 3),
        "hf_3k_8k": round(float(p[hz >= 3000].sum() / band), 3),
        "top_hz": [round(float(h)) for h in top],
    }


def record(device, seconds):
    import numpy as np
    import sounddevice as sd
    frames = []

    def cb(indata, n, t, st):
        frames.append(bytes(indata))

    rows = []
    with sd.RawInputStream(device=device, samplerate=16000, channels=1, dtype="int16",
                           blocksize=1600, callback=cb):
        t0 = time.perf_counter()
        print(f"录音 {seconds:.0f} 秒，请现在说话……", flush=True)
        while time.perf_counter() - t0 < seconds:
            time.sleep(0.5)
            pcm = b"".join(frames)
            chunk = pcm[-16000:]
            if not chunk:
                continue
            s = stats(chunk)
            rows.append({"t": round(time.perf_counter() - t0, 1), **s})
            bar = "#" * min(40, int(s["rms"] / 100))
            print(f"  {rows[-1]['t']:5.1f}s rms={s['rms']:7.1f} peak={s['peak']:5d} "
                  f"clip={s['clip_pct']:5.1f}% speech={s['speech_300_3k']:.2f} hf={s['hf_3k_8k']:.2f} {bar}",
                  flush=True)
    return b"".join(frames), rows


def write_wav(path, pcm, rate=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def asr(path):
    p = subprocess.run([sys.executable, str(ROOT / "voicedict.py"), "--file", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=120)
    return {"returncode": p.returncode, "stdout": p.stdout.strip()[-500:], "stderr": p.stderr.strip()[-300:]}


def main():
    ap = argparse.ArgumentParser(description="独立麦克风测试")
    ap.add_argument("-d", "--device", default=None, help="设备号，缺省=系统默认")
    ap.add_argument("-s", "--seconds", type=float, default=None, help="录音秒数，缺省 5")
    ap.add_argument("--save", default=None, help="保存 wav 的路径（默认不保存）")
    ap.add_argument("--asr", action="store_true", help="录音后送云端识别")
    a = ap.parse_args()

    devs = list_inputs()
    if a.device is None and a.seconds is None and not a.save and not a.asr:
        for d in devs:
            print(f"#{d['index']:2d} [{d['api']}] {d['name']}{'  (系统默认)' if d['default'] else ''}")
        return 0

    seconds = 5.0 if a.seconds is None else a.seconds
    if not math.isfinite(seconds) or seconds <= 0:
        print("录音秒数必须是大于 0 的有限数字。", file=sys.stderr)
        return 2
    if a.device in (None, ""):
        dev = None
    else:
        try:
            dev = int(a.device)
        except ValueError:
            print(f"设备号必须是整数：{a.device}", file=sys.stderr)
            return 2
        if dev < 0:
            print(f"设备号不能为负：{dev}", file=sys.stderr)
            return 2

    try:
        pcm, rows = record(dev, seconds)
    except Exception as exc:  # noqa: BLE001
        print(f"录音失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    s = stats(pcm)
    print("\n汇总:", s)
    if not s or s["seconds"] < 0.5:
        print("没收到音频：设备打不开或没有数据。", file=sys.stderr)
        return 2

    verdict = []
    if s["clip_pct"] > 5:
        verdict.append("削波严重：调低麦克风音量/增强，或离麦克风远一点")
    if s["speech_300_3k"] >= 0.45 and s["hf_3k_8k"] < 0.45 and s["rms"] >= 300:
        verdict.append("像人声")
    elif s["peak"] == 0 or s["rms"] < 50:
        verdict.append("没有信号：静音、未授权或设备无输入")
    elif s["hf_3k_8k"] > 0.55 and s["speech_300_3k"] < 0.4:
        verdict.append("只有底噪/噪声，没人声")
    else:
        verdict.append("能量偏低或特征不明显，可能离得远/音量小")
    print("判断:", "；".join(verdict))

    if a.save:
        try:
            write_wav(Path(a.save), pcm)
        except OSError as exc:
            print(f"保存失败：{exc}", file=sys.stderr)
            return 2
        print("已保存:", a.save)
        if a.asr:
            result = asr(Path(a.save))
            print("识别:", result)
            return 0 if result["returncode"] == 0 else 2
    elif a.asr:
        tmp = ROOT / "scratch" / "miccheck-last.wav"
        tmp.parent.mkdir(exist_ok=True)
        write_wav(tmp, pcm)
        try:
            result = asr(tmp)
            print("识别:", result)
            return 0 if result["returncode"] == 0 else 2
        finally:
            tmp.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
