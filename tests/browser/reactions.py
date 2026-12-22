"""Quick reactions on a real chat row in a disposable room."""
import json
import base64
import os
from pathlib import Path
import time

from live_harness import LiveRoom
from panel_tools import Desk


with LiveRoom() as room:
    desk = Desk(room)
    name, token = room.register()
    room.post("/api/send", {"sender": name, "text": "Ready for review", "channel": "general"}, token)
    desk.open()
    desk.wait("!!document.querySelector('.message.other .msg-text')", "agent message")
    mid = desk.js("+document.querySelector('.message.other').dataset.id")
    row = f'.message[data-id="{mid}"]'
    actions = row + " .msg-actions [data-emoji]"
    counts = row + " .reaction-counts [data-emoji]"

    def hover():
        desk.mouse("mouseMoved", 2, 2)
        desk.mouse("mouseMoved", *desk.spot(row + " .msg-text"))

    def expect_counts(expected):
        actual = f"""[...document.querySelectorAll({json.dumps(counts)})]
            .map(e => [e.dataset.emoji, Number(e.textContent.match(/[0-9]+/)?.[0] || 1)])"""
        desk.wait(f"JSON.stringify(({actual}).sort()) === JSON.stringify({json.dumps(expected)}.sort())",
                  f"reaction counts {expected}")

    hover()
    choices = desk.js(f"[...document.querySelectorAll({json.dumps(actions)})].map(e => e.dataset.emoji)")
    assert len(choices) == len(set(choices)) == 5 and all(choices), choices
    for emoji in choices:
        desk.spot(f'{actions}[data-emoji="{emoji}"]')

    # Replayed updates replace the previous counts. Job and chat ids can coincide.
    desk.js("""for(let i=0;i<1000;i++) MessageReactions.update(%d, {maya:'👍',lee:'👍'});
        handleServerEvent({type:'reaction', job_id:1, id:%d, reactions:{sam:'😂'}})""" % (mid, mid))
    expect_counts([["👍", 2]])
    assert desk.js(f"document.querySelectorAll('{row} .reaction-options').length") == 1
    first, second = choices[:2]
    for reactions, expected in [
        ({"maya": first, "lee": first, "sam": second}, [[first, 2], [second, 1]]),
        ({"maya": second}, [[second, 1]]),
        ({}, []),
    ]:
        event = dict(type="reaction", id=mid, channel="general", reactions=reactions)
        desk.js(f"handleServerEvent({json.dumps(event)})")
        expect_counts(expected)

    for width in (1280, 900, 680, 625, 580, 420, 375, 320):
        room.resize(width, 500)
        desk.wait(f'innerWidth==={width}', 'resize')
        desk.js(f"MessageReactions.update({mid}, {{maya:'👍',lee:'👍',sam:'❤️'}})")
        hover()
        time.sleep(.2)
        if os.getenv("REACTION_SHOTS"):
            Path(os.environ["REACTION_SHOTS"],f"{width}.png").write_bytes(
                base64.b64decode(room.call("Page.captureScreenshot")['data']))
        for target in [actions, counts, row+' .reply-btn', row+' .convert-job-pill',row+' .delete-btn']:
            desk.spot(target)
        assert desk.js("""(() => {
            const r = document.querySelector('.message.other');
            if (r.querySelector('.reply-btn').getBoundingClientRect().bottom > r.querySelector('.reaction-options').getBoundingClientRect().top) return false;
            const a = r.querySelector('.msg-actions').getBoundingClientRect();
            const buttons = [...r.querySelectorAll('.msg-actions > button')].filter(x=>x.offsetWidth);
            if (!buttons.length || buttons.some((x,i)=>Math.abs(x.getBoundingClientRect().left+x.offsetWidth/2-a.left-(i+0.5)*a.width/buttons.length)>1.5)) return false;
            const b = r.querySelector('.convert-job-pill').getBoundingClientRect();
            return a.left >= b.right || b.left >= a.right || a.top >= b.bottom || b.top >= a.bottom;
        })()"""), width
        assert desk.js("document.querySelector('#messages').scrollWidth<=document.querySelector('#messages').clientWidth"),width
    desk.click(counts)
    desk.wait("document.querySelectorAll('.reaction-people li').length===3", "read all three reactions")
    desk.click('.reaction-people [data-filter="❤️"]')
    assert desk.js("document.querySelectorAll('.reaction-people li').length") == 1
    desk.key("Escape")
    desk.js(f"MessageReactions.update({mid}, {{}})")
    room.resize(680, 500)
    hover()
    desk.js("""window.originalSend = ws.send;
        ws.send = function(data) { if (JSON.parse(data).type !== 'react') originalSend.call(this,data); }""")
    desk.click(actions)
    desk.js(f"MessageReactions.update({mid}, {{other:'👍'}})")
    time.sleep(.25)
    assert desk.js(f"getComputedStyle(document.querySelector('{row} .msg-actions')).opacity === '1'")
    desk.js("""handleServerEvent({type:'error',text:'The reaction was not saved: refused'});
        ws.send = originalSend""")
    assert desk.js(f"getComputedStyle(document.querySelector('{row} .msg-actions')).opacity === '1'")
    desk.js(f"MessageReactions.update({mid}, {{}})")
    desk.wait("!document.querySelector('.toast')", "refusal notice clears")
    # Require an actual server echo even if the page paints optimistically.
    desk.js("""window.echoes = [];
        ws.addEventListener('message', e => {
            const msg = JSON.parse(e.data);
            if (msg.type === 'reaction' && msg.id === %d) echoes.push(msg.reactions);
        })""" % mid)
    for i, (emoji, remaining) in enumerate([(first, [first]), (second, [second]), (second, [])]):
        hover()
        desk.click(f'{actions}[data-emoji="{emoji}"]')
        desk.wait(f"echoes.length > {i}", "server reaction event")
        assert desk.js(f"Object.values(echoes[{i}])") == remaining
        desk.wait(f"""getComputedStyle(document.querySelector('{row} .msg-actions')).opacity === '0'""", "saved reaction closes actions")
        expect_counts([[value, 1] for value in remaining])
        if i == 0 and os.getenv("REACTION_SHOTS"):
            time.sleep(.2)
            Path(os.environ["REACTION_SHOTS"],"saved.png").write_bytes(
                base64.b64decode(room.call("Page.captureScreenshot")['data']))
    hover()
    desk.click(f'{actions}[data-emoji="😂"]')
    expect_counts([["😂",1]])
    room.call("Page.reload")
    desk.wait("typeof historyLoading !== 'undefined' && !historyLoading && !!document.querySelector('.reaction-counts')", "reactions after reload")
    expect_counts([["😂",1]])
    desk.js(f"document.querySelector('{counts}').focus()")
    desk.key("Enter")
    desk.wait("document.querySelector('.reaction-people li bdi')?.textContent==='You'", "Enter opens read-only list")
    desk.click(".reaction-people li")
    expect_counts([["😂",1]])
    desk.key("Escape")
    desk.wait("!document.querySelector('.reaction-people:popover-open')", "Escape closes reaction list")
    room.resize(760, 750)
    time.sleep(.25)
    desk.js(f"MessageReactions.update({mid}, {{[username]:'😂', Maya:'👍', Ben:'👍', Zoe:'❤️'}})")
    desk.click(counts)
    desk.wait("document.querySelectorAll('.reaction-people li').length===4", "names and reactions")
    if os.getenv("REACTION_SHOTS"):
        Path(os.environ["REACTION_SHOTS"],"list.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot")['data']))
    desk.click('.reaction-people [aria-label="Close reactions"]')
    desk.js(f"MessageReactions.update({mid}, {{[username]:'😂'}})")
    hover()
    desk.click(f'{actions}[data-emoji="😂"]')
    expect_counts([])
    assert not desk.js("__errors"), desk.js("__errors")
    print("PASS five quick reactions, grouped counts, add, switch and remove")
