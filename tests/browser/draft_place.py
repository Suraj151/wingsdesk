"""Coming back to a half-typed text: the words, the cursor and the scroll position are where they were left."""
import json
import time

from live_harness import LiveRoom
from panel_tools import Desk
from page_tools import settled

LONG = "\n".join(f"line {i} of a long message" for i in range(60))
PLACE = "(e => [e.value.length, e.selectionStart, e.selectionEnd, e.selectionDirection, Math.round(e.scrollTop), e.clientHeight])(document.getElementById('%s'))"


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name)


with LiveRoom() as room:
    Desk(room).open()
    settled(room)
    js, box = room.js, PLACE % "input"
    js("['one', 'two'].forEach(name => ws.send(JSON.stringify({type: 'channel_create', name})))")
    room.wait("channelList.includes('one') && channelList.includes('two')", "two new channels")
    js("switchChannel('one')")

    def write(text, start, end, way="none", top=None):
        js(f"""(e => {{ e.focus(); e.value = {json.dumps(text)}; e.dispatchEvent(new Event('input', {{bubbles: true}}));
            e.setSelectionRange({start}, {end}, '{way}'); e.scrollTop = {'e.scrollHeight' if top is None else top}; }})(document.getElementById('input'))""")
        time.sleep(.1)
        return js(box)

    def away_and_back(*through):
        for channel in (*through, "one"):
            js(f"switchChannel('{channel}')")
            time.sleep(.25)
        return js(box)

    size = len(LONG)
    before = write(LONG, size, size)
    check("the long text is higher than its box", before[4] > 200, before)
    check("cursor at the end: a blank channel and back", (now := away_and_back("two")) == before, [before, now])
    check("the blank channel is blank", js("switchChannel('two'); document.getElementById('input').value") == "")
    js("switchChannel('one')")
    for _ in range(5):
        away_and_back("two", "general")
    check("many times, through several channels", (now := js(box)) == before, [before, now])

    before = write(LONG, 400, 700, "backward", 300)
    check("a selection made backwards", (now := away_and_back("two")) == before and now[3] == "backward", [before, now])
    before = write(LONG, 5, 5, top=900)
    check("scrolled away from the cursor", (now := away_and_back("two")) == before, [before, now])

    # The window is made narrow and wide again on the way (the box changes its layout and height), and the app loses focus.
    before = write(LONG, size - 200, size - 200, top=None)  # writing near the end, as people do
    room.resize(560, 800); time.sleep(.3); room.resize(1280, 800); time.sleep(.3)
    js("window.dispatchEvent(new Event('resize'))")
    check("the window narrowed and widened meanwhile", (now := away_and_back("two"))[4] == before[4], [before, now])
    js("document.getElementById('input').focus()"); time.sleep(.1)
    before = js(box)  # where the cursor can be seen, as when somebody types
    js("document.getElementById('input').blur(); switchChannel('two')"); time.sleep(.25)
    js("switchChannel('one')"); time.sleep(.25)
    check("back after the box lost focus", (now := js(box)) == before, [before, now])
    # Through a channel full of messages, back before they have all been drawn.
    js("""(async () => { for (let i = 0; i < 150; i++) await fetch('/api/messages', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN},
        body: JSON.stringify({sender: 'user', text: 'busy line ' + i + '\\n' + 'x'.repeat(200), channel: 'two'})}); })()""")
    time.sleep(1)
    for wait_ in (0, .05, .3, 1):
        js("switchChannel('two')"); time.sleep(wait_)
        js("switchChannel('one')"); time.sleep(.4)
        check(f"through a busy channel ({wait_} s there)", (now := js(box)) == before, [before, now])
    before = write(LONG, 5, 5, top=900)

    js("switchChannel('two')")
    other = write(LONG.replace("line", "other"), 50, 50, top=120)
    check("two long texts keep their own places", (now := away_and_back("one")) == before and
          (js("switchChannel('two')"), time.sleep(.25), js(box))[2] == other, [before, now, other])
    js("switchChannel('one')")
    time.sleep(.2)
    room.call("Page.reload")
    time.sleep(1)
    settled(room)
    room.wait("window.channelList?.includes('one') && activeChannel === 'one'", "page is back")
    time.sleep(.3)
    now = js(box)
    check("after a reload of the window too", now[:5] == before[:5], [before, now])
    js("document.getElementById('input').value = ''; document.getElementById('input').dispatchEvent(new Event('input', {bubbles: true}))")

    # The answer in a job.
    ids = js("""(async () => { const ids = []; for (const title of ['first', 'second']) {
        const r = await fetch('/api/jobs', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN},
            body: JSON.stringify({title, type: 'job', channel: 'general', created_by: 'user', body: ''})}); ids.push((await r.json()).id); } return ids; })()""")
    js("switchChannel('general')")
    room.wait(f"board.jobs.filter(j => {json.dumps(ids)}.includes(j.id)).length === 2", "jobs are here")
    answer = PLACE % "jobs-conv-input-text"
    js("document.getElementById('jobs-panel').classList.contains('hidden') && document.getElementById('jobs-toggle')?.click()")

    def job(i):
        js(f"openJobConversation({ids[i]})")
        room.wait(f"board.openId === {ids[i]} && document.getElementById('jobs-conv-input-text').checkVisibility({{visibilityProperty: true}})", "job open")
        time.sleep(.4)
    job(0)
    js(f"""(e => {{ e.focus(); e.value = {json.dumps(LONG)}; e.dispatchEvent(new Event('input', {{bubbles: true}}));
        e.setSelectionRange(700, 700); e.scrollTop = 500; }})(document.getElementById('jobs-conv-input-text'))""")
    time.sleep(.2)
    before = js(answer)
    job(1)
    check("the other job has its own empty box", js(answer)[0] == 0)
    job(0)
    check("an answer in a job", (now := js(answer)) == before, [before, now])
    print("draft_place: all passed")
