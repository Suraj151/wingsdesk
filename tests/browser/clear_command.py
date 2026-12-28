"""/clear typed in the message box asks the same question as the Clear chat button; with words after it, it is a message.

Pattern: Slack asks before a deletion that can't be undone. Run: ../../.tools/desktop-qt/bin/python clear_command.py
"""
import json
import time

from live_harness import LiveRoom
from page_tools import api, check, click, finish, key, ready, soon, write

BOX = "!!document.querySelector('#clear-chat-confirm')"


def texts(page, channel="general"):
    return [m["text"] for m in api(page, f"/api/messages?channel={channel}&limit=200")]


def field(page):
    return page.js("document.querySelector('#input').value")


def say(page, text):
    click(page, "#input")
    write(page, text, over=True)
    key(page, "Enter")


def typed(page, where):
    """At every size: the question is seen, Cancel is the first answer, and nothing goes without the click."""
    for n, command in enumerate(("/clear", "/CLEAR", " /clear ")):
        say(page, f"keep {where} {n}")
        soon(page, f"[...document.querySelectorAll('.message')].some(m => m.dataset.rawText === {json.dumps(f'keep {where} {n}')})", "the message is there")
        say(page, command)
        check(f"{where}: {command!r} asks", page.js(BOX))
        check(f"{where}: the question is inside the window", page.js(
            "(r => r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight)(document.querySelector('#clear-chat-confirm').getBoundingClientRect())"))
        check(f"{where}: the keyboard is on Cancel", page.js("document.activeElement.textContent") == "Cancel")
        check(f"{where}: the command is out of the box", field(page) == "", field(page))
        key(page, ("Escape", "Enter", "Escape")[n])
        check(f"{where}: closed again, and back in the message box", not page.js(BOX) and page.js("document.activeElement.id") == "input", page.js("document.activeElement.id"))
        check(f"{where}: nothing was deleted", f"keep {where} {n}" in texts(page))


SHOWN = "[...document.querySelectorAll('.message')].some(m => m.dataset.rawText === %s)"
# {how the question is answered: (what the person does, whether the chat goes)}
WAYS = {
    "Escape": (lambda p: key(p, "Escape"), False),
    "Enter on Cancel": (lambda p: key(p, "Enter"), False),
    "click on Cancel": (lambda p: click(p, "#clear-chat-confirm .ch-confirm-no"), False),
    "click outside": (lambda p: click(p, "#input"), False),
    "/clear or the button again": (lambda p: p.js("clearChat()"), False),
    "Tab, then Enter": (lambda p: (key(p, "Tab"), key(p, "Enter")), True),
    "Tab, then Space": (lambda p: (key(p, "Tab"), key(p, " ")), True),
    "click on Clear chat": (lambda p: click(p, "#clear-chat-confirm .ch-confirm-yes"), True),
}


class Second:
    """A second window of the same person, as a page inside this one."""

    def __init__(self, page):
        self.page = page
        page.js("""new Promise(done => { const f = document.createElement('iframe'); f.id = 'second'; f.onload = () => done(true); f.src = location.href;
            f.style.cssText = 'position:fixed;inset:0;width:1200px;height:700px;opacity:0;pointer-events:none'; document.body.append(f); })""")
        page.wait(self.asked("typeof historyLoading !== 'undefined' && !historyLoading"), "the second window", 400)

    def asked(self, expr):
        return f"(document.querySelector('#second')?.contentWindow.eval({json.dumps(expr)}))"

    def js(self, expr):
        return self.page.js(self.asked(expr))


with LiveRoom() as room:
    ready(room)
    say(room, "/clear")
    check("an empty chat has nothing to ask about", not room.js(BOX) and "no messages to clear" in room.js("document.querySelector('#input').placeholder"))
    for width, height in ((1280, 800), (760, 700), (360, 640)):
        room.resize(width, height)
        typed(room, f"{width} wide")
    room.resize(1280, 800)
    for text in ("/clear the build cache, then run the tests", "/continue with step two", "/hatmaking is fun", "/roastreview my text please"):
        say(room, text)
        soon(room, f"[...document.querySelectorAll('.message')].some(m => m.dataset.rawText.endsWith({json.dumps(text)}))", text)
        check(f"a message: {text}", not room.js(BOX) and any(t.endswith(text) for t in texts(room)))
    check("and nothing was cleared", "keep 1280 wide 0" in texts(room))
    second = Second(room)
    for width, height in ((1280, 800), (360, 640)):
        room.resize(width, height)
        for way, (leave, cleared) in WAYS.items():
            for opened in ("typed", "button"):
                what = f"{width} wide, {opened}, {way}"
                say(room, f"keep {what}")
                soon(room, second.asked(SHOWN % json.dumps(f"keep {what}")), f"{what}: the second window has the message")
                if opened == "typed":
                    say(room, "/clear")
                else:
                    room.js("document.querySelector('#clear-chat-btn').focus()")
                    room.js("document.querySelector('#clear-chat-btn').click()")
                check(f"{what}: asked", room.js(BOX))
                check(f"{what}: the second window is not asked", not second.js(BOX))
                leave(room)
                check(f"{what}: the question is gone", not room.js(BOX))
                if cleared:
                    empty = f"!({SHOWN % json.dumps(f'keep {what}')})"
                    soon(room, empty, f"{what}: this window is empty")
                    soon(room, second.asked(empty), f"{what}: the second window is empty")
                    check(f"{what}: deleted", texts(room) == [], texts(room))
                else:
                    time.sleep(.3)
                    check(f"{what}: nothing was deleted", f"keep {what}" in texts(room))
                    check(f"{what}: still shown in both", all(p.js(SHOWN % json.dumps(f"keep {what}")) for p in (room, second)))
    say(room, "keep offline")
    soon(room, SHOWN % json.dumps("keep offline"), "offline: the message is there")
    say(room, "/clear")
    room.js("ws.close()")
    click(room, "#clear-chat-confirm .ch-confirm-yes")
    soon(room, "[...document.querySelectorAll('.toast')].some(t => t.textContent.includes('Nothing was cleared'))", "offline: the page says that nothing was cleared")
    check("offline: nothing was deleted", "keep offline" in texts(room))
finish("clear_command")
