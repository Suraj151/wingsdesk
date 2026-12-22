"""One rule for the name of a person, in Settings and at joining a team channel."""
import unittest

from wingsdesk import usernames


class Names(unittest.TestCase):
    def test_ordinary_names_are_free(self):
        for name in ("maya", "Ben", "priya_s", "x", "2fast", "claudette", "allison", "a" * 32):
            self.assertEqual(usernames.refused(name), "", name)

    def test_agents_are_refused_in_every_spelling(self):
        for name in ("claude", "Codex", " GEMINI ", "claude-2", "ｃｌａｕｄｅ"):
            self.assertIn("name of an agent", usernames.refused(name), name)

    def test_a_running_agent_of_ones_own_is_refused_too(self):
        self.assertEqual(usernames.refused("music"), "")
        for name in ("music", "Music", "music-3"):
            self.assertIn("name of an agent", usernames.refused(name, ["music"]), name)

    def test_words_with_a_meaning_are_refused(self):
        for name in ("user", "All", "both", "everyone", "host", "Owner", "system"):
            self.assertIn("a meaning of its own", usernames.refused(name), name)

    def test_what_a_tag_cannot_hold_is_refused(self):
        for name in ("Priya Sharma", "", "-maya", "a/b", "a@b", "a" * 33, "maya\n"):
            self.assertEqual(usernames.refused(name), usernames.RULE, repr(name))

    def test_settings_and_join_window_say_the_same_rule(self):
        from wingsdesk.sharing.guest import Guest
        self.assertEqual(usernames.RULE, Guest.USERNAME)


if __name__ == "__main__":
    unittest.main()
