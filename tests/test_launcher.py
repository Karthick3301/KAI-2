"""
Unit tests for KAI launcher: port checking, server readiness, pywebview fallback,
and command-line flag parsing.
"""

from __future__ import annotations

import builtins
import contextlib
import io
import json
import socket
import sys
import unittest
from unittest import mock

from kai.web import launcher
from main import parse_arguments


class TestPortHandling(unittest.TestCase):
    def test_port_in_use_detection_with_live_socket(self):
        """Test is_port_in_use accurately detects open and closed ports."""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            port = s.getsockname()[1]

            # While socket is listening, port should be in use
            self.assertTrue(launcher.is_port_in_use(port, host="127.0.0.1"))

        # Once closed, port should be free
        self.assertFalse(launcher.is_port_in_use(port, host="127.0.0.1"))

    def test_is_kai_server_true(self):
        """Test is_kai_server returns True when endpoint returns KAI signature."""
        fake_response = mock.MagicMock()
        fake_response.status = 200
        fake_response.headers = {"Server": "KAIWeb/1.0"}
        fake_response.read.return_value = json.dumps({"chat_id": "test", "provider": "ollama"}).encode("utf-8")
        fake_response.__enter__.return_value = fake_response

        with mock.patch("urllib.request.urlopen", return_value=fake_response):
            self.assertTrue(launcher.is_kai_server(8000))

    def test_is_kai_server_false_on_connection_error(self):
        """Test is_kai_server returns False when server is unreachable."""
        with mock.patch("urllib.request.urlopen", side_effect=OSError("Connection refused")):
            self.assertFalse(launcher.is_kai_server(8000))

    def test_is_kai_server_false_on_different_server(self):
        """Test is_kai_server returns False when endpoint returns foreign payload."""
        fake_response = mock.MagicMock()
        fake_response.status = 200
        fake_response.headers = {"Server": "Apache/2.4"}
        fake_response.read.return_value = b"<html>Apache</html>"
        fake_response.__enter__.return_value = fake_response

        with mock.patch("urllib.request.urlopen", return_value=fake_response):
            self.assertFalse(launcher.is_kai_server(8000))

    def test_get_target_port_when_port_is_free(self):
        """When default port is free, get_target_port returns (port, False)."""
        with mock.patch("kai.web.launcher.is_port_in_use", return_value=False):
            port, already_running = launcher.get_target_port(8000)
            self.assertEqual(port, 8000)
            self.assertFalse(already_running)

    def test_get_target_port_when_kai_is_already_running(self):
        """When KAI is already running on the port, get_target_port reuses it."""
        with mock.patch("kai.web.launcher.is_port_in_use", return_value=True), \
             mock.patch("kai.web.launcher.is_kai_server", return_value=True):
            port, already_running = launcher.get_target_port(8000)
            self.assertEqual(port, 8000)
            self.assertTrue(already_running)

    def test_get_target_port_when_another_app_uses_port(self):
        """When another app uses default port, pick the next available port and notify."""
        def fake_is_port_in_use(p, host="127.0.0.1"):
            # 8000 and 8001 are in use; 8002 is free
            return p in (8000, 8001)

        with mock.patch("kai.web.launcher.is_port_in_use", side_effect=fake_is_port_in_use), \
             mock.patch("kai.web.launcher.is_kai_server", return_value=False):
            with io.StringIO() as buf, contextlib.redirect_stdout(buf):
                port, already_running = launcher.get_target_port(8000)
                output = buf.getvalue()

            self.assertEqual(port, 8002)
            self.assertFalse(already_running)
            self.assertIn("Port 8000 is in use by another application. Using port 8002 instead.", output)


class TestServerReadyWait(unittest.TestCase):
    def test_wait_for_server_success(self):
        """Test wait_for_server returns True when server responds 200."""
        fake_response = mock.MagicMock()
        fake_response.status = 200
        fake_response.__enter__.return_value = fake_response

        with mock.patch("urllib.request.urlopen", return_value=fake_response):
            self.assertTrue(launcher.wait_for_server("http://127.0.0.1:8000", timeout=1.0))

    def test_wait_for_server_timeout(self):
        """Test wait_for_server returns False when server does not respond within timeout."""
        with mock.patch("urllib.request.urlopen", side_effect=OSError("Timeout")):
            self.assertFalse(launcher.wait_for_server("http://127.0.0.1:8000", timeout=0.1, poll_interval=0.02))


class TestPywebviewFallback(unittest.TestCase):
    @mock.patch("kai.web.launcher.open_browser")
    def test_fallback_to_browser_when_pywebview_missing(self, mock_browser):
        """When pywebview is not installed, print install message and fall back to browser."""
        orig_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if name == "webview":
                raise ImportError("No module named 'webview'")
            return orig_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=mock_import):
            with io.StringIO() as buf, contextlib.redirect_stdout(buf):
                result = launcher.launch_window("http://127.0.0.1:8000")
                output = buf.getvalue()

        self.assertFalse(result)
        mock_browser.assert_called_once_with("http://127.0.0.1:8000")
        self.assertIn("pywebview is not installed", output)
        self.assertIn("Install it with: pip install pywebview", output)
        self.assertIn("Falling back to opening the default browser...", output)

    @mock.patch("kai.web.launcher.open_browser")
    def test_native_window_opened_when_pywebview_installed(self, mock_browser):
        """When pywebview is installed, open native window with correct settings."""
        mock_webview = mock.MagicMock()
        with mock.patch.dict("sys.modules", {"webview": mock_webview}):
            result = launcher.launch_window("http://127.0.0.1:8000")

        self.assertTrue(result)
        mock_browser.assert_not_called()
        mock_webview.create_window.assert_called_once_with(
            title="KAI",
            url="http://127.0.0.1:8000",
            width=1100,
            height=750,
            min_size=(800, 600),
        )
        mock_webview.start.assert_called_once()


class TestFlagParsing(unittest.TestCase):
    def test_flag_parsing_modes(self):
        """Test flag parsing chooses the right mode for --web, --window, no flag, and --cli."""
        # No flag -> defaults to web
        args_default = parse_arguments([])
        self.assertEqual(launcher.get_launch_mode(args_default), "web")

        # --web -> web
        args_web = parse_arguments(["--web"])
        self.assertEqual(launcher.get_launch_mode(args_web), "web")

        # --window -> window
        args_window = parse_arguments(["--window"])
        self.assertEqual(launcher.get_launch_mode(args_window), "window")

        # --cli -> cli
        args_cli = parse_arguments(["--cli"])
        self.assertEqual(launcher.get_launch_mode(args_cli), "cli")

    def test_custom_port_and_flags(self):
        """Test --port and common flags are properly parsed."""
        args = parse_arguments(["--window", "--port", "9050", "--no-tools", "--clear"])
        self.assertEqual(launcher.get_launch_mode(args), "window")
        self.assertEqual(args.port, 9050)
        self.assertTrue(args.no_tools)
        self.assertTrue(args.clear)

    def test_ui_flag_and_url_generation(self):
        """Test --ui flag chooses classic or hud, generating the right URL."""
        # Default UI is classic
        args_default = parse_arguments([])
        self.assertEqual(args_default.ui, "classic")
        self.assertEqual(launcher.get_launch_url(port=8000, ui=args_default.ui), "http://127.0.0.1:8000")

        # Explicit classic
        args_classic = parse_arguments(["--ui", "classic"])
        self.assertEqual(args_classic.ui, "classic")
        self.assertEqual(launcher.get_launch_url(port=8000, ui=args_classic.ui), "http://127.0.0.1:8000")

        # Explicit hud
        args_hud = parse_arguments(["--ui", "hud"])
        self.assertEqual(args_hud.ui, "hud")
        self.assertEqual(launcher.get_launch_url(port=8000, ui=args_hud.ui), "http://127.0.0.1:8000/hud")

        # Custom port + hud
        args_port_hud = parse_arguments(["--port", "9050", "--ui", "hud"])
        self.assertEqual(launcher.get_launch_url(port=args_port_hud.port, ui=args_port_hud.ui), "http://127.0.0.1:9050/hud")


class TestServerShutdown(unittest.TestCase):
    def test_shutdown_server_stops_reminders_cpu_sampler_and_recording(self):
        from kai.web import web_server

        fake_server = mock.MagicMock()
        fake_recorder = mock.MagicMock()
        fake_state = mock.MagicMock()
        fake_state.ptt_recorder = fake_recorder
        fake_server.state = fake_state

        with mock.patch.object(web_server, "stop_cpu_sampler") as mock_stop_cpu:
            web_server.shutdown_server(fake_server)

        fake_state.stop_reminders.assert_called_once()
        mock_stop_cpu.assert_called_once()
        fake_server.shutdown.assert_called_once()
        fake_server.server_close.assert_called_once()

    def test_launch_window_close_and_failure_both_shutdown_cleanly(self):
        from kai.web import web_server

        for should_fail in (False, True):
            fake_server = mock.MagicMock()
            with mock.patch("kai.web.launcher.get_target_port", return_value=(8000, False)), \
                 mock.patch("kai.web.launcher.create_server", return_value=fake_server), \
                 mock.patch("kai.web.launcher.start_server_thread"), \
                 mock.patch("kai.web.launcher.wait_for_server", return_value=True), \
                 mock.patch.object(web_server, "stop_cpu_sampler") as mock_stop_cpu:
                if should_fail:
                    with mock.patch("kai.web.launcher.launch_window", side_effect=RuntimeError("window boom")):
                        with self.assertRaises(RuntimeError):
                            launcher.launch(mode="window", port=8000)
                else:
                    with mock.patch("kai.web.launcher.launch_window", return_value=True):
                        launcher.launch(mode="window", port=8000)

                fake_server.state.stop_reminders.assert_called_once()
                mock_stop_cpu.assert_called_once()
                fake_server.shutdown.assert_called_once()
                fake_server.server_close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
