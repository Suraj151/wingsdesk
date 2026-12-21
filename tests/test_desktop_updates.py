import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from wingsdesk.desktop import updates


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "VERSION").write_text("0.6.0")
        (self.root / "BUILD_COMMIT").write_text("a"*40)
        for name, value in [("ROOT", self.root), ("_cache", None)]:
            p = patch.object(updates, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(updates, "_fetch", return_value=[
            {"sha":"b"*40, "parents":[{"sha":"a"*40}], "commit":{"message":"Fix\nDetails"}}])
        self.fetch = p.start()
        self.addCleanup(p.stop)

    def test_zip_same_version_new_commit(self):
        data = updates.check()
        self.assertTrue(data["available"])
        self.assertEqual(data["notes"], "Fix")
        self.assertTrue(data["url"].endswith("/main.zip"))  # a ZIP comes from the release branch
        self.fetch.assert_called_once_with("main")
        self.assertIn("uploads/", " ".join(data["steps"]))

    def test_current(self):
        (self.root / "BUILD_COMMIT").write_text("b"*40)
        self.assertEqual(updates.check()["state"], "current")

    def test_unrelated_history(self):
        (self.root / "BUILD_COMMIT").write_text("c"*40)
        self.assertEqual(updates.check()["state"], "unknown")

    def test_offline(self):
        self.fetch.side_effect = OSError
        self.assertTrue(updates.check()["error"])
        self.assertFalse(updates.check()["available"])
        self.fetch.assert_called_once()

    def test_cache_and_manual_refresh(self):
        with patch.object(updates.time, "monotonic", side_effect=[1, 30, 31]):
            updates.check()
            updates.check()
            self.fetch.assert_called_once()
            self.fetch.side_effect = ValueError
            self.assertEqual(updates.check(True)["state"], "unknown")
            self.assertEqual(self.fetch.call_count, 2)

    def test_local_about_and_missing_revision(self):
        (self.root / "BUILD_COMMIT").unlink()
        self.assertEqual(updates.info()["current"], "0.6.0")
        self.assertEqual(updates.check()["state"], "unknown")
        self.fetch.assert_not_called()

    def test_fork(self):
        (self.root / ".git").mkdir()
        with patch.object(updates, "_git", side_effect=["dev", "a"*40, "https://example.org/fork"]):
            self.assertEqual(updates.check()["state"], "unknown")
        self.fetch.assert_not_called()

    def test_each_checkout_follows_its_own_branch(self):
        # main is the release, dev is development: each is checked against itself; any other branch is named, not checked.
        (self.root / ".git").mkdir()
        for branch in ("main", "dev"):
            self.fetch.reset_mock()
            with patch.object(updates, "_cache", None), patch.object(
                    updates, "_git", side_effect=[branch, "a"*40, "https://github.com/Suraj151/wingsdesk.git"]):
                data = updates.check()
            self.assertTrue(data["available"], branch)
            self.assertTrue(data["url"].endswith("/tree/" + branch))
            self.fetch.assert_called_once_with(branch)
        self.fetch.reset_mock()
        with patch.object(updates, "_cache", None), patch.object(
                updates, "_git", side_effect=["feature-x", "a"*40, "https://github.com/Suraj151/wingsdesk.git"]):
            data = updates.check()
        self.assertEqual(data["state"], "unknown")
        self.assertIn("main and dev branches only", data["error"])
        self.assertIn("feature-x", data["error"])
        self.fetch.assert_not_called()

    def test_a_cached_answer_is_not_used_for_another_branch(self):
        (self.root / ".git").mkdir()
        with patch.object(updates.time, "monotonic", side_effect=[1, 2]):
            for branch in ("main", "dev"):
                with patch.object(updates, "_git", side_effect=[branch, "a"*40, "https://github.com/Suraj151/wingsdesk.git"]):
                    updates.check()
        self.assertEqual([c.args for c in self.fetch.call_args_list], [("main",), ("dev",)])

    def test_the_installer_downloads_the_release_branch(self):
        from wingsdesk.desktop import install_app
        self.assertTrue(install_app.ZIP.endswith("/archive/refs/heads/main.zip"))

    def test_an_installed_app_says_one_command(self):
        with patch.object(updates.paths, "profile", return_value=self.root), patch.object(updates.platform, "system", return_value="Linux"):
            data = updates.info()
        self.assertEqual(data["install"], "app")
        self.assertIn("wingsdesk update", " ".join(data["steps"]))

    def test_git_instructions(self):
        (self.root / ".git").mkdir()
        for system, expected in [("Windows", "git pull --ff-only"), ("Linux", "sh macos-linux/update.sh")]:
            with patch.object(updates.platform, "system", return_value=system), patch.object(
                    updates, "_git", side_effect=["dev", "a"*40, "git@github.com:Suraj151/wingsdesk.git"]):
                data = updates.check()
                self.assertEqual(data["install"], "git")
                self.assertIn(expected, " ".join(data["steps"]))
                self.assertTrue(data["available"])
