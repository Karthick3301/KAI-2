"""Synthesize a sample sentence with every installed Piper voice into data/voice_samples/."""

from __future__ import annotations

import argparse
import sys
import time
import wave
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kai.paths import MODELS_DIR, VOICE_SAMPLES_DIR
from voice.tts import PiperTTS, list_installed_piper_voices

DOWNLOADABLE_PIPER_VOICES: List[Tuple[str, str]] = [
    ("en_US-amy-medium", "~63 MB (US English female, clear)"),
    ("en_US-ryan-medium", "~63 MB (US English male, warm)"),
    ("en_US-ryan-high", "~115 MB (US English male, higher quality)"),
    ("en_US-libritts_r-medium", "~63 MB (US English multi-speaker)"),
    ("en_GB-alan-medium", "~63 MB (UK English male)"),
    ("en_GB-alba-medium", "~63 MB (UK English female)"),
    ("en_GB-jenny_dioco-medium", "~63 MB (UK English female)"),
]

DEFAULT_SAMPLE_TEXT = (
    "Hello! I am KAI, your local assistant. "
    "Dr. Smith tested 3.5 gigahertz, and everything is running smoothly."
)


def write_wav(path: Path, audio_int16: object, sample_rate: int) -> None:
    import numpy as np

    arr = np.asarray(audio_int16, dtype=np.int16).reshape(-1)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(arr.tobytes())


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare installed Piper voices.")
    parser.add_argument("--text", type=str, default=DEFAULT_SAMPLE_TEXT, help="Sentence to synthesize")
    parser.add_argument("--rate", type=float, default=1.0, help="Speech rate (default: 1.0)")
    args = parser.parse_args()

    voices = list_installed_piper_voices(MODELS_DIR)
    if not voices:
        print(f"No Piper voices found in {MODELS_DIR / 'piper'}.")
    else:
        print(f"Synthesizing {len(voices)} installed voice(s) into {VOICE_SAMPLES_DIR}:")
        for v in voices:
            tts = PiperTTS(voice=v, models_dir=MODELS_DIR, rate=args.rate)
            t0 = time.perf_counter()
            audio, sr = tts.synthesize(args.text)
            elapsed = time.perf_counter() - t0
            out_path = VOICE_SAMPLES_DIR / f"{v}.wav"
            write_wav(out_path, audio, sr)
            print(f"  - {v}: {elapsed:.3f}s @ {sr} Hz -> {out_path}")

    print("\nOther Piper voices available to download (not downloaded automatically):")
    for name, desc in DOWNLOADABLE_PIPER_VOICES:
        print(f"  - {name}: {desc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
