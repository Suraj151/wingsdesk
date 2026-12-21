"""Scroll beyond the virtual window and back across a multiline comment."""
from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    desk.js(r"""(() => {
        const view = document.createElement('div');
        document.body.append(view);
        const lines = Array.from({length: 75000}, (_, i) =>
            i === 20 ? '+/*' : i === 70200 ? '+*/' : '+return ' + i + ';');
        Changes.workspaceDiff(view, {diff: '@@ -0,0 +1,75000 @@\n' + lines.join('\n')}, 'demo.js');
        window.box = view.querySelector('.diff-scroll');
        box.style.cssText = 'height:400px;overflow:auto;position:fixed;inset:0';
    })()""")
    for line, cls in [(100, 'cc'), (2400, "cc"), (69000, "cc"), (71000, 'ck'), (2100, 'cc'), (300, 'cc'), (100, 'cc')]:
        desk.js(f"box.scrollTop = {line}*21")
        desk.wait(f"""[...box.querySelectorAll('.changes-line')].some(r =>
            r.lastChild.textContent === '+return {line};' && r.querySelector('.{cls}'))""", f'{line} {cls}')
        assert desk.js("box.querySelectorAll('.changes-line').length <= 500")
    print('Long diff colours passed down and back')
