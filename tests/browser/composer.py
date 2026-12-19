"""Exercise formatting with a real WingsDesk page, including compact mode."""
from live_harness import LiveRoom
from panel_tools import Desk, check


with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    desk.js("window.box = document.querySelector('#input'); box.value='hello'; box.select()")
    desk.click('[data-format="bold"]')
    check('bold and selection', desk.js("box.value==='**hello**' && box.selectionStart===2 && box.selectionEnd===7"))
    desk.click('[data-format="bold"]')
    check('toggle', desk.js("box.value==='hello'"))
    desk.click('[data-format="highlight"]')
    check('highlight', desk.js("renderMarkdown(box.value).includes('<mark>hello</mark>')"))
    check('literal code and HTML', desk.js("""!renderMarkdown('`==hello==`').includes('<mark>') &&
        !renderMarkdown('==<img onerror=alert(1)>==').includes('<img')"""))
    desk.js("box.value='one\\ntwo'; box.select()")
    desk.click('[data-format="number"]')
    check('multiple lines', desk.js("box.value==='1. one\\n2. two'"))
    for width in (1280, 800, 480, 375, 320):
        room.resize(width, 700)
        desk.wait('innerWidth===' + str(width), 'resize')
        dims = desk.js("""['#sender-label','#input','#attach-btn','#mic','#recipients-btn','#send','#schedule-btn'].map(s=>{
            const r=document.querySelector(s).getBoundingClientRect(); return [s,r.left,r.right,r.width]})""")
        check(f'controls fit {width}', all(a>=0 and b<=width and w>0 for _,a,b,w in dims), dims)
    desk.click('#format-toggle')
    desk.js("box.value='x'; box.select()")
    desk.click('[data-format="block"]')
    check('compact code block', desk.js("box.value === '```\\nx\\n```'"))
    check('no page errors', not desk.js('__errors.length'), desk.js('__errors'))
