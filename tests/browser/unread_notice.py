"""An unread mention is shown, retried and cleared by a real MCP read. Takes about two minutes."""
import asyncio
import json
import threading
import time

from live_harness import LiveRoom


async def mcp(url, token, *calls):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token}) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return [(await s.call_tool(name, args)).content[0].text for name, args in calls]


with LiveRoom() as room:
    room.open_page()
    name, token = room.register("claude")
    alive = True

    def beat():
        while alive:
            room.post(f"/api/heartbeat/{name}", {"active": False}, token)
            time.sleep(3)
    threading.Thread(target=beat, daemon=True).start()
    say = lambda t: room.js(f"ws.send(JSON.stringify({{type:'message', text:{json.dumps(t)}, channel:'general'}})), true")
    text = "document.getElementById('unread-notice').textContent"
    queue = room.tmp / "data" / f"{name}_queue.jsonl"
    read = ("chat_read", {"sender": name, "channel": "general"})

    say("@claude first")
    time.sleep(1)
    asyncio.run(mcp(room.mcp_url, token, read))
    say("@claude second " + "long " * 1300)  # too long to come along with the answer
    time.sleep(1)
    assert room.js(text) == "", "shown too early"
    sent = asyncio.run(mcp(room.mcp_url, token, ("chat_send", {"sender": name, "message": "reply", "channel": "general", "choices": []})))[0]
    assert "1 unread message(s) from user" in sent, sent
    print("reply reports the message it crossed: ok")
    room.wait(text + ".includes('has')", "notice", tries=1300)
    print("notice:", room.js(text))
    assert room.js("getComputedStyle(document.getElementById('unread-notice')).display") == "block"
    end = time.monotonic() + 70
    while "still have an unread mention" not in queue.read_text() and time.monotonic() < end:
        room.js('1')  # keep the browser connection drained
        time.sleep(1)
    assert queue.read_text().count("still have an unread mention") == 1, queue.read_text()
    print("reminder queued once: ok")
    got = asyncio.run(mcp(room.mcp_url, token, read))[0]
    assert "@claude second" in got and '"reply"' not in got, got
    room.wait(text + " === ''", "notice cleared")
    print("read clears the notice: ok")
    alive = False
