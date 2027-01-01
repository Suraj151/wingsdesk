"""The second tag in the line under a message: what it did to earlier decisions. Taken down and answered by real agents with
chat_expect; opened with mouse and keyboard, undone, kept for one request, confirmed; later than the answer, in a second window of the
same channel, after a page load and a restart; "Earlier decisions" on the Decisions page; wide, narrow, dark and light."""
import base64
import json
import os
from pathlib import Path

from layout_matrix import AUDIT, theme
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check


def shot(room, name):
    if os.environ.get("WD_SHOTS"):
        Path(os.environ["WD_SHOTS"], name + ".png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot")["data"]))


with LiveRoom(1280, 800) as room:
    room.call("Page.addScriptToEvaluateOnNewDocument", source=AUDIT)
    d = Desk(room)
    d.open()
    js, wait = d.js, d.wait
    claude, codex = Agent(room, "claude"), Agent(room, "codex")
    wait("!!agentConfig.claude && !!agentConfig.codex", "agents online")
    d.go("general")

    def say(text):
        js(f"ws.send(JSON.stringify({{type: 'message', text: {json.dumps(text)}, sender: username, channel: activeChannel}}))")
        find = f"[...document.querySelectorAll('.message')].filter(m => m.dataset.rawText === {json.dumps(text)}).at(-1)?.dataset.id"
        wait(f"!!({find})", "sent")
        return int(js(find))

    def take(message, words, agent=claude, when="the sum of a table", scope="channel", **more):
        out = agent.tool("chat_expect", action="add", channel="general", message_id=message, points=[dict(words=words, when=when, scope=scope, **more)])
        check("taken down", "Taken down" in out, out)
        return int(out.split("[")[1].split("]")[0]), out

    def settle(new, old, how, agent=claude):
        return agent.tool("chat_expect", action="settle", channel="general", id=new, older=[{"id": old, "is": how}])

    def line(message, more=""):
        return f"document.querySelector('.expect-line[data-request=\"{message}\"]{more}')"

    def tag(message):
        return f"(t => t && !t.hidden ? t.textContent : '')({line(message, ' .expect-changed')})"

    def points(message):
        return f"(t => t && !t.hidden ? t.textContent : '')({line(message, ' .expect-toggle')})"

    def button(message, name):
        return f".expect-line[data-request='{message}'] [data-expect={name}]"

    def held():
        return claude.tool("chat_expect", action="list", channel="general")

    # 1. The agent sees the earlier one and answers later than the message was answered: the tag comes into the same line
    m1 = say("put the sum under the table")
    old, out = take(m1, "put the sum under the table")
    m2 = say("put the sum above the table")
    new, out = take(m2, "put the sum above the table")
    check("the agent is shown the earlier one", f"[{old}] channel, do, the sum of a table" in out, out)
    claude.tool("chat_send", message="The sum is above the table now.", reply_to=m2, channel="general", choices=[])
    wait(f"{line(m2)}?.closest('.message').dataset.answers === '{m2}'", "the line is under the answer")
    check("no tag before the agent answers", js(tag(m2)) == "" and js(points(m2)) == "1 point noted", js(points(m2)))
    js("""new Promise(done => { const f = document.createElement('iframe'); f.id = 'second'; f.style.cssText = 'position:fixed;inset:0;width:1200px;height:700px;opacity:0;pointer-events:none';
        f.onload = () => done(true); f.src = location.href; document.body.append(f); })""")
    other = "document.querySelector('#second').contentWindow"
    wait(f"!!{other}.document.querySelector('.expect-line[data-request=\"{m2}\"]')", "the second window", 400)
    check("answered", "no longer counts" in settle(new, old, "replaces"))
    wait(f"{tag(m2)} === '1 earlier decision retired'", "the tag")
    dots = js(f"[...{line(m2)}.querySelectorAll('.expect-mark')].map(e => getComputedStyle(e).backgroundColor)")
    check("a quiet dot of its own", dots[0] != dots[1], dots)
    check("beside the first one", js(points(m2)) == "1 point noted")
    check("one line", js("document.querySelectorAll('.expect-line').length") == 1, js("[...document.querySelectorAll('.expect-line')].map(l => l.textContent)"))
    wait(f"{other}.document.querySelector('.expect-changed:not([hidden])')?.textContent === '1 earlier decision retired'", "in the second window")
    shot(room, "expectations-retired")

    # 2. Open with the keyboard; one list at a time
    js(f"{line(m2, ' .expect-changed')}.focus()")
    d.key("Enter")
    wait(f"{line(m2, ' .expect-point')}?.dataset.point === '{old}'", "the list")
    whole = d.text(f".expect-line[data-request='{m2}'] .expect-points")
    for part in ("“put the sum under the table”", "Retired: replaced by “put the sum above the table”", "Decided on", "Show message", "Undo", "Only for this request", "Show in Decisions"):
        check(f"shows: {part}", part in whole, whole)
    state = "[...document.querySelectorAll('.expect-toggle')].map(t => t.getAttribute('aria-expanded')).join()"
    check("says that it is open", js(state) == "false,true", js(state))
    js(f"{line(m2, ' .expect-toggle')}.click()")
    wait(f"{line(m2, ' .expect-point')}?.dataset.point === '{new}'", "the points instead")
    check("the other one is closed", js(state) == "true,false", js(state))
    js(f"{line(m2, ' .expect-changed')}.click()")
    wait(f"{line(m2, ' .expect-point')}?.dataset.point === '{old}'", "and back")
    shot(room, "expectations-retired-open")
    js("window.scrolled = 0; window.scrollToMessage = (f => (...a) => { window.scrolled = a[0]; return f(...a); })(window.scrollToMessage); 1")
    d.click(button(m2, "message"))
    wait(f"window.scrolled === {m1}", "goes to the message")

    # 3. A slow server and a double click: Undo runs once; the second window follows; no agent can do it again
    js("window.calls = 0; window.realFetch = window.fetch; window.fetch = async (u, o) => { if (/restore/.test(u)) { window.calls++; await new Promise(r => setTimeout(r, 600)); } return realFetch(u, o); }; 1")
    js(f"(b => {{ b.focus(); b.click(); b.click(); }})(document.querySelector(\"{button(m2, 'undo')}\"))")
    wait(f"{tag(m2)} === ''", "the tag goes")
    check("once", js("window.calls") == 1)
    js("window.fetch = window.realFetch; 1")
    check("the keyboard stays in the line", js(f"document.activeElement === {line(m2, ' .expect-toggle')}"), js("document.activeElement.outerHTML.slice(0, 200)"))
    check("the list is closed", js(f"{line(m2, ' .expect-points')}.hidden"))
    wait(f"!{other}.document.querySelector('.expect-changed:not([hidden])')", "gone in the second window")
    js("document.querySelector('#second').remove()")
    text = held()
    check("both count", f"[{old}]" in text and f"[{new}]" in text, text)
    for agent in (claude, codex):
        check("not again", "The person said" in settle(new, old, "replaces", agent))

    # 4. Only for this request
    m3 = say("no sum under the table please")
    third, _ = take(m3, "no sum under the table", replaces=old)
    wait(f"{tag(m3)} === '1 earlier decision retired'", "at once with the point")
    js(f"{line(m3, ' .expect-changed')}.click()")
    wait(f"!!document.querySelector(\"{button(m3, 'only')}\")", "open")
    d.click(button(m3, "only"))
    wait(f"{tag(m3)} === '1 exception'", "an exception now")
    wait(f"{line(m3, ' .expect-points')}.textContent.includes('Still counts: except for this request')", "said in words")
    check("the old one counts, the new one is not lasting", f"[{old}]" in held() and f"[{third}]" not in held(), held())
    d.click(button(m3, "undo"))
    wait(f"{tag(m3)} === ''", "the exception is undone")

    # 5. One that must stay: the person is asked, in the same place
    m4 = say("keep the install steps as they are")
    mine, _ = take(m4, "keep the install steps as they are", when="the install steps", kind="keep")
    m5 = say("make the install steps shorter")
    may, out = take(m5, "make the install steps shorter", when="the install steps", replaces=mine)
    check("the agent is told", "the person is asked" in out, out)
    wait(f"{tag(m5)} === '1 decision to confirm'", "to confirm")
    check("it still counts", f"[{mine}]" in held())
    js(f"{line(m5, ' .expect-changed')}.click()")
    wait(f"!!document.querySelector(\"{button(m5, 'replace')}\")", "Replace")
    check("the choices", js(f"[...document.querySelectorAll(\".expect-line[data-request='{m5}'] .expect-tools button\")].map(b => b.textContent).join()")
          == "Replace,Keep both,Only for this request,Show in Decisions")
    shot(room, "expectations-confirm")
    d.click(button(m5, "replace"))
    wait(f"{tag(m5)} === '1 earlier decision retired'", "replaced")
    check("retired by the person", f"[{mine}]" not in held())

    # 6. A request taken back in a message without points of its own
    m6 = say("build a new shelf today")
    shelf, _ = take(m6, "build a new shelf", when="the shelf", scope="task")
    m7 = say("no new shelf after all")
    check("taken back", "taken back" in codex.tool("chat_expect", action="withdraw", channel="general", id=shelf, message_id=m7))
    wait(f"{tag(m7)} === '1 earlier point retired'", "only the tag")
    check("no empty first tag", js(points(m7)) == "")
    check("the request has no line any more", not js(f"!!{line(m6)}"))

    # 7. Page load, channel switch, restart
    d.open()
    wait(f"{tag(m5)} === '1 earlier decision retired' && {tag(m7)} === '1 earlier point retired'", "after a page load")
    claude.on = codex.on = False
    room.restart_server(same_address=True)
    d.open()
    wait(f"{tag(m5)} === '1 earlier decision retired' && {tag(m7)} === '1 earlier point retired'", "after a restart")

    # 8. Decisions: the earlier ones, and Bring back
    js(f"{line(m5, ' .expect-changed')}.click()")
    wait(f"!!document.querySelector(\"{button(m5, 'show')}\")", "open again")
    d.click(button(m5, "show"))
    wait("document.querySelector('#expect-decisions[open] .expect-earlier')?.open", "opened at the earlier ones")
    check("at the right one", js("document.activeElement.dataset.point") == str(mine), js("document.activeElement.outerHTML.slice(0, 200)"))
    check("counted", d.text(".expect-earlier summary") == "Earlier decisions (1)", d.text(".expect-earlier summary"))
    shot(room, "expectations-earlier")
    for width in (1280, 360):
        room.call("Emulation.setDeviceMetricsOverride", width=width, height=800, deviceScaleFactor=1, mobile=False)
        wide = js("[...document.querySelectorAll('#expect-decisions, #expect-decisions *')].filter(e => e.offsetParent && e.getBoundingClientRect().right > innerWidth + 1).length")
        check(f"Decisions fits at {width}", wide == 0, wide)
    room.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)
    d.click("#expect-decisions [data-expect=back]")
    wait("!document.querySelector('.expect-earlier')", "nothing earlier left")
    check("it holds again", js(f"!!document.querySelector('#expect-decisions .expect-list .expect-point[data-point=\"{mine}\"]')"))
    d.key("Escape")
    wait(f"!document.querySelector('#expect-decisions').open && {tag(m5)} === ''", "the tag went too")

    # 9. Narrow and wide, dark and light: two tags and the open list, nothing cut off
    for width, look in ((360, "dark"), (360, "light"), (1280, "light"), (1280, "dark")):
        room.call("Emulation.setDeviceMetricsOverride", width=width, height=800, deviceScaleFactor=1, mobile=False)
        theme(room, look)
        d.open()
        wait(f"{tag(m7)} === '1 earlier point retired'", "the tag")
        js(f"(b => b.getAttribute('aria-expanded') === 'true' || b.click())({line(m7, ' .expect-changed')})")
        wait(f"!!document.querySelector(\"{button(m7, 'undo')}\")", "open")
        js(f"{line(m7, ' .expect-toggle')}.hidden = false; {line(m7, ' .expect-text')}.textContent = '12 of 14 points delivered · 1 not delivered · 1 not tested · 9 checked by a second agent'; 1")
        wide = js("[...document.querySelectorAll('.expect-line, .expect-line *')].filter(e => e.offsetParent && e.getBoundingClientRect().right > innerWidth + 1).length")
        check(f"fits at {width} {look}", wide == 0, wide)
        over = js(f"((a, b) => a.right > b.left && a.bottom > b.top && b.bottom > a.top)(...[...{line(m7)}.querySelectorAll('.expect-toggle')].map(t => t.getBoundingClientRect()))")
        check(f"the tags are not over each other at {width}", not over)
        shot(room, f"expectations-tag-{width}-{look}")
    check("no page errors", not js("window.__errors || []"), js("window.__errors || []"))
print("ALL OK")
