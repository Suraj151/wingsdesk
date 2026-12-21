"""Local repositories and mocked system actions only."""
from pathlib import Path
import shutil
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch, call

from wingsdesk.desktop import sandbox


class Sandbox(unittest.TestCase):
    def setUp(self):
        for target, value in [
            ("sys.platform", "linux"), ("platform.freedesktop_os_release", lambda: dict(ID="ubuntu", VERSION_ID="24.04")),
            ("sys.stdin.isatty", lambda: True), ("os.geteuid", lambda: 1000),
            ("shutil.which", lambda name: "/usr/bin/bwrap"),
        ]:
            ctx = patch(target, value, create=True)
            ctx.start()
            self.addCleanup(ctx.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name in ("PROFILE", "EXTRA"):
            ctx = patch.object(sandbox, name, Path(tmp.name) / name)
            ctx.start()
            self.addCleanup(ctx.stop)

    @patch("wingsdesk.desktop.sandbox.admin")
    @patch("builtins.input", return_value="")
    def test_skip(self, ask, admin):
        with patch.object(sandbox, "probe", side_effect=["", "loopback", "loopback", "other"]):
            for interactive in (True, False, True, True):
                sandbox.check_codex(interactive)
        ask.assert_called_once()
        admin.assert_not_called()

    @patch("wingsdesk.desktop.sandbox.admin")
    @patch("builtins.input", return_value="y")
    def test_repair_then_recheck(self, ask, admin):
        def simulate(*args):
            if args[0] == "/usr/bin/apt-get" and args[1] == "install":
                sandbox.EXTRA.touch()
            if args[0] == "/usr/bin/install":
                sandbox.PROFILE.touch()
        admin.side_effect = simulate
        with patch.object(sandbox, "probe", side_effect=["bwrap: loopback: denied", ""]) as probe:
            sandbox.check_codex(True)
        self.assertEqual(probe.call_count, 2)
        self.assertEqual(admin.call_args_list[-1], call("/usr/sbin/apparmor_parser", "-r", str(sandbox.PROFILE)))

    @patch("wingsdesk.desktop.sandbox.admin")
    def test_existing_profile(self, admin):
        sandbox.PROFILE.touch()
        with patch.object(sandbox, "probe", return_value="still failed"):
            self.assertEqual(sandbox.repair(False), "still failed")
        admin.assert_called_once_with("/usr/sbin/apparmor_parser", "-r", str(sandbox.PROFILE))

    @patch("wingsdesk.desktop.sandbox.admin")
    def test_missing_tool(self, admin):
        with patch.object(sandbox, "probe", return_value=""):
            self.assertEqual(sandbox.repair(True), "")
        self.assertEqual(admin.call_args_list[-1], call("/usr/bin/apt-get", "install", "bubblewrap"))


    @patch("wingsdesk.desktop.sandbox.admin")
    @patch("builtins.input", side_effect=AssertionError("unexpected prompt"))
    def test_unavailable_or_managed(self, ask, admin):
        with patch.object(sandbox, "probe", return_value="loopback"):
            with patch("shutil.which", side_effect=lambda x: None if x == "sudo" else "/usr/bin/bwrap"):
                sandbox.check_codex(True)
            with patch("shutil.which", return_value="/opt/custom/bwrap"):
                sandbox.check_codex(True)
            with patch("os.geteuid", return_value=0):
                sandbox.check_codex(True)
            with patch("sys.stdin.isatty", return_value=False):
                sandbox.check_codex(True)
            disabled = sandbox.PROFILE.parent / "disable"
            disabled.mkdir()
            (disabled / sandbox.PROFILE.name).touch()
            sandbox.check_codex(True)
            self.assertTrue(sandbox.repair(False))
        admin.assert_not_called()

    @patch("wingsdesk.desktop.sandbox.probe")
    def test_platforms(self, probe):
        for system in ("darwin", "win32"):
            with patch.object(sys, "platform", system):
                sandbox.check_codex(True)
        for distro, version in (("ubuntu", "22.04"), ("ubuntu", "25.04"), ("debian", "12")):
            with patch("platform.freedesktop_os_release", return_value=dict(ID=distro, VERSION_ID=version)):
                sandbox.check_codex(True)
        probe.assert_not_called()

    @patch("builtins.input", return_value="y")
    @patch("wingsdesk.desktop.sandbox.admin")
    def test_admin_denial_and_retry(self, admin, ask):
        admin.side_effect = subprocess.CalledProcessError(1, "sudo")
        with patch.object(sandbox, "probe", side_effect=["loopback", "", "", subprocess.TimeoutExpired("bwrap", 10)]):
            for _ in range(4):
                sandbox.check_codex(True)
        ask.assert_called_once()
        admin.assert_called_once()

    @patch("wingsdesk.desktop.sandbox.admin")
    def test_missing_profile_source(self, admin):
        self.assertIn("Cannot safely", sandbox.repair(False))
        self.assertEqual(admin.call_count, 2)

    @patch("wingsdesk.desktop.sandbox.subprocess.run")
    def test_probe(self, run):
        with patch("shutil.which", return_value=None):
            self.assertIn("missing", sandbox.probe())
            run.assert_not_called()
        run.return_value = subprocess.CompletedProcess([], 1, stderr="bwrap: loopback: denied")
        self.assertIn("loopback", sandbox.probe())
        self.assertEqual(run.call_args.args[0][1:], ["--unshare-net", "--ro-bind", "/", "/", "/bin/true"])
        run.return_value = subprocess.CompletedProcess([], 0)
        self.assertEqual(sandbox.probe(), "")

    @patch("wingsdesk.desktop.sandbox.admin")
    def test_missing_then_loopback(self, admin):
        sandbox.PROFILE.touch()
        with patch.object(sandbox, "probe", side_effect=["loopback", ""]):
            self.assertEqual(sandbox.repair(True), "")
        self.assertEqual(admin.call_count, 3)

    @patch("wingsdesk.desktop.sandbox.admin")
    def test_healthy_repeat(self, admin):
        with patch.object(sandbox, "probe", return_value=""), patch("builtins.input") as ask:
            for _ in range(3):
                sandbox.check_codex(True)
            ask.assert_not_called()
        admin.assert_not_called()


@unittest.skipUnless(shutil.which("git") and shutil.which("sh"), "needs Git and sh")
class Update(unittest.TestCase):
    def test_fast_forward_and_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clone = root / "desktop copy"
            src = root / "upstream"
            folder = src / "macos-linux"
            folder.mkdir(parents=True)
            shutil.copy(Path(__file__).resolve().parents[1] / "macos-linux/update.sh", folder)
            setup = folder / "install_desktop.sh"
            setup.write_text("exit 42")
            def git(*args):
                subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                                "-c", "commit.gpgsign=false", *args], cwd=src, check=True, capture_output=True)
            git("init")
            git("add", ".")
            git("commit", "-m", "base")
            git("clone", str(src), str(clone))
            setup.write_text('echo "$1" > ran')
            git("commit", "-am", "refresh")
            cmd = ["sh", "macos-linux/update.sh", "--no-launch"]
            subprocess.run(cmd, cwd=clone, check=True, capture_output=True)
            self.assertEqual((clone / "ran").read_text().strip(), "--no-launch")
            (clone / "config.local.toml").write_text("preserve")
            subprocess.run(cmd, cwd=clone, check=True, capture_output=True)
            self.assertEqual((clone / "config.local.toml").read_text(), "preserve")
            (clone / "ran").unlink()
            (clone / "macos-linux/install_desktop.sh").write_text("touch ran")
            setup.write_text("echo updated > ran")
            git("commit", "-am", "conflict")
            self.assertNotEqual(subprocess.run(cmd, cwd=clone, capture_output=True).returncode, 0)
            self.assertFalse((clone / "ran").exists())

            subprocess.run(["git", "checkout", "--detach"], cwd=clone, check=True, capture_output=True)
            # Without a branch, and in a ZIP folder, the newest version is downloaded instead.
            archive = root / "zip"
            shutil.copytree(clone / "macos-linux", archive / "macos-linux")
            for copy in (clone, archive):
                (copy / "macos-linux/install_desktop.sh").write_text('echo "$@" > ran')
                subprocess.run(cmd, cwd=copy, check=True, capture_output=True)
                self.assertEqual((copy / "ran").read_text().strip(), "--download --no-launch")


class SharedChannelInstall(unittest.TestCase):
    def test_complete_install_and_partial_update(self):
        from wingsdesk.desktop.installer import check_sharing_files, ROOT
        check_sharing_files(ROOT)
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "data"
            data.mkdir()
            saved = data / "shared_channels.json"
            saved.write_text("keep")
            with self.assertRaisesRegex(SystemExit, "member_agents"):
                check_sharing_files(Path(folder))
            self.assertEqual(saved.read_text(), "keep")
