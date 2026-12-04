"""Fake STT implementation for offline unit testing."""

from __future__ import annotations

from typing import Any, List, Optional

from voice.interfaces import STTEngine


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
