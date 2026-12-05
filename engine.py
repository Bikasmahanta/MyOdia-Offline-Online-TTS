#!/usr/bin/env python3
"""Offline Odia TTS engine (Indic Tiny TTS, ONNX, no PyTorch).

Examples:
    python3 engine.py "ନମସ୍କାର, ଆପଣ କେମିତି ଅଛନ୍ତି?"
    python3 engine.py "ଆଜି ପାଣିପାଗ ଭଲ ଅଛି।" --voice male --out male.wav
    python3 engine.py --list-voices
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from indic_tiny_tts.export.onnx_infer import TinyTTSOnnx  # noqa: E402

_engine: TinyTTSOnnx | None = None
_lock = threading.Lock()


def get_engine(threads: int | None = None) -> TinyTTSOnnx:
    global _engine
    if _engine is None:
        if threads is None:
            threads = max(1, min(4, (os.cpu_count() or 2) // 2))
        _engine = TinyTTSOnnx(ROOT, threads=threads)
    return _engine


def synthesize(text: str, voice: str = "female", speed: float = 1.0,
               seed: int | None = None) -> tuple[np.ndarray, int, float]:
    """Return (float32 waveform, sample_rate, seconds_taken)."""
    if not text or not text.strip():
        raise ValueError("text is empty")
    tts = get_engine()
    start = time.time()
    with _lock:
        wav = tts.synthesize(text, voice=voice, speed=speed, seed=seed)
    return wav, tts.sample_rate, time.time() - start


def wav_bytes(wav: np.ndarray, rate: int) -> bytes:
    """Encode mono float32 [-1, 1] to 16-bit PCM WAV bytes."""
    pcm = (np.clip(wav, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    import io
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(int(rate))
        f.writeframes(pcm)
    return buf.getvalue()


def save_wav(wav: np.ndarray, rate: int, path: str | Path) -> None:
    Path(path).write_bytes(wav_bytes(wav, rate))


def list_voices() -> dict[str, str]:
    return dict(get_engine().voices)


def main() -> int:
    ap = argparse.ArgumentParser(description="Offline Odia text-to-speech (Indic Tiny TTS)")
    ap.add_argument("text", nargs="?", help="Odia text; omit to read stdin or --file")
    ap.add_argument("-f", "--file", help="read text from a UTF-8 file")
    ap.add_argument("-o", "--out", default="odia.wav", help="output WAV path (default: odia.wav)")
    ap.add_argument("-v", "--voice", default="female", help="female or male (default: female)")
    ap.add_argument("-s", "--speed", type=float, default=1.0, help="speech speed, e.g. 1.2")
    ap.add_argument("--seed", type=int, default=None, help="random seed for reproducible audio")
    ap.add_argument("--list-voices", action="store_true", help="print available voices and exit")
    args = ap.parse_args()

    if args.list_voices:
        for name, spk in list_voices().items():
            print(f"{name}\t{spk}")
        return 0

    if args.file:
        text = Path(args.file).read_text(encoding="utf-8")
    elif args.text:
        text = args.text
    else:
        text = sys.stdin.read()
    if not text.strip():
        ap.error("no text provided")

    wav, rate, took = synthesize(text, voice=args.voice, speed=args.speed, seed=args.seed)
    save_wav(wav, rate, args.out)
    print(f"wrote {args.out}  ({len(wav) / rate:.2f}s audio, {rate} Hz, {took:.2f}s CPU)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
