import unittest

from kai.web import web_server


class TestStage4HudUI(unittest.TestCase):
    def test_hud_html_uses_shared_settings_and_read_aloud_label(self):
        html = (web_server.STATIC_DIR / "hud.html").read_text(encoding="utf-8")
        self.assertIn('/ui/shared-theme.css', html)
        self.assertIn('/ui/shared-settings.js', html)
        self.assertIn('id="hudUnifiedSettingsMount"', html)
        self.assertIn('READ ALOUD: OFF', html)
        self.assertNotIn('VOICE: OFF', html)
        self.assertNotIn('YOUR NAME / ROLE NOTE', html)

    def test_hud_js_wires_shared_settings_chat_actions_and_fixes(self):
        js = (web_server.STATIC_DIR / "hud.js").read_text(encoding="utf-8")
        self.assertIn("KaiSharedSettings.buildSettingsMarkup", js)
        self.assertIn('KaiSharedSettings.applyAccent(sharedAccentHex, "hud")', js)
        self.assertIn("KaiSharedSettings.bindColorWheel", js)
        self.assertIn("KaiSharedSettings.migrateLocalSettings", js)
        self.assertIn("KaiSharedSettings.playReplyChime", js)
        self.assertIn('"READ ALOUD: ON"', js)
        self.assertIn('"READ ALOUD: OFF"', js)
        self.assertIn('/api/chat/rename', js)
        self.assertIn('/api/chat/delete', js)
        self.assertIn('confirm("Delete this chat?")', js)
        self.assertIn('loadHudChats()', js)


if __name__ == "__main__":
    unittest.main()
