"""Local Speech-to-Text engine using optional faster-whisper (CPU, int8)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, List, Optional

from kai.paths import MODELS_DIR
from voice.audio import normalize_quiet_audio
from voice.interfaces import STTEngine

_WHISPER_MODEL_SIZES = {
    "tiny": "~75 MB",
    "base": "~145 MB",
    "small": "~480 MB",
}
_MISSING_FW_WARNED = False

_GHOST_HALLUCINATIONS = frozenset({
    "thank you",
    "thank you very much",
    "thanks for watching",
    "thank you for watching",
    "thanks for listening",
    "thank you for listening",
    "subtitles by",
    "amara.org",
    "please subscribe",
})


def _normalize_ghost_text(text: str) -> str:
    return " ".join((text or "").strip().lower().strip(".!?,;:\"'").split())


def is_ghost_segment(seg: Any) -> bool:
    """Return True if a Whisper segment is empty, low-confidence noise, or a silence hallucination."""
    text = (getattr(seg, "text", "") or "").strip()
    if not text:
        return True
    if _normalize_ghost_text(text) in _GHOST_HALLUCINATIONS:
        return True
    no_speech_prob = getattr(seg, "no_speech_prob", None)
    avg_logprob = getattr(seg, "avg_logprob", None)
    if no_speech_prob is not None:
        if float(no_speech_prob) >= 0.90:
            return True
        if avg_logprob is not None and float(no_speech_prob) >= 0.75 and float(avg_logprob) <= -1.0:
            return True
    return False


def filter_ghost_segments(segments: Iterable[Any]) -> str:
    """Join non-ghost segment texts and drop whole-transcript hallucinations."""
    parts: List[str] = []
    for seg in segments:
        if not is_ghost_segment(seg):
            parts.append(getattr(seg, "text", "").strip())
    joined = " ".join(parts).strip()
    if not joined or _normalize_ghost_text(joined) in _GHOST_HALLUCINATIONS:
        return ""
    return joined


def _import_faster_whisper():
    global _MISSING_FW_WARNED
    try:
        from faster_whisper import WhisperModel
        return WhisperModel
    except ImportError:
        if not _MISSING_FW_WARNED:
            _MISSING_FW_WARNED = True
            print("faster-whisper is not installed. Install it with: pip install faster-whisper")
        return None


class FasterWhisperSTT(STTEngine):
    """Offline CPU int8 speech-to-text powered by faster-whisper."""

    def __init__(
        self,
        model_size: str = "base",
        language: str = "en",
        models_dir: str | Path = MODELS_DIR,
        beam_size: int = 5,
        initial_prompt: str = "KAI, Karthick, HUD, Ollama, Antigravity",
        vad_filter: bool = True,
        condition_on_previous_text: bool = False,
    ) -> None:
        size = (model_size or "base").strip().lower()
        self.model_size = size if size in _WHISPER_MODEL_SIZES else "base"
        self.language = (language or "en").strip() or "en"
        self.download_root = Path(models_dir) / "whisper"
        self.beam_size = max(1, int(beam_size))
        self.initial_prompt = (initial_prompt or "").strip()
        self.vad_filter = bool(vad_filter)
        self.condition_on_previous_text = bool(condition_on_previous_text)
        self._model: Any = None

    def needs_preload(self) -> bool:
        return self._model is None

    def preload(self) -> bool:
        """Load the Whisper model into memory ahead of the first utterance."""
        return self._ensure_model() is not None

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        WhisperModel = _import_faster_whisper()
        if WhisperModel is None:
            return None

        self.download_root.mkdir(parents=True, exist_ok=True)
        # Check if any model directory already exists locally before printing download notice
        has_cached = any(self.download_root.glob(f"*whisper*{self.model_size}*"))
        if not has_cached:
            approx = _WHISPER_MODEL_SIZES.get(self.model_size, "~150 MB")
            print(
                f"[Voice] Loading faster-whisper '{self.model_size}' ({approx}) into "
                f"{self.download_root} on first use..."
            )
        self._model = WhisperModel(
            self.model_size,
            device="cpu",
            compute_type="int8",
            download_root=str(self.download_root),
        )
        return self._model

    def transcribe(self, audio: Any, language: Optional[str] = None) -> str:
        if audio is None:
            return ""
        model = self._ensure_model()
        if model is None:
            return ""

        import numpy as np
        arr = np.asarray(audio)
        if arr.size == 0:
            return ""
        arr = normalize_quiet_audio(arr)

        lang = (language or self.language or "en").strip() or "en"
        kwargs = {
            "language": lang,
            "beam_size": self.beam_size,
            "vad_filter": self.vad_filter,
            "condition_on_previous_text": self.condition_on_previous_text,
        }
        if self.initial_prompt:
            kwargs["initial_prompt"] = self.initial_prompt
        segments, _info = model.transcribe(arr, **kwargs)
        return filter_ghost_segments(segments)
