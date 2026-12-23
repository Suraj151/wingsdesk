"""Attachments: choosing, dropping, removing and sending files, the picture viewer, downloads, and a picture that is gone.

Run: ../../.tools/desktop-qt/bin/python pictures.py
"""
import time

from live_harness import LiveRoom
from page_tools import (Answer, api, check, choose, click, finish, fits, key, mouse, one, picture, place, ready,
                        soon, write)

VIEWER = "#image-modal"
SHOWN = "(() => { const m = document.querySelector('#image-modal'); return m && m.checkVisibility({visibilityProperty: true}) ? [m.querySelector('.modal-counter').textContent, m.querySelector('img').naturalWidth > 0] : null; })()"
WAITING = "[...document.querySelectorAll('#attachments .attachment-preview')].map(p => p.querySelector('img')?.title ?? p.querySelector('.file-attachment-name').textContent)"


def counter(page, text, what):
    soon(page, f"JSON.stringify({SHOWN}) === '[\"{text}\",true]'", what)


def drop(page, *files):
    x, y = place(page, "#timeline")
    data = {"items": [], "files": [str(f) for f in files], "dragOperationsMask": 1}
    for kind in ("dragEnter", "dragOver", "drop"):
        page.call("Input.dispatchDragEvent", type=kind, x=x, y=y, data=data)
        if kind == "dragOver":
            check("a hint shows where to drop", page.js("document.querySelector('#dropzone').checkVisibility({visibilityProperty: true})"))


with LiveRoom() as room:
    room.register("codex")
    ready(room)
    room.js("window.__errors = []; addEventListener('error', e => __errors.push(e.message)); addEventListener('unhandledrejection', e => __errors.push(String(e.reason))); window.__alerts = []; window.alert = t => __alerts.push(t)")
    files = room.tmp / "pick"
    files.mkdir()
    for name, color in (("red", (200, 0, 0)), ("green", (0, 200, 0)), ("blue", (0, 0, 200))):
        (files / f"{name}.png").write_bytes(picture(color))
    (files / "plan.txt").write_text("the plan")
    nasty = files / "<img src=x onerror=window.__ran=1>.txt"
    nasty.write_text("x")
    (files / "big.png").write_bytes(b"\x89PNG" + b"0" * (10 * 1024 * 1024 + 1))

    # --- attach, look, remove, send ---
    choose(room, "#attach-btn", files / "red.png", files / "plan.txt", nasty)
    soon(room, f"{WAITING}.length === 3", "three files wait beside the text box")
    check("their names are text", room.js(WAITING) == ["red.png", "plan.txt", nasty.name], room.js(WAITING))
    check("the text box has the focus", room.js("document.activeElement.id") == "input")
    click(room, "#attachments img")
    counter(room, "", "a waiting picture opens on its own, without a number")
    check("it is open and has a close button", room.js("document.querySelector('#image-modal .modal-x').checkVisibility({visibilityProperty: true})"))
    check("no arrows for a single one", not room.js(f"!!{one('.modal-nav')}"))
    key(room, "Escape")
    check("Escape closes it", room.js(SHOWN) is None)
    click(room, "#attachments .attachment-preview:nth-child(2) .attachment-remove")
    check("only the one taken away is gone", room.js(WAITING) == ["red.png", nasty.name], room.js(WAITING))
    click(room, "#attachments .attachment-preview:nth-child(2) .attachment-remove")
    click(room, "#send")
    soon(room, "document.querySelectorAll('.msg-attachments img').length === 1 && !document.querySelector('#attachments').children.length", "sent without words")
    sent = api(room, "/api/messages")[-1]
    check("the server stored the picture only", [a["name"] for a in sent["attachments"]] == ["red.png"], sent)
    choose(room, "#attach-btn", files / "big.png")
    soon(room, "document.querySelector('#attachment-status').textContent.includes('file too large (max 10 MB)')", "a picture that is too large is refused in words")
    with Answer(room, "*/api/upload") as server:
        choose(room, "#attach-btn", files / "green.png")
        server.serve()
        soon(room, "document.querySelector('#attachment-status').textContent.startsWith('green.png:')", "an upload without an answer names the file")
    check("and the box can send again", not room.js("document.querySelector('#send').disabled"))
    drop(room, files / "green.png", files / "plan.txt")
    soon(room, f"{WAITING}.length === 2", "dropped files wait too")
    check("the hint is gone", not room.js("document.querySelector('#dropzone').checkVisibility({visibilityProperty: true})"))
    click(room, "#input")
    write(room, "two files")
    key(room, "Enter")
    soon(room, "document.querySelectorAll('.msg-attachments img').length === 2", "sent with words")
    choose(room, "#attach-btn", files / "blue.png")
    soon(room, f"{WAITING}.length === 1", "one more")
    click(room, "#send")
    soon(room, "document.querySelectorAll('.msg-attachments img').length === 3 && [...document.querySelectorAll('.msg-attachments img')].every(i => i.naturalWidth)", "three pictures in the chat")

    # --- the viewer ---
    click(room, ".msg-attachments img[alt='green.png']")
    counter(room, "2 / 3", "the second picture opens")
    key(room, "ArrowRight")
    counter(room, "3 / 3", "right")
    check("nothing after the last", room.js(f"!!{one('.modal-prev')} && !{one('.modal-next')}"))
    key(room, "ArrowRight")
    counter(room, "3 / 3", "right again stays")
    click(room, ".modal-prev")
    click(room, ".modal-prev")
    counter(room, "1 / 3", "the arrows go back")
    key(room, "ArrowLeft")
    counter(room, "1 / 3", "left of the first stays")
    click(room, VIEWER + " img")
    check("a click on the picture keeps it open", room.js(SHOWN) == ["1 / 3", True])
    click(room, ".modal-next")
    counter(room, "2 / 3", "and forward")
    room.resize(375, 740)
    fits(room, "#image-modal, #image-modal > *", "the viewer fits a phone")
    mouse(room, "mousePressed", 180, 30)
    mouse(room, "mouseReleased", 180, 30)
    check("a click beside it closes it", room.js(SHOWN) is None)
    room.resize(1280, 800)
    click(room, "#input")
    write(room, "ab")
    key(room, "ArrowLeft")
    write(room, "x")
    check("the arrow keys belong to the text box again", room.js("document.querySelector('#input').value") == "axb", room.js("document.querySelector('#input').value"))
    write(room, "", over=True)

    # --- downloads ---
    room.js("""window.__saved = []; const real = HTMLAnchorElement.prototype.click;
        HTMLAnchorElement.prototype.click = function () { if (this.download) fetch(this.href).then(r => r.text()).then(t => __saved.push([this.download, t])); else real.call(this); }""")
    click(room, ".msg-attachments .file-attachment")
    soon(room, "JSON.stringify(__saved) === '[[\"plan.txt\",\"the plan\"]]'", "a file is saved under its own name")
    with Answer(room, "*/uploads/*", 404, {"error": "not found"}) as server:
        click(room, ".msg-attachments .file-attachment")
        server.serve()
        soon(room, "__alerts.length === 1", "a file that is gone is said")
    check("in words, and it can be asked again", room.js("[__alerts[0], document.querySelector('.msg-attachments .file-attachment').hasAttribute('aria-busy')]") == ["Download failed. Refresh the page and try again.", False])

    # --- a picture of a joined channel whose file its host no longer has ---
    # (shared_channels.py and shared_live.py show the ones that can be had)
    room.js("""appendMessage({id: 900, type: 'chat', sender: 'codex', text: 'gone', channel: 'general', timestamp: Date.now() / 1000,
        attachments: [{kind: 'image', name: 'gone.png', url: '/api/shared/shared-0123456789abcdef/files/none'}]})""")
    GONE = "#message-900 .msg-attachments img"
    soon(room, f"document.querySelector('{GONE}').title === 'gone.png: can’t be shown right now. Click to try again.'", "a picture that cannot be had says so")
    click(room, GONE)
    time.sleep(.3)
    check("no empty viewer opens for it", room.js(SHOWN) is None, room.js(SHOWN))
    click(room, ".msg-attachments img[alt='blue.png']")
    counter(room, "3 / 3", "the viewer shows only pictures that can be shown")
    key(room, "ArrowRight")
    counter(room, "3 / 3", "and never an empty one")
    key(room, "Escape")
    check("no page errors, nothing ran from a name", room.js("[__errors, window.__ran ?? null]") == [[], None], room.js("__errors"))
finish("pictures")
