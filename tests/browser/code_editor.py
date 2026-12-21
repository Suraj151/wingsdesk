"""The offline editor in the app's real page. No CDN or network language service."""
import json
import time
from live_harness import LiveRoom
from panel_tools import Desk

examples = {
    "top.v": "module top; endmodule", "top.sv": "logic a;", "test.vhd": "entity demo is",
    "test.vhdl": "architecture rtl of demo is", "main.s": "mov $42, %eax", "a.asm": "mov $4, %eax",
    "build/Dockerfile": "FROM alpine", "CMakeLists.txt": 'set(NAME "demo")', "tool.cmake": 'set(X "value")',
    "a.php": "<?php echo 42;", "a.swift": "let value = 42", "test.ps1": 'Write-Output "ok"',
    "file.scss": "$foo: 42px;", "file.less": "@foo: 42px;", "test.pl": "print 42;",
    "test.R": "value <- 42", "a.jsonc": '// comment', "app.vue": "<template><p>Hey</p></template>",
    "App.java": "class Main {}", "main.cs": "class Program {}", "a.kt": "fun f() = 1",
    "file.scala": "class Example {}", "a.dart": "int answer() { return 42; }", "main.go": "package main",
    "query.sql": "SELECT 42", "a.rb": "def hello", "a.lua": "return 42",
    "sample.xml": "<name>value</name>", "test.ini": "[settings]\nkey = true", "patch.diff": "+added",
    "a.jsx": "const a = <div/>;", "b.tsx": "const b = <b/>;",
    "app.js": "const a = 1;", "site.css": "p { color: red; }", "page.html": "<p>Hi</p>",
    "app.py": "def hello():\n    return 42", "main.c": "int main() {return 1;}",
    "main.cpp": "class Answer {};", "main.rs": "fn main() {}", "app.toml": 'name = "Hello"',
    "data.json": '{"n": 42}', "a.TS": "const n: number = 4;", "notes.md": "# Header",
    "a.yaml": "x: 42", "a.sh": 'echo "OK"',
}

with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    js("""(async () => {
        window.edModule = await import('/static/code-editor.js?v=8');
        window.box = document.createElement('div');
        box.className = 'workspace-text';
        box.style.cssText = 'position:fixed;inset:12px;width:auto;height:300px;z-index:99999;padding:0';
        document.body.append(box);
        window.changes = [];
        window.mountEditor = (path, text, readOnly=false) => {
            window.editor = edModule.mount(box, {path, text, readOnly, onChange: s => changes.push(s)});
            editor.focus();
        };
    })()""")
    for path, text in examples.items():
        js(f"mountEditor({json.dumps(path)}, {json.dumps(text)})")
        assert js("editor.getText()") == text
        assert js("box.querySelectorAll('.cm-editor').length === 1")
        assert js("!!box.querySelector('.cm-line :is(.ck,.ct,.cn,.cf,.cs,.cc)')"), path
    print("PASS syntax and exact text", len(examples))
    js(r"mountEditor('example.py', 'if ready:\n    start()\n\n    stop()\nfinish()')")
    assert js("box.querySelectorAll('.cm-line')[2].classList.contains('wd-indent')")
    assert js("!box.querySelectorAll('.cm-line')[4].classList.contains('wd-indent')")
    for path in ("notes.txt", "unknown", "a.xyz"):
        js(f"""mountEditor({json.dumps(path)}, '<img src=x onerror=alert(1)>')""")
        assert js("!box.querySelector('img') && box.querySelector('.wd-editor-bar').innerText.includes('Plain text')")
    js("mountEditor('hello.py', 'print(42)\\n', true)")
    desk.type("should not change")
    assert js("editor.getText() === 'print(42)\\n' && changes.length === 0")
    js("editor.setReadOnly(false); editor.focus()")
    desk.type("# नमस्ते\n")
    wait("changes.length > 0", "typing")
    assert js("changes.at(-1) === editor.getText() && editor.getText().includes('नमस्ते')")
    desk.click('.wd-editor-bar button')
    wait("!!box.querySelector('.cm-search input')", "search")
    for width in (920, 320):
        js(f"box.style.width='{width}px';box.style.height='470px'")
        assert js("""(() => {
            const bar = box.querySelector('.cm-search'), rect = bar.getBoundingClientRect();
            const file = box.querySelector('.cm-scroller').getBoundingClientRect();
            return rect.bottom <= file.top + 1 && bar.scrollHeight <= bar.clientHeight + 1 &&
                [...bar.querySelectorAll('input,button')].every(node => {
                    const r = node.getBoundingClientRect();
                    return r.top >= rect.top && r.bottom <= rect.bottom + 1 &&
                        r.left >= rect.left && r.right <= rect.right + 1;
                });
        })()"""), width
    js("box.style.width='auto'; box.style.height='300px'")
    js("editor.setReadOnly(true); editor.focus()")
    text = js("editor.getText()")
    desk.type("blocked")
    assert js("editor.getText()") == text
    assert js("box.querySelector('.cm-content').getAttribute('aria-readonly')") == "true"
    print("PASS plain text, Unicode, find, permission changes, draft retention")
    def shortcut(key, code, number, modifiers=2):
        for event in ("rawKeyDown", "keyUp"):
            room.call("Input.dispatchKeyEvent", type=event, key=key, code=code,
                      windowsVirtualKeyCode=number, modifiers=modifiers)

    js("mountEditor('a.js', '(x)')")
    wait("box.querySelectorAll('.cm-matchingBracket').length === 2", "matched parentheses")
    shortcut("]", "BracketRight", 221)
    wait("editor.getText() === '    (x)'", "indent")
    shortcut("z", "KeyZ", 90)
    wait("editor.getText() === '(x)'", "undo")
    shortcut("z", "KeyZ", 90, 10)
    wait("editor.getText() === '    (x)'", "redo")
    shortcut("[", "BracketLeft", 219)
    wait("editor.getText() === '(x)'", "outdent")
    shortcut("f", "KeyF", 70)
    wait("!!box.querySelector('.cm-search input:focus')", "find shortcut")
    desk.type("x")
    room.call("Input.dispatchKeyEvent", type="keyUp", key="x", code="KeyX", windowsVirtualKeyCode=88)
    wait("!!box.querySelector('.cm-searchMatch')", "match")
    room.resize(375, 740)
    wait("innerWidth === 375", "phone")
    assert js("box.scrollWidth <= box.clientWidth + 1")
    desk.key("Escape")
    wait("!box.querySelector('.cm-search')", "close search")
    print("PASS matching, indentation, undo/redo, search and narrow layout")

    js("mountEditor('large.js', 'const x = 1;\\n'.repeat(38000))")
    assert js("editor.getText().length === 494000 && box.querySelectorAll('.cm-line').length < 500")
    js("editor.destroy(); editor.destroy()")
    assert js("!box.firstChild && !__errors.length"), js("__errors")
    print("PASS large file and cleanup")

    def cycles():
        js("""(() => {
            for (let i=0; i<50; i++) {
                mountEditor('x.py', 'print(42)', !!(i % 2));
                editor.destroy();
            }
            window.editor = null;
        })()""")
        time.sleep(.35)
        room.call("HeapProfiler.collectGarbage")
        return room.call("Memory.getDOMCounters")

    cycles()  # one round first: the page settles (where the keyboard is, lists drawn once), then it is measured
    before = cycles()
    after = cycles()
    print('100 mount/destroy cycles', before, after)
    assert after['nodes'] <= before['nodes'] + 100 and after['jsEventListeners'] <= before['jsEventListeners'] + 10
    assert not js("__errors.length"), js("__errors")
