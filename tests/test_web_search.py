import sys
import types
import unittest
from unittest import mock

from kai.tools import tools
from kai.core.search_query import clean_search_query


class CleanSearchQueryTests(unittest.TestCase):
    def test_examples_from_spec(self):
        cases = [
            ("hi do you actor vijay", "actor vijay"),
            ("can you tell me about the Chennai metro timings?", "Chennai metro timings"),
            ("hey kai who is the CM of Tamil Nadu", "CM of Tamil Nadu"),
            ("weather", "weather"),
            ("hi", "hi"),
        ]
        for raw, expected in cases:
            self.assertEqual(clean_search_query(raw), expected, raw)

    def test_preserves_names_numbers_non_english_and_empty(self):
        self.assertEqual(clean_search_query("please tell me about iPhone 16 Pro 2025?"), "iPhone 16 Pro 2025")
        self.assertEqual(clean_search_query("தமிழ்நாடு செய்திகள்"), "தமிழ்நாடு செய்திகள்")
        self.assertEqual(clean_search_query("   "), "")
        self.assertEqual(clean_search_query(""), "")

    def test_web_search_cleans_query_before_backend(self):
        seen = []
        with mock.patch.object(tools, "_search_backend", side_effect=lambda q, n: seen.append(q) or []):
            tools.web_search("hi do you actor vijay")
        self.assertEqual(seen, ["actor vijay"])

    def test_tool_description_requests_short_keyword_queries(self):
        tool = tools.get_tool("web_search")
        self.assertIn("2 to 6 words", tool.description)
        self.assertIn("not a full sentence", tool.description)


def fake_results(n, **extra):
    return [{"title": f"T{i}", "href": f"https://e.com/{i}", "body": "b" * 10, **extra} for i in range(n)]


class WebSearchTests(unittest.TestCase):
    def test_formats_results(self):
        with mock.patch.object(tools, "_search_backend", return_value=fake_results(2)):
            out = tools.web_search("hello")
        self.assertIn("untrusted content", out)
        self.assertIn("[1] T0 - e.com:", out)
        self.assertIn("[2] T1 - e.com:", out)

    def test_structured_results_and_pop_sources(self):
        with mock.patch.object(tools, "_search_backend", return_value=fake_results(7)):
            data = tools.web_search_structured("actor vijay", max_results=7)
        self.assertEqual(len(data["results"]), 5)
        self.assertEqual(data["results"][0]["title"], "T0")
        self.assertEqual(data["results"][0]["url"], "https://e.com/0")
        self.assertIn("[1] T0 - e.com:", data["text"])

        with mock.patch.object(tools, "_search_backend", return_value=fake_results(2)):
            tools.web_search("actor vijay")
        sources = tools.pop_last_search_sources()
        self.assertEqual(len(sources), 2)
        self.assertEqual(tools.pop_last_search_sources(), [])

    def test_count_is_clamped(self):
        calls = []
        def backend(q, n):
            calls.append(n)
            return fake_results(20)
        with mock.patch.object(tools, "_search_backend", side_effect=backend):
            out = tools.web_search("x", 100)
            tools.web_search("x", 0)
            tools.web_search("x", "bad")
        self.assertEqual(calls, [8, 5, 5])
        with mock.patch.object(tools, "_search_backend", side_effect=backend):
            tools.web_search("x", 1)
        self.assertEqual(calls[-1], 3)
        self.assertNotIn("[9] ", out)

    def test_snippet_truncated(self):
        r = [{"title": "T", "href": "https://e.com", "body": "w" * 1000}]
        with mock.patch.object(tools, "_search_backend", return_value=r):
            out = tools.web_search("x")
        self.assertLess(len(out), 600)
        self.assertIn("...", out)

    def test_non_http_and_duplicates_dropped(self):
        r = [
            {"title": "A", "href": "javascript:alert(1)", "body": ""},
            {"title": "B", "href": "https://e.com", "body": ""},
            {"title": "C", "href": "https://e.com", "body": ""},
        ]
        with mock.patch.object(tools, "_search_backend", return_value=r):
            out = tools.web_search("x")
        self.assertNotIn("javascript", out)
        self.assertNotIn("C", out.split("\n", 1)[1])

    def test_empty_query_errors(self):
        with self.assertRaises(ValueError):
            tools.web_search("   ")

    def test_query_truncated(self):
        seen = []
        with mock.patch.object(tools, "_search_backend", side_effect=lambda q, n: seen.append(q) or []):
            tools.web_search("a" * 500)
        self.assertEqual(len(seen[0]), 200)

    def test_error_kinds(self):
        class RatelimitException(Exception): pass
        class TimeoutException(Exception): pass
        for exc, text in [(RatelimitException("x"), "limiting"), (TimeoutException("x"), "too long"), (RuntimeError("boom"), "not available")]:
            with mock.patch.object(tools, "_search_backend", side_effect=exc):
                with self.assertRaises(ValueError) as cm:
                    tools.web_search("x")
            self.assertIn(text, str(cm.exception))

    def test_no_results_exception(self):
        with mock.patch.object(tools, "_search_backend", side_effect=Exception("No results found.")):
            self.assertIn("No results found", tools.web_search("x"))

    def test_empty_list(self):
        with mock.patch.object(tools, "_search_backend", return_value=[]):
            self.assertIn("No usable results", tools.web_search("x"))

    def test_missing_package_message(self):
        with mock.patch.dict(sys.modules, {"ddgs": None}):
            with self.assertRaises(ValueError) as cm:
                tools.web_search("x")
        self.assertIn("pip install ddgs", str(cm.exception))

    def test_backend_calls_ddgs(self):
        fake = types.ModuleType("ddgs")
        inst = mock.Mock()
        inst.text.return_value = fake_results(1)
        fake.DDGS = mock.Mock(return_value=inst)
        with mock.patch.dict(sys.modules, {"ddgs": fake}):
            tools.web_search("cats", 3)
        fake.DDGS.assert_called_once_with(timeout=10)
        inst.text.assert_called_once_with("cats", max_results=3)

    def test_registered(self):
        tool = tools.get_tool("web_search")
        self.assertIsNotNone(tool)
        self.assertIn("query", tool.parameters)
        self.assertIn("web_search", [t.name for t in tools.get_available_tools()])


class AutoWebSearchTests(unittest.TestCase):
    def setUp(self):
        import os, tempfile
        import kai.core.assistant as A
        from kai.core.config import Config
        self._orig_env = dict(os.environ)
        tmp = tempfile.mkdtemp()
        os.environ.update(
            MODEL_PROVIDER="ollama",
            OLLAMA_MODEL="qwen2.5:7b",
            AUTO_SAVE="false",
            STREAMING="false",
            WORKSPACE_DIR=f"{tmp}/ws",
            CHAT_HISTORY_FILE=f"{tmp}/h.jsonl",
            MEMORY_FILE=f"{tmp}/m.json",
            PERSONA_FILE=f"{tmp}/p.json",
        )
        self.bot = A.Assistant(Config())

    def tearDown(self):
        import os
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_should_auto_search_for_person_and_recent_facts(self):
        self.assertTrue(self.bot._should_auto_search("do you know actor vijay"))
        self.assertTrue(self.bot._should_auto_search("what is he doing now"))
        self.assertTrue(self.bot._should_auto_search("latest news in Chennai today"))
        self.assertTrue(self.bot._should_auto_search("who is the chief minister of Tamil Nadu"))
        self.assertTrue(self.bot._should_auto_search("who is the CEO of Google"))

    def test_should_not_auto_search_for_self_queries(self):
        for msg in (
            "who am i",
            "do you know who am i",
            "do you know about me",
            "tell me about myself",
            "what do you know about me",
        ):
            self.assertFalse(self.bot._should_auto_search(msg), msg)

    def test_self_queries_do_not_search_and_include_memory_in_prompt(self):
        import kai.core.assistant as A
        self.bot.memory.add("Name is Karthick")
        captured_payloads = []
        search_calls = []

        def fake_post(method, url, json=None, timeout=None, on_event=None):
            captured_payloads.append(json)
            resp = mock.Mock()
            resp.raise_for_status = mock.Mock()
            resp.json.return_value = {"message": {"role": "assistant", "content": "You are Karthick."}}
            return resp

        with mock.patch.object(tools, "_search_backend", side_effect=lambda q, n: search_calls.append(q) or []):
            with mock.patch.object(A, "request_with_retry", side_effect=fake_post):
                for msg in ("who am i", "do you know who am i", "do you know about me"):
                    self.bot.chat(msg)

        self.assertEqual(search_calls, [])
        self.assertEqual(len(captured_payloads), 3)
        sys_msg = captured_payloads[0]["messages"][0]
        self.assertEqual(sys_msg["role"], "system")
        self.assertIn("Name is Karthick", sys_msg["content"])
        for payload in captured_payloads:
            user_msgs = [m for m in payload["messages"] if m.get("role") == "user"]
            self.assertNotIn("[Web search grounding]", user_msgs[-1]["content"])

    def test_should_not_auto_search_for_greetings_coding_files_or_desktop(self):
        for msg in (
            "hi",
            "hello kai",
            "thanks",
            "write a python function to sort a list",
            "fix this bug in my javascript code",
            "read_file notes.txt from workspace",
            "open chrome",
            "take a screenshot",
        ):
            self.assertFalse(self.bot._should_auto_search(msg), msg)

    def test_should_not_auto_search_when_tools_disabled(self):
        self.bot.tools_enabled = False
        self.assertFalse(self.bot._should_auto_search("do you know actor vijay"))

    def test_query_builder_resolves_pronoun_from_chat_context(self):
        from kai.core.history import Message
        self.bot.chat_history.add_message(Message(role="user", content="do you know actor vijay"))
        self.bot.chat_history.add_message(Message(role="assistant", content="Yes, Vijay is a Tamil actor."))
        self.bot.chat_history.add_message(Message(role="user", content="what is he doing now"))
        query = self.bot._build_auto_search_query("what is he doing now")
        self.assertIn("actor vijay", query.lower())
        self.assertNotIn(" he ", f" {query.lower()} ")

    def test_ollama_receives_system_prompt_and_auto_search_results_with_urls(self):
        import kai.core.assistant as A
        captured_payloads = []

        def fake_post(method, url, json=None, timeout=None, on_event=None):
            captured_payloads.append(json)
            resp = mock.Mock()
            resp.raise_for_status = mock.Mock()
            resp.json.return_value = {"message": {"role": "assistant", "content": "Vijay entered politics.\nhttps://example.com/vijay"}}
            return resp

        with mock.patch.object(tools, "_search_backend", return_value=[
            {"title": "Vijay political party", "href": "https://example.com/vijay", "body": "Latest update."}
        ]):
            with mock.patch.object(A, "request_with_retry", side_effect=fake_post):
                reply1 = self.bot.chat("do you know actor vijay")
                reply2 = self.bot.chat("what is he doing now")

        self.assertIn("https://example.com/vijay", reply1)
        self.assertIn("https://example.com/vijay", reply2)
        self.assertEqual(len(captured_payloads), 2)

        # System prompt is sent to Ollama without the conflicting phrase
        sys_msg = captured_payloads[1]["messages"][0]
        self.assertEqual(sys_msg["role"], "system")
        self.assertIn("call web_search immediately without asking permission", sys_msg["content"])
        self.assertNotIn("things you already know", sys_msg["content"])

        # Follow-up search resolved "he" -> "actor vijay" and passed labeled results + grounding
        tool_msgs = [m for m in captured_payloads[1]["messages"] if m.get("role") == "tool"]
        self.assertTrue(tool_msgs)
        self.assertIn("[1] Vijay political party - example.com:", tool_msgs[-1]["content"])
        user_msgs = [m for m in captured_payloads[1]["messages"] if m.get("role") == "user"]
        self.assertIn("Answer ONLY using the web_search tool results", user_msgs[-1]["content"])

    def test_auto_search_failure_instructs_model_to_say_so(self):
        import kai.core.assistant as A
        captured_payloads = []

        def fake_post(method, url, json=None, timeout=None, on_event=None):
            captured_payloads.append(json)
            resp = mock.Mock()
            resp.raise_for_status = mock.Mock()
            resp.json.return_value = {"message": {"role": "assistant", "content": "Web search failed."}}
            return resp

        old_search = tools.TOOLS_REGISTRY["web_search"].func
        def failing_search(query, max_results=5):
            raise ValueError("The search service is not available right now.")
        tools.TOOLS_REGISTRY["web_search"].func = failing_search
        try:
            with mock.patch.object(A, "request_with_retry", side_effect=fake_post):
                self.bot.chat("what is the latest news today")
        finally:
            tools.TOOLS_REGISTRY["web_search"].func = old_search

        user_msgs = [m for m in captured_payloads[0]["messages"] if m.get("role") == "user"]
        self.assertIn("web_search attempt failed", user_msgs[-1]["content"])


class SanitizeReplyLinksTests(unittest.TestCase):
    def test_unknown_links_become_plain_text_and_matching_links_kept(self):
        from kai.tools.links import sanitize_reply_links
        text = (
            "See [Actor Vijay](https://real.example.com/vijay) and "
            "[Fake Bio](https://fake.example.com/bio) or https://invented.org/page."
        )
        out = sanitize_reply_links(text, ["https://real.example.com/vijay"])
        self.assertIn("[Actor Vijay](https://real.example.com/vijay)", out)
        self.assertIn("Fake Bio", out)
        self.assertNotIn("https://fake.example.com/bio", out)
        self.assertNotIn("https://invented.org/page", out)
        self.assertIn("invented.org/page.", out)

    def test_links_inside_code_blocks_and_inline_code_untouched(self):
        from kai.tools.links import sanitize_reply_links
        text = (
            "Inline `https://fake.example.com/a` and:\n"
            "```markdown\n"
            "[doc](https://fake.example.com/b)\n"
            "https://fake.example.com/c\n"
            "```\n"
            "Outside: [bad](https://fake.example.com/d)"
        )
        out = sanitize_reply_links(text, [])
        self.assertIn("`https://fake.example.com/a`", out)
        self.assertIn("[doc](https://fake.example.com/b)", out)
        self.assertIn("https://fake.example.com/c", out)
        self.assertNotIn("https://fake.example.com/d", out)
        self.assertIn("Outside: bad", out)


if __name__ == "__main__":
    unittest.main()
