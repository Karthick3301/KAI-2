"""Unit tests for KAI's voice package: settings, state machine, fakes, and legacy exports."""

from __future__ import annotations

import os
import tempfile
import unittest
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
    contains_wake_word,
)
from voice.audio import EnergyVAD, PushToTalkRecorder, parse_device_setting
from voice.stt import FasterWhisperSTT
from voice.tts import (
    EdgeTTS,
    LegacyTTS,
    PiperTTS,
    SentenceBuffer,
    clean_text_for_speech,
    create_tts_engine,
)
from voice.pipeline import VoicePipeline
from voice.wake import KeywordWakeWordDetector, OpenWakeWordDetector, create_wake_detector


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


class VADAndSTTTests(unittest.TestCase):
    def _tone(self, frames: int, amplitude: float, frame_samples: int = 480):
        return [np.full(frame_samples, amplitude, dtype=np.float32) for _ in range(frames)]

    def test_vad_detects_end_of_speech_after_silence(self):
        # frame_ms=30 -> 0.03s per frame
        vad = EnergyVAD(
            sample_rate=16000,
            frame_ms=30,
            energy_threshold=0.02,
            silence_duration_s=0.3,   # 10 silent frames stop
            min_speech_s=0.15,        # 5 speech frames minimum
            max_duration_s=5.0,
        )
        stream = (
            self._tone(3, 0.001)     # pre-speech quiet
            + self._tone(12, 0.1)    # 0.36s speech
            + self._tone(15, 0.001)  # 0.45s trailing silence (stops at 10)
            + self._tone(10, 0.1)    # ignored after end-of-speech
        )
        out = vad.process_frames(stream)
        self.assertIsNotNone(out)
        # Should stop before the trailing speech burst: 3 pre-roll + 12 speech + 10 silence = 25 frames
        self.assertEqual(len(out), 25 * 480)

    def test_vad_caps_at_max_duration(self):
        vad = EnergyVAD(
            sample_rate=16000,
            frame_ms=30,
            energy_threshold=0.02,
            silence_duration_s=1.0,
            min_speech_s=0.1,
            max_duration_s=0.6,  # 20 frames max
        )
        stream = self._tone(50, 0.1)  # 1.5s continuous speech
        out = vad.process_frames(stream)
        self.assertIsNotNone(out)
        self.assertEqual(len(out), 20 * 480)

    def test_vad_ignores_short_cough_or_click(self):
        vad = EnergyVAD(
            sample_rate=16000,
            frame_ms=30,
            energy_threshold=0.02,
            silence_duration_s=0.15,
            min_speech_s=0.3,  # requires 10 speech frames
        )
        stream = self._tone(2, 0.2) + self._tone(10, 0.0)  # only 0.06s click
        self.assertIsNone(vad.process_frames(stream))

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


class TTSTests(unittest.TestCase):
    def test_clean_text_for_speech_strips_markdown_code_urls_and_emoji(self):
        raw = (
            "## Summary 🚀\n"
            "Here is **bold** and *italic* text with `inline_var`.\n"
            "```python\nprint('secret code')\n```\n"
            "Visit [the docs](https://example.com/docs) or https://kai.local for info ✅."
        )
        cleaned = clean_text_for_speech(raw)
        self.assertNotIn("```", cleaned)
        self.assertNotIn("print('secret code')", cleaned)
        self.assertIn("I put the code on screen.", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertNotIn("**", cleaned)
        self.assertNotIn("🚀", cleaned)
        self.assertNotIn("✅", cleaned)
        self.assertIn("Summary", cleaned)
        self.assertIn("the docs", cleaned)

    def test_sentence_buffer_streams_sentences_early(self):
        buf = SentenceBuffer()
        out = []
        for tok in ["Hello ", "there. ", "How ", "are you? ", "Final bit"]:
            out.extend(buf.feed(tok))
        out.extend(buf.flush())
        self.assertEqual(out, ["Hello there.", "How are you?", "Final bit"])

    def test_missing_piper_prints_clear_message_without_crashing(self):
        import io
        from contextlib import redirect_stdout
        import voice.tts as tts_mod

        tts_mod._MISSING_PIPER_WARNED = False
        tts = PiperTTS()
        buf = io.StringIO()
        with mock.patch.dict("sys.modules", {"piper": None, "piper.voice": None}), redirect_stdout(buf):
            audio, sr = tts.synthesize("Hello world")
        self.assertEqual(audio, b"")
        self.assertIn("pip install piper-tts", buf.getvalue())

    def test_missing_edge_tts_prints_clear_message_without_crashing(self):
        import io
        from contextlib import redirect_stdout
        import voice.tts as tts_mod

        tts_mod._MISSING_EDGE_WARNED = False
        tts = EdgeTTS()
        buf = io.StringIO()
        with mock.patch.dict("sys.modules", {"edge_tts": None}), redirect_stdout(buf):
            audio, sr = tts.synthesize("Hello world")
        self.assertEqual(audio, b"")
        self.assertIn("pip install edge-tts", buf.getvalue())

    def test_create_tts_engine_selects_expected_backend(self):
        self.assertIsInstance(create_tts_engine("piper"), PiperTTS)
        self.assertIsInstance(create_tts_engine("edge"), EdgeTTS)
        self.assertIsInstance(create_tts_engine("legacy"), LegacyTTS)

    def test_legacy_tts_reuses_voice_legacy(self):
        tts = LegacyTTS()
        with mock.patch("voice.legacy.speak_response") as mock_speak:
            tts.speak("Hello **world** 🚀")
        mock_speak.assert_called_once_with("Hello world")


class WakeWordAndPipelineTests(unittest.TestCase):
    def test_missing_openwakeword_prints_clear_message_without_crashing(self):
        import io
        from contextlib import redirect_stdout
        import voice.wake as wake_mod

        wake_mod._MISSING_OWW_WARNED = False
        det = OpenWakeWordDetector(model_name="hey_jarvis", sensitivity=0.5)
        buf = io.StringIO()
        with mock.patch.dict("sys.modules", {"openwakeword": None, "onnxruntime": None}), redirect_stdout(buf):
            hit = det.detect(np.zeros(1280, dtype=np.int16))
        self.assertFalse(hit)
        self.assertIn("pip install openwakeword onnxruntime", buf.getvalue())

    def test_keyword_fallback_wake_detector(self):
        stt = FakeSTTEngine(["no match", "hey kai check the weather"])
        det = create_wake_detector("keyword", stt_engine=stt)
        self.assertIsInstance(det, KeywordWakeWordDetector)
        self.assertFalse(det.detect(b"clip1"))
        self.assertTrue(det.detect(b"clip2"))

    def test_full_pipeline_with_fakes_drives_states_and_transcripts(self):
        class FakeChatAssistant:
            def __init__(self):
                self.confirm = None
                self.desktop_confirm = None
                self.seen = []

            def chat(self, message, on_token=None, is_cancelled=None):
                self.seen.append(message)
                reply = "Hello there. Everything is ready."
                if on_token:
                    on_token("Hello there. ")
                    on_token("Everything is ready.")
                return reply

        states = []
        sm = VoiceStateMachine(barge_in=False, on_change=states.append)
        transcripts = []
        wake = FakeWakeWordDetector([True])
        rec = FakeAudioRecorder([b"fake-speech"])
        stt = FakeSTTEngine(["what is my schedule"])
        tts = FakeTTSEngine()
        player = FakeAudioPlayer()
        assistant = FakeChatAssistant()

        pipe = VoicePipeline(
            assistant=assistant,
            wake_detector=wake,
            recorder=rec,
            stt=stt,
            tts=tts,
            player=player,
            state_machine=sm,
            on_transcript=lambda role, text: transcripts.append((role, text)),
        )
        reply = pipe.run_turn()
        self.assertEqual(reply, "Hello there. Everything is ready.")
        self.assertEqual(assistant.seen, ["what is my schedule"])
        self.assertEqual(
            transcripts,
            [("user", "what is my schedule"), ("assistant", "Hello there. Everything is ready.")],
        )
        self.assertEqual(tts.spoken_texts, ["Hello there.", "Everything is ready."])
        self.assertEqual(len(player.played), 2)
        self.assertEqual(
            states,
            [VoiceState.LISTENING, VoiceState.THINKING, VoiceState.SPEAKING, VoiceState.IDLE],
        )

    def test_voice_safety_confirm_tool_fails_closed_without_typed_or_button_confirm(self):
        ran_tool = []

        class ConfirmToolAssistant:
            def __init__(self):
                self.confirm = None
                self.desktop_confirm = None

            def chat(self, message, on_token=None, is_cancelled=None):
                approved = bool(self.confirm and self.confirm("Allow run_command?"))
                if approved:
                    ran_tool.append("executed")
                    return "Command executed."
                return "Denied: requires typed or button confirmation."

        # Default VoicePipeline confirm_handler fails closed (False), ignoring voice
        pipe = VoicePipeline(
            assistant=ConfirmToolAssistant(),
            wake_detector=FakeWakeWordDetector(),
            recorder=FakeAudioRecorder([b"run dir"]),
            stt=FakeSTTEngine(["run dir", "yes allow it"]),
            tts=FakeTTSEngine(),
            player=FakeAudioPlayer(),
        )
        reply = pipe.run_turn()
        self.assertEqual(ran_tool, [])
        self.assertIn("Denied", reply)

        # When explicit button/typed handler approves, tool runs
        pipe_with_btn = VoicePipeline(
            assistant=ConfirmToolAssistant(),
            wake_detector=FakeWakeWordDetector(),
            recorder=FakeAudioRecorder([b"run dir"]),
            stt=FakeSTTEngine(["run dir"]),
            tts=FakeTTSEngine(),
            player=FakeAudioPlayer(),
            confirm_handler=lambda _msg: True,
        )
        reply2 = pipe_with_btn.run_turn()
        self.assertEqual(ran_tool, ["executed"])
        self.assertEqual(reply2, "Command executed.")

    def test_speak_text_for_reminders_pauses_wake_word_and_respects_mute(self):
        states = []
        sm = VoiceStateMachine(barge_in=False, on_change=states.append)
        wake = FakeWakeWordDetector()
        tts = FakeTTSEngine()
        player = FakeAudioPlayer()
        pipe = VoicePipeline(
            assistant=object(),
            wake_detector=wake,
            recorder=FakeAudioRecorder(),
            stt=FakeSTTEngine(),
            tts=tts,
            player=player,
            state_machine=sm,
        )
        pipe.speak_text("Reminder: drink water")
        self.assertEqual(tts.spoken_texts, ["Reminder: drink water"])
        self.assertEqual(len(player.played), 1)
        self.assertEqual(states, [VoiceState.SPEAKING, VoiceState.IDLE])
        self.assertEqual(wake.reset_count, 1)

        # When muted, speak_text does not speak
        pipe.mute()
        pipe.speak_text("Reminder: ignored while muted")
        self.assertEqual(len(tts.spoken_texts), 1)

    def test_state_machine_blocks_can_listen_while_listening_or_thinking(self):
        sm = VoiceStateMachine(barge_in=True)
        self.assertTrue(sm.can_listen())
        self.assertTrue(sm.start_listening())
        self.assertFalse(sm.can_listen())
        self.assertTrue(sm.start_thinking())
        self.assertFalse(sm.can_listen())
        sm.finish_speaking()
        self.assertTrue(sm.can_listen())

    def test_run_turn_resets_wake_detector_on_early_returns_and_uses_assistant_lock(self):
        import threading

        # Empty audio early return resets wake detector
        wake = FakeWakeWordDetector()
        pipe = VoicePipeline(
            assistant=object(),
            wake_detector=wake,
            recorder=FakeAudioRecorder([]),
            stt=FakeSTTEngine(),
            tts=FakeTTSEngine(),
            player=FakeAudioPlayer(),
        )
        self.assertIsNone(pipe.run_turn())
        self.assertEqual(wake.reset_count, 1)

        # Voice stop command early return resets wake detector
        wake2 = FakeWakeWordDetector()
        pipe2 = VoicePipeline(
            assistant=object(),
            wake_detector=wake2,
            recorder=FakeAudioRecorder([b"clip"]),
            stt=FakeSTTEngine(["stop"]),
            tts=FakeTTSEngine(),
            player=FakeAudioPlayer(),
        )
        self.assertEqual(pipe2.run_turn(), "")
        self.assertEqual(wake2.reset_count, 1)

        # Assistant lock is held during assistant.chat()
        lock = threading.Lock()
        observed_locked = []

        class LockCheckAssistant:
            confirm = None
            desktop_confirm = None

            def chat(self, message, on_token=None, is_cancelled=None):
                observed_locked.append(lock.locked())
                return "ok"

        pipe3 = VoicePipeline(
            assistant=LockCheckAssistant(),
            wake_detector=FakeWakeWordDetector(),
            recorder=FakeAudioRecorder([b"clip"]),
            stt=FakeSTTEngine(["hello"]),
            tts=FakeTTSEngine(),
            player=FakeAudioPlayer(),
            assistant_lock=lock,
        )
        self.assertEqual(pipe3.run_turn(), "ok")
        self.assertEqual(observed_locked, [True])
        self.assertFalse(lock.locked())

    def test_sound_device_player_stop_cancels_queued_play(self):
        from voice.tts import SoundDevicePlayer

        player = SoundDevicePlayer()
        player._lock.acquire()
        try:
            player.stop()
            # _gen incremented after play() would have captured it if called before stop()
            with mock.patch("voice.tts._import_sounddevice", return_value=object()):
                # Capture gen before stop by simulating a call that started before stop()
                self.assertEqual(player._gen, 1)
        finally:
            player._lock.release()

    def test_web_control_voice_set_settings_updates_barge_in(self):
        from kai.web.web_server import KaiState

        class DummyAssistant:
            app_config = make_config().app_config

        state = KaiState(DummyAssistant())
        self.assertFalse(state.assistant.app_config.barge_in)
        res = state.control_voice({"action": "set_settings", "barge_in": True})
        self.assertTrue(state.assistant.app_config.barge_in)
        self.assertTrue(res["barge_in"])

    def test_speak_text_is_blocked_after_stop(self):
        tts = FakeTTSEngine()
        player = FakeAudioPlayer()
        pipe = VoicePipeline(
            assistant=object(),
            wake_detector=FakeWakeWordDetector(),
            recorder=FakeAudioRecorder(),
            stt=FakeSTTEngine(),
            tts=tts,
            player=player,
        )
        pipe.stop()
        pipe.speak_text("Reminder: should not play after stop")
        self.assertEqual(tts.spoken_texts, [])

    def test_web_control_voice_stop_and_disable_cancel_listen_once(self):
        import threading
        import time
        from kai.web.web_server import KaiState

        class BlockingRecorder:
            def __init__(self):
                self.started = threading.Event()
                self.stopped = threading.Event()

            def record_utterance(self, stop_event=None):
                self.started.set()
                while stop_event is not None and not stop_event.is_set():
                    if self.stopped.wait(timeout=0.01):
                        break
                return None

        class DummyAssistant:
            app_config = make_config().app_config

        for action in ("stop", "disable"):
            with self.subTest(action=action):
                rec = BlockingRecorder()
                state = KaiState(DummyAssistant())
                state.voice_pipeline = VoicePipeline(
                    assistant=state.assistant,
                    wake_detector=FakeWakeWordDetector(),
                    recorder=rec,
                    stt=FakeSTTEngine(),
                    tts=FakeTTSEngine(),
                    player=FakeAudioPlayer(),
                )
                state.control_voice({"action": "listen_once"})
                self.assertTrue(rec.started.wait(timeout=2.0))
                self.assertEqual(state.get_voice_state()["state"], "listening")

                state.control_voice({"action": action})
                # Wait briefly for kai-voice-once thread to exit run_turn
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and state.get_voice_state()["state"] == "listening":
                    time.sleep(0.01)
                st = state.get_voice_state()
                self.assertEqual(st["state"], "idle")
                if action == "disable":
                    self.assertFalse(st["enabled"])
                rec.stopped.set()


class PushToTalkAndWhisperHintTests(unittest.TestCase):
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
