"""Audio capture, energy-based VAD, and device enumeration using optional sounddevice."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, Iterable, List, Optional, Union

from voice.interfaces import AudioRecorder

_MISSING_SD_WARNED = False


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


def audio_peak(frame: Any) -> float:
    """Return peak absolute amplitude normalized to [0.0, 1.0]."""
    if frame is None or isinstance(frame, (str, bytes, bytearray)):
        return 0.0
    try:
        import numpy as np
        arr = np.asarray(frame)
        if arr.size == 0 or arr.dtype.kind in ("U", "S", "O"):
            return 0.0
        if np.issubdtype(arr.dtype, np.integer):
            arr = arr.astype(np.float32) / 32768.0
        else:
            arr = arr.astype(np.float32, copy=False)
        return float(np.max(np.abs(arr)))
    except ImportError:
        if not frame:
            return 0.0
        return max(abs(float(x)) for x in frame)


def normalize_quiet_audio(
    audio: Any,
    *,
    quiet_peak_threshold: float = 0.08,
    target_peak: float = 0.5,
    max_gain: float = 12.0,
) -> Any:
    """Peak-normalize very quiet audio clips with a safe gain cap."""
    import numpy as np

    arr = np.asarray(audio)
    if arr.size == 0:
        return arr
    if np.issubdtype(arr.dtype, np.integer):
        arr = arr.astype(np.float32) / 32768.0
    else:
        arr = arr.astype(np.float32, copy=False).reshape(-1)

    peak = float(np.max(np.abs(arr)))
    if 0.0 < peak < quiet_peak_threshold:
        gain = min(max_gain, target_peak / peak)
        return np.clip(arr * gain, -1.0, 1.0).astype(np.float32)
    return arr


class EnergyVAD:
    """Energy-based Voice Activity Detector with ambient calibration, pre-roll, silence, and max-length rules."""

    def __init__(
        self,
        sample_rate: int = 16000,
        frame_ms: int = 30,
        energy_threshold: float = 0.015,
        silence_duration_s: float = 0.9,
        max_duration_s: float = 15.0,
        min_speech_s: float = 0.3,
        pre_speech_timeout_s: float = 6.0,
        pre_roll_s: float = 0.3,
        sensitivity: float = 2.5,
        min_floor: float = 0.008,
        recalibrate_idle_s: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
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
        self.sensitivity = max(1.1, float(sensitivity))
        self.min_floor = max(0.001, float(min_floor))
        self.recalibrate_idle_s = max(10.0, float(recalibrate_idle_s))
        self._clock = clock
        self.ambient_rms: Optional[float] = None
        self._last_calibrated_at: Optional[float] = None

    def needs_recalibration(self) -> bool:
        if self._last_calibrated_at is None:
            return True
        return (self._clock() - self._last_calibrated_at) >= self.recalibrate_idle_s

    def calibrate_from_frames(self, frames: Iterable[Any]) -> float:
        """Measure ambient RMS across frames and set energy_threshold = max(floor, noise * sensitivity)."""
        rms_values = sorted(compute_rms(f) for f in frames)
        if not rms_values:
            noise_rms = 0.0
        else:
            mid = len(rms_values) // 2
            noise_rms = rms_values[mid]
        self.ambient_rms = noise_rms
        self.energy_threshold = max(self.min_floor, noise_rms * self.sensitivity)
        self._last_calibrated_at = self._clock()
        return self.energy_threshold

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

    def calibrate(self, duration_s: float = 0.7) -> Optional[float]:
        """Sample ambient microphone noise for ~0.7s and calibrate VAD threshold."""
        sd = _import_sounddevice()
        if sd is None:
            return None
        num_frames = max(1, int(duration_s / self.vad.frame_s))
        frames: List[Any] = []
        try:
            with sd.InputStream(
                samplerate=self.vad.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=self.vad.frame_samples,
                device=self.device,
            ) as stream:
                for _ in range(num_frames):
                    data, _overflow = stream.read(self.vad.frame_samples)
                    frames.append(data[:, 0].copy())
            return self.vad.calibrate_from_frames(frames)
        except Exception as exc:
            print(f"[Voice] Calibration error: {exc}")
            return None

    def record_utterance(self, stop_event: Optional[threading.Event] = None) -> Optional[Any]:
        sd = _import_sounddevice()
        if sd is None:
            return None

        if self.vad.needs_recalibration():
            self.calibrate(duration_s=0.7)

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
            with sd.InputStream(
                samplerate=self.vad.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=self.vad.frame_samples,
                device=self.device,
                callback=_callback,
            ):
                return self.vad.process_frames(_frame_iter(), stop_event=stop_event)
        except Exception as exc:
            print(f"[Voice] Microphone error: {exc}")
            return None
