"""A long live session keeps a bounded number of chat rows in memory, and scrolling back still shows every message.

2,000 live messages arrive in #general while the chat follows the newest (plus 300 in #garden). Parked rows (above
the view, out of the document) are kept up to 600 per channel; older ones are let go and come back from the server
when somebody scrolls up. Checks: detached DOM nodes stay bounded, and scrolling to the top shows all 2,000 messages
once each, oldest first; a jump to the oldest message works; #garden still has all of its messages.
Run: ../../.tools/desktop-qt/bin/python parked_cap.py
"""
import threading
import time

from live_harness import LiveRoom

LIVE = "(() => { let n = 0; const w = document.createTreeWalker(document, NodeFilter.SHOW_ALL); while (w.nextNode()) n++; return n + 1; })()"
IDS = """messageRows().filter(e => e.classList.contains('message') && (e.dataset.channel || 'general') === %r && /^\\d+$/.test(e.dataset.id))
    .map(e => e.textContent.match(/note (\\d+) of/)?.[1]).filter(Boolean).map(Number)"""


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def detached(room):
    room.call("HeapProfiler.collectGarbage")
    room.call("HeapProfiler.collectGarbage")
    nodes = int({x["name"]: x["value"] for x in room.call("Performance.getMetrics")["metrics"]}["Nodes"])
    return nodes - room.js(LIVE)


def send(room, agent, channel, count, start=0):
    name, token = agent

    def part(j):
        for i in range(start + j, start + count, 4):
            room.post("/api/send", {"sender": name, "text": f"note {i} of {channel}", "channel": channel}, token)
    # Four at a time, in order within each sender thread; the order in the room is the order of the ids.
    threads = [threading.Thread(target=part, args=(j,)) for j in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


def scroll_to_top(room, channel, want):
    """Every message that was on the page on the way up, in the order it stood there. The newest ones are let go meanwhile."""
    whole = []
    for _ in range(600):
        room.js("document.getElementById('timeline').scrollTop = 0; document.getElementById('timeline').dispatchEvent(new Event('scroll'))")
        time.sleep(.05)
        here = room.js(IDS % channel)
        new = next((i for i, n in enumerate(here) if whole and n == whole[0]), None if whole else len(here))
        assert new is not None, f"a piece of #{channel} is missing between {here[-1:]} and {whole[:1]}"
        whole = here[:new] + whole
        assert here == whole[:len(here)], f"#{channel} has another order than before"
        if len(whole) >= want:
            return whole
    raise AssertionError(f"scrolling up in #{channel} stopped at {len(whole)} of {want}")


def main():
    with LiveRoom() as room:
        room.call("Performance.enable")
        room.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        room.open_page()
        room.wait("!historyLoading", "history")
        room.js("ws.send(JSON.stringify({type: 'channel_create', name: 'garden'}))")
        room.wait("channelList.includes('garden')", "a second channel")
        room.js("switchChannel('general')")
        agent = room.register("claude")
        start = detached(room)
        send(room, agent, "garden", 300)
        seen = []
        for n in range(4):
            send(room, agent, "general", 500, n * 500)
            room.wait("document.querySelector('#messages').textContent.includes('of general')", "live rows")
            time.sleep(1.5)
            seen.append(detached(room))
            print("  detached nodes:", seen[-1], flush=True)
        # Notes are sent by four threads; the ids give the room's order. Read it from the server.
        order = [int(m["text"].split()[1]) for m in room.js("""fetch('/api/messages?channel=general&limit=5000', {headers: {'X-Session-Token': SESSION_TOKEN}})
            .then(r => r.json()).then(r => (r.messages || r).filter(m => /^note \\d+ of general$/.test(m.text)))""")]
        check("the server has all 2,000", sorted(order) == list(range(2000)), (len(order), len(set(order))))
        check("parked rows are bounded", room.js("parkedMessages.querySelectorAll(':scope > .message:not([data-channel=garden])').length") <= 600,
              room.js("parkedMessages.children.length"))
        check("detached nodes stay bounded", seen[-1] < start + 25000 and seen[-1] - seen[1] < 8000, seen)
        got = scroll_to_top(room, "general", 2000)
        check("not all of them stay on the page", room.js("messageRows().length") < 1600, room.js("messageRows().length"))
        check("every message once, oldest first", got == order, f"{len(got)} rows, first {got[:5]}, wrong at "
              f"{next((i for i, (a, b) in enumerate(zip(got, order)) if a != b), None)}")
        # Live again, then a jump to the oldest one: it comes back from the server.
        room.js("scrollToBottom(true)")
        send(room, agent, "general", 200, 2000)
        time.sleep(1.5)
        oldest = room.js("""fetch('/api/messages?channel=general&limit=5000', {headers: {'X-Session-Token': SESSION_TOKEN}})
            .then(r => r.json()).then(r => (r.messages || r).find(m => m.text === 'note %d of general').id)""" % order[0])
        room.js(f"window.__dlg = {{open: true}}; loadHistoryHit('general', {oldest}, __dlg)")
        room.wait(f"!!messageRow({oldest})", "the oldest message after a jump", 400)
        room.js("switchChannel('garden')")
        room.wait("activeChannel === 'garden' && !historyLoading", "#garden")
        check("#garden keeps all 300", sorted(scroll_to_top(room, "garden", 300)) == list(range(300)))
        check("no page errors", not room.js("window.__errors?.length || 0"))


if __name__ == "__main__":
    main()
