from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom(1280, 800) as room:
    d = Desk(room)
    d.open()
    js = d.js
    name, token = room.register("claude")
    js("ws.send(JSON.stringify({type:'channel_create',name:'other'}))")
    d.wait("channelList.includes('other')", "created")
    chip = "document.querySelector('.activity-chip[data-agent=\"%s\"]')" % name
    for channel in ("general", "other"):
        js(f"switchChannel('{channel}'); document.querySelector('#input').value='@{name} check'; sendMessage()")
        d.wait(f"!!{chip}", channel)
    room.post(f"/api/heartbeat/{name}", {"active": True, "detail": "tool:command"}, token)
    for channel in ("general", "other", "general"):
        js(f"switchChannel('{channel}')")
        d.wait(f"{chip}?.dataset.activity === 'tool:command'", channel)
    room.call("Page.reload")
    d.wait("!!window.Activity && typeof ws !== 'undefined' && ws && ws.readyState===1", "reconnect")
    d.wait(f"!!{chip}", "restored")
    for channel in ("other", "general"):
        js(f"switchChannel('{channel}')")
        d.wait(f"!!{chip}", "pending " + channel)
        room.post("/api/send", {"sender": name, "text": "done", "channel": channel}, token)
        d.wait(f"!{chip}", "finished " + channel)
    print("Overlapping channel activity passed")

