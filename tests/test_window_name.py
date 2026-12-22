import re
import unittest
from pathlib import Path

from wingsdesk.desktop import APP_ID, installer

DESKTOP = Path(installer.__file__).parent


class WindowName(unittest.TestCase):
    """The desktop shows the name and icon of the menu entry only if the window calls itself like that entry's file."""

    def test_the_name_is_that_of_the_menu_entry(self):
        self.assertIn(f"{APP_ID}.desktop", Path(installer.__file__).read_text(encoding="utf-8"))

    def test_every_window_uses_it(self):
        made = {}
        for path in DESKTOP.glob("*.py"):
            for given in re.findall(r"(?:instance\(\) or |= )(?:\w+\.)?QApplication\((.*?)\)", path.read_text(encoding="utf-8")):
                made.setdefault(path.name, set()).add(given)
        self.assertIn("main.py", made)
        self.assertEqual({given for names in made.values() for given in names}, {"[APP_ID]"}, made)
        # pywebview makes the main window's application itself, from sys.argv.
        main = (DESKTOP / "main.py").read_text(encoding="utf-8")
        self.assertLess(main.index("sys.argv[0] = APP_ID"), main.index("if args.new_window and not args.check"))


if __name__ == "__main__":
    unittest.main()
