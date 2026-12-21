"""Two approval requests at once, and one that is answered somewhere else: nobody decides about the wrong one."""
import json
import time

from live_harness import LiveRoom
from page_tools import check, click, finish, soon

PANEL = """(async () => { const code = await (await fetch('/static/owner.js')).text();
  document.body.innerHTML = '<form hidden><label>x<input name="code"></label><button>Pair</button></form><div id="result" role="status"></div><main></main>';
  sessionStorage.setItem('owner', 'k'); window.pending = %s; window.decided = [];
  window.fetch = async (path, o) => { const answer = x => new Response(JSON.stringify(x), {headers: {'Content-Type': 'application/json'}});
    if (path === '/pending') return answer(window.pending);
    if (path === '/decide') { const b = JSON.parse(o.body); if (window.late) return new Response('{}', {status: 409}); window.decided.push([b.id, b.decision]); window.pending = window.pending.filter(r => r.id !== b.id); return answer({}); }
    return answer({desktop: true}); };
  new Function(code + '; init();')(); })()"""


def request(n, provider="claude", command="make test"):
    return dict(id=f"r{n}", provider=provider, tool="Bash", deadline=time.time() + 300,
                detail=json.dumps(dict(cwd=f"/work/shop-{n}", tool_name="Bash", tool_input=dict(command=f"{command} {n}"))))


def card(n):
    return f"main section[data-id=r{n}]"


with LiveRoom(900, 800) as room:
    room.open_page()
    room.js(PANEL % json.dumps([request(1), request(2, "codex")]))
    soon(room, "document.querySelectorAll('main section').length === 2", "two requests")
    for n, who in ((1, "Claude"), (2, "Codex")):
        text = room.js(f"document.querySelector('{card(n)}').innerText")
        check(f"{who}: who, what and where stand on the card", who in text and f"make test {n}" in text and f"/work/shop-{n}" in text, text)

    # a third one comes while a reason is written in the first
    click(room, f"{card(1)} details:last-of-type summary")
    click(room, f"{card(1)} textarea")
    room.call("Input.insertText", text="not now")
    room.js(f"window.first = document.querySelector('{card(1)}'); pending.unshift({json.dumps(request(3))})")
    soon(room, "document.querySelectorAll('main section').length === 3", "a third request")
    check("the cursor and the words stay", room.js("[document.activeElement.tagName, document.activeElement.value, first.isConnected]") == ["TEXTAREA", "not now", True])
    check("the new one goes below", room.js("[...document.querySelectorAll('main section')].map(s => s.dataset.id)") == ["r1", "r2", "r3"])

    # the first is answered in another window
    top = room.js(f"document.querySelector('{card(2)}').getBoundingClientRect().top")
    room.js("pending = pending.filter(r => r.id !== 'r1')")
    soon(room, f"document.querySelector('{card(1)}').classList.contains('over')", "answered somewhere else")
    check("it says so and can't be answered", room.js(f"""(() => {{ const c = document.querySelector('{card(1)}');
        return /No longer waiting/.test(c.innerText) && [...c.querySelectorAll('button')].every(b => b.disabled || b.textContent === 'Dismiss'); }})()"""))
    check("the next one did not slide under the mouse", room.js(f"document.querySelector('{card(2)}').getBoundingClientRect().top") >= top)
    check("nothing was decided", room.js("decided") == [])

    # a decision, and a second click in the same place right after it
    click(room, f"{card(1)} button:last-of-type")
    time.sleep(.9)
    place = room.js(f"(r => [r.x + r.width / 2, r.y + r.height / 2])([...document.querySelectorAll('{card(2)} button')].find(b => b.textContent === 'Run once').getBoundingClientRect())")
    for _ in range(3):
        for kind in ("mousePressed", "mouseReleased"):
            room.call("Input.dispatchMouseEvent", type=kind, x=place[0], y=place[1], button="left", clickCount=1)
        time.sleep(.12)
    time.sleep(.3)
    check("only the one that was meant is allowed", room.js("decided") == [["r2", "allow"]], room.js("decided"))

    # no connection: the request may still be waiting, so it can be tried again
    time.sleep(.8)
    room.js("window.real = window.fetch; window.fetch = (p, o) => p === '/decide' ? Promise.reject(new TypeError('no connection')) : real(p, o)")
    at = room.js(f"(r => [r.x + r.width / 2, r.y + r.height / 2])([...document.querySelectorAll('{card(3)} button')].find(b => b.textContent === 'Run once').getBoundingClientRect())")
    for kind in ("mousePressed", "mouseReleased"):
        room.call("Input.dispatchMouseEvent", type=kind, x=at[0], y=at[1], button="left", clickCount=1)
    trouble = f"/no connection/.test(document.querySelector('{card(3)} .trouble')?.textContent)"
    soon(room, trouble, "no connection is said")
    time.sleep(2)  # the list is asked for again meanwhile
    check("and it stays on the card", room.js(trouble))
    check("the card can still be used", room.js(f"(c => !c.classList.contains('over') && [...c.querySelectorAll('button')].every(b => !b.disabled))(document.querySelector('{card(3)}'))"))
    room.js("window.fetch = real")

    # the answer comes too late
    room.js("window.late = true")
    at = room.js(f"(r => [r.x + r.width / 2, r.y + r.height / 2])([...document.querySelectorAll('{card(3)} button')].find(b => b.textContent === 'Run once').getBoundingClientRect())")
    for kind in ("mousePressed", "mouseReleased"):
        room.call("Input.dispatchMouseEvent", type=kind, x=at[0], y=at[1], button="left", clickCount=1)
    soon(room, f"document.querySelector('{card(3)}').classList.contains('over')", "too late is said on the card")

    # Another window answers while our own decision is still in flight.
    room.js(f"pending.push({json.dumps(request(4))})")
    soon(room, f"!!document.querySelector('{card(4)}')", "fourth request")
    room.js("window.fetch = (p,o) => p === '/decide' ? new Promise((_,fail)=>window.failDecision=fail) : real(p,o)")
    room.js(f"document.querySelector('{card(4)} button').focus()")
    for label in ("Use terminal", "Run once"):
        for kind in ("keyDown", "keyUp"):
            room.call("Input.dispatchKeyEvent", type=kind, key="Tab", code="Tab", windowsVirtualKeyCode=9)
        check("Tab reaches " + label, room.js("document.activeElement.textContent") == label)
    check("Tab never decides", room.js("decided") == [["r2", "allow"]])
    for kind in ("keyDown", "keyUp"):
        room.call("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r" if kind == "keyDown" else "")
    soon(room, "!!window.failDecision", "keyboard submitted the focused decision")
    room.js("pending = []")
    soon(room, f"document.querySelector('{card(4)}').classList.contains('over')", "resolved during submission")
    room.js("failDecision(new TypeError('late connection failure'))")
    soon(room, f"!document.querySelector('{card(4)}').hasAttribute('aria-busy')", "submission finished")
    check("only Dismiss remains enabled", room.js(f"[...document.querySelectorAll('{card(4)} button:enabled')].map(b=>b.textContent)") == ["Dismiss"])
finish("approval_cards")
