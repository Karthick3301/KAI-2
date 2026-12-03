"""History repair and Gemini content sanitizing."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from kai.core.config import AppConfig
from kai.core.assistant import (
    ChatHistory,
    Message,
    drop_oldest_turn,
    repair_history_body,
    sanitize_gemini_contents,
)


def _tool_call(name: str = "web_fetch") -> dict:
    return {
        "id": "call_1",
        "type": "function",
        "function": {"name": name, "arguments": "{}"},
    }


class RepairTests(unittest.TestCase):
    def test_drops_leading_function_call_without_user(self) -> None:
        body = [
            Message(role="assistant", tool_calls=[_tool_call()]),
            Message(role="tool", content="<html>huge</html>", name="web_fetch", tool_call_id="call_1"),
            Message(role="user", content="hello"),
            Message(role="assistant", content="hi"),
        ]
        repaired = repair_history_body(body)
        self.assertEqual([m.role for m in repaired], ["user", "assistant"])
        self.assertEqual(repaired[0].content, "hello")

    def test_keeps_complete_tool_round_after_user(self) -> None:
        body = [
            Message(role="user", content="find videos"),
            Message(role="assistant", tool_calls=[_tool_call()]),
            Message(role="tool", content="rss...", name="web_fetch", tool_call_id="call_1"),
        ]
        repaired = repair_history_body(body)
        self.assertEqual([m.role for m in repaired], ["user", "assistant", "tool"])

    def test_drop_oldest_turn_removes_whole_user_group(self) -> None:
        body = [
            Message(role="user", content="old"),
            Message(role="assistant", tool_calls=[_tool_call()]),
            Message(role="tool", content="x", name="web_fetch", tool_call_id="call_1"),
            Message(role="user", content="new"),
        ]
        leftover = drop_oldest_turn(body)
        self.assertEqual([m.role for m in leftover], ["user"])
        self.assertEqual(leftover[0].content, "new")


class SanitizeGeminiTests(unittest.TestCase):
    def test_drops_leading_function_call(self) -> None:
        contents = [
            {"role": "model", "parts": [{"functionCall": {"name": "web_fetch", "args": {}}}]},
            {"role": "user", "parts": [{"functionResponse": {"name": "web_fetch", "response": {"content": "x"}}}]},
            {"role": "user", "parts": [{"text": "now answer"}]},
        ]
        cleaned = sanitize_gemini_contents(contents)
        self.assertEqual(len(cleaned), 1)
        self.assertEqual(cleaned[0]["parts"][0]["text"], "now answer")

    def test_merges_model_text_and_function_call(self) -> None:
        contents = [
            {"role": "user", "parts": [{"text": "search"}]},
            {"role": "model", "parts": [{"text": "one sec"}]},
            {"role": "model", "parts": [{"functionCall": {"name": "web_fetch", "args": {}}}]},
        ]
        cleaned = sanitize_gemini_contents(contents)
        self.assertEqual(len(cleaned), 2)
        self.assertEqual(cleaned[1]["role"], "model")
        self.assertEqual(len(cleaned[1]["parts"]), 2)
        self.assertIn("text", cleaned[1]["parts"][0])
        self.assertIn("functionCall", cleaned[1]["parts"][1])

    def test_merges_consecutive_user_turns(self) -> None:
        contents = [
            {"role": "user", "parts": [{"text": "first question"}]},
            {"role": "user", "parts": [{"text": "second question"}]},
        ]
        cleaned = sanitize_gemini_contents(contents)
        self.assertEqual(len(cleaned), 1)
        self.assertEqual(cleaned[0]["role"], "user")
        self.assertEqual(len(cleaned[0]["parts"]), 2)


class TruncateTests(unittest.TestCase):
    def test_does_not_orphan_function_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = AppConfig(
                chat_history_file=str(Path(tmp) / "chat.jsonl"),
                max_history_tokens=80,
                max_history_length=100,
                max_tool_result_chars=40,
                auto_save=False,
            )
            history = ChatHistory(config)
            history.add_message(Message(role="system", content="You are KAI."))
            history.add_message(Message(role="user", content="old question"))
            history.add_message(Message(role="assistant", content="old answer"))
            history.add_message(Message(role="user", content="find videos"), compact=False)
            history.add_message(
                Message(role="assistant", content="", tool_calls=[_tool_call()]),
                compact=False,
            )
            history.add_message(
                Message(
                    role="tool",
                    content="Y" * 4000,
                    name="web_fetch",
                    tool_call_id="call_1",
                ),
                compact=False,
            )
            history.compact()
            roles = [m.role for m in history.messages if m.role != "system"]
            self.assertIn("user", roles)
            if "assistant" in roles and any(m.tool_calls for m in history.messages):
                # A kept functionCall must still be preceded by a user turn.
                body = [m for m in history.messages if m.role != "system"]
                for index, message in enumerate(body):
                    if message.tool_calls:
                        self.assertGreater(index, 0)
                        self.assertEqual(body[index - 1].role, "user")


class SwitchChatTests(unittest.TestCase):
    def test_switch_chat_does_not_touch_file_mtime(self) -> None:
        import json
        import os
        from kai.core.config import Config
        from kai.core.assistant import Assistant, Message

        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "chat.jsonl"
            file_path.write_text(json.dumps({"role": "user", "content": "What is the time in Tokyo?"}) + "\n", encoding="utf-8")
            old_time = 1_000_000.0
            os.utime(file_path, (old_time, old_time))

            config = Config()
            config.app_config.auto_save = True
            assistant = Assistant(config)
            assistant.switch_chat(str(file_path))

            # Merely opening the chat must not update its modification time
            self.assertEqual(file_path.stat().st_mtime, old_time)

            # Adding a new message should update the file
            assistant.chat_history.add_message(Message(role="user", content="followup"))
            self.assertGreater(file_path.stat().st_mtime, old_time)

    def test_mistral_api_dict_strips_gemini_thought_signature(self):
        from kai.core.history import Message

        msg = Message(
            role="assistant",
            content="",
            tool_calls=[
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "get_time", "arguments": "{}"},
                    "gemini_thought_signature": "sig_abc",
                }
            ],
        )
        mistral_dict = msg.to_api_dict("mistral")
        self.assertNotIn("gemini_thought_signature", mistral_dict["tool_calls"][0])
        # Original message remains untouched for Gemini
        self.assertIn("gemini_thought_signature", msg.tool_calls[0])
        self.assertIn("gemini_thought_signature", msg.to_api_dict("gemini")["tool_calls"][0])


if __name__ == "__main__":
    unittest.main()
