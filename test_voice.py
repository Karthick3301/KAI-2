"""Unit tests for KAI's voice package: settings, state machine, fakes, and legacy exports."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

import config as C
from voice import (
    FakeAudioPlayer,
    FakeAudioRecorder,
    FakeSTTEngine,
    FakeTTSEngine,
    FakeWakeWordDetector,
    VoiceState,
    VoiceStateMachine,
    contains_wake_word,
)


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
    def test_defaults_voice_off_and_offline_engines(self):
        cfg = make_config().app_config
        self.assertFalse(cfg.voice_enabled)
        self.assertEqual(cfg.wake_model, "hey_jarvis")
        self.assertEqual(cfg.wake_sensitivity, 0.5)
        self.assertEqual(cfg.whisper_model, "base")
        self.assertEqual(cfg.whisper_language, "en")
        self.assertEqual(cfg.tts_engine, "piper")
        self.assertEqual(cfg.tts_voice, "")
        self.assertEqual(cfg.mic_device, "")
        self.assertEqual(cfg.speaker_device, "")
        self.assertFalse(cfg.barge_in)

    def test_custom_voice_settings_and_clamping(self):
        cfg = make_config(
            VOICE_ENABLED="true",
            WAKE_MODEL="alexa",
            WAKE_SENSITIVITY="1.8",
            WHISPER_MODEL="small",
            WHISPER_LANGUAGE="en",
            TTS_ENGINE="edge",
            TTS_VOICE="en-IN-NeerjaNeural",
            MIC_DEVICE="2",
            SPEAKER_DEVICE="3",
            BARGE_IN="on",
        ).app_config
        self.assertTrue(cfg.voice_enabled)
        self.assertEqual(cfg.wake_model, "alexa")
        self.assertEqual(cfg.wake_sensitivity, 1.0)
        self.assertEqual(cfg.whisper_model, "small")
        self.assertEqual(cfg.tts_engine, "edge")
        self.assertEqual(cfg.tts_voice, "en-IN-NeerjaNeural")
        self.assertEqual(cfg.mic_device, "2")
        self.assertEqual(cfg.speaker_device, "3")
        self.assertTrue(cfg.barge_in)

    def test_invalid_model_and_engine_fallback_to_defaults(self):
        cfg = make_config(
            WHISPER_MODEL="large-v99",
            TTS_ENGINE="nonexistent",
            WAKE_SENSITIVITY="-0.5",
        ).app_config
        self.assertEqual(cfg.whisper_model, "base")
        self.assertEqual(cfg.tts_engine, "piper")
        self.assertEqual(cfg.wake_sensitivity, 0.0)


class VoiceStateMachineTests(unittest.TestCase):
    def test_normal_lifecycle_idle_listening_thinking_speaking_idle(self):
        seen = []
        sm = VoiceStateMachine(barge_in=False, on_change=seen.append)
        self.assertEqual(sm.state, VoiceState.IDLE)
        self.assertTrue(sm.can_listen())

        self.assertTrue(sm.start_listening())
        self.assertEqual(sm.state, VoiceState.LISTENING)

        self.assertTrue(sm.start_thinking())
        self.assertEqual(sm.state, VoiceState.THINKING)

        self.assertTrue(sm.start_speaking())
        self.assertEqual(sm.state, VoiceState.SPEAKING)

        self.assertEqual(sm.finish_speaking(), VoiceState.IDLE)
        self.assertEqual(
            seen,
            [VoiceState.LISTENING, VoiceState.THINKING, VoiceState.SPEAKING, VoiceState.IDLE],
        )

    def test_half_duplex_blocks_listening_while_speaking_when_barge_in_off(self):
        sm = VoiceStateMachine(barge_in=False)
        sm.start_speaking()
        self.assertFalse(sm.can_listen())
        self.assertFalse(sm.start_listening())
        self.assertEqual(sm.state, VoiceState.SPEAKING)

    def test_barge_in_allows_listening_while_speaking(self):
        sm = VoiceStateMachine(barge_in=True)
        sm.start_speaking()
        self.assertTrue(sm.can_listen())
        self.assertTrue(sm.start_listening())
        self.assertEqual(sm.state, VoiceState.LISTENING)

    def test_mute_blocks_all_transitions_until_unmute(self):
        sm = VoiceStateMachine(barge_in=True)
        sm.start_listening()
        self.assertEqual(sm.mute(), VoiceState.MUTED)
        self.assertTrue(sm.muted)
        self.assertFalse(sm.can_listen())
        self.assertFalse(sm.start_listening())
        self.assertFalse(sm.start_thinking())
        self.assertFalse(sm.start_speaking())
        self.assertEqual(sm.transition(VoiceState.IDLE), VoiceState.MUTED)

        self.assertEqual(sm.unmute(), VoiceState.IDLE)
        self.assertFalse(sm.muted)
        self.assertTrue(sm.can_listen())


class VoiceFakesAndLegacyTests(unittest.TestCase):
    def test_fakes_roundtrip(self):
        wake = FakeWakeWordDetector([False, True])
        self.assertFalse(wake.detect(b"noise"))
        self.assertTrue(wake.detect(b"noise"))

        rec = FakeAudioRecorder([b"audio-clip"])
        clip = rec.record_utterance()
        self.assertEqual(clip, b"audio-clip")

        stt = FakeSTTEngine(["what time is it"])
        self.assertEqual(stt.transcribe(clip, language="en"), "what time is it")

        tts = FakeTTSEngine(sample_rate=22050)
        pcm, sr = tts.synthesize("It is 5 PM.")
        self.assertEqual(sr, 22050)
        self.assertEqual(tts.spoken_texts, ["It is 5 PM."])

        player = FakeAudioPlayer()
        player.play(pcm, sr)
        self.assertEqual(len(player.played), 1)
        player.stop()
        self.assertTrue(player.stopped)

    def test_legacy_exports_preserved(self):
        self.assertTrue(contains_wake_word("hey kai what time is it", "hey kai"))


if __name__ == "__main__":
    unittest.main()
