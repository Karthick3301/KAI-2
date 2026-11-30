"""
Unit tests for Stage 3 Desktop System Tools:
take_screenshot, run_command, get_clipboard, set_clipboard.

All tests are strictly mocked:
- No real commands are executed.
- No real screenshots are captured.
- No real system clipboard state is mutated.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
from typing import Any, Dict
import unittest
from unittest import mock

import desktop.system_tools as system_tools
from desktop import (
    COMMAND_ALLOWLIST,
    DesktopLogger,
    DesktopRegistry,
    RiskLevel,
    check_safety,
    execute_desktop_tool,
    get_allowed_folder,
    get_clipboard,
    get_tool,
    run_command,
    set_allowed_folder,
    set_clipboard,
    take_screenshot,
)


class BaseSystemToolTestCase(unittest.TestCase):
    """Base setup for isolating file workspace and mocking system operations."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace_path = Path(self.temp_dir.name).resolve()
        self.orig_allowed_folder = get_allowed_folder()
        set_allowed_folder(self.workspace_path)

        # Mock screenshot capture
        self.mock_capture = mock.MagicMock()
        self.orig_capture = system_tools._capture_screenshot
        system_tools._capture_screenshot = self.mock_capture

        # Mock subprocess execution
        self.mock_run_proc = mock.MagicMock()
        self.orig_run_proc = system_tools._run_process
        system_tools._run_process = self.mock_run_proc

        # Mock clipboard functions
        self.mock_get_clip = mock.MagicMock(return_value="")
        self.mock_set_clip = mock.MagicMock()
        self.orig_get_clip = system_tools._get_clipboard_func
        self.orig_set_clip = system_tools._set_clipboard_func
        system_tools._get_clipboard_func = self.mock_get_clip
        system_tools._set_clipboard_func = self.mock_set_clip

    def tearDown(self) -> None:
        system_tools._capture_screenshot = self.orig_capture
        system_tools._run_process = self.orig_run_proc
        system_tools._get_clipboard_func = self.orig_get_clip
        system_tools._set_clipboard_func = self.orig_set_clip
        set_allowed_folder(self.orig_allowed_folder)
        self.temp_dir.cleanup()


class PreValidationTests(BaseSystemToolTestCase):
    """Ensure path and allowlist validation runs BEFORE the user confirmation prompt."""

    def test_run_command_disallowed_does_not_prompt_user(self) -> None:
        must_not_call = mock.Mock()
        disallowed_commands = [
            "python -c 'print(1)'",
            "python script.py",
            "powershell Get-Process",
            "cmd.exe /c calc",
            "format c:",
            "ipconfig /renew",
            "dir /s",
            "rmdir /s /q test",
            "",
            "   ",
        ]
        for cmd in disallowed_commands:
            result = execute_desktop_tool(
                "run_command",
                {"command": cmd},
                confirm_handler=must_not_call,
            )
            self.assertTrue(result.startswith("Error:"), (cmd, result))
            must_not_call.assert_not_called()
            self.mock_run_proc.assert_not_called()

    def test_screenshot_outside_workspace_does_not_prompt_user(self) -> None:
        must_not_call = mock.Mock()
        evil_paths = [
            "../outside.png",
            "..\\outside.png",
            "sub/../../secret.png",
            "C:\\Windows\\screen.png",
        ]
        for path in evil_paths:
            result = execute_desktop_tool(
                "take_screenshot",
                {"file_path": path},
                confirm_handler=must_not_call,
            )
            self.assertTrue(result.startswith("Error:"), (path, result))
            self.assertIn("outside the allowed folder", result)
            must_not_call.assert_not_called()
            self.mock_capture.assert_not_called()

    def test_screenshot_non_png_does_not_prompt_user(self) -> None:
        must_not_call = mock.Mock()
        bad_filenames = ["screen.jpg", "screen.jpeg", "screen.bmp", "screen.txt", "screen"]
        for fname in bad_filenames:
            result = execute_desktop_tool(
                "take_screenshot",
                {"file_path": fname},
                confirm_handler=must_not_call,
            )
            self.assertTrue(result.startswith("Error:"), (fname, result))
            self.assertIn(".png extension", result)
            must_not_call.assert_not_called()
            self.mock_capture.assert_not_called()

    def test_set_clipboard_invalid_text_does_not_prompt_user(self) -> None:
        must_not_call = mock.Mock()
        for invalid_text in [None, 12345, ["list"]]:
            result = execute_desktop_tool(
                "set_clipboard",
                {"text": invalid_text},
                confirm_handler=must_not_call,
            )
            self.assertTrue(result.startswith("Error:"), result)
            must_not_call.assert_not_called()
            self.mock_set_clip.assert_not_called()


class TakeScreenshotTests(BaseSystemToolTestCase):
    """Tests for take_screenshot tool."""

    def test_take_screenshot_default_filename(self) -> None:
        result = take_screenshot()
        self.assertTrue(result.startswith("Screenshot saved: screenshot_"))
        self.assertTrue(result.endswith(".png"))
        self.mock_capture.assert_called_once()
        saved_path = self.mock_capture.call_args[0][0]
        self.assertEqual(saved_path.parent, self.workspace_path)

    def test_take_screenshot_custom_filename(self) -> None:
        result = take_screenshot("my_screen.png")
        self.assertEqual(result, "Screenshot saved: my_screen.png")
        self.mock_capture.assert_called_once_with(self.workspace_path / "my_screen.png")

    def test_take_screenshot_nested_folder(self) -> None:
        result = take_screenshot("captures/screen.png")
        self.assertIn("captures", result)
        self.mock_capture.assert_called_once()
        saved_path = self.mock_capture.call_args[0][0]
        self.assertEqual(saved_path, self.workspace_path / "captures" / "screen.png")

    def test_take_screenshot_refuses_non_png(self) -> None:
        result = take_screenshot("image.jpg")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn(".png extension", result)
        self.mock_capture.assert_not_called()

    def test_take_screenshot_refuses_outside_path(self) -> None:
        result = take_screenshot("../escape.png")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("outside the allowed folder", result)
        self.mock_capture.assert_not_called()

    def test_take_screenshot_handles_capture_exception(self) -> None:
        self.mock_capture.side_effect = OSError("GDI+ failure")
        result = take_screenshot("fail.png")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("Failed to take screenshot", result)


class RunCommandTests(BaseSystemToolTestCase):
    """Tests for run_command tool."""

    def test_run_command_ipconfig(self) -> None:
        self.mock_run_proc.return_value = subprocess.CompletedProcess(
            args=["ipconfig"],
            returncode=0,
            stdout="Windows IP Configuration\nIPv4 Address: 192.168.1.100",
            stderr="",
        )
        result = run_command("ipconfig")
        self.assertIn("Windows IP Configuration", result)
        self.mock_run_proc.assert_called_once_with(
            ["ipconfig"],
            shell=False,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_run_command_ipconfig_all(self) -> None:
        self.mock_run_proc.return_value = subprocess.CompletedProcess(
            args=["ipconfig", "/all"],
            returncode=0,
            stdout="Host Name . . . . : DESKTOP-KAI",
            stderr="",
        )
        result = run_command("ipconfig /all")
        self.assertIn("Host Name", result)
        self.mock_run_proc.assert_called_once_with(
            ["ipconfig", "/all"],
            shell=False,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_run_command_python_version(self) -> None:
        self.mock_run_proc.return_value = subprocess.CompletedProcess(
            args=["python", "--version"],
            returncode=0,
            stdout="Python 3.13.0",
            stderr="",
        )
        result = run_command("python --version")
        self.assertEqual(result, "Python 3.13.0")
        self.mock_run_proc.assert_called_once_with(
            ["python", "--version"],
            shell=False,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_run_command_python_v_flag(self) -> None:
        self.mock_run_proc.return_value = subprocess.CompletedProcess(
            args=["python", "-V"],
            returncode=0,
            stdout="Python 3.13.0",
            stderr="",
        )
        result = run_command("python -V")
        self.assertEqual(result, "Python 3.13.0")
        self.mock_run_proc.assert_called_once_with(
            ["python", "-V"],
            shell=False,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_run_command_dir_uses_python_list_folder(self) -> None:
        (self.workspace_path / "hello.txt").write_text("world", encoding="utf-8")
        (self.workspace_path / "docs").mkdir()

        result = run_command("dir")
        # Must execute natively without subprocess (never cmd.exe or shell=True)
        self.mock_run_proc.assert_not_called()
        self.assertIn("[FILE] hello.txt", result)
        self.assertIn("[DIR]  docs", result)

    def test_run_command_never_uses_shell_true(self) -> None:
        for cmd_name, argv in COMMAND_ALLOWLIST.items():
            if argv is None:
                continue  # dir handled in Python
            self.mock_run_proc.reset_mock()
            self.mock_run_proc.return_value = subprocess.CompletedProcess(
                args=argv, returncode=0, stdout="ok", stderr=""
            )
            res = run_command(cmd_name)
            self.assertEqual(res, "ok")
            self.mock_run_proc.assert_called_once()
            _, kwargs = self.mock_run_proc.call_args
            self.assertFalse(kwargs.get("shell", False))

    def test_run_command_disallowed_prefix_or_arguments(self) -> None:
        forbidden = [
            "python -c 'print(1)'",
            "python script.py",
            "python --help",
            "ipconfig /release",
            "dir /s",
            "dir /w",
            "whoami /all",
        ]
        for cmd in forbidden:
            result = run_command(cmd)
            self.assertTrue(result.startswith("Error:"), (cmd, result))
            self.assertIn("not in the allowlist", result)
            self.mock_run_proc.assert_not_called()

    def test_run_command_timeout(self) -> None:
        self.mock_run_proc.side_effect = subprocess.TimeoutExpired(cmd=["ipconfig"], timeout=10)
        result = run_command("ipconfig")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("timed out after 10 seconds", result)

    def test_run_command_truncates_long_output(self) -> None:
        huge_output = "A" * 5000
        self.mock_run_proc.return_value = subprocess.CompletedProcess(
            args=["ipconfig"],
            returncode=0,
            stdout=huge_output,
            stderr="",
        )
        result = run_command("ipconfig")
        self.assertIn("Output truncated", result)
        self.assertTrue(len(result) < 2500)
        self.assertIn("showing first 2000 of 5000 characters", result)

    def test_run_command_nonzero_exit_code(self) -> None:
        self.mock_run_proc.return_value = subprocess.CompletedProcess(
            args=["whoami"],
            returncode=1,
            stdout="",
            stderr="Access is denied.",
        )
        result = run_command("whoami")
        self.assertIn("failed with exit code 1", result)
        self.assertIn("Access is denied.", result)

    def test_run_command_empty_output(self) -> None:
        self.mock_run_proc.return_value = subprocess.CompletedProcess(
            args=["hostname"],
            returncode=0,
            stdout="",
            stderr="",
        )
        result = run_command("hostname")
        self.assertIn("completed with exit code 0 (no output)", result)


class ClipboardTests(BaseSystemToolTestCase):
    """Tests for get_clipboard and set_clipboard tools."""

    def test_get_clipboard_success(self) -> None:
        self.mock_get_clip.return_value = "Hello Clipboard!"
        result = get_clipboard()
        self.assertEqual(result, "Hello Clipboard!")
        self.mock_get_clip.assert_called_once()

    def test_get_clipboard_empty(self) -> None:
        self.mock_get_clip.return_value = ""
        result = get_clipboard()
        self.assertEqual(result, "(Clipboard is empty)")

    def test_get_clipboard_error_handling(self) -> None:
        self.mock_get_clip.side_effect = OSError("Clipboard locked")
        result = get_clipboard()
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("Failed to read clipboard", result)

    def test_set_clipboard_success(self) -> None:
        result = set_clipboard("New text content")
        self.assertEqual(result, "Clipboard updated.")
        self.mock_set_clip.assert_called_once_with("New text content")

    def test_set_clipboard_empty_string(self) -> None:
        result = set_clipboard("")
        self.assertEqual(result, "Clipboard updated.")
        self.mock_set_clip.assert_called_once_with("")

    def test_set_clipboard_error_handling(self) -> None:
        self.mock_set_clip.side_effect = OSError("Write failed")
        result = set_clipboard("test")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("Failed to set clipboard", result)


class SystemToolRegistrationAndDispatchTests(BaseSystemToolTestCase):
    """Tests checking tool risk registration, confirmation handling, and audit logger."""

    def test_tools_registered_with_confirm_risk(self) -> None:
        for tool_name in ["take_screenshot", "run_command", "get_clipboard", "set_clipboard"]:
            tool = get_tool(tool_name)
            self.assertIsNotNone(tool, f"{tool_name} must be registered")
            self.assertEqual(tool.risk_level, RiskLevel.CONFIRM)

    def test_run_command_user_approval(self) -> None:
        self.mock_run_proc.return_value = subprocess.CompletedProcess(
            args=["python", "--version"],
            returncode=0,
            stdout="Python 3.13.0",
            stderr="",
        )
        res = execute_desktop_tool(
            "run_command",
            {"command": "python --version"},
            confirm_handler=lambda msg: True,
        )
        self.assertEqual(res, "Python 3.13.0")

    def test_run_command_user_denial(self) -> None:
        res = execute_desktop_tool(
            "run_command",
            {"command": "python --version"},
            confirm_handler=lambda msg: False,
        )
        self.assertTrue(res.startswith("Blocked:"))
        self.assertIn("denied by user", res)
        self.mock_run_proc.assert_not_called()

    def test_take_screenshot_user_approval(self) -> None:
        res = execute_desktop_tool(
            "take_screenshot",
            {"file_path": "approved.png"},
            confirm_handler=lambda msg: True,
        )
        self.assertEqual(res, "Screenshot saved: approved.png")
        self.mock_capture.assert_called_once()

    def test_take_screenshot_user_denial(self) -> None:
        res = execute_desktop_tool(
            "take_screenshot",
            {"file_path": "denied.png"},
            confirm_handler=lambda msg: False,
        )
        self.assertTrue(res.startswith("Blocked:"))
        self.mock_capture.assert_not_called()

    def test_clipboard_user_approval_and_denial(self) -> None:
        # Approval
        res_ok = execute_desktop_tool(
            "set_clipboard",
            {"text": "approved copy"},
            confirm_handler=lambda msg: True,
        )
        self.assertEqual(res_ok, "Clipboard updated.")
        self.mock_set_clip.assert_called_once_with("approved copy")

        # Denial
        res_deny = execute_desktop_tool(
            "set_clipboard",
            {"text": "denied copy"},
            confirm_handler=lambda msg: False,
        )
        self.assertTrue(res_deny.startswith("Blocked:"))


if __name__ == "__main__":
    unittest.main()
