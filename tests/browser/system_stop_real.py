"""End access while maya's agent works on ben's order and on a request of maya's in one turn, with the real server: the warning,
"Stop it anyway", and what becomes of it. The agent's own program is played here: it reports what a wrapper reports.

Run: python system_stop_real.py
"""
import json
import sys
import time
from pathlib import Path

from live_harness import LiveRoom
from system_rooms import begin, card, chat, click, give, ok, panel, says, workspace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wingsdesk.agents.wrapper import _report_stopped

ASKS, STOP = "document.querySelector('#workspace-asks')", "Stop it anyway"

with LiveRoom() as maya, LiveRoom() as ben:
    agent, key = begin(maya, {"ben": ben})[maya][:2]
    workspace(maya, "shop")
    SHOP = card("shop")
    queue = maya.tmp / "data" / f"{agent}_queue.jsonl"

    def orders():
        return [o for o in map(json.loads, queue.read_text().splitlines()) if o.get("system_grant")] if queue.exists() else []

    def say(page, words):
        chat(page)
        page.js("closePages()")
        page.js(f"(i => {{ i.value = {json.dumps(words)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})(document.querySelector('#input')); document.querySelector('#send').click()")

    def turn(words):
        """ben has the access and orders something, maya asks the same agent, then maya ends the access. -> the order"""
        panel(ben)
        ben.wait(f"/Ask for (full system )?access/.test(({SHOP})?.innerText)", "ben's card", 400)
        first = ben.js(f"!!({SHOP}) && ({SHOP}).innerText.includes('Ask for access')")
        click(ben, "Ask for access" if first else "Ask for full system access", SHOP)
        maya.js("closePages()")
        says(maya, "ben ", "the request", ASKS)
        give(maya)
        says(ben, "Full system access", "held", SHOP)
        before = len(orders())
        say(ben, f"@maya/{agent} {words}")
        for _ in range(200):
            if len(orders()) > before:
                break
            time.sleep(.1)
        ok("the order waits for maya's agent", len(orders()) > before)
        say(maya, f"@{agent} and look at the cart, please")
        panel(maya)
        click(maya, "End access", SHOP)
        maya.wait(f"!({SHOP}).innerText.includes('Full system access')", "ended", 400)
        return orders()[-1]

    def report(order, result):
        """With the wrapper's own function. -> whether maya wants it stopped"""
        return _report_stopped(int(maya.base.rsplit(":", 1)[1]), key, order["channel"], order, result)

    order = turn("list the open orders")
    print({k: v for k, v in order.items() if "system" in k or k == "channel"})
    ok("no stop is asked for yet", not report(order, "mixed"))
    says(maya, "together with a request of yours", "the warning", SHOP)
    ok("still nobody wants it stopped", not report(order, "mixed"))
    click(maya, STOP, SHOP)
    says(maya, f"Stopping @{agent}…", "the button was pressed", SHOP)
    ok("the agent's program is told to stop", report(order, "mixed"))
    report(order, "stopped")
    says(maya, f"@{agent} stopped working on ben’s message.", "it stopped", SHOP)
    ok("no button any more", STOP not in maya.js(f"({SHOP}).innerText"))

    order = turn("and the closed ones")
    report(order, "mixed")
    says(maya, STOP, "the second time", SHOP)
    report(order, "done")
    maya.wait(f"!({SHOP}).innerText.includes({json.dumps(STOP)})", "it ended by itself: the warning goes", 300)
    print("Stop it anyway, real server: passed")
