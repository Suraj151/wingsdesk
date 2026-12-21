"""Next batch regression. Keep keyboard focus on channel actions during a redraw."""
from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom() as room:
    Desk(room).open()
    from page_tools import settled
    settled(room)
    room.js("""window.channelList.push('probe1948'); renderChannelTabs();
        document.querySelector('#channel-sidebar-list [data-channel="probe1948"]').focus()""")
    failures = []
    for title in ("Rename", "Delete"):
        room.js("""document.querySelector('#channel-sidebar-list [data-channel="probe1948"]').focus()""")
        for _ in range(1 if title == "Rename" else 2):
            for kind in ("rawKeyDown", "keyUp"):
                room.call("Input.dispatchKeyEvent", type=kind, key="Tab", code="Tab", windowsVirtualKeyCode=9)
        assert room.js("document.activeElement.title") == title, room.js("document.activeElement.outerHTML.slice(0,120)")
        retained = room.js("""(() => {
            const button = document.activeElement;
            window.channelUnread.probe1948 = (window.channelUnread.probe1948 || 0) + 1;
            redrawChannelRows('probe1948');
            return button.isConnected && document.activeElement === button;
        })()""")
        if not retained:
            failures.append(title)
            print("lost",title)
    assert not failures, f"Lost focus on {failures}"
