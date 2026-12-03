"""Audio capture, energy-based VAD, and device enumeration using optional sounddevice."""

from __future__ import annotations

import math
import threading
from collections import deque
from typing import Any, Deque, Dict, Iterable, List, Optional, Union

from voice.interfaces import AudioRecorder

_MISSING_SD_WARNED = False
MIC_LOCK = threading.RLock()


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
    return {"inputs": inputs, "outputs": outputs}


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


class EnergyVAD:
    """Energy-based Voice Activity Detector with pre-roll, min-speech, silence, and max-length rules."""

    def __init__(
        self,
        sample_rate: int = 16000,
        frame_ms: int = 30,
        energy_threshold: float = 0.015,
        silence_duration_s: float = 1.2,
        max_duration_s: float = 15.0,
        min_speech_s: float = 0.3,
        pre_speech_timeout_s: float = 6.0,
        pre_roll_s: float = 0.3,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.frame_samples = int(sample_rate * frame_ms / 1000)
        self.frame_s = frame_ms / 1000.0
        self.energy_threshold = energy_threshold
        self.silence_duration_s = silence_duration_s
        self.max_duration_s = max_duration_s
        self.min_speech_s = min_speech_s
        self.pre_speech_timeout_s = pre_speech_timeout_s
        self.pre_roll_frames = max(1, int(pre_roll_s / self.frame_s))

    def process_frames(
        self,
        frames: Iterable[Any],
        stop_event: Optional[threading.Event] = None,
    ) -> Optional[Any]:
        """Consume audio frames until end-of-speech, max length, timeout, or stop_event."""
        import numpy as np

        pre_roll: Deque[Any] = deque(maxlen=self.pre_roll_frames)
        captured: List[Any] = []
        speech_started = False
        speech_frames = 0
        silence_frames = 0
        wait_frames = 0
        total_frames = 0

        for raw_frame in frames:
            if stop_event is not None and stop_event.is_set():
                return None

            arr = np.asarray(raw_frame, dtype=np.float32).reshape(-1)
            rms = compute_rms(arr)
            is_speech = rms >= self.energy_threshold

            if not speech_started:
                pre_roll.append(arr)
                wait_frames += 1
                if is_speech:
                    speech_started = True
                    captured.extend(pre_roll)
                    speech_frames = 1
                    total_frames = len(captured)
                    silence_frames = 0
                elif wait_frames * self.frame_s >= self.pre_speech_timeout_s:
                    return None
            else:
                captured.append(arr)
                total_frames += 1
                if is_speech:
                    speech_frames += 1
                    silence_frames = 0
                else:
                    silence_frames += 1

                if silence_frames * self.frame_s >= self.silence_duration_s:
                    break
                if total_frames * self.frame_s >= self.max_duration_s:
                    break

        if stop_event is not None and stop_event.is_set():
            return None
        if not speech_started:
            return None
        if speech_frames * self.frame_s < self.min_speech_s:
            return None
        return np.concatenate(captured)


class SoundDeviceRecorder(AudioRecorder):
    """Records a single utterance from the configured microphone using sounddevice + EnergyVAD."""

    def __init__(
        self,
        device: Optional[str] = None,
        vad: Optional[EnergyVAD] = None,
    ) -> None:
        self.device = parse_device_setting(device)
        self.vad = vad or EnergyVAD()

    def record_utterance(self, stop_event: Optional[threading.Event] = None) -> Optional[Any]:
        sd = _import_sounddevice()
        if sd is None:
            return None

        import queue
        audio_q: queue.Queue[Any] = queue.Queue()

        def _callback(indata, frames, time_info, status) -> None:  # type: ignore[no-untyped-def]
            audio_q.put(indata[:, 0].copy())

        def _frame_iter():
            while stop_event is None or not stop_event.is_set():
                try:
                    yield audio_q.get(timeout=0.2)
                except queue.Empty:
                    continue

        try:
            with MIC_LOCK:
                print(f"[Voice] Recording utterance using mic: {describe_mic_device(self.device)}")
                with sd.InputStream(
                    samplerate=self.vad.sample_rate,
                    channels=1,
                    dtype="float32",
                    blocksize=self.vad.frame_samples,
                    device=self.device,
                    callback=_callback,
                ):
                    audio = self.vad.process_frames(_frame_iter(), stop_event=stop_event)
        except Exception as exc:
            print(f"[Voice] Microphone error: {exc}")
            return None

        if audio is None:
            return None

        import numpy as np
        arr = np.asarray(audio, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return None
        rms = compute_rms(arr)
        peak = float(np.max(np.abs(arr)))
        if rms < max(0.008, self.vad.energy_threshold * 0.5) or peak < 0.02:
            print(f"[Voice] Ignoring silence/noise (rms={rms:.4f}, peak={peak:.4f})")
            return None
        return audio
