"""Local Speech-to-Text engine using optional faster-whisper (CPU, int8)."""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any, Optional

from kai.paths import MODELS_DIR
from voice.interfaces import STTEngine

_WHISPER_MODEL_SIZES = {
    "tiny": "~75 MB",
    "base": "~145 MB",
    "small": "~480 MB",
}
_MISSING_FW_WARNED = False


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


def _normalize_for_echo_check(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _is_prompt_echo(text: str, initial_prompt: Optional[str]) -> bool:
    if not text or not initial_prompt:
        return False
    norm_text = _normalize_for_echo_check(text)
    norm_prompt = _normalize_for_echo_check(initial_prompt)
    return bool(norm_text and norm_prompt and norm_text == norm_prompt)


class FasterWhisperSTT(STTEngine):
    """Offline CPU int8 speech-to-text powered by faster-whisper."""

    def __init__(
        self,
        model_size: str = "base",
        language: str = "en",
        models_dir: str | Path = MODELS_DIR,
    ) -> None:
        size = (model_size or "base").strip().lower()
        self.model_size = size if size in _WHISPER_MODEL_SIZES else "base"
        self.language = (language or "en").strip() or "en"
        self.download_root = Path(models_dir) / "whisper"
        self._model: Any = None
        self._model_lock = threading.Lock()

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._model_lock:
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

    def transcribe(
        self,
        audio: Any,
        language: Optional[str] = None,
        initial_prompt: Optional[str] = None,
    ) -> str:
        if audio is None:
            return ""
        model = self._ensure_model()
        if model is None:
            return ""

        import numpy as np
        arr = np.asarray(audio)
        if arr.size == 0:
            return ""
        if np.issubdtype(arr.dtype, np.integer):
            arr = (arr.astype(np.float32) / 32768.0).reshape(-1)
        else:
            arr = arr.astype(np.float32, copy=False).reshape(-1)

        # Gate out silence / low-level background noise before running Whisper
        if arr.size < 1600:
            return ""
        rms = float(np.sqrt(np.mean(np.square(arr))))
        peak = float(np.max(np.abs(arr)))
        if rms < 0.008 or peak < 0.02:
            return ""

        lang = (language or self.language or "en").strip() or "en"
        prompt = (initial_prompt or "").strip() or None
        kwargs: dict[str, Any] = {
            "language": lang,
            "beam_size": 5,
            "vad_filter": True,
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6,
        }
        if prompt:
            kwargs["initial_prompt"] = prompt

        try:
            segments, _info = model.transcribe(arr, **kwargs)
        except TypeError:
            fallback_kwargs: dict[str, Any] = {
                "language": lang,
                "beam_size": 5,
                "vad_filter": True,
            }
            if prompt:
                fallback_kwargs["initial_prompt"] = prompt
            try:
                segments, _info = model.transcribe(arr, **fallback_kwargs)
            except TypeError:
                segments, _info = model.transcribe(arr, language=lang, beam_size=5, vad_filter=True)

        parts = []
        for seg in segments:
            if getattr(seg, "no_speech_prob", 0.0) > 0.6:
                continue
            text = getattr(seg, "text", "").strip()
            if text:
                parts.append(text)
        transcript = " ".join(parts).strip()
        if _is_prompt_echo(transcript, prompt):
            return ""
        return transcript
