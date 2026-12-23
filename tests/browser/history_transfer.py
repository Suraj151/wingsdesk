"""The room's history: export and import, old messages that change, and new ones that arrive while the old are drawn.

Run: ../../.tools/desktop-qt/bin/python history_transfer.py
"""
import io
import json
import time
import zipfile

from live_harness import LiveRoom
from page_tools import Answer, OtherWindow, api, check, choose, click, finish, key, one, ready, says, settled, soon, write

DAY = 86400
DIVIDERS = "[...document.querySelectorAll('.date-divider')].filter(d => d.checkVisibility({visibilityProperty: true})).map(d => d.textContent)"
ERRORS = "window.__errors = []; addEventListener('error', e => __errors.push(e.message)); addEventListener('unhandledrejection', e => __errors.push(String(e.reason)))"


def archive(messages, version=1):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps({"schema_version": version, "archive_id": "a"}))
        z.writestr("messages.jsonl", "\n".join(json.dumps(m) for m in messages))
    return out.getvalue()


def old(n, days, text, **more):
    return {"uid": f"u{n}", "sender": "codex", "text": text, "channel": "general", "timestamp": time.time() - days * DAY, "time": "10:00:00", **more}


def history_settings(page):
    page.js("SettingsDialog.open('history')")
    soon(page, f"!!{one('#import-history-btn')}", "Settings, History")


with LiveRoom() as room:
    room.register("codex")
    ready(room)
    room.js(ERRORS)
    files = room.tmp / "pick"
    files.mkdir()
    nasty = "<img src=x onerror=window.__ran=1>"
    good = files / "good.zip"
    good.write_bytes(archive([
        old(1, 400, "a year ago " + nasty), old(2, 3, "three days ago"),
        old(3, 3, "Job proposal", type="job_proposal", metadata={"title": "Old idea", "body": "Do it", "status": "pending"}),
        old(4, 1, "yesterday", reply_to_uid="u2"), old(5, 1, "in a new channel", channel="archive")]))
    (files / "text.zip").write_text("this is no archive")
    (files / "new.zip").write_bytes(archive([], 99))
    (files / "notes.txt").write_text("x")

    # --- import ---
    history_settings(room)
    for file, words in (("text.zip", "invalid zip archive"), ("new.zip", "unsupported archive schema_version"), ("notes.txt", "expected .zip")):
        choose(room, "#import-history-btn", files / file)
        says(room, words, f"{file} is refused in words")
    check("the button is ready again", room.js("[document.querySelector('#import-history-btn').textContent, document.querySelector('#import-history-btn').disabled]") == ["Import history", False])
    with Answer(room, "*/api/import") as server:
        choose(room, "#import-history-btn", good)
        server.serve()
        says(room, "Import failed", "an import without an answer is said")
    check("nothing came in", api(room, "/api/messages") == [])
    room.wait("!document.querySelector('.toast')", "notices gone")
    room.js("window.__before = 1")
    choose(room, "#import-history-btn", good)
    for _ in range(100):  # the page opens again by itself
        try:
            if room.js("!window.__before && typeof historyLoading !== 'undefined' && !historyLoading"):
                break
        except (AssertionError, RuntimeError):
            pass
        time.sleep(.05)
    says(room, "Imported 5 messages", "what came in is said")
    room.js(ERRORS)
    soon(room, "channelList.includes('archive')", "a channel from the archive is made")
    soon(room, "[...document.querySelectorAll('.message')].some(m => m.innerText.includes('a year ago <img'))", "old messages are shown, as text")
    days = room.js(DIVIDERS)
    check("under their days", len(days) == 3 and days[-1] == "Yesterday", days)
    check("a reply still quotes", room.js("document.querySelector('.reply-quote')?.innerText.includes('three days ago')"))
    history_settings(room)
    room.js("window.__before = 1")
    choose(room, "#import-history-btn", good)
    time.sleep(1)
    room.wait("!window.__before && typeof historyLoading !== 'undefined' && !historyLoading", "open again")
    says(room, "5 duplicates skipped", "the same archive again adds nothing, and says so")
    check("five messages in all", len(api(room, "/api/messages")) == 5)
    room.js(ERRORS)

    # --- an old message changes: it stays in its place and its day ---
    order = "[...document.querySelectorAll('.message')].filter(m => m.checkVisibility({visibilityProperty: true})).map(m => m.dataset.id)"
    before = room.js(order)
    click(room, ".proposal-dismiss")
    soon(room, "!document.querySelector('.proposal-card')", "an old proposal is dismissed")
    check("the message stays where it was", room.js(order) == before, (before, room.js(order)))
    check("no day is written twice", room.js(DIVIDERS) == days, room.js(DIVIDERS))
    click(room, "#input")
    write(room, "today")
    key(room, "Enter")
    soon(room, "[...document.querySelectorAll('.message')].some(m => m.dataset.rawText.endsWith('today'))", "a new message")
    check("under Today, once", room.js(DIVIDERS) == days + ["Today"], room.js(DIVIDERS))

    # --- export ---
    room.js("""window.__saved = []; const real = HTMLAnchorElement.prototype.click; HTMLAnchorElement.prototype.click = function () {
        if (!this.download) return real.call(this);
        const name = this.download; fetch(this.href).then(r => r.arrayBuffer()).then(b => __saved.push([name, btoa(String.fromCharCode(...new Uint8Array(b)))])); }""")
    history_settings(room)
    click(room, "button", "Export history")
    says(room, "History exported", "export says when it is done")
    room.wait("__saved.length === 1", "the file")
    import base64
    name, data = room.js("__saved[0]")
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(data))) as z:
        texts = [json.loads(line)["text"] for line in z.read("messages.jsonl").decode().splitlines()]
    check("the file has every message", name.startswith("wingsdesk-export-") and name.endswith(".zip") and any(t.endswith("today") for t in texts) and sum("days ago" in t for t in texts) == 1, (name, texts))
    with Answer(room, "*/api/export", 500, {"error": "export failed: disk"}) as server:
        click(room, "button", "Export history")
        server.serve()
        says(room, "export failed: disk", "a failing export says why")
    with Answer(room, "*/api/export") as server:
        click(room, "button", "Export history")
        server.serve()
        says(room, "Export failed:", "one without an answer too")
    key(room, "Escape")

    # --- a pin whose message is not on the page ---
    room.js("ws.send(JSON.stringify({type: 'todo_add', id: +document.querySelector('.message[data-id]').dataset.id}))")
    room.js("ws.send(JSON.stringify({type: 'update_settings', data: {history_limit: 1}}))")
    time.sleep(.3)
    room.open_page()
    settled(room)
    click(room, "#pins-toggle")
    soon(room, "document.querySelector('#pins-panel').clientHeight > 0", "the list of pins opens")
    # Not decided yet: what it should say about a pin that is not loaded. Today it is an empty panel.
    print("    a pin that is not loaded:", repr(room.js("document.querySelector('#pins-list').innerText")))
    room.js("closePages()")
    room.js("ws.send(JSON.stringify({type: 'update_settings', data: {history_limit: 'all'}}))")

    # --- a long history, on a slow computer, with news ---
    many = files / "many.zip"
    many.write_bytes(archive([old(1000 + n, 2 - n / 4000, f"old line {n}") for n in range(4000)]))
    room.js(f"""(async () => {{ const f = new FormData(), raw = atob({json.dumps(base64.b64encode(many.read_bytes()).decode())});
        f.append('file', new File([Uint8Array.from(raw, c => c.charCodeAt(0))], 'many.zip')); return (await fetch('/api/import', {{method: 'POST', headers: {{'X-Session-Token': SESSION_TOKEN}}, body: f}})).status; }})()""".replace("return (await", "(await"))
    time.sleep(2)
    room.wait("typeof historyLoading !== 'undefined' && !historyLoading", "all drawn", 600)
    other = OtherWindow(room)
    room.call("Emulation.setCPUThrottlingRate", rate=20)
    room.call("Page.navigate", url=room.base + "/")
    room.wait("typeof historyLoading !== 'undefined' && historyLoading", "the history is being drawn", 2000)
    other.send("message", text="news while loading", sender="user", channel="general")
    other.send("message", text="more news", sender="user", channel="general")
    seen = None
    for _ in range(300):
        seen = room.js("({loading: historyLoading, shown: [...document.querySelectorAll('.message')].some(m => m.dataset.rawText === 'more news')})")
        if seen["shown"] or not seen["loading"]:
            break
    print("    seen while loading:", seen)
    room.call("Emulation.setCPUThrottlingRate", rate=1)
    room.wait("!historyLoading", "all drawn", 1200)
    soon(room, "[...document.querySelectorAll('.message')].slice(-2).map(m => m.dataset.rawText).join() === 'news while loading,more news'", "news stands last, in order")
    check("each once", room.js("[...document.querySelectorAll('.message')].filter(m => /news/.test(m.dataset.rawText)).length") == 2)
    check("under one Today", room.js("[...document.querySelectorAll('.date-divider')].filter(d => d.dataset.channel === 'general' && d.textContent === 'Today').length") == 1, room.js("[...document.querySelectorAll('.date-divider')].map(d => d.textContent)"))

    # --- a line that goes away and comes back ---
    room.js("window.__errors = []")
    room.js("ws.close()")
    soon(room, "document.querySelector('#connection-notice').checkVisibility({visibilityProperty: true})", "a lost connection is said")
    click(room, "#input")
    write(room, "kept text")
    key(room, "Enter")
    check("nothing is sent, the text stays", room.js("[document.querySelector('#input').value, document.querySelector('#attachment-status').textContent]") == ["kept text", "Reconnecting. Your message has not been sent."])
    room.wait("ws.readyState === 1 && !historyLoading", "back", 1200)
    soon(room, "!document.querySelector('#connection-notice').checkVisibility({visibilityProperty: true}) && document.querySelector('#attachment-status').textContent.startsWith('Connected again')", "and when it is back")
    check("no message is there twice", room.js("(() => { const ids = [...document.querySelectorAll('.message')].map(m => m.dataset.id); return new Set(ids).size === ids.length; })()"))
    key(room, "Enter")
    soon(room, "[...document.querySelectorAll('.message')].filter(m => m.dataset.rawText?.endsWith('kept text')).length === 1 && !document.querySelector('#input').value", "now it is sent")
    check("no page errors, nothing ran from a message", room.js("[window.__errors ?? [], window.__ran ?? null]") == [[], None], room.js("window.__errors"))
    other.close()
finish("history_transfer")
