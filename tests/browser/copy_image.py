"""Copy image: the button on a picture, the one in the viewer and the right-click menu, with a real clipboard.

Run: ../../.tools/desktop-qt/bin/python copy_image.py
"""
import base64
import os

os.environ.pop("DISPLAY", None)  # never the clipboard of the person at this computer
os.environ.pop("WAYLAND_DISPLAY", None)

from live_harness import LiveRoom
from page_tools import (Answer, api, check, choose, click, finish, fits, key, mouse, picture, place, ready, says, soon,
                        toasts, write)

BUTTON = ".msg-picture:has(img[alt='%s']) .picture-copy"
IMAGE = ".msg-attachments img[alt='%s']"
MENU = ".picture-menu [role=menuitem]"
VIEWER = "!!document.querySelector('#image-modal')?.checkVisibility()"
# What is on the clipboard: its kinds, the size and the colour in the middle.
HELD = """(async () => { const [i] = await navigator.clipboard.read(); if (!i) return null;
    const b = await createImageBitmap(await i.getType('image/png')), c = new OffscreenCanvas(b.width, b.height), g = c.getContext('2d');
    g.drawImage(b, 0, 0); return [i.types, b.width, b.height, [...g.getImageData(b.width / 2, b.height / 2, 1, 1).data]]; })()"""


def gif():
    """Two frames, 100 x 80: red, then blue."""
    def frame(colour):
        codes, bits, held, out = [], 0, 0, bytearray()
        for _ in range(100 * 80):
            codes += [4, colour]  # clear before every pixel, so a code is always 3 bits wide
        for code in codes + [5]:
            held |= code << bits
            bits += 3
            while bits >= 8:
                out.append(held & 255)
                held, bits = held >> 8, bits - 8
        out.append(held & 255)
        blocks = b"".join(bytes([len(out[i:i + 255])]) + out[i:i + 255] for i in range(0, len(out), 255))
        return b"\x21\xf9\x04\x04\x05\x00\x00\x00\x2c\0\0\0\0\x64\0\x50\0\0\x02" + blocks + b"\0"
    return (b"GIF89a\x64\0\x50\0\x91\0\0" + bytes([0, 0, 0, 255, 0, 0, 0, 0, 255, 0, 0, 0])
            + b"\x21\xff\x0bNETSCAPE2.0\x03\x01\0\0\0" + frame(1) + frame(2) + b";")


def right_click(page, selector, modifiers=0):
    x, y = place(page, selector)
    for kind in ("mousePressed", "mouseReleased"):
        page.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="right", clickCount=1, modifiers=modifiers)


def clear(page):
    page.js("document.querySelectorAll('.toast').forEach(t => t.remove()); navigator.clipboard.writeText('old')")


def copied(page, what, size, colour):
    says(page, "Image copied", f"{what}: it is said")
    types, *got, seen = page.js(HELD)
    check(f"{what}: the picture itself is on the clipboard", types == ["image/png"] and got == list(size)
          and all(abs(a - b) < 6 for a, b in zip(seen, (*colour, 255))), (types, got, seen))


with LiveRoom() as room:
    ready(room)
    room.js("window.__errors = []; addEventListener('error', e => __errors.push(e.message)); addEventListener('unhandledrejection', e => __errors.push(String(e.reason)))")
    allow = ["clipboardReadWrite", "clipboardSanitizedWrite"]
    room.call("Browser.grantPermissions", permissions=allow)
    files = room.tmp / "pick"
    files.mkdir()
    (files / "small.png").write_bytes(picture((200, 0, 0)))
    (files / "photo.jpg").write_bytes(base64.b64decode(room.js("""(() => { const c = document.createElement('canvas'), g = c.getContext('2d');
        c.width = 200; c.height = 120; g.fillStyle = 'rgb(0,200,0)'; g.fillRect(0, 0, 200, 120); return c.toDataURL('image/jpeg', 1).split(',')[1]; })()""")))
    (files / "moving.gif").write_bytes(gif())
    (files / "drawing.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="120" height="90"><rect width="120" height="90" fill="rgb(0,0,200)"/></svg>')
    (files / "plan.txt").write_text("the plan")
    KINDS = {"small.png": ((40, 30), (200, 0, 0)), "photo.jpg": ((200, 120), (0, 200, 0)),
             "moving.gif": ((100, 80), (255, 0, 0)), "drawing.svg": ((120, 90), (0, 0, 200))}
    choose(room, "#attach-btn", *(files / n for n in KINDS), files / "plan.txt")
    soon(room, "document.querySelectorAll('#attachments .attachment-preview').length === 5", "five files wait")
    click(room, "#send")
    soon(room, "[...document.querySelectorAll('.msg-attachments img')].filter(i => i.naturalWidth).length === 4", "four pictures in the chat")

    # --- the button on a picture ---
    check("one named button on each picture, none on a file", room.js("[...document.querySelectorAll('.picture-copy')].map(b => b.getAttribute('aria-label')).join()") == ",".join(["Copy image"] * 4))
    for name, (size, colour) in KINDS.items():
        clear(room)
        click(room, BUTTON % name)
        copied(room, name, size, colour)
    check("the viewer stayed closed", not room.js(VIEWER))
    clear(room)
    room.js(f"document.querySelector({BUTTON % 'photo.jpg'!r}).focus()".replace('\\"', '"'))
    key(room, "Enter")
    copied(room, "Enter on the button", *KINDS["photo.jpg"])
    clear(room)
    key(room, " ")
    copied(room, "Space on the button", *KINDS["photo.jpg"])

    # --- the right-click menu ---
    clear(room)
    right_click(room, IMAGE % "drawing.svg")
    check("a menu with one entry that has the focus", room.js("[document.activeElement.textContent, document.querySelectorAll('.picture-menu button').length]") == ["Copy image", 1])
    key(room, "Enter")
    copied(room, "right-click menu by keyboard", *KINDS["drawing.svg"])
    clear(room)
    right_click(room, IMAGE % "photo.jpg")
    click(room, MENU)
    copied(room, "right-click menu by mouse", *KINDS["photo.jpg"])
    right_click(room, IMAGE % "photo.jpg")
    click(room, "#input")
    check("a click elsewhere closes the menu", not room.js("!!document.querySelector('.picture-menu')"))
    right_click(room, IMAGE % "photo.jpg", modifiers=8)
    check("Shift leaves the browser its own menu", not room.js("!!document.querySelector('.picture-menu')"))
    key(room, "Escape")

    # --- the viewer ---
    click(room, IMAGE % "small.png")
    soon(room, VIEWER, "a click on a very small picture still opens it")
    clear(room)
    click(room, ".modal-copy")
    copied(room, "viewer button", *KINDS["small.png"])
    key(room, "ArrowRight")
    clear(room)
    click(room, "#image-modal img")
    for _ in range(4):
        key(room, "Tab")
        if room.js("document.activeElement.matches('.modal-copy')"):
            break
    check("Tab reaches the button of the viewer", room.js("document.activeElement.matches('.modal-copy')"), room.js("document.activeElement.outerHTML.slice(0, 80)"))
    key(room, "Enter")
    copied(room, "viewer by keyboard, next picture", *KINDS["photo.jpg"])
    clear(room)
    right_click(room, "#image-modal img")
    key(room, "Escape")
    check("Escape closes the menu and not the viewer", room.js(f"[!!document.querySelector('.picture-menu'), {VIEWER}]") == [False, True])
    right_click(room, "#image-modal img")
    click(room, MENU)
    copied(room, "right-click in the viewer", *KINDS["photo.jpg"])
    check("the viewer is still open", room.js(VIEWER))
    room.resize(375, 740)
    fits(room, "#image-modal, #image-modal > *", "the viewer fits a phone")
    check("its buttons do not lie on each other", room.js("document.querySelector('.modal-copy').getBoundingClientRect().right <= document.querySelector('.modal-x').getBoundingClientRect().left"))
    room.resize(1280, 800)
    if os.environ.get("WD_SHOT"):
        for name in ("viewer", "chat"):
            with open(os.path.join(os.environ["WD_SHOT"], name + ".png"), "wb") as out:
                out.write(base64.b64decode(room.call("Page.captureScreenshot")["data"]))
            key(room, "Escape")
    key(room, "Escape")
    check("Escape then closes the viewer", not room.js(VIEWER))

    # --- a picture in a job's thread ---
    photo = room.js("document.querySelector(\".msg-attachments img[alt='photo.jpg']\").getAttribute('src')")
    job = api(room, "/api/jobs", {"title": "Pictures", "channel": "general", "created_by": "user"})["id"]
    api(room, f"/api/jobs/{job}/messages", {"text": "", "sender": "user", "attachments": [{"kind": "image", "name": "injob.jpg", "url": photo}, {"kind": "file", "name": "plan.txt", "url": "/uploads/none.txt"}]})
    room.js(f"openJobFromBreadcrumb({job}, true)")
    JOB = ".job-msg-attachments"
    soon(room, f"document.querySelector('{JOB} img')?.naturalWidth === 200", "the job shows its picture")
    check("the same named button on it, none on the file", room.js(f"[...document.querySelectorAll('{JOB} .picture-copy')].map(b => b.getAttribute('aria-label')).join()") == "Copy image")
    check("the button lies on the picture's corner", room.js(f"(() => {{ const p = document.querySelector('{JOB} img').getBoundingClientRect(), b = document.querySelector('{JOB} .picture-copy').getBoundingClientRect(); return b.left > p.left && b.right <= p.right && b.top >= p.top && b.bottom < p.bottom; }})()"))
    clear(room)
    click(room, JOB + " .picture-copy")
    copied(room, "job picture, button", *KINDS["photo.jpg"])
    check("the viewer stayed closed for a job too", not room.js(VIEWER))
    clear(room)
    room.js(f"document.querySelector('{JOB} .picture-copy').focus()")
    key(room, "Enter")
    copied(room, "job picture, Enter", *KINDS["photo.jpg"])
    clear(room)
    right_click(room, JOB + " img")
    click(room, MENU)
    copied(room, "job picture, right-click", *KINDS["photo.jpg"])
    if os.environ.get("WD_SHOT"):
        with open(os.path.join(os.environ["WD_SHOT"], "job.png"), "wb") as out:
            out.write(base64.b64decode(room.call("Page.captureScreenshot")["data"]))
    click(room, JOB + " img", at=.2)
    soon(room, VIEWER, "the job picture opens in the viewer")
    clear(room)
    click(room, ".modal-copy")
    copied(room, "job picture, viewer", *KINDS["photo.jpg"])
    key(room, "Escape")
    check("Escape closes only the viewer", not room.js(VIEWER) and room.js(f"document.querySelector('{JOB}').checkVisibility()"))

    # --- when it cannot be done, it is said ---
    clear(room)
    with Answer(room, "*/uploads/*", 404, {"error": "not found"}) as server:
        click(room, BUTTON % "photo.jpg")
        server.serve()
        says(room, "Copy failed. The picture could not be loaded.", "a picture that is gone is said")
    check("and not called copied", "Image copied" not in toasts(room), toasts(room))
    with Answer(room, "*/uploads/*", hold=True) as server:
        clear(room)
        click(room, BUTTON % "photo.jpg")
        held = server.serve()
        check("nothing is claimed while the picture loads", toasts(room) == [], toasts(room))
        room.call("Fetch.continueRequest", requestId=held)
        copied(room, "a slow picture", *KINDS["photo.jpg"])
    clear(room)
    room.js("""appendMessage({id: 900, type: 'chat', sender: 'codex', text: 'gone', channel: 'general', timestamp: Date.now() / 1000,
        attachments: [{kind: 'image', name: 'gone.png', url: '/api/shared/shared-0123456789abcdef/files/none'}]})""")
    click(room, BUTTON % "gone.png")
    says(room, "Copy failed. The picture could not be loaded.", "a team picture that cannot be had is said")
    room.call("Browser.resetPermissions")
    for name in ("clipboard-write", "clipboard-read"):
        room.call("Browser.setPermission", permission={"name": name, **({"allowWithoutSanitization": False} if name == "clipboard-write" else {})}, setting="denied")
    room.js("document.querySelectorAll('.toast').forEach(t => t.remove())")
    click(room, BUTTON % "photo.jpg")
    says(room, "Copy failed. This window is not allowed to copy pictures.", "a refused clipboard is said")
    room.js("document.querySelectorAll('.toast').forEach(t => t.remove()); Object.defineProperty(navigator, 'clipboard', {configurable: true, value: undefined})")
    click(room, BUTTON % "photo.jpg")
    says(room, "Copy failed. This window is not allowed to copy pictures.", "a page without a clipboard is said")
    check("no page errors", room.js("__errors") == [], room.js("__errors"))
finish("copy_image")
