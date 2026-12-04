"""Unit tests for KAI's push-to-talk voice package: settings, STT, and recorder."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

import numpy as np

import kai.core.config as C
from voice import FakeSTTEngine, FasterWhisperSTT, PushToTalkRecorder, parse_device_setting


def make_config(**env):
    base = {
        "MODEL_PROVIDER": "ollama",
        "WORKSPACE_DIR": os.path.join(tempfile.gettempdir(), "kai_voice_cfg_ws"),
        "PERSONA_FILE": os.path.join(tempfile.gettempdir(), "kai_voice_cfg_none.json"),
    }
    base.update(env)
    with mock.patch.dict(os.environ, base, clear=True):
        return C.Config()


class VoiceSettingsTests(unittest.TestCase):
    def test_defaults_voice_settings(self):
        cfg = make_config().app_config
        self.assertEqual(cfg.whisper_model, "base")
        self.assertEqual(cfg.whisper_language, "en")
        self.assertEqual(cfg.mic_device, "")

    def test_custom_voice_settings(self):
        cfg = make_config(
            WHISPER_MODEL="small",
            WHISPER_LANGUAGE="en",
            MIC_DEVICE="2",
        ).app_config
        self.assertEqual(cfg.whisper_model, "small")
        self.assertEqual(cfg.whisper_language, "en")
        self.assertEqual(cfg.mic_device, "2")

    def test_invalid_whisper_model_falls_back_to_default(self):
        cfg = make_config(WHISPER_MODEL="large-v99").app_config
        self.assertEqual(cfg.whisper_model, "base")


class PushToTalkAndWhisperHintTests(unittest.TestCase):
    def test_parse_device_setting(self):
        self.assertIsNone(parse_device_setting(""))
        self.assertEqual(parse_device_setting("2"), 2)
        self.assertEqual(parse_device_setting("Microphone"), "Microphone")

    def test_missing_faster_whisper_prints_clear_message_without_crashing(self):
        import io
        from contextlib import redirect_stdout
        import voice.stt as stt_mod

        stt_mod._MISSING_FW_WARNED = False
        stt = FasterWhisperSTT(model_size="base", language="en")
        buf = io.StringIO()
        with mock.patch.dict("sys.modules", {"faster_whisper": None}), redirect_stdout(buf):
            res = stt.transcribe(np.zeros(1600, dtype=np.float32))
        self.assertEqual(res, "")
        self.assertIn("pip install faster-whisper", buf.getvalue())

    def test_fake_stt_records_prompt_hint(self):
        stt = FakeSTTEngine(["hello"])
        self.assertEqual(stt.transcribe("ignored", initial_prompt="Assistant name: KAI."), "hello")
        self.assertEqual(stt.seen_prompts, ["Assistant name: KAI."])

    def test_faster_whisper_passes_initial_prompt_hint(self):
        stt = FasterWhisperSTT(model_size="base", language="en")
        seen_kwargs = {}

        class FakeSeg:
            def __init__(self, text: str, no_speech_prob: float = 0.05) -> None:
                self.text = text
                self.no_speech_prob = no_speech_prob

        class FakeModel:
            def transcribe(self, arr, **kwargs):
                seen_kwargs.update(kwargs)
                return [FakeSeg("Hey KAI, what time is it?")], None

        stt._model = FakeModel()
        speech = np.full(3200, 0.1, dtype=np.float32)
        out = stt.transcribe(speech, language="en", initial_prompt="Assistant name: KAI.")
        self.assertEqual(out, "Hey KAI, what time is it?")
        self.assertEqual(seen_kwargs.get("initial_prompt"), "Assistant name: KAI.")

    def test_silent_and_noise_recordings_return_empty_and_never_echo_hint(self):
        stt = FasterWhisperSTT(model_size="base", language="en")

        class FakeSeg:
            def __init__(self, text: str, no_speech_prob: float = 0.05) -> None:
                self.text = text
                self.no_speech_prob = no_speech_prob

        calls = 0

        class FakeModel:
            def __init__(self, segments):
                self._segments = segments

            def transcribe(self, arr, **kwargs):
                nonlocal calls
                calls += 1
                return self._segments, None

        # 1. Pure silence and low-level noise never even reach Whisper
        stt._model = FakeModel([FakeSeg("Thank you.")])
        self.assertEqual(stt.transcribe(np.zeros(4800, dtype=np.float32), initial_prompt="Assistant name: KAI."), "")
        self.assertEqual(stt.transcribe(np.full(4800, 0.002, dtype=np.float32), initial_prompt="Assistant name: KAI."), "")
        self.assertEqual(stt.transcribe(np.full(800, 0.2, dtype=np.float32), initial_prompt="Assistant name: KAI."), "")
        self.assertEqual(calls, 0)

        # 2. Loud enough noise whose segments are marked no_speech_prob > 0.6 returns empty
        loud_noise = np.full(4800, 0.05, dtype=np.float32)
        stt._model = FakeModel([FakeSeg("Thank you for watching.", no_speech_prob=0.85)])
        self.assertEqual(stt.transcribe(loud_noise, initial_prompt="Assistant name: KAI."), "")

        # 3. Whisper echoing the initial_prompt hint returns empty
        stt._model = FakeModel([FakeSeg("Assistant name: KAI", no_speech_prob=0.1)])
        self.assertEqual(stt.transcribe(loud_noise, initial_prompt="Assistant name: KAI."), "")

    def test_push_to_talk_recorder_start_stop_and_silence_rejection(self):
        rec = PushToTalkRecorder(sample_rate=16000, frame_ms=30, max_duration_s=0.3, min_duration_s=0.1)

        # Missing sounddevice -> start() returns False cleanly
        with mock.patch("voice.audio._import_sounddevice", return_value=None):
            self.assertFalse(rec.start())
            self.assertFalse(rec.is_recording)

        captured_cb = {}

        class FakeStream:
            def __init__(self, **kwargs):
                captured_cb["fn"] = kwargs["callback"]
                self.started = False
                self.stopped = False
                self.closed = False

            def start(self):
                self.started = True

            def stop(self):
                self.stopped = True

            def close(self):
                self.closed = True

        fake_sd = mock.Mock()
        fake_sd.InputStream.side_effect = lambda **kw: FakeStream(**kw)
        fake_sd.query_devices.return_value = []
        fake_sd.default.device = (0, 0)

        with mock.patch("voice.audio._import_sounddevice", return_value=fake_sd):
            self.assertTrue(rec.start())
            self.assertTrue(rec.is_recording)
            # Double start is rejected while active
            self.assertFalse(rec.start())

            # Feed speech frames beyond max_duration_s (0.3s = 4800 samples at 16kHz)
            frame = np.full((480, 1), 0.1, dtype=np.float32)
            for _ in range(15):
                captured_cb["fn"](frame, 480, None, None)

            audio = rec.stop()
            self.assertFalse(rec.is_recording)
            self.assertIsNotNone(audio)
            self.assertEqual(len(audio), 4800)

            # Silent recording returns None from stop()
            self.assertTrue(rec.start())
            quiet = np.full((480, 1), 0.001, dtype=np.float32)
            for _ in range(6):
                captured_cb["fn"](quiet, 480, None, None)
            self.assertIsNone(rec.stop())

            # Cancel discards buffered audio
            self.assertTrue(rec.start())
            captured_cb["fn"](frame, 480, None, None)
            rec.cancel()
            self.assertFalse(rec.is_recording)
            self.assertIsNone(rec.stop())


if __name__ == "__main__":
    unittest.main()
