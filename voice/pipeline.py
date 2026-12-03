"""Hands-free voice pipeline connecting wake word, VAD recording, STT, chat, TTS, and playback."""

from __future__ import annotations

import queue
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from voice.audio import MIC_LOCK, _import_sounddevice, describe_mic_device, parse_device_setting
from voice.interfaces import (
    AudioPlayer,
    AudioRecorder,
    STTEngine,
    TTSEngine,
    WakeWordDetector,
)
from voice.state import VoiceState, VoiceStateMachine
from voice.tts import SentenceBuffer, clean_text_for_speech

ConfirmHandler = Callable[[str], bool]
TranscriptCallback = Callable[[str, str], None]  # (speaker: "user"|"assistant"|"system", text: str)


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
        assistant_lock: Optional[threading.Lock] = None,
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
        self._assistant_lock = assistant_lock

        self._stop_loop = threading.Event()
        self._turn_cancel = threading.Event()
        self._speech_stop = threading.Event()
        self._wake_paused = threading.Event()
        self._wake_stream_idle = threading.Event()
        self._wake_stream_idle.set()
        self._thread: Optional[threading.Thread] = None
        self._turn_lock = threading.Lock()

    @property
    def state(self) -> VoiceState:
        return self.state_machine.state

    def _emit_transcript(self, role: str, text: str) -> None:
        if self.on_transcript and text:
            try:
                self.on_transcript(role, text)
            except Exception:
                pass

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

    def speak_text(self, text: str) -> None:
        """Speak a standalone notice (e.g. a fired reminder) under half-duplex rules."""
        cleaned = clean_text_for_speech(text)
        if not cleaned or self._stop_loop.is_set() or self.state_machine.muted:
            return
        with self._turn_lock:
            if self._stop_loop.is_set() or self.state_machine.muted:
                return
            self._wake_paused.set()
            try:
                self._wake_stream_idle.wait(timeout=1.0)
                self._speech_stop.clear()
                if not self.state_machine.start_speaking():
                    return
                try:
                    self._speak_sentence(cleaned)
                finally:
                    self.state_machine.finish_speaking()
                    self.wake_detector.reset()
            finally:
                self._wake_paused.clear()

    def _speak_sentence(self, sentence: str) -> None:
        cleaned = clean_text_for_speech(sentence)
        if not cleaned or self._speech_stop.is_set() or self.state_machine.muted:
            return
        try:
            self.tts.speak(cleaned, stop_event=self._speech_stop)
            return
        except NotImplementedError:
            pass
        audio, sr = self.tts.synthesize(cleaned)
        if audio is not None and len(audio) > 0 and not self._speech_stop.is_set():
            self.player.play(audio, sr, stop_event=self._speech_stop)

    def run_turn(self, pre_captured_audio: Any = None) -> Optional[str]:
        """Run one voice interaction: record -> STT -> chat (streaming TTS) -> idle."""
        with self._turn_lock:
            if not self.state_machine.can_listen():
                return None

            self._wake_paused.set()
            try:
                self._turn_cancel.clear()
                self._speech_stop.clear()

                if pre_captured_audio is None:
                    self._wake_stream_idle.wait(timeout=2.0)

                if not self.state_machine.start_listening():
                    return None

                try:
                    audio = pre_captured_audio
                    if audio is None:
                        audio = self.recorder.record_utterance(stop_event=self._turn_cancel)

                    if audio is None or self._turn_cancel.is_set() or self.state_machine.muted:
                        return None

                    if not self.state_machine.start_thinking():
                        return None

                    transcript = (self.stt.transcribe(audio, language=self.language) or "").strip()
                    if not transcript or self._turn_cancel.is_set() or self.state_machine.muted:
                        return None

                    self._emit_transcript("user", transcript)

                    # Voice stop command
                    if transcript.lower().strip(" .!?") in ("stop", "cancel", "quiet", "shut up"):
                        self.stop_speaking()
                        return ""

                    # Acquire shared assistant lock (e.g. KaiState.busy) so voice & web chat never race
                    acquired_assistant = False
                    if self._assistant_lock is not None:
                        while not self._turn_cancel.is_set() and not self.state_machine.muted:
                            if self._assistant_lock.acquire(timeout=0.05):
                                acquired_assistant = True
                                break
                        if not acquired_assistant:
                            return None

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
                            self._speak_sentence(item)

                    tts_thread = threading.Thread(target=_tts_worker, daemon=True, name="kai-voice-tts")
                    tts_thread.start()

                    def _on_token(piece: str) -> None:
                        nonlocal speaking_started
                        for sent in sent_buf.feed(piece):
                            if not speaking_started and not self.state_machine.muted:
                                speaking_started = True
                                self.state_machine.start_speaking()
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
                            )
                        finally:
                            self.assistant.confirm = prev_confirm
                            self.assistant.desktop_confirm = prev_desktop_confirm
                            if acquired_assistant and self._assistant_lock is not None:
                                self._assistant_lock.release()
                                acquired_assistant = False
                    finally:
                        tail = sent_buf.flush()
                        was_speaking = speaking_started
                        if not speaking_started and (tail or reply) and not self.state_machine.muted:
                            speaking_started = True
                            self.state_machine.start_speaking()
                        if tail:
                            for sent in tail:
                                sentence_q.put(sent)
                        elif reply and not was_speaking:
                            sentence_q.put(reply)
                        sentence_q.put(None)
                        tts_thread.join()

                    if reply:
                        self._emit_transcript("assistant", reply)
                    return reply
                finally:
                    self.state_machine.finish_speaking()
                    self.wake_detector.reset()
                    if not self._stop_loop.is_set() and not self.state_machine.muted:
                        time.sleep(0.15)
            finally:
                self._wake_paused.clear()

    def start(self) -> bool:
        """Start the continuous wake-word background loop using sounddevice."""
        if self._thread is not None and self._thread.is_alive():
            return True
        sd = _import_sounddevice()
        if sd is None:
            return False

        self._stop_loop.clear()
        print(f"[Voice] Wake-word loop using mic: {describe_mic_device(self.mic_device)}")

        def _loop() -> None:
            chunk_samples = 1280  # 80ms @ 16kHz (standard openWakeWord frame)
            while not self._stop_loop.is_set():
                if (
                    self._wake_paused.is_set()
                    or self.state_machine.state == VoiceState.SPEAKING
                    or not self.state_machine.can_listen()
                ):
                    time.sleep(0.05)
                    continue
                try:
                    with MIC_LOCK:
                        if (
                            self._stop_loop.is_set()
                            or self._wake_paused.is_set()
                            or self.state_machine.state == VoiceState.SPEAKING
                            or not self.state_machine.can_listen()
                        ):
                            continue
                        self._wake_stream_idle.clear()
                        try:
                            with sd.InputStream(
                                samplerate=16000,
                                channels=1,
                                dtype="int16",
                                blocksize=chunk_samples,
                                device=self.mic_device,
                            ) as stream:
                                while (
                                    not self._stop_loop.is_set()
                                    and not self._wake_paused.is_set()
                                    and self.state_machine.state != VoiceState.SPEAKING
                                    and self.state_machine.can_listen()
                                ):
                                    data, _overflow = stream.read(chunk_samples)
                                    if self.wake_detector.detect(data[:, 0]):
                                        break
                        finally:
                            self._wake_stream_idle.set()
                except Exception as exc:
                    print(f"[Voice] Wake stream error: {exc}")
                    time.sleep(0.5)
                    continue

                if (
                    not self._stop_loop.is_set()
                    and not self._wake_paused.is_set()
                    and self.state_machine.can_listen()
                ):
                    self.run_turn()

        self._thread = threading.Thread(target=_loop, daemon=True, name="kai-voice-loop")
        self._thread.start()
        return True

    def stop(self, timeout: float = 2.0) -> None:
        """Stop the background wake-word loop and active playback cleanly."""
        self._stop_loop.set()
        self.stop_speaking()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        if t is None or not t.is_alive():
            self._thread = None
