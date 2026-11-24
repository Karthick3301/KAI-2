"""
Unit tests for reminders: time parsing, persistence, atomic file writing, and recurrence math.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from reminders import (
    Reminder,
    ReminderStore,
    next_routine_occurrence,
    parse_reminder_time,
    parse_time_of_day,
)


class TimeParserTests(unittest.TestCase):
    def setUp(self):
        # Reference datetime: Tuesday, Nov 24, 2026 at 14:30:00 (local timezone)
        self.tz = timezone(timedelta(hours=5, minutes=30))
        self.ref_now = datetime(2026, 11, 24, 14, 30, 0, tzinfo=self.tz)

    def test_parse_time_of_day_formats(self):
        self.assertEqual(parse_time_of_day("18:30"), (18, 30))
        self.assertEqual(parse_time_of_day("09:05"), (9, 5))
        self.assertEqual(parse_time_of_day("9:15"), (9, 15))
        self.assertEqual(parse_time_of_day("2:30pm"), (14, 30))
        self.assertEqual(parse_time_of_day("2:30 pm"), (14, 30))
        self.assertEqual(parse_time_of_day("9am"), (9, 0))
        self.assertEqual(parse_time_of_day("12am"), (0, 0))
        self.assertEqual(parse_time_of_day("12pm"), (12, 0))
        self.assertEqual(parse_time_of_day("11:59 pm"), (23, 59))

    def test_parse_time_of_day_invalid(self):
        with self.assertRaises(ValueError):
            parse_time_of_day("")
        with self.assertRaises(ValueError):
            parse_time_of_day("25:00")
        with self.assertRaises(ValueError):
            parse_time_of_day("12:65")
        with self.assertRaises(ValueError):
            parse_time_of_day("random gibberish")

    def test_in_minutes_offset(self):
        due = parse_reminder_time(in_minutes=15, now=self.ref_now)
        expected = self.ref_now + timedelta(minutes=15)
        self.assertEqual(due, expected)

        due_str = parse_reminder_time(in_minutes="10.5", now=self.ref_now)
        self.assertEqual(due_str, self.ref_now + timedelta(minutes=10.5))

    def test_in_minutes_invalid(self):
        with self.assertRaises(ValueError):
            parse_reminder_time(in_minutes=-5, now=self.ref_now)
        with self.assertRaises(ValueError):
            parse_reminder_time(in_minutes=0, now=self.ref_now)
        with self.assertRaises(ValueError):
            parse_reminder_time(in_minutes="not_a_number", now=self.ref_now)

    def test_hh_mm_future_today(self):
        # 14:30 -> 18:30 today
        due = parse_reminder_time(time_str="18:30", day="today", now=self.ref_now)
        self.assertEqual(due, datetime(2026, 11, 24, 18, 30, 0, tzinfo=self.tz))

        # without explicit day word, future time stays today
        due2 = parse_reminder_time(time_str="18:30", now=self.ref_now)
        self.assertEqual(due2, datetime(2026, 11, 24, 18, 30, 0, tzinfo=self.tz))

    def test_hh_mm_past_today_rolls_over_to_tomorrow(self):
        # 14:30 now -> target 09:00 today has already passed, should roll over to tomorrow
        due = parse_reminder_time(time_str="09:00", day="today", now=self.ref_now)
        self.assertEqual(due, datetime(2026, 11, 25, 9, 0, 0, tzinfo=self.tz))

        # without day parameter
        due2 = parse_reminder_time(time_str="09:00", now=self.ref_now)
        self.assertEqual(due2, datetime(2026, 11, 25, 9, 0, 0, tzinfo=self.tz))

        # exactly now (14:30:00) also rolls over to tomorrow
        due3 = parse_reminder_time(time_str="14:30", day="today", now=self.ref_now)
        self.assertEqual(due3, datetime(2026, 11, 25, 14, 30, 0, tzinfo=self.tz))

    def test_tomorrow_case(self):
        # 14:30 now -> target 18:30 tomorrow
        due = parse_reminder_time(time_str="18:30", day="tomorrow", now=self.ref_now)
        self.assertEqual(due, datetime(2026, 11, 25, 18, 30, 0, tzinfo=self.tz))

        # "tomorrow at 9:00" in time_str without day parameter
        due2 = parse_reminder_time(time_str="tomorrow at 9:00", now=self.ref_now)
        self.assertEqual(due2, datetime(2026, 11, 25, 9, 0, 0, tzinfo=self.tz))

    def test_missing_time_raises(self):
        with self.assertRaises(ValueError):
            parse_reminder_time(now=self.ref_now)


class RoutineRecurrenceTests(unittest.TestCase):
    def test_daily_routine(self):
        tz = timezone.utc
        ref_now = datetime(2026, 11, 24, 10, 0, 0, tzinfo=tz)

        # Later today (15:00)
        next_due = next_routine_occurrence(time_str="15:00", frequency="daily", now=ref_now)
        self.assertEqual(next_due, datetime(2026, 11, 24, 15, 0, 0, tzinfo=tz))

        # Earlier today (08:00) -> rolls to tomorrow
        next_due2 = next_routine_occurrence(time_str="08:00", frequency="daily", now=ref_now)
        self.assertEqual(next_due2, datetime(2026, 11, 25, 8, 0, 0, tzinfo=tz))

    def test_weekday_routine(self):
        tz = timezone.utc
        # 2026-11-20 is a Friday
        friday_10am = datetime(2026, 11, 20, 10, 0, 0, tzinfo=tz)

        # Later on Friday (14:00) -> Friday 14:00
        next_due = next_routine_occurrence(time_str="14:00", frequency="weekday", now=friday_10am)
        self.assertEqual(next_due, datetime(2026, 11, 20, 14, 0, 0, tzinfo=tz))

        # Earlier on Friday (09:00) -> Next is Monday 2026-11-23 at 09:00!
        next_due2 = next_routine_occurrence(time_str="09:00", frequency="weekday", now=friday_10am)
        self.assertEqual(next_due2, datetime(2026, 11, 23, 9, 0, 0, tzinfo=tz))
        self.assertEqual(next_due2.weekday(), 0)  # Monday

        # On Saturday 2026-11-21 -> Next is Monday 2026-11-23
        saturday = datetime(2026, 11, 21, 12, 0, 0, tzinfo=tz)
        next_due3 = next_routine_occurrence(time_str="09:00", frequency="weekday", now=saturday)
        self.assertEqual(next_due3, datetime(2026, 11, 23, 9, 0, 0, tzinfo=tz))


class StoragePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.file_path = Path(self.temp_dir) / "data" / "reminders.json"
        self.store = ReminderStore(self.file_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_save_and_reload_reminders(self):
        tz = timezone.utc
        due_dt = datetime(2026, 11, 24, 19, 0, 0, tzinfo=tz)
        rem = self.store.add_reminder("call Kiran", due_dt)
        self.assertEqual(rem.message, "call Kiran")
        self.assertEqual(rem.status, "pending")
        self.assertTrue(self.file_path.exists())

        # Reload in a brand new store instance
        new_store = ReminderStore(self.file_path)
        loaded = new_store.get_reminder(rem.id)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.message, "call Kiran")
        self.assertEqual(loaded.due_at, due_dt.isoformat())
        self.assertEqual(loaded.due_timestamp, due_dt.timestamp())

    def test_list_and_delete_reminders(self):
        tz = timezone.utc
        t1 = datetime(2026, 11, 24, 20, 0, 0, tzinfo=tz)
        t2 = datetime(2026, 11, 24, 18, 0, 0, tzinfo=tz)
        r1 = self.store.add_reminder("later task", t1)
        r2 = self.store.add_reminder("earlier task", t2)

        # list_reminders sorts chronologically
        listed = self.store.list_reminders()
        self.assertEqual(len(listed), 2)
        self.assertEqual(listed[0].id, r2.id)
        self.assertEqual(listed[1].id, r1.id)

        # Delete one
        self.assertTrue(self.store.delete_reminder(r2.id))
        self.assertFalse(self.store.delete_reminder(r2.id))
        self.assertEqual(len(self.store.list_reminders()), 1)

    def test_save_and_reload_routines(self):
        rtn = self.store.add_routine("check job portals", "09:00", "weekday")
        self.assertEqual(rtn.title, "check job portals")
        self.assertEqual(rtn.frequency, "weekday")
        self.assertTrue(rtn.enabled)

        # Reload
        new_store = ReminderStore(self.file_path)
        loaded = new_store.get_routine(rtn.id)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.title, "check job portals")
        self.assertEqual(loaded.time_str, "09:00")
        self.assertEqual(loaded.frequency, "weekday")

        # Toggle routine
        toggled = new_store.toggle_routine(rtn.id)
        self.assertFalse(toggled.enabled)

    def test_corrupted_file_handling(self):
        # Write corrupted JSON
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        self.file_path.write_text("{invalid json bad syntax !!!", encoding="utf-8")

        # Should load without crashing and yield empty lists
        safe_store = ReminderStore(self.file_path)
        self.assertEqual(len(safe_store.list_reminders()), 0)
        self.assertEqual(len(safe_store.list_routines()), 0)

        # Should be able to save new reminder cleanly over corrupted file
        due_dt = datetime.now().astimezone() + timedelta(minutes=10)
        new_rem = safe_store.add_reminder("fresh start", due_dt)
        self.assertIsNotNone(new_rem)

        # Reload verified
        reloaded = ReminderStore(self.file_path)
        self.assertEqual(len(reloaded.list_reminders()), 1)

    def test_atomic_write_leaves_no_lingering_temp_files(self):
        due_dt = datetime.now().astimezone() + timedelta(minutes=5)
        self.store.add_reminder("atomic check", due_dt)
        parent_files = list(self.file_path.parent.iterdir())
        # Only reminders.json should be present, no .tmp files lingering
        self.assertEqual(len(parent_files), 1)
        self.assertEqual(parent_files[0].name, "reminders.json")


if __name__ == "__main__":
    unittest.main()
