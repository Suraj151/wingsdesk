"""Removed while the own computer was away, and the host can't be reached to ask: the page says so and offers the way out.
Run: ../../.tools/desktop-qt/bin/python shared_way_out.py"""
import json

from live_harness import LiveRoom

KEY = "shared-0123456789abcdef"


def main():
    with LiveRoom() as room:
        room.open_page()
        room.js("localStorage.setItem('help_seen','1'); window.closeHelp?.(); 1")
        room.wait("ws?.readyState === 1 && !historyLoading", "connected")
        channel = dict(key=KEY, channel="design", owner="Asha", me=dict(member_id="b" * 32, name="Ben"), status="live", members=[
            dict(member_id="owner", name="Asha", role="owner", agents=[]), dict(member_id="b" * 32, name="Ben", role="member", agents=[])])

        def tips(words):
            """The heading and the row in the list say the same, with the owner's name."""
            said = room.js("""[...document.querySelectorAll('[title^="#design · "]')].map(e => e.title)""")
            assert len(said) >= 2 and set(said) == {f"#design · {words}"}, said

        def now(**more):
            room.js(f"handleServerEvent({json.dumps(dict(type='shared_channels', channels=[dict(channel, **more)]))}); 1")
        now()
        room.js(f"switchChannel('{KEY}'); 1")
        for unsure, words in ((True, "said that you are no member"), (False, "whether you are still in this channel")):
            now()
            now(status="offline", unsure=unsure)
            room.wait("document.querySelector('#shared-note').checkVisibility({visibilityProperty: true})", "said")
            assert room.js("document.querySelector('#shared-forget').hidden"), "not for a short break"
            room.js("Date.before ??= Date.now; Date.now = () => Date.before() + 61000; 1")
            now(status="offline", unsure=unsure)
            assert words in room.js("document.querySelector('#shared-note').innerText"), room.js("document.querySelector('#shared-note').innerText")
            assert room.js("document.querySelector('#shared-forget').checkVisibility({visibilityProperty: true})") and room.js("document.querySelector('#shared-forget').textContent") == "Leave channel"
            room.js("document.querySelector('#shared-forget').click(); 1")
            room.wait("[...document.querySelectorAll('#members-dialog button')].some(b => b.textContent === 'Leave channel')", "asks first")
            room.js("document.querySelector('#members-dialog').close(); Date.now = Date.before; 1")
        now(status="removed", deleted=True)
        room.wait("document.querySelector('#shared-note').innerText.includes('Asha deleted this channel')", "says who deleted it")
        assert "· deleted" in room.js("document.querySelector('.tab-host')?.closest('button, li, div').innerText"), "marked in the list"
        tips("Deleted by Asha")
        assert room.js("document.querySelector('#input').disabled"), "nothing can be written"
        now(status="removed")
        room.wait("document.querySelector('#shared-note').innerText.includes('Access ended by Asha')", "removed is not deleted")
        tips("Access ended by Asha")
        assert room.js("document.querySelector('#shared-forget').textContent") == "Remove from my list"
    print("shared_way_out: all passed")


if __name__ == "__main__":
    main()
