"""Gate.shared_file keeps "may this file be shared under Git's ignore rules" for a few seconds for all windows of a file
(MC17). The answer counts for access: every change to where the rules come from must reach the next full check at once,
also with the answer kept (warm), and the same as without it (cold). Cases from Codex's review of mc23 (#4346, #4349)."""
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from wingsdesk.server import workspace_files
from wingsdesk.server.changes import ChangesError

from tests import test_workspace_many_channels_live as base

In = base.In


class TwoChannels(base.TwoChannels):
    """Its setup only."""


for _name in [n for n in dir(base.TwoChannels) if n.startswith("test_")]:
    setattr(TwoChannels, _name, None)


class Warm(TwoChannels):
    COLD = False

    async def asyncSetUp(self):
        # Git's settings for all repositories of this test only: a folder of its own, not the person's ~/.config
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home / "xdg"), "HOME": str(self.home)}))
        workspace_files._excludes.clear()
        await super().asyncSetUp()

    async def ben_open(self):
        ben = In(self.ben, "beninbbb", "b")
        await ben.open()
        file = next(iter(self.maya.files.values()))
        self.due(file)
        await ben.pull()  # a full check: its answer is kept for every window of the file
        return ben, file

    def due(self, file):
        """The next request of each window makes its full check (as after FULL seconds)."""
        for window in file.open.values():
            window.full = 0
        if self.COLD:
            self.gate.files_seen.clear()

    async def refused(self, ben, file):
        self.due(file)
        with self.assertRaises(ChangesError) as no:
            await ben.pull()
        self.assertEqual(no.exception.status, 403)
        self.assertEqual(str(no.exception), "This file is no longer shared.")

    async def test_kept_answer_serves_the_windows(self):
        ben, file = await self.ben_open()
        if not self.COLD:
            self.assertTrue(self.gate.files_seen)
        self.due(file)
        await ben.pull()  # nothing changed: still shared

    async def test_gitignore_put_back_with_its_old_time(self):
        rule = self.file.parent / ".gitignore"
        rule.write_text("x.txt\n")
        ben, file = await self.ben_open()
        old = rule.stat()
        tmp = rule.with_suffix(".tmp")
        tmp.write_text("a.txt\n")
        os.utime(tmp, ns=(old.st_atime_ns, old.st_mtime_ns))
        tmp.replace(rule)
        await self.refused(ben, file)

    async def test_gitignore_of_the_repository_above_the_workspace(self):
        parent = self.file.parent.parent  # this test's own temporary folder
        subprocess.run(["git", "init", "-q", str(parent)], check=True)
        ben, file = await self.ben_open()
        (parent / ".gitignore").write_text("a.txt\n")
        await self.refused(ben, file)

    async def test_info_exclude(self):
        subprocess.run(["git", "init", "-q", str(self.file.parent)], check=True)
        ben, file = await self.ben_open()
        (self.file.parent / ".git/info").mkdir(parents=True, exist_ok=True)
        (self.file.parent / ".git/info/exclude").write_text("a.txt\n")
        await self.refused(ben, file)

    async def test_core_excludes_file_of_the_repository_changes(self):
        root = self.file.parent
        rule = root / ".custom-ignore"
        rule.write_text("x.txt\n")
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        subprocess.run(["git", "-C", str(root), "config", "--local", "core.excludesFile", str(rule)], check=True)
        ben, file = await self.ben_open()
        rule.write_text("a.txt\n")
        await self.refused(ben, file)

    async def test_core_excludes_file_set_later(self):
        root = self.file.parent
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        ben, file = await self.ben_open()
        rule = self.home / "elsewhere-ignore"
        rule.write_text("a.txt\n")
        subprocess.run(["git", "-C", str(root), "config", "--local", "core.excludesFile", str(rule)], check=True)
        await self.refused(ben, file)

    async def test_included_settings_change_core_excludes_file(self):
        root = self.file.parent
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        config = root / "local.config"
        for name in ("a", "b"):
            (root / name).write_text(name + ".txt\n")
        config.write_text(f"[core]\n excludesFile = {root}/b\n")
        subprocess.run(["git", "-C", str(root), "config", "--local", "include.path", str(config)], check=True)
        ben, file = await self.ben_open()
        config.write_text(f"[core]\n excludesFile = {root}/a\n")
        await self.refused(ben, file)

    async def test_included_global_settings_by_condition(self):
        subprocess.run(["git", "init", "-q", str(self.file.parent)], check=True)
        rule, other = self.home / "rule", self.home / "other.config"
        rule.write_text("a.txt\n")
        other.write_text("[core]\n excludesFile = /nonexistent\n")
        (self.home / ".gitconfig").write_text(f"[includeIf \"gitdir:/\"]\n path = {other}\n")
        ben, file = await self.ben_open()
        other.write_text(f"[core]\n excludesFile = {rule}\n")
        await self.refused(ben, file)

    async def test_repository_kept_in_another_folder(self):
        git = self.home / "repo"
        subprocess.run(["git", "init", "-q", "--separate-git-dir", str(git), str(self.file.parent)], check=True)
        ben, file = await self.ben_open()
        (git / "info" / "exclude").write_text("a.txt\n")
        await self.refused(ben, file)

    async def test_included_settings_by_condition_in_the_repository(self):
        root = self.file.parent
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        config = root / "local.config"
        for name in ("a", "b"):
            (root / name).write_text(name + ".txt\n")
        config.write_text(f"[core]\n excludesFile = {root}/b\n")
        subprocess.run(["git", "-C", str(root), "config", "--local", f"includeIf.gitdir:{root}/.git.path", str(config)], check=True)
        ben, file = await self.ben_open()
        config.write_text(f"[core]\n excludesFile = {root}/a\n")
        await self.refused(ben, file)

    async def test_global_excludes_default_file(self):
        subprocess.run(["git", "init", "-q", str(self.file.parent)], check=True)
        ben, file = await self.ben_open()
        (self.home / "xdg/git").mkdir(parents=True)
        (self.home / "xdg/git/ignore").write_text("a.txt\n")  # Git's default core.excludesFile
        await self.refused(ben, file)

    async def test_global_core_excludes_file(self):
        subprocess.run(["git", "init", "-q", str(self.file.parent)], check=True)
        rule = self.home / "global-ignore"
        rule.write_text("x.txt\n")
        (self.home / ".gitconfig").write_text(f"[core]\n\texcludesFile = {rule}\n")
        ben, file = await self.ben_open()
        rule.write_text("a.txt\n")
        await self.refused(ben, file)

    async def test_global_excludes_without_a_repository(self):
        ben, file = await self.ben_open()  # a plain folder: Git's rules without a repository (see _outside_repository)
        (self.home / "xdg/git").mkdir(parents=True)
        (self.home / "xdg/git/ignore").write_text("a.txt\n")
        await self.refused(ben, file)


class Cold(Warm):
    """The same without the kept answer: what each case must give."""
    COLD = True
