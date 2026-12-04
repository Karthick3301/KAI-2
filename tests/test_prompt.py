"""The plain-text rule is in the system prompt by default and can be switched off."""
import os, tempfile, unittest

tmp = tempfile.mkdtemp()
BASE = dict(MODEL_PROVIDER="gemini", GEMINI_API_KEY="fake", AUTO_SAVE="false",
    WORKSPACE_DIR=f"{tmp}/ws", CHAT_HISTORY_FILE=f"{tmp}/h.jsonl",
    MEMORY_FILE=f"{tmp}/m.json", PERSONA_FILE=f"{tmp}/p.json")
os.environ.update(BASE)
os.environ.pop("PLAIN_TEXT", None)
import kai.core.assistant as A
from kai.core.config import Config


class PlainTextTests(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def prompt(self, **env):
        os.environ.pop("PLAIN_TEXT", None)
        os.environ.update(env)
        return A.Assistant(Config())._build_system_prompt()

    def test_on_by_default(self):
        self.assertIn("plain-text terminal", self.prompt())

    def test_can_be_switched_off(self):
        self.assertNotIn("plain-text terminal", self.prompt(PLAIN_TEXT="false"))
        self.assertIn("web interface", self.prompt(PLAIN_TEXT="false"))
        self.assertIn("clean readable expressions", self.prompt(PLAIN_TEXT="false"))

    def test_no_worked_numbers_a_small_model_could_copy(self):
        prompt = self.prompt()
        for leaked in ("210", "1024", "14 x 15"):
            self.assertNotIn(leaked, prompt)

    def test_tells_model_not_to_use_tools_for_small_talk(self):
        prompt = self.prompt()
        self.assertIn("small talk", prompt)
        self.assertIn("only use remember", prompt.lower())

    def test_web_tools_are_limited_to_real_lookups(self):
        prompt = self.prompt()
        self.assertNotIn("Prefer tools", prompt)
        self.assertIn("Use web_search when", prompt)
        self.assertIn("Use web_fetch only to read a specific page", prompt)
        self.assertIn("Never use web tools for greetings", prompt)

    def test_web_search_quality_rules_present(self):
        prompt = self.prompt()
        self.assertIn("call web_search immediately without asking permission", prompt)
        self.assertIn("Tamil Nadu, India", prompt)
        self.assertIn("Prefer the newest information", prompt)
        self.assertIn("Do not write URLs or markdown links yourself", prompt)
        self.assertNotIn("things you already know", prompt)

    def test_search_results_are_called_untrusted(self):
        self.assertIn("web_search and web_fetch is untrusted", self.prompt())

    def test_never_makes_up_links_with_or_without_tools(self):
        try:
            for tools in ("true", "false"):
                self.assertIn("Never make up web links", self.prompt(TOOLS_ENABLED=tools))
        finally:
            os.environ.pop("TOOLS_ENABLED", None)   # do not leak into other tests

    def test_no_made_up_links_rule_with_tools_on(self):
        prompt = self.prompt()
        self.assertNotIn("cannot search the internet", prompt)   # search exists now
        self.assertIn("web_search results", prompt)
        self.assertIn("Never make up web links", prompt)

    def test_no_made_up_links_rule_even_with_tools_off(self):
        try:
            prompt = self.prompt(TOOLS_ENABLED="false")
        finally:
            os.environ.pop("TOOLS_ENABLED", None)
        self.assertNotIn("You have tools for", prompt)
        self.assertNotIn("web_search", prompt)
        self.assertIn("cannot search the internet", prompt)
        self.assertIn("Never make up web links", prompt)

    def test_plain_text_rule_covers_links(self):
        self.assertIn("never as markdown links", self.prompt())
        self.assertNotIn("never as markdown links", self.prompt(PLAIN_TEXT="false"))

    def test_works_with_custom_persona_instructions(self):
        os.environ["ASSISTANT_INSTRUCTIONS"] = "You are Vino, a warm friend."
        try:
            p = self.prompt()
            self.assertIn("You are Vino", p)
            self.assertIn("plain-text terminal", p)
        finally:
            os.environ.pop("ASSISTANT_INSTRUCTIONS")


class AbilityClaimTests(unittest.TestCase):
    def test_does_not_promise_alarms_or_calls_and_allows_reminders_when_tools_on(self):
        a = A.Assistant(Config())
        a.tools_enabled = True
        with_tools = a._build_system_prompt()
        self.assertNotIn("cannot set reminders", with_tools)
        self.assertIn("set_reminder", with_tools)
        self.assertIn("cannot set alarms", with_tools)
        self.assertIn("list only the abilities above", with_tools)
        a.tools_enabled = False
        without = a._build_system_prompt()
        self.assertIn("you can only chat", without)
        self.assertIn("cannot set reminders", without)


class ToolsOffReminderGuardTests(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_toggling_tools_off_mid_chat_updates_system_prompt_and_blocks_reminder_copying(self):
        from unittest.mock import patch
        from kai.core.history import Message

        a = A.Assistant(Config())
        a.tools_enabled = True
        a.chat_history.add_message(Message(role="user", content="remind me to drink water in 1 minute"))
        a.chat_history.add_message(
            Message(role="assistant", content="I've set a reminder for you to drink water in 1 minute.")
        )

        # Toggle tools off mid-chat (as POST /api/tools does)
        a.enable_tools(False)
        sys_prompt = a.chat_history.messages[0].content
        self.assertIn("You have no tools right now", sys_prompt)
        self.assertIn("cannot set reminders", sys_prompt)

        # Even if the LLM would copy the earlier successful reminder reply, code must block it
        tokens = []
        with patch.object(
            a,
            "_complete",
            return_value={
                "choices": [{"message": {"role": "assistant", "content": "I've set a reminder for you to drink water in 1 minute."}}]
            },
        ) as mock_complete:
            reply = a.chat("remind me to drink water in 1 minute", on_token=tokens.append)

        mock_complete.assert_not_called()
        self.assertNotIn("I've set a reminder", reply)
        self.assertIn("tools", reply.lower())
        self.assertIn("turn tools on", reply.lower())
        self.assertEqual("".join(tokens), reply)

    def test_normal_reminder_question_still_answered_when_tools_off(self):
        from unittest.mock import patch

        a = A.Assistant(Config())
        a.enable_tools(False)

        with patch.object(
            a,
            "_complete",
            return_value={
                "choices": [{"message": {"role": "assistant", "content": "Reminders notify you at a scheduled time."}}]
            },
        ) as mock_complete:
            reply = a.chat("how do reminders work?")

        mock_complete.assert_called_once()
        self.assertEqual(reply, "Reminders notify you at a scheduled time.")


class MemoryHonestyTests(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def make(self):
        os.environ.pop("PLAIN_TEXT", None)
        a = A.Assistant(Config())
        a.memory.facts = []
        return a

    def test_honesty_rule_always_present(self):
        a = self.make()
        prompt = a._build_system_prompt()
        self.assertIn("Never claim to remember", prompt)
        self.assertIn("Saved memory list: empty.", prompt)

    def test_saved_facts_are_listed_and_empty_note_goes_away(self):
        a = self.make()
        a.memory.facts = ["likes chai"]
        prompt = a._build_system_prompt()
        self.assertIn("- likes chai", prompt)
        self.assertNotIn("Saved memory list: empty.", prompt)
        self.assertIn("Never claim to remember", prompt)


class ToneAndLanguageTests(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_language_and_empathy_rules_present(self):
        a = A.Assistant(Config())
        prompt = a._build_system_prompt()
        self.assertIn("Language consistency:", prompt)
        self.assertIn("same language the user uses", prompt)
        self.assertIn("Empathy and sensitive topics:", prompt)
        self.assertIn("breakups, relationship struggles", prompt)
        self.assertIn("Attribution honesty:", prompt)
        self.assertIn("accurately distinguish between what you said", prompt)


class PersonDisambiguationPromptTests(unittest.TestCase):
    def setUp(self):
        self._orig_env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._orig_env)

    def test_person_rule_present_for_all_providers_and_persona_unchanged(self):
        from kai.core.history import ollama_messages

        cases = [
            {"MODEL_PROVIDER": "ollama", "OLLAMA_MODEL": "qwen2.5:7b"},
            {"MODEL_PROVIDER": "mistral", "MISTRAL_API_KEY": "fake-key"},
            {"MODEL_PROVIDER": "gemini", "GEMINI_API_KEY": "fake-key"},
        ]
        for env_vars in cases:
            os.environ.clear()
            os.environ.update(self._orig_env)
            os.environ.update(env_vars)
            os.environ["TOOLS_ENABLED"] = "true"
            a = A.Assistant(Config())
            persona_text = a.persona.build_system_prompt()
            prompt = a._build_system_prompt()

            self.assertIn(persona_text, prompt)
            self.assertIn("use only what the search results say", prompt)
            self.assertIn("more than one person with a similar name", prompt)
            self.assertIn("never combine facts about different people", prompt)
            self.assertIn("say you could not find it", prompt)

            provider = env_vars["MODEL_PROVIDER"]
            msgs = a.chat_history.get_api_messages(provider)
            if provider == "gemini":
                sys_text, _ = a._messages_to_gemini(msgs)
                self.assertIsNotNone(sys_text)
                self.assertIn("never combine facts about different people", sys_text)
                self.assertIn(persona_text, sys_text)
            elif provider == "ollama":
                o_msgs = ollama_messages(msgs)
                self.assertIn("never combine facts about different people", o_msgs[0]["content"])
                self.assertIn(persona_text, o_msgs[0]["content"])
            else:
                self.assertIn("never combine facts about different people", msgs[0]["content"])
                self.assertIn(persona_text, msgs[0]["content"])


if __name__ == "__main__":
    unittest.main()
