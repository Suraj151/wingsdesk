"""Another window writes its read marks while this page is still loading (found by monkey_pages, seed 31).

The 'storage' event reaches read-marks.js before chat.js has made the unread counts. It must wait for them and not
throw; afterwards the page works and counts unread messages as usual.
Run: ../../.tools/desktop-qt/bin/python read_marks_early.py
"""
from live_harness import LiveRoom
from panel_tools import Desk, check

# As soon as read-marks.js has run, and before chat.js: the other window's marks arrive.
EARLY = """(() => {
  window.__early = [];
  // This window's own marks are lower: the other window has read further.
  localStorage.setItem('wingsdesk.read', JSON.stringify({top: 1, at: {general: 1, garden: 1}}));
  addEventListener('error', e => __early.push(String(e.message)));
  let marks;
  Object.defineProperty(window, 'ReadMarks', { configurable: true, get: () => marks, set(v) {
    marks = v;
    localStorage.setItem('wingsdesk.read', JSON.stringify({top: 1, at: {general: 5, garden: 7}}));
    dispatchEvent(new StorageEvent('storage', {key: 'wingsdesk.read'}));
    __early.push('sent:' + typeof window.updateUnread);
  }});
})();"""


def main():
    with LiveRoom() as room:
        room.call("Page.addScriptToEvaluateOnNewDocument", source=EARLY)
        desk = Desk(room)
        desk.open()
        early = desk.js("__early")
        check("the marks came before chat.js", early[:1] == ["sent:undefined"], early)
        check("and nothing was thrown", early == ["sent:undefined"], early)
        desk.js("ws.send(JSON.stringify({type: 'channel_create', name: 'garden'}))")
        desk.wait("channelList.includes('garden')", "a second channel")
        name, token = room.register()
        room.post("/api/send", {"sender": name, "text": "for later", "channel": "garden"}, token)
        desk.wait("(channelUnread.garden || 0) === 1", "garden counts its unread message")
        check("unread counts work afterwards", True)
        check("no page errors", not desk.js("__errors"), desk.js("__errors"))


if __name__ == "__main__":
    main()
