"""Audio capture, device enumeration, and push-to-talk recording using optional sounddevice."""

from __future__ import annotations

import math
import threading
from typing import Any, Dict, List, Optional, Union

_MISSING_SD_WARNED = False


def describe_mic_device(device: Optional[Union[int, str]] = None) -> str:
    """Return a human-readable description of the active input microphone."""
    sd = _import_sounddevice()
    if sd is None:
        return str(device or "default")
    try:
        devices = sd.query_devices()
        if device is None:
            default_in, _ = sd.default.device
            if isinstance(default_in, int) and 0 <= default_in < len(devices):
                return f"[{default_in}] {devices[default_in]['name']} (system default)"
            return f"[{default_in}] system default"
        if isinstance(device, int) and 0 <= device < len(devices):
            return f"[{device}] {devices[device]['name']}"
        return str(device)
    except Exception:
        return str(device or "default")


def _import_sounddevice():
    global _MISSING_SD_WARNED
    try:
        import sounddevice as sd
        return sd
    except ImportError:
        if not _MISSING_SD_WARNED:
            _MISSING_SD_WARNED = True
            print("sounddevice is not installed. Install it with: pip install sounddevice")
        return None


def _deduplicate_devices(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Collapse duplicate audio device entries (e.g. MME/DirectSound/WASAPI copies) by name."""
    deduped: List[Dict[str, Any]] = []
    norms: List[str] = []
    for entry in entries:
        norm = " ".join(str(entry.get("name", "")).split()).lower()
        if not norm:
            continue
        matched_idx: Optional[int] = None
        for i, existing in enumerate(norms):
            if norm == existing or (len(norm) >= 28 and existing.startswith(norm)) or (len(existing) >= 28 and norm.startswith(existing)):
                matched_idx = i
                break
        if matched_idx is None:
            deduped.append(dict(entry))
            norms.append(norm)
        else:
            prev = deduped[matched_idx]
            is_default = bool(prev.get("default")) or bool(entry.get("default"))
            # Prefer the default entry's index, or the longer (non-truncated) name
            if entry.get("default") and not prev.get("default"):
                deduped[matched_idx] = dict(entry)
                norms[matched_idx] = norm
            elif len(norm) > len(norms[matched_idx]) and not prev.get("default"):
                deduped[matched_idx] = dict(entry)
                norms[matched_idx] = norm
            elif len(norm) > len(norms[matched_idx]) and prev.get("default"):
                prev["name"] = entry["name"]
                norms[matched_idx] = norm
            deduped[matched_idx]["default"] = is_default
    return deduped


def list_audio_devices() -> Dict[str, List[Dict[str, Any]]]:
    """List available input and output audio devices. Returns empty lists if sounddevice is missing."""
    sd = _import_sounddevice()
    if sd is None:
        return {"inputs": [], "outputs": []}
    inputs: List[Dict[str, Any]] = []
    outputs: List[Dict[str, Any]] = []
    try:
        devices = sd.query_devices()
        default_in, default_out = sd.default.device
        for idx, dev in enumerate(devices):
            name = str(dev.get("name", f"Device {idx}"))
            if int(dev.get("max_input_channels", 0)) > 0:
                inputs.append({"index": idx, "name": name, "default": idx == default_in})
            if int(dev.get("max_output_channels", 0)) > 0:
                outputs.append({"index": idx, "name": name, "default": idx == default_out})
    except Exception:
        pass
    return {"inputs": _deduplicate_devices(inputs), "outputs": _deduplicate_devices(outputs)}


def parse_device_setting(value: Optional[str]) -> Optional[Union[int, str]]:
    """Convert a config device string ('' / '2' / 'Mic Name') to sounddevice device arg."""
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        return cleaned


def compute_rms(frame: Any) -> float:
    """Compute RMS energy of a 1D audio frame normalized to [-1.0, 1.0]."""
    try:
        import numpy as np
        arr = np.asarray(frame)
        if arr.size == 0:
            return 0.0
        if np.issubdtype(arr.dtype, np.integer):
            arr = arr.astype(np.float32) / 32768.0
        else:
            arr = arr.astype(np.float32, copy=False)
        return float(np.sqrt(np.mean(np.square(arr))))
    except ImportError:
        if not frame:
            return 0.0
        sq = sum(float(x) * float(x) for x in frame)
        return math.sqrt(sq / len(frame))


class PushToTalkRecorder:
    """Manual start/stop microphone recorder for push-to-talk (no VAD auto-stop)."""

    def __init__(
        self,
        device: Optional[str] = None,
        sample_rate: int = 16000,
        frame_ms: int = 30,
        max_duration_s: float = 120.0,
        min_duration_s: float = 0.1,
        min_rms: float = 0.008,
        min_peak: float = 0.02,
    ) -> None:
        self.device = parse_device_setting(device)
        self.sample_rate = int(sample_rate)
        self.frame_ms = int(frame_ms)
        self.frame_samples = max(1, int(self.sample_rate * self.frame_ms / 1000))
        self.max_duration_s = float(max_duration_s)
        self.min_duration_s = float(min_duration_s)
        self.min_rms = float(min_rms)
        self.min_peak = float(min_peak)
        self._max_samples = max(self.frame_samples, int(self.max_duration_s * self.sample_rate))
        self._min_samples = max(1, int(self.min_duration_s * self.sample_rate))

        self._lock = threading.Lock()
        self._stream: Any = None
        self._recording = False
        self._chunks: List[Any] = []
        self._total_samples = 0

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    def _on_audio(self, indata: Any) -> None:
        import numpy as np

        chunk = np.asarray(indata, dtype=np.float32)
        if chunk.ndim > 1:
            chunk = chunk[:, 0]
        chunk = chunk.reshape(-1).copy()
        if chunk.size == 0:
            return
        with self._lock:
            if not self._recording or self._total_samples >= self._max_samples:
                return
            remaining = self._max_samples - self._total_samples
            if chunk.size > remaining:
                chunk = chunk[:remaining]
            self._chunks.append(chunk)
            self._total_samples += int(chunk.size)

    def start(self) -> bool:
        """Start capturing microphone audio until stop() or cancel() is called."""
        sd = _import_sounddevice()
        if sd is None:
            return False

        with self._lock:
            if self._recording:
                return False
            self._chunks = []
            self._total_samples = 0

            def _callback(indata, frames, time_info, status) -> None:  # type: ignore[no-untyped-def]
                self._on_audio(indata)

            try:
                stream = sd.InputStream(
                    samplerate=self.sample_rate,
                    channels=1,
                    dtype="float32",
                    blocksize=self.frame_samples,
                    device=self.device,
                    callback=_callback,
                )
                stream.start()
            except Exception as exc:
                print(f"[Voice] Microphone error: {exc}")
                self._stream = None
                self._recording = False
                return False

            self._stream = stream
            self._recording = True
            print(f"[Voice] Push-to-talk recording started using mic: {describe_mic_device(self.device)}")
            return True

    def _close_stream_unlocked(self) -> None:
        stream = self._stream
        self._stream = None
        self._recording = False
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def stop(self) -> Optional[Any]:
        """Stop recording and return 1D float32 audio, or None if too short or silent/noise."""
        import numpy as np

        with self._lock:
            if not self._recording and not self._chunks:
                return None
            self._close_stream_unlocked()
            chunks = self._chunks
            self._chunks = []
            self._total_samples = 0

        if not chunks:
            return None
        arr = np.concatenate(chunks).astype(np.float32, copy=False).reshape(-1)
        if arr.size < self._min_samples:
            return None
        rms = compute_rms(arr)
        peak = float(np.max(np.abs(arr)))
        if rms < self.min_rms or peak < self.min_peak:
            print(f"[Voice] Ignoring silence/noise (rms={rms:.4f}, peak={peak:.4f})")
            return None
        return arr

    def cancel(self) -> None:
        """Stop recording and discard any captured audio."""
        with self._lock:
            self._close_stream_unlocked()
            self._chunks = []
            self._total_samples = 0

    def close(self) -> None:
        self.cancel()
