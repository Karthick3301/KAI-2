"""
Unit tests for Stage 2 Desktop File Tools:
create_file, move_file, list_folder, and delete_file.

Ensures strict path sandboxing, confirmation risk handling, Recycle Bin mocking,
and operates exclusively in temporary folders without touching real user files.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import desktop
import desktop.file_tools as file_tools
from desktop import (
    DesktopLogger,
    DesktopRegistry,
    RiskLevel,
    create_file,
    delete_file,
    execute_desktop_tool,
    get_allowed_folder,
    get_tool,
    list_folder,
    move_file,
    open_file,
    resolve_safe_path,
    set_allowed_folder,
)


class BaseFileToolTestCase(unittest.TestCase):
    """Base test case managing an isolated temporary workspace for each test."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace_path = Path(self.temp_dir.name).resolve()
        self.orig_allowed_folder = get_allowed_folder()
        set_allowed_folder(self.workspace_path)

        # Mock Recycle Bin hook to avoid touching Windows system Recycle Bin during tests
        self.mock_recycle_bin = mock.MagicMock()
        self.orig_recycle_bin_func = file_tools._send_to_recycle_bin
        file_tools._send_to_recycle_bin = self.mock_recycle_bin

    def tearDown(self) -> None:
        file_tools._send_to_recycle_bin = self.orig_recycle_bin_func
        set_allowed_folder(self.orig_allowed_folder)
        self.temp_dir.cleanup()


class PathSecurityTests(BaseFileToolTestCase):
    """Tests that all path access is strictly bounded to the workspace folder."""

    def test_valid_relative_and_absolute_paths_within_workspace(self) -> None:
        target_rel = "sub/file.txt"
        resolved_rel = resolve_safe_path(target_rel)
        self.assertEqual(resolved_rel, (self.workspace_path / "sub" / "file.txt").resolve())

        target_abs = str(self.workspace_path / "sub" / "file.txt")
        resolved_abs = resolve_safe_path(target_abs)
        self.assertEqual(resolved_abs, (self.workspace_path / "sub" / "file.txt").resolve())

    def test_parent_traversal_tricks_are_rejected(self) -> None:
        evil_paths = [
            "../secret.txt",
            "..\\secret.txt",
            "sub/../../secret.txt",
            "sub\\..\\..\\secret.txt",
            "a/b/../../../secret.txt",
            "....//secret.txt",
        ]
        for path in evil_paths:
            with self.assertRaises(ValueError, msg=f"Path should be rejected: {path}"):
                resolve_safe_path(path)

    def test_absolute_path_outside_workspace_is_rejected(self) -> None:
        outside_paths = [
            "C:\\Windows\\System32\\cmd.exe",
            "C:\\secret.txt",
            str(Path(tempfile.gettempdir()).resolve().parent / "other.txt"),
        ]
        for path in outside_paths:
            with self.assertRaises(ValueError, msg=f"Outside path should be rejected: {path}"):
                resolve_safe_path(path)

    def test_empty_or_whitespace_path_is_rejected(self) -> None:
        for empty in ["", "   ", "\t", "\n"]:
            with self.assertRaises(ValueError):
                resolve_safe_path(empty)


class CreateFileTests(BaseFileToolTestCase):
    """Tests for create_file tool."""

    def test_create_file_success(self) -> None:
        result = create_file("notes.txt", "KAI test content")
        self.assertEqual(result, "Created file: notes.txt")

        target = self.workspace_path / "notes.txt"
        self.assertTrue(target.exists())
        self.assertEqual(target.read_text(encoding="utf-8"), "KAI test content")

    def test_create_file_nested_creates_parent_directories(self) -> None:
        result = create_file("nested/deep/folder/doc.md", "# Heading")
        self.assertIn("Created file: nested", result)

        target = self.workspace_path / "nested" / "deep" / "folder" / "doc.md"
        self.assertTrue(target.exists())
        self.assertEqual(target.read_text(encoding="utf-8"), "# Heading")

    def test_create_file_refuses_if_file_already_exists(self) -> None:
        target = self.workspace_path / "existing.txt"
        target.write_text("initial content", encoding="utf-8")

        result = create_file("existing.txt", "overwritten?")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("already exists", result)
        self.assertEqual(target.read_text(encoding="utf-8"), "initial content")

    def test_create_file_refuses_outside_paths(self) -> None:
        result = create_file("../outside.txt", "forbidden")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("outside the allowed folder", result)
        self.assertFalse((self.workspace_path.parent / "outside.txt").exists())


class MoveFileTests(BaseFileToolTestCase):
    """Tests for move_file tool."""

    def test_rename_file_within_same_folder(self) -> None:
        src = self.workspace_path / "source.txt"
        src.write_text("moving data", encoding="utf-8")

        result = move_file("source.txt", "renamed.txt")
        self.assertEqual(result, "Moved 'source.txt' to 'renamed.txt'")
        self.assertFalse(src.exists())
        self.assertTrue((self.workspace_path / "renamed.txt").exists())
        self.assertEqual((self.workspace_path / "renamed.txt").read_text(encoding="utf-8"), "moving data")

    def test_move_file_into_existing_directory(self) -> None:
        src = self.workspace_path / "doc.pdf"
        src.write_text("pdf content", encoding="utf-8")
        dest_dir = self.workspace_path / "archive"
        dest_dir.mkdir()

        result = move_file("doc.pdf", "archive")
        self.assertIn("Moved 'doc.pdf' to", result)
        self.assertFalse(src.exists())
        self.assertTrue((dest_dir / "doc.pdf").exists())

    def test_move_file_creates_destination_parent_directory(self) -> None:
        src = self.workspace_path / "file.txt"
        src.write_text("data", encoding="utf-8")

        result = move_file("file.txt", "new_dir/sub_dir/moved.txt")
        self.assertIn("Moved 'file.txt' to 'new_dir", result)
        self.assertFalse(src.exists())
        self.assertTrue((self.workspace_path / "new_dir" / "sub_dir" / "moved.txt").exists())

    def test_move_file_refuses_when_source_missing(self) -> None:
        result = move_file("nonexistent.txt", "dest.txt")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("does not exist", result)

    def test_move_file_refuses_overwrite_by_default(self) -> None:
        src = self.workspace_path / "a.txt"
        dst = self.workspace_path / "b.txt"
        src.write_text("from A", encoding="utf-8")
        dst.write_text("from B", encoding="utf-8")

        result = move_file("a.txt", "b.txt", overwrite=False)
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("already exists", result)
        self.assertTrue(src.exists())
        self.assertEqual(dst.read_text(encoding="utf-8"), "from B")

    def test_move_file_allows_overwrite_when_explicit(self) -> None:
        src = self.workspace_path / "a.txt"
        dst = self.workspace_path / "b.txt"
        src.write_text("new content from A", encoding="utf-8")
        dst.write_text("old content B", encoding="utf-8")

        result = move_file("a.txt", "b.txt", overwrite=True)
        self.assertIn("Moved 'a.txt' to 'b.txt'", result)
        self.assertFalse(src.exists())
        self.assertEqual(dst.read_text(encoding="utf-8"), "new content from A")

    def test_move_file_overwrite_preserves_target_if_move_fails(self) -> None:
        src = self.workspace_path / "a.txt"
        dst = self.workspace_path / "b.txt"
        src.write_text("new content from A", encoding="utf-8")
        dst.write_text("important original B", encoding="utf-8")

        with mock.patch("desktop.file_tools.shutil.move", side_effect=PermissionError("locked")):
            result = move_file("a.txt", "b.txt", overwrite=True)

        self.assertTrue(result.startswith("Error:"))
        self.assertTrue(src.exists())
        self.assertTrue(dst.exists())
        self.assertEqual(dst.read_text(encoding="utf-8"), "important original B")

    def test_move_file_refuses_outside_paths(self) -> None:
        (self.workspace_path / "local.txt").write_text("test", encoding="utf-8")
        res1 = move_file("../escape.txt", "local.txt")
        self.assertTrue(res1.startswith("Error:"))

        res2 = move_file("local.txt", "../escape.txt")
        self.assertTrue(res2.startswith("Error:"))


class ListFolderTests(BaseFileToolTestCase):
    """Tests for list_folder tool."""

    def test_list_empty_folder(self) -> None:
        result = list_folder(".")
        self.assertIn("is empty", result)

    def test_list_folder_with_files_and_directories(self) -> None:
        (self.workspace_path / "file1.txt").write_text("hello", encoding="utf-8")
        (self.workspace_path / "file2.log").write_text("world!", encoding="utf-8")
        (self.workspace_path / "subfolder").mkdir()

        result = list_folder(".")
        self.assertIn("[DIR]  subfolder", result)
        self.assertIn("[FILE] file1.txt", result)
        self.assertIn("[FILE] file2.log", result)

    def test_list_nested_folder(self) -> None:
        nested = self.workspace_path / "nested"
        nested.mkdir()
        (nested / "nested_file.txt").write_text("data", encoding="utf-8")

        result = list_folder("nested")
        self.assertIn("nested_file.txt", result)

    def test_list_nonexistent_folder_returns_error(self) -> None:
        result = list_folder("missing_folder")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("does not exist", result)

    def test_list_file_instead_of_folder_returns_error(self) -> None:
        (self.workspace_path / "item.txt").write_text("test", encoding="utf-8")
        result = list_folder("item.txt")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("is not a directory", result)

    def test_list_outside_folder_returns_error(self) -> None:
        result = list_folder("../")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("outside the allowed folder", result)


class DeleteFileTests(BaseFileToolTestCase):
    """Tests for delete_file tool."""

    def test_delete_file_calls_recycle_bin(self) -> None:
        target = self.workspace_path / "temp.txt"
        target.write_text("delete me", encoding="utf-8")

        # Configure mock to delete file from disk to simulate Recycle Bin behavior
        def fake_recycle(p: Path) -> None:
            p.unlink()

        file_tools._send_to_recycle_bin = mock.MagicMock(side_effect=fake_recycle)

        result = delete_file("temp.txt")
        self.assertEqual(result, "Moved to Recycle Bin: temp.txt")
        file_tools._send_to_recycle_bin.assert_called_once_with(target)
        self.assertFalse(target.exists())

    def test_delete_file_refuses_directories(self) -> None:
        folder = self.workspace_path / "my_dir"
        folder.mkdir()

        result = delete_file("my_dir")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("is a directory", result)
        self.assertIn("files only", result)
        self.mock_recycle_bin.assert_not_called()
        self.assertTrue(folder.exists())

    def test_delete_file_refuses_allowed_root_folder(self) -> None:
        result = delete_file(".")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("Cannot delete the allowed root directory", result)
        self.mock_recycle_bin.assert_not_called()

    def test_delete_file_missing_file_returns_error(self) -> None:
        result = delete_file("missing.txt")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("does not exist", result)
        self.mock_recycle_bin.assert_not_called()

    def test_delete_file_outside_path_returns_error(self) -> None:
        result = delete_file("../outside.txt")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("outside the allowed folder", result)
        self.mock_recycle_bin.assert_not_called()

    def test_delete_file_recycle_bin_error_handling(self) -> None:
        target = self.workspace_path / "fail.txt"
        target.write_text("x", encoding="utf-8")

        file_tools._send_to_recycle_bin = mock.MagicMock(side_effect=OSError("Access denied in shell"))
        result = delete_file("fail.txt")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("Failed to move 'fail.txt' to Recycle Bin", result)


class ToolRegistryAndRiskLevelTests(unittest.TestCase):
    """Tests checking tool risk registrations and parameter metadata."""

    def test_stage2_tools_registered_with_correct_risk_levels(self) -> None:
        create_t = get_tool("create_file")
        move_t = get_tool("move_file")
        list_t = get_tool("list_folder")
        del_t = get_tool("delete_file")

        self.assertIsNotNone(create_t)
        self.assertEqual(create_t.risk_level, RiskLevel.CONFIRM)

        self.assertIsNotNone(move_t)
        self.assertEqual(move_t.risk_level, RiskLevel.CONFIRM)

        self.assertIsNotNone(list_t)
        self.assertEqual(list_t.risk_level, RiskLevel.SAFE)

        self.assertIsNotNone(del_t)
        self.assertEqual(del_t.risk_level, RiskLevel.CONFIRM)


class ExecutionDispatcherIntegrationTests(BaseFileToolTestCase):
    """Integration tests with execute_desktop_tool, confirmation callbacks, and audit logger."""

    def setUp(self) -> None:
        super().setUp()
        self.logger_file = self.workspace_path / "desktop_audit.log"
        self.logger = DesktopLogger(log_file=self.logger_file)

    def test_list_folder_executes_safely_without_confirmation(self) -> None:
        must_not_call = mock.Mock()
        res = execute_desktop_tool(
            "list_folder",
            {"folder_path": "."},
            confirm_handler=must_not_call,
            logger=self.logger,
        )
        self.assertIn("is empty", res)
        must_not_call.assert_not_called()

        logs = self.logger.get_history()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].tool_name, "list_folder")
        self.assertEqual(logs[0].decision, "SUCCESS")

    def test_create_file_denied_by_user_is_blocked(self) -> None:
        deny_handler = lambda msg: False
        res = execute_desktop_tool(
            "create_file",
            {"file_path": "test.txt", "content": "blocked data"},
            confirm_handler=deny_handler,
            logger=self.logger,
        )
        self.assertTrue(res.startswith("Blocked:"))
        self.assertFalse((self.workspace_path / "test.txt").exists())

        logs = self.logger.get_history()
        self.assertEqual(logs[-1].decision, "DENIED")

    def test_create_file_approved_by_user_succeeds(self) -> None:
        approve_handler = lambda msg: True
        res = execute_desktop_tool(
            "create_file",
            {"file_path": "approved.txt", "content": "approved data"},
            confirm_handler=approve_handler,
            logger=self.logger,
        )
        self.assertEqual(res, "Created file: approved.txt")
        self.assertTrue((self.workspace_path / "approved.txt").exists())

        logs = self.logger.get_history()
        self.assertEqual(logs[-1].decision, "SUCCESS")

    def test_delete_file_approved_by_user_calls_recycle_bin(self) -> None:
        target = self.workspace_path / "doomed.txt"
        target.write_text("goodbye", encoding="utf-8")

        res = execute_desktop_tool(
            "delete_file",
            {"file_path": "doomed.txt"},
            confirm_handler=lambda msg: True,
            logger=self.logger,
        )
        self.assertEqual(res, "Moved to Recycle Bin: doomed.txt")
        self.mock_recycle_bin.assert_called_once_with(target)


class OpenFileTests(BaseFileToolTestCase):
    """Tests for open_file tool with mocked os.startfile."""

    def setUp(self) -> None:
        super().setUp()
        self.logger = DesktopLogger(log_file=self.workspace_path / "test_open_file.log")

    def test_open_file_tool_registered(self) -> None:
        tool = get_tool("open_file")
        self.assertIsNotNone(tool)
        self.assertEqual(tool.risk_level, RiskLevel.CONFIRM)
        self.assertTrue(hasattr(open_file, "validate"))

    def test_open_file_pre_validation_disallowed_extensions(self) -> None:
        disallowed = ["script.py", "malware.exe", "batch.bat", "shell.sh", "doc.docx", "data.bin", "no_ext"]
        for filename in disallowed:
            valid, err = open_file.validate({"file_path": filename})
            self.assertFalse(valid, f"Should reject {filename}")
            self.assertIn("not permitted", err)

            # execute_desktop_tool should reject before prompting user
            must_not_call = mock.Mock()
            res = execute_desktop_tool("open_file", {"file_path": filename}, confirm_handler=must_not_call, logger=self.logger)
            self.assertIn("not permitted", res)
            must_not_call.assert_not_called()

    def test_open_file_pre_validation_allowed_extensions(self) -> None:
        allowed_exts = [".txt", ".md", ".png", ".pdf", ".csv", ".json"]
        for ext in allowed_exts:
            valid, err = open_file.validate({"file_path": f"document{ext}"})
            self.assertTrue(valid, f"Should accept {ext}")
            self.assertEqual(err, "")

    def test_open_file_pre_validation_path_traversal_and_empty(self) -> None:
        valid, err = open_file.validate({"file_path": ""})
        self.assertFalse(valid)
        self.assertIn("required", err)

        valid, err = open_file.validate({"file_path": "../secret.txt"})
        self.assertFalse(valid)
        self.assertIn("outside the allowed folder", err)

    @mock.patch("os.startfile", create=True)
    def test_open_file_missing_file_returns_error(self, mock_startfile: mock.MagicMock) -> None:
        res = open_file("missing.txt")
        self.assertIn("does not exist", res)
        mock_startfile.assert_not_called()

    @mock.patch("os.startfile", create=True)
    def test_open_file_directory_returns_error(self, mock_startfile: mock.MagicMock) -> None:
        (self.workspace_path / "folder.json").mkdir()
        res = open_file("folder.json")
        self.assertIn("not a regular file", res)
        mock_startfile.assert_not_called()

    @mock.patch("os.startfile", create=True)
    def test_open_file_approved_calls_startfile(self, mock_startfile: mock.MagicMock) -> None:
        target = self.workspace_path / "report.md"
        target.write_text("# KAI Report", encoding="utf-8")

        res = execute_desktop_tool(
            "open_file",
            {"file_path": "report.md"},
            confirm_handler=lambda msg: True,
            logger=self.logger,
        )
        self.assertEqual(res, "Opened file: report.md")
        mock_startfile.assert_called_once_with(str(target.resolve()))

        logs = self.logger.get_history()
        self.assertEqual(logs[-1].decision, "SUCCESS")

    @mock.patch("os.startfile", create=True)
    def test_open_file_denied_by_user_is_blocked(self, mock_startfile: mock.MagicMock) -> None:
        target = self.workspace_path / "data.csv"
        target.write_text("x,y\n1,2", encoding="utf-8")

        res = execute_desktop_tool(
            "open_file",
            {"file_path": "data.csv"},
            confirm_handler=lambda msg: False,
            logger=self.logger,
        )
        self.assertTrue(res.startswith("Blocked:"))
        mock_startfile.assert_not_called()

        logs = self.logger.get_history()
        self.assertEqual(logs[-1].decision, "DENIED")

    @mock.patch("os.startfile", create=True)
    def test_open_file_strips_whitespace(self, mock_startfile: mock.MagicMock) -> None:
        target = self.workspace_path / "notes.txt"
        target.write_text("hello", encoding="utf-8")

        res = open_file("  notes.txt  ")
        self.assertEqual(res, "Opened file: notes.txt")
        mock_startfile.assert_called_once_with(str(target.resolve()))

    @mock.patch("os.startfile", create=True, side_effect=OSError("Application launch failed"))
    def test_open_file_startfile_exception_returns_error(self, mock_startfile: mock.MagicMock) -> None:
        target = self.workspace_path / "image.png"
        target.write_bytes(b"\x89PNG")

        res = open_file("image.png")
        self.assertIn("Failed to open file 'image.png'", res)
        mock_startfile.assert_called_once_with(str(target.resolve()))


if __name__ == "__main__":
    unittest.main()
