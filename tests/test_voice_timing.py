"""Tests for Phase A voice pipeline timing, JSONL logging, API exposure, and report script."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from kai.web.web_server import KaiState
from scripts.voice_timing_report import format_report, load_timing_entries, summarize_timings
from voice import (
    FakeAudioPlayer,
    FakeAudioRecorder,
    FakeSTTEngine,
    FakeTTSEngine,
    FakeWakeWordDetector,
)
from voice.pipeline import VoicePipeline


class _FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _TimedSTT(FakeSTTEngine):
    def __init__(self, clock: _FakeClock, delay_s: float, transcripts=None, model_size: str = "base") -> None:
        super().__init__(transcripts=transcripts)
        self._clock = clock
        self._delay_s = delay_s
        self.model_size = model_size

    def transcribe(self, audio, language: str = "en") -> str:
        self._clock.advance(self._delay_s)
        return super().transcribe(audio, language=language)


class _TimedAssistant:
    def __init__(self, clock: _FakeClock, first_token_delay_s: float, reply: str = "Hello world.") -> None:
        self._clock = clock
        self._delay_s = first_token_delay_s
        self._reply = reply
        self.app_config = SimpleNamespace(voice_enabled=False)

    def chat(self, message: str, on_token=None, is_cancelled=None) -> str:
        self._clock.advance(self._delay_s)
        if on_token:
            on_token(self._reply)
        return self._reply


class _TimedTTS(FakeTTSEngine):
    def __init__(self, clock: _FakeClock, synth_delay_s: float) -> None:
        super().__init__(sample_rate=22050)
        self._clock = clock
        self._delay_s = synth_delay_s

    def synthesize(self, text: str):
        self._clock.advance(self._delay_s)
        return super().synthesize(text)


class _TimedPlayer(FakeAudioPlayer):
    def __init__(self, clock: _FakeClock, start_delay_s: float) -> None:
        super().__init__()
        self._clock = clock
        self._delay_s = start_delay_s

    def play(self, audio, sample_rate: int, stop_event=None) -> None:
        # Note: pipeline marks playback_start right as play() is entered;
        # simulate any pre-play overhead before play() or verify >= 0.
        super().play(audio, sample_rate, stop_event=stop_event)


class VoiceTimingTests(unittest.TestCase):
    def test_turn_timing_with_fake_clock_and_no_transcript_in_log(self):
        clock = _FakeClock()
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "voice_timing.jsonl"
            audio = np.zeros(16000 * 2, dtype=np.float32)  # 2.0s @ 16kHz
            pipe = VoicePipeline(
                assistant=_TimedAssistant(clock, first_token_delay_s=1.8, reply="Secret assistant reply."),
                wake_detector=FakeWakeWordDetector(),
                recorder=FakeAudioRecorder([audio]),
                stt=_TimedSTT(clock, delay_s=1.2, transcripts=["Secret user phrase"], model_size="small"),
                tts=_TimedTTS(clock, synth_delay_s=0.4),
                player=_TimedPlayer(clock, start_delay_s=0.0),
                clock=clock,
                timing_log_path=log_path,
            )

            reply = pipe.run_turn()
            self.assertEqual(reply, "Secret assistant reply.")

            summary = pipe.get_timing_summary()
            last = summary["last_turn"]
            self.assertIsNotNone(last)
            self.assertAlmostEqual(last["stt_s"], 1.2, places=3)
            self.assertAlmostEqual(last["llm_first_token_s"], 1.8, places=3)
            self.assertAlmostEqual(last["tts_first_audio_s"], 0.4, places=3)
            self.assertAlmostEqual(last["playback_start_s"], 0.0, places=3)
            self.assertAlmostEqual(last["total_s"], 3.4, places=3)
            self.assertAlmostEqual(last["audio_s"], 2.0, places=3)
            self.assertEqual(last["whisper_model"], "small")

            raw = log_path.read_text(encoding="utf-8")
            self.assertNotIn("Secret user phrase", raw)
            self.assertNotIn("Secret assistant reply", raw)
            lines = [json.loads(line) for line in raw.splitlines() if line.strip()]
            self.assertEqual(len(lines), 1)
            self.assertEqual(lines[0]["whisper_model"], "small")

    def test_recent_turns_capped_at_20_while_log_keeps_all(self):
        clock = _FakeClock()
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "voice_timing.jsonl"
            utterances = [np.zeros(8000, dtype=np.float32) for _ in range(25)]
            transcripts = [f"Turn {i}" for i in range(25)]
            pipe = VoicePipeline(
                assistant=_TimedAssistant(clock, first_token_delay_s=0.5, reply="Okay."),
                wake_detector=FakeWakeWordDetector(),
                recorder=FakeAudioRecorder(utterances),
                stt=_TimedSTT(clock, delay_s=0.3, transcripts=transcripts, model_size="base"),
                tts=_TimedTTS(clock, synth_delay_s=0.2),
                player=FakeAudioPlayer(),
                clock=clock,
                timing_log_path=log_path,
            )
            for _ in range(25):
                pipe.run_turn()

            summary = pipe.get_timing_summary()
            self.assertEqual(len(summary["recent_turns"]), 20)
            self.assertIsNotNone(summary["last_turn"])
            entries = load_timing_entries(log_path)
            self.assertEqual(len(entries), 25)

            report_summary = summarize_timings(entries)
            self.assertEqual(report_summary["count"], 25)
            self.assertEqual(report_summary["slowest_stage"]["key"], "llm_first_token_s")
            text = format_report(report_summary, log_path)
            self.assertIn("25 turn(s)", text)
            self.assertIn("Slowest stage", text)

    def test_server_state_exposes_last_turn_and_recent_turns(self):
        clock = _FakeClock()
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "voice_timing.jsonl"
            assistant = _TimedAssistant(clock, first_token_delay_s=0.5, reply="Hi.")
            server_state = KaiState(assistant=assistant)
            off_state = server_state.get_voice_state()
            self.assertIsNone(off_state["last_turn"])
            self.assertEqual(off_state["recent_turns"], [])

            pipe = VoicePipeline(
                assistant=assistant,
                wake_detector=FakeWakeWordDetector(),
                recorder=FakeAudioRecorder([np.zeros(16000, dtype=np.float32)]),
                stt=_TimedSTT(clock, delay_s=0.25, transcripts=["hello"], model_size="base"),
                tts=_TimedTTS(clock, synth_delay_s=0.1),
                player=FakeAudioPlayer(),
                clock=clock,
                timing_log_path=log_path,
            )
            pipe.run_turn()
            server_state.voice_enabled = True
            server_state.voice_pipeline = pipe

            on_state = server_state.get_voice_state()
            self.assertIsNotNone(on_state["last_turn"])
            self.assertEqual(len(on_state["recent_turns"]), 1)
            self.assertAlmostEqual(on_state["last_turn"]["stt_s"], 0.25, places=3)

    def test_report_handles_missing_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist.jsonl"
            entries = load_timing_entries(missing)
            self.assertEqual(entries, [])
            summary = summarize_timings(entries)
            self.assertEqual(summary["count"], 0)
            self.assertIn("No voice timing entries", format_report(summary, missing))


if __name__ == "__main__":
    unittest.main()
