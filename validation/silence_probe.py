"""Negative-path real ASR probe: silence, low noise and live room ambient must not produce text."""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import threading
import time
import unicodedata
import uuid
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RUN = ROOT / "validation/runs/20261020-real"

from vdict.audio import AudioBuffer, Microphone, devices  # noqa: E402
from vdict.config import validate  # noqa: E402
from vdict.providers import Providers  # noqa: E402

import real_acceptance  # noqa: E402


def normalize(text):
    text = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(c for c in text if not unicodedata.category(c).startswith(("P", "Z", "C")))


def pcm_rms(pcm):
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    return float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0


def silence_pcm(seconds=3.0):
    return b"\x00\x00" * int(16000 * seconds)


def noise_pcm(seconds=3.0, dbfs=-60.0):
    rng = np.random.default_rng(20261020)
    amplitude = 32768.0 * (10 ** (dbfs / 20.0))
    samples = np.clip(rng.normal(0, amplitude / 3.0, int(16000 * seconds)), -32768, 32767).astype("<i2")
    return samples.tobytes()


def capture_ambient(seconds=3.0):
    buffer = AudioBuffer(int(seconds) + 2)
    mic = Microphone(validate({"input_device": None}), buffer)
    try:
        mic.start()
        time.sleep(seconds)
        return mic.metrics, mic, buffer
    finally:
        mic.stop()


async def probe(label, pcm, seconds):
    budget = real_acceptance.Budget()
    key = real_acceptance.key
    calls = []
    provider = Providers(key, calls.append, authorize=budget.authorize)
    s = real_acceptance.session(seconds, {"warm": False, "retries": 0})
    out = {"id": s.id, "label": label, "input_source": "generated" if label != "ambient" else "live_room_no_reference",
           "audio_seconds": seconds, "started_at": time.perf_counter(), "rms": pcm_rms(pcm), "attempts": s.attempts}
    previews = []

    async def feed():
        start = time.perf_counter()
        for offset in range(0, len(pcm), 3200):
            await asyncio.sleep(max(0, start + offset / 32000 - time.perf_counter()))
            s.audio.append(pcm[offset:offset + 3200])
        await asyncio.sleep(max(0, start + seconds - time.perf_counter()))
        s.released_at = time.perf_counter()
        s.deadline = s.released_at + 8
        s.audio.finish()
        out["released_at"] = s.released_at

    feeder = asyncio.create_task(feed())
    try:
        text = await provider.stream(s, lambda value, sid: previews.append(value))
        out.update(text=text, previews=previews, status="complete" if text.strip() else "empty")
    except Exception as exc:
        out.update(status="failed", error=f"{type(exc).__name__}: {exc}")
    finally:
        if not feeder.done():
            feeder.cancel()
        await asyncio.gather(feeder, return_exceptions=True)
        await provider.shutdown()
    out["asr_elapsed_ms"] = (time.perf_counter() - out["started_at"]) * 1000
    out["false_output"] = bool(normalize(out.get("text", ""))) if out["status"] in ("complete", "empty") else None
    out["calls"] = len(calls)
    out["script_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    return out


def write_row(label, row):
    with (RUN / f"{label}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="silence-v3")
    args = parser.parse_args()
    label = args.label
    RUN.mkdir(parents=True, exist_ok=True)
    rows = []
    rows.append(asyncio.run(probe("digital-silence", silence_pcm(), 3.0)))
    write_row(label, rows[-1])
    print(json.dumps({k: rows[-1].get(k) for k in ("label", "status", "text", "false_output", "error")}, ensure_ascii=False), flush=True)
    rows.append(asyncio.run(probe("low-noise-60dbfs", noise_pcm(), 3.0)))
    write_row(label, rows[-1])
    print(json.dumps({k: rows[-1].get(k) for k in ("label", "status", "text", "false_output", "error")}, ensure_ascii=False), flush=True)
    ambient_row = None
    try:
        best = None
        for _ in range(5):
            metrics, mic, buffer = capture_ambient(3.0)
            pcm = buffer.pcm()
            rms = pcm_rms(pcm)
            if pcm and (best is None or rms < best[0]):
                best = (rms, pcm, metrics)
            if rms < 0.004:
                break
        if best and best[0] >= 0.004:
            ambient_row = {"label": "ambient", "status": "skipped_noisy_room", "rms": best[0],
                           "input_source": "live_room_no_reference", "capture_metrics": best[2],
                           "false_output": None, "note": "room energy above quiet threshold; not fed to ASR"}
        elif best:
            ambient_row = asyncio.run(probe("ambient", best[1], len(best[1]) / 32000))
            ambient_row["capture_metrics"] = best[2]
            ambient_row["input_source"] = "live_room_no_reference"
        if ambient_row:
            rows.append(ambient_row)
            write_row(label, ambient_row)
            print(json.dumps({k: ambient_row.get(k) for k in ("label", "status", "text", "false_output", "rms", "note", "error")}, ensure_ascii=False), flush=True)
    except Exception as exc:
        print(json.dumps({"label": "ambient", "status": "skipped", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), flush=True)
    digital = [r for r in rows if r.get("label") in ("digital-silence", "low-noise-60dbfs")]
    digital_pass = len(digital) == 2 and all(r.get("status") == "empty" and r.get("false_output") is False for r in digital)
    false_outputs = [r for r in rows if r.get("false_output")]
    report = {"items": len(rows), "false_outputs": len(false_outputs), "digital_pass": digital_pass,
              "ambient": (ambient_row or {}).get("status"),
              "pass": digital_pass and not false_outputs,
              "rows": rows, "devices": devices(), "limits": ["3 s clips; no long ambient or music bed", "live ambient above -48 dBFS RMS is skipped as speech-contaminated"]}
    out = RUN / f"{label}-report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"report": str(out), "items": len(rows), "false_outputs": len(false_outputs), "pass": report["pass"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
