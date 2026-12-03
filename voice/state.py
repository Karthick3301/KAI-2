"""Thread-safe voice state machine supporting half-duplex, mute, and barge-in."""

from __future__ import annotations

import threading
from enum import Enum
from typing import Callable, Optional


class VoiceState(str, Enum):
    IDLE = "idle"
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

    def _set_state_unlocked(self, new_state: VoiceState) -> tuple[VoiceState, bool, Optional[Callable[[VoiceState], None]]]:
        changed = False
        if self._state != new_state:
            self._state = new_state
            changed = True
        return new_state, changed, self._on_change

    @staticmethod
    def _notify_change(new_state: VoiceState, changed: bool, cb: Optional[Callable[[VoiceState], None]]) -> None:
        if changed and cb is not None:
            try:
                cb(new_state)
            except Exception:
                pass

    def _set_state(self, new_state: VoiceState) -> VoiceState:
        with self._lock:
            state, changed, cb = self._set_state_unlocked(new_state)
        self._notify_change(state, changed, cb)
        return state

    def can_listen(self) -> bool:
        """Return True if microphone / wake word listening is permitted right now."""
        with self._lock:
            if self._state in (VoiceState.MUTED, VoiceState.LISTENING, VoiceState.THINKING):
                return False
            if self._state == VoiceState.SPEAKING and not self._barge_in:
                return False
            return True

    def transition(self, target: VoiceState) -> VoiceState:
        """Transition to target state unless currently muted (use unmute() to leave MUTED)."""
        with self._lock:
            if self._state == VoiceState.MUTED and target != VoiceState.MUTED:
                return self._state
            state, changed, cb = self._set_state_unlocked(target)
        self._notify_change(state, changed, cb)
        return state

    def start_listening(self) -> bool:
        """Enter LISTENING if allowed (not muted, and not speaking unless barge_in=True)."""
        with self._lock:
            if not self.can_listen():
                return False
            state, changed, cb = self._set_state_unlocked(VoiceState.LISTENING)
        self._notify_change(state, changed, cb)
        return True

    def start_thinking(self) -> bool:
        with self._lock:
            if self._state == VoiceState.MUTED:
                return False
            state, changed, cb = self._set_state_unlocked(VoiceState.THINKING)
        self._notify_change(state, changed, cb)
        return True

    def start_speaking(self) -> bool:
        with self._lock:
            if self._state == VoiceState.MUTED:
                return False
            state, changed, cb = self._set_state_unlocked(VoiceState.SPEAKING)
        self._notify_change(state, changed, cb)
        return True

    def finish_speaking(self) -> VoiceState:
        with self._lock:
            if self._state == VoiceState.MUTED:
                return VoiceState.MUTED
            state, changed, cb = self._set_state_unlocked(VoiceState.IDLE)
        self._notify_change(state, changed, cb)
        return state

    def mute(self) -> VoiceState:
        """Immediately mute from any state."""
        return self._set_state(VoiceState.MUTED)

    def unmute(self) -> VoiceState:
        """Leave MUTED state and return to IDLE."""
        with self._lock:
            if self._state != VoiceState.MUTED:
                return self._state
            state, changed, cb = self._set_state_unlocked(VoiceState.IDLE)
        self._notify_change(state, changed, cb)
        return state
