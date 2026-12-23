"""A reaction is a toggle: a double click, or Enter pressed twice before the answer, must not take it back at once.

Every way to react: the bar on a chat row (mouse double click, keyboard Enter twice), and the bar on a message in a
job's conversation. The answer of the server is held back for a moment, as on a slow connection. A later single
press still takes the reaction back.
Run: ../../.tools/desktop-qt/bin/python reaction_double.py
"""
import json
import time

from live_harness import LiveRoom
from panel_tools import Desk, check

# The socket's answers to reactions come 400 ms late, as on a slow connection.
SLOW = """(() => { const real = window.handleServerEvent;
  window.handleServerEvent = e => e && e.type === 'reaction' ? setTimeout(() => real(e), 400) : real(e); })()"""


def mine(desk, selector):
    return desk.js(f"(r => r && (r._reactions || {{}})[username])(document.querySelector({json.dumps(selector)}))")


def main():
    with LiveRoom() as room:
        desk = Desk(room)
        name, token = room.register()
        room.post("/api/send", {"sender": name, "text": "Ready for review", "channel": "general"}, token)
        desk.open()
        desk.wait("!!document.querySelector('.message.other .msg-text')", "agent message")
        desk.js(SLOW)
        mid = desk.js("+document.querySelector('.message.other').dataset.id")
        row = f'.message[data-id="{mid}"]'
        ok = f'{row} .reaction-options [data-emoji="👍"]'

        def hover():
            desk.mouse("mouseMoved", 2, 2)
            desk.mouse("mouseMoved", *desk.spot(row + " .msg-text"))

        hover()
        desk.click(ok, times=2)
        time.sleep(1.2)
        check("chat row, double click: the reaction stays", mine(desk, row) == "👍", mine(desk, row))
        hover()
        desk.click(ok)
        desk.wait(f"!(document.querySelector({json.dumps(row)})._reactions || {{}})[username]", "a single press takes it back")
        check("chat row, a later single press takes it back", True)

        # The keyboard: Enter twice on the focused button, before the answer.
        hover()
        desk.js(f"document.querySelector({json.dumps(ok)}).focus()")
        desk.key("Enter", times=2)
        time.sleep(1.2)
        check("chat row, Enter twice: the reaction stays", mine(desk, row) == "👍", mine(desk, row))

        # A job's conversation: its own bar, sent the same way.
        job = desk.api("jobs", "POST", {"title": "Check it", "body": "", "channel": "general", "created_by": "user"})["id"]
        desk.api(f"jobs/{job}/messages", "POST", {"sender": name, "text": "Done in the job"})
        desk.js(f"pageButton('jobs-panel'); openJobConversation({job})")
        jrow = "#jobs-conv-messages .job-msg.thread-reactable"
        desk.wait(f"[...document.querySelectorAll({json.dumps(jrow)})].some(r => r.textContent.includes('Done in the job'))", "the job message", 400)
        jrow = f"{jrow}[data-msg-id]"
        desk.mouse("mouseMoved", *desk.spot(jrow))
        desk.click(f'{jrow} .reaction-options [data-emoji="👍"]', times=2)
        time.sleep(1.5)
        got = desk.js(f"[...document.querySelectorAll({json.dumps(jrow)})].map(r => (r._reactions || {{}})[username]).filter(Boolean)")
        check("job conversation, double click: the reaction stays", got == ["👍"], got)
        check("no page errors", not desk.js("__errors"), desk.js("__errors"))


if __name__ == "__main__":
    main()
