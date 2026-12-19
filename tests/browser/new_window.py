"""A window opened for a project folder lists that folder under Workspaces from the start."""
import os
from pathlib import Path
import tempfile

from live_harness import LiveRoom
from panel_tools import Desk, check


def main():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve() / "helloworldapp"
        folder.mkdir()
        os.environ["WINGSDESK_WORKSPACE"] = str(folder)
        with LiveRoom(1280, 800) as room:
            desk = Desk(room)
            desk.open()
            desk.wait("document.querySelector('#side-workspace .side-item span')?.textContent === 'helloworldapp'", "the folder is listed")
            check("the first steps don't ask for a project again", desk.js("![...document.querySelectorAll('#empty-chat strong, #empty-chat h3')].some(e => e.textContent === 'Add your project')"))
            check("the folder's path stays on this computer", tmp not in desk.js("document.documentElement.outerHTML"))
    print("new_window: all passed")


if __name__ == "__main__":
    main()
