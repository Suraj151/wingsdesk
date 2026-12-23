"""Work that must stay small in a long chat, on a throwaway server (live_harness). Counts, not times.

Switching channels moves only the rows it shows, a message elsewhere changes one unread count, and the page's
socket is not compressed. Run: ../../.tools/desktop-qt/bin/python speed.py"""
from live_harness import LiveRoom

IDS = "[...(undrawnMessages.get(activeChannel) || []), ...messageRows().filter(e => e.matches('.message') && isActiveRow(e)).map(e => ({id: +e.dataset.id}))].map(m => m.id)"
SHOWN = "[...document.querySelectorAll('#messages > .message')].filter(e => e.offsetHeight).length"


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def main():
    with LiveRoom() as room:
        room.call("Page.addScriptToEvaluateOnNewDocument", source="""localStorage.setItem('help_seen', '1');
            window.errors = []; addEventListener('error', e => errors.push(e.message));""")
        room.open_page()
        room.wait("!historyLoading", "history")
        check("no compression between the page and its own computer", room.js("ws.extensions") == "")

        # 3000 saved messages. #side has every tenth one, #rare three near the start.
        room.js("""channelList = ['general', 'side', 'rare']; renderChannelTabs();
            historyLoading = firstHistory = true; historyReceived = false;
            handleServerEvent({type: 'history', messages: Array.from({length: 3000}, (_, i) => ({
                id: 1000 + i, channel: i % 10 === 0 ? 'side' : i < 40 && i % 13 === 1 ? 'rare' : 'general', type: 'chat',
                sender: 'test', time: '12:00', timestamp: 1700000000 + i * 3000, text: 'row ' + i, reply_to: i === 2991 ? 1003 : undefined}))});
            parkedMessages.replaceChildren(); document.querySelector('#messages').replaceChildren(); lastMessageDates = {};
            window.early = new Promise(done => { const look = setInterval(() => {
                const last = document.querySelector('#message-3999');
                if (!historyLoading || last?.offsetHeight) { clearInterval(look); done([historyLoading, messageRows().length, document.querySelector('#message-3991 .reply-quote')?.textContent]); }
            }, 1); });
            handleServerEvent({type: 'history_complete'});""")
        loading, drawn, quote = room.js("early")
        check("only the newest messages are drawn", drawn < 400, (loading, drawn))
        check("with the quote of an older message", "row 3" in (quote or ""), quote)
        room.wait("!historyLoading && undrawnMessages.size > 0", "history drawn")
        # Measure switching to the newest rows in channels already read. Unread channels
        # open at the first unread message instead (covered by unread_start.py).
        room.js("ReadMarks.read('side'); ReadMarks.read('rare')")
        for channel in ("side", "general", "rare", "side", "general"):
            room.js(f"switchChannel('{channel}')")
            shown, moved = room.js(SHOWN), room.js("document.querySelector('#messages').childElementCount")
            check(f"#{channel} shows its newest rows", shown == 3 if channel == "rare" else 80 <= shown <= 180, shown)
            check(f"#{channel} leaves other channels' rows parked", moved < 900, moved)
            ids = room.js(IDS)
            check(f"#{channel} keeps every message in order", ids == sorted(ids) and len(ids) == {"side": 300, "rare": 3, "general": 2697}[channel], len(ids))

        # Everything older can still be reached by scrolling up.
        room.js("switchChannel('side')")
        room.js("new Promise(done => setTimeout(done, 300))")  # nobody scrolls in the very frame of a switch
        room.js("""{ const t = document.querySelector('#timeline'); t.dispatchEvent(new WheelEvent('wheel', {deltaY: -100}));
            window.first = document.querySelector('#message-2000'); t.scrollTo({top: 0, behavior: 'instant'}); }""")
        for _ in range(8):  # each scroll to the top brings the next older ones
            if room.js(SHOWN) == 300:
                break
            room.js("new Promise(done => setTimeout(done, 400))")
            room.js("{ const t = document.querySelector('#timeline'); t.dispatchEvent(new WheelEvent('wheel', {deltaY: -100})); t.scrollTo({top: 0, behavior: 'instant'}); }")
        room.wait(SHOWN + " === 300", "older messages of #side")
        check("scrolling up brings the rest", True)
        room.js("switchChannel('general'); scrollToMessage(1041)")
        room.wait("(() => { const r = document.querySelector('#message-1041').getBoundingClientRect(); return r.height > 0 && r.top >= 0 && r.bottom <= innerHeight; })()", "jump")
        check("a jump to an old message shows it", True)

        # Messages in other channels.
        room.js("""soundEnabled = true; window.built = 0;
            new MutationObserver(r => { built += r.filter(x => x.target.id === 'channel-tabs' || x.target.id === 'channel-sidebar-list').length; })
                .observe(document.body, {childList: true, subtree: true});
            for (let i = 0; i < 120; i++) handleServerEvent({type: 'message', data: {id: 9000 + i, channel: 'side', type: 'chat',
                sender: 'test', time: '12:00', timestamp: 1800000000, text: 'news'}});""")
        counts = room.js("[...document.querySelectorAll('[data-channel=side] > .channel-unread-dot, [data-channel=side] > .channel-sidebar-row-unread')].map(e => e.textContent + '|' + e.nextElementSibling.className)")
        check("unread counts in both lists", sorted(counts) == ["99+|channel-sidebar-row-actions", "99+|channel-tab-actions"], counts)
        check("unread counts change without building the lists again", room.js("built") == 0, room.js("built"))
        room.js("switchChannel('side')")
        check("opening the channel clears its count", not room.js("document.querySelectorAll('.channel-unread-dot, .channel-sidebar-row-unread').length"))

        # A switch draws the rows of two channels, and they look as if the whole lists had been drawn.
        room.js("""channelList = ['general', ...Array.from({length: 120}, (_, i) => 'room-' + i), 'side', 'rare']; channelUnread['room-7'] = 3; renderChannelTabs();
            window.lists = () => ['channel-tabs', 'channel-sidebar-list'].map(id => document.getElementById(id).innerHTML);
            window.sameAsWhole = () => { const now = lists(); renderChannelTabs(); return JSON.stringify(now) === JSON.stringify(lists()); };
            window.kept = [...document.querySelectorAll('[data-channel=room-50]')];""")
        for step in ("switchChannel('room-7')", "document.querySelector('#input').value = 'a draft'; switchChannel('room-8')", "switchChannel('room-7')",
                     "document.querySelector('#input').value = ''; switchChannel('side')", "_showSidebarRenameDialog('room-9'); switchChannel('room-9')", "switchChannel('general')"):
            same, kept = room.js(f"(() => {{ {step}; const stayed = kept.every(e => e.isConnected); const same = sameAsWhole(); kept = [...document.querySelectorAll('[data-channel=room-50]')]; return [same, stayed]; }})()")
            check("lists are right after: " + step, same)
            check("the other rows were left alone", kept and room.js("kept.length") == 2, step)
        room.js("channelList = channelList.filter(c => c !== 'room-3'); switchChannel('rare')")
        check("lists that were out of date are drawn as a whole", room.js("!document.querySelector('[data-channel=room-3]') && sameAsWhole()"))
        check("no page errors", not room.js("errors"), room.js("errors"))


if __name__ == "__main__":
    main()
