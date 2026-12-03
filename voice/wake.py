"""Wake word detection using optional openWakeWord (with optional Whisper keyword fallback)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from kai.paths import MODELS_DIR
from voice.audio import compute_rms
from voice.interfaces import STTEngine, WakeWordDetector
from voice.legacy import contains_wake_word

_MISSING_OWW_WARNED = False


def _import_openwakeword():
    global _MISSING_OWW_WARNED
    try:
        import onnxruntime  # noqa: F401
        import openwakeword
        from openwakeword.model import Model
        return openwakeword, Model
    except ImportError:
        if not _MISSING_OWW_WARNED:
            _MISSING_OWW_WARNED = True
            print(
                "openwakeword / onnxruntime is not installed. "
                "Install with: pip install openwakeword onnxruntime"
            )
        return None, None


class OpenWakeWordDetector(WakeWordDetector):
    """Pretrained openWakeWord detector (default: 'hey_jarvis')."""

    def __init__(
        self,
        model_name: str = "hey_jarvis",
        sensitivity: float = 0.5,
        models_dir: str | Path = MODELS_DIR,
    ) -> None:
        self.model_name = (model_name or "hey_jarvis").strip() or "hey_jarvis"
        self.sensitivity = max(0.0, min(1.0, float(sensitivity)))
        self.threshold = max(0.05, min(0.95, 1.0 - self.sensitivity))
        self.models_dir = Path(models_dir) / "openwakeword"
        self._model: Any = None

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        oww, Model = _import_openwakeword()
        if oww is None or Model is None:
            return None

        self.models_dir.mkdir(parents=True, exist_ok=True)
        existing = list(self.models_dir.glob("*.onnx"))
        if not existing:
            print(
                f"[Voice] Downloading openWakeWord models (~18 MB) into "
                f"{self.models_dir} on first use..."
            )
            try:
                oww.utils.download_models(target_directory=str(self.models_dir))
            except TypeError:
                oww.utils.download_models()

        onnx_files = [str(p) for p in self.models_dir.glob(f"*{self.model_name}*.onnx")]
        if onnx_files:
            self._model = Model(wakeword_models=onnx_files, inference_framework="onnx")
        else:
            self._model = Model(wakeword_models=[self.model_name], inference_framework="onnx")
        return self._model

    def detect(self, audio_chunk: Any) -> bool:
        model = self._ensure_model()
        if model is None:
            return False

        import numpy as np
        arr = np.asarray(audio_chunk)
        if arr.size == 0:
            return False
        if not np.issubdtype(arr.dtype, np.integer):
            arr = (np.clip(arr.astype(np.float32), -1.0, 1.0) * 32767.0).astype(np.int16)

        preds = model.predict(arr)
        if not isinstance(preds, dict):
            return False
        for score in preds.values():
            if float(score) >= self.threshold:
                model.reset()
                return True
        return False

    def reset(self) -> None:
        if self._model is not None:
            try:
                self._model.reset()
            except Exception:
                pass


class KeywordWakeWordDetector(WakeWordDetector):
    """OPTIONAL fallback wake mode: transcribes short VAD-gated clips with Whisper and checks for 'kai'/'hey kai'.
    Note: uses noticeably more CPU than openWakeWord.
    """

    def __init__(self, stt_engine: STTEngine, wake_phrase: str = "hey kai") -> None:
        self.stt_engine = stt_engine
        self.wake_phrase = wake_phrase
        self._buf: List[Any] = []
        self._buf_samples = 0
        self._since_check = 0

    def reset(self) -> None:
        self._buf.clear()
        self._buf_samples = 0
        self._since_check = 0

    def detect(self, audio_chunk: Any) -> bool:
        if audio_chunk is None:
            return False
        # Streamed short frames (e.g. 80ms / 1280 samples) are buffered into a ~1.5s window
        if not isinstance(audio_chunk, (bytes, bytearray)) and hasattr(audio_chunk, "size") and audio_chunk.size <= 2048:
            import numpy as np
            frame = np.asarray(audio_chunk).reshape(-1)
            self._buf.append(frame)
            self._buf_samples += frame.size
            self._since_check += frame.size
            while self._buf_samples > 24000 and len(self._buf) > 1:
                removed = self._buf.pop(0)
                self._buf_samples -= removed.size
            if self._buf_samples < 9600 or self._since_check < 6400:
                return False
            self._since_check = 0
            clip = np.concatenate(self._buf)
            if compute_rms(clip) < 0.012:
                return False
            text = self.stt_engine.transcribe(clip, language="en")
        else:
            if not isinstance(audio_chunk, (bytes, bytearray)) and compute_rms(audio_chunk) < 0.012:
                return False
            text = self.stt_engine.transcribe(audio_chunk, language="en")
        if not text:
            return False
        matched = contains_wake_word(text, self.wake_phrase)
        if matched:
            self.reset()
        return matched


def create_wake_detector(
    wake_model: str = "hey_jarvis",
    sensitivity: float = 0.5,
    stt_engine: Optional[STTEngine] = None,
    models_dir: str | Path = MODELS_DIR,
) -> WakeWordDetector:
    """Create the configured wake word detector (openWakeWord or optional keyword fallback)."""
    name = (wake_model or "hey_jarvis").strip()
    if name.lower() == "keyword" and stt_engine is not None:
        return KeywordWakeWordDetector(stt_engine=stt_engine)
    return OpenWakeWordDetector(model_name=name, sensitivity=sensitivity, models_dir=models_dir)
