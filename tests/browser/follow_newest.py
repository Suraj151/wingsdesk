"""The chat stays at its newest message until a person scrolls up, however fast messages come and cards change."""
import json
import random
import time

from job_review import verify_job
from live_harness import LiveRoom
from panel_tools import Agent, Desk

GAP = """(() => { const t = document.querySelector('#timeline');
    return [Math.round(t.scrollHeight - t.scrollTop - t.clientHeight), window.autoScroll]; })()"""


def main():
    rng = random.Random(5)
    with LiveRoom() as room:
        desk = Desk(room)
        desk.open()
        reviewer = Agent(room, "codex")
        agent = Agent(room, "claude")
        room.resize(1280, 800)

        def ask(path, method, body):
            return desk.js(f"fetch('{path}', {{method: '{method}', headers: {{'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN}},"
                           f" body: JSON.stringify({json.dumps(body)})}}).then(r => r.json())")

        def say(text):
            desk.js(f"ws.send(JSON.stringify({{type: 'message', text: {json.dumps(text)}, sender: username, channel: 'general'}})); 1")

        def card(words):
            """The buttons of this card only: the one before may still be open for a moment."""
            find = f"[...document.querySelectorAll('#messages > .message')].findLast(e => e.textContent.includes('{words}'))?.dataset.id"
            desk.wait(find, f"the card {words}")
            return f"#messages > .message[data-id='{desk.js(find)}'] button"

        def at_end(what):
            """At the end once the page has settled. A slow computer may still be drawing or scrolling after 1.6 s:
            wait for the end, then for two still frames; a page that stops short stays wrong and fails all the same."""
            time.sleep(1.6)
            begun, before, still = time.monotonic(), None, time.monotonic()
            while time.monotonic() - begun < 10:
                gap, follows = desk.js(GAP)
                if gap <= 8 and follows:
                    return
                now = desk.js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(JSON.stringify(" + GAP.strip() + ")))))")
                if now != before or desk.js("document.getAnimations().some(a => a.playState === 'running' && a.effect?.getTiming().iterations !== Infinity)"):
                    before, still = now, time.monotonic()
                elif time.monotonic() - still > 2:
                    break  # still for 2 s and not at the end: nothing more is coming
                time.sleep(.1)
            gap, follows = desk.js(GAP)
            assert gap <= 8 and follows, f"{what}: {gap} px from the end, follows: {follows}"

        for n in range(15):  # a busy computer, a new card, a message, and an older card that gets shorter
            room.call("Emulation.setCPUThrottlingRate", rate=rng.choice([1, 4, 10]))
            job = ask("/api/jobs", "POST", {"title": f"Card {n}", "channel": "general", "created_by": "user"})["id"]
            time.sleep(rng.random() * .4)
            agent.tool("chat_send", channel="general", message="short", choices=["Yes", "No"] if n % 2 else [])
            say("@claude hello\n\n- a\n- b")
            time.sleep(rng.random() * .3)
            ask(f"/api/jobs/{job}", "PATCH", {"status": "archived"})
            at_end(f"round {n}")
        # A person answers on a card: its box closes, the card gets shorter, and the next report comes at once.
        for n in range(12):
            room.call("Emulation.setCPUThrottlingRate", rate=rng.choice([1, 4]))
            job = ask("/api/jobs", "POST", {"title": f"Half {n}", "channel": "general", "created_by": "user"})["id"]
            agent.tool("chat_read", job_id=job)
            agent.tool("chat_send", job_id=job, message=f"[done] first {n}")
            desk.click((card(f"first {n}"), "Not finished…"))
            desk.wait("document.activeElement.matches('#messages textarea, #messages input')", "the box for what is missing")
            desk.js("document.execCommand('insertText', false, 'the second half'); 1")
            desk.key("Enter")
            time.sleep(rng.random() * .5)
            agent.tool("chat_read", job_id=job)
            verify_job(agent, reviewer, job, "the second half")
            answer = agent.tool("chat_send", job_id=job, message=f"[done] second {n}")
            desk.wait(f"document.querySelector('#messages').innerText.includes('second {n}')", f"the report {str(answer)[:300]}")
            at_end(f"answer {n}")
            desk.click((card(f"second {n}"), "Close job"))
        room.call("Emulation.setCPUThrottlingRate", rate=1)
        print("ok: stays at the newest message")

        x, y = desk.js("(() => { const r = document.querySelector('#timeline').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
        bar = desk.js("(() => { const t = document.querySelector('#timeline'), r = t.getBoundingClientRect(); return [r.right - (t.offsetWidth - t.clientWidth) / 2, r.bottom - 12]; })()")

        def mouse(kind, mx, my, **more):
            room.call("Input.dispatchMouseEvent", type=kind, x=mx, y=my, **more)

        def wheel():
            mouse("mouseWheel", x, y, deltaX=0, deltaY=-400)

        def drag():
            mouse("mousePressed", *bar, button="left", buttons=1, clickCount=1)
            for step in range(1, 9):
                mouse("mouseMoved", bar[0], bar[1] - step * 8, button="left", buttons=1)
                time.sleep(.05)
            mouse("mouseReleased", bar[0], bar[1] - 64, button="left", clickCount=1)

        def key():
            desk.js("document.activeElement.blur(); const t = document.querySelector('#timeline'); t.tabIndex = -1; t.focus({preventScroll: true}); 1")
            for _ in range(2):
                for kind in ("rawKeyDown", "keyUp"):
                    room.call("Input.dispatchKeyEvent", type=kind, key="PageUp", code="PageUp", windowsVirtualKeyCode=33)
                time.sleep(.4)
        def tab():
            desk.js("document.querySelector('#messages .message button').focus(); 1")
        for name, up in (("wheel", wheel), ("scrollbar", drag), ("Page Up", key), ("focus on an older button", tab)):
            desk.js("document.querySelector('#timeline').scrollTo({top: 1e9, behavior: 'instant'}); 1")
            at_end("before " + name)
            up()
            desk.wait("!window.autoScroll", f"{name}: following stops")
            before, now = None, -1
            while before != now:  # a long way up takes a moment
                before = now
                time.sleep(.4)
                now = desk.js("document.querySelector('#timeline').scrollTop")
            say("news while reading")
            time.sleep(1)
            assert abs(desk.js("document.querySelector('#timeline').scrollTop") - before) < 3, f"{name}: the place is kept"
            desk.wait("!document.querySelector('#scroll-anchor').classList.contains('hidden')", f"{name}: the arrow down shows")
            print("ok:", name, "stops it and keeps the place")
        desk.click("#scroll-anchor")
        at_end("the arrow down")

        # A jump to a message a little further up, started at the end and while something grows, arrives there.
        for n in range(6):
            say("\n\n".join(f"line {i}" for i in range(6)))
            at_end(f"before jump {n}")
            target = desk.js("[...document.querySelectorAll('#messages > .message[data-id]')].at(-4).dataset.id")
            if n % 2:
                say("one more")
                time.sleep(.25)
            desk.js(f"scrollToMessage({target}); 1")
            time.sleep(1.3)
            away = desk.js(f"(() => {{ const t = document.querySelector('#timeline').getBoundingClientRect(), r = messageRow({target}).getBoundingClientRect(); return Math.round((r.top + r.bottom - t.top - t.bottom) / 2) || 0; }})()")
            assert abs(away) < 60, f"jump {n}: the message is {away} px from the middle"
            desk.js("document.querySelector('#timeline').dispatchEvent(new WheelEvent('wheel', {deltaY: 1})); document.querySelector('#timeline').scrollTo({top: 1e9, behavior: 'instant'}); 1")
            desk.wait("window.autoScroll", "back at the end")
        print("ok: a jump to a message arrives")
    print("follow_newest: all passed")


if __name__ == "__main__":
    main()
