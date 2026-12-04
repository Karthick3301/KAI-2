"""KAI voice package: local push-to-talk microphone capture and faster-whisper STT."""

from __future__ import annotations

from voice.audio import (
    PushToTalkRecorder,
    compute_rms,
    describe_mic_device,
    list_audio_devices,
    parse_device_setting,
)
from voice.fakes import FakeSTTEngine
from voice.interfaces import STTEngine
from voice.stt import FasterWhisperSTT

__all__ = [
    "FakeSTTEngine",
    "FasterWhisperSTT",
    "PushToTalkRecorder",
    "STTEngine",
    "compute_rms",
    "describe_mic_device",
    "list_audio_devices",
    "parse_device_setting",
]
