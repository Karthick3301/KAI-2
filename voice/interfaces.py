"""Swappable interfaces for KAI's local voice pipeline components."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from typing import Any, Optional, Tuple


class WakeWordDetector(ABC):
    """Detects a wake phrase in incoming audio frames."""

    @abstractmethod
    def detect(self, audio_chunk: Any) -> bool:
        """Return True if the wake phrase was detected in audio_chunk."""

    def reset(self) -> None:
        """Reset any internal rolling buffers or model state."""

    def close(self) -> None:
        """Release any underlying resources."""


class AudioRecorder(ABC):
    """Records a spoken utterance using VAD / energy end-of-speech detection."""

    @abstractmethod
    def record_utterance(self, stop_event: Optional[threading.Event] = None) -> Optional[Any]:
        """Capture one utterance and return audio samples, or None if cancelled/too short."""

    def close(self) -> None:
        """Release any underlying stream resources."""


class STTEngine(ABC):
    """Converts captured speech audio into text."""

    @abstractmethod
    def transcribe(
        self,
        audio: Any,
        language: str = "en",
        initial_prompt: Optional[str] = None,
    ) -> str:
        """Transcribe audio samples to text."""


class TTSEngine(ABC):
    """Converts text into playable audio."""

    @abstractmethod
    def synthesize(self, text: str) -> Tuple[Any, int]:
        """Synthesize text and return (audio_samples, sample_rate)."""

    def speak(self, text: str, stop_event: Optional[threading.Event] = None) -> None:
        """Optional direct playback hook for engines that manage their own output (e.g. legacy pyttsx3)."""
        raise NotImplementedError


class AudioPlayer(ABC):
    """Plays synthesized audio with immediate interruption support."""

    @abstractmethod
    def play(
        self,
        audio: Any,
        sample_rate: int,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        """Play audio until finished or stop_event is set."""

    @abstractmethod
    def stop(self) -> None:
        """Stop playback immediately."""
