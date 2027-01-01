"""An agent taken out of a channel leaves its activity line at once and stays away while it works elsewhere."""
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
    for channel in ("other", "general"):
        js(f"switchChannel('{channel}'); document.querySelector('#input').value='@{name} check'; sendMessage()")
        d.wait(f"!!{chip}", channel)

    def member(added):
        js("fetch('/api/channel-agents',{method:'POST',headers:{'X-Session-Token':SESSION_TOKEN,'Content-Type':'application/json'},"
           "body:JSON.stringify({channel:'general',agent:'%s',added:%s})})" % (name, "true" if added else "false"))

    member(False)
    d.wait(f"!Shared.isIn('{name}') && !{chip}", "gone at once")
    room.post(f"/api/heartbeat/{name}", {"active": True, "detail": "tool:command"}, token)
    js("switchChannel('other')")
    d.wait(f"{chip}?.dataset.activity === 'tool:command'", "still shown where it works")
    js("switchChannel('general')")
    d.wait(f"!{chip}", "stays away")
    # A late event of the server is not shown either.
    js("Activity.apply({'%s':{channel:'general',activity:'thinking',since:Date.now()/1000}}); new Promise(r => setTimeout(r, 200))" % name)
    d.wait(f"!{chip}", "late event")
    member(True)
    d.wait(f"Shared.isIn('{name}')", "added again")
    js(f"document.querySelector('#input').value='@{name} again'; sendMessage()")
    d.wait(f"!!{chip}", "works here again")
    print("An agent that left stays out of the activity line")
