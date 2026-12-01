"""Tests for Phase D: device deduplication, host API order, output probing, fallback notice, and echo tail."""

from __future__ import annotations

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

import kai.core.config as C
from voice import (
    FakeAudioPlayer,
    FakeAudioRecorder,
    FakeSTTEngine,
    FakeTTSEngine,
    FakeWakeWordDetector,
)
from voice.audio import (
    list_audio_devices,
    probe_output_device,
    resolve_audio_device,
    select_working_output_device,
)
from voice.pipeline import VoicePipeline


class _FakeRawStream:
    def __init__(self, clock, consume_s: float, latency_s: float = 0.04) -> None:
        self._clock = clock
        self._consume_s = consume_s
        self.latency = latency_s

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def write(self, data: bytes) -> None:
        self._clock.advance(self._consume_s)


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, s: float) -> None:
        self.now += s


class _FakeSD:
    def __init__(self, devices, hostapis, default_pair=(0, 0), consume_by_idx=None, clock=None):
        self._devices = devices
        self._hostapis = hostapis
        self.default = SimpleNamespace(device=default_pair)
        self._consume_by_idx = consume_by_idx or {}
        self._clock = clock or _FakeClock()

    def query_hostapis(self):
        return self._hostapis

    def query_devices(self, device=None, kind=None):
        if device is None:
            return self._devices
        return self._devices[device]

    def RawOutputStream(self, samplerate, channels, dtype, device=None):
        idx = self.default.device[1] if device is None else device
        consume = self._consume_by_idx.get(idx, 0.6)
        return _FakeRawStream(self._clock, consume_s=consume, latency_s=0.03)


class DeviceListingAndResolutionTests(unittest.TestCase):
    def _sample_sd(self):
        hostapis = [
            {"name": "MME"},
            {"name": "Windows DirectSound"},
            {"name": "Windows WASAPI"},
            {"name": "Windows WDM-KS"},
        ]
        devices = [
            {"name": "Realtek Mic", "hostapi": 0, "max_input_channels": 2, "max_output_channels": 0, "default_samplerate": 44100},
            {"name": "Realtek Mic", "hostapi": 2, "max_input_channels": 2, "max_output_channels": 0, "default_samplerate": 48000},
            {"name": "Realtek Mic", "hostapi": 3, "max_input_channels": 2, "max_output_channels": 0, "default_samplerate": 48000},
            {"name": "Realtek Speakers", "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 44100},
            {"name": "Realtek Speakers", "hostapi": 1, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 44100},
            {"name": "Realtek Speakers", "hostapi": 2, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000},
            {"name": "Realtek Speakers", "hostapi": 3, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000},
        ]
        return _FakeSD(devices, hostapis, default_pair=(1, 5))

    def test_list_audio_devices_deduplicates_and_excludes_wdm_ks(self):
        sd = self._sample_sd()
        listed = list_audio_devices(sd_module=sd)
        self.assertEqual(len(listed["inputs"]), 1)
        self.assertEqual(len(listed["outputs"]), 1)

        mic = listed["inputs"][0]
        self.assertEqual(mic["name"], "Realtek Mic")
        self.assertEqual(mic["host_api"], "Windows WASAPI")
        self.assertEqual(mic["channels"], 2)
        self.assertTrue(mic["default"])

        spk = listed["outputs"][0]
        self.assertEqual(spk["host_api"], "Windows WASAPI")
        self.assertEqual(spk["value"], "Realtek Speakers [Windows WASAPI]")

    def test_resolve_missing_device_falls_back_with_notice(self):
        sd = self._sample_sd()
        idx, label, notice = resolve_audio_device("Realtek Mic [Windows WASAPI]", kind="input", sd_module=sd)
        self.assertEqual(idx, 1)
        self.assertEqual(notice, "")

        idx2, label2, notice2 = resolve_audio_device("USB Headset [Windows WASAPI]", kind="input", sd_module=sd)
        self.assertIsNone(idx2)
        self.assertEqual(label2, "")
        self.assertIn("USB Headset", notice2)
        self.assertIn("system default", notice2)


class OutputProbingTests(unittest.TestCase):
    def test_probe_skips_instant_return_device_and_picks_directsound(self):
        clock = _FakeClock()
        hostapis = [
            {"name": "MME"},
            {"name": "Windows DirectSound"},
            {"name": "Windows WASAPI"},
            {"name": "Windows WDM-KS"},
        ]
        devices = [
            {"name": "Speakers", "hostapi": 2, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000},
            {"name": "Speakers", "hostapi": 1, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 44100},
            {"name": "Speakers", "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 44100},
            {"name": "Speakers", "hostapi": 3, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000},
        ]
        # Device 0 (WASAPI) returns instantly (0.0s), Device 1 (DirectSound) consumes 0.6s
        sd = _FakeSD(devices, hostapis, default_pair=(0, 0), consume_by_idx={0: 0.0, 1: 0.6, 2: 0.6}, clock=clock)

        ok0, _lat0, reason0 = probe_output_device(0, sd_module=sd, clock=clock)
        self.assertFalse(ok0)
        self.assertEqual(reason0, "instant_return")

        idx, _notice, lat_ms, api = select_working_output_device("", sd_module=sd, clock=clock)
        self.assertEqual(idx, 1)
        self.assertEqual(api, "Windows DirectSound")
        self.assertAlmostEqual(lat_ms, 30.0, places=1)


class EchoTailTests(unittest.TestCase):
    def test_echo_tail_default_and_override(self):
        slept = []
        player = FakeAudioPlayer()
        player.output_latency_ms = 40.0

        class _DummyAssistant:
            app_config = SimpleNamespace(voice_enabled=False)

            def chat(self, msg, on_token=None, is_cancelled=None):
                return "Done."

        with tempfile.TemporaryDirectory() as tmp:
            pipe = VoicePipeline(
                assistant=_DummyAssistant(),
                wake_detector=FakeWakeWordDetector(),
                recorder=FakeAudioRecorder([np.full(8000, 0.1, dtype=np.float32)]),
                stt=FakeSTTEngine(["hello"]),
                tts=FakeTTSEngine(),
                player=player,
                echo_tail_ms=None,  # default: 40 + 250 = 290ms
                sleep_fn=slept.append,
                timing_log_path=os.path.join(tmp, "timing.jsonl"),
            )
            pipe.run_turn()

        self.assertEqual(len(slept), 1)
        self.assertAlmostEqual(slept[0], 0.29, places=3)

    def test_echo_tail_config_parsing(self):
        base = {
            "MODEL_PROVIDER": "ollama",
            "WORKSPACE_DIR": os.path.join(tempfile.gettempdir(), "kai_phased_ws"),
            "PERSONA_FILE": os.path.join(tempfile.gettempdir(), "kai_phased_none.json"),
        }
        with mock.patch.dict(os.environ, base, clear=True):
            self.assertIsNone(C.Config().app_config.echo_tail_ms)
        with mock.patch.dict(os.environ, dict(base, ECHO_TAIL_MS="350"), clear=True):
            self.assertEqual(C.Config().app_config.echo_tail_ms, 350)


if __name__ == "__main__":
    unittest.main()
