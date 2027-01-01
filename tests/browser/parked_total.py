"""Many busy channels keep a bounded number of chat rows together, and a channel that was let go shows every message again.

Eight channels get 300 messages each (2,400). All parked rows together stay at 1,200 plus the open channel's spare;
the channel opened longest ago is let go first. A person who goes back to a channel that was let go sees the
message they had scrolled to, or the first one that came while they were away, keeps what they were writing and the
answer they were quoting, and scrolling to the top shows every message once.
Run: ../../.tools/desktop-qt/bin/python parked_total.py
"""
import time

from live_harness import LiveRoom
from parked_cap import check, scroll_to_top, send

# The number in the text of the message at the top of the view.
TOP = """(() => { const top = document.getElementById('timeline').getBoundingClientRect().top;
    const row = [...document.querySelectorAll('#messages > .message')].find(e => e.offsetParent && e.getBoundingClientRect().bottom > top + 2);
    return row && Number(row.textContent.match(/note (\\d+) of/)?.[1]); })()"""

PARKED = "parkedMessages.querySelectorAll(':scope > .message').length"
OF = "parkedMessages.querySelectorAll(':scope > .message[data-channel=%s]').length"


def main():
    with LiveRoom() as room:
        room.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        room.open_page()
        room.wait("!historyLoading", "history")
        agent = room.register("claude")
        names = [f"busy{k}" for k in range(8)]
        for name in names:
            room.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
            room.wait(f"channelList.includes('{name}')", name)
        first_name, second = names[0], names[1]

        def open_and_fill(name, count):
            room.js(f"switchChannel('{name}')")
            time.sleep(.3)
            send(room, agent, name, count)
            room.wait(f"document.querySelector('#messages').textContent.includes('of {name}')", "live rows")
            time.sleep(1)

        # The first channel is left while reading far up, with words in the box and an answer quoted.
        open_and_fill(first_name, 300)
        room.js("""(() => { const row = messageRows().find(e => e.textContent.includes('note 60 of busy0'));
            scrollToMessage(row.dataset.id, true); })()""")
        time.sleep(1)
        room.js("const i = document.getElementById('input'); i.value = 'half written'; i.dispatchEvent(new Event('input'))")
        room.js("""startReply(Number(messageRows().find(e => e.textContent.includes('note 60 of busy0')).dataset.id))""")
        place = room.js(TOP)
        check("reading far up before leaving", 30 < place < 90, place)
        # The second one gets 150 messages while nobody looks.
        open_and_fill(second, 100)
        open_and_fill(names[2], 300)
        send(room, agent, second, 150, 100)
        for name in names[3:]:
            open_and_fill(name, 300)
        time.sleep(2)
        parked, first, last = room.js(PARKED), room.js(OF % names[0]), room.js(OF % names[-2])
        check("all channels together are bounded", parked <= 1300, (parked, first, last))
        check("the channel opened longest ago was let go first", first < last, (first, last))
        gone = "messageRows().filter(e => e.textContent.includes('note %d of %s')).length"
        check("the place that was left is no longer on the page", room.js(gone % (60, first_name)) == 0)
        room.js(f"switchChannel('{first_name}')")
        time.sleep(2)
        check("back at the same place", abs(room.js(TOP) - place) <= 1, (room.js(TOP), place))
        check("what was being written is still there", room.js("document.getElementById('input').value") == "half written")
        check("the quoted answer is still there", "note 60 of busy0" in room.js("document.getElementById('reply-preview').textContent"))
        room.js(f"switchChannel('{second}')")
        time.sleep(2)
        check("at the first message that came while away", abs(room.js(TOP) - 100) <= 3, room.js(TOP))
        room.js(f"switchChannel('{first_name}')")
        time.sleep(1)
        room.js("document.getElementById('scroll-anchor').click()")
        room.wait("autoScroll && !newerPages.has(activeChannel)", "the newest messages again")
        found = scroll_to_top(room, names[0], 300)
        check("every message of it is there once", sorted(found) == list(range(300)), (len(found), len(set(found))))


if __name__ == "__main__":
    main()
