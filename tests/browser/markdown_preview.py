"""Markdown preview on a real page, including local navigation and live refresh."""
import json
from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    js = desk.js
    js("""(async () => {
        if (!window.MarkdownPreview) await import('/static/markdown-preview.js');
        window.box = document.createElement('div');
        box.style.cssText = 'position:fixed;inset:0;width:340px;height:250px;overflow:auto;z-index:99999;background:var(--bg)';
        document.body.append(box);
        window.opened = [];
        window.show = text => MarkdownPreview.show(box, text, {path:'docs/start.md',open:p=>opened.push(p)});
    })()""")
    text = """# Title

[Read](../src/a%20b.js#L2) [Next](next.md) [Jump](#last-part)
[Outside](../../private) [Unsafe](javascript:alert) [Network](//example.invalid/a)
[Encoded](%2e%2e/%2e%2e/private) [Drive](C:%5Cfile) [Web](https://example.invalid/)

![Description](/preview-never-load.png)
<img src="/preview-never-load.png" onerror="window.ran=true">
<script>window.ran=true</script>

- [x] Task

| A | B |
|---|---|
| 1 | 2 |

""" + ('Paragraph\n\n' * 40) + '## Last part'
    js(f'window.source={json.dumps(text)}; show(source)')
    assert js("!window.ran && !box.querySelector('img,script,iframe,[onerror],[src],.file-link')")
    assert js("box.innerText.includes('Description') && box.querySelector('input:checked:disabled') && !!box.querySelector('table')")
    assert js("box.querySelectorAll('a').length===4 && box.querySelector('a[href]').rel.includes('noreferrer')")
    js("""const links=box.querySelectorAll('a'); links[0].click();
        links[1].dispatchEvent(new KeyboardEvent('keydown',{key:'Enter'}));links[2].click()""")
    assert js("opened") == ["src/a b.js", "docs/next.md"]
    assert js("box.scrollTop>100")
    js("box.scrollTop=95;show(source+' updated')")
    assert js("box.scrollTop===95 && box.querySelector('h2').textContent.endsWith('updated')")
    js("show('')")
    assert js("box.innerText.includes('empty') && !box.querySelector('a')")
    assert js("!performance.getEntriesByType('resource').some(r=>r.name.includes('preview-never-load'))")
    assert js("!__errors.length"), js("__errors")
    print('PASS Markdown, unsafe HTML, no image requests, links, anchors, scroll and empty file')
