"""Every Copy button must use copyChatContent: the desktop window blocks navigator.clipboard."""
from pathlib import Path
import re
import unittest

STATIC = Path(__file__).resolve().parents[1] / "static"


class CopyButtonTests(unittest.TestCase):
    def test_only_the_shared_helper_writes_to_the_clipboard(self):
        direct = re.compile(r"clipboard\??\.write")
        found = [p.name for p in STATIC.rglob("*.js") if "vendor" not in p.parts and direct.search(p.read_text("utf-8"))]
        self.assertEqual(found, ["chat.js"])


if __name__ == "__main__":
    unittest.main()
