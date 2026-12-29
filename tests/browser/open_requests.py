"""Human mention through MCP, sidebar, independent check and owner stop in a live room."""
import base64
import json
import os
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

with LiveRoom(1140, 660) as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    worker, reviewer = Agent(room, "codex"), Agent(room, "claude")
    wait("!!agentConfig.claude && !!agentConfig.codex", "agents online")
    desk.go("general")
    message = "@codex Keep the selected channel after restart. Check the keyboard shortcut."
    js(f"ws.send(JSON.stringify({{type:'message',text:{json.dumps(message)},sender:username,channel:activeChannel}}))")
    find = f"[...document.querySelectorAll('.message')].find(m => m.dataset.rawText === {json.dumps(message)})?.dataset.id"
    wait(f"!!({find})", "message")
    request = int(js(find))
    count = "document.querySelectorAll('#pending-list button').length"
    wait(count + " === 1", "mention appears before classification")
    wait("document.querySelector('#pending-count').textContent === 'Open requests (1)'", "one summary")
    check("collapsed on entry", js("!document.querySelector('#pending-work').open"))
    js("document.querySelector('#pending-count').click()")
    wait("document.querySelector('#pending-list button').offsetWidth > 0", "visible request")
    worker.tool("chat_send", channel="general", message="Started", reply_to=request, choices=[])
    wait(count + " === 1", "acknowledgment does not close it")
    args = dict(channel="general", message_id=request)
    out = worker.tool("chat_expect", action="add", points=[
        dict(words="Keep the selected channel after restart", when="restart", scope="task"),
        dict(words="Check the keyboard shortcut", when="navigation", scope="task")], **args)
    check("points", "Taken down" in out, out)
    ids = js("fetch('/api/expectations?channel=general&request=" + str(request) +
             "',{headers:{'X-Session-Token':SESSION_TOKEN}}).then(r=>r.json()).then(r=>r.points.map(p=>p.id))")
    worker.tool("chat_expect", action="report", id=ids[0], state="delivered",
                proof="Reopened the app and checked the selected channel.", **args)
    js("document.querySelector('#pending-list button').click()")
    wait("document.querySelector('#pending-detail[open]')?.innerText.includes('Awaiting independent review')", "review")
    if os.environ.get("WD_SHOTS"):
        Path(os.environ["WD_SHOTS"], "open-requests.png").write_bytes(
            base64.b64decode(room.call("Page.captureScreenshot")["data"]))
    reviewer.tool("chat_expect", action="check", id=ids[0], ok=True, proof="Verified independently", **args)
    wait("document.querySelectorAll('#pending-detail[open] section').length===1", "only unfinished point remains")
    js("document.querySelector('#pending-detail[open] .expect-toggle').click()")
    wait(count + " === 0", "owner stop")
    js("location.reload()")
    wait("typeof Expect !== 'undefined' && document.readyState === 'complete'", "reload")
    check("still stopped", js("fetch('/api/expectations/pending?channel=general',{headers:{'X-Session-Token':SESSION_TOKEN}}).then(r=>r.json()).then(r=>r.requests.length)") == 0)
    desk.go("general")
    question = "@codex Which tab is selected?"
    js(f"ws.send(JSON.stringify({{type:'message',text:{json.dumps(question)},sender:username,channel:activeChannel}}))")
    find = f"[...document.querySelectorAll('.message')].find(m => m.dataset.rawText === {json.dumps(question)})?.dataset.id"
    wait(f"!!({find})", "question")
    wait(count + " === 1", "pending question")
    js("document.querySelector('#pending-count').click()")
    worker.tool("chat_expect", action="no_work", channel="general", message_id=int(js(find)), proof="The user asked for a tab name")
    wait("document.querySelector('#pending-list button')?.innerText.includes('No work')", "classification")
    js("document.querySelector('#pending-list button').click()")
    wait("document.querySelector('#pending-detail')?.innerText.includes('asked for a tab name')", "reason visible")
    if os.environ.get("WD_SHOTS"):
        Path(os.environ["WD_SHOTS"], "request-classification.png").write_bytes(
            base64.b64decode(room.call("Page.captureScreenshot")["data"]))
    js("document.querySelector('#pending-detail .expect-toggle').click()")
    wait(count + " === 0", "dismissed")
    print("ALL OK")
