"""Text-to-Speech engines (Piper offline default, Edge online optional, legacy pyttsx3),
speech text cleanup, sentence chunking, and stoppable sounddevice playback.
"""

from __future__ import annotations

import asyncio
import re
import threading
import urllib.request
from pathlib import Path
from typing import Any, List, Optional, Tuple

from kai.paths import MODELS_DIR
from voice.audio import _import_sounddevice, parse_device_setting
from voice.interfaces import AudioPlayer, TTSEngine

DEFAULT_PIPER_VOICE = "en_US-lessac-medium"
DEFAULT_EDGE_VOICE = "en-IN-NeerjaNeural"

_MISSING_PIPER_WARNED = False
_MISSING_EDGE_WARNED = False

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|www\.)[^)]+\)")
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_HEADING_OR_QUOTE_RE = re.compile(r"^\s{0,3}(?:#{1,6}\s+|>\s+|[-*+]\s+)", re.MULTILINE)
_MD_EMPHASIS_RE = re.compile(r"(\*{1,3}|_{1,3}|~~)")
_EMOJI_RE = re.compile(
    "["
    "\U0001F1E0-\U0001F1FF"
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FA6F"
    "\U0001FA70-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "\uFE0F"
    "\u200D"
    "]+",
    flags=re.UNICODE,
)


def clean_text_for_speech(text: str) -> str:
    """Strip markdown, code blocks, URLs, and emoji so TTS sounds natural."""
    if not text:
        return ""
    cleaned = _CODE_BLOCK_RE.sub(" I put the code on screen. ", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub("", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _HEADING_OR_QUOTE_RE.sub("", cleaned)
    cleaned = _MD_EMPHASIS_RE.sub("", cleaned)
    cleaned = _EMOJI_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


class SentenceBuffer:
    """Accumulates streaming tokens and yields complete sentences for early TTS playback."""

    _BOUNDARY_RE = re.compile(r"^(.*?[.!?])(?:\s+|$)(.*)$", re.DOTALL)

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, token: str) -> List[str]:
        if not token:
            return []
        self._buf += token
        out: List[str] = []
        while True:
            if "\n" in self._buf:
                line, rest = self._buf.split("\n", 1)
                self._buf = rest
                if line.strip():
                    out.append(line.strip())
                continue
            m = self._BOUNDARY_RE.match(self._buf)
            if m and len(m.group(1).strip()) >= 8:
                out.append(m.group(1).strip())
                self._buf = m.group(2)
                continue
            break
        return out

    def flush(self) -> List[str]:
        rem = self._buf.strip()
        self._buf = ""
        return [rem] if rem else []


def _piper_model_urls(voice_name: str) -> Tuple[str, str]:
    """Build Hugging Face rhasspy/piper-voices URLs for e.g. 'en_US-lessac-medium'."""
    parts = voice_name.split("-")
    if len(parts) < 3:
        raise ValueError(f"Invalid Piper voice name '{voice_name}'. Expected e.g. 'en_US-lessac-medium'.")
    locale = parts[0]
    lang = locale.split("_")[0]
    speaker = "-".join(parts[1:-1])
    quality = parts[-1]
    base = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{lang}/{locale}/{speaker}/{quality}"
    return f"{base}/{voice_name}.onnx", f"{base}/{voice_name}.onnx.json"


class PiperTTS(TTSEngine):
    """Default OFFLINE TTS engine using piper-tts."""

    def __init__(
        self,
        voice: str = "",
        models_dir: str | Path = MODELS_DIR,
    ) -> None:
        self.voice_name = (voice or DEFAULT_PIPER_VOICE).strip()
        self.models_dir = Path(models_dir) / "piper"
        self._voice: Any = None

    def _ensure_voice(self) -> Any:
        global _MISSING_PIPER_WARNED
        if self._voice is not None:
            return self._voice
        try:
            from piper.voice import PiperVoice
        except ImportError:
            if not _MISSING_PIPER_WARNED:
                _MISSING_PIPER_WARNED = True
                print("piper-tts is not installed. Install it with: pip install piper-tts")
            return None

        self.models_dir.mkdir(parents=True, exist_ok=True)
        onnx_path = self.models_dir / f"{self.voice_name}.onnx"
        cfg_path = self.models_dir / f"{self.voice_name}.onnx.json"

        if not onnx_path.exists() or not cfg_path.exists():
            onnx_url, cfg_url = _piper_model_urls(self.voice_name)
            print(
                f"[Voice] Downloading Piper voice '{self.voice_name}' (~63 MB) into "
                f"{self.models_dir}..."
            )
            urllib.request.urlretrieve(cfg_url, cfg_path)
            urllib.request.urlretrieve(onnx_url, onnx_path)

        self._voice = PiperVoice.load(str(onnx_path), config_path=str(cfg_path))
        return self._voice

    def synthesize(self, text: str) -> Tuple[Any, int]:
        cleaned = clean_text_for_speech(text)
        if not cleaned:
            return (b"", 22050)
        voice = self._ensure_voice()
        if voice is None:
            return (b"", 22050)

        import numpy as np
        chunks = []
        sample_rate = getattr(getattr(voice, "config", None), "sample_rate", 22050)
        for chunk in voice.synthesize(cleaned):
            # Support both newer piper AudioChunk objects and raw bytes
            if hasattr(chunk, "audio_int16_bytes"):
                chunks.append(np.frombuffer(chunk.audio_int16_bytes, dtype=np.int16))
                sample_rate = getattr(chunk, "sample_rate", sample_rate)
            elif hasattr(chunk, "audio_float_array"):
                arr = (np.clip(chunk.audio_float_array, -1.0, 1.0) * 32767.0).astype(np.int16)
                chunks.append(arr)
                sample_rate = getattr(chunk, "sample_rate", sample_rate)
            else:
                chunks.append(np.frombuffer(bytes(chunk), dtype=np.int16))
        if not chunks:
            return (b"", sample_rate)
        return (np.concatenate(chunks), int(sample_rate))


class EdgeTTS(TTSEngine):
    """OPTIONAL ONLINE TTS engine using Microsoft Edge neural voices (sends text to Microsoft)."""

    def __init__(self, voice: str = "") -> None:
        self.voice_name = (voice or DEFAULT_EDGE_VOICE).strip()

    def synthesize(self, text: str) -> Tuple[Any, int]:
        global _MISSING_EDGE_WARNED
        cleaned = clean_text_for_speech(text)
        if not cleaned:
            return (b"", 24000)
        try:
            import edge_tts
        except ImportError:
            if not _MISSING_EDGE_WARNED:
                _MISSING_EDGE_WARNED = True
                print(
                    "edge-tts is not installed (optional online engine). "
                    "Install it with: pip install edge-tts"
                )
            return (b"", 24000)

        async def _fetch_mp3() -> bytes:
            communicate = edge_tts.Communicate(cleaned, self.voice_name)
            buf = bytearray()
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio":
                    buf.extend(chunk.get("data", b""))
            return bytes(buf)

        mp3_bytes = asyncio.run(_fetch_mp3())
        if not mp3_bytes:
            return (b"", 24000)
        return _decode_mp3_to_int16(mp3_bytes)


def _decode_mp3_to_int16(mp3_bytes: bytes) -> Tuple[Any, int]:
    """Decode MP3 bytes to mono int16 numpy array using PyAV (installed with faster-whisper)."""
    try:
        import io
        import av
        import numpy as np

        container = av.open(io.BytesIO(mp3_bytes), format="mp3")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=24000)
        frames = []
        for frame in container.decode(audio=0):
            for resampled in resampler.resample(frame):
                frames.append(resampled.to_ndarray().reshape(-1))
        if not frames:
            return (b"", 24000)
        return (np.concatenate(frames).astype(np.int16), 24000)
    except ImportError:
        print("PyAV (av) is required to decode Edge TTS audio. Install it with: pip install av")
        return (b"", 24000)


class LegacyTTS(TTSEngine):
    """Reuses KAI's existing pyttsx3 voice engine from voice.legacy."""

    def synthesize(self, text: str) -> Tuple[Any, int]:
        return (b"", 22050)

    def speak(self, text: str, stop_event: Optional[threading.Event] = None) -> None:
        cleaned = clean_text_for_speech(text)
        if not cleaned or (stop_event is not None and stop_event.is_set()):
            return
        from voice.legacy import speak_response
        speak_response(cleaned)


class SoundDevicePlayer(AudioPlayer):
    """Chunked audio output via sounddevice with immediate stop() / stop_event interruption."""

    def __init__(self, device: Optional[str] = None) -> None:
        self.device = parse_device_setting(device)
        self._stop_flag = threading.Event()
        self._lock = threading.Lock()
        self._gen = 0

    def stop(self) -> None:
        self._gen += 1
        self._stop_flag.set()

    def play(
        self,
        audio: Any,
        sample_rate: int,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        if audio is None or len(audio) == 0:
            return
        sd = _import_sounddevice()
        if sd is None:
            return

        import numpy as np
        arr = np.asarray(audio, dtype=np.int16).reshape(-1)
        if arr.size == 0:
            return

        gen = self._gen
        chunk_size = max(512, int(sample_rate * 0.05))  # 50ms slices for instant stop
        with self._lock:
            if gen != self._gen or (stop_event is not None and stop_event.is_set()):
                return
            self._stop_flag.clear()
            try:
                with sd.OutputStream(
                    samplerate=int(sample_rate),
                    channels=1,
                    dtype="int16",
                    device=self.device,
                ) as stream:
                    for idx in range(0, arr.size, chunk_size):
                        if (
                            gen != self._gen
                            or self._stop_flag.is_set()
                            or (stop_event is not None and stop_event.is_set())
                        ):
                            break
                        stream.write(arr[idx : idx + chunk_size])
            except Exception as exc:
                print(f"[Voice] Playback error: {exc}")


def create_tts_engine(
    engine_name: str = "piper",
    voice: str = "",
    models_dir: str | Path = MODELS_DIR,
) -> TTSEngine:
    """Factory returning the configured TTS engine (piper | edge | legacy)."""
    name = (engine_name or "piper").strip().lower()
    if name == "edge":
        return EdgeTTS(voice=voice)
    if name == "legacy":
        return LegacyTTS()
    return PiperTTS(voice=voice, models_dir=models_dir)
