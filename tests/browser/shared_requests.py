"""Two isolated rooms on loopback. Only the host tracks its own agent's pending work."""
import json
from urllib.request import Request, urlopen

from job_review import context
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check


def put(page, selector, value):
    page.js(f"""(() => {{const i=document.querySelector({json.dumps(selector)});
        i.value={json.dumps(value)}; i.dispatchEvent(new Event('input',{{bubbles:true}}));}})()""")


with LiveRoom() as host, LiveRoom() as member:
    a, b = Desk(host), Desk(member)
    a.open()
    b.open()
    agent = Agent(host, "codex")
    host.wait("!!agentConfig.codex", "agent online")
    for page in (host, member):
        page.wait("Shared.canHost() && Shared.canJoin()", "sharing available", 400)
    a.share("launch", "codex")
    member.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    put(member, "#join-dialog input", host.js("__copied"))
    member.wait("/Hosted by maya/i.test(document.querySelector('#join-dialog').innerText)", "preview", 400)
    put(member, "#join-dialog .shared-card ~ label input", "ben")
    member.js("document.querySelector('#join-dialog .primary').click()")
    member.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    msg = "@maya/codex Verify the channel title"
    host.js(f"ws.send(JSON.stringify({{type:'message',text:{json.dumps(msg)},sender:username,channel:activeChannel}}))")
    member.wait("document.querySelector('#messages').innerText.includes('Verify the channel title')", "member read")
    host.wait("!document.querySelector('#pending-work').hidden", "summary visible")
    host.js("document.querySelector('#pending-count').click()")
    host.wait("document.querySelector('#pending-list button')?.innerText.includes('Verify')", "tracked")
    headers = {"Authorization": "Bearer " + agent.token}
    with urlopen(Request(host.base + "/api/rules/active?channel=launch", headers=headers), timeout=6) as r:
        data = json.load(r)
    check("assigned before agent replies", len(data["pending_tasks"]) == 1 and data["pending_tasks"][0]["phase"] == "reply")
    args = dict(channel="launch", message_id=data["pending_tasks"][0]["request"])
    reply = agent.tool("chat_expect", action="add", points=[dict(words="Verify the channel title", scope="task", when="title")], **args)
    check("team point recorded", "Taken down" in reply, reply)
    check("other private channel blocked", "Verify" not in agent.tool("chat_expect", action="list", channel="general"))
    check("local records stay local", member.js("!document.querySelector('#pending-list button')"))
    host.js("document.querySelector('#pending-list button').click()")
    host.wait("document.querySelector('#pending-detail')?.innerText.includes('codex · Open')", "recorded task")
    host.js("document.querySelector('#pending-detail .expect-toggle').click()")
    host.wait("!document.querySelector('#pending-list button')", "tracking stopped")
    agent.on = False
    host.wait("!agentConfig.codex", "heartbeat expired without deregister", 650)
    for text in ("@maya/nobody Unknown", "@all Broadcast", "@maya/codex Check offline"):
        host.js(f"ws.send(JSON.stringify({{type:'message',text:{json.dumps(text)},sender:username,channel:activeChannel}}))")
    host.wait("!document.querySelector('#pending-work').hidden", "offline summary")
    host.js("document.querySelector('#pending-count').click()")
    host.wait("document.querySelector('#pending-list button')?.innerText.includes('Check offline')", "offline request listed")
    host.post("/api/heartbeat/" + agent.name, {}, agent.token)
    tasks = context(agent, "launch", 0)["pending_tasks"]
    check("only the named offline agent has a request on return", len(tasks) == 1 and "Check offline" in str(tasks[0]), tasks)
    print("ALL OK")
