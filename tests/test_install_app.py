"""The program goes to ~/.wingsdesk/app, the owner's data beside it, and nothing of the owner is lost on the way."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from wingsdesk import paths, places
from wingsdesk.desktop import install_app as ia
from wingsdesk.server.config import load_config

ROOT = Path(__file__).resolve().parents[1]
CONFIG = b'[server]\nport = 8300\ndata_dir = "./data"\n[images]\nupload_dir = "./uploads"\n[agents.claude]\ncommand = "claude"\ncwd = ".."\n'
FILES = ("wingsdesk/desktop/install_app.py", "run.py", "wrapper.py", "desktop.py", "install_desktop.py", "VERSION", "wingsdesk/a.py", "static/x.js")


class InstallApp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.user = Path(tmp.name).resolve() / "user"
        self.user.mkdir(mode=0o700)
        self.home = self.user / ".wingsdesk"
        env = mock.patch.dict(os.environ, HOME=str(self.user), USERPROFILE=str(self.user))
        env.start()
        self.addCleanup(env.stop)
        for name in ("XDG_DATA_HOME", "WINGSDESK_HOME", "WINGSDESK_DATA_DIR", "WINGSDESK_UPLOAD_DIR", "WINGSDESK_WORKSPACE"):
            os.environ.pop(name, None)

    def download(self, name="download", version="1"):
        source = self.user / name
        for file in FILES:
            (source / file).parent.mkdir(parents=True, exist_ok=True)
            (source / file).write_text(version)
        (source / "config.toml").write_bytes(CONFIG)
        return source

    def test_retry_after_interruption_before_first_use(self):
        source = self.download()
        write = places._write

        def interrupted(path, record):
            if path.name == "installed.json":
                raise OSError("power loss")
            write(path, record)

        with mock.patch.object(places, "_write", interrupted), self.assertRaises(OSError):
            ia.install(source)
        self.assertEqual(places.inspect_profile(self.home)[0], "interrupted")
        (self.home / "data/note").write_text("keep")
        ia.install(source)
        self.assertEqual(places.inspect_profile(self.home)[0], "active")
        self.assertEqual(next(self.home.glob(".interrupted-*/data/note")).read_text(), "keep")

    def test_new_user(self):
        app = ia.install(self.download())
        self.assertEqual(app, self.home / "app")
        where = paths.current(app)
        self.assertEqual(where, (self.home / "config", self.home / "data", self.home / "uploads", self.home / "backups"))
        config = load_config(app)
        self.assertEqual(config["server"]["data_dir"], str(where.data))
        self.assertEqual(config["images"]["upload_dir"], str(where.uploads))
        self.assertEqual(config["agents"]["claude"]["cwd"], str(where.data / "desktop-room"))
        if os.name == "posix":
            self.assertEqual(self.home.stat().st_mode & 0o77, 0)

    def test_the_download_can_be_deleted(self):
        source = self.download()
        app = ia.install(source)
        shutil.rmtree(source)
        self.assertEqual(load_config(app)["server"]["port"], 8300)

    def test_update_replaces_only_the_program(self):
        app = ia.install(self.download())
        (app / ".tools/desktop-qt").mkdir(parents=True)
        (self.home / "config/config.toml").write_bytes(CONFIG.replace(b"8300", b"8400"))
        (self.home / "data/jobs.json").write_text("[1]")
        (self.home / "uploads/a.png").write_bytes(b"a")
        (app / "wingsdesk/gone.py").write_text("1")
        new = self.download("later", "2")
        app = ia.install(new)
        self.assertEqual((app / "VERSION").read_text(), "2")
        self.assertFalse((app / "wingsdesk/gone.py").exists())
        self.assertTrue((app / ".tools/desktop-qt").is_dir())
        self.assertEqual(load_config(app)["server"]["port"], 8400)
        self.assertEqual((self.home / "data/jobs.json").read_text(), "[1]")
        self.assertTrue((self.home / "uploads/a.png").is_file())
        self.assertEqual((self.home / "app.previous/VERSION").read_text(), "1")

    def test_an_update_that_was_cut_off_is_put_right(self):
        app = ia.install(self.download())
        (app / ".tools").mkdir()
        new, previous = self.home / "app.new", self.home / "app.previous"
        shutil.copytree(app, new)  # the power went off after the old program was put aside
        shutil.rmtree(app / ".tools")
        app.rename(previous)
        ia._recover(self.home)
        self.assertEqual((app / "VERSION").read_text(), "1")
        self.assertTrue((app / ".tools").is_dir())
        self.assertFalse(new.exists())

    def test_an_incomplete_download_changes_nothing(self):
        ia.install(self.download())
        new = self.download("later", "2")
        (new / "wrapper.py").unlink()
        with self.assertRaisesRegex(ia.InstallError, "wrapper.py is missing"):
            ia.install(new)
        self.assertEqual((self.home / "app/VERSION").read_text(), "1")
        self.assertFalse((self.home / "app.new").exists())

    def test_not_while_the_app_is_open(self):
        from wingsdesk import former_name
        source = self.download()
        ia.install(source)
        code = f"import sys; sys.path.insert(0, {str(ROOT)!r})\nfrom wingsdesk.desktop import install_app as i\nprint(i.in_use(i.Path({str(self.home)!r})))"
        with former_name.only_server(self.home / "data"):
            self.assertEqual(subprocess.check_output([sys.executable, "-c", code], text=True).strip(), "True")
            with mock.patch.object(ia, "in_use", return_value=True), self.assertRaisesRegex(ia.InstallError, "Quit WingsDesk"):
                ia.install(source)

    def test_folders_of_somebody_else_are_left_alone(self):
        (self.home / "data").mkdir(parents=True)
        (self.home / "data/mine.txt").write_text("mine")
        with self.assertRaisesRegex(ia.InstallError, "did not make"):
            ia.install(self.download())
        self.assertEqual((self.home / "data/mine.txt").read_text(), "mine")
        self.assertFalse((self.home / "app").exists())

    def test_a_folder_called_app_of_somebody_else(self):
        source = self.download()
        ia.install(source)
        for name in ("app", "app.new", "app.previous"):
            folder = self.home / name
            if folder.exists():
                shutil.rmtree(folder)
            folder.mkdir()
            (folder / "mine.txt").write_text("mine")
            for file in ("desktop.py", "run.py", "VERSION"):  # a checkout of the owner is not ours either
                (folder / file).write_text("mine")
            with self.assertRaisesRegex(ia.InstallError, "was not made by WingsDesk"):
                ia.install(source)
            self.assertEqual((folder / "mine.txt").read_text(), "mine")
            shutil.rmtree(folder)
            ia.install(source)

    def test_a_copy_that_was_cut_off_is_thrown_away(self):
        source = self.download()
        ia.install(source)
        (self.home / "app.new").mkdir()
        (self.home / "app.new" / ia.NOTE).write_text("")
        (self.home / "app.new/half.py").write_text("x")
        ia.install(source)
        self.assertFalse((self.home / "app/half.py").exists())

    def test_the_download_must_not_lie_inside(self):
        with self.assertRaisesRegex(ia.InstallError, "another folder"):
            ia.install(self.download(".wingsdesk/wingsdesk"))

    def test_private_things_of_a_zip_installation_are_not_copied_as_program(self):
        source = self.download()
        for name in ("data/jobs.json", "uploads/a.png", ".tools/x", "config.local.toml", "wingsdesk/__pycache__/a.pyc"):
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_text("x")
        self.assertEqual({p.as_posix() for p in ia.program_files(source)}, {*FILES, "config.toml"})

    def test_the_installation_in_use_is_found_by_its_launcher(self):
        used, source = self.user / "my apps/wingsdesk", self.download()
        for program in (used, source):
            (program / "data").mkdir(parents=True)
            (program / "data/wingsdesk_log.jsonl").write_text("{}")
        self.assertEqual(ia.earlier(source, self.home), source)
        launcher = self.user / ".local/share/applications/wingsdesk-desktop.desktop"
        launcher.parent.mkdir(parents=True)
        launcher.write_text(f'[Desktop Entry]\nExec="{used}/.tools/desktop-qt/bin/python" "{used}/desktop.py"\n')
        self.assertEqual(ia.earlier(source, self.home), used)
        (used / ".git").write_text("gitdir: elsewhere")  # a copy for development
        self.assertEqual(ia.earlier(source, self.home), source)

    def test_an_earlier_installation_is_not_touched_and_the_owner_is_asked(self):
        source = self.download()
        (source / "data").mkdir()
        (source / "data/wingsdesk_log.jsonl").write_text('{"text": "old"}')
        self.assertIsNone(ia.install(source, agree=lambda old: self.assertEqual(old, source)))
        self.assertFalse(self.home.exists())
        ia.install(source)
        self.assertFalse((self.home / "data/wingsdesk_log.jsonl").exists())
        self.assertEqual((source / "data/wingsdesk_log.jsonl").read_text(), '{"text": "old"}')

    def test_the_question(self):
        args = mock.Mock(fresh=False)
        for typed, wanted in (("y", True), ("", False), ("n", False)):
            with mock.patch.object(ia.sys, "stdin") as stdin, mock.patch("builtins.input", return_value=typed), mock.patch("builtins.print"):
                stdin.isatty.return_value = True
                self.assertIs(ia.agree_empty(Path("/old"), args), wanted)
        with mock.patch.object(ia.sys, "stdin") as stdin:
            stdin.isatty.return_value = False
            with self.assertRaisesRegex(ia.InstallError, "Nothing was changed"):
                ia.agree_empty(Path("/old"), args)
            self.assertTrue(ia.agree_empty(Path("/old"), mock.Mock(fresh=True)))

    def test_update_without_the_download(self):
        source = self.download()
        ia.install(source)
        shutil.rmtree(source)
        newer = self.download("wingsdesk-dev", "2")
        archive = shutil.make_archive(str(self.user / "dev"), "zip", self.user, "wingsdesk-dev")
        shutil.rmtree(newer)
        with mock.patch("builtins.print"), ia.newest(Path(archive).as_uri()) as files:
            app = ia.install(files)
            folder = files
        self.assertEqual((app / "VERSION").read_text(), "2")
        self.assertFalse(folder.exists())

    def test_an_older_version_on_github_is_refused(self):
        older = self.download("wingsdesk-dev")
        (older / "wingsdesk/desktop/install_app.py").unlink()
        archive = shutil.make_archive(str(self.user / "dev"), "zip", self.user, "wingsdesk-dev")
        with mock.patch("builtins.print"), self.assertRaisesRegex(ia.InstallError, "older than yours"):
            with ia.newest(Path(archive).as_uri()):
                self.fail("too old")

    def test_no_internet_changes_nothing(self):
        with mock.patch("builtins.print"), self.assertRaisesRegex(ia.InstallError, "Check the internet connection"):
            with ia.newest((self.user / "missing.zip").as_uri()):
                self.fail("no files")


class DataBesideTheProgram(unittest.TestCase):
    """The data no longer lies in the program folder. These looked for the program's tmux beside the data."""

    def test_tmux_of_the_program(self):
        from wingsdesk.approvals import requests
        own = str(paths.ROOT / ".tools/bin/tmux")
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            with mock.patch.object(requests.shutil, "which", return_value=None):
                with mock.patch.object(requests.subprocess, "run", side_effect=OSError) as run:
                    try:
                        requests._pane(data, "claude", "claude", {}, False)
                    except OSError:
                        pass
                self.assertEqual(run.call_args[0][0][0], own)


class OtherCopies(unittest.TestCase):
    def test_a_checkout_keeps_its_own_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("wingsdesk", "app"):
                root = Path(tmp) / name
                root.mkdir()
                self.assertEqual(paths.current(root), (root, root / "data", root / "uploads", None))

    def test_an_unfinished_installation_never_shows_an_empty_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "data").mkdir()
            (Path(tmp) / "app").mkdir()
            with self.assertRaises(places.RecoveryRequired):
                paths.current(Path(tmp) / "app")


if __name__ == "__main__":
    unittest.main()
