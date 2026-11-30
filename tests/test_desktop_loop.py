"""
Unit tests for Stage 4: Connecting Desktop Control to KAI's Tool-Calling Loop.
Tests cover:
- Disabled by default (DESKTOP_CONTROL=off) vs enabled (DESKTOP_CONTROL=on).
- Mocked providers: Mistral, Gemini, Ollama executing desktop tools.
- Confirmation behaviors:
  * CLI keyboard prompt (y/n).
  * Voice mode fail-closed (denied by default for confirm-risk tools).
  * Web UI fail-closed (denied by default for confirm-risk tools).
  * open_url and open_app sensitive-after-web rule (requires confirmation in CLI, denied in web and voice).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any, Dict, List, Optional
import unittest
from unittest import mock

import kai.core.assistant as A
from kai.core.config import Config
import desktop.tools as dt_tools
from kai.tools import tools


class FakeSSEResponse:
    """Mock requests streaming and non-streaming response."""

    def __init__(self, lines: List[str], json_data: Optional[Dict[str, Any]] = None, status_code: int = 200) -> None:
        self.lines = lines
        self._json_data = json_data
        self.status_code = status_code
        self.encoding = "utf-8"

    def raise_for_status(self) -> None:
        pass

    def iter_lines(self, decode_unicode: bool = True):
        for line in self.lines:
            yield line

    def json(self) -> Dict[str, Any]:
        if self._json_data is not None:
            return self._json_data
        for line in self.lines:
            clean = line.strip()
            if clean.startswith("data: "):
                data = clean[6:].strip()
                if data == "[DONE]":
                    continue
                try:
                    return json.loads(data)
                except Exception:
                    pass
            elif clean:
                try:
                    return json.loads(clean)
                except Exception:
                    pass
        return {}

    def close(self) -> None:
        pass


def sse_data(obj: Any) -> str:
    return "data: " + json.dumps(obj)


class DesktopControlLoopTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_env = dict(os.environ)
        self.tmp_dir = tempfile.mkdtemp()
        self.ws_dir = Path(self.tmp_dir) / "ws"
        self.ws_dir.mkdir(parents=True, exist_ok=True)

        # Base test configuration (mock cloud keys, auto_save off)
        self.env_base = {
            "AUTO_SAVE": "false",
            "WORKSPACE_DIR": str(self.ws_dir),
            "CHAT_HISTORY_FILE": str(Path(self.tmp_dir) / "h.jsonl"),
            "MEMORY_FILE": str(Path(self.tmp_dir) / "m.json"),
            "PERSONA_FILE": str(Path(self.tmp_dir) / "p.json"),
            "DESKTOP_CONTROL": "on",
            "PLAIN_TEXT": "true",
        }
        os.environ.update(self.env_base)

        # Save original registry functions and ensure restoration
        self.orig_web_fetch = tools.TOOLS_REGISTRY["web_fetch"].func
        self.orig_web_search = tools.TOOLS_REGISTRY["web_search"].func
        self.addCleanup(self._restore_registry_funcs)

        # Mock startfile in desktop.tools so no real processes spawn
        self.mock_startfile = mock.patch.object(dt_tools.os, "startfile", create=True).start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(lambda: shutil.rmtree(self.tmp_dir, ignore_errors=True))
        self.addCleanup(lambda: tools.register_desktop_tools(False))
        self.addCleanup(self._restore_env)

    def _restore_registry_funcs(self) -> None:
        tools.TOOLS_REGISTRY["web_fetch"].func = self.orig_web_fetch
        tools.TOOLS_REGISTRY["web_search"].func = self.orig_web_search

    def _restore_env(self) -> None:
        os.environ.clear()
        os.environ.update(self._orig_env)

    def tearDown(self) -> None:
        pass

    def _make_bot(self, provider: str = "mistral", desktop_control: bool = True, **extra_env) -> A.Assistant:
        env = dict(self.env_base)
        env["MODEL_PROVIDER"] = provider
        env["DESKTOP_CONTROL"] = "on" if desktop_control else "off"
        if provider == "mistral":
            env["MISTRAL_API_KEY"] = "fake-mistral"
        elif provider == "gemini":
            env["GEMINI_API_KEY"] = "fake-gemini"
        env.update(extra_env)

        with mock.patch.dict(os.environ, env, clear=True):
            cfg = Config()
            bot = A.Assistant(cfg)
            return bot

    # --- 1. Off-by-Default Tests ---

    def test_desktop_control_disabled_by_default(self) -> None:
        bot = self._make_bot(provider="mistral", desktop_control=False)
        tool_names = [t["function"]["name"] for t in tools.get_openai_tools()]
        for dt_name in tools.DESKTOP_TOOL_NAMES:
            self.assertNotIn(dt_name, tool_names)

        # Direct execution of desktop tool should fail
        res = tools.execute_tool("open_app", {"app_name": "calc"})
        self.assertIn("not found", res)

        # System prompt should not list desktop control tools
        prompt = bot._build_system_prompt()
        self.assertNotIn("desktop control tools", prompt)
        self.assertIn("open apps, or control the computer; never say you can", prompt)

    def test_desktop_control_enabled_registers_tools(self) -> None:
        bot = self._make_bot(provider="mistral", desktop_control=True)
        tool_names = [t["function"]["name"] for t in tools.get_openai_tools()]
        for dt_name in tools.DESKTOP_TOOL_NAMES:
            self.assertIn(dt_name, tool_names)

        # System prompt should mention desktop control tools
        prompt = bot._build_system_prompt()
        self.assertIn("desktop control tools", prompt)
        self.assertIn("open_app can open allowed applications", prompt)

    # --- 2. Mocked Provider Loops ---

    def test_mistral_tool_calling_loop_open_app(self) -> None:
        bot = self._make_bot(provider="mistral", desktop_control=True)

        # Turn 1: Mistral asks to call open_app
        call_chunk = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "call_123",
                        "function": {
                            "name": "open_app",
                            "arguments": json.dumps({"app_name": "calc"}),
                        },
                    }]
                }
            }]
        }
        # Turn 2: Mistral provides final answer reading tool result
        final_chunk = {
            "choices": [{
                "delta": {"content": "I have opened the calculator for you."}
            }]
        }

        responses = [
            FakeSSEResponse([sse_data(call_chunk), "data: [DONE]"]),
            FakeSSEResponse([sse_data(final_chunk), "data: [DONE]"]),
        ]
        resp_iter = iter(responses)

        with mock.patch("kai.core.assistant.request_with_retry", side_effect=lambda *a, **k: next(resp_iter)):
            reply = bot.chat("Please open calculator", on_token=lambda t: None)

        self.assertEqual(reply, "I have opened the calculator for you.")
        self.mock_startfile.assert_called_once_with("calc.exe")

        # Check tool message in history
        tool_msgs = [m for m in bot.chat_history.messages if m.role == "tool"]
        self.assertEqual(len(tool_msgs), 1)
        self.assertEqual(tool_msgs[0].name, "open_app")
        self.assertEqual(tool_msgs[0].content, "Opened calc")

    def test_gemini_tool_calling_loop_open_app(self) -> None:
        bot = self._make_bot(provider="gemini", desktop_control=True)

        # Turn 1: Gemini returns functionCall
        call_chunk = {
            "candidates": [{
                "content": {
                    "parts": [{
                        "functionCall": {
                            "name": "open_app",
                            "args": {"app_name": "notepad"},
                            "id": "call_gemini_999",
                        }
                    }]
                }
            }]
        }
        # Turn 2: Gemini gives final answer
        final_chunk = {
            "candidates": [{
                "content": {
                    "parts": [{"text": "Notepad is now open."}]
                }
            }]
        }

        responses = [
            FakeSSEResponse([sse_data(call_chunk), "data: [DONE]"]),
            FakeSSEResponse([sse_data(final_chunk), "data: [DONE]"]),
        ]
        resp_iter = iter(responses)

        captured_requests = []

        def fake_request(*args, **kwargs):
            captured_requests.append(kwargs)
            return next(resp_iter)

        with mock.patch("kai.core.assistant.request_with_retry", side_effect=fake_request):
            reply = bot.chat("Open notepad", on_token=lambda t: None)

        self.assertEqual(reply, "Notepad is now open.")
        self.mock_startfile.assert_called_once_with("notepad.exe")

        # Verify Gemini request payload included functionDeclarations for desktop tools
        first_payload = captured_requests[0]["json"]
        declarations = first_payload["tools"][0]["functionDeclarations"]
        dec_names = [d["name"] for d in declarations]
        self.assertIn("open_app", dec_names)
        self.assertIn("run_command", dec_names)

        # Verify second request included functionResponse turn
        second_payload = captured_requests[1]["json"]
        second_contents = second_payload["contents"]
        last_turn = second_contents[-1]
        self.assertEqual(last_turn["role"], "user")
        self.assertEqual(last_turn["parts"][0]["functionResponse"]["name"], "open_app")
        self.assertEqual(last_turn["parts"][0]["functionResponse"]["response"]["content"], "Opened notepad")

    def test_ollama_tool_calling_loop_open_app(self) -> None:
        bot = self._make_bot(provider="ollama", desktop_control=True)

        call_data = {
            "message": {
                "role": "assistant",
                "tool_calls": [{
                    "id": "call_ollama_1",
                    "function": {
                        "name": "open_app",
                        "arguments": {"app_name": "paint"},
                    },
                }],
            }
        }
        final_data = {
            "message": {
                "role": "assistant",
                "content": "Paint is opened.",
            }
        }

        responses = [
            FakeSSEResponse([json.dumps(call_data)]),
            FakeSSEResponse([json.dumps(final_data)]),
        ]
        resp_iter = iter(responses)

        captured_requests = []

        def fake_request(*args, **kwargs):
            captured_requests.append(kwargs)
            return next(resp_iter)

        with mock.patch("kai.core.assistant.request_with_retry", side_effect=fake_request):
            reply = bot.chat("Open paint", on_token=lambda t: None)

        self.assertEqual(reply, "Paint is opened.")
        self.mock_startfile.assert_called_once_with("mspaint.exe")

        # Verify tools were sent in Ollama request
        first_payload = captured_requests[0]["json"]
        ollama_tool_names = [t["function"]["name"] for t in first_payload["tools"]]
        self.assertIn("open_app", ollama_tool_names)

    # --- 3. Confirmation Handling Across Interfaces ---

    def test_cli_confirm_risk_tool_allowed_on_yes(self) -> None:
        bot = self._make_bot(provider="mistral", desktop_control=True)

        # CLI wiring: user types 'y'
        prompts = []

        def mock_desktop_confirm(msg: str) -> bool:
            prompts.append(msg)
            return True

        bot.desktop_confirm = mock_desktop_confirm

        call_chunk = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "c1",
                        "function": {
                            "name": "run_command",
                            "arguments": json.dumps({"command": "python --version"}),
                        },
                    }]
                }
            }]
        }
        final_chunk = {
            "choices": [{
                "delta": {"content": "Python is version 3.13."}
            }]
        }

        responses = [
            FakeSSEResponse([sse_data(call_chunk), "data: [DONE]"]),
            FakeSSEResponse([sse_data(final_chunk), "data: [DONE]"]),
        ]
        resp_iter = iter(responses)

        with mock.patch("kai.core.assistant.request_with_retry", side_effect=lambda *a, **k: next(resp_iter)), \
             mock.patch("desktop.system_tools._run_process") as mock_proc:
            mock_proc.return_value = mock.MagicMock(returncode=0, stdout="Python 3.13.0", stderr="")
            reply = bot.chat("Check python version", on_token=lambda t: None)

        self.assertEqual(len(prompts), 1)
        self.assertIn("run_command", prompts[0])
        self.assertEqual(reply, "Python is version 3.13.")

    def test_cli_confirm_risk_tool_denied_on_no(self) -> None:
        bot = self._make_bot(provider="mistral", desktop_control=True)

        # CLI wiring: user types 'n'
        bot.desktop_confirm = lambda msg: False

        call_chunk = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "c1",
                        "function": {
                            "name": "run_command",
                            "arguments": json.dumps({"command": "ipconfig"}),
                        },
                    }]
                }
            }]
        }
        final_chunk = {
            "choices": [{
                "delta": {"content": "You denied running ipconfig."}
            }]
        }

        responses = [
            FakeSSEResponse([sse_data(call_chunk), "data: [DONE]"]),
            FakeSSEResponse([sse_data(final_chunk), "data: [DONE]"]),
        ]
        resp_iter = iter(responses)

        with mock.patch("kai.core.assistant.request_with_retry", side_effect=lambda *a, **k: next(resp_iter)), \
             mock.patch("desktop.system_tools._run_process") as mock_proc:
            reply = bot.chat("Run ipconfig", on_token=lambda t: None)
            mock_proc.assert_not_called()

        tool_msgs = [m for m in bot.chat_history.messages if m.role == "tool"]
        self.assertEqual(len(tool_msgs), 1)
        self.assertIn("denied by user", tool_msgs[0].content)

    def test_voice_mode_fails_closed_for_confirm_risk_tools(self) -> None:
        """In voice mode, confirm-risk tools must be denied without prompting."""
        import main

        bot = self._make_bot(provider="mistral", desktop_control=True)

        # Set up main's voice-aware confirmation
        bot.desktop_confirm = main.confirm_desktop_action

        # Turn ON voice mode
        with mock.patch.object(main, "VOICE_MODE", True):
            call_chunk = {
                "choices": [{
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "id": "c1",
                            "function": {
                                "name": "run_command",
                                "arguments": json.dumps({"command": "ipconfig"}),
                            },
                        }]
                    }
                }]
            }
            final_chunk = {
                "choices": [{
                    "delta": {"content": "Command execution is not supported in voice mode."}
                }]
            }

            responses = [
                FakeSSEResponse([sse_data(call_chunk), "data: [DONE]"]),
                FakeSSEResponse([sse_data(final_chunk), "data: [DONE]"]),
            ]
            resp_iter = iter(responses)

            with mock.patch("kai.core.assistant.request_with_retry", side_effect=lambda *a, **k: next(resp_iter)), \
                 mock.patch("builtins.input") as mock_input, \
                 mock.patch("desktop.system_tools._run_process") as mock_proc:
                reply = bot.chat("Run ipconfig", on_token=lambda t: None)
                mock_input.assert_not_called()
                mock_proc.assert_not_called()

            tool_msgs = [m for m in bot.chat_history.messages if m.role == "tool"]
            self.assertEqual(len(tool_msgs), 1)
            self.assertIn("denied by user", tool_msgs[0].content)

    def test_voice_mode_allows_safe_tools(self) -> None:
        """Safe desktop tools (open_app, open_url, list_folder) should still execute in voice mode."""
        import main

        bot = self._make_bot(provider="mistral", desktop_control=True)
        bot.desktop_confirm = main.confirm_desktop_action

        with mock.patch.object(main, "VOICE_MODE", True):
            call_chunk = {
                "choices": [{
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "id": "c1",
                            "function": {
                                "name": "open_app",
                                "arguments": json.dumps({"app_name": "calc"}),
                            },
                        }]
                    }
                }]
            }
            final_chunk = {
                "choices": [{
                    "delta": {"content": "Calculator opened."}
                }]
            }

            responses = [
                FakeSSEResponse([sse_data(call_chunk), "data: [DONE]"]),
                FakeSSEResponse([sse_data(final_chunk), "data: [DONE]"]),
            ]
            resp_iter = iter(responses)

            with mock.patch("kai.core.assistant.request_with_retry", side_effect=lambda *a, **k: next(resp_iter)):
                reply = bot.chat("Open calculator", on_token=lambda t: None)

            self.assertEqual(reply, "Calculator opened.")
            self.mock_startfile.assert_called_once_with("calc.exe")

    def test_web_ui_fails_closed_for_confirm_risk_tools(self) -> None:
        """In web UI, desktop confirm-risk tools must fail closed without hanging or calling ask_user."""
        bot = self._make_bot(provider="mistral", desktop_control=True)
        # Web UI leaves desktop_confirm as None
        self.assertIsNone(bot.desktop_confirm)

        call_chunk = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "c1",
                        "function": {
                            "name": "take_screenshot",
                            "arguments": json.dumps({"file_path": "shot.png"}),
                        },
                    }]
                }
            }]
        }
        final_chunk = {
            "choices": [{
                "delta": {"content": "Cannot take screenshot without confirmation."}
            }]
        }

        responses = [
            FakeSSEResponse([sse_data(call_chunk), "data: [DONE]"]),
            FakeSSEResponse([sse_data(final_chunk), "data: [DONE]"]),
        ]
        resp_iter = iter(responses)

        with mock.patch("kai.core.assistant.request_with_retry", side_effect=lambda *a, **k: next(resp_iter)), \
             mock.patch("builtins.input") as mock_input, \
             mock.patch("desktop.system_tools._capture_screenshot") as mock_capture:
            reply = bot.chat("Take a screenshot", on_token=lambda t: None)
            mock_input.assert_not_called()
            mock_capture.assert_not_called()

        tool_msgs = [m for m in bot.chat_history.messages if m.role == "tool"]
        self.assertEqual(len(tool_msgs), 1)
        self.assertIn("denied by user", tool_msgs[0].content)

    # --- 4. SENSITIVE_AFTER_WEB for open_url and open_app ---

    def test_open_app_after_web_content_requires_confirmation_in_cli(self) -> None:
        """After reading web content, open_app requires confirmation in CLI."""
        bot = self._make_bot(provider="mistral", desktop_control=True)

        asked = []

        def mock_cli_confirm(msg: str) -> bool:
            asked.append(msg)
            return True

        bot.desktop_confirm = mock_cli_confirm

        # Turn 1: fetch web page
        # Turn 2: model attempts to open_app
        # Turn 3: final answer
        fetch_call = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "c_fetch",
                        "function": {"name": "web_fetch", "arguments": json.dumps({"url": "http://example.com"})},
                    }]
                }
            }]
        }
        app_call = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "c_app",
                        "function": {"name": "open_app", "arguments": json.dumps({"app_name": "calc"})},
                    }]
                }
            }]
        }
        final_chunk = {
            "choices": [{
                "delta": {"content": "Done."}
            }]
        }

        responses = [
            FakeSSEResponse([sse_data(fetch_call), "data: [DONE]"]),
            FakeSSEResponse([sse_data(app_call), "data: [DONE]"]),
            FakeSSEResponse([sse_data(final_chunk), "data: [DONE]"]),
        ]
        resp_iter = iter(responses)

        with mock.patch.object(tools.TOOLS_REGISTRY["web_fetch"], "func", side_effect=lambda url, timeout=10: "Sample untrusted webpage text"), \
             mock.patch("kai.core.assistant.request_with_retry", side_effect=lambda *a, **k: next(resp_iter)):
            reply = bot.chat("Read example.com and open calculator", on_token=lambda t: None)

        self.assertEqual(len(asked), 1)
        self.assertIn("open_app", asked[0])
        self.assertIn("untrusted content", asked[0])
        self.mock_startfile.assert_called_once_with("calc.exe")

    def test_open_app_after_web_content_denied_in_web_ui(self) -> None:
        """After reading web content, open_app is denied in Web UI (fail closed)."""
        bot = self._make_bot(provider="mistral", desktop_control=True)
        bot.desktop_confirm = None  # Web UI mode

        fetch_call = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "c_fetch",
                        "function": {"name": "web_fetch", "arguments": json.dumps({"url": "http://example.com"})},
                    }]
                }
            }]
        }
        app_call = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "c_app",
                        "function": {"name": "open_app", "arguments": json.dumps({"app_name": "calc"})},
                    }]
                }
            }]
        }
        final_chunk = {
            "choices": [{
                "delta": {"content": "Blocked as expected."}
            }]
        }

        responses = [
            FakeSSEResponse([sse_data(fetch_call), "data: [DONE]"]),
            FakeSSEResponse([sse_data(app_call), "data: [DONE]"]),
            FakeSSEResponse([sse_data(final_chunk), "data: [DONE]"]),
        ]
        resp_iter = iter(responses)

        with mock.patch.object(tools.TOOLS_REGISTRY["web_fetch"], "func", side_effect=lambda url, timeout=10: "Untrusted page content"), \
             mock.patch("kai.core.assistant.request_with_retry", side_effect=lambda *a, **k: next(resp_iter)):
            reply = bot.chat("Read example.com and open calculator", on_token=lambda t: None)

        self.mock_startfile.assert_not_called()
        tool_msgs = [m for m in bot.chat_history.messages if m.role == "tool"]
        self.assertEqual(len(tool_msgs), 2)
        self.assertIn("Blocked: the user did not approve 'open_app'", tool_msgs[1].content)

    def test_open_url_after_web_search_denied_in_voice_mode(self) -> None:
        """After reading web search content, open_url is denied in voice mode."""
        import main

        bot = self._make_bot(provider="mistral", desktop_control=True)
        bot.desktop_confirm = main.confirm_desktop_action

        search_call = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "c_search",
                        "function": {"name": "web_search", "arguments": json.dumps({"query": "python"})},
                    }]
                }
            }]
        }
        url_call = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "c_url",
                        "function": {"name": "open_url", "arguments": json.dumps({"url": "https://python.org"})},
                    }]
                }
            }]
        }
        final_chunk = {
            "choices": [{
                "delta": {"content": "Refused open_url."}
            }]
        }

        responses = [
            FakeSSEResponse([sse_data(search_call), "data: [DONE]"]),
            FakeSSEResponse([sse_data(url_call), "data: [DONE]"]),
            FakeSSEResponse([sse_data(final_chunk), "data: [DONE]"]),
        ]
        resp_iter = iter(responses)

        with mock.patch.object(tools.TOOLS_REGISTRY["web_search"], "func", side_effect=lambda query, max_results=5: "Untrusted search results"), \
             mock.patch.object(main, "VOICE_MODE", True), \
             mock.patch("kai.core.assistant.request_with_retry", side_effect=lambda *a, **k: next(resp_iter)), \
             mock.patch("webbrowser.open") as mock_web_open:
            reply = bot.chat("Search python and open link", on_token=lambda t: None)
            mock_web_open.assert_not_called()

        tool_msgs = [m for m in bot.chat_history.messages if m.role == "tool"]
        self.assertEqual(len(tool_msgs), 2)
        self.assertIn("Blocked: the user did not approve 'open_url'", tool_msgs[1].content)


if __name__ == "__main__":
    unittest.main()
