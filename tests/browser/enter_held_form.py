"""Enter held down does a thing once, in every kind of field; other held keys still type.

Keys repeat while they are held. Enter in a one-line field runs its save, rename or create (its own handler, or the
form's implicit submission), and Enter in a chat box sends. Each must happen once for one press, also when the answer
is back before the key repeats (a slow computer) and when a refusal moves the keyboard into a field.
Run: ../../.tools/desktop-qt/bin/python enter_held_form.py
"""
import time

from live_harness import LiveRoom
from panel_tools import Desk, check

COUNT = """window.__sent = []; const f = window.fetch; window.fetch = (u, o) => {
    if (o?.method && o.method !== 'GET') window.__sent.push(o.method + ' ' + String(u).split('?')[0]); return f(u, o); };
    const s = WebSocket.prototype.send; WebSocket.prototype.send = function (d) {
    try { const m = JSON.parse(d); if (!['ping', 'typing', 'read', 'presence', 'focus', 'seen'].includes(m.type)) window.__sent.push('ws ' + m.type); } catch { }
    return s.call(this, d); }; 1"""


def hold(room, key="Enter", text="\r", times=5, gap=.3):
    for n in range(times):
        room.call("Input.dispatchKeyEvent", type="keyDown", key=key, code=key if len(key) > 1 else "Key" + key.upper(),
                  windowsVirtualKeyCode=13 if key == "Enter" else ord(key.upper()), text=text, autoRepeat=n > 0)
        time.sleep(gap)  # the answer is back before the key repeats
    room.call("Input.dispatchKeyEvent", type="keyUp", key=key, code=key if len(key) > 1 else "Key" + key.upper(),
              windowsVirtualKeyCode=13 if key == "Enter" else ord(key.upper()))
    time.sleep(.5)


with LiveRoom() as room:
    d = Desk(room)
    d.open()
    d.js(COUNT)
    sent = lambda: d.js("window.__sent.splice(0)")

    # 1. A refusal moves the keyboard into the field (Add a local model without a name): the form is sent once.
    d.js("document.querySelector('#overview-toggle').click(); document.querySelector('#ov-add').click()")
    d.wait("!!document.querySelector('#agent-add')?.checkVisibility()", "add form")
    d.js("[...document.querySelectorAll('#agent-add button')].find(b => b.textContent === 'LM Studio').click(); [...document.querySelectorAll('#agent-add button')].find(b => b.textContent === 'Add').focus()")
    sent()
    hold(room)
    check("the keyboard went to the field to fix", d.js("document.activeElement.name") == "name")
    got = sent()
    check("add a model: one press, one request", got.count("POST /api/local-models") == 1, got)

    # 2. Other keys still repeat: a held letter types several.
    d.js("document.activeElement.value = ''; 1")
    hold(room, "a", "a", times=4, gap=.05)
    check("a held letter still types", d.js("document.activeElement.value") == "aaaa", d.js("document.activeElement.value"))
    d.js("document.querySelectorAll('dialog[open]').forEach(x => x.close()); document.getElementById('input').focus(); 1")

    # 3. The chat box: Enter sends once, nothing more is typed.
    d.js("(i => { i.focus(); i.value = 'held once'; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.getElementById('input'))")
    sent()
    hold(room)
    got = sent()
    check("chat: sent once", got.count("ws message") == 1, got)
    check("chat: the box is empty, no new lines", d.js("document.getElementById('input').value") == "")
    d.wait("[...document.querySelectorAll('#messages .message')].filter(m => m.textContent.includes('held once')).length === 1", "one message on the page")

    # 4. A one-line field with its own Enter handler (a new channel's name): created once.
    d.js("showChannelCreateDialog()")
    d.wait("!!document.querySelector('.channel-inline-create input')", "the name field")
    d.js("(i => { i.focus(); i.value = 'heldname'; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('.channel-inline-create input'))")
    sent()
    hold(room)
    got = sent()
    check("new channel: asked once", len([g for g in got if 'channel' in g]) <= 1 and len(got) <= 1, got)
    d.wait("channelList.filter(c => c === 'heldname').length === 1", "one channel")

    # 5. A one-line field that stays after a refusal (rename to a name that is taken): asked once.
    from workspaces_panel import workspaces
    for name in ("alpha", "beta"):
        (room.tmp / name).mkdir()
        d.api("workspaces?channel=general", "POST", {"name": name, "folder": workspaces.pick(room.tmp / "data", room.tmp / name)["pick"]})
    d.js("switchChannel('general')")
    d.wait("activeChannel === 'general' && !historyLoading", "back in general")
    d.js("document.querySelector('#changes-toggle').click()")
    d.wait("[...document.querySelectorAll('#workspace-list .workspace h3')].filter(h => ['alpha', 'beta'].includes(h.textContent)).length === 2", "both cards")
    d.js("""(c => { c.querySelector('.workspace-more')?.setAttribute('open', ''); [...c.querySelectorAll('button')].find(b => b.textContent === 'Rename…').click(); })
        ([...document.querySelectorAll('#workspace-list .workspace')].find(e => e.querySelector('h3')?.textContent === 'beta'))""")
    d.wait("document.activeElement?.getAttribute('aria-label') === 'New name for beta'", "the rename field")
    d.js("(i => { i.value = 'alpha'; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.activeElement)")
    sent()
    hold(room)
    got = sent()
    check("rename refused: asked once", len([g for g in got if g.startswith('PATCH')]) == 1, got)
print("enter held form ok")
