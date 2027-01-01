"""A question of maya's agent, answered by ben, who holds Full system access to maya's computer: the same buttons as maya has.
The first answer counts and both pages say whose it was; the buttons come and go with the access.

Two real installations. Run: python co_owner_cards.py [--shots FOLDER]
"""
import json
from urllib.request import Request, urlopen

from layout_matrix import AUDIT
from live_harness import LiveRoom
from system_rooms import begin, card, chat, click, give, ok, panel, says, shot, workspace

OPEN = "[...document.querySelectorAll('.decision-choices[data-decision]')].filter(e => e.checkVisibility())"
DONE = "[...document.querySelectorAll('.decision-resolved')].filter(e => e.checkVisibility()).map(e => e.innerText)"
ERRORS = "window.addEventListener('error', e => (window.__errors ||= []).push(e.message)); window.addEventListener('unhandledrejection', e => (window.__errors ||= []).push(String(e.reason)))"

with LiveRoom() as maya, LiveRoom() as ben:
    agents = begin(maya, {"ben": ben})
    name, token = agents[maya]
    workspace(maya, "shop")
    maya.js(ERRORS)
    ben.js(ERRORS)

    def ask(text, *choices):
        body = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="chat_send", arguments=dict(
            sender=name, channel="launch", message=text, choices=list(choices))))
        with urlopen(Request(maya.mcp_url, json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": "Bearer " + token,
                                                                       "Accept": "application/json, text/event-stream"}), timeout=15) as answer:
            said = answer.read().decode()
        assert "Sent (id=" in said, said
        for page in (maya, ben):
            says(page, text, f"{'maya' if page is maya else 'ben'} reads: {text}", "document.querySelector('#messages')")

    def choose(page, text):
        card = f"({OPEN}).find(e => e.innerText.includes({json.dumps(text)}))"
        full = page.js(f"[...({card}).querySelectorAll('.decision-choice')].find(b => b.textContent.slice(1) === {json.dumps(text)}).textContent")
        click(page, full, card)
        click(page, "Send reply", card)

    def buttons(text, page=ben):
        return f"({OPEN}).some(e => e.innerText.includes({json.dumps(text)}))"

    ask("Which colour?", "Red", "Blue")
    maya.wait(buttons("Red"), "maya has the buttons")
    ok("ben, a plain member, reads the question without buttons", not ben.js(buttons("Red")) and ben.js("document.body.innerText.includes('maya is asked: Red / Blue')"))

    panel(ben)
    says(ben, "maya/shop", "ben sees the copy")
    click(ben, "Ask for access", card("shop"))
    says(maya, "ben wants to use", "maya sees the request", "document.querySelector('#workspace-asks')")
    give(maya)
    chat(ben)
    chat(maya)
    ben.wait(buttons("Red"), "the open question gets its buttons when the access begins", 600)
    print("ok: buttons come with the access", flush=True)
    ben.js(AUDIT)
    for size in ((1280, 800), (800, 600), (480, 800)):
        ben.resize(*size)
        for theme in ("default", "light"):
            ben.js(f"document.documentElement.dataset.theme = {json.dumps(theme)}; new Promise(r => setTimeout(r, 300))")
            found = ben.js("window.__audit('#messages')")
            ok(f"readable {size} {theme}", not found, found)
            shot(ben, f"co-card-{size[0]}-{theme}")
    ben.resize(1280, 800)

    choose(ben, "Blue")
    ben.wait(f"({DONE}).includes('You chose: Blue')", "ben's page says it", 400)
    maya.wait(f"({DONE}).includes('ben chose: Blue')", "maya's page says who it was, without a reload", 400)
    print("ok: both say who answered", flush=True)
    queue = maya.tmp / "data" / f"{name}_queue.jsonl"
    for _ in range(100):
        if queue.exists() and "system_grant" in queue.read_text():
            break
        maya.js("new Promise(r => setTimeout(r, 100))")
    entry = json.loads(queue.read_text().splitlines()[-1])
    ok("maya's agent is woken as by an order of ben", entry.get("system_grant") and entry["channel"] == "launch", entry)

    ask("Which size?", "Small", "Large")
    ben.wait(buttons("Small"), "a new question comes with its buttons", 400)
    choose(maya, "Large")
    ben.wait(f"({DONE}).includes('maya chose: Large')", "ben sees maya's answer, and his buttons go", 400)
    ok("no open question is left at ben", not ben.js(f"{OPEN}.length"))

    ask("Anything else?", "No", "Yes")
    ben.wait(buttons("Yes"), "buttons", 400)
    click(ben, "✎Other… type your own answer", f"({OPEN}).at(-1)")
    ben.js(f"(t => {{ t.value = 'Only <b>this</b>'; t.dispatchEvent(new Event('input')); }})(({OPEN}).at(-1).querySelector('textarea'))")
    ask("And meanwhile?", "One", "Two")
    ok("a typed draft stays when another question comes", ben.js("[...document.querySelectorAll('.decision-choices textarea')].some(t => t.value === 'Only <b>this</b>')"))
    click(ben, "Send reply", f"({OPEN}).find(e => e.querySelector('textarea').value)")
    maya.wait(f"({DONE}).includes('ben answered: Only <b>this</b>')", "a typed answer, as text", 400)

    ben.reload()
    ben.wait("typeof Shared !== 'undefined' && Shared.keys().length", "channels", 400)
    ben.js("switchChannel(Shared.keys()[0])")
    ben.wait(buttons("One"), "after a reload the open one has its buttons", 600)
    ben.wait(f"({DONE}).includes('You chose: Blue') && ({DONE}).includes('maya chose: Large')", "and the answered ones say who", 400)
    ben.js(ERRORS)

    panel(maya)
    click(maya, "End access", "document.querySelector('#workspace-list')")
    ben.wait(f"!({buttons('One')})", "the buttons go with the access", 600)
    chat(maya)
    choose(maya, "Two")
    maya.wait(f"({DONE}).includes('You chose: Two')", "maya answers alone again", 400)
    for page in (maya, ben):
        ok("no error on the page", not page.js("window.__errors?.length"), page.js("window.__errors"))
print("co_owner_cards: all passed")
