"""Manual smoke test: record ~5 seconds of microphone audio and print the Whisper transcript."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kai.core.config import get_config
from voice.audio import EnergyVAD, SoundDeviceRecorder
from voice.stt import FasterWhisperSTT


def main() -> None:
    cfg = get_config().app_config
    vad = EnergyVAD(max_duration_s=5.0, silence_duration_s=1.2, pre_speech_timeout_s=5.0)
    recorder = SoundDeviceRecorder(device=cfg.mic_device, vad=vad)
    stt = FasterWhisperSTT(model_size=cfg.whisper_model, language=cfg.whisper_language)

    print("Speak for up to 5 seconds...")
    audio = recorder.record_utterance()
    if audio is None:
        print("No speech captured (or sounddevice missing).")
        return
    print("Transcribing...")
    text = stt.transcribe(audio)
    print(f"Transcript: {text}")


if __name__ == "__main__":
    main()
