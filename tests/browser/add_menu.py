"""The "+" menu while the page still asks what can be shared: it opens at once, a private channel can always be made, and the
other entries come, or go, with their answers. Run: ../../.tools/desktop-qt/bin/python add_menu.py"""
from live_harness import LiveRoom
from page_tools import click

HOLD = """localStorage.setItem('help_seen', '1'); window.held = {}; const real = window.fetch;
    window.fetch = (url, ...more) => { const name = String(url).split('?')[0].match(/\\/api\\/(sharing|shared)$/)?.[1];
        return name && !window.free ? new Promise(done => { (held[name] ||= []).push(done); }) : real(url, ...more); };
    window.answer = (name, status) => { for (const done of held[name].splice(0)) done(new Response(JSON.stringify(status === 200 ? {channels: []} : {error: 'no'}),
        {status, headers: {'Content-Type': 'application/json'}})); return new Promise(r => setTimeout(() => r(1), 80)); };"""
PLUS = "[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))"
SEEN = "[...document.querySelectorAll('#channel-add-menu button')].map(b => [b.querySelector('span').textContent, b.ariaDisabled === 'true' ? 'waits' : 'ready'])"
NEW, JOIN, SHARE = "New channel", "Join a team channel", "New team channel"


def opened(room):
    room.js(f"{PLUS}.click()")
    return [tuple(x) for x in room.js(SEEN)]


def seen(room):
    return [tuple(x) for x in room.js(SEEN)]


def fresh(room):
    room.call("Page.addScriptToEvaluateOnNewDocument", source=HOLD)
    room.open_page()
    room.wait("ws?.readyState === 1 && !historyLoading && held.sharing?.length && held.shared?.length", "both questions are open")


def private_form(room):
    return room.js("[...document.querySelectorAll('input')].some(e => e.checkVisibility({visibilityProperty: true}) && /channel/i.test(e.placeholder + e.ariaLabel + e.id + e.className))")


def main():
    with LiveRoom() as room:  # before either answer
        fresh(room)
        assert opened(room) == [(NEW, "ready"), (JOIN, "waits"), (SHARE, "waits")], seen(room)
        assert not private_form(room), "the menu, not the form"
        room.js("document.querySelectorAll('#channel-add-menu button')[1].click()")
        assert seen(room) and not room.js("!!document.querySelector('dialog[open]')"), "an entry that waits does nothing"
        # The keyboard stays on its entry when the answers come, in this order, with the menu open.
        room.js("document.querySelectorAll('#channel-add-menu button')[1].focus()")
        room.js("answer('shared', 200)")
        assert seen(room) == [(NEW, "ready"), (JOIN, "ready"), (SHARE, "waits")], seen(room)
        assert room.js("document.activeElement.querySelector('span').textContent") == JOIN
        room.js("answer('sharing', 200)")
        assert seen(room) == [(NEW, "ready"), (JOIN, "ready"), (SHARE, "ready")], seen(room)
        click(room, "#channel-add-menu button:nth-child(2)")
        assert room.js("!!document.querySelector('#join-dialog[open]')")
        print("ok: before both answers, after one, after both")
    with LiveRoom() as room:  # a private channel while nothing has answered
        fresh(room)
        opened(room)
        click(room, "#channel-add-menu button:nth-child(1)")
        assert private_form(room) and not seen(room), "a private channel can be made during the delay"
        print("ok: private channel during the delay")
    with LiveRoom() as room:  # one says yes, the other no
        fresh(room)
        opened(room)
        room.js("answer('sharing', 404)")
        assert seen(room) == [(NEW, "ready"), (JOIN, "waits")], seen(room)
        room.js("answer('shared', 200)")
        assert seen(room) == [(NEW, "ready"), (JOIN, "ready")], seen(room)
        print("ok: only joining")
    with LiveRoom() as room:  # both refuse: there is nothing to choose, so the form opens directly
        fresh(room)
        room.js("answer('sharing', 403)")
        room.js("answer('shared', 403)")
        assert opened(room) == [] and private_form(room)
        print("ok: both refuse, the form opens directly")


if __name__ == "__main__":
    main()
    print("add_menu: all passed")
