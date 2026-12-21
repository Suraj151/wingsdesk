"""Exercise real startup, automatic scroll paging and an older search hit."""
import json
from find_live import LiveRoom, former_name

class HistoryRoom(LiveRoom):
    def _start_server(self):
        data = self.tmp / 'data'
        (data/'settings.json').write_text(json.dumps(dict(channels=['general'], history_limit='all')))
        with former_name.chat_file(data).open('x') as out:
            for i in range(3200):
                print(json.dumps(dict(id=i, sender='maya', text=f'Board pin{i:06}', channel='general',
                                      timestamp=1700000000 + i, time='12:00', type='chat')), file=out)
        return super()._start_server()

with HistoryRoom() as p:
    p.call('Page.addScriptToEvaluateOnNewDocument', source="localStorage.setItem('help_seen','1')")
    p.open_page()
    p.wait("!historyLoading && hasMessage(3199)", "newest")
    assert not p.js("hasMessage(2199)")
    import time
    time.sleep(1)
    pos = p.js("(()=>{let r=document.querySelector('#timeline').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
    for _ in range(15):
        if p.js("hasMessage(2199)"):
            break
        count = p.js("undrawn.get(activeChannel)?.length || 0")
        p.call("Input.dispatchMouseEvent", type="mouseWheel", **pos, deltaX=0, deltaY=-30000)
        time.sleep(.2)
        p.wait(f"(undrawn.get(activeChannel)?.length || 0) < {count} || hasMessage(2199)", "older rows")
    assert p.js("hasMessage(2199) && !hasMessage(100)")
    p.js("document.querySelector('#local-search-toggle').click()")
    p.wait("!!document.querySelector('.fb-text')", "search")
    p.js("""(()=>{const i=document.querySelector('.fb-text'); i.value='pin000100';
            i.dispatchEvent(new Event('input',{bubbles:true}))})()""")
    p.wait("document.querySelector('.fb-row')?.innerText.includes('000100')", "old match")
    p.js("document.querySelector('.fb-row').click()")
    p.wait("!!drawnRow(100)?.classList.contains('highlight')", "old row", 500)
    print("PASS old hit via live paging")
