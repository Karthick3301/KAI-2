"""Tests for kai.paths and non-destructive user data migration."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kai import paths


class PathsTests(unittest.TestCase):
    def test_all_paths_are_absolute_from_root(self) -> None:
        self.assertTrue(paths.ROOT.is_absolute())
        for p in (
            paths.DATA_DIR,
            paths.CHATS_DIR,
            paths.LOGS_DIR,
            paths.CHAT_HISTORY_FILE,
            paths.MEMORY_FILE,
            paths.PERSONA_FILE,
            paths.DESKTOP_LOG_FILE,
            paths.UI_DIR,
            paths.WORKSPACE_DIR,
            paths.MODELS_DIR,
            paths.REMINDERS_FILE,
        ):
            self.assertTrue(p.is_absolute(), f"{p} must be absolute")
            self.assertEqual(p.parts[: len(paths.ROOT.parts)], paths.ROOT.parts)

        self.assertEqual(
            paths.REMINDERS_FILE,
            paths.ROOT / "workspace" / "data" / "reminders.json",
        )


class MigrationTests(unittest.TestCase):
    def test_old_exists_new_missing_copies_without_deleting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            (root / "chat_history.jsonl").write_text('{"role":"user","content":"hi"}\n', encoding="utf-8")
            (root / "memory.json").write_text('["likes tea"]', encoding="utf-8")
            (root / "persona.json").write_text('{"name":"KAI"}', encoding="utf-8")
            (root / "desktop_actions.log").write_text("[log] ok\n", encoding="utf-8")
            (root / "chats").mkdir()
            (root / "chats" / "c1.jsonl").write_text("chat1\n", encoding="utf-8")

            copied = paths.migrate_user_data(root=root, data_dir=data_dir)
            self.assertEqual(len(copied), 5)

            # New files exist with exact content
            self.assertEqual((data_dir / "chat_history.jsonl").read_text(encoding="utf-8"), '{"role":"user","content":"hi"}\n')
            self.assertEqual((data_dir / "memory.json").read_text(encoding="utf-8"), '["likes tea"]')
            self.assertEqual((data_dir / "persona.json").read_text(encoding="utf-8"), '{"name":"KAI"}')
            self.assertEqual((data_dir / "logs" / "desktop_actions.log").read_text(encoding="utf-8"), "[log] ok\n")
            self.assertEqual((data_dir / "chats" / "c1.jsonl").read_text(encoding="utf-8"), "chat1\n")

            # Originals are untouched
            self.assertTrue((root / "chat_history.jsonl").exists())
            self.assertTrue((root / "memory.json").exists())
            self.assertTrue((root / "persona.json").exists())
            self.assertTrue((root / "desktop_actions.log").exists())
            self.assertTrue((root / "chats" / "c1.jsonl").exists())

    def test_both_exist_leaves_new_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            (data_dir / "logs").mkdir(parents=True)
            (data_dir / "chats").mkdir(parents=True)

            (root / "chat_history.jsonl").write_text("OLD", encoding="utf-8")
            (data_dir / "chat_history.jsonl").write_text("NEW", encoding="utf-8")
            (root / "memory.json").write_text("OLD_MEM", encoding="utf-8")
            (data_dir / "memory.json").write_text("NEW_MEM", encoding="utf-8")
            (root / "desktop_actions.log").write_text("OLD_LOG", encoding="utf-8")
            (data_dir / "logs" / "desktop_actions.log").write_text("NEW_LOG", encoding="utf-8")

            copied = paths.migrate_user_data(root=root, data_dir=data_dir)
            self.assertEqual(copied, [])
            self.assertEqual((data_dir / "chat_history.jsonl").read_text(encoding="utf-8"), "NEW")
            self.assertEqual((data_dir / "memory.json").read_text(encoding="utf-8"), "NEW_MEM")
            self.assertEqual((data_dir / "logs" / "desktop_actions.log").read_text(encoding="utf-8"), "NEW_LOG")

    def test_neither_exists_creates_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            copied = paths.migrate_user_data(root=root, data_dir=data_dir)
            self.assertEqual(copied, [])
            self.assertFalse(data_dir.exists())

    def test_partial_chats_folder_copies_only_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            old_chats = root / "chats"
            new_chats = data_dir / "chats"
            old_chats.mkdir()
            new_chats.mkdir(parents=True)

            (old_chats / "a.jsonl").write_text("old-a", encoding="utf-8")
            (old_chats / "b.jsonl").write_text("old-b", encoding="utf-8")
            (new_chats / "a.jsonl").write_text("new-a", encoding="utf-8")

            copied = paths.migrate_user_data(root=root, data_dir=data_dir)
            self.assertEqual(len(copied), 1)
            self.assertEqual(copied[0][1], new_chats / "b.jsonl")
            self.assertEqual((new_chats / "a.jsonl").read_text(encoding="utf-8"), "new-a")
            self.assertEqual((new_chats / "b.jsonl").read_text(encoding="utf-8"), "old-b")

    def test_env_override_skips_migrating_overridden_item(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            (root / "chat_history.jsonl").write_text("hist", encoding="utf-8")
            (root / "memory.json").write_text("mem", encoding="utf-8")
            (root / "persona.json").write_text("per", encoding="utf-8")
            (root / "chats").mkdir()
            (root / "chats" / "c1.jsonl").write_text("c1", encoding="utf-8")

            with mock.patch.dict(
                os.environ,
                {
                    "CHAT_HISTORY_FILE": str(root / "custom_hist.jsonl"),
                    "MEMORY_FILE": "",
                    "PERSONA_FILE": str(root / "custom_persona.json"),
                },
                clear=False,
            ):
                copied = paths.migrate_from_env(root=root, data_dir=data_dir)

            # Only memory.json should be migrated; history, chats, and persona are skipped
            self.assertEqual(len(copied), 1)
            self.assertEqual(copied[0][1], data_dir / "memory.json")
            self.assertFalse((data_dir / "chat_history.jsonl").exists())
            self.assertFalse((data_dir / "chats").exists())
            self.assertFalse((data_dir / "persona.json").exists())


if __name__ == "__main__":
    unittest.main()
