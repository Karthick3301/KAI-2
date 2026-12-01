"""Tests for Phase B: calibrated VAD, quiet normalization, ghost filtering, Whisper options, and preload."""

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
    VoiceState,
    VoiceStateMachine,
)
from voice.audio import EnergyVAD, normalize_quiet_audio
from voice.pipeline import VoicePipeline
from voice.stt import FasterWhisperSTT, filter_ghost_segments, is_ghost_segment


class _FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _DummyAssistant:
    def __init__(self) -> None:
        self.calls = []
        self.app_config = SimpleNamespace(voice_enabled=False)

    def chat(self, message: str, on_token=None, is_cancelled=None) -> str:
        self.calls.append(message)
        return "Okay."


class PhaseBConfigTests(unittest.TestCase):
    def test_phase_b_defaults_and_overrides(self):
        base = {
            "MODEL_PROVIDER": "ollama",
            "WORKSPACE_DIR": os.path.join(tempfile.gettempdir(), "kai_phaseb_ws"),
            "PERSONA_FILE": os.path.join(tempfile.gettempdir(), "kai_phaseb_none.json"),
        }
        with mock.patch.dict(os.environ, base, clear=True):
            cfg = C.Config().app_config
        self.assertEqual(cfg.vad_sensitivity, 2.5)
        self.assertEqual(cfg.vad_silence_ms, 900)
        self.assertEqual(cfg.whisper_beam_size, 5)
        self.assertIn("KAI", cfg.whisper_prompt)

        env = dict(base, VAD_SENSITIVITY="3.2", VAD_SILENCE_MS="750", WHISPER_BEAM_SIZE="3", WHISPER_PROMPT="KAI, HUD")
        with mock.patch.dict(os.environ, env, clear=True):
            cfg2 = C.Config().app_config
        self.assertEqual(cfg2.vad_sensitivity, 3.2)
        self.assertEqual(cfg2.vad_silence_ms, 750)
        self.assertEqual(cfg2.whisper_beam_size, 3)
        self.assertEqual(cfg2.whisper_prompt, "KAI, HUD")


class CalibratedVADTests(unittest.TestCase):
    def test_calibration_floor_and_noise_scaling(self):
        clock = _FakeClock(10.0)
        vad = EnergyVAD(sensitivity=2.5, min_floor=0.008, recalibrate_idle_s=300.0, clock=clock)
        self.assertTrue(vad.needs_recalibration())

        # Pure silence -> clamped to min_floor
        silence_frames = [np.zeros(vad.frame_samples, dtype=np.float32) for _ in range(10)]
        thresh = vad.calibrate_from_frames(silence_frames)
        self.assertAlmostEqual(thresh, 0.008, places=5)
        self.assertFalse(vad.needs_recalibration())

        # Idle recalibration triggers after 300s
        clock.advance(301.0)
        self.assertTrue(vad.needs_recalibration())

        # Steady noise at 0.01 RMS -> 0.01 * 2.5 = 0.025
        noise_frames = [np.full(vad.frame_samples, 0.01, dtype=np.float32) for _ in range(10)]
        thresh2 = vad.calibrate_from_frames(noise_frames)
        self.assertAlmostEqual(thresh2, 0.025, places=4)

    def test_vad_captures_tone_burst_and_stops_after_09s_silence(self):
        vad = EnergyVAD(silence_duration_s=0.9, energy_threshold=0.02, pre_roll_s=0.15)
        t = np.linspace(0, 0.03, vad.frame_samples, endpoint=False)
        tone_frame = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        quiet_frame = np.zeros(vad.frame_samples, dtype=np.float32)

        # 20 frames (0.6s) of tone, followed by 35 frames (1.05s) of silence
        frames = [quiet_frame] * 3 + [tone_frame] * 20 + [quiet_frame] * 35
        captured = vad.process_frames(frames)
        self.assertIsNotNone(captured)
        # Should stop around 0.9s (30 frames) of silence, not consume all 35
        self.assertLess(len(captured), len(frames) * vad.frame_samples)


class QuietNormalizationAndLowMicTests(unittest.TestCase):
    def test_normalize_quiet_audio_caps_gain_and_leaves_normal_alone(self):
        quiet = np.array([0.0, 0.02, -0.02], dtype=np.float32)
        norm = normalize_quiet_audio(quiet, quiet_peak_threshold=0.08, target_peak=0.5, max_gain=12.0)
        self.assertAlmostEqual(float(np.max(np.abs(norm))), 0.24, places=4)

        normal = np.array([0.0, 0.4, -0.4], dtype=np.float32)
        unchanged = normalize_quiet_audio(normal)
        self.assertTrue(np.allclose(normal, unchanged))

        silence = np.zeros(100, dtype=np.float32)
        self.assertTrue(np.allclose(silence, normalize_quiet_audio(silence)))

    def test_low_mic_warning_emitted_once_after_three_quiet_clips(self):
        events = []
        quiet_clip = np.full(8000, 0.005, dtype=np.float32)
        with tempfile.TemporaryDirectory() as tmp:
            pipe = VoicePipeline(
                assistant=_DummyAssistant(),
                wake_detector=FakeWakeWordDetector(),
                recorder=FakeAudioRecorder([quiet_clip, quiet_clip, quiet_clip, quiet_clip]),
                stt=FakeSTTEngine(["one", "two", "three", "four"]),
                tts=FakeTTSEngine(),
                player=FakeAudioPlayer(),
                on_transcript=lambda role, text: events.append((role, text)),
                timing_log_path=os.path.join(tmp, "timing.jsonl"),
            )
            for _ in range(4):
                pipe.run_turn()

        warnings = [text for role, text in events if role == "system" and "low" in text.lower()]
        self.assertEqual(len(warnings), 1)


class GhostFilterAndWhisperOptionsTests(unittest.TestCase):
    def test_ghost_filter_drops_hallucinations_and_low_confidence(self):
        self.assertTrue(is_ghost_segment(SimpleNamespace(text="", no_speech_prob=0.1, avg_logprob=-0.2)))
        self.assertTrue(is_ghost_segment(SimpleNamespace(text="Thank you.", no_speech_prob=0.2, avg_logprob=-0.3)))
        self.assertTrue(is_ghost_segment(SimpleNamespace(text="Thanks for watching.", no_speech_prob=0.1, avg_logprob=-0.2)))
        self.assertTrue(is_ghost_segment(SimpleNamespace(text="uhh", no_speech_prob=0.80, avg_logprob=-1.2)))
        self.assertTrue(is_ghost_segment(SimpleNamespace(text="maybe", no_speech_prob=0.92, avg_logprob=-0.4)))

        good = SimpleNamespace(text="Open the HUD.", no_speech_prob=0.05, avg_logprob=-0.25)
        bad = SimpleNamespace(text="Thank you.", no_speech_prob=0.2, avg_logprob=-0.3)
        self.assertEqual(filter_ghost_segments([bad, good]), "Open the HUD.")
        self.assertEqual(filter_ghost_segments([bad]), "")

    def test_faster_whisper_passes_options_and_never_sends_ghost_to_llm(self):
        seen_kwargs = {}

        class _FakeModel:
            def transcribe(self, arr, **kwargs):
                seen_kwargs.update(kwargs)
                return [SimpleNamespace(text="Thank you.", no_speech_prob=0.2, avg_logprob=-0.3)], None

        stt = FasterWhisperSTT(
            model_size="base",
            language="en",
            beam_size=5,
            initial_prompt="KAI, Karthick, HUD",
            vad_filter=True,
            condition_on_previous_text=False,
        )
        stt._model = _FakeModel()
        assistant = _DummyAssistant()
        with tempfile.TemporaryDirectory() as tmp:
            pipe = VoicePipeline(
                assistant=assistant,
                wake_detector=FakeWakeWordDetector(),
                recorder=FakeAudioRecorder([np.full(8000, 0.1, dtype=np.float32)]),
                stt=stt,
                tts=FakeTTSEngine(),
                player=FakeAudioPlayer(),
                timing_log_path=os.path.join(tmp, "timing.jsonl"),
            )
            result = pipe.run_turn()

        self.assertIsNone(result)
        self.assertEqual(assistant.calls, [])
        self.assertEqual(seen_kwargs["beam_size"], 5)
        self.assertTrue(seen_kwargs["vad_filter"])
        self.assertFalse(seen_kwargs["condition_on_previous_text"])
        self.assertEqual(seen_kwargs["initial_prompt"], "KAI, Karthick, HUD")


class PreloadAndLoadingStateTests(unittest.TestCase):
    def test_loading_state_blocks_listen_and_preload_returns_to_idle(self):
        sm = VoiceStateMachine()
        self.assertTrue(sm.start_loading())
        self.assertEqual(sm.state, VoiceState.LOADING)
        self.assertFalse(sm.can_listen())
        self.assertEqual(sm.finish_loading(), VoiceState.IDLE)
        self.assertTrue(sm.can_listen())

        preloaded = {"stt": False, "cal": False}

        class _PreloadSTT(FakeSTTEngine):
            def needs_preload(self) -> bool:
                return not preloaded["stt"]

            def preload(self) -> bool:
                preloaded["stt"] = True
                return True

        class _CalRecorder(FakeAudioRecorder):
            def calibrate(self, duration_s: float = 0.7):
                preloaded["cal"] = True
                return 0.01

        with tempfile.TemporaryDirectory() as tmp:
            pipe = VoicePipeline(
                assistant=_DummyAssistant(),
                wake_detector=FakeWakeWordDetector(),
                recorder=_CalRecorder(),
                stt=_PreloadSTT(),
                tts=FakeTTSEngine(),
                player=FakeAudioPlayer(),
                state_machine=sm,
                timing_log_path=os.path.join(tmp, "timing.jsonl"),
            )
            pipe.preload()

        self.assertTrue(preloaded["stt"])
        self.assertTrue(preloaded["cal"])
        self.assertEqual(sm.state, VoiceState.IDLE)


if __name__ == "__main__":
    unittest.main()
