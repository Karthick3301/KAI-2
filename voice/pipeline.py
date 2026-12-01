"""Hands-free voice pipeline connecting wake word, VAD recording, STT, chat, TTS, and playback."""

from __future__ import annotations

import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from kai.paths import VOICE_TIMING_LOG_FILE
from voice.audio import _import_sounddevice, audio_peak, compute_rms, parse_device_setting
from voice.interfaces import (
    AudioPlayer,
    AudioRecorder,
    STTEngine,
    TTSEngine,
    WakeWordDetector,
)
from voice.state import VoiceState, VoiceStateMachine
from voice.timing import TurnTimer, VoiceTimingStore
from voice.tts import SentenceBuffer, clean_text_for_speech

ConfirmHandler = Callable[[str], bool]
TranscriptCallback = Callable[[str, str], None]  # (speaker: "user"|"assistant"|"system", text: str)


def _audio_duration_s(audio: Any, sample_rate: int = 16000) -> float:
    """Estimate captured audio duration in seconds without touching audio content."""
    if audio is None or sample_rate <= 0:
        return 0.0
    if isinstance(audio, (bytes, bytearray)):
        return len(audio) / (2.0 * sample_rate)
    if isinstance(audio, str):
        return 0.0
    try:
        return len(audio) / float(sample_rate)
    except TypeError:
        return 0.0


class VoicePipeline:
    """Coordinates the full local voice loop with half-duplex safety and immediate mute/stop."""

    def __init__(
        self,
        assistant: Any,
        wake_detector: WakeWordDetector,
        recorder: AudioRecorder,
        stt: STTEngine,
        tts: TTSEngine,
        player: AudioPlayer,
        state_machine: Optional[VoiceStateMachine] = None,
        language: str = "en",
        mic_device: str = "",
        on_transcript: Optional[TranscriptCallback] = None,
        confirm_handler: Optional[ConfirmHandler] = None,
        clock: Callable[[], float] = time.perf_counter,
        timing_log_path: str | Path = VOICE_TIMING_LOG_FILE,
        echo_tail_ms: Optional[int] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        ptt_mode: bool = False,
    ) -> None:
        self.assistant = assistant
        self.wake_detector = wake_detector
        self.recorder = recorder
        self.stt = stt
        self.tts = tts
        self.player = player
        self.state_machine = state_machine or VoiceStateMachine(barge_in=False)
        self.language = language or "en"
        self.mic_device = parse_device_setting(mic_device)
        self.on_transcript = on_transcript
        # Safety: confirm-risk tools NEVER accept spoken confirmation.
        # Only use an explicit typed/button handler if provided; otherwise fail closed.
        self.confirm_handler: ConfirmHandler = confirm_handler or (lambda _msg: False)
        self._clock = clock
        self.timing_store = VoiceTimingStore(log_path=timing_log_path)
        self.echo_tail_ms = echo_tail_ms
        self._sleep = sleep_fn
        self.ptt_mode = bool(ptt_mode)

        self._stop_loop = threading.Event()
        self._turn_cancel = threading.Event()
        self._speech_stop = threading.Event()
        self._manual_trigger = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._turn_lock = threading.Lock()
        self._low_mic_streak: int = 0
        self._low_mic_warned: bool = False
        self.barge_in_margin: float = 2.0
        self.barge_in_frames: int = 3
        self._barge_in_triggered: bool = False

    @property
    def state(self) -> VoiceState:
        return self.state_machine.state

    def _emit_transcript(self, role: str, text: str) -> None:
        if self.on_transcript and text:
            try:
                self.on_transcript(role, text)
            except Exception:
                pass

    def trigger_listen_once(self) -> None:
        """Interrupt wake-word wait so the loop immediately starts a spoken turn."""
        self._manual_trigger.set()

    def stop_speaking(self) -> None:
        """Stop TTS playback immediately without muting the mic."""
        self._speech_stop.set()
        self._turn_cancel.set()
        self.player.stop()

    def mute(self) -> VoiceState:
        """Immediately mute all listening and stop active playback."""
        self._turn_cancel.set()
        self._speech_stop.set()
        self.player.stop()
        return self.state_machine.mute()

    def unmute(self) -> VoiceState:
        """Resume from muted state back to idle."""
        self._turn_cancel.clear()
        self._speech_stop.clear()
        return self.state_machine.unmute()

    def _apply_echo_tail(self) -> None:
        """Keep mic gated briefly after playback so speaker tail is not re-captured."""
        if self._turn_cancel.is_set() or self.state_machine.muted:
            return
        if self.echo_tail_ms is not None:
            tail_ms = max(0, int(self.echo_tail_ms))
        else:
            lat_ms = float(getattr(self.player, "output_latency_ms", 0.0) or 0.0)
            tail_ms = int(round(lat_ms)) + 250
        if tail_ms > 0:
            self._sleep(tail_ms / 1000.0)
        flush_fn = getattr(self.recorder, "flush", None)
        if callable(flush_fn):
            flush_fn()

    def speak_text(self, text: str) -> None:
        """Speak a standalone notice (e.g. a fired reminder) under half-duplex rules."""
        cleaned = clean_text_for_speech(text)
        if not cleaned or self.state_machine.muted:
            return
        self._speech_stop.clear()
        if not self.state_machine.start_speaking():
            return
        try:
            self._speak_sentence(cleaned)
        finally:
            self._apply_echo_tail()
            self.state_machine.finish_speaking()
            self.wake_detector.reset()

    def _speak_sentence(self, sentence: str, timer: Optional[TurnTimer] = None) -> None:
        cleaned = clean_text_for_speech(sentence)
        if not cleaned or self._speech_stop.is_set() or self.state_machine.muted:
            return
        if type(self.tts).speak is not TTSEngine.speak:
            try:
                if timer is not None:
                    timer.mark_first_audio()
                    timer.mark_playback_start()
                self.tts.speak(cleaned, stop_event=self._speech_stop)
                return
            except NotImplementedError:
                pass
        audio, sr = self.tts.synthesize(cleaned)
        if audio is not None and len(audio) > 0 and not self._speech_stop.is_set():
            if timer is not None:
                timer.mark_first_audio()
                timer.mark_playback_start()
            self.player.play(audio, sr, stop_event=self._speech_stop)

    def should_barge_in(self, mic_rms: float) -> bool:
        """Return True when mic RMS exceeds both VAD floor and recent playback RMS by a margin."""
        vad_thresh = float(getattr(getattr(self.recorder, "vad", None), "energy_threshold", 0.015) or 0.015)
        playback_rms = float(getattr(self.player, "recent_playback_rms", 0.0) or 0.0)
        required = max(vad_thresh, playback_rms * self.barge_in_margin)
        return float(mic_rms) >= required

    def process_barge_in_frames(self, frames: Any, stop_event: Optional[threading.Event] = None) -> bool:
        """Monitor frames for sustained speech louder than playback; triggers stop_speaking() on hit."""
        consec = 0
        for frame in frames:
            if stop_event is not None and stop_event.is_set():
                return False
            if self.should_barge_in(compute_rms(frame)):
                consec += 1
                if consec >= self.barge_in_frames:
                    self._barge_in_triggered = True
                    self.stop_speaking()
                    return True
            else:
                consec = 0
        return False

    def _start_barge_in_monitor(self, monitor_stop: threading.Event) -> Optional[threading.Thread]:
        if not self.state_machine.barge_in:
            return None
        sd = _import_sounddevice()
        if sd is None:
            return None

        def _monitor() -> None:
            mic_dev = getattr(self.recorder, "device", self.mic_device)
            frame_samples = 480  # 30ms @ 16kHz
            try:
                with sd.InputStream(
                    samplerate=16000,
                    channels=1,
                    dtype="float32",
                    blocksize=frame_samples,
                    device=mic_dev,
                ) as stream:
                    def _iter():
                        while not monitor_stop.is_set() and not self._speech_stop.is_set():
                            data, _ov = stream.read(frame_samples)
                            yield data[:, 0]

                    self.process_barge_in_frames(_iter(), stop_event=monitor_stop)
            except Exception:
                pass

        t = threading.Thread(target=_monitor, daemon=True, name="kai-barge-in")
        t.start()
        return t

    def get_timing_summary(self) -> Dict[str, Any]:
        """Return last turn and recent turns (up to 20) for API exposure."""
        return {
            "last_turn": self.timing_store.last_turn(),
            "recent_turns": self.timing_store.recent_turns(),
        }

    def run_turn(self, pre_captured_audio: Any = None) -> Optional[str]:
        """Run one voice interaction: record -> STT -> chat (streaming TTS) -> idle."""
        with self._turn_lock:
            if not self.state_machine.can_listen():
                return None

            self._turn_cancel.clear()
            self._speech_stop.clear()

            if not self.state_machine.start_listening():
                return None

            audio = pre_captured_audio
            if audio is None:
                audio = self.recorder.record_utterance(stop_event=self._turn_cancel)

            if audio is None or self._turn_cancel.is_set() or self.state_machine.muted:
                self.state_machine.finish_speaking()
                return None

            peak = audio_peak(audio)
            if 0.0 < peak < 0.03:
                self._low_mic_streak += 1
                if self._low_mic_streak >= 3 and not self._low_mic_warned:
                    self._low_mic_warned = True
                    self._emit_transcript(
                        "system",
                        "Microphone input level is consistently very low — check your mic gain or selected device.",
                    )
            elif peak >= 0.03:
                self._low_mic_streak = 0

            timer = TurnTimer(clock=self._clock)
            timer.mark_end_of_speech()

            if not self.state_machine.start_thinking():
                return None

            transcript = (self.stt.transcribe(audio, language=self.language) or "").strip()
            timer.mark_transcript()
            if not transcript or self._turn_cancel.is_set() or self.state_machine.muted:
                self.state_machine.finish_speaking()
                return None

            self._emit_transcript("user", transcript)

            # Voice stop command
            if transcript.lower().strip(" .!?") in ("stop", "cancel", "quiet", "shut up"):
                self.stop_speaking()
                self.state_machine.finish_speaking()
                return ""

            # Stream assistant reply sentence-by-sentence into TTS worker
            sentence_q: queue.Queue[Optional[str]] = queue.Queue()
            sent_buf = SentenceBuffer()
            speaking_started = False

            def _tts_worker() -> None:
                while True:
                    item = sentence_q.get()
                    if item is None:
                        break
                    if self._speech_stop.is_set() or self.state_machine.muted:
                        continue
                    self._speak_sentence(item, timer=timer)

            tts_thread = threading.Thread(target=_tts_worker, daemon=True, name="kai-voice-tts")
            tts_thread.start()
            self._barge_in_triggered = False
            barge_monitor_stop = threading.Event()
            barge_thread: Optional[threading.Thread] = None

            def _on_token(piece: str) -> None:
                nonlocal speaking_started, barge_thread
                if piece:
                    timer.mark_first_token()
                for sent in sent_buf.feed(piece):
                    if not speaking_started and not self.state_machine.muted:
                        speaking_started = True
                        self.state_machine.start_speaking()
                        barge_thread = self._start_barge_in_monitor(barge_monitor_stop)
                    sentence_q.put(sent)

            prev_confirm = getattr(self.assistant, "confirm", None)
            prev_desktop_confirm = getattr(self.assistant, "desktop_confirm", None)
            # Safety: confirm-risk tools never accept spoken approval
            self.assistant.confirm = self.confirm_handler
            self.assistant.desktop_confirm = self.confirm_handler
            reply = ""
            try:
                try:
                    reply = self.assistant.chat(
                        transcript,
                        on_token=_on_token,
                        is_cancelled=lambda: self._turn_cancel.is_set() or self.state_machine.muted,
                        voice_mode=True,
                    )
                except TypeError:
                    reply = self.assistant.chat(
                        transcript,
                        on_token=_on_token,
                        is_cancelled=lambda: self._turn_cancel.is_set() or self.state_machine.muted,
                    )
                if reply:
                    timer.mark_first_token()
            finally:
                self.assistant.confirm = prev_confirm
                self.assistant.desktop_confirm = prev_desktop_confirm
                tail = sent_buf.flush()
                if not speaking_started and (tail or reply) and not self.state_machine.muted:
                    speaking_started = True
                    self.state_machine.start_speaking()
                    barge_thread = self._start_barge_in_monitor(barge_monitor_stop)
                if tail:
                    for sent in tail:
                        sentence_q.put(sent)
                elif reply and not speaking_started:
                    sentence_q.put(reply)
                sentence_q.put(None)
                tts_thread.join()
                barge_monitor_stop.set()
                if barge_thread is not None and barge_thread.is_alive():
                    barge_thread.join(timeout=0.5)

            sample_rate = getattr(getattr(self.recorder, "vad", None), "sample_rate", 16000)
            whisper_model = str(getattr(self.stt, "model_size", "unknown"))
            record = timer.build_record(
                audio_s=_audio_duration_s(audio, sample_rate=sample_rate),
                whisper_model=whisper_model,
            )
            if record is not None:
                self.timing_store.record(record)

            if reply:
                self._emit_transcript("assistant", reply)
            if self._barge_in_triggered and not self.state_machine.muted:
                self._turn_cancel.clear()
                self._speech_stop.clear()
                self.state_machine.finish_speaking()
                self.wake_detector.reset()
                return reply
            if speaking_started:
                self._apply_echo_tail()
            self.state_machine.finish_speaking()
            self.wake_detector.reset()
            return reply

    def preload(self) -> None:
        """Load STT model, calibrate ambient VAD, and warm up Piper + Ollama in background."""
        self.state_machine.start_loading()
        try:
            preload_fn = getattr(self.stt, "preload", None)
            if callable(preload_fn):
                preload_fn()
            calibrate_fn = getattr(self.recorder, "calibrate", None)
            if callable(calibrate_fn):
                calibrate_fn(0.7)
            tts_warmup = getattr(self.tts, "warmup", None)
            if callable(tts_warmup):
                tts_warmup()
            llm_warmup = getattr(self.assistant, "warmup_voice", None)
            if callable(llm_warmup):
                llm_warmup()
        finally:
            self.state_machine.finish_loading()

    def start(self) -> bool:
        """Start the continuous wake-word background loop using sounddevice."""
        if self._thread is not None and self._thread.is_alive():
            return True
        sd = _import_sounddevice()
        if sd is None:
            return False

        self._stop_loop.clear()
        needs_preload = bool(
            callable(getattr(self.stt, "needs_preload", None)) and self.stt.needs_preload()
        )
        if needs_preload:
            self.state_machine.start_loading()

        def _loop() -> None:
            if needs_preload and not self._stop_loop.is_set():
                self.preload()
            chunk_samples = 1280  # 80ms @ 16kHz (standard openWakeWord frame)
            while not self._stop_loop.is_set():
                if not self.state_machine.can_listen():
                    time.sleep(0.1)
                    continue
                if self.ptt_mode:
                    self._manual_trigger.wait(timeout=0.2)
                else:
                    try:
                        mic_dev = getattr(self.recorder, "device", self.mic_device)
                        with sd.InputStream(
                            samplerate=16000,
                            channels=1,
                            dtype="int16",
                            blocksize=chunk_samples,
                            device=mic_dev,
                        ) as stream:
                            while (
                                not self._stop_loop.is_set()
                                and self.state_machine.can_listen()
                                and not self.ptt_mode
                            ):
                                if self._manual_trigger.is_set():
                                    break
                                data, _overflow = stream.read(chunk_samples)
                                if self._manual_trigger.is_set() or self.wake_detector.detect(data[:, 0]):
                                    break
                    except Exception as exc:
                        print(f"[Voice] Wake stream error: {exc}")
                        time.sleep(0.5)
                        continue

                manual = self._manual_trigger.is_set()
                if manual:
                    self._manual_trigger.clear()
                if self.ptt_mode and not manual:
                    continue
                if not self._stop_loop.is_set() and self.state_machine.can_listen():
                    self.run_turn()
                    while (
                        self._barge_in_triggered
                        and not self._stop_loop.is_set()
                        and self.state_machine.can_listen()
                    ):
                        self._barge_in_triggered = False
                        self.run_turn()

        self._thread = threading.Thread(target=_loop, daemon=True, name="kai-voice-loop")
        self._thread.start()
        return True

    def stop(self, timeout: float = 2.0) -> None:
        """Stop the background wake-word loop and active playback cleanly."""
        self._stop_loop.set()
        self.stop_speaking()
        close_fn = getattr(self.player, "close", None)
        if callable(close_fn):
            close_fn()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        self._thread = None
