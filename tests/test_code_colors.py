"""The colours of code: by the file's ending, found from the text without one, and never a changed character."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parent.parent
RUN = """
global.window = {};
require(%s);
const out = JSON.parse(require('fs').readFileSync(0, 'utf8')).map(([path, text]) => { const read = window.Code.reader(path, text); return text.split('\\n').map(l => read(l)); });
console.log(JSON.stringify(out));
"""
NO_ENDING = {
    "python": ("#!/usr/bin/env python3\nprint('hi')", "cs"),
    "python without its first line": ("import os\n\ndef run(x):\n    return os.name", "ck"),
    "shell": ("#!/bin/sh\nif true; then\n  echo hi\nfi", "ck"),
    "C": ("#include <stdio.h>\n\nint main(void) {\n    return 0;\n}", "ck"),
    "JavaScript": ("#!/usr/bin/env node\nconst a = 1;", "ck"),
    "JSON": ('{\n  "a": true\n}', "cs"),
    "XML": ('<?xml version="1.0"?>\n<a><b/></a>', "ck"),
    "settings": ("[server]\nport = 80\nname = \"x\"", "ct"),
    "Dockerfile by its text": ("FROM debian\nRUN echo hi", "cf"),
}


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class Colors(unittest.TestCase):
    def read(self, files):
        return json.loads(subprocess.run(["node", "-e", RUN % json.dumps(str(ROOT / "static/code-colors.js"))], input=json.dumps(files),
                                         capture_output=True, text=True, check=True, timeout=30).stdout)

    def test_found_without_an_ending(self):
        for (name, (text, wanted)), lines in zip(NO_ENDING.items(), self.read([["tool", t] for t, _ in NO_ENDING.values()])):
            classes = {cls for line in lines for cls, _ in line}
            if name.startswith("Docker"):  # only that something is coloured
                self.assertTrue(classes - {""}, name)
            else:
                self.assertIn(wanted, classes, name)

    def test_prose_stays_plain(self):
        for path, text in (("LICENSE", "Permission is hereby granted, free of charge,\nto any person obtaining a copy of this software."), ("a.txt", "import os\ndef x():"), ("empty", "")):
            self.assertEqual({cls for line in self.read([[path, text]])[0] for cls, _ in line}, {""}, path)

    def test_the_ending_wins(self):
        self.assertIn(["cc", "# not a heading"], self.read([["a.py", "# not a heading"]])[0][0])

    def test_no_character_changes(self):
        files = [[str(p), p.read_text("utf-8")] for p in [*ROOT.glob("static/*.js"), *ROOT.glob("static/*.css"), *ROOT.glob("wingsdesk/server/*.py"), ROOT / "README.md", ROOT / "static/index.html"]]
        files += [["none", text] for _, text in files]  # the same files with their type found from the text
        for (path, text), lines in zip(files, self.read(files)):
            self.assertEqual("\n".join("".join(s for _, s in line) for line in lines), text, path)


if __name__ == "__main__":
    unittest.main()
