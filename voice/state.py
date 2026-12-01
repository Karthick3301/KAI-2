"""Thread-safe voice state machine supporting half-duplex, mute, and barge-in."""

from __future__ import annotations

import threading
from enum import Enum
from typing import Callable, Optional


class VoiceState(str, Enum):
    IDLE = "idle"
    LOADING = "loading"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    MUTED = "muted"


class VoiceStateMachine:
    """Manages transitions across idle, listening, thinking, speaking, and muted."""

    def __init__(
        self,
        barge_in: bool = False,
        on_change: Optional[Callable[[VoiceState], None]] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._state: VoiceState = VoiceState.IDLE
        self._barge_in: bool = bool(barge_in)
        self._on_change = on_change

    @property
    def state(self) -> VoiceState:
        with self._lock:
            return self._state

    @property
    def muted(self) -> bool:
        with self._lock:
            return self._state == VoiceState.MUTED

    @property
    def barge_in(self) -> bool:
        with self._lock:
            return self._barge_in

    @barge_in.setter
    def barge_in(self, value: bool) -> None:
        with self._lock:
            self._barge_in = bool(value)

    def _set_state(self, new_state: VoiceState) -> VoiceState:
        changed = False
        with self._lock:
            if self._state != new_state:
                self._state = new_state
                changed = True
            cb = self._on_change
        if changed and cb is not None:
            try:
                cb(new_state)
            except Exception:
                pass
        return new_state

    def can_listen(self) -> bool:
        """Return True if microphone / wake word listening is permitted right now."""
        with self._lock:
            if self._state in (VoiceState.MUTED, VoiceState.LOADING):
                return False
            if self._state == VoiceState.SPEAKING and not self._barge_in:
                return False
            return True

    def transition(self, target: VoiceState) -> VoiceState:
        """Transition to target state unless currently muted (use unmute() to leave MUTED)."""
        with self._lock:
            if self._state == VoiceState.MUTED and target != VoiceState.MUTED:
                return self._state
            return self._set_state(target)

    def start_listening(self) -> bool:
        """Enter LISTENING if allowed (not muted, and not speaking unless barge_in=True)."""
        with self._lock:
            if not self.can_listen():
                return False
            self._set_state(VoiceState.LISTENING)
            return True

    def start_thinking(self) -> bool:
        with self._lock:
            if self._state == VoiceState.MUTED:
                return False
            self._set_state(VoiceState.THINKING)
            return True

    def start_speaking(self) -> bool:
        with self._lock:
            if self._state == VoiceState.MUTED:
                return False
            self._set_state(VoiceState.SPEAKING)
            return True

    def finish_speaking(self) -> VoiceState:
        with self._lock:
            if self._state == VoiceState.MUTED:
                return VoiceState.MUTED
            return self._set_state(VoiceState.IDLE)

    def start_loading(self) -> bool:
        with self._lock:
            if self._state == VoiceState.MUTED:
                return False
            self._set_state(VoiceState.LOADING)
            return True

    def finish_loading(self) -> VoiceState:
        with self._lock:
            if self._state == VoiceState.MUTED:
                return VoiceState.MUTED
            if self._state == VoiceState.LOADING:
                return self._set_state(VoiceState.IDLE)
            return self._state

    def mute(self) -> VoiceState:
        """Immediately mute from any state."""
        return self._set_state(VoiceState.MUTED)

    def unmute(self) -> VoiceState:
        """Leave MUTED state and return to IDLE."""
        with self._lock:
            if self._state == VoiceState.MUTED:
                return self._set_state(VoiceState.IDLE)
            return self._state
