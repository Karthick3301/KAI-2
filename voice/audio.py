"""Audio capture, energy-based VAD, and device enumeration using optional sounddevice."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, Iterable, List, Optional, Tuple, Union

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


def _host_api_rank(host_api_name: str) -> Optional[int]:
    """Return preference rank (lower is better), or None to exclude (WDM-KS)."""
    low = (host_api_name or "").lower()
    if "wdm-ks" in low:
        return None
    if "wasapi" in low:
        return 0
    if "directsound" in low:
        return 1
    if "mme" in low:
        return 2
    return 3


def _get_host_api_names(sd: Any) -> Dict[int, str]:
    try:
        hostapis = sd.query_hostapis()
        return {idx: str(h.get("name", "")) for idx, h in enumerate(hostapis)}
    except Exception:
        return {}


def list_audio_devices(sd_module: Any = None) -> Dict[str, List[Dict[str, Any]]]:
    """List deduplicated input/output devices (WASAPI > DirectSound > MME, never WDM-KS)."""
    sd = sd_module or _import_sounddevice()
    if sd is None:
        return {"inputs": [], "outputs": []}

    best_inputs: Dict[str, Tuple[int, bool, Dict[str, Any]]] = {}
    best_outputs: Dict[str, Tuple[int, bool, Dict[str, Any]]] = {}
    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
        host_names = {idx: str(h.get("name", "")) for idx, h in enumerate(hostapis)}
        host_def_in = {int(h.get("default_input_device", -1)) for h in hostapis}
        host_def_out = {int(h.get("default_output_device", -1)) for h in hostapis}
        default_in, default_out = sd.default.device
        for idx, dev in enumerate(devices):
            host_idx = int(dev.get("hostapi", -1))
            host_api = host_names.get(host_idx, "")
            rank = _host_api_rank(host_api)
            if rank is None:
                continue

            name = str(dev.get("name", f"Device {idx}")).strip()
            norm_key = name.lower()
            value = f"{name} [{host_api}]" if host_api else name

            in_ch = int(dev.get("max_input_channels", 0))
            if in_ch > 0:
                is_def = idx == default_in or idx in host_def_in
                entry = {
                    "index": idx,
                    "name": name,
                    "host_api": host_api,
                    "channels": in_ch,
                    "default": is_def,
                    "value": value,
                }
                prev = best_inputs.get(norm_key)
                if prev is None or (rank, not is_def) < (prev[0], not prev[1]):
                    if prev is not None and prev[1]:
                        entry["default"] = True
                    best_inputs[norm_key] = (rank, bool(entry["default"]), entry)
                elif is_def:
                    prev[2]["default"] = True

            out_ch = int(dev.get("max_output_channels", 0))
            if out_ch > 0:
                is_def = idx == default_out or idx in host_def_out
                entry = {
                    "index": idx,
                    "name": name,
                    "host_api": host_api,
                    "channels": out_ch,
                    "default": is_def,
                    "value": value,
                }
                prev = best_outputs.get(norm_key)
                if prev is None or (rank, not is_def) < (prev[0], not prev[1]):
                    if prev is not None and prev[1]:
                        entry["default"] = True
                    best_outputs[norm_key] = (rank, bool(entry["default"]), entry)
                elif is_def:
                    prev[2]["default"] = True
    except Exception:
        pass

    inputs = [item[2] for item in best_inputs.values()]
    outputs = [item[2] for item in best_outputs.values()]
    return {"inputs": inputs, "outputs": outputs}


def parse_device_setting(value: Optional[str]) -> Optional[Union[int, str]]:
    """Convert a config device string ('' / '2' / 'Mic Name [WASAPI]') to sounddevice device arg."""
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        return cleaned


def _split_device_label(label: str) -> Tuple[str, str]:
    cleaned = (label or "").strip()
    if cleaned.endswith("]") and " [" in cleaned:
        name_part, host_part = cleaned.rsplit(" [", 1)
        return name_part.strip(), host_part[:-1].strip()
    return cleaned, ""


def resolve_audio_device(
    setting: Optional[str],
    kind: str = "input",
    sd_module: Any = None,
) -> Tuple[Optional[int], str, str]:
    """Resolve a saved device name/host-API (or legacy index) to a current device index.

    Returns (device_index_or_none, resolved_label, fallback_notice).
    """
    raw = (setting or "").strip()
    if not raw:
        return (None, "", "")

    sd = sd_module or _import_sounddevice()
    if sd is None:
        return (None, "", "")

    try:
        devices = sd.query_devices()
        host_names = _get_host_api_names(sd)
    except Exception:
        return (None, "", f"Saved {kind} device '{raw}' could not be queried; using system default.")

    ch_key = "max_input_channels" if kind == "input" else "max_output_channels"

    # Legacy numeric index support
    try:
        idx = int(raw)
        if 0 <= idx < len(devices) and int(devices[idx].get(ch_key, 0)) > 0:
            host_api = host_names.get(int(devices[idx].get("hostapi", -1)), "")
            if _host_api_rank(host_api) is not None:
                name = str(devices[idx].get("name", f"Device {idx}")).strip()
                label = f"{name} [{host_api}]" if host_api else name
                return (idx, label, "")
        return (None, "", f"Saved {kind} device '{raw}' not found; using system default.")
    except ValueError:
        pass

    target_name, target_host = _split_device_label(raw)
    target_name_low = target_name.lower()
    target_host_low = target_host.lower()

    candidates: List[Tuple[int, int, str]] = []
    for idx, dev in enumerate(devices):
        if int(dev.get(ch_key, 0)) <= 0:
            continue
        host_api = host_names.get(int(dev.get("hostapi", -1)), "")
        rank = _host_api_rank(host_api)
        if rank is None:
            continue
        dev_name = str(dev.get("name", "")).strip()
        if dev_name.lower() != target_name_low:
            continue
        label = f"{dev_name} [{host_api}]" if host_api else dev_name
        if target_host_low and host_api.lower() == target_host_low:
            return (idx, label, "")
        candidates.append((rank, idx, label))

    if candidates:
        candidates.sort(key=lambda item: item[0])
        _, idx, label = candidates[0]
        return (idx, label, "")

    return (None, "", f"Saved {kind} device '{raw}' disappeared; using system default.")


def probe_output_device(
    device_arg: Optional[int] = None,
    sd_module: Any = None,
    duration_s: float = 0.6,
    clock: Callable[[], float] = time.perf_counter,
) -> Tuple[bool, float, str]:
    """Write ~600ms of silence to RawOutputStream and verify real playback time is consumed."""
    sd = sd_module or _import_sounddevice()
    if sd is None:
        return (False, 0.0, "sounddevice_missing")
    try:
        dev_info = sd.query_devices(device_arg, "output") if device_arg is not None else sd.query_devices(kind="output")
        host_names = _get_host_api_names(sd)
        host_api = host_names.get(int(dev_info.get("hostapi", -1)), "")
        if _host_api_rank(host_api) is None:
            return (False, 0.0, "wdm_ks_excluded")
        sr = int(float(dev_info.get("default_samplerate", 44100) or 44100))
        num_frames = max(1, int(sr * duration_s))
        silence = b"\x00" * (num_frames * 2)
        t0 = clock()
        with sd.RawOutputStream(
            samplerate=sr,
            channels=1,
            dtype="int16",
            device=device_arg,
        ) as stream:
            latency_s = float(getattr(stream, "latency", 0.05) or 0.05)
            stream.write(silence)
        elapsed = clock() - t0
        if elapsed < duration_s * 0.65:
            return (False, latency_s * 1000.0, "instant_return")
        return (True, latency_s * 1000.0, host_api)
    except Exception:
        return (False, 0.0, "open_failed")


def select_working_output_device(
    setting: Optional[str] = None,
    sd_module: Any = None,
    clock: Callable[[], float] = time.perf_counter,
) -> Tuple[Optional[int], str, float, str]:
    """Resolve and probe output device, trying WASAPI -> DirectSound -> MME (never WDM-KS).

    Returns (device_index_or_none, notice, output_latency_ms, working_host_api).
    """
    sd = sd_module or _import_sounddevice()
    if sd is None:
        return (None, "", 50.0, "")

    idx, _label, notice = resolve_audio_device(setting, kind="speaker", sd_module=sd)
    if idx is not None:
        ok, lat_ms, host_api = probe_output_device(idx, sd_module=sd, clock=clock)
        if ok:
            return (idx, notice, lat_ms, host_api)
        notice = f"Speaker device '{setting}' failed playback probe; falling back to working output."

    # Try each host API's default output first (WASAPI -> DirectSound -> MME, never WDM-KS)
    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
        host_names = {idx: str(h.get("name", "")) for idx, h in enumerate(hostapis)}
        host_def_out = {int(h.get("default_output_device", -1)) for h in hostapis}
        default_out = sd.default.device[1]
    except Exception:
        return (None, notice, 50.0, "")

    candidates: List[Tuple[int, bool, int]] = []
    for d_idx, dev in enumerate(devices):
        if int(dev.get("max_output_channels", 0)) <= 0:
            continue
        host_api = host_names.get(int(dev.get("hostapi", -1)), "")
        rank = _host_api_rank(host_api)
        if rank is None:
            continue
        is_default = (d_idx == default_out) or (d_idx in host_def_out)
        candidates.append((rank, not is_default, d_idx))

    candidates.sort()
    for _rank, _not_def, d_idx in candidates:
        ok, lat_ms, host_api = probe_output_device(d_idx, sd_module=sd, clock=clock)
        if ok:
            return (d_idx, notice, lat_ms, host_api)

    return (None, notice, 50.0, "")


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
        self.device_setting = (device or "").strip()
        idx, _label, notice = resolve_audio_device(self.device_setting, kind="input")
        self.device = idx if idx is not None else parse_device_setting(device)
        self.fallback_notice = notice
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
