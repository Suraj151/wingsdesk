"""A lost first answer is asked for again. The server stops: the page says so, and after half a minute what to do. Unsent text stays.
Run: ../../.tools/desktop-qt/bin/python connection_lost.py"""
from live_harness import LiveRoom


def main():
    with LiveRoom() as room:  # the page asks once, at its start, whether this computer can host shared channels
        room.call("Page.addScriptToEvaluateOnNewDocument", source="""localStorage.setItem('help_seen', '1'); window.lost = 0; const real = window.fetch;
            window.fetch = (url, ...more) => /\\/api\\/(sharing|shared)$/.test(String(url).split('?')[0]) && performance.now() < 2500
                ? (lost++, Promise.reject(new TypeError('lost'))) : real(url, ...more);""")
        room.open_page()
        room.wait("ws?.readyState === 1 && !historyLoading", "connected")
        room.wait("window.Shared.canHost()", "the question is asked again", 200)
        room.wait("""(() => { document.querySelector('#channel-add-menu')?.remove();
            [...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click();
            return document.querySelectorAll('#channel-add-menu button').length === 3; })()""", "hosting and joining are both offered")
        assert room.js("lost") > 0
        # Two questions at once, the later one answered first: the older answer changes nothing.
        room.js("""window.held = []; const before = window.fetch;
            window.fetch = (url, ...more) => String(url).split('?')[0].endsWith('/api/sharing') ? new Promise(done => held.push(done)) : before(url, ...more);
            window.give = (n, status) => held[n](new Response(JSON.stringify(status === 200 ? {channels: []} : {error: 'no'}), {status, headers: {'Content-Type': 'application/json'}}));
            window.later = () => new Promise(done => setTimeout(() => done(1), 100)); 1""")
        for first, old, new, can in ((0, 404, 200, True), (2, 200, 404, False)):
            room.js("Shared.refresh(); Shared.refresh(); 1")
            room.wait(f"held.length === {first + 2}", "two questions are open")
            room.js(f"give({first + 1}, {new}); later()")
            assert room.js("Shared.canHost()") is can, "the newer answer counts"
            room.js(f"give({first}, {old}); later()")
            assert room.js("Shared.canHost()") is can, "the older answer comes late and changes nothing"
    with LiveRoom() as room:
        room.open_page()
        room.wait("ws?.readyState === 1 && !historyLoading", "connected")
        room.js("document.querySelector('#input').value = 'not sent yet'")
        notice = "document.querySelector('#connection-notice')"
        assert room.js(f"{notice}.hidden")
        room.server.kill()
        room.wait(f"!{notice}.hidden && {notice}.textContent.startsWith('Connection lost. Trying')", "the page says it", 200)
        room.js("(() => { const now = Date.now; Date.now = () => now() + 31000; })()")
        room.wait(f"{notice}.textContent.includes('Restart Server')", "after half a minute: what to do", 200)
        assert room.js("document.querySelector('#input').value") == "not sent yet"
    print("connection_lost: all passed")


if __name__ == "__main__":
    main()
