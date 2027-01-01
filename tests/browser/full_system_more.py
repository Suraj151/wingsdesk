"""Full system access, the other ways: orders to the owner's agent, End in every place, time running out on open pages, and three people.

Three real installations. Run: python full_system_more.py [--shots FOLDER]
"""
import json
import time

from live_harness import WINDOW, LiveRoom
from system_rooms import DIALOG, LIST, SCREEN, api, begin, card, chat, click, give, ok, panel, pick, says, shot, workspace

ASKS, CHAT = "document.querySelector('#workspace-asks')", "document.querySelector('#messages')"

with LiveRoom() as maya, LiveRoom() as ben, LiveRoom() as carol:
    agent = begin(maya, {"ben": ben, "carol": carol})[maya][0]
    workspace(maya, "shop")
    workspace(ben, "barn", ben.js("activeChannel"))
    SHOP, BARN = card("shop"), card("barn")
    queue = maya.tmp / "data" / f"{agent}_queue.jsonl"

    def orders():
        """What waits for maya's agent under the access."""
        lines = [json.loads(line) for line in queue.read_text().splitlines()] if queue.exists() else []
        return [o for o in lines if o.get("system_grant")]

    def ask(first=False):
        panel(ben)
        click(ben, "Ask for access" if first else "Ask for full system access", SHOP)
        maya.js("closePages()")
        says(maya, "ben ", "ben's request is there", ASKS)

    def held(what):
        panel(ben)
        says(ben, "Full system access", what, SHOP)

    def over(what, level):
        ben.wait(f"!({WINDOW}?.innerText || '').includes('Full system access')", what, 1800)
        ben.js(f"{WINDOW}?.querySelector('.workspace-corner .review-x').click()")
        panel(ben)
        says(ben, level, what, SHOP)

    def shell():
        click(ben, "Open files", SHOP)
        click(ben, "Terminal", WINDOW)
        ben.wait(f"/[%$#>] *$/m.test({SCREEN}.trimEnd())", "a shell", 900)

    def order(words):
        ben.js(f"{WINDOW}?.querySelector('.workspace-corner .review-x').click()")
        chat(ben)
        ben.js("closePages()")
        ben.js(f"(i => {{ i.value = {json.dumps(words)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})(document.querySelector('#input')); document.querySelector('#send').click()")

    # Between two guests nobody can check who is who: the level is not offered, and the reason is said.
    panel(carol)
    click(carol, "Ask for access", BARN)
    try:
        says(ben, "carol ", "carol asks ben", ASKS)
    except AssertionError as error:
        raise AssertionError(f"{error}\ncarol's card: {carol.js(BARN + '?.innerText')!r}\ncarol's notices: {carol.js('[...document.querySelectorAll(`.toast`)].map(t => t.textContent)')}"
                             f"\nben is told: {api(ben, '/api/workspace-use?channel=' + ben.js('activeChannel'))}") from None
    click(ben, "Choose access…", ASKS)
    ben.wait(f"!!{DIALOG}", "the access window")
    says(ben, "Full system access: only available with the person who hosts this channel.", "between guests: why it is missing", DIALOG)
    ok("and it cannot be chosen", ben.js(f"{DIALOG}.querySelectorAll('.review-share-files input[type=radio]').length") == 4)
    shot(ben, "guests")
    pick(ben, "Read only")
    click(ben, "Allow", DIALOG)
    says(carol, "Permission given: Read only", "carol gets the other levels", BARN)
    ok("carol is not offered to ask for it", "Ask for full system access" not in carol.js(f"{BARN}.innerText"))

    # An order to maya's agent, seen by all three.
    ask(first=True)
    give(maya)
    held("ben has it")
    panel(maya)
    says(maya, "End access also stops agent work that ben ordered.", "the card says what End does")
    order(f"@maya/{agent} please list the open orders")
    for page, who in ((ben, "ben"), (maya, "maya"), (carol, "carol")):
        page.js("closePages()")
        says(page, "please list the open orders", f"{who} sees the order in the channel", CHAT)
    end = time.time() + 20
    while time.time() < end and not orders():
        time.sleep(.2)
    ok("maya's agent gets it as an order under the access", orders(), queue.read_text() if queue.exists() else "no queue")
    shot(maya, "order-owner")
    shot(ben, "order-holder")
    ben.js("document.querySelector('#members-btn').click()")
    says(ben, f"maya/{agent}", "Members shows the agent", "document.querySelector('#members-dialog')")
    ok("ben needs no permission for the agent", not ben.js("[...document.querySelectorAll('#members-dialog button')].some(b => b.textContent === 'Ask to use')"))
    ben.js("closePages()")
    carol.js("document.querySelector('#members-btn').click()")
    carol.wait("[...document.querySelectorAll('#members-dialog button')].some(b => b.textContent === 'Ask to use')", "carol still has to ask for the agent", 400)
    print("ok: carol still has to ask for the agent", flush=True)
    before = len(orders())

    # End on maya's card, while ben's terminal is open.
    panel(ben)
    shell()
    panel(maya)
    click(maya, "End access", SHOP)
    over("ended on maya's card", "Ask for access")
    maya.wait(f"!{LIST}.innerText.includes('Full system access')", "maya's card is free of it", 400)
    order(f"@maya/{agent} and now this one")
    maya.js("closePages()")
    says(maya, "and now this one", "the message still arrives", CHAT)
    time.sleep(2)
    ok("but is no order any more", len(orders()) <= before, orders())

    # End in maya's own window.
    ask(first=True)
    give(maya, 30)
    held("ben has it again")
    shell()
    panel(maya)
    click(maya, "Open files", SHOP)
    click(maya, "ben · Full system access · End access", WINDOW)
    over("ended in maya's window", "Ask for access")
    maya.wait(f"![...{WINDOW}.querySelectorAll('button')].some(b => b.textContent.includes('Full system access'))", "maya's window is free of it", 400)
    maya.js(f"{WINDOW}.querySelector('.workspace-corner .review-x').click()")

    # Time runs out while both pages are open and a shell runs. Nobody clicks or loads anything.
    ask(first=True)
    give(maya, 1)
    start = time.time()
    held("ben has it for one minute")
    shell()
    panel(maya)
    says(maya, "Full system access · until", "maya's card shows the time")
    over("its time ran out", "Ask for access")
    took = time.time() - start
    ok("after a minute, not before", 50 < took < 80, took)
    maya.wait(f"!{LIST}.innerText.includes('Full system access')", "maya's card followed by itself", 400)
    says(ben, "has ended", "ben is told", "document.body")
    shot(ben, "time-over")
    print("Full system access, the other ways: passed")
