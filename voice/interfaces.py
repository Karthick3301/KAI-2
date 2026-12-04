"""Swappable interface for KAI's local speech-to-text engine."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional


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
