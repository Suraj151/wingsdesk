"""Dismiss on a session suggestion is sent once for a double click, and the button is usable again after the answer.

Run: ../../.tools/desktop-qt/bin/python session_dismiss_once.py
"""
from live_harness import LiveRoom
from page_tools import check, finish, ready, soon

with LiveRoom() as room:
    room.register("codex")
    ready(room)
    room.js("""window.__demotes = 0; const real = window.fetch;
        window.fetch = (url, init) => String(url).includes('/demote')
            ? (window.__demotes++, new Promise(r => setTimeout(() => r(new Response('{}', {status: 200})), 300))) : real(url, init);
        const b = document.createElement('button'); b.id = 'dd-test'; b.className = 'proposal-dismiss'; b.textContent = 'Dismiss';
        b.setAttribute('onclick', 'dismissDraft(7, this)'); document.body.append(b);
        b.click(); b.click();""")
    check("a double click on Dismiss sends one request", room.js("__demotes") == 1, room.js("__demotes"))
    check("the button is busy while the answer is awaited", room.js("document.querySelector('#dd-test').disabled"))
    soon(room, "!document.querySelector('#dd-test').disabled", "the button is usable again after the answer")
    room.js("document.querySelector('#dd-test').click()")
    check("a later click sends again", room.js("__demotes") == 2, room.js("__demotes"))
finish("session dismiss once")
