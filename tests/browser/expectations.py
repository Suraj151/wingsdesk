"""The line under an answer: what the person expected and what came of it. Taken down and reported by real agents with
chat_expect, opened, rejected, set to all channels, removed; channel switches, a page load, narrow window, dark and light, memory."""
import base64
import json
import os
from pathlib import Path

from layout_matrix import AUDIT, theme
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

ASK = "Please make a skill form. Type a channel name to pick it. Folding must not change the page"
LINE = "document.querySelector('.expect-line')"


def shot(room, name):
    if os.environ.get("WD_SHOTS"):
        Path(os.environ["WD_SHOTS"], name + ".png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot")["data"]))


def heap(room):
    room.call("HeapProfiler.collectGarbage")
    room.call("HeapProfiler.collectGarbage")
    m = {x["name"]: x["value"] for x in room.call("Performance.getMetrics")["metrics"]}
    return m["JSHeapUsedSize"] / 1e6, int(m["Nodes"])


with LiveRoom(1280, 800) as room:
    room.call("Page.addScriptToEvaluateOnNewDocument", source=AUDIT)
    room.call("Performance.enable")
    d = Desk(room)
    d.open()
    js, wait = d.js, d.wait
    claude, codex = Agent(room, "claude"), Agent(room, "codex")
    wait("!!agentConfig.claude && !!agentConfig.codex", "agents online")
    js("ws.send(JSON.stringify({type: 'channel_create', name: 'work'}))")
    wait("channelList.includes('work')", "work channel")
    d.go("general")

    def say(text):
        js(f"ws.send(JSON.stringify({{type: 'message', text: {json.dumps(text)}, sender: username, channel: activeChannel}}))")
        find = f"[...document.querySelectorAll('.message')].filter(m => m.dataset.rawText === {json.dumps(text)}).at(-1)?.dataset.id"
        wait(f"!!({find})", "sent")
        return int(js(find))

    def owner(line=LINE):
        return js(f"{line}?.closest('.message').querySelector('.msg-sender')?.textContent")

    text = f"{LINE}?.querySelector('.expect-text').textContent"

    # 1. Taken down: the line stands under the request, then under the answer
    ask = say("@claude " + ASK)
    check("no line before anything is taken down", not js(f"!!{LINE}"))
    out = claude.tool("chat_expect", action="add", message_id=ask, points=[
        {"words": "make a skill form", "when": "the skill form"},
        {"words": "Type a channel name to pick it", "when": "choosing channels in any form", "scope": "everywhere"},
        {"words": "Folding must not change the page", "when": "folding the left panel", "kind": "keep", "scope": "channel"}])
    check("taken down", "Taken down" in out, out)
    wait(f"{text} === '3 points noted'", "line under the request")
    check("under the request", js(f"{LINE}.closest('.message').dataset.id") == str(ask))
    sent = claude.tool("chat_send", message="I'm on it", reply_to=ask, channel="general", choices=[])
    check("the agent is reminded", "Open points" in sent, sent)
    wait(f"{LINE}.closest('.message').dataset.answers === '{ask}'", "line moves under the answer")
    check("only one line", js("document.querySelectorAll('.expect-line').length") == 1)
    ids = [int(x) for x in js(f"fetch('/api/expectations?channel=general&request={ask}', {{headers: {{'X-Session-Token': SESSION_TOKEN}}}}).then(r => r.json()).then(r => r.points.map(p => p.id))")]
    claude.tool("chat_expect", action="report", message_id=ask, id=ids[0], state="delivered", proof="made one with the mouse")
    claude.tool("chat_expect", action="report", message_id=ask, id=ids[1], state="delivered", proof="typed wor, picked #work" + ("" if os.environ.get("WD_SHOTS") else " <img src=x onerror=alert(1)>"))
    claude.tool("chat_expect", action="report", message_id=ask, id=ids[2], state="not_tested")
    codex.tool("chat_expect", action="check", message_id=ask, id=ids[0], ok=True, proof="made one too")
    claude.tool("chat_send", message="The skill form is ready.", reply_to=ask, channel="general", choices=[])
    wait(f"{text} === '2 of 3 points delivered · 1 not tested · 1 checked by a second agent'", "result in words")
    check("under the newest answer", js(f"{LINE}.closest('.message').dataset.rawText") == "The skill form is ready.")
    # another answer without a reference must not take the line
    codex.tool("chat_send", message="Something else", channel="general", choices=[])
    wait("[...document.querySelectorAll('.message')].at(-1).dataset.rawText === 'Something else'", "other message")
    check("stays with its answer", js(f"{LINE}.closest('.message').dataset.rawText") == "The skill form is ready.")
    shot(room, "expectations-line")

    # 2. Open it with the keyboard: own words, result, proof
    js(f"{LINE}.querySelector('.expect-toggle').focus()")
    d.key("Enter")
    wait("document.querySelectorAll('.expect-point').length === 3", "points open")
    whole = d.text(".expect-points")
    for part in ("Type a channel name to pick it", "typed wor", "Not tested", "checked by codex", "Must stay when", "claude thinks this holds in all private channels"):
        check(f"shows: {part}", part in whole, whole)
    check("proof is text only", not js("!!document.querySelector('.expect-points img')") and not js("window.__alerts?.length"))
    shot(room, "expectations-open")

    # 3. Not what I meant, with a note the next agent reads
    second = f".expect-point[data-point='{ids[1]}']"
    d.click(f"{second} [data-expect=reject]")
    check("note has the keyboard", js("document.activeElement.closest('.expect-reject') !== null"))
    d.key("Escape")
    check("Escape goes back", js(f"document.activeElement.dataset.expect") == "reject")
    d.click(f"{second} [data-expect=reject]")
    d.type("only names, no list of all channels")
    codex.tool("chat_expect", action="report", message_id=ask, id=ids[2], state="delivered", proof="folded it 16 times")  # a change from elsewhere while writing
    wait(f"{text}.includes('3 points delivered')", "other change arrives")
    check("the note is kept", js("document.activeElement.value") == "only names, no list of all channels", js("document.activeElement.value"))
    d.key("Enter")
    wait(f"{text}.includes('1 not delivered')", "rejected")
    wait(f"document.querySelector(\"{second}\")?.textContent.includes('You: only names')", "note shown")
    listed = codex.tool("chat_expect", action="list", message_id=ask, channel="general")
    check("the next agent reads the note", "only names, no list" in listed, listed)

    # 4. Only the person makes it hold everywhere
    work = codex.tool("chat_expect", action="list", channel="work")
    check("not in the other channel", "Type a channel name" not in work, work)
    js(f"(s => {{ s.value = 'everywhere'; s.dispatchEvent(new Event('change', {{bubbles: true}})); }})(document.querySelector(\"{second} [data-expect=scope]\"))")
    d.until(lambda: "Type a channel name" in codex.tool("chat_expect", action="list", channel="work"), "holds in the other channel")

    # 5. Channel switch and page load
    d.go("work")
    check("no line of another channel to see", not js("[...document.querySelectorAll('.expect-line')].some(l => l.offsetParent)"))
    d.go("general")
    wait(f"{text}.includes('not delivered')", "back again")
    d.open()
    wait(f"{text}.includes('not delivered')", "after a page load")
    check("one line after a page load", js("document.querySelectorAll('.expect-line').length") == 1)

    # 6. Decisions, from the Rules page; remove one in two steps
    js("Expect.decisions()")
    wait("document.querySelectorAll('#expect-decisions[open] .expect-point').length === 2", "decisions of the channel")
    shot(room, "expectations-decisions")
    box = js("(r => [r.left, innerWidth - r.right])(document.querySelector('#expect-decisions').getBoundingClientRect()).concat(document.querySelector('#app-main').getBoundingClientRect().left)")
    check("a page in the middle, no popup", abs(box[0] - box[2]) < 2 and box[1] < 2 and not js("document.querySelector('#expect-decisions').matches(':modal')"), box)
    third = f"#expect-decisions .expect-point[data-point='{ids[2]}'] [data-expect=delete]"
    d.click(third)
    check("asks once", d.text(third) == "Remove it?")
    d.click(third)
    wait("document.querySelectorAll('#expect-decisions .expect-point').length === 1", "removed")
    count = "document.querySelector('#expect-decisions .expect-room')?.textContent"
    check("the count", js(count) == "1 of 500", js(count))
    for near, words in ((449, "449 of 500"), (450, "450 of 500. Only 50 more fit: remove what no longer counts."), (499, "499 of 500. Only 1 more fits: remove what no longer counts."),
                        (500, "500 of 500. No more fit: remove what no longer counts."), (520, "520 of 500. No more fit: remove what no longer counts.")):
        js(f"window.fetch = (f => (u, o) => String(u).startsWith('/api/expectations?channel=') ? f(u, o).then(async r => new Response(JSON.stringify({{...await r.json(), count: {near}, most: 500}}))) : f(u, o))(window.realFetch ||= window.fetch); 1")
        js("Expect.decisions(); 1")
        wait(f"{count} === {json.dumps(words)}", words)
    for width in (375, 1280):
        room.call("Emulation.setDeviceMetricsOverride", width=width, height=800, deviceScaleFactor=1, mobile=False)
        check(f"the warning fits at {width}", js("(r => r.left >= 0 && r.right <= innerWidth)(document.querySelector('.expect-room').getBoundingClientRect())"))
        shot(room, f"expectations-nearly-full-{width}")
    js("window.fetch = window.realFetch; 1")
    d.key("Escape")
    wait("!document.querySelector('#expect-decisions').open", "closed")

    # 7. Narrow and light: nothing cut off
    for width, look in ((375, "dark"), (375, "light"), (1280, "light")):
        room.call("Emulation.setDeviceMetricsOverride", width=width, height=800, deviceScaleFactor=1, mobile=False)
        theme(room, look)
        d.open()
        wait(f"!!{LINE}", "line")
        if js(f"{LINE}.querySelector('.expect-points').hidden"):
            js(f"{LINE}.querySelector('.expect-toggle').click()")
        wait("document.querySelectorAll('.expect-points:not([hidden]) .expect-point').length === 2", "open")
        wide = js("[...document.querySelectorAll('.expect-line, .expect-line *')].filter(e => e.offsetParent && e.getBoundingClientRect().right > innerWidth + 1).length")
        check(f"fits at {width} {look}", wide == 0, wide)
        shot(room, f"expectations-{width}-{look}")
    room.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)

    # 8. Delete the request: nothing that quotes it stays
    js(f"ws.send(JSON.stringify({{type: 'delete', ids: [{ask}]}}))")
    wait(f"!{LINE}", "line gone with the message")
    check("not given to agents any more", "Type a channel name" not in codex.tool("chat_expect", action="list", channel="work"))

    # 9. Memory: open, close and switch 60 times
    again = say("@claude make the button blue now")
    claude.tool("chat_expect", action="add", message_id=again, points=[{"words": "make the button blue", "when": "buttons"}])
    wait(f"{text} === '1 point noted'", "line")
    turn = f"for (let i = 0; i < 60; i++) {{ {LINE}?.querySelector('.expect-toggle').click(); switchChannel(i % 2 ? 'general' : 'work'); await new Promise(r => setTimeout(r, 25)); }}"
    js(f"(async () => {{ {turn} }})()")
    before = heap(room)
    js(f"(async () => {{ {turn} }})()")
    after = heap(room)
    print("heap", before, "->", after)
    check("no memory growth", after[0] - before[0] < 1 and after[1] - before[1] < 400, (before, after))
    errors = js("window.__errors || []")
    check("no page errors", not errors, errors)
print("ALL OK")
