"""Fake voice component implementations for offline unit testing."""

from __future__ import annotations

import threading
from typing import Any, List, Optional, Tuple

from voice.interfaces import (
    AudioPlayer,
    AudioRecorder,
    STTEngine,
    TTSEngine,
    WakeWordDetector,
)


class FakeWakeWordDetector(WakeWordDetector):
    """Returns scripted boolean detections or matches a keyword in fake chunks."""

    def __init__(self, responses: Optional[List[bool]] = None) -> None:
        self.responses = list(responses or [])
        self.calls: int = 0
        self.reset_count: int = 0
        self.closed: bool = False

    def detect(self, audio_chunk: Any) -> bool:
        self.calls += 1
        if self.responses:
            return bool(self.responses.pop(0))
        return bool(audio_chunk == "wake")

    def reset(self) -> None:
        self.reset_count += 1

    def close(self) -> None:
        self.closed = True


class FakeAudioRecorder(AudioRecorder):
    """Returns pre-seeded audio utterances in order."""

    def __init__(self, utterances: Optional[List[Any]] = None) -> None:
        self.utterances = list(utterances or [])
        self.calls: int = 0
        self.closed: bool = False

    def record_utterance(self, stop_event: Optional[threading.Event] = None) -> Optional[Any]:
        self.calls += 1
        if stop_event is not None and stop_event.is_set():
            return None
        if self.utterances:
            return self.utterances.pop(0)
        return None

    def close(self) -> None:
        self.closed = True


class FakeSTTEngine(STTEngine):
    """Maps audio payloads or returns scripted transcripts."""

    def __init__(self, transcripts: Optional[List[str]] = None) -> None:
        self.transcripts = list(transcripts or [])
        self.seen_audio: List[Any] = []
        self.seen_languages: List[str] = []
        self.seen_prompts: List[Optional[str]] = []

    def transcribe(
        self,
        audio: Any,
        language: str = "en",
        initial_prompt: Optional[str] = None,
    ) -> str:
        self.seen_audio.append(audio)
        self.seen_languages.append(language)
        self.seen_prompts.append(initial_prompt)
        if self.transcripts:
            return self.transcripts.pop(0)
        if isinstance(audio, str):
            return audio
        return ""


class FakeTTSEngine(TTSEngine):
    """Records synthesized text and produces deterministic dummy audio bytes."""

    def __init__(self, sample_rate: int = 22050) -> None:
        self.sample_rate = sample_rate
        self.spoken_texts: List[str] = []

    def synthesize(self, text: str) -> Tuple[bytes, int]:
        self.spoken_texts.append(text)
        return (b"\x00\x00" * max(1, len(text)), self.sample_rate)


class FakeAudioPlayer(AudioPlayer):
    """Records played segments and respects stop_event / stop()."""

    def __init__(self) -> None:
        self.played: List[Tuple[Any, int]] = []
        self.stopped: bool = False

    def play(
        self,
        audio: Any,
        sample_rate: int,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        if stop_event is not None and stop_event.is_set():
            return
        self.stopped = False
        self.played.append((audio, sample_rate))

    def stop(self) -> None:
        self.stopped = True
