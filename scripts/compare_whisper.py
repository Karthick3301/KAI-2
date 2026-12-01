"""Record 6 seconds of microphone audio and compare faster-whisper models on the same clip."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from voice.audio import _import_sounddevice, parse_device_setting
from voice.stt import FasterWhisperSTT


def record_clip(duration_s: float = 6.0, sample_rate: int = 16000, device: str = "") -> "object":
    sd = _import_sounddevice()
    if sd is None:
        raise RuntimeError("sounddevice is required to record audio.")
    import numpy as np

    frames = int(duration_s * sample_rate)
    print(f"Recording {duration_s:.1f}s at {sample_rate} Hz... Speak now!")
    audio = sd.rec(
        frames,
        samplerate=sample_rate,
        channels=1,
        dtype="float32",
        device=parse_device_setting(device),
    )
    sd.wait()
    return np.asarray(audio, dtype=np.float32).reshape(-1)


def compare_models(
    audio: object,
    models: List[str],
    language: str = "en",
    prompt: str = "KAI, Karthick, HUD, Ollama, Antigravity",
) -> None:
    for model_name in models:
        stt = FasterWhisperSTT(
            model_size=model_name,
            language=language,
            initial_prompt=prompt,
        )
        t_load = time.perf_counter()
        stt.preload()
        load_s = time.perf_counter() - t_load

        t_stt = time.perf_counter()
        transcript = stt.transcribe(audio, language=language)
        stt_s = time.perf_counter() - t_stt
        print(f"\n[{model_name}] (load {load_s:.2f}s, transcribe {stt_s:.2f}s):")
        print(f"  {transcript!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare faster-whisper models on one 6s recording.")
    parser.add_argument("--duration", type=float, default=6.0, help="Recording duration in seconds (default: 6.0)")
    parser.add_argument("--device", type=str, default="", help="Microphone device name or index")
    parser.add_argument("--language", type=str, default="en", help="Language code (default: en)")
    parser.add_argument(
        "--extra",
        type=str,
        default="",
        help="Optional extra model to compare alongside base and small (e.g. tiny)",
    )
    args = parser.parse_args()

    models = ["base", "small"]
    if args.extra and args.extra.strip().lower() not in models:
        models.append(args.extra.strip().lower())

    audio = record_clip(duration_s=args.duration, device=args.device)
    compare_models(audio, models=models, language=args.language)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
