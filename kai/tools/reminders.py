"""
Reminders and recurring routines for KAI.
Provides time parsing, atomic persistence, and routine recurrence calculations.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from kai.paths import WORKSPACE_DIR

DEFAULT_WORKSPACE_DIR = str(WORKSPACE_DIR)
DEFAULT_DATA_FOLDER = "data"
DEFAULT_REMINDERS_FILENAME = "reminders.json"


def get_default_reminders_path(workspace_dir: str = DEFAULT_WORKSPACE_DIR) -> Path:
    """Return the default path to the reminders storage file under workspace data folder."""
    return Path(workspace_dir) / DEFAULT_DATA_FOLDER / DEFAULT_REMINDERS_FILENAME


def parse_time_of_day(time_str: str) -> Tuple[int, int]:
    """Parse a time string into (hour, minute) 24-hour tuple.
    
    Supports:
      - "18:30", "09:00", "9:15"
      - "18:30:00"
      - "9:00 AM", "9:00am", "9:00 PM", "9:00pm", "2:30pm"
      - "9am", "9pm"
    """
    cleaned = (time_str or "").strip().lower()
    if not cleaned:
        raise ValueError("Time string cannot be empty")

    # Match "9am", "9 pm", "12am", "12pm"
    match_hour_ampm = re.match(r"^(\d{1,2})\s*(am|pm)$", cleaned)
    if match_hour_ampm:
        h = int(match_hour_ampm.group(1))
        ampm = match_hour_ampm.group(2)
        if h < 1 or h > 12:
            raise ValueError(f"Invalid hour '{h}' in '{time_str}'")
        if ampm == "am":
            return (0 if h == 12 else h, 0)
        else:
            return (12 if h == 12 else h + 12, 0)

    # Match "HH:MM", "H:MM", "HH:MM:SS" with optional AM/PM
    match = re.match(r"^(\d{1,2}):(\d{2})(?::\d{2})?\s*(am|pm)?$", cleaned)
    if not match:
        raise ValueError(f"Unrecognized time format: '{time_str}'. Use HH:MM format (e.g. 18:30 or 09:00).")

    hour = int(match.group(1))
    minute = int(match.group(2))
    ampm = match.group(3)

    if minute < 0 or minute > 59:
        raise ValueError(f"Minute out of range (0-59): '{minute}' in '{time_str}'")

    if ampm:
        if hour < 1 or hour > 12:
            raise ValueError(f"Hour out of 12-hour range (1-12): '{hour}' in '{time_str}'")
        if ampm == "am":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
    else:
        if hour < 0 or hour > 23:
            raise ValueError(f"Hour out of 24-hour range (0-23): '{hour}' in '{time_str}'")

    return hour, minute


def _at_local_time(base: datetime, days: int, hour: int, minute: int, use_system_local: bool = False) -> datetime:
    """Build a timezone-aware datetime `days` from `base` at `hour:minute` preserving local DST rules."""
    target_date = base.date() + timedelta(days=days)
    naive = datetime(target_date.year, target_date.month, target_date.day, hour, minute)
    if use_system_local:
        return naive.astimezone()
    return naive.replace(tzinfo=base.tzinfo)


def parse_reminder_time(
    in_minutes: Optional[Union[int, float, str]] = None,
    time_str: Optional[str] = None,
    day: Optional[str] = None,
    now: Optional[datetime] = None,
) -> datetime:
    """Turn simple structured arguments into an absolute timezone-aware datetime.
    
    Args:
        in_minutes: Duration from now in minutes (e.g. 10 or "15").
        time_str: Local clock time (e.g. "18:30", "9:00", "2:30pm").
        day: Optional day indicator ("today", "tomorrow"). If None/today and the time
             has already passed today, it rolls over to tomorrow.
        now: Reference datetime. Defaults to current local timezone-aware datetime.
        
    Returns:
        Absolute datetime when reminder is due.
    """
    use_system_local = now is None or now.tzinfo is None
    if now is None:
        now = datetime.now().astimezone()
    elif now.tzinfo is None:
        now = now.astimezone()

    # Case 1: in_minutes relative offset
    if in_minutes is not None and str(in_minutes).strip() != "":
        try:
            mins = float(in_minutes)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"in_minutes must be a number, got '{in_minutes}'") from exc
        if mins <= 0:
            raise ValueError("in_minutes must be greater than 0")
        return now + timedelta(minutes=mins)

    # Case 2: time_str with optional day
    if not time_str or not str(time_str).strip():
        raise ValueError("Either in_minutes or time_str must be provided.")

    raw_time = str(time_str).strip()
    day_word = (day or "").strip().lower()

    # Forgiving extraction if user or LLM passed "tomorrow 9:00" or "today at 18:30" inside time_str
    if not day_word:
        m_day = re.search(r"\b(today|tomorrow)\b", raw_time, re.IGNORECASE)
        if m_day:
            day_word = m_day.group(1).lower()
            raw_time = re.sub(r"\b(today|tomorrow|at)\b", "", raw_time, flags=re.IGNORECASE).strip()

    hour, minute = parse_time_of_day(raw_time)

    if day_word == "tomorrow":
        target = _at_local_time(now, 1, hour, minute, use_system_local)
    elif day_word in ("today", ""):
        target = _at_local_time(now, 0, hour, minute, use_system_local)
        # If target is in the past relative to now, roll over to tomorrow
        if target <= now:
            target = _at_local_time(now, 1, hour, minute, use_system_local)
    else:
        raise ValueError(f"Unsupported day specifier: '{day}'. Use 'today' or 'tomorrow'.")

    return target


def next_routine_occurrence(
    time_str: str,
    frequency: str = "daily",
    now: Optional[datetime] = None,
) -> datetime:
    """Calculate the next upcoming datetime for a routine.
    
    Args:
        time_str: Time in "HH:MM" format.
        frequency: "daily" or "weekday".
        now: Reference datetime. Defaults to current local timezone-aware datetime.
    """
    use_system_local = now is None or now.tzinfo is None
    if now is None:
        now = datetime.now().astimezone()
    elif now.tzinfo is None:
        now = now.astimezone()

    hour, minute = parse_time_of_day(time_str)
    freq = (frequency or "daily").strip().lower()
    if freq not in ("daily", "weekday"):
        raise ValueError(f"Unsupported routine frequency '{frequency}'. Must be 'daily' or 'weekday'.")

    target_today = _at_local_time(now, 0, hour, minute, use_system_local)

    if freq == "daily":
        if target_today > now:
            return target_today
        return _at_local_time(now, 1, hour, minute, use_system_local)

    # Weekday schedule (Monday=0 ... Friday=4, Saturday=5, Sunday=6)
    if now.weekday() < 5 and target_today > now:
        return target_today

    # Look ahead 1 to 7 days for the next weekday
    for day_offset in range(1, 8):
        candidate = _at_local_time(now, day_offset, hour, minute, use_system_local)
        if candidate.weekday() < 5:
            return candidate

    return _at_local_time(now, 1, hour, minute, use_system_local)


@dataclass
class Reminder:
    id: str
    message: str
    due_at: str  # ISO 8601 string
    due_timestamp: float  # Unix epoch seconds for fast chronological sorting/checking
    created_at: float
    status: str = "pending"  # "pending", "fired", "missed", "deleted"
    routine_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Optional[Reminder]:
        try:
            return cls(
                id=str(data["id"]),
                message=str(data.get("message", "")),
                due_at=str(data["due_at"]),
                due_timestamp=float(data["due_timestamp"]),
                created_at=float(data.get("created_at", 0.0)),
                status=str(data.get("status", "pending")),
                routine_id=data.get("routine_id"),
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass
class Routine:
    id: str
    title: str
    time_str: str  # "HH:MM"
    frequency: str = "daily"  # "daily" | "weekday"
    enabled: bool = True
    created_at: float = field(default_factory=lambda: datetime.now().timestamp())
    last_run: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Optional[Routine]:
        try:
            return cls(
                id=str(data["id"]),
                title=str(data.get("title", "")),
                time_str=str(data.get("time_str", "09:00")),
                frequency=str(data.get("frequency", "daily")),
                enabled=bool(data.get("enabled", True)),
                created_at=float(data.get("created_at", 0.0)),
                last_run=float(data["last_run"]) if data.get("last_run") is not None else None,
            )
        except (KeyError, TypeError, ValueError):
            return None


class ReminderStore:
    """Thread-safe persistent storage for reminders and routines with atomic file writes."""

    def __init__(self, filepath: Union[str, Path]) -> None:
        self.path = Path(filepath)
        self._lock = threading.RLock()
        self.reminders: Dict[str, Reminder] = {}
        self.routines: Dict[str, Routine] = {}
        self.load()

    def load(self) -> None:
        """Load state from JSON. Handles missing or corrupted files gracefully."""
        with self._lock:
            self.reminders = {}
            self.routines = {}
            if not self.path.exists():
                return

            try:
                content = self.path.read_text(encoding="utf-8")
                if not content.strip():
                    return
                data = json.loads(content)
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                # Gracefully handle corrupted files by starting fresh
                return

            if isinstance(data, dict):
                raw_rems = data.get("reminders", [])
                if isinstance(raw_rems, list):
                    for item in raw_rems:
                        if isinstance(item, dict):
                            rem = Reminder.from_dict(item)
                            if rem:
                                self.reminders[rem.id] = rem

                raw_routs = data.get("routines", [])
                if isinstance(raw_routs, list):
                    for item in raw_routs:
                        if isinstance(item, dict):
                            rou = Routine.from_dict(item)
                            if rou:
                                self.routines[rou.id] = rou
            elif isinstance(data, list):
                # Backwards compatibility if stored as a bare list of reminders
                for item in data:
                    if isinstance(item, dict):
                        rem = Reminder.from_dict(item)
                        if rem:
                            self.reminders[rem.id] = rem

    def save(self) -> None:
        """Safely write state to a temporary file then atomically replace."""
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "version": 1,
                "reminders": [r.to_dict() for r in self.reminders.values()],
                "routines": [r.to_dict() for r in self.routines.values()],
            }

            # Write to temp file in the same directory to ensure same filesystem for atomic os.replace
            tmp_name = f"{self.path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}"
            tmp_path = self.path.parent / tmp_name

            try:
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, self.path)
            except Exception:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                raise

    # ---------- Reminder Management ----------
    def add_reminder(
        self,
        message: str,
        due: datetime,
        routine_id: Optional[str] = None,
        created_at: Optional[float] = None,
    ) -> Reminder:
        """Create and store a new reminder."""
        cleaned_msg = str(message or "").strip()
        if not cleaned_msg:
            raise ValueError("Reminder message cannot be empty")

        if due.tzinfo is None:
            due = due.astimezone()

        rem_id = f"rem_{secrets.token_hex(4)}"
        now_ts = created_at if created_at is not None else datetime.now().timestamp()
        due_ts = due.timestamp()

        reminder = Reminder(
            id=rem_id,
            message=cleaned_msg,
            due_at=due.isoformat(),
            due_timestamp=due_ts,
            created_at=now_ts,
            status="pending",
            routine_id=routine_id,
        )
        with self._lock:
            self.reminders[rem_id] = reminder
            self.save()
        return reminder

    def get_reminder(self, reminder_id: str) -> Optional[Reminder]:
        with self._lock:
            return self.reminders.get(reminder_id)

    def list_reminders(self, include_fired: bool = False) -> List[Reminder]:
        """List reminders sorted chronologically by due time."""
        with self._lock:
            rems = list(self.reminders.values())
        if not include_fired:
            rems = [r for r in rems if r.status == "pending"]
        return sorted(rems, key=lambda r: r.due_timestamp)

    def delete_reminder(self, reminder_id: str) -> bool:
        """Delete reminder by ID. Returns True if found and deleted."""
        with self._lock:
            if reminder_id in self.reminders:
                del self.reminders[reminder_id]
                self.save()
                return True
            return False

    def update_reminder_status(self, reminder_id: str, status: str) -> bool:
        """Update status ('pending', 'fired', 'missed'). Returns True if updated."""
        with self._lock:
            rem = self.reminders.get(reminder_id)
            if rem:
                rem.status = status
                self.save()
                return True
            return False

    # ---------- Routine Management ----------
    def add_routine(
        self,
        title: str,
        time_str: str,
        frequency: str = "daily",
    ) -> Routine:
        """Create and store a new recurring routine."""
        cleaned_title = str(title or "").strip()
        if not cleaned_title:
            raise ValueError("Routine title cannot be empty")

        # Validate time format
        parse_time_of_day(time_str)
        freq = (frequency or "daily").strip().lower()
        if freq not in ("daily", "weekday"):
            raise ValueError(f"Frequency must be 'daily' or 'weekday', got '{frequency}'")

        routine_id = f"rtn_{secrets.token_hex(4)}"
        routine = Routine(
            id=routine_id,
            title=cleaned_title,
            time_str=time_str.strip(),
            frequency=freq,
            enabled=True,
            created_at=datetime.now().timestamp(),
        )
        with self._lock:
            self.routines[routine_id] = routine
            self.save()
        return routine

    def get_routine(self, routine_id: str) -> Optional[Routine]:
        with self._lock:
            return self.routines.get(routine_id)

    def list_routines(self) -> List[Routine]:
        with self._lock:
            return sorted(self.routines.values(), key=lambda r: r.created_at)

    def toggle_routine(self, routine_id: str, enabled: Optional[bool] = None) -> Optional[Routine]:
        with self._lock:
            routine = self.routines.get(routine_id)
            if not routine:
                return None
            routine.enabled = not routine.enabled if enabled is None else bool(enabled)
            if not routine.enabled:
                # Remove any pending reminder generated by this routine
                to_del = [rid for rid, rem in self.reminders.items() if rem.routine_id == routine_id and rem.status == "pending"]
                for rid in to_del:
                    del self.reminders[rid]
            self.save()
            return routine

    def delete_routine(self, routine_id: str) -> bool:
        with self._lock:
            if routine_id in self.routines:
                del self.routines[routine_id]
                # Remove any pending reminders generated by this routine
                to_del = [rid for rid, rem in self.reminders.items() if rem.routine_id == routine_id and rem.status == "pending"]
                for rid in to_del:
                    del self.reminders[rid]
                self.save()
                return True
            return False

    def update_routine_last_run(self, routine_id: str, timestamp: float) -> bool:
        with self._lock:
            routine = self.routines.get(routine_id)
            if routine:
                routine.last_run = timestamp
                self.save()
                return True
            return False


def send_windows_toast(title: str, message: str) -> bool:
    """Send an optional Windows desktop toast notification. Fails silently if unavailable."""
    if os.name != "nt":
        return False
    try:
        def _worker() -> None:
            try:
                # Escape double quotes, backslashes and backticks for PowerShell script
                safe_title = title.replace("`", "``").replace('"', '`"').replace("$", "`$")
                safe_msg = message.replace("`", "``").replace('"', '`"').replace("$", "`$")
                ps_script = (
                    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; "
                    "$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
                    "$textNodes = $template.GetElementsByTagName('text'); "
                    f"$textNodes.Item(0).AppendChild($template.CreateTextNode(\"{safe_title}\")) | Out-Null; "
                    f"$textNodes.Item(1).AppendChild($template.CreateTextNode(\"{safe_msg}\")) | Out-Null; "
                    "$toast = [Windows.UI.Notifications.ToastNotification]::new($template); "
                    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('KAI').Show($toast);"
                )
                subprocess.run(
                    ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
                    capture_output=True,
                    timeout=5,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:
                pass

        t = threading.Thread(target=_worker, daemon=True, name="kai-toast-worker")
        t.start()
        return True
    except Exception:
        return False


class NotificationQueue:
    """Thread-safe in-memory queue of fired notifications for delivery to UIs and CLI."""

    def __init__(self, max_items: int = 100) -> None:
        self.max_items = max_items
        self._lock = threading.Lock()
        self.notifications: List[Dict[str, Any]] = []

    def push(self, notification: Dict[str, Any]) -> None:
        with self._lock:
            self.notifications.append(notification)
            if len(self.notifications) > self.max_items:
                self.notifications.pop(0)

    def get_all(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self.notifications)

    def get_since(self, last_timestamp: float = 0.0) -> List[Dict[str, Any]]:
        with self._lock:
            return [n for n in self.notifications if float(n.get("timestamp", 0.0)) > last_timestamp]

    def clear(self) -> None:
        with self._lock:
            self.notifications.clear()


class ReminderScheduler:
    """Lightweight background thread that fires due reminders and checks missed ones."""

    def __init__(
        self,
        store: ReminderStore,
        notifications: Optional[NotificationQueue] = None,
        check_interval: float = 2.0,
        on_notify: Optional[Callable[[Dict[str, Any]], None]] = None,
        enable_toast: bool = True,
    ) -> None:
        self.store = store
        self.notifications = notifications if notifications is not None else NotificationQueue()
        self.check_interval = check_interval
        self.on_notify = on_notify
        self.enable_toast = enable_toast
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def check_missed_on_startup(self, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Identify reminders that were due while KAI was closed, mark as missed, and notify."""
        if now is None:
            now = datetime.now().astimezone()
        elif now.tzinfo is None:
            now = now.astimezone()

        now_ts = now.timestamp()
        missed_events: List[Dict[str, Any]] = []

        with self._lock, self.store._lock:
            for rem in list(self.store.reminders.values()):
                if rem.status == "pending" and rem.due_timestamp < now_ts:
                    diff_seconds = max(0.0, now_ts - rem.due_timestamp)
                    diff_min = max(1, int(round(diff_seconds / 60)))
                    if diff_min < 60:
                        diff_str = f"{diff_min} min"
                    elif diff_min < 1440:
                        hours = diff_min // 60
                        mins = diff_min % 60
                        diff_str = f"{hours}h {mins}m" if mins else f"{hours}h"
                    else:
                        days = diff_min // 1440
                        diff_str = f"{days}d"

                    rem.status = "missed"
                    event = {
                        "id": f"notif_{secrets.token_hex(4)}",
                        "reminder_id": rem.id,
                        "message": rem.message,
                        "text": f"Missed reminder (missed by {diff_str}): {rem.message}",
                        "status": "missed",
                        "due_at": rem.due_at,
                        "timestamp": now_ts,
                        "routine_id": rem.routine_id,
                    }
                    self.notifications.push(event)
                    missed_events.append(event)
                    if self.on_notify:
                        try:
                            self.on_notify(event)
                        except Exception:
                            pass

            if missed_events:
                self.store.save()

        return missed_events

    def ensure_routine_reminders(self, now: Optional[datetime] = None) -> None:
        """Schedule next pending reminder for each active recurring routine."""
        if now is None:
            now = datetime.now().astimezone()
        elif now.tzinfo is None:
            now = now.astimezone()

        with self._lock, self.store._lock:
            for routine in self.store.list_routines():
                if not routine.enabled:
                    continue
                # Check if a pending reminder for this routine already exists
                has_pending = any(
                    r.routine_id == routine.id and r.status == "pending"
                    for r in self.store.reminders.values()
                )
                if not has_pending:
                    next_due = next_routine_occurrence(routine.time_str, routine.frequency, now=now)
                    self.store.add_reminder(
                        message=routine.title,
                        due=next_due,
                        routine_id=routine.id,
                        created_at=now.timestamp(),
                    )

    def check_pending(self, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """Check all pending reminders, fire due ones, and refresh routine reminders."""
        if now is None:
            now = datetime.now().astimezone()
        elif now.tzinfo is None:
            now = now.astimezone()

        now_ts = now.timestamp()
        fired_events: List[Dict[str, Any]] = []

        with self._lock, self.store._lock:
            # Ensure routine instances are scheduled
            self.ensure_routine_reminders(now)

            for rem in list(self.store.reminders.values()):
                if rem.status == "pending" and rem.due_timestamp <= now_ts:
                    rem.status = "fired"
                    event = {
                        "id": f"notif_{secrets.token_hex(4)}",
                        "reminder_id": rem.id,
                        "message": rem.message,
                        "text": f"Reminder: {rem.message}",
                        "status": "fired",
                        "due_at": rem.due_at,
                        "timestamp": now_ts,
                        "routine_id": rem.routine_id,
                    }
                    self.notifications.push(event)
                    fired_events.append(event)

                    if self.on_notify:
                        try:
                            self.on_notify(event)
                        except Exception:
                            pass

                    if self.enable_toast:
                        send_windows_toast("KAI Reminder", rem.message)

            if fired_events:
                self.store.save()

        return fired_events

    def start(self) -> None:
        """Start background polling thread."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self.check_missed_on_startup()

            def _loop() -> None:
                while not self._stop_event.is_set():
                    try:
                        self.check_pending()
                    except Exception:
                        pass
                    if self._stop_event.wait(self.check_interval):
                        break

            self._thread = threading.Thread(target=_loop, daemon=True, name="kai-reminder-scheduler")
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """Stop background polling thread cleanly."""
        self._stop_event.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        with self._lock:
            self._thread = None

