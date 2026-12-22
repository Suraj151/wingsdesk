"""Use the real Qt window and a disposable repository for Git actions."""
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from real_window import Desk, missing
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wingsdesk.server import workspaces


@unittest.skipIf(missing(), "needs " + missing())
class GitWindow(unittest.TestCase):
    def test_first_commit_with_an_unstaged_file(self):
        d = self.enterContext(Desk())
        folder = d.tmp / "git project"
        folder.mkdir()

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=folder, text=True).strip()

        git("init", "-q")
        for option, value in [("user.name", "Tester"), ("user.email", "test@example.org"),
                              ("commit.gpgsign", "false"), ("core.hooksPath", "/dev/null")]:
            git("config", option, value)
        (folder / "a.txt").write_text("one")
        (folder / "b.txt").write_text("two")
        row = workspaces.local({"server": {"data_dir": str(d.data)}}, "general", "Example")[0]
        workspaces.link(d.data, row["link_id"], folder)
        d.start()
        d.js("window.WorkspaceUse.own({id:'" + row["id"] + "',name:'Example',linked:true})")
        for side, after in (("unstaged", "staged"), ("staged", "unstaged"), ("unstaged", "staged")):
            selector = f'.wt-row[data-group="{side}"][data-path="a.txt"] .wt-git'
            d.wait(f"!!document.querySelector('{selector}') && !document.querySelector('.wt-git-busy')", side)
            x, y = d.page_at()
            dx, dy = d.js(f"""(() => {{
                const r = document.querySelector('{selector}').getBoundingClientRect();
                return [(r.x + r.width/2)*devicePixelRatio, (r.y + r.height/2)*devicePixelRatio];
            }})()""")
            d.screen.move(x + dx, y + dy)
            d.wait(f"getComputedStyle(document.querySelector('{selector}')).visibility === 'visible'", "hover action")
            d.click_page(selector)
            d.wait(f"""!!document.querySelector('.wt-row[data-group="{after}"][data-path="a.txt"]')""", after)
        d.click_page(".wt-commit-message")
        d.type("First change")
        d.wait("!document.querySelector('.wt-commit-button').disabled", "commit enabled")
        d.shot("workspace-git-qt")
        d.click_page(".wt-commit-button")
        d.wait("document.querySelector('.wt-commit-message').value === ''", "message clears on success")
        self.assertEqual(git("log", "-1", "--format=%s"), "First change")
        self.assertEqual(git("ls-tree", "--name-only", "HEAD"), "a.txt")
        self.assertEqual(git("status", "--porcelain"), "?? b.txt")
