"""KAI voice package: local/offline voice pipeline + backward-compatible legacy exports."""

from __future__ import annotations

from voice.fakes import (
    FakeAudioPlayer,
    FakeAudioRecorder,
    FakeSTTEngine,
    FakeTTSEngine,
    FakeWakeWordDetector,
)
from voice.interfaces import (
    AudioPlayer,
    AudioRecorder,
    STTEngine,
    TTSEngine,
    WakeWordDetector,
)
from voice.legacy import (
    VOICE_IMPORT_ERROR,
    VOICE_SUPPORTED,
    VoiceAssistant,
    contains_wake_word,
    get_engine,
    get_stt_mode,
    get_voice_input,
    speak_response,
)
from voice.pipeline import VoicePipeline
from voice.state import VoiceState, VoiceStateMachine
from voice.wake import KeywordWakeWordDetector, OpenWakeWordDetector, create_wake_detector

__all__ = [
    "AudioPlayer",
    "AudioRecorder",
    "FakeAudioPlayer",
    "FakeAudioRecorder",
    "FakeSTTEngine",
    "FakeTTSEngine",
    "FakeWakeWordDetector",
    "STTEngine",
    "TTSEngine",
    "VOICE_IMPORT_ERROR",
    "VOICE_SUPPORTED",
    "VoiceAssistant",
    "VoiceState",
    "VoiceStateMachine",
    "WakeWordDetector",
    "contains_wake_word",
    "get_engine",
    "get_stt_mode",
    "get_voice_input",
    "speak_response",
]
