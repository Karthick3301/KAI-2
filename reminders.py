"""
Reminders and recurring routines for KAI.
Provides time parsing, atomic persistence, and routine recurrence calculations.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

DEFAULT_WORKSPACE_DIR = "workspace"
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

    # Target time on current reference date
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    if day_word == "tomorrow":
        target += timedelta(days=1)
    elif day_word in ("today", ""):
        # If target is in the past relative to now, roll over to tomorrow
        if target <= now:
            target += timedelta(days=1)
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
    if now is None:
        now = datetime.now().astimezone()
    elif now.tzinfo is None:
        now = now.astimezone()

    hour, minute = parse_time_of_day(time_str)
    freq = (frequency or "daily").strip().lower()
    if freq not in ("daily", "weekday"):
        raise ValueError(f"Unsupported routine frequency '{frequency}'. Must be 'daily' or 'weekday'.")

    target_today = now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    if freq == "daily":
        if target_today > now:
            return target_today
        return target_today + timedelta(days=1)

    # Weekday schedule (Monday=0 ... Friday=4, Saturday=5, Sunday=6)
    if now.weekday() < 5 and target_today > now:
        return target_today

    # Look ahead 1 to 7 days for the next weekday
    for day_offset in range(1, 8):
        candidate = target_today + timedelta(days=day_offset)
        if candidate.weekday() < 5:
            return candidate

    return target_today + timedelta(days=1)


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
        self.reminders: Dict[str, Reminder] = {}
        self.routines: Dict[str, Routine] = {}
        self.load()

    def load(self) -> None:
        """Load state from JSON. Handles missing or corrupted files gracefully."""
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
        self.reminders[rem_id] = reminder
        self.save()
        return reminder

    def get_reminder(self, reminder_id: str) -> Optional[Reminder]:
        return self.reminders.get(reminder_id)

    def list_reminders(self, include_fired: bool = False) -> List[Reminder]:
        """List reminders sorted chronologically by due time."""
        rems = list(self.reminders.values())
        if not include_fired:
            rems = [r for r in rems if r.status == "pending"]
        return sorted(rems, key=lambda r: r.due_timestamp)

    def delete_reminder(self, reminder_id: str) -> bool:
        """Delete reminder by ID. Returns True if found and deleted."""
        if reminder_id in self.reminders:
            del self.reminders[reminder_id]
            self.save()
            return True
        return False

    def update_reminder_status(self, reminder_id: str, status: str) -> bool:
        """Update status ('pending', 'fired', 'missed'). Returns True if updated."""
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
        self.routines[routine_id] = routine
        self.save()
        return routine

    def get_routine(self, routine_id: str) -> Optional[Routine]:
        return self.routines.get(routine_id)

    def list_routines(self) -> List[Routine]:
        return sorted(self.routines.values(), key=lambda r: r.created_at)

    def toggle_routine(self, routine_id: str, enabled: Optional[bool] = None) -> Optional[Routine]:
        routine = self.routines.get(routine_id)
        if not routine:
            return None
        routine.enabled = not routine.enabled if enabled is None else bool(enabled)
        self.save()
        return routine

    def delete_routine(self, routine_id: str) -> bool:
        if routine_id in self.routines:
            del self.routines[routine_id]
            self.save()
            return True
        return False

    def update_routine_last_run(self, routine_id: str, timestamp: float) -> bool:
        routine = self.routines.get(routine_id)
        if routine:
            routine.last_run = timestamp
            self.save()
            return True
        return False
