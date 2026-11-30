"""
Unit tests for KAI Desktop Control - Stage 1.
Covers tool registry, safety checks, audit logger, and safe tools (open_url, open_app).
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from desktop import (
    DesktopLogger,
    DesktopRegistry,
    DesktopTool,
    RiskLevel,
    check_safety,
    default_confirm_handler,
    execute_desktop_tool,
    open_app,
    open_url,
)


class DesktopRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reg = DesktopRegistry()

    def test_register_and_get_tool(self) -> None:
        def sample_tool(msg: str) -> str:
            """Sample docstring."""
            return f"Echo: {msg}"

        tool = self.reg.register(sample_tool, name="echo", risk_level=RiskLevel.SAFE)
        self.assertEqual(tool.name, "echo")
        self.assertEqual(tool.risk_level, RiskLevel.SAFE)
        self.assertEqual(tool.description, "Sample docstring.")

        retrieved = self.reg.get("echo")
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.name, "echo")

    def test_register_decorator(self) -> None:
        @self.reg.register(name="decorated_tool", risk_level="confirm", description="Decorated description")
        def my_action() -> str:
            return "ok"

        tool = self.reg.get("decorated_tool")
        self.assertIsNotNone(tool)
        self.assertEqual(tool.risk_level, RiskLevel.CONFIRM)
        self.assertEqual(tool.description, "Decorated description")
        self.assertEqual(my_action(), "ok")

    def test_register_existing_desktop_tool(self) -> None:
        tool_obj = DesktopTool(name="manual", func=lambda: "done", risk_level="blocked")
        self.reg.register(tool_obj)
        self.assertEqual(self.reg.get("manual").risk_level, RiskLevel.BLOCKED)

    def test_invalid_risk_level_raises(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            DesktopTool(name="bad", func=lambda: None, risk_level="critical")
        self.assertIn("Invalid risk level", str(ctx.exception))

    def test_list_tools_and_clear(self) -> None:
        self.reg.register(lambda: 1, name="t1")
        self.reg.register(lambda: 2, name="t2")
        names = [t.name for t in self.reg.list_tools()]
        self.assertIn("t1", names)
        self.assertIn("t2", names)

        self.reg.clear()
        self.assertEqual(len(self.reg.list_tools()), 0)

    def test_set_risk_level_and_unregister(self) -> None:
        self.reg.register(lambda: 1, name="t1", risk_level="safe")
        self.reg.set_risk_level("t1", "blocked")
        self.assertEqual(self.reg.get("t1").risk_level, RiskLevel.BLOCKED)

        with self.assertRaises(KeyError):
            self.reg.set_risk_level("nonexistent", "safe")

        unregistered = self.reg.unregister("t1")
        self.assertIsNotNone(unregistered)
        self.assertIsNone(self.reg.get("t1"))


class SafetyCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reg = DesktopRegistry()
        self.safe_tool = self.reg.register(lambda: "safe", name="safe_tool", risk_level="safe")
        self.confirm_tool = self.reg.register(lambda: "confirm", name="confirm_tool", risk_level="confirm")
        self.blocked_tool = self.reg.register(lambda: "blocked", name="blocked_tool", risk_level="blocked")

    def test_safe_tool_bypasses_confirmation(self) -> None:
        must_not_call = mock.Mock()
        allowed, reason = check_safety(self.safe_tool, confirm_handler=must_not_call, registry=self.reg)
        self.assertTrue(allowed)
        self.assertEqual(reason, "Safe to execute")
        must_not_call.assert_not_called()

    def test_confirm_tool_calls_handler_and_allows_when_true(self) -> None:
        calls = []

        def approve_handler(msg: str) -> bool:
            calls.append(msg)
            return True

        allowed, reason = check_safety(
            self.confirm_tool,
            arguments={"path": "C:\\test"},
            confirm_handler=approve_handler,
            registry=self.reg,
        )
        self.assertTrue(allowed)
        self.assertEqual(reason, "Approved by user")
        self.assertEqual(len(calls), 1)
        self.assertIn("confirm_tool", calls[0])
        self.assertIn("test", calls[0])

    def test_confirm_tool_denies_when_handler_returns_false(self) -> None:
        deny_handler = lambda msg: False
        allowed, reason = check_safety(
            self.confirm_tool,
            confirm_handler=deny_handler,
            registry=self.reg,
        )
        self.assertFalse(allowed)
        self.assertIn("Blocked: Execution of 'confirm_tool' was denied by user.", reason)

    def test_confirm_tool_denies_when_handler_raises(self) -> None:
        def broken_handler(msg: str) -> bool:
            raise RuntimeError("UI closed")

        allowed, reason = check_safety(
            self.confirm_tool,
            confirm_handler=broken_handler,
            registry=self.reg,
        )
        self.assertFalse(allowed)
        self.assertIn("Confirmation handler encountered an error", reason)

    def test_blocked_tool_rejected_immediately_without_handler(self) -> None:
        must_not_call = mock.Mock()
        allowed, reason = check_safety(self.blocked_tool, confirm_handler=must_not_call, registry=self.reg)
        self.assertFalse(allowed)
        self.assertIn("Blocked: Tool 'blocked_tool' is blocked by security policy.", reason)
        must_not_call.assert_not_called()

    def test_default_confirm_handler_inputs(self) -> None:
        for val, expected in [
            ("y", True),
            ("Y", True),
            ("yes", True),
            ("YES", True),
            ("n", False),
            ("no", False),
            ("", False),
            ("cancel", False),
        ]:
            with mock.patch("builtins.input", return_value=val):
                self.assertEqual(default_confirm_handler("Allow action?"), expected)

        with mock.patch("builtins.input", side_effect=EOFError):
            self.assertFalse(default_confirm_handler("Allow action?"))


class DesktopLoggerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.mkdtemp()
        self.log_file = Path(self.tmp_dir) / "test_actions.log"
        self.logger = DesktopLogger(log_file=self.log_file)

    def tearDown(self) -> None:
        if self.log_file.exists():
            try:
                self.log_file.unlink()
            except OSError:
                pass

    def test_in_memory_and_file_logging(self) -> None:
        entry = self.logger.log(
            tool_name="open_url",
            arguments={"url": "https://example.com"},
            risk_level="safe",
            decision="SUCCESS",
            output="Opened URL: https://example.com",
        )
        self.assertEqual(entry.tool_name, "open_url")
        self.assertEqual(entry.decision, "SUCCESS")
        self.assertEqual(len(self.logger.get_history()), 1)

        # Verify disk log
        self.assertTrue(self.log_file.exists())
        content = self.log_file.read_text(encoding="utf-8")
        self.assertIn("open_url", content)
        self.assertIn("https://example.com", content)
        self.assertIn("SUCCESS", content)

    def test_clear_history(self) -> None:
        self.logger.log("t1", {}, "safe", "SUCCESS", "")
        self.logger.clear_history()
        self.assertEqual(len(self.logger.get_history()), 0)


class OpenUrlTests(unittest.TestCase):
    @mock.patch("webbrowser.open", return_value=True)
    def test_open_valid_http_and_https_urls(self, mock_web_open: mock.MagicMock) -> None:
        for valid_url in ["https://example.com", "http://localhost:8080/dashboard", "https://news.ycombinator.com"]:
            result = open_url(valid_url)
            self.assertEqual(result, f"Opened URL: {valid_url}")
            mock_web_open.assert_called_with(valid_url, new=2)

    @mock.patch("webbrowser.open")
    def test_reject_dangerous_and_invalid_urls(self, mock_web_open: mock.MagicMock) -> None:
        dangerous_urls = [
            "file:///C:/Windows/System32/cmd.exe",
            "javascript:alert(document.cookie)",
            "powershell:Start-Process calc",
            "data:text/html,<script>alert(1)</script>",
            "ftp://ftp.example.com",
            "",
            "   ",
            "just-a-string",
        ]
        for url in dangerous_urls:
            result = open_url(url)
            self.assertTrue(result.startswith("Error:"), (url, result))
            mock_web_open.assert_not_called()

    @mock.patch("webbrowser.open", return_value=False)
    def test_browser_launch_failure_returns_error(self, mock_web_open: mock.MagicMock) -> None:
        result = open_url("https://example.com")
        self.assertIn("Error: Could not launch browser", result)


class OpenAppTests(unittest.TestCase):
    @mock.patch("os.startfile", create=True)
    def test_open_common_app_aliases(self, mock_startfile: mock.MagicMock) -> None:
        test_cases = [
            ("calc", "calc.exe"),
            ("calculator", "calc.exe"),
            ("notepad", "notepad.exe"),
            ("paint", "mspaint.exe"),
            ("explorer", "explorer.exe"),
            ("chrome", "chrome.exe"),
            ("google chrome", "chrome.exe"),
            ("edge", "msedge.exe"),
            ("microsoft edge", "msedge.exe"),
            ("brave", "brave.exe"),
            ("brave browser", "brave.exe"),
            ("firefox", "firefox.exe"),
            ("mozilla firefox", "firefox.exe"),
        ]
        for name, expected_exe in test_cases:
            result = open_app(name)
            self.assertEqual(result, f"Opened {name}")
            mock_startfile.assert_called_with(expected_exe)

    @mock.patch("os.startfile", create=True)
    def test_reject_terminal_applications(self, mock_startfile: mock.MagicMock) -> None:
        terminal_apps = ["cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "command prompt", "bash", "wsl", "wt"]
        for term_app in terminal_apps:
            result = open_app(term_app)
            self.assertTrue(result.startswith("Error:"), (term_app, result))
            self.assertIn("Terminal applications", result)
            mock_startfile.assert_not_called()

    @mock.patch("os.startfile", create=True)
    def test_open_custom_app_rejected_when_not_in_alias_list(self, mock_startfile: mock.MagicMock) -> None:
        result = open_app("code.exe")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("not in the allowed list", result)
        mock_startfile.assert_not_called()

    @mock.patch("os.startfile", create=True)
    def test_reject_shell_injection_characters(self, mock_startfile: mock.MagicMock) -> None:
        malicious_inputs = [
            "calc & notepad",
            "calc | dir",
            "notepad; echo evil",
            "calc > output.txt",
            "notepad < input.txt",
            "notepad\necho 1",
            "calc^dir",
            "%USERPROFILE%",
        ]
        for bad_app in malicious_inputs:
            result = open_app(bad_app)
            self.assertTrue(result.startswith("Error:"), (bad_app, result))
            mock_startfile.assert_not_called()

    @mock.patch("os.startfile", create=True)
    def test_missing_app_rejected_as_not_in_allowed_list(self, mock_startfile: mock.MagicMock) -> None:
        result = open_app("missing_app_xyz")
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("not in the allowed list", result)
        mock_startfile.assert_not_called()

    @mock.patch("os.startfile", create=True, side_effect=FileNotFoundError("not found"))
    def test_startfile_file_not_found_returns_error(self, mock_startfile: mock.MagicMock) -> None:
        result = open_app("notepad")
        self.assertEqual(result, "Error: Application 'notepad' not found.")
        mock_startfile.assert_called_once_with("notepad.exe")

    @mock.patch("os.startfile", create=True, side_effect=OSError("ShellExecute failed"))
    def test_startfile_os_error_returns_error(self, mock_startfile: mock.MagicMock) -> None:
        result = open_app("calc")
        self.assertEqual(result, "Error: Failed to open 'calc': ShellExecute failed")
        mock_startfile.assert_called_once_with("calc.exe")

    def test_open_app_validate_hook(self) -> None:
        self.assertTrue(hasattr(open_app, "validate"))
        valid, err = open_app.validate({"app_name": "notepad"})
        self.assertTrue(valid)
        self.assertEqual(err, "")

        valid, err = open_app.validate({"app_name": "unknown_app"})
        self.assertFalse(valid)
        self.assertIn("not in the allowed list", err)

        valid, err = open_app.validate({"app_name": "cmd"})
        self.assertFalse(valid)
        self.assertIn("Terminal applications", err)

    def test_empty_app_name_returns_error(self) -> None:
        result = open_app("")
        self.assertEqual(result, "Error: Application name is required.")

    def test_foreground_helpers(self) -> None:
        from desktop.tools import (
            _bring_app_to_front,
            _bring_hwnd_to_front,
            _find_hwnds_for_executable,
            _grant_foreground_permission,
        )

        # 1. Test _grant_foreground_permission handles execution gracefully
        _grant_foreground_permission()

        # 2. Test _bring_hwnd_to_front with mocked user32
        with mock.patch("ctypes.windll.user32") as mock_user32:
            _bring_hwnd_to_front(12345)
            mock_user32.ShowWindow.assert_called_once_with(12345, 9)
            mock_user32.BringWindowToTop.assert_called_once_with(12345)
            mock_user32.SetForegroundWindow.assert_called_once_with(12345)

        # 3. Test _bring_app_to_front when windows are found
        with mock.patch("desktop.tools._find_hwnds_for_executable", return_value=[9999]) as mock_find, \
             mock.patch("desktop.tools._bring_hwnd_to_front") as mock_bring:
            res = _bring_app_to_front("notepad.exe", max_retries=1)
            self.assertTrue(res)
            mock_find.assert_called_once_with("notepad.exe")
            mock_bring.assert_called_once_with(9999)

        # 4. Test non-win32 platform returns empty/False
        with mock.patch("sys.platform", "linux"):
            self.assertEqual(_find_hwnds_for_executable("notepad.exe"), [])
            self.assertFalse(_bring_app_to_front("notepad.exe"))


class ExecutionDispatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reg = DesktopRegistry()
        self.tmp_dir = tempfile.mkdtemp()
        self.logger = DesktopLogger(log_file=Path(self.tmp_dir) / "dispatch.log")

        self.reg.register(lambda x: f"Safe result: {x}", name="safe_echo", risk_level="safe")
        self.reg.register(lambda x: f"Confirmed result: {x}", name="confirm_echo", risk_level="confirm")
        self.reg.register(lambda: "Never runs", name="blocked_tool", risk_level="blocked")

    def test_execute_safe_tool(self) -> None:
        res = execute_desktop_tool(
            "safe_echo",
            {"x": "hello"},
            registry=self.reg,
            logger=self.logger,
        )
        self.assertEqual(res, "Safe result: hello")
        logs = self.logger.get_history()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].decision, "SUCCESS")

    def test_execute_confirm_tool_approved(self) -> None:
        res = execute_desktop_tool(
            "confirm_echo",
            {"x": "proceed"},
            confirm_handler=lambda msg: True,
            registry=self.reg,
            logger=self.logger,
        )
        self.assertEqual(res, "Confirmed result: proceed")
        logs = self.logger.get_history()
        self.assertEqual(logs[-1].decision, "SUCCESS")

    def test_execute_confirm_tool_denied(self) -> None:
        res = execute_desktop_tool(
            "confirm_echo",
            {"x": "blocked_attempt"},
            confirm_handler=lambda msg: False,
            registry=self.reg,
            logger=self.logger,
        )
        self.assertTrue(res.startswith("Blocked:"))
        logs = self.logger.get_history()
        self.assertEqual(logs[-1].decision, "DENIED")

    def test_execute_blocked_tool(self) -> None:
        res = execute_desktop_tool(
            "blocked_tool",
            {},
            registry=self.reg,
            logger=self.logger,
        )
        self.assertTrue(res.startswith("Blocked:"))
        logs = self.logger.get_history()
        self.assertEqual(logs[-1].decision, "BLOCKED")

    def test_execute_unknown_tool(self) -> None:
        res = execute_desktop_tool("missing", {}, registry=self.reg, logger=self.logger)
        self.assertTrue(res.startswith("Error: Tool 'missing' not found"))
        logs = self.logger.get_history()
        self.assertEqual(logs[-1].decision, "ERROR")

    def test_execute_tool_exception_handling(self) -> None:
        def crash() -> None:
            raise ValueError("Something broke")

        self.reg.register(crash, name="crash_tool", risk_level="safe")
        res = execute_desktop_tool("crash_tool", {}, registry=self.reg, logger=self.logger)
        self.assertEqual(res, "Error: Something broke")
        logs = self.logger.get_history()
        self.assertEqual(logs[-1].decision, "ERROR")


if __name__ == "__main__":
    unittest.main()
