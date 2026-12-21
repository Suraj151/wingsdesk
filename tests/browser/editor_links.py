"""Run with .tools/desktop-qt/bin/python -B tests/browser/editor_links.py."""
from live_harness import LiveRoom


with LiveRoom() as room:
    room.open_page()
    agent = room.register("claude")[0]
    room.wait("!!document.querySelector('#status-claude')", "agent registered")
    room.js("""(() => {
      window.calls = [];
      window.pywebview = {api:{open_in_editor: (...args) => calls.push(args)}};
      const box = document.createElement('div');
      box.id='editor-test';
      box.style='position:fixed;inset:0;z-index:999999;background:white;color:black';
      box.innerHTML='See <code>src/file.py:17</code> and abc1234. <a>old.py:1</a> <pre>code.py:2</pre> ../file.py:3 1234567';
      document.body.append(box);
      window.beforeText=box.textContent;
      linkEditorRefs(box, 'claude');
      linkEditorRefs(box, 'claude');
      box.querySelector('.editor-ref').click();
    })()""")
    assert room.js("beforeText === document.getElementById('editor-test').textContent")
    assert room.js("calls.length") == 0
    assert room.js("document.querySelectorAll('#editor-test .editor-ref').length") == 2
    for i in range(2):
        x, y = room.js(f"""(() => {{
            const r=document.querySelectorAll('#editor-test .editor-ref')[{i}].getBoundingClientRect();
            return [r.x+r.width/2, r.y+r.height/2];
        }})()""")
        for event in ("mousePressed", "mouseReleased"):
            room.call("Input.dispatchMouseEvent", type=event, x=x, y=y, button="left", clickCount=1)
    assert room.js("calls") == [[agent, "src/file.py", 17], [agent, "git:abc1234", 1]], room.js("calls")
    print("PASS file and commit links, native click only, preserved markup")
