"""Exercise the real offline editor with mouse and keyboard. Optional --shots folder."""
import base64
import json
from pathlib import Path
import sys
import time
from live_harness import LiveRoom
from panel_tools import Desk

sample = """#include <iostream>

int main() {
    // Show the greeting
    std::cout << "Hello, world!" << std::endl;
    return 0;
}
"""
shots = Path(sys.argv[2]) if sys.argv[1:2] == ["--shots"] else None
if shots:
    shots.mkdir(exist_ok=True, parents=True)

with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    room.resize(800, 480)
    js("""(async () => {
        window.edModule = await import('/static/code-editor.js?v=8');
        window.box = document.createElement('div');
        box.className = 'workspace-text code';
        box.style.cssText = 'position:fixed;inset:12px;width:auto;height:300px;z-index:99999';
        document.body.append(box);
        window.mountEditor = (path, text, readOnly=false) => {
            window.editor = edModule.mount(box, {path, text, readOnly});
            editor.focus();
        };
        window.appearance = theme => {
            localStorage.setItem('wingsdesk.appearance', JSON.stringify({theme}));
            dispatchEvent(new StorageEvent('storage', {key:'wingsdesk.appearance'}));
        };
        window.point = (line, col) => {
            const row = box.querySelectorAll('.cm-line')[line];
            const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
            while (walker.nextNode()) {
                const n = walker.currentNode;
                if (col >= n.length) { col -= n.length; continue; }
                const range = document.createRange();
                range.setStart(n, col); range.setEnd(n, col + 1);
                const r = range.getBoundingClientRect();
                return [r.x + 1, r.y + r.height/2];
            }
        };
    })()""")

    def mount(path="test.cpp", text=sample, locked=False):
        js(f"mountEditor({json.dumps(path)}, {json.dumps(text)}, {json.dumps(locked)})")
        wait("box.querySelector('.cm-line')?.offsetHeight > 0", "layout")

    def mouse(row, col, count=1, end=None, modifiers=0):
        x, y = js(f"point({row},{col})")
        assert js(f"getComputedStyle(document.elementFromPoint({x},{y})).cursor === 'text'")
        def send(kind, buttons):
            room.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left",
                      buttons=buttons, clickCount=count, modifiers=modifiers)
        send("mousePressed", 1)
        if end:
            x, y = js(f"point({end[0]},{end[1]})")
            send("mouseMoved", 1)
        send("mouseReleased", 0)

    def key(key, code, number, modifiers):
        for event in ("rawKeyDown", "keyUp"):
            room.call("Input.dispatchKeyEvent", type=event, key=key, code=code,
                      windowsVirtualKeyCode=number, modifiers=modifiers)

    def selected(expected):
        actual = js("Array.from(box.querySelectorAll('.wd-selected'), n => n.textContent).join('')")
        assert actual == expected, (actual[:100], expected[:100])

    def capture(theme):
        if shots:
            data = room.call("Page.captureScreenshot", format="png", clip=dict(x=12,y=12,width=776,height=300,scale=1))
            (shots / (theme + ".png")).write_bytes(base64.b64decode(data["data"]))

    mount()
    for theme in js("WingsDeskAppearance.options.theme.map(t => t[0])"):
        js(f"appearance('{theme}');editor.focus()")
        time.sleep(.08)
        mouse(4, 18, end=(4, 23))
        selected("Hello")
        assert js("getSelection().toString()") == "Hello"
        capture(theme)
        mouse(4, 18, count=2)
        selected("Hello")
        mouse(4, 18, count=3)
        selected(sample.splitlines()[4])
        assert js("box.querySelectorAll('.wd-newline').length === 1")
        assert js("getComputedStyle(box.querySelector('.cm-selectionLayer')).display === 'none'")
        mouse(4, 18)
        key("ArrowRight", "ArrowRight", 39, 8)
        selected("H")
        key("a", "KeyA", 65, 2)
        selected(sample.replace("\n", ""))
        assert js("editor.getText()") == sample
        print("PASS", theme, "drag, double/triple click, Shift+Right, Ctrl+A")

    # Selecting over empty lines moves no row and adds nothing, and the selected empty lines can be seen.
    gaps = "# One\n\nfirst words\n\n\nsecond words\n   \nthird words that are much longer than the others\n\nlast\n"
    mount("README.md", gaps)
    js("""window.rows = () => JSON.stringify([...box.querySelectorAll('.cm-line')].map(r => [r.getBoundingClientRect().top, r.offsetHeight]));
        window.marks = () => [...box.querySelectorAll('.wd-newline')].map(r => ['::before', '::after'].map(p => getComputedStyle(r, p)).filter(s => s.content === '""' && parseFloat(s.width) > 0).length)""")
    before = js("rows()")
    x, y = js("point(0, 2)")
    room.call("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", buttons=1, clickCount=1)
    for row in (2, 5, 7, 9, 5, 2, 7, 9):  # down, back up and down again, as by hand
        ax, ay = js(f"point({row}, 2)")
        for step in range(1, 6):
            room.call("Input.dispatchMouseEvent", type="mouseMoved", x=ax, y=y + (ay - y) * step / 5, button="left", buttons=1)
            assert js("rows()") == before, ("a row moved while selecting", row, js("rows()"), before)
        y = ay
    room.call("Input.dispatchMouseEvent", type="mouseReleased", x=ax, y=ay, button="left", buttons=0, clickCount=1)
    assert js("marks().length === 9 && marks().every(n => n === 1)"), js("marks()")
    assert js("editor.getText()") == gaps
    capture("empty-lines")
    key("a", "KeyA", 65, 2)
    assert js("rows()") == before and js("editor.getText()") == gaps
    print("PASS no row moves while selecting over empty lines")

    mount()
    mouse(2, 1)
    mouse(4, 1, modifiers=2)
    wait("box.querySelector('.wd-editor-bar').innerText.includes('2 cursors')", "multiple cursors")
    desk.type("X")
    assert js("editor.getText().split('X').length === 3")
    mount("file.py", "first = 1\nsecond = first\n", True)
    mouse(0, 1, count=2)
    selected("first")
    wait("!!box.querySelector('.cm-selectionMatch')", "matching word")
    desk.type("blocked")
    assert js("editor.getText().startsWith('first = 1')")
    mount("test.js", "")
    key("(", "Digit9", 57, 8)
    if not js("editor.getText()"):
        desk.type("(")
    assert js("editor.getText()") == "()"
    mount()
    wait("!!box.querySelector('.cm-foldGutter .cm-gutterElement:not([style*=visibility]) span[title]')", "fold control")
    desk.click('.cm-foldGutter .cm-gutterElement:not([style*=visibility]) span[title]')
    wait("!!box.querySelector('.cm-foldPlaceholder')", "folded")
    desk.click(".cm-foldPlaceholder")
    assert js("editor.getText()") == sample
    mount("long.txt", "a" * 20000 + "\nline" * 4999)
    mouse(0, 5, end=(0, 10))
    selected("aaaaa")
    assert js("box.querySelectorAll('.cm-line').length < 500")
    assert not js("__errors.length"), js("__errors")
    print("PASS multiple cursors, matching word, read-only, brackets, folding, long lines and 5000 lines")

    # Resolve the real CSS (including alpha layers) to sRGB using a one-pixel canvas.
    # Probe all syntax colours, even those absent from a particular example file.
    js("""window.contrast = () => {
        const ctx = document.createElement('canvas').getContext('2d', {willReadFrequently:true});
        function luminance(...colors) {
            for (const c of colors) { ctx.fillStyle = c; ctx.fillRect(0,0,1,1); }
            const [r,g,b] = Array.from(ctx.getImageData(0,0,1,1).data.slice(0,3),
                v => v <= 10 ? v/3294.6 : ((v/255+.055)/1.055)**2.4);
            return .2126*r + .7152*g + .0722*b;
        }
        const root = box.querySelector('.cm-editor'), bg = getComputedStyle(root).backgroundColor;
        const probe = root.querySelector('.cm-content').cloneNode(false);
        probe.style.visibility='hidden';
        const row = document.createElement('div'), mark = document.createElement('span'), token = document.createElement('span');
        row.className = 'cm-line cm-activeLine';
        mark.append(token); row.append(mark); probe.append(row); root.append(probe);
        const out = {};
        for (const state of ['', 'wd-selected', 'cm-searchMatch','cm-searchMatch cm-searchMatch-selected']) {
            mark.className = state;
            for (const name of ['', 'ck', 'cs', 'ct', 'cf', 'cn', 'cc']) {
                token.className = name;
                const a = luminance(bg, ...[row,mark,token].map(n=>getComputedStyle(n).backgroundColor));
                const b = luminance(getComputedStyle(token).color);
                out[(state||'active') + '/' + (name||'plain')] = (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
            }
        }
        probe.remove();
        return out;
    }""")
    worst = {}
    for path, text in [("main.cpp", sample), ("hello.py", "print(42)"), ("index.html", "<p>Hello</p>"),
                       ("test.json", '{"value":42}'), ("README.md", "# Header"), ("test.txt", "Hello")]:
        mount(path, text)
        for theme in js("WingsDeskAppearance.options.theme.map(t=>t[0])"):
            js(f"appearance('{theme}')")
            values = js("""WingsDeskAppearance.options.accent.map(([accent]) => {
                document.documentElement.dataset.accent = accent;
                return [accent,contrast()];
            })""")
            for accent, ratios in values:
                for state, ratio in ratios.items():
                    worst[theme] = min(worst.get(theme, (22,)), (ratio, path, accent, state))
    print("Lowest contrast per theme", worst)
    assert min(worst.values())[0] >= 4.5
    assert not js("__errors.length"), js("__errors")
