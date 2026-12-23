"""Exercise formatting with a real WingsDesk page, including compact mode."""
from live_harness import LiveRoom
from panel_tools import Desk, check


with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    empty_color = desk.js("getComputedStyle(document.querySelector('#send')).backgroundColor")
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
    check('Send lights up with a draft', desk.js("getComputedStyle(document.querySelector('#send')).backgroundColor") != empty_color)
    for width in (1280, 800, 480, 375, 320):
        room.resize(width, 700)
        desk.wait('innerWidth===' + str(width), 'resize')
        dims = desk.js("""['#sender-label','#input','#attach-btn','#mic','#schedule-btn','#send'].map(s=>{
            const r=document.querySelector(s).getBoundingClientRect(); return [s,r.left,r.right,r.width]})""")
        check(f'controls fit {width}', all(a>=0 and b<=width and w>0 for _,a,b,w in dims), dims)
        check(f'compact icons, Send then Schedule at {width}', desk.js("""(() => {
            const buttons = [...document.querySelectorAll('.send-group button')];
            return buttons.map(b => b.id).join() === 'send,schedule-btn'
                && buttons[0].ariaLabel === 'Send' && buttons[1].ariaLabel === 'Schedule message'
                && buttons[0].getBoundingClientRect().right < buttons[1].getBoundingClientRect().left
                && buttons.every(b => !b.textContent.trim() && b.title && b.getAttribute('aria-label')
                    && b.offsetWidth === 32 && b.offsetHeight === 32 && b.querySelector('svg').checkVisibility({visibilityProperty: true}));
        })()"""))
        desk.click('#schedule-btn')
        desk.wait("""(() => {
            const pop = document.querySelector('#schedule-popover');
            const r = pop.getBoundingClientRect();
            return pop.checkVisibility({visibilityProperty: true}) && r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight;
        })()""", f'schedule fits at {width}')
        desk.click('.sched-pop-cancel')
    desk.click('#format-toggle')
    desk.js("box.value='x'; box.select()")
    desk.click('[data-format="block"]')
    check('compact code block', desk.js("box.value === '```\\nx\\n```'"))
    check('no page errors', not desk.js('__errors.length'), desk.js('__errors'))
