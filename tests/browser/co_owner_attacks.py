"""Attacks on the page of a co-owner (ben holds Full system access to maya's computer): cards with hostile words, rapid clicks,
an access that ends under an open form, many lost connections, and the memory of both pages over many cards.

Two real installations. Run: python co_owner_attacks.py [--cards N] [--reconnects N] [--old-member FOLDER | --old-host FOLDER]
With --old-...: that side runs from a folder with an older WingsDesk. Nobody gets the new buttons, and nothing breaks.
"""
import json
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

import live_harness
from live_harness import LiveRoom
from system_rooms import begin, card, chat, click, give, ok, panel, says, workspace


def option(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


CARDS, RECONNECTS = int(option("--cards", 200)), int(option("--reconnects", 50))
OLD = {"maya": option("--old-host"), "ben": option("--old-member")}
OPEN = "[...document.querySelectorAll('.decision-choices[data-decision]')].filter(e => e.checkVisibility())"
DONE = "[...document.querySelectorAll('.decision-resolved')].filter(e => e.checkVisibility()).map(e => e.innerText)"
ERRORS = ("window.addEventListener('error', e => (window.__errors ||= []).push(e.message));"
          "window.addEventListener('unhandledrejection', e => (window.__errors ||= []).push(String(e.reason)))")


class Room(LiveRoom):
    def __init__(self, who):
        super().__init__()
        self.who = who

    def _start_server(self, port=None):
        now = live_harness.ROOT
        live_harness.ROOT = Path(OLD[self.who] or now)
        try:
            return super()._start_server(port)
        finally:
            live_harness.ROOT = now


def heap(page):
    """Used JS heap after a collection, documents, nodes and listeners, from the browser itself."""
    for _ in range(3):
        page.call("HeapProfiler.collectGarbage")
    count = page.call("Memory.getDOMCounters")
    return dict(heap_mb=round(page.call("Runtime.getHeapUsage")["usedSize"] / 1e6, 2), nodes=count["nodes"], listeners=count["jsEventListeners"])


with Room("maya") as maya, Room("ben") as ben:
    agents = begin(maya, {"ben": ben})
    name, token = agents[maya]
    workspace(maya, "shop")
    for page in (maya, ben):
        page.js(ERRORS)

    def ask(text, *choices, seen=True):
        body = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="chat_send", arguments=dict(
            sender=name, channel="launch", message=text, choices=list(choices))))
        with urlopen(Request(maya.mcp_url, json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": "Bearer " + token,
                                                                       "Accept": "application/json, text/event-stream"}), timeout=15) as answer:
            said = answer.read().decode()
        assert "Sent (id=" in said, said
        if seen:
            for page in (maya, ben):
                says(page, text, f"{'maya' if page is maya else 'ben'} reads: {text[:40]}", "document.querySelector('#messages')")

    def buttons(text):
        return f"({OPEN}).some(e => e.innerText.includes({json.dumps(text)}))"

    def of(text):
        return f"({OPEN}).find(e => e.innerText.includes({json.dumps(text)}))"

    def press(page, text):
        page.js(f"[...{of(text)}.querySelectorAll('.decision-choice')].find(b => b.textContent.slice(1) === {json.dumps(text)}).click()")

    panel(ben)
    says(ben, "maya/shop", "ben sees the copy")
    click(ben, "Ask for access", card("shop"))
    says(maya, "ben wants to use", "maya sees the request", "document.querySelector('#workspace-asks')")
    give(maya)
    chat(ben)
    chat(maya)
    ask("Which colour?", "Red", "Blue")

    if any(OLD.values()):
        maya.wait(buttons("Red"), "maya has the buttons")
        time.sleep(3)
        ok("an older side: ben reads the question as text, without buttons", not ben.js(buttons("Red")))
        press(maya, "Red")
        click(maya, "Send reply", of("Red"))
        maya.wait(f"({DONE}).some(t => t.includes('Red'))", "maya's own answer works", 400)
        ben.js("document.querySelector('#input').value = 'hello from ben'; document.querySelector('#input').dispatchEvent(new Event('input')); sendMessage()")
        says(maya, "hello from ben", "messages still go through", "document.querySelector('#messages')")
        for page in (maya, ben):
            ok("no error on the page", not page.js("window.__errors?.length"), page.js("window.__errors"))
        print("co_owner_attacks: all passed (older side)")
        raise SystemExit

    ben.wait(buttons("Red"), "ben has the buttons", 600)

    # --- Hostile words of a question and of its choices ---
    bad = ["<img src=x onerror=\"window.__hit=1\">", "\u202egnp.exe", "javascript:window.__hit=2", "</button><script>window.__hit=3</script>", "x" * 190]
    ask("Hostile <svg onload=window.__hit=4> words", *bad)
    ben.wait(buttons("onerror"), "its buttons", 400)
    time.sleep(.5)
    for page in (maya, ben):
        ok("nothing of it ran", page.js("window.__hit === undefined"))
        ok("and nothing of it became an element", not page.js(f"{of('onerror')}.querySelector('img, script, svg[onload]')"))
        ok("a long choice stays inside its card", page.js(f"(c => [...c.querySelectorAll('button')].every(b => b.getBoundingClientRect().right <= c.getBoundingClientRect().right + 1))({of('onerror')})"))
    press(ben, bad[0])
    click(ben, "Send reply", of("onerror"))
    maya.wait(f"({DONE}).some(t => t.includes('ben chose: <img'))", "the answer is shown as text", 400)
    ok("still nothing ran", maya.js("window.__hit === undefined") and ben.js("window.__hit === undefined"))

    # --- Rapid clicks ---
    sent = len([e for e in ben.events if e.get("method") == "Network.requestWillBeSent" and "/decide" in e["params"]["request"]["url"]])
    press(ben, "Blue")
    ben.js(f"(b => {{ for (let i = 0; i < 40; i++) b.click(); }})([...{of('Blue')}.querySelectorAll('button')].find(b => b.textContent === 'Send reply'))")
    maya.wait(f"({DONE}).some(t => t.includes('ben chose: Blue'))", "40 clicks", 400)
    ben.js("new Promise(r => setTimeout(r, 500))")
    sent = len([e for e in ben.events if e.get("method") == "Network.requestWillBeSent" and "/decide" in e["params"]["request"]["url"]]) - sent
    ok("40 clicks send one answer", sent == 1, sent)

    # --- The access ends under an open form ---
    ask("Form in the middle?", "Yes", "No")
    ben.wait(buttons("Yes"), "its buttons", 400)
    click(ben, "✎Other… type your own answer", of("Yes"))
    ben.js(f"(t => {{ t.value = 'half written'; t.dispatchEvent(new Event('input')); }})({of('Yes')}.querySelector('textarea'))")
    panel(maya)
    click(maya, "End access", "document.querySelector('#workspace-list')")
    ben.wait(f"!({buttons('Yes')})", "the form goes with the access", 600)
    number = ben.js("[...document.querySelectorAll('#messages [data-id]')].at(-1)?.dataset.id.match(/\\d+$/)?.[0] || ''")
    ok("the number of the question is known", number.isdecimal(), number)
    code = ben.js(f"""fetch('/api/shared/' + encodeURIComponent(Shared.keys()[0].replace(/^shared:/, '')) + '/messages/' + {json.dumps(number)} + '/decide',
        {{method: 'POST', headers: {{'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN}}, body: JSON.stringify({{choice: 'Yes'}})}}).then(r => r.status)""")
    ok("his page can't answer by hand either", code in (403, 404, 409), code)
    ok("and the question is still open at maya", maya.js(buttons("Yes")) or maya.js(f"{OPEN}.length > 0"))
    panel(ben)
    click(ben, "Ask for access", card("shop"))
    chat(maya)
    says(maya, "ben wants to use", "ben asks again", "document.querySelector('#workspace-asks')")
    give(maya)
    chat(ben)
    chat(maya)
    ben.wait(buttons("Yes"), "the buttons come back with a new access", 600)

    # --- Memory over many cards and lost connections ---
    figures = [(0, heap(ben), heap(maya))]
    print("heap", *figures[-1], flush=True)
    time.sleep(30)
    for n in range(CARDS):
        text = f"Card {n}?"
        time.sleep(.9)  # a member may send 60 answers in a minute (Host.decide)
        ask(text, f"Yes{n}.", f"No{n}.", seen=False)
        ben.wait(buttons(f"Yes{n}."), f"card {n}", 600)
        press(ben, f"Yes{n}.")
        click(ben, "Send reply", of(f"Yes{n}."))
        maya.wait(f"!({buttons(f'Yes{n}.')})", f"card {n} answered", 600)
        if RECONNECTS and n % max(1, CARDS // RECONNECTS) == 0:
            ben.js("ws.close()")
            ben.wait("ws && ws.readyState === 1", "connected again", 600)
        ben.events.clear()
        maya.events.clear()
        if n + 1 in (CARDS // 2, CARDS):
            figures.append((n + 1, heap(ben), heap(maya)))
            print("heap", *figures[-1], flush=True)
    half, end = figures[1], figures[2]
    growth = (end[1]["heap_mb"] - half[1]["heap_mb"]) / (CARDS / 2) * 1000
    print(f"heap of ben's page per 1,000 answered cards, second half: {growth:.1f} MB", flush=True)
    ok("the page does not grow without end", growth < 60, growth)
    for page in (maya, ben):
        ok("no error on the page", not page.js("window.__errors?.length"), page.js("window.__errors"))
print("co_owner_attacks: all passed")
