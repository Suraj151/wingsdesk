"""Emoji insertion in the live chat composer, with an optional docs screenshot."""
import base64
import os
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Desk, check


with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    js = desk.js
    toggle = '.composer-actions .emoji-toggle'
    js("window.box=document.querySelector('#input');window.picker=()=>document.querySelector('.emoji-picker')")
    room.resize(680,640)
    desk.wait("innerWidth===680", "resize")
    desk.fill('#input', 'Thanks for the help! ')
    desk.click(toggle)
    desk.wait("picker()?.querySelector('input')===document.activeElement", 'search focused')
    if os.getenv('EMOJI_SHOT'):
        room.call("Runtime.evaluate", expression="new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))", awaitPromise=True)
        Path(os.environ['EMOJI_SHOT']).write_bytes(base64.b64decode(room.call('Page.captureScreenshot')['data']))
    desk.click('.emoji-results button[title="grin"]')
    check('insert without sending', js("box.value==='Thanks for the help! 😀' && document.activeElement===box && !picker()"))
    js("box.setSelectionRange(7,10)")
    desk.click(toggle)
    check('recent first', js("picker().querySelector('strong').textContent==='Recent'"))
    desk.type('heart on fire')
    desk.key('ArrowDown')
    desk.key('Enter')
    check('keyboard selection replaces only selected text', js("box.value==='Thanks ❤️‍🔥 the help! 😀' && box.selectionStart===12"),js("box.value"))
    for width in [1280,800,480,375,320]:
        room.resize(width,600)
        desk.wait('innerWidth===' + str(width),'resize')
        desk.click(toggle)
        check(f'picker visible at {width}',js("""(() => {
            const r=picker().getBoundingClientRect();
            return r.left>=0 && r.right<=innerWidth && r.top>=0 && r.bottom<=innerHeight &&
                picker().scrollWidth<=picker().clientWidth;
        })()"""))
        desk.type('zzzzz')
        desk.key('Escape')
        check('escape keeps draft',js("!picker() && document.activeElement===box && box.value.includes('❤️‍🔥')"))
    desk.click(toggle)
    desk.click('#input')
    check('outside click',js('!picker()'))
    check('repeat open and close',js("""(() => {
        const b=document.querySelector('.composer-actions .emoji-toggle');
        for(let i=0;i<100;i++){ b.click(); b.click(); }
        return !picker() && b.ariaExpanded==='false' && !__errors.length;
    })()"""),js('__errors'))
