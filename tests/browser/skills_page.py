"""Skills: the left panel section (under Jobs, above Sessions), All skills in the middle, one skill's view with Edit and Delete,
search, 300 skills page-wise, the folded rail icon, the # list and several #skills in one message, changes from elsewhere,
keyboard only, dark and light, 375 px, no memory growth.

Selectors other tests can use: #skills-page[data-view=list|view|edit|gone], .skill-card[data-skill], [data-action=view|edit|delete|accept|save|cancel|new].
"""
import base64
import json
import os
import time
from pathlib import Path

from layout_matrix import AUDIT, theme
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

COUNT = 300
CARDS = "document.querySelectorAll('#skills-page .skill-card').length"
VIEW = "document.querySelector('#skills-page[open]')?.dataset.view"
PAGE_OPEN = "!!document.querySelector('#skills-page[open]')"


def api(d, path, body=None, method=None):
    method = method or ("POST" if body is not None else "GET")
    return d.js(f"""fetch('/api/skills{path}', {{method: '{method}', headers: {{'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN}},
        {'' if body is None else 'body: JSON.stringify(' + json.dumps(body) + '),'} cache: 'no-store'}}).then(async r => ({{status: r.status, ...(await r.json())}}))""")


def skills_tool(agent, **args):
    """Agent.tool takes `name` for the tool itself; chat_skills has a `name` argument of its own."""
    import asyncio
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async def run():
        async with streamablehttp_client(agent.room.mcp_url, headers={"Authorization": "Bearer " + agent.token}) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return (await session.call_tool("chat_skills", {"sender": agent.name, **args})).content[0].text
    return asyncio.run(run())


def shot(room, name):
    """The pictures of docs/features/skills.md, when WD_SHOTS names a folder."""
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
    claude = Agent(room, "claude")
    wait("!!agentConfig.claude", "agent online")
    js("ws.send(JSON.stringify({type: 'channel_create', name: 'work'}))")
    wait("channelList.includes('work')", "work channel")
    d.go("general")

    # 1. Place: under Jobs, above Sessions; empty at first
    order = js("[...document.querySelectorAll('#channel-sidebar .side-fold')].map(b => b.getAttribute('aria-controls'))")
    check("Skills under Jobs and above Sessions", order.index("side-job") + 1 == order.index("side-skill") == order.index("session-dock-list") - 1, order)
    wait("!!document.querySelector('#side-skill .session-dock-none')", "empty note")
    check("All skills line", d.text("#side-skill .side-more") == "All skills")

    # 2. New skill from the + of the section, with checks in words
    d.click("#side-head-skill .channel-sidebar-header-add")
    wait(f"{VIEW} === 'edit'", "new skill form")
    check("name has the keyboard", js("document.activeElement.name") == "name")
    d.type("Arduino Basics")
    check("name cleaned while typing", js("document.activeElement.value") == "arduino-basics", js("document.activeElement.value"))
    d.click("#skills-page [data-action=save]")
    wait("document.querySelector('#skills-page .skill-problem')?.textContent.includes('one line')", "description asked for")
    d.fill("#skills-page input[name=description]", "Wiring rules for Arduino boards")
    d.fill("#skills-page textarea[name=body]", "# Wiring\n\n- Use **5 V** only\n- <img src=x onerror=alert(1)>\n\n```\ncode <b>x</b>\n```")
    check("all channels by default", js("document.querySelector('#skills-page .channel-picker input[type=checkbox]').checked"))
    d.click("#skills-page .channel-picker input[type=checkbox]")
    pick, tags = "#skills-page .channel-picker input[role=combobox]", "[...document.querySelectorAll('#skills-page .channel-tag')].map(t => t.firstChild.textContent)"
    check("the open channel is offered as the choice", js(tags) == ["#general"], js(tags))
    check("no tick for each channel", js("document.querySelectorAll('#skills-page .skill-channels input[type=checkbox]').length") == 1)
    d.click(pick)
    d.type("wor")
    d.click("#skills-page [data-action=save]")
    wait("document.querySelector('#skills-page .skill-problem')?.textContent.includes('“wor”')", "a typed name that was not chosen is asked about")
    d.fill(pick, "wor")
    d.key("Enter")
    check("chosen with Enter", js(tags) == ["#general", "#work"], js(tags))
    d.click("#skills-page .channel-tag button")
    check("removed with ×", js(tags) == ["#work"], js(tags))
    d.click("#skills-page [data-action=save]")
    wait(f"{VIEW} === 'view'", "saved: its view")
    check("view: heading", d.text("#skills-title") == "#arduino-basics", d.text("#skills-title"))
    check("view: Markdown rendered", js("!!document.querySelector('#skills-page .skill-body strong')"))
    check("view: no raw HTML from the text", not js("!!document.querySelector('#skills-page .skill-body img')") and not js("window.__alerts?.length"))
    check("view: channels and author", "#work" in d.text("#skills-page .skill-where") and "By" in d.text("#skills-page .skill-author"))
    check("view: back link", d.text("#skills-page .skills-back") == "← All skills")
    check("not listed in general", not js("Skills.mine().length"))
    d.go("work")
    wait("document.querySelectorAll('#side-skill .side-name').length === 1", "listed in work")
    check("count beside Skills", d.text("#side-skill-count").startswith("1"), d.text("#side-skill-count"))

    # 3. Duplicate refused; edit; two windows
    if js(PAGE_OPEN):
        d.click(".skills-back")
    else:
        d.click("#side-skill .side-more")
    wait(f"{VIEW} === 'list'", "All skills")
    d.click("#skills-page [data-action=new]")
    wait(f"{VIEW} === 'edit'", "new form")
    d.type("arduino-basics")
    d.fill("#skills-page input[name=description]", "x")
    d.fill("#skills-page textarea[name=body]", "y")
    d.click("#skills-page [data-action=save]")
    wait("document.querySelector('#skills-page .skill-problem')?.textContent.includes('already')", "duplicate refused in words")
    d.key("Escape")
    wait(f"{VIEW} === 'list'", "Escape leaves the form")
    first = api(d, "?channel=work")["skills"][0]
    d.click("#skills-page .skill-card[data-skill=arduino-basics] [data-action=edit]")
    wait(f"{VIEW} === 'edit'", "edit form")
    api(d, f"/{first['id']}", dict(name="arduino-basics", description="Changed elsewhere", body="other", all=False, channels=["work"]), "PUT")
    d.fill("#skills-page input[name=description]", "My words")
    d.click("#skills-page [data-action=save]")
    wait("document.querySelector('#skills-page .skill-problem')?.textContent.includes('changed elsewhere')", "second save says it changed")
    check("my words still in the box", js("document.querySelector('#skills-page input[name=description]').value") == "My words")
    d.click("#skills-page [data-action=cancel]")
    wait(f"{VIEW} === 'view' && document.querySelector('#skills-page .skill-description').textContent === 'Changed elsewhere'", "the other change shows")

    # 4. Changes from elsewhere while open; deleting the open one
    second = api(d, "", dict(name="station-layout", description="Where sensors go", body="Sensors **on top**.", all=True))
    wait("document.querySelectorAll('#side-skill .side-name').length === 2", "made elsewhere: left panel follows")
    d.click("#side-skill .side-name")
    wait(f"{VIEW} === 'view' && document.querySelector('#skills-title').textContent === '#arduino-basics'", "a row opens that skill")
    api(d, f"/{first['id']}", method="DELETE")
    wait(f"{VIEW} === 'gone'", "deleted elsewhere: a clear note")
    check("note says it", "deleted" in d.text("#skills-page .skill-gone"))
    first = api(d, "", dict(name="arduino-basics", description="Wiring rules", body="Use 5 V.", all=False, channels=["work"]))
    d.click(".skills-back")
    wait(f"{VIEW} === 'list' && {CARDS} === 2", "list again")
    shot(room, "skills")

    # 5. Several #skills in one message, picked and typed by hand; the agent reads them
    d.click("#skills-page .all-channels-back")
    wait(f"!{PAGE_OPEN}", "back to chat")
    d.click("#input")
    d.type("@claude #ardu")
    wait("[...document.querySelectorAll('#tag-menu .tag-item')].some(r => r.querySelector('.tag-kind').textContent === 'Skill')", "Skill label in the # list")
    d.key("Tab")
    wait("document.querySelector('#input').value.includes('#arduino-basics ')", "picked")
    d.type("#station-layout build the station")
    d.key("Escape")
    d.key("Enter")
    wait("[...document.querySelectorAll('#messages .message')].some(m => m.textContent.includes('build the station'))", "sent")
    msg = claude.tool("chat_read", channel="work")
    check("both skills reach the agent with uid", first["uid"] in msg and second["uid"] in msg and "chat_skills" in msg, msg[-600:])
    check("agent reads it", "Use 5 V." in skills_tool(claude, **{"action": "read", "name": "arduino-basics", "channel": "work"}))
    check("not in another channel", skills_tool(claude, **{"action": "read", "name": "arduino-basics", "channel": "general"}).startswith("Error"))
    wait("document.querySelectorAll('#messages .message:last-child .msg-tag').length >= 2", "tags drawn as buttons")
    d.click(("#messages .message:last-child .msg-tag", "Skillstation-layout"))
    wait(f"{VIEW} === 'view' && document.querySelector('#skills-title').textContent === '#station-layout'", "a #skill in a message opens it")
    shot(room, "skill-view")
    d.click("#skills-page .page-close") if d.sees("#skills-page .page-close") else js("closeReader()")
    wait(f"!{PAGE_OPEN}", "closed")

    # 6. An agent's proposal: a card, not usable until accepted
    said = skills_tool(claude, **{"action": "propose", "name": "weekly-report", "description": "Weekly report steps", "body": "1. Collect", "channel": "work"})
    check("proposal made", "Proposed" in said, said)
    wait("!!document.querySelector('.skill-proposal-card')", "proposal card in the chat")
    check("not in the left panel yet", "weekly-report" not in js("[...document.querySelectorAll('#side-skill .side-name')].map(e => e.textContent).join()"))
    d.click(".skill-proposal-card .proposal-accept")
    wait(f"{VIEW} === 'view' && !!document.querySelector('#skills-page [data-action=accept]')", "opened with Accept")
    d.click("#skills-page [data-action=accept]")
    wait("[...document.querySelectorAll('#side-skill .side-name')].some(e => e.textContent.includes('weekly-report'))", "accepted: listed")

    # 7. 300 skills page-wise, search over name, description and body
    js(f"""Promise.all(Array.from({{length: {COUNT}}}, (_, i) => fetch('/api/skills', {{method: 'POST', headers: {{'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN}},
        body: JSON.stringify({{name: 'bulk-' + String(i).padStart(3, '0'), description: 'Bulk skill ' + i, body: i === 7 ? 'needle in the body' : 'text', all: true}})}})))""")
    js("Skills.open()")
    wait(f"{CARDS} === 100", "page-wise: 100 first", 30)
    total = COUNT + 3
    check("count in the title", d.text("#skills-title .side-count") == str(total), d.text("#skills-title .side-count"))
    for _ in range(5):
        js("(l => l.scrollTop = l.scrollHeight)(document.querySelector('#skills-page .skill-cards'))")
        time.sleep(.2)
    wait(f"{CARDS} === {total}", "all after scrolling")
    d.fill("#skills-page input[type=search]", "NEEDLE")
    wait(f"{CARDS} === 1", "search finds the body text, any case")
    check("search count", d.text("#skills-title .side-count") == f"1 of {total}")
    d.fill("#skills-page input[type=search]", "bulk skill 29")
    wait(f"{CARDS} === 11", "search the description")
    d.fill("#skills-page input[type=search]", "nothing-like-this")
    wait("!!document.querySelector('#skills-page .channel-cards-none')", "no match note")

    # 8. Delete with its question; the keyboard goes on at the next card
    d.fill("#skills-page input[type=search]", "bulk-00")
    wait(f"{CARDS} === 10", "ten")
    d.click("#skills-page .skill-card[data-skill=bulk-003] [data-action=delete]")
    d.wait("!!document.querySelector('#ask-once[open]')", "question")
    d.click(("#ask-once button", "Cancel"))
    wait("!document.querySelector('#ask-once')", "cancelled")
    check("kept after cancel", js(CARDS) == 10)
    d.click("#skills-page .skill-card[data-skill=bulk-003] [data-action=delete]")
    d.sure("Delete", "Delete #bulk-003?", "can’t be brought back")
    wait(f"{CARDS} === 9", "deleted")
    check("focus on the next card", js("document.activeElement.closest('.skill-card')?.dataset.skill") == "bulk-004", js("document.activeElement.outerHTML"))

    # 9. Keyboard only: Escape empties the search, Tab reaches + New skill... and the first card
    d.click("#skills-page input[type=search]")
    d.key("Escape")
    check("Escape empties the search first", js("document.activeElement.value") == "" and js(PAGE_OPEN))
    d.key("Tab")
    check("Tab from search to the first card", js("document.activeElement.dataset.action") == "view", js("document.activeElement.outerHTML"))
    d.key("Enter")
    wait(f"{VIEW} === 'view'", "Enter opens the view")
    check("focus on its first action", js("document.activeElement.dataset.action") in ("edit", "accept"))
    d.key("Enter")
    wait(f"{VIEW} === 'edit'", "Enter on Edit")
    d.key("Escape")
    wait(f"{VIEW} === 'view'", "Escape on the form goes back to the view")

    # 10. Folded rail: the icon opens All skills, the rail stays folded
    js("closeReader()")
    d.click("#side-rail-toggle")
    wait("document.body.classList.contains('side-folded')", "folded")
    r = js("(r => [r.width, r.left])(document.querySelector('[aria-controls=side-skill].side-fold').getBoundingClientRect())")
    check("Skills icon inside the rail", d.sees("[aria-controls=side-skill].side-fold") and r[0] <= 60, r)
    d.click("[aria-controls=side-skill].side-fold")
    wait(f"{VIEW} === 'list'", "rail icon opens All skills")
    check("still folded", js("document.body.classList.contains('side-folded')"))
    d.click("#side-rail-toggle")
    wait("!document.querySelector('body.side-folded')", "open again")

    # 11. After a reload: the section and the page come back
    d.open()
    d.go("work")
    wait("document.querySelectorAll('#side-skill .side-name').length >= 3", "after reload")
    d.click("#side-skill .side-more")
    wait(f"{VIEW} === 'list'", "All skills after reload")

    # 12. Memory: open 50 skills after a warm-up
    ids = [s["id"] for s in api(d, "")["skills"][:50]]
    for i in ids[:10]:
        js(f"Skills.view({i})")
    wait(f"{VIEW} === 'view'", "warm")
    before = heap(room)
    for i in ids:
        js(f"Skills.view({i})")
        time.sleep(.03)
    js("Skills.open()")
    wait(f"{VIEW} === 'list'", "list")
    js("closeReader()")
    time.sleep(.3)
    after = heap(room)
    check("no memory growth after 50 skills", after[0] - before[0] < 3 and after[1] - before[1] < 3000, (before, after))

    # 13. Themes and 375 px, with a very long description
    api(d, "", dict(name="l" + "o" * 60, description="word " * 59 + "end", body="x" * 5000, all=True))
    for name in ("default", "light"):
        theme(room, name)
        d.open()
        js("Skills.open()")
        wait(f"{VIEW} === 'list'", "open")
        audit = [p for p in js("__audit()") if "skill" in p or "all-channels" in p]
        check(f"{name}: audit of the page is clean", not audit, audit)
    room.resize(375, 740)
    d.open()
    js("Skills.open()")
    wait(f"{VIEW} === 'list'", "open at 375")
    js("document.querySelector('#skills-page input[type=search]').value = 'looo'; document.querySelector('#skills-page input[type=search]').dispatchEvent(new Event('input'))")
    wait(f"{CARDS} === 1", "the long one")
    check("375: cards fit", not d.fits("#skills-page, #skills-page *"), d.fits("#skills-page, #skills-page *"))
    js("document.querySelector('#skills-page [data-action=view]').click()")
    wait(f"{VIEW} === 'view'", "view at 375")
    check("375: view fits", not d.fits("#skills-page, #skills-page *"), d.fits("#skills-page, #skills-page *"))
    js("document.querySelector('#skills-page [data-action=edit]').click()")
    wait(f"{VIEW} === 'edit'", "edit at 375")
    check("375: form fits", not d.fits("#skills-page, #skills-page *"), d.fits("#skills-page, #skills-page *"))
    room.resize(1280, 800)

    assert not js("__errors"), js("__errors")
    print(f"PASS skills: section, new, view, edit, two windows, delete, {total} page-wise, search, # list, several #skills, proposal, rail, reload, keyboard, memory, themes, 375")
