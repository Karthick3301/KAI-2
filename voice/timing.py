"""Per-turn latency measurement and JSONL logging for the voice pipeline.

Stores only durations and settings (never transcripts or audio).
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional

from kai.paths import VOICE_TIMING_LOG_FILE

RECENT_TURNS_LIMIT = 20


class TurnTimer:
    """Tracks timestamps for a single voice turn using an injectable monotonic clock."""

    def __init__(self, clock: Callable[[], float] = time.perf_counter) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self.t_end_of_speech: Optional[float] = None
        self.t_transcript: Optional[float] = None
        self.t_first_token: Optional[float] = None
        self.t_first_audio: Optional[float] = None
        self.t_playback_start: Optional[float] = None

    def mark_end_of_speech(self) -> None:
        with self._lock:
            self.t_end_of_speech = self._clock()

    def mark_transcript(self) -> None:
        with self._lock:
            self.t_transcript = self._clock()

    def mark_first_token(self) -> None:
        with self._lock:
            if self.t_first_token is None:
                self.t_first_token = self._clock()

    def mark_first_audio(self) -> None:
        with self._lock:
            if self.t_first_audio is None:
                self.t_first_audio = self._clock()

    def mark_playback_start(self) -> None:
        with self._lock:
            if self.t_playback_start is None:
                self.t_playback_start = self._clock()

    def build_record(
        self,
        *,
        audio_s: float,
        whisper_model: str,
        timestamp: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """Compute stage durations in seconds; returns None if turn did not reach playback."""
        with self._lock:
            if (
                self.t_end_of_speech is None
                or self.t_transcript is None
                or self.t_first_token is None
                or self.t_first_audio is None
                or self.t_playback_start is None
            ):
                return None

            stt_s = max(0.0, self.t_transcript - self.t_end_of_speech)
            llm_first_token_s = max(0.0, self.t_first_token - self.t_transcript)
            tts_first_audio_s = max(0.0, self.t_first_audio - self.t_first_token)
            playback_start_s = max(0.0, self.t_playback_start - self.t_first_audio)
            total_s = max(0.0, self.t_playback_start - self.t_end_of_speech)

        return {
            "timestamp": round(time.time() if timestamp is None else timestamp, 3),
            "stt_s": round(stt_s, 4),
            "llm_first_token_s": round(llm_first_token_s, 4),
            "tts_first_audio_s": round(tts_first_audio_s, 4),
            "playback_start_s": round(playback_start_s, 4),
            "total_s": round(total_s, 4),
            "audio_s": round(max(0.0, float(audio_s)), 3),
            "whisper_model": str(whisper_model or "unknown"),
        }


class VoiceTimingStore:
    """In-memory ring buffer (last 20 turns) + append-only JSONL log."""

    def __init__(
        self,
        log_path: str | Path = VOICE_TIMING_LOG_FILE,
        max_recent: int = RECENT_TURNS_LIMIT,
    ) -> None:
        self.log_path = Path(log_path)
        self._recent: Deque[Dict[str, Any]] = deque(maxlen=max_recent)
        self._lock = threading.Lock()

    def record(self, entry: Dict[str, Any]) -> None:
        with self._lock:
            self._recent.append(dict(entry))
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry) + "\n")
            except OSError:
                pass

    def last_turn(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return dict(self._recent[-1]) if self._recent else None

    def recent_turns(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._recent]
