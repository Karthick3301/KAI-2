"""Text-to-Speech engines (Piper offline default, Edge online optional, legacy pyttsx3),
speech text cleanup, sentence chunking, and persistent queued sounddevice playback.
"""

from __future__ import annotations

import asyncio
import queue
import re
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from kai.paths import MODELS_DIR
from voice.audio import _import_sounddevice, compute_rms, parse_device_setting, select_working_output_device
from voice.interfaces import AudioPlayer, TTSEngine

DEFAULT_PIPER_VOICE = "en_US-lessac-medium"
DEFAULT_EDGE_VOICE = "en-IN-NeerjaNeural"
DEFAULT_PRONUNCIATIONS: Dict[str, str] = {"KAI": "Kai"}

_MISSING_PIPER_WARNED = False
_MISSING_EDGE_WARNED = False

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|www\.)[^)]+\)")
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*(?:\s*:?-{2,}:?\s*)?$", re.MULTILINE)
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+", re.MULTILINE)
_HEADING_OR_QUOTE_RE = re.compile(r"^\s{0,3}(?:#{1,6}\s+|>\s+)", re.MULTILINE)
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

_ABBREVIATIONS = frozenset({
    "dr.",
    "mr.",
    "mrs.",
    "ms.",
    "prof.",
    "sr.",
    "jr.",
    "st.",
    "e.g.",
    "i.e.",
    "vs.",
    "etc.",
    "u.s.",
    "a.m.",
    "p.m.",
})


def parse_pronunciations(raw: str = "") -> Dict[str, str]:
    """Parse 'WORD=pronunciation,OTHER=pron' overrides merged onto DEFAULT_PRONUNCIATIONS."""
    mapping = dict(DEFAULT_PRONUNCIATIONS)
    for part in (raw or "").split(","):
        item = part.strip()
        if "=" in item:
            key, val = item.split("=", 1)
            key = key.strip()
            val = val.strip()
            if key and val:
                mapping[key] = val
    return mapping


def clean_text_for_speech(text: str, pronunciations: Optional[Dict[str, str]] = None) -> str:
    """Strip markdown, tables, lists, code blocks, URLs, and emoji so TTS sounds natural."""
    if not text:
        return ""
    cleaned = _CODE_BLOCK_RE.sub(" I put the code on screen. ", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub("", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _TABLE_SEP_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("|", ", ")
    cleaned = _HEADING_OR_QUOTE_RE.sub("", cleaned)
    cleaned = _LIST_ITEM_RE.sub(". ", cleaned)
    cleaned = _MD_EMPHASIS_RE.sub("", cleaned)
    cleaned = _EMOJI_RE.sub("", cleaned)

    pron_map = pronunciations if pronunciations is not None else DEFAULT_PRONUNCIATIONS
    for word, spoken in pron_map.items():
        if word:
            cleaned = re.sub(rf"\b{re.escape(word)}\b", spoken, cleaned)

    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = re.sub(r"^(?:[.,]\s*)+", "", cleaned).strip()
    return cleaned


class SentenceBuffer:
    """Accumulates streaming tokens and yields complete sentences for early TTS playback."""

    _CANDIDATE_RE = re.compile(r"([.!?])\s+")

    def __init__(self, first_min_chars: int = 8, merge_min_chars: int = 20) -> None:
        self._buf = ""
        self._pending = ""
        self._first_emitted = False
        self.first_min_chars = max(1, int(first_min_chars))
        self.merge_min_chars = max(1, int(merge_min_chars))

    def _is_non_boundary(self, text: str, punct_idx: int) -> bool:
        if text[punct_idx] != ".":
            return False
        # Decimal or version number like 3.5 or 1.2.3
        if punct_idx > 0 and text[punct_idx - 1].isdigit():
            if punct_idx + 1 < len(text) and text[punct_idx + 1].isdigit():
                return True
        # Known abbreviation ending with '.'
        start = punct_idx
        while start > 0 and not text[start - 1].isspace():
            start -= 1
        token = text[start : punct_idx + 1].lower().lstrip("\"'([")
        if token in _ABBREVIATIONS:
            return True
        return False

    def _find_split_index(self, text: str) -> Optional[int]:
        nl_idx = text.find("\n")
        punct_split: Optional[int] = None
        for m in self._CANDIDATE_RE.finditer(text):
            p_idx = m.start(1)
            if self._is_non_boundary(text, p_idx):
                continue
            punct_split = m.end()
            break

        if nl_idx != -1 and (punct_split is None or nl_idx < punct_split):
            return nl_idx + 1
        return punct_split

    def _emit_or_merge(self, segment: str, out: List[str]) -> None:
        piece = segment.strip()
        if not piece:
            return
        combined = f"{self._pending} {piece}".strip() if self._pending else piece
        threshold = self.first_min_chars if not self._first_emitted else self.merge_min_chars
        if len(combined) >= threshold:
            out.append(combined)
            self._pending = ""
            self._first_emitted = True
        else:
            self._pending = combined

    def feed(self, token: str) -> List[str]:
        if not token:
            return []
        self._buf += token
        out: List[str] = []
        while True:
            split_at = self._find_split_index(self._buf)
            if split_at is None:
                break
            chunk = self._buf[:split_at].strip()
            rest = self._buf[split_at:]
            if not self._first_emitted and len(chunk) < self.first_min_chars and not self._pending:
                # Wait for more text before splitting the very first chunk if it's tiny (e.g. "Hi.")
                if "\n" not in self._buf[:split_at]:
                    self._pending = chunk
                    self._buf = rest
                    continue
            self._buf = rest
            self._emit_or_merge(chunk, out)
        return out

    def flush(self) -> List[str]:
        rem = self._buf.strip()
        self._buf = ""
        combined = f"{self._pending} {rem}".strip() if self._pending else rem
        self._pending = ""
        return [combined] if combined else []


def list_installed_piper_voices(models_dir: str | Path = MODELS_DIR) -> List[str]:
    """Return sorted names of Piper voices installed in models/piper."""
    piper_dir = Path(models_dir) / "piper"
    if not piper_dir.is_dir():
        return []
    voices = []
    for onnx_file in sorted(piper_dir.glob("*.onnx")):
        cfg_file = onnx_file.with_suffix(".onnx.json")
        if cfg_file.exists():
            voices.append(onnx_file.stem)
    return voices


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
        rate: float = 1.0,
        pronunciations: Optional[Dict[str, str]] = None,
    ) -> None:
        self.voice_name = (voice or DEFAULT_PIPER_VOICE).strip()
        self.models_dir = Path(models_dir) / "piper"
        self.rate = max(0.5, min(2.0, float(rate)))
        self.pronunciations = pronunciations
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

    def warmup(self) -> bool:
        """Warm up Piper ONNX session with a short dummy sentence."""
        try:
            audio, _sr = self.synthesize("Hello.")
            return bool(audio is not None and len(audio) > 0)
        except Exception:
            return False

    def synthesize(self, text: str) -> Tuple[Any, int]:
        cleaned = clean_text_for_speech(text, pronunciations=self.pronunciations)
        if not cleaned:
            return (b"", 22050)
        voice = self._ensure_voice()
        if voice is None:
            return (b"", 22050)

        import numpy as np

        sample_rate = int(getattr(getattr(voice, "config", None), "sample_rate", 22050))
        syn_config = None
        if abs(self.rate - 1.0) > 1e-3:
            try:
                from piper.config import SynthesisConfig

                syn_config = SynthesisConfig(length_scale=1.0 / self.rate)
            except ImportError:
                syn_config = None

        chunks = []
        synth_iter = (
            voice.synthesize(cleaned, syn_config=syn_config)
            if syn_config is not None
            else voice.synthesize(cleaned)
        )
        for chunk in synth_iter:
            if hasattr(chunk, "audio_int16_bytes"):
                chunks.append(np.frombuffer(chunk.audio_int16_bytes, dtype=np.int16))
                sample_rate = int(getattr(chunk, "sample_rate", sample_rate))
            elif hasattr(chunk, "audio_float_array"):
                arr = (np.clip(chunk.audio_float_array, -1.0, 1.0) * 32767.0).astype(np.int16)
                chunks.append(arr)
                sample_rate = int(getattr(chunk, "sample_rate", sample_rate))
            else:
                chunks.append(np.frombuffer(bytes(chunk), dtype=np.int16))
        if not chunks:
            return (b"", sample_rate)
        return (np.concatenate(chunks), sample_rate)


class EdgeTTS(TTSEngine):
    """OPTIONAL ONLINE TTS engine using Microsoft Edge neural voices (sends text to Microsoft)."""

    def __init__(
        self,
        voice: str = "",
        pronunciations: Optional[Dict[str, str]] = None,
    ) -> None:
        self.voice_name = (voice or DEFAULT_EDGE_VOICE).strip()
        self.pronunciations = pronunciations

    def synthesize(self, text: str) -> Tuple[Any, int]:
        global _MISSING_EDGE_WARNED
        cleaned = clean_text_for_speech(text, pronunciations=self.pronunciations)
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
    """Decode MP3 bytes to mono int16 numpy array at its native sample rate using PyAV."""
    try:
        import io
        import av
        import numpy as np

        container = av.open(io.BytesIO(mp3_bytes), format="mp3")
        stream_rate = int(getattr(container.streams.audio[0], "rate", 24000) or 24000)
        resampler = av.AudioResampler(format="s16", layout="mono")
        frames = []
        for frame in container.decode(audio=0):
            for resampled in resampler.resample(frame):
                stream_rate = int(getattr(resampled, "sample_rate", stream_rate) or stream_rate)
                frames.append(resampled.to_ndarray().reshape(-1))
        if not frames:
            return (b"", stream_rate)
        return (np.concatenate(frames).astype(np.int16), stream_rate)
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


def apply_fade(audio: Any, sample_rate: int, fade_ms: float = 5.0) -> Any:
    """Apply linear fade-in and fade-out (default 5ms) to int16 audio to prevent clicks."""
    import numpy as np

    arr = np.asarray(audio, dtype=np.int16).reshape(-1).copy()
    if arr.size == 0 or sample_rate <= 0 or fade_ms <= 0:
        return arr
    fade_samples = min(arr.size // 2, int(sample_rate * fade_ms / 1000.0))
    if fade_samples <= 1:
        return arr
    ramp = np.linspace(0.0, 1.0, fade_samples, dtype=np.float32)
    arr[:fade_samples] = (arr[:fade_samples].astype(np.float32) * ramp).astype(np.int16)
    arr[-fade_samples:] = (arr[-fade_samples:].astype(np.float32) * ramp[::-1]).astype(np.int16)
    return arr


def resample_int16(audio: Any, src_rate: int, dst_rate: int) -> Any:
    """Linearly resample mono int16 audio only when src_rate != dst_rate."""
    import numpy as np

    arr = np.asarray(audio, dtype=np.int16).reshape(-1)
    if arr.size == 0 or src_rate <= 0 or dst_rate <= 0 or src_rate == dst_rate:
        return arr
    new_len = max(1, int(round(arr.size * float(dst_rate) / float(src_rate))))
    x_old = np.linspace(0.0, 1.0, arr.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, new_len, endpoint=False)
    resampled = np.interp(x_new, x_old, arr.astype(np.float32))
    return np.clip(resampled, -32768.0, 32767.0).astype(np.int16)


class SoundDevicePlayer(AudioPlayer):
    """Persistent output stream with bounded 100ms-block queue, 100ms prebuffer, 5ms fades, and instant stop."""

    def __init__(
        self,
        device: Optional[str] = None,
        sentence_pause_ms: int = 0,
        queue_maxsize: int = 64,
    ) -> None:
        self.device_setting = (device or "").strip()
        self.device = parse_device_setting(device)
        self.fallback_notice: str = ""
        self.output_latency_ms: float = 50.0
        self.host_api: str = ""
        self._probed: bool = False
        self.sentence_pause_ms = max(0, int(sentence_pause_ms))
        self._queue: queue.Queue[Optional[Tuple[Any, Optional[threading.Event], Optional[threading.Event]]]] = queue.Queue(
            maxsize=max(4, int(queue_maxsize))
        )
        self._stop_flag = threading.Event()
        self._close_flag = threading.Event()
        self._stream_lock = threading.Lock()
        self._stream: Any = None
        self._stream_rate: Optional[int] = None
        self._worker: Optional[threading.Thread] = None
        self._recent_rms: float = 0.0
        self._recent_rms_ts: float = 0.0

    @property
    def recent_playback_rms(self) -> float:
        if self._recent_rms <= 0.0:
            return 0.0
        if (time.monotonic() - self._recent_rms_ts) > 0.35:
            return 0.0
        return self._recent_rms

    def _clear_queue(self) -> None:
        while True:
            try:
                item = self._queue.get_nowait()
                if item is not None and item[2] is not None:
                    item[2].set()
                self._queue.task_done()
            except queue.Empty:
                break

    def _open_stream(self, sd: Any, preferred_rate: int) -> Tuple[Any, int]:
        for rate in (int(preferred_rate),):
            try:
                stream = sd.OutputStream(
                    samplerate=rate,
                    channels=1,
                    dtype="int16",
                    device=self.device,
                )
                stream.start()
                return stream, rate
            except Exception:
                pass
        # Fallback to device default sample rate if device rejected engine rate
        dev_info = sd.query_devices(self.device, "output") if self.device is not None else sd.query_devices(kind="output")
        fallback_rate = int(float(dev_info.get("default_samplerate", 44100)))
        stream = sd.OutputStream(
            samplerate=fallback_rate,
            channels=1,
            dtype="int16",
            device=self.device,
        )
        stream.start()
        return stream, fallback_rate

    def _ensure_stream(self, sd: Any, sample_rate: int) -> Tuple[Any, int]:
        with self._stream_lock:
            if not self._probed:
                self._probed = True
                if self.device_setting or getattr(sd, "RawOutputStream", None) is not None:
                    probed_idx, notice, lat_ms, host_api = select_working_output_device(
                        self.device_setting, sd_module=sd
                    )
                    if probed_idx is not None:
                        self.device = probed_idx
                    if notice:
                        self.fallback_notice = notice
                    self.output_latency_ms = lat_ms
                    self.host_api = host_api
            if self._stream is None:
                self._stream, self._stream_rate = self._open_stream(sd, sample_rate)
            return self._stream, int(self._stream_rate or sample_rate)

    def _ensure_worker(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._close_flag.clear()
        self._worker = threading.Thread(target=self._run_worker, daemon=True, name="kai-audio-player")
        self._worker.start()

    def _run_worker(self) -> None:
        while not self._close_flag.is_set():
            try:
                item = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                self._queue.task_done()
                break
            block, stop_event, done_event = item
            try:
                if self._stop_flag.is_set() or (stop_event is not None and stop_event.is_set()):
                    continue
                with self._stream_lock:
                    stream = self._stream
                if stream is not None:
                    self._recent_rms = compute_rms(block)
                    self._recent_rms_ts = time.monotonic()
                    stream.write(block)
            except Exception as exc:
                print(f"[Voice] Playback error: {exc}")
                with self._stream_lock:
                    if self._stream is not None:
                        try:
                            self._stream.close()
                        except Exception:
                            pass
                        self._stream = None
                        self._stream_rate = None
                        self._probed = False
            finally:
                if done_event is not None:
                    done_event.set()
                self._queue.task_done()

    def stop(self) -> None:
        self._stop_flag.set()
        self._recent_rms = 0.0
        self._clear_queue()

    def close(self) -> None:
        self.stop()
        self._close_flag.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=1.0)
        self._worker = None
        with self._stream_lock:
            if self._stream is not None:
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
                self._stream_rate = None
            self._probed = False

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

        self._stop_flag.clear()
        try:
            _stream, stream_rate = self._ensure_stream(sd, int(sample_rate))
        except Exception as exc:
            print(f"[Voice] Playback error: {exc}")
            return

        if stream_rate != int(sample_rate):
            arr = resample_int16(arr, int(sample_rate), stream_rate)

        arr = apply_fade(arr, stream_rate, fade_ms=5.0)
        if self.sentence_pause_ms > 0:
            pause_samples = int(stream_rate * self.sentence_pause_ms / 1000.0)
            if pause_samples > 0:
                arr = np.concatenate([arr, np.zeros(pause_samples, dtype=np.int16)])

        self._ensure_worker()
        block_size = max(512, int(stream_rate * 0.1))  # ~100ms blocks (also acts as 100ms prebuffer)
        blocks = [arr[idx : idx + block_size] for idx in range(0, arr.size, block_size)]
        last_done: Optional[threading.Event] = None

        for i, blk in enumerate(blocks):
            if self._stop_flag.is_set() or (stop_event is not None and stop_event.is_set()):
                self._clear_queue()
                return
            done_evt = threading.Event() if i == len(blocks) - 1 else None
            if done_evt is not None:
                last_done = done_evt
            while not self._stop_flag.is_set() and not (stop_event is not None and stop_event.is_set()):
                try:
                    self._queue.put((blk, stop_event, done_evt), timeout=0.05)
                    break
                except queue.Full:
                    continue

        if last_done is not None:
            while not last_done.is_set():
                if self._stop_flag.is_set() or (stop_event is not None and stop_event.is_set()):
                    self._clear_queue()
                    break
                last_done.wait(timeout=0.05)


def create_tts_engine(
    engine_name: str = "piper",
    voice: str = "",
    models_dir: str | Path = MODELS_DIR,
    rate: float = 1.0,
    pronunciations: Optional[Dict[str, str]] = None,
) -> TTSEngine:
    """Factory returning the configured TTS engine (piper | edge | legacy)."""
    name = (engine_name or "piper").strip().lower()
    if name == "edge":
        return EdgeTTS(voice=voice, pronunciations=pronunciations)
    if name == "legacy":
        return LegacyTTS()
    return PiperTTS(voice=voice, models_dir=models_dir, rate=rate, pronunciations=pronunciations)
