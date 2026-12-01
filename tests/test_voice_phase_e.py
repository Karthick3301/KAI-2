"""Tests for Phase E: voice style prompt, voice model, Ollama keep_alive, warm-up, and fail-closed safety."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

import numpy as np

import kai.core.config as C
from kai.core.assistant import Assistant
from voice import (
    FakeAudioPlayer,
    FakeAudioRecorder,
    FakeSTTEngine,
    FakeTTSEngine,
    FakeWakeWordDetector,
    VoiceState,
    VoiceStateMachine,
)
from voice.pipeline import VoicePipeline


def _make_assistant(**env):
    with tempfile.TemporaryDirectory() as tmp:
        base = {
            "MODEL_PROVIDER": "ollama",
            "MODEL_NAME": "qwen2.5:7b",
            "CHAT_HISTORY_FILE": os.path.join(tmp, "history.jsonl"),
            "MEMORY_FILE": os.path.join(tmp, "memory.json"),
            "PERSONA_FILE": os.path.join(tmp, "persona.json"),
            "WORKSPACE_DIR": os.path.join(tmp, "ws"),
        }
        base.update(env)
        with mock.patch.dict(os.environ, base, clear=True):
            cfg = C.Config()
            return Assistant(cfg)


class VoiceStyleModelAndKeepAliveTests(unittest.TestCase):
    def test_voice_style_prompt_and_voice_model_applied_only_to_voice_turns(self):
        captured_payloads = []

        def _fake_request(method, url, json=None, timeout=120, stream=False, on_event=None):
            captured_payloads.append(json)

            class _Resp:
                encoding = "utf-8"

                def raise_for_status(self):
                    return None

                def json(self):
                    return {"message": {"role": "assistant", "content": "Short spoken reply."}}

            return _Resp()

        assistant = _make_assistant(VOICE_MODEL="qwen2.5:3b", OLLAMA_KEEP_ALIVE="45m")
        assistant.streaming = False

        with mock.patch("kai.core.assistant.request_with_retry", side_effect=_fake_request):
            # Typed chat turn
            assistant.chat("Explain Python", voice_mode=False)
            # Voice turn
            assistant.chat("Explain Python", voice_mode=True)
            # Another typed chat turn (must not leak voice style/model)
            assistant.chat("Explain Python again", voice_mode=False)

        self.assertEqual(len(captured_payloads), 3)
        typed1, voice_turn, typed2 = captured_payloads

        self.assertEqual(typed1["model"], "qwen2.5:7b")
        self.assertEqual(typed1["keep_alive"], "45m")
        self.assertNotIn("[Voice reply style]", typed1["messages"][0]["content"])

        self.assertEqual(voice_turn["model"], "qwen2.5:3b")
        self.assertEqual(voice_turn["keep_alive"], "45m")
        self.assertIn("[Voice reply style]", voice_turn["messages"][0]["content"])
        self.assertIn("one to three short spoken sentences", voice_turn["messages"][0]["content"])

        self.assertEqual(typed2["model"], "qwen2.5:7b")
        self.assertNotIn("[Voice reply style]", typed2["messages"][0]["content"])

    def test_warmup_voice_sends_keep_alive_ping(self):
        captured = []

        def _fake_request(method, url, json=None, timeout=30, stream=False, on_event=None):
            captured.append(json)

            class _Resp:
                def raise_for_status(self):
                    return None

            return _Resp()

        assistant = _make_assistant(VOICE_MODEL="qwen2.5:3b")
        with mock.patch("kai.core.assistant.request_with_retry", side_effect=_fake_request):
            assistant.warmup_voice()

        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["model"], "qwen2.5:3b")
        self.assertEqual(captured[0]["keep_alive"], "30m")
        self.assertEqual(captured[0]["options"]["num_predict"], 1)


class FailClosedAndWarmupPipelineTests(unittest.TestCase):
    def test_voice_mode_remains_fail_closed_and_preloads_warmups(self):
        seen = {"confirm": None, "desktop_confirm": None, "voice_mode": None, "tts_warm": False, "llm_warm": False}

        class _SafetyAssistant:
            confirm = lambda self, _m: True
            desktop_confirm = lambda self, _m: True

            def warmup_voice(self):
                seen["llm_warm"] = True

            def chat(self, msg, on_token=None, is_cancelled=None, voice_mode=False):
                seen["voice_mode"] = voice_mode
                seen["confirm"] = self.confirm("run?")
                seen["desktop_confirm"] = self.desktop_confirm("click?")
                return "Denied."

        class _WarmTTS(FakeTTSEngine):
            def warmup(self):
                seen["tts_warm"] = True
                return True

        with tempfile.TemporaryDirectory() as tmp:
            pipe = VoicePipeline(
                assistant=_SafetyAssistant(),
                wake_detector=FakeWakeWordDetector(),
                recorder=FakeAudioRecorder([np.full(8000, 0.1, dtype=np.float32)]),
                stt=FakeSTTEngine(["open notepad"]),
                tts=_WarmTTS(),
                player=FakeAudioPlayer(),
                timing_log_path=os.path.join(tmp, "timing.jsonl"),
            )
            pipe.preload()
            pipe.run_turn()

        self.assertTrue(seen["tts_warm"])
        self.assertTrue(seen["llm_warm"])
        self.assertTrue(seen["voice_mode"])
        self.assertFalse(seen["confirm"])
        self.assertFalse(seen["desktop_confirm"])

    def test_barge_in_state_transitions(self):
        sm_off = VoiceStateMachine(barge_in=False)
        sm_off.start_speaking()
        self.assertFalse(sm_off.can_listen())

        sm_on = VoiceStateMachine(barge_in=True)
        sm_on.start_speaking()
        self.assertTrue(sm_on.can_listen())
        self.assertTrue(sm_on.start_listening())
        self.assertEqual(sm_on.state, VoiceState.LISTENING)


if __name__ == "__main__":
    unittest.main()
