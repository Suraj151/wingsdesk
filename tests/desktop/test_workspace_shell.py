"""Use the terminal through the real desktop, its session cookie and keyboard."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from real_window import Desk, missing, until
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wingsdesk.server import workspaces


@unittest.skipIf(missing(), "needs " + missing())
class ShellWindow(unittest.TestCase):
    def test_local_folder_keyboard_and_two_tabs(self):
        d = self.enterContext(Desk())
        folder = d.tmp / "project with spaces"
        folder.mkdir()
        (folder / "hello.txt").write_text("Hello")
        row = workspaces.local({"server": {"data_dir": str(d.data)}}, "general", "Example")[0]
        workspaces.link(d.data, row["link_id"], folder)
        d.start()
        d.js("window.WorkspaceUse.own({id:'" + row["id"] + "',name:'Example',linked:true})")
        d.wait("!!document.querySelector('.workspace-terminal-button')", "the workspace terminal button")
        d.click_page(".workspace-terminal-button")
        try:
            for i in (1, 2):
                if i == 2:
                    d.click_page(".workspace-terminal-new")
                d.wait(f"document.querySelectorAll('.workspace-terminal-screen .xterm').length === {i}",
                       "a terminal in each tab")
                d.wait("document.activeElement.classList.contains('xterm-helper-textarea')", "keyboard focus")
                target = folder / f"pwd{i}"
                d.type(f"pwd -P > pwd{i}")
                d.key("Return")
                until("the command ran in the right folder", 8, lambda: target.exists() and target.read_text().strip() == str(folder))
            d.key("Control_L+grave")
            d.wait("document.querySelector('.workspace-terminal').hidden", "hide without closing")
            d.key("Control_L+grave")
            d.wait("!document.querySelector('.workspace-terminal').hidden", "show again")
            d.click_page(".workspace-terminal-tab.active .workspace-terminal-close")
            d.wait("document.querySelectorAll('.workspace-terminal-tab').length === 1", "close only the active shell")
        finally:
            d.shot("workspace-terminal-test")
