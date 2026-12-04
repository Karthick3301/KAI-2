import http.client
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from kai.core.chat_store import ChatStore
from kai.web import web_server


class _FakeMemory:
    def __init__(self):
        self.facts = []


class _FakeAssistant:
    def __init__(self, workspace_dir="."):
        from kai.core.config import Persona

        self.persona = Persona(name="KAI", role="helper")
        self.model_config = SimpleNamespace(name="qwen2.5:7b", provider="ollama", ollama_base_url="http://127.0.0.1:11434")
        self.config = SimpleNamespace(gemini_api_key=None, mistral_api_key=None)
        self.app_config = SimpleNamespace(desktop_control=False, workspace_dir=str(workspace_dir))
        self.tools_enabled = True
        self.memory = _FakeMemory()
        self.confirm = None
        self.history = []

    def get_history(self):
        return self.history

    def switch_chat(self, path):
        pass


class TestStage2SharedAssets(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.store = ChatStore(self.tmp_path / "chats")
        self.server = web_server.make_server(_FakeAssistant(self.tmp_path), "127.0.0.1", 0, store=self.store)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.state.stop_reminders()
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get_raw(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        headers = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, headers, body

    def test_shared_static_routes_served(self):
        for path, ctype in [
            ("/shared-theme.css", "text/css"),
            ("/ui/shared-theme.css", "text/css"),
            ("/shared-settings.js", "application/javascript"),
            ("/ui/shared-settings.js", "application/javascript"),
        ]:
            status, headers, body = self.get_raw(path)
            self.assertEqual(status, 200, path)
            self.assertIn(ctype, headers.get("content-type", ""))
            self.assertEqual(headers.get("cache-control"), "no-store")
            self.assertTrue(len(body) > 100)

    def test_shared_settings_contains_all_11_settings_in_order(self):
        js = (web_server.STATIC_DIR / "shared-settings.js").read_text(encoding="utf-8")
        labels = [
            "Assistant name",
            "Assistant role",
            "Tone",
            "Extra instructions",
            "Model",
            "Long-term memory",
            "Microphone",
            "Read-aloud",
            "Read-aloud voice",
            "Reply chime",
            "Accent colour",
        ]
        pos = -1
        for label in labels:
            nxt = js.find(label, pos + 1)
            self.assertGreater(nxt, pos, f"Missing or out-of-order label: {label}")
            pos = nxt

        self.assertIn("kaiSetColorWheel", js)
        self.assertIn("kaiSetColorHex", js)
        self.assertIn("kaiSetColorDefault", js)
        self.assertNotIn('name="accent"', js)


if __name__ == "__main__":
    unittest.main()
