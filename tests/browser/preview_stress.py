"""Repeated Markdown refreshes, table and code overflow in a narrow window."""
from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom(1280, 800) as room:
    d = Desk(room)
    d.open()
    js = d.js
    js(r"""(() => {
        window.pane = document.createElement('div');
        pane.className = 'workspace-preview';
        pane.style.cssText='position:fixed;inset:0 auto auto 0;width:320px;height:380px;overflow:auto';
        document.body.append(pane);
        const row = '| value '.repeat(32) + '|\n';
        window.sample = '# Test\n\n' + row + '| --- '.repeat(32) + '|\n' + row.repeat(4)
            + '\n## Code\n\n```sh\n' + 'abcdefgh'.repeat(100) + '\n```\n\n'
            + '[Details](#code) [File](next.md)\n\n'.repeat(20);
        window.renderBatch = n => {
            const start = performance.now();
            for (let i=0; i<n; i++) MarkdownPreview.show(pane, sample + i, {path:'README.md',open:()=>{}});
            return performance.now() - start;
        };
    })()""")

    def counts():
        room.call("HeapProfiler.collectGarbage")
        room.call("HeapProfiler.collectGarbage")
        return room.call("Memory.getDOMCounters")

    js("renderBatch(5)")
    before = counts()
    timings = [js("renderBatch(5)") for _ in range(20)]
    after = counts()
    print("100 refreshes ms", round(sum(timings)), before, after)
    assert after['nodes'] <= before['nodes'] + 100
    assert after['jsEventListeners'] <= before['jsEventListeners'] + 20
    assert js("pane.querySelectorAll('article').length===1 && pane.querySelectorAll('td').length===128")
    for width in (320, 600, 1100):
        js(f"pane.style.width='{width}px'")
        metrics = js("""(() => {
            const pre=pane.querySelector('pre'), heading=pane.querySelector('h2');
            return [pane.scrollWidth-pane.clientWidth, getComputedStyle(pre).whiteSpace,
                    parseFloat(getComputedStyle(heading).marginTop)];
        })()""")
        print(width, metrics)
        assert metrics[0] <= 1, 'the document itself scrolls sideways'
        assert metrics[1] == "pre" and metrics[2] >= 16, metrics
        assert js("""[...pane.querySelectorAll('table,pre')].every(e => {
            e.scrollLeft=100;
            return e.scrollLeft>0 && pane.scrollLeft===0;
        })"""), "wide code and tables scroll independently"
    assert not js('__errors.length'), js('__errors')
