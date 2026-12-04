import unittest

from kai.web import web_server


class TestStage3ClassicUI(unittest.TestCase):
    def test_classic_html_uses_shared_settings_and_no_presets(self):
        html = (web_server.STATIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('/ui/shared-theme.css', html)
        self.assertIn('/ui/shared-settings.js', html)
        self.assertIn('id="unifiedSettingsMount"', html)
        self.assertNotIn('JARVIS HUD Sound', html)
        self.assertNotIn('name="accent"', html)

    def test_classic_js_wires_shared_settings_and_chat_title(self):
        js = (web_server.STATIC_DIR / "app.js").read_text(encoding="utf-8")
        self.assertIn("KaiSharedSettings.buildSettingsMarkup", js)
        self.assertIn('KaiSharedSettings.applyAccent(sharedAccentHex, "classic")', js)
        self.assertIn("KaiSharedSettings.bindColorWheel", js)
        self.assertIn("KaiSharedSettings.migrateLocalSettings", js)
        self.assertIn("KaiSharedSettings.playReplyChime", js)
        self.assertIn('api("/api/settings"', js)
        self.assertIn('confirm("Delete this chat?")', js)
        self.assertIn('state.chat_title', js)


if __name__ == "__main__":
    unittest.main()
