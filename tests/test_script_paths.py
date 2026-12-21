"""Every Python file or module that a start, install or update script runs must exist."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ScriptPaths(unittest.TestCase):
    def test_targets_exist(self):
        seen = 0
        for script in [*(ROOT / "macos-linux").iterdir(), *(ROOT / "windows").iterdir()]:
            text = script.read_text(encoding="utf8", errors="replace")
            for name in re.findall(r"(?<![\w/\\\\.-])([A-Za-z_]+\.py)\b", text):
                seen += 1
                self.assertTrue((ROOT / name).exists(), (script.name, name))
            for module in re.findall(r"-m (wingsdesk[\w.]+)", text):
                seen += 1
                self.assertTrue((ROOT / (module.replace(".", "/") + ".py")).exists(), (script.name, module))
        self.assertGreater(seen, 20)


if __name__ == "__main__":
    unittest.main()
