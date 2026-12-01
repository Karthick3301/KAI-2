"""Tests for Phase C: sentence splitting, speech text cleanup, fades, resampling, and persistent player."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np

import kai.core.config as C
from voice.tts import (
    SentenceBuffer,
    SoundDevicePlayer,
    apply_fade,
    clean_text_for_speech,
    parse_pronunciations,
    resample_int16,
)


class _FakeOutputStream:
    opened_streams = []

    def __init__(self, samplerate: int, channels: int, dtype: str, device=None) -> None:
        self.samplerate = samplerate
        self.channels = channels
        self.dtype = dtype
        self.device = device
        self.written = []
        self.started = False
        self.closed = False
        _FakeOutputStream.opened_streams.append(self)

    def start(self) -> None:
        self.started = True

    def write(self, data) -> None:
        self.written.append(np.asarray(data, dtype=np.int16).copy())

    def stop(self) -> None:
        self.started = False

    def close(self) -> None:
        self.closed = True


class _FakeSoundDevice:
    def __init__(self, reject_rate=None, default_rate=44100) -> None:
        self.reject_rate = reject_rate
        self.default_rate = default_rate
        self.OutputStream = self._make_stream

    def _make_stream(self, samplerate: int, channels: int, dtype: str, device=None):
        if self.reject_rate is not None and samplerate == self.reject_rate:
            raise RuntimeError(f"Unsupported sample rate {samplerate}")
        return _FakeOutputStream(samplerate, channels, dtype, device=device)

    def query_devices(self, device=None, kind=None):
        return {"default_samplerate": self.default_rate}


class SentenceBufferPhaseCTests(unittest.TestCase):
    def test_does_not_split_on_abbreviations_or_decimals(self):
        buf = SentenceBuffer()
        text = "Dr. Smith and Mr. Lee measured 3.5 volts, e.g. yesterday. That worked!"
        out = []
        for ch in text:
            out.extend(buf.feed(ch))
        out.extend(buf.flush())
        self.assertEqual(
            out,
            [
                "Dr. Smith and Mr. Lee measured 3.5 volts, e.g. yesterday.",
                "That worked!",
            ],
        )

    def test_merges_short_fragments_after_first_sentence(self):
        buf = SentenceBuffer(first_min_chars=8, merge_min_chars=20)
        out = []
        out.extend(buf.feed("Hello there. "))  # 12 chars -> first sentence emitted early!
        self.assertEqual(out, ["Hello there."])
        out.extend(buf.feed("Yes. "))  # 4 chars (< 20) -> held
        self.assertEqual(out, ["Hello there."])
        out.extend(buf.feed("I can help with that right now. "))
        out.extend(buf.flush())
        self.assertEqual(out, ["Hello there.", "Yes. I can help with that right now."])


class TextCleanupPhaseCTests(unittest.TestCase):
    def test_strips_tables_bullets_and_replaces_kai(self):
        raw = (
            "Hello from KAI.\n"
            "| Name | Score |\n"
            "| --- | :---: |\n"
            "| Alpha | 10 |\n"
            "- First item\n"
            "- Second item\n"
        )
        cleaned = clean_text_for_speech(raw)
        self.assertNotIn("|", cleaned)
        self.assertNotIn("---", cleaned)
        self.assertIn("Kai", cleaned)
        self.assertNotIn("KAI", cleaned)
        self.assertIn("First item", cleaned)
        self.assertIn("Second item", cleaned)

    def test_custom_pronunciations_override(self):
        prons = parse_pronunciations("HUD=Hud,API=A P I")
        cleaned = clean_text_for_speech("Check KAI HUD API.", pronunciations=prons)
        self.assertEqual(cleaned, "Check Kai Hud A P I.")


class FadeAndResampleTests(unittest.TestCase):
    def test_apply_fade_smooths_edges_and_preserves_middle(self):
        tone = np.full(2205, 10000, dtype=np.int16)  # 100ms @ 22050Hz
        faded = apply_fade(tone, 22050, fade_ms=5.0)
        self.assertEqual(faded[0], 0)
        self.assertEqual(faded[-1], 0)
        self.assertEqual(faded[len(faded) // 2], 10000)

    def test_resample_only_when_rates_differ(self):
        arr = np.arange(100, dtype=np.int16)
        same = resample_int16(arr, 22050, 22050)
        self.assertEqual(len(same), 100)
        up = resample_int16(arr, 22050, 44100)
        self.assertEqual(len(up), 200)


class SoundDevicePlayerPhaseCTests(unittest.TestCase):
    def setUp(self) -> None:
        _FakeOutputStream.opened_streams.clear()

    def test_persistent_stream_reused_across_plays_and_real_rate_used(self):
        fake_sd = _FakeSoundDevice()
        player = SoundDevicePlayer(sentence_pause_ms=50)
        with mock.patch("voice.tts._import_sounddevice", return_value=fake_sd):
            pcm1 = np.full(2205, 5000, dtype=np.int16)
            pcm2 = np.full(2205, 6000, dtype=np.int16)
            player.play(pcm1, 22050)
            player.play(pcm2, 22050)
            player.close()

        self.assertEqual(len(_FakeOutputStream.opened_streams), 1)
        stream = _FakeOutputStream.opened_streams[0]
        self.assertEqual(stream.samplerate, 22050)
        self.assertTrue(stream.closed)
        self.assertGreaterEqual(len(stream.written), 2)

    def test_resamples_only_when_device_rejects_engine_rate(self):
        fake_sd = _FakeSoundDevice(reject_rate=22050, default_rate=44100)
        player = SoundDevicePlayer()
        with mock.patch("voice.tts._import_sounddevice", return_value=fake_sd):
            pcm = np.full(2205, 4000, dtype=np.int16)
            player.play(pcm, 22050)
            player.close()

        stream = _FakeOutputStream.opened_streams[0]
        self.assertEqual(stream.samplerate, 44100)
        total_samples = sum(len(w) for w in stream.written)
        self.assertEqual(total_samples, 4410)

    def test_stop_clears_queue_immediately(self):
        fake_sd = _FakeSoundDevice()
        player = SoundDevicePlayer()
        # Slow down write so stop() interrupts mid-playback
        orig_make = fake_sd._make_stream

        def _slow_stream(*args, **kwargs):
            s = orig_make(*args, **kwargs)
            orig_write = s.write

            def _slow_write(data):
                time.sleep(0.05)
                orig_write(data)

            s.write = _slow_write
            return s

        fake_sd.OutputStream = _slow_stream
        with mock.patch("voice.tts._import_sounddevice", return_value=fake_sd):
            long_pcm = np.full(22050 * 2, 3000, dtype=np.int16)  # 2 seconds = ~20 blocks
            t = threading.Thread(target=player.play, args=(long_pcm, 22050))
            t.start()
            time.sleep(0.06)
            player.stop()
            t.join(timeout=1.0)
            player.close()

        self.assertFalse(t.is_alive())
        stream = _FakeOutputStream.opened_streams[0]
        self.assertLess(len(stream.written), 10)


class PhaseCConfigTests(unittest.TestCase):
    def test_tts_rate_pause_and_pronunciations_config(self):
        base = {
            "MODEL_PROVIDER": "ollama",
            "WORKSPACE_DIR": os.path.join(tempfile.gettempdir(), "kai_phasec_ws"),
            "PERSONA_FILE": os.path.join(tempfile.gettempdir(), "kai_phasec_none.json"),
            "TTS_RATE": "1.2",
            "TTS_SENTENCE_PAUSE_MS": "150",
            "TTS_PRONUNCIATIONS": "KAI=Kai,HUD=Hud",
        }
        with mock.patch.dict(os.environ, base, clear=True):
            cfg = C.Config().app_config
        self.assertEqual(cfg.tts_rate, 1.2)
        self.assertEqual(cfg.tts_sentence_pause_ms, 150)
        self.assertEqual(cfg.tts_pronunciations, "KAI=Kai,HUD=Hud")


if __name__ == "__main__":
    unittest.main()
