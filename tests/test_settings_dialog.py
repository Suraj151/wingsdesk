"""Static checks for the categorised Settings dialog (static/settings-dialog.js)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "static"

# Every control the old top-bar strip offered. They must keep their ids, because
# chat.js, channels.js and desktop.js save and sync them by id.
STRIP_IDS = ["setting-username", "setting-subtitle", "setting-font", "setting-hops",
             "setting-history", "setting-contrast", "setting-channel-sidebar", "setting-fold-place",
             "setting-rules-refresh", "setting-default-recipients", "sound-settings", "import-history-btn", "import-file",
             "settings-toggle", "settings-bar"]
APPEARANCE_IDS = ["appearance-theme", "appearance-accent", "appearance-density",
                  "appearance-size", "appearance-motion", "appearance-reset"]


class SettingsDialogMarkupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (STATIC / "index.html").read_text(encoding="utf8")
        cls.js = (STATIC / "settings-dialog.js").read_text(encoding="utf8")
        cls.css = (STATIC / "settings-dialog.css").read_text(encoding="utf8")
        cls.chat = (STATIC / "chat.js").read_text(encoding="utf8")
        cls.desktop = (STATIC / "desktop.js").read_text(encoding="utf8")

    def test_page_loads_dialog_after_chat(self):
        self.assertIn('href="/static/settings-dialog.css?v=', self.html)
        chat = self.html.index('src="/static/chat.js?v=')
        dialog = self.html.index('src="/static/settings-dialog.js?v=')
        self.assertLess(chat, dialog)

    def test_dialog_markup_is_built(self):
        self.assertRegex(self.html, r'<aside id="settings-page"[^>]*>\s*<dialog id="settings-dialog" aria-labelledby="settings-title">')
        for needle in ("search.id = 'settings-search'", "'role', 'tablist'", "'role', 'tabpanel'",
                       "'aria-expanded'", "'aria-controls'", "toolPage(dialog)"):
            self.assertIn(needle, self.js)

    def test_every_strip_control_id_still_exists(self):
        for cid in STRIP_IDS:
            self.assertIn(f'id="{cid}"', self.html, cid)
        for cid in APPEARANCE_IDS:
            self.assertIn(cid.split("-", 1)[1], self.desktop, cid)

    def test_every_moved_control_is_a_real_control(self):
        ids = re.findall(r"\{ cat: '\w+', id: '([\w-]+)'", self.js)
        self.assertEqual(len(ids), len(set(ids)))
        for cid in ids:
            self.assertTrue(f'id="{cid}"' in self.html or cid in APPEARANCE_IDS, cid)
        self.assertEqual(set(APPEARANCE_IDS) - set(ids), set())
        for cid in ("setting-username", "setting-subtitle", "setting-font", "setting-hops",
                    "setting-history", "setting-contrast", "setting-channel-sidebar", "setting-fold-place",
                    "setting-rules-refresh", "import-history-btn"):
            self.assertIn(cid, ids)

    def test_every_setting_has_note_and_help(self):
        table = self.js[self.js.index("var SETTINGS = ["):self.js.index("var SOUND_TEXT")]
        blocks = table.split("{ cat: ")[1:]
        self.assertGreaterEqual(len(blocks), 15)
        for block in blocks:
            self.assertIn("note:", block)
            self.assertIn("help:", block)

    def test_strip_toggle_delegates_with_fallback(self):
        body = self.chat[self.chat.index("function toggleSettings() {"):]
        body = body[:body.index("\n}\n")]
        self.assertIn("window.SettingsDialog.toggle()", body)
        self.assertIn("getElementById('settings-bar')", body)

    def test_custom_room_values_are_preserved(self):
        self.assertIn("keepOption('setting-font', data.font)", self.js)
        self.assertIn("keepOption('setting-history', data.history_limit)", self.js)
        self.assertIn("10,000", self.js)
        self.assertIn("keepOption('setting-rules-refresh', data.rules_refresh_interval)", self.js)

    def test_no_secrets_or_owner_logic(self):
        for bad in ("8312", "pair-", "/decide", "/pending", "owner.js", "SESSION_TOKEN__ ||'"):
            self.assertNotIn(bad, self.js)
        self.assertNotIn("textContent = window.__SESSION_TOKEN__", self.js)

    def test_no_endless_animations(self):
        self.assertNotIn("infinite", self.css)
        self.assertNotRegex(self.css, r"animation[\w-]*\s*:")

    def test_narrow_layout_stacks(self):
        self.assertRegex(self.css, r"@container tool \(max-width: 620px\)[^@]*grid-template-columns: minmax\(0, 1fr\)")


class DesktopMenuTests(unittest.TestCase):
    def test_settings_menu_item_and_action(self):
        from wingsdesk.desktop import actions as desktop_actions
        src = (ROOT / "wingsdesk/desktop/actions.py").read_text(encoding="utf8")
        self.assertIn('"Settings…"', src)
        self.assertIn('QKeySequence("Ctrl+,")', src)
        action = next(a for a in desktop_actions.ACTIONS if a.control == "settings-toggle")
        self.assertEqual(action.label, "Open settings")

    def test_notifications_switch_updates_tray(self):
        from wingsdesk.desktop import ui as du

        class Tray:
            available = True
            synced = []

            def sync_notifications(self, on):
                self.synced.append(on)

        class Win:
            def get_current_url(self):
                return "http://127.0.0.1:8300/?desktop=1"

        class Ui:
            server_url = "http://127.0.0.1:8300/?desktop=1"
            window = Win()
            notifier = du.Notifier()
            tray = Tray()

        api = du.DesktopApi(Ui())
        self.assertFalse(api.notifications(False))
        self.assertEqual(Tray.synced, [False])
        self.assertFalse(api.notifications())
        self.assertEqual(Tray.synced, [False])


if __name__ == "__main__":
    unittest.main()
