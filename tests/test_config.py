"""Settings: friendly errors for bad numbers, sensible defaults, old persona files upgraded."""
import os, sys, tempfile, unittest
from unittest import mock

# Stop the real .env file from loading during config tests
with mock.patch("dotenv.load_dotenv"):
    if "config" in sys.modules:
        import importlib
        C = importlib.reload(sys.modules["config"])
    else:
        import kai.core.config as C


def make(**env):
    base = {
        "MODEL_PROVIDER": "ollama",
        "WORKSPACE_DIR": os.path.join(tempfile.gettempdir(), "kai_cfg_ws"),
        "PERSONA_FILE": os.path.join(tempfile.gettempdir(), "kai_cfg_none.json"),
    }
    base.update(env)
    with mock.patch.dict(os.environ, base, clear=True):
        return C.Config()


class ConfigTests(unittest.TestCase):
    def test_bad_number_gives_friendly_message(self):
        with self.assertRaises(ValueError) as cm:
            make(MAX_TOKENS="abc")
        self.assertIn("MAX_TOKENS", str(cm.exception))
        self.assertIn("whole number", str(cm.exception))
        with self.assertRaises(ValueError) as cm:
            make(TEMPERATURE="hot")
        self.assertIn("TEMPERATURE", str(cm.exception))

    def test_ollama_default_model_matches_readme(self):
        self.assertEqual(make(MODEL_NAME="").model_config.name, "qwen2.5:7b")
        self.assertEqual(make(MODEL_NAME="llama3.2").model_config.name, "llama3.2")

    def test_default_persona_mentions_web_search(self):
        self.assertIn("web search", C.Persona().build_system_prompt())

    def test_old_saved_capabilities_are_upgraded(self):
        old = {"name": "KAI", "capabilities": C.OLD_DEFAULT_CAPABILITIES}
        self.assertEqual(C.Persona.from_dict(old).capabilities, C.Persona().capabilities)
        custom = {"capabilities": ["do my own thing"]}
        self.assertEqual(C.Persona.from_dict(custom).capabilities, ["do my own thing"])

    def test_desktop_control_setting(self):
        # Off by default
        self.assertFalse(make().app_config.desktop_control)
        self.assertFalse(make(DESKTOP_CONTROL="off").app_config.desktop_control)
        self.assertFalse(make(DESKTOP_CONTROL="false").app_config.desktop_control)
        # Enabled by on/true/yes/1
        self.assertTrue(make(DESKTOP_CONTROL="on").app_config.desktop_control)
        self.assertTrue(make(DESKTOP_CONTROL="true").app_config.desktop_control)
        self.assertTrue(make(DESKTOP_CONTROL="yes").app_config.desktop_control)
        self.assertTrue(make(DESKTOP_CONTROL="1").app_config.desktop_control)


if __name__ == "__main__":
    unittest.main()
