import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from kai.core.chat_store import ChatStore
from kai.web import web_server
from voice import audio as voice_audio


class _FakeMemory:
    def __init__(self):
        self.facts = []


class _FakeAssistant:
    def __init__(self, provider="ollama", model="qwen2.5:7b", gemini_key=None, mistral_key=None, workspace_dir="."):
        from kai.core.config import Persona

        self.persona = Persona(name="KAI", role="helper")
        self.model_config = SimpleNamespace(
            name=model,
            provider=provider,
            ollama_base_url="http://127.0.0.1:11434",
        )
        self.config = SimpleNamespace(gemini_api_key=gemini_key, mistral_api_key=mistral_key)
        self.app_config = SimpleNamespace(desktop_control=False, workspace_dir=str(workspace_dir))
        self.tools_enabled = True
        self.memory = _FakeMemory()
        self.confirm = None
        self.history = []

    def get_history(self):
        return self.history

    def switch_chat(self, path):
        pass


class TestSharedSettingsAndModelPersistence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.store = ChatStore(self.tmp_path / "chats")
        self.settings_file = self.tmp_path / "ui_settings.json"
        self.assistant = _FakeAssistant(gemini_key="test-key", workspace_dir=self.tmp_path)
        self.server = web_server.make_server(self.assistant, "127.0.0.1", 0, store=self.store)
        # Ensure settings_file is explicitly in temp dir (already derived from store.folder.parent)
        self.assertEqual(self.server.state.settings_file, self.settings_file)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.state.stop_reminders()
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, payload, headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, json.loads(raw)

    def test_settings_get_post_validation_and_persistence(self):
        status, data = self.request("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(data["accent_color"], "")
        self.assertFalse(data["read_aloud"])
        self.assertTrue(data["reply_chime"])

        # Invalid hex rejected with 400
        status, err = self.request("POST", "/api/settings", {"accent_color": "not-a-hex"})
        self.assertEqual(status, 400)
        self.assertIn("Invalid hex", err.get("error", ""))

        # Valid 3-digit and 6-digit hex normalized and persisted
        status, snap = self.request(
            "POST",
            "/api/settings",
            {
                "accent_color": "#0AF",
                "read_aloud": True,
                "voice_uri": "Microsoft Aria",
                "reply_chime": False,
                "mic_device": "2",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(snap["settings"]["accent_color"], "#00aaff")
        self.assertTrue(snap["settings"]["read_aloud"])
        self.assertEqual(snap["settings"]["voice_uri"], "Microsoft Aria")
        self.assertFalse(snap["settings"]["reply_chime"])
        self.assertEqual(snap["settings"]["mic_device"], "2")
        self.assertTrue(self.settings_file.exists())

        # Survives restart into a fresh KaiState
        fresh_assistant = _FakeAssistant(gemini_key="test-key", workspace_dir=self.tmp_path)
        fresh_state = web_server.KaiState(fresh_assistant, store=self.store, settings_file=self.settings_file)
        loaded = fresh_state.get_ui_settings()
        self.assertEqual(loaded["accent_color"], "#00aaff")
        self.assertTrue(loaded["read_aloud"])
        self.assertEqual(loaded["voice_uri"], "Microsoft Aria")
        self.assertFalse(loaded["reply_chime"])
        self.assertEqual(fresh_assistant.app_config.mic_device, "2")

    def test_selected_model_persists_and_falls_back_safely(self):
        status, snap = self.request("POST", "/api/model", {"provider": "gemini", "name": "gemini-2.5-flash"})
        self.assertEqual(status, 200)
        self.assertEqual(snap["provider"], "gemini")
        self.assertEqual(snap["model"], "gemini-2.5-flash")

        # Restart with key present -> restores saved model
        restored_assistant = _FakeAssistant(provider="ollama", model="qwen2.5:7b", gemini_key="test-key", workspace_dir=self.tmp_path)
        web_server.KaiState(restored_assistant, store=self.store, settings_file=self.settings_file)
        self.assertEqual(restored_assistant.model_config.provider, "gemini")
        self.assertEqual(restored_assistant.model_config.name, "gemini-2.5-flash")

        # Restart without key -> safely falls back to startup model without deleting saved file
        fallback_assistant = _FakeAssistant(provider="ollama", model="qwen2.5:7b", gemini_key=None, workspace_dir=self.tmp_path)
        web_server.KaiState(fallback_assistant, store=self.store, settings_file=self.settings_file)
        self.assertEqual(fallback_assistant.model_config.provider, "ollama")
        self.assertEqual(fallback_assistant.model_config.name, "qwen2.5:7b")
        saved = json.loads(self.settings_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["model"], "gemini-2.5-flash")


class TestMicDeduplication(unittest.TestCase):
    def test_list_audio_devices_deduplicates_inputs_and_excludes_outputs(self):
        fake_devices = [
            {"name": "Speakers (Realtek Audio)", "max_input_channels": 0, "max_output_channels": 2},
            {"name": "Microphone Array (Realtek(R) A", "max_input_channels": 2, "max_output_channels": 0},
            {"name": "Headset Mic (Jabra)", "max_input_channels": 1, "max_output_channels": 0},
            {"name": "Microphone Array (Realtek(R) Audio)", "max_input_channels": 2, "max_output_channels": 0},
            {"name": "Headset Mic (Jabra)", "max_input_channels": 1, "max_output_channels": 0},
        ]
        fake_sd = SimpleNamespace(
            query_devices=lambda: fake_devices,
            default=SimpleNamespace(device=(1, 0)),
        )
        with patch.object(voice_audio, "_import_sounddevice", return_value=fake_sd):
            res = voice_audio.list_audio_devices()

        names = [d["name"] for d in res["inputs"]]
        self.assertEqual(names, ["Microphone Array (Realtek(R) Audio)", "Headset Mic (Jabra)"])
        self.assertTrue(res["inputs"][0]["default"])
        self.assertFalse(res["inputs"][1]["default"])
        self.assertEqual([d["name"] for d in res["outputs"]], ["Speakers (Realtek Audio)"])


class TestChatStoreGreetingTitles(unittest.TestCase):
    def test_greeting_titles_and_custom_title_preservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ChatStore(Path(tmp) / "chats")

            # Single greeting -> clearer title than bare "hi"
            cid1 = store.new_id()
            store.path(cid1).write_text(
                json.dumps({"role": "user", "content": "hi", "timestamp": 1000}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(store.title_for(cid1), "Greeting: hi")

            # Greeting followed by real question -> uses real question
            cid2 = store.new_id()
            store.path(cid2).write_text(
                json.dumps({"role": "user", "content": "hi", "timestamp": 1000}) + "\n"
                + json.dumps({"role": "assistant", "content": "Hello!", "timestamp": 1001}) + "\n"
                + json.dumps({"role": "user", "content": "Explain Python decorators", "timestamp": 1002}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(store.title_for(cid2), "Explain Python decorators")

            # Custom renamed title is never overwritten
            store.set_meta(cid2, {"title": "My Custom Title"})
            self.assertEqual(store.title_for(cid2), "My Custom Title")


if __name__ == "__main__":
    unittest.main()
