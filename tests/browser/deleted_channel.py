"""Two real installations. The owner deletes their only team channel while a member is away: the member hears it later, and a
new channel of the same name is another one.

Run: ../../.tools/desktop-qt/bin/python deleted_channel.py [--shots FOLDER]
"""
import base64
import json
from pathlib import Path
import sys
import time

from live_harness import LiveRoom
from page_tools import check, ready

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
NOTE = "document.querySelector('#shared-note').innerText"
LIST = "[...document.querySelectorAll('#channel-sidebar-list .channel-sidebar-row')].map(e => e.innerText.replace(/\\s+/g, ' ').trim())"


def api(page, path, body):
    return page.js(f"""fetch('/api/{path}', {{method: 'POST', headers: {{'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'}},
        body: JSON.stringify({json.dumps(body)})}}).then(r => r.json())""")


def go(page, name):
    page.js(f"switchChannel({json.dumps(name)})")
    page.wait(f"activeChannel === {json.dumps(name)}", "the channel is open")


def shot(page, name):
    if SHOTS:
        page.call("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)  # without the buttons of the message under the mouse
        time.sleep(.3)
        (SHOTS / f"{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


def create(page, name):
    page.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
    page.wait(f"channelList.includes('{name}')", "the channel", 300)


def join(page, invite, name):
    page.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")

    def put(sel, text):
        page.js(f"(() => {{ const i = document.querySelector({json.dumps(sel)}); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
    put("#join-dialog input", invite)
    page.wait("/Hosted by/.test(document.querySelector('#join-dialog').innerText)", "preview", 400)
    put("#join-dialog .shared-card ~ label input", name)
    page.js("document.querySelector('#join-dialog .primary').click()")
    page.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    return page.js("activeChannel")


def ask_to_delete(page, name):
    page.js(f"deleteChannel({json.dumps(name)})")
    page.wait("!!document.querySelector('#ask-once[open]')", "it asks first")
    return page.js("document.querySelector('#ask-once').innerText")


with LiveRoom() as maya, LiveRoom() as ben:
    for page in (maya, ben):
        ready(page)
    maya.js("ws.send(JSON.stringify({type: 'update_settings', data: {username: 'maya'}}))")
    maya.wait("username === 'maya'", "her name")
    create(maya, "launch")
    go(maya, "launch")
    first = join(ben, api(maya, "sharing/launch/invites", {"uses": 1, "agents": []})["invite"], "ben")
    maya.wait("Shared.host('launch')", "shared", 400)
    maya.js("ws.send(JSON.stringify({type: 'message', channel: 'launch', text: 'THE OLD PLAN'}))")
    ben.wait("document.querySelector('#messages').innerText.includes('THE OLD PLAN')", "the member reads along", 400)
    maya.wait("Shared.absent('launch').length === 0", "both are there", 400)
    check("nobody is named while everyone is there", "Offline now" not in ask_to_delete(maya, "launch"))
    maya.js("document.querySelector('#ask-once').close()")

    ben.server.terminate()  # the member's computer is off
    ben.server.wait(20)
    maya.wait("Shared.absent('launch').join() === 'ben'", "the owner sees that", 1200)
    says = ask_to_delete(maya, "launch")
    check("the question names who hears it later, and why", "Offline now: ben." in says and "same network" in says, says)
    shot(maya, "delete-team-channel")
    maya.js("[...document.querySelectorAll('#ask-once button')].find(b => b.textContent === 'Delete channel').click()")
    maya.wait("!channelList.includes('launch')", "deleted", 300)
    maya.restart_server()
    ready(maya)
    ben.restart_server()
    ready(ben)
    ben.wait(f"Shared.is({json.dumps(first)}) && Shared.status({json.dumps(first)}) === 'removed'", "the member hears it, also after both were off", 1200)
    go(ben, first)
    ben.wait(f"{NOTE}.includes('deleted this channel')", "and reads who did it", 300)
    check("the old words are gone", "THE OLD PLAN" not in ben.js("document.querySelector('#messages').innerText"))
    check("nothing can be written", ben.js("document.querySelector('#input').disabled"))

    create(maya, "launch")
    go(maya, "launch")
    second = join(ben, api(maya, "sharing/launch/invites", {"uses": 1, "agents": []})["invite"], "ben")
    rows = ben.js(LIST)
    check("two rows of the same name, and the old one says so", sum("launch" in r for r in rows) == 2 and sum("deleted" in r for r in rows) == 1, rows)
    seen = ben.js("""(() => { const e = [...document.querySelectorAll('#channel-sidebar-list .tab-host')].find(x => x.textContent.includes('deleted')), r = e.getBoundingClientRect();
        let box = e.parentElement; while (getComputedStyle(box).overflowX === 'visible') box = box.parentElement;
        return r.right <= box.getBoundingClientRect().right + 1; })()""")
    check("the word deleted is not cut off", seen)
    check("the new channel is empty for both", all("THE OLD PLAN" not in p.js("document.querySelector('#messages').innerText") for p in (maya, ben)))
    go(ben, first)
    ben.wait(f"{NOTE}.includes('deleted this channel')", "the old one", 300)
    shot(ben, "deleted-channel")
    ben.js("document.querySelector('#shared-forget').click()")
    ben.wait(f"!Shared.is({json.dumps(first)}) || !{LIST}.some(r => r.includes('deleted'))", "off the list with one click", 400)
    check("the new one stays", ben.js(f"Shared.status({json.dumps(second)})") == "live")
print("deleted_channel: all passed")
