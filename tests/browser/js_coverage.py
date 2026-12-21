"""How much of the page's JavaScript the browser tests run, and which functions never ran.

    mkdir /tmp/cov; WD_JSCOV=/tmp/cov python workspace_use.py; ...; python js_coverage.py /tmp/cov [--missing]
"""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "static"


def source_of(path):
    """The browser counts an emoji as two characters, Python as one: write two, or every place after it is off."""
    return re.sub("[\U00010000-\U0010ffff]", "xx", path.read_text("utf-8"))


def main(folder, missing):
    ran, functions = {}, defaultdict(dict)
    for file in Path(folder).glob("*.json"):
        for script in json.loads(file.read_text()):
            name = re.search(r"/static/([^?]+)", script["url"])[1]
            source = STATIC / name
            if not source.exists():
                continue
            text = source_of(source)
            hit = bytearray(b"\1") * len(text)
            for f in script["functions"]:  # outer ranges first, inner ones correct them
                for r in f["ranges"]:
                    a, b = r["startOffset"], min(r["endOffset"], len(text))
                    hit[a:b] = (b"\1" if r["count"] else b"\0") * max(b - a, 0)
                first = f["ranges"][0]
                key = f["functionName"], first["startOffset"]
                functions[name][key] = functions[name].get(key, 0) + first["count"]
            old = ran.get(name)
            ran[name] = hit if old is None else bytearray(x | y for x, y in zip(old, hit))
    total = [0, 0, 0, 0]
    for name in sorted(p.name for p in STATIC.glob("*.js")):
        text, hit = source_of(STATIC / name), ran.get(name)
        at, lines, good = 0, 0, 0
        for line in text.splitlines(True):
            start = at + len(line) - len(line.lstrip())
            at += len(line)
            if line.strip() and not line.strip().startswith(("//", "*", "/*")) and line.strip() not in ("}", "});", "};", "})();", "{"):
                lines += 1
                good += bool(hit and start < len(hit) and hit[start])
        known = functions[name]
        called = sum(v > 0 for v in known.values())
        for i, v in enumerate((lines, good, len(known), called)):
            total[i] += v
        print(f"{name:26} lines {good:5}/{lines:5} {100 * good / max(lines, 1):5.1f}%   functions {called:4}/{len(known):4}")
        if missing:
            for (fn, where), count in sorted(known.items(), key=lambda x: x[0][1]):
                if not count:
                    print(f"      line {text.count(chr(10), 0, where) + 1}: {fn or '(unnamed)'}")
    print(f"{'ALL':26} lines {total[1]}/{total[0]} {100 * total[1] / total[0]:.1f}%   functions {total[3]}/{total[2]} {100 * total[3] / max(total[2], 1):.1f}%")


if __name__ == "__main__":
    main(sys.argv[1], "--missing" in sys.argv)
