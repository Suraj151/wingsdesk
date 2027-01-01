"""Somebody reads further up while thousands of messages come: the page keeps only the rows around what is read, as Slack does.

Three readers do the same: of a private channel, the host of a shared channel, and its member on another computer (two real
installations). The number of rows and DOM nodes stays bounded, the row being read stays where it is, the arrow counts what
is new, and every message is there once and in order on the way down and up. Then the ways to a message that was let go:
the arrow, sending, a search hit, an answer's quote, the list of pins, another channel and back, the first unread message;
and what happens to such a message: deleted, reacted to, while its page is on its way, a lost connection, clearing.
Run: ../../.tools/desktop-qt/bin/python scrolled_up.py [--many N]
"""
import json
import re
import sys
import time

from guest_find import fill
from live_harness import Held, LiveRoom
from page_tools import OtherWindow, check, finish, soon
from panel_tools import Agent, Desk

MANY = int(sys.argv[sys.argv.index("--many") + 1]) if "--many" in sys.argv else 2400
OLD = 700
HELP = """window.T = {
  line: document.getElementById('timeline'),
  rows: () => messageRows().filter(e => e.dataset.channel === activeChannel && /^(shared-[0-9a-f]+-)?\\d+$/.test(e.dataset.id || '')),
  note: e => { const m = e.dataset.rawText?.match(/note (\\d+) /); return m ? Number(m[1]) : null; },
  notes: () => T.rows().map(T.note).filter(n => n !== null),
  at() { const top = T.line.getBoundingClientRect().top; const e = T.rows().find(e => e.isConnected && e.offsetHeight && e.getBoundingClientRect().bottom > top + 1);
    return e && [T.note(e), Math.round(e.getBoundingClientRect().top - top)]; },
  end: () => Math.round(T.line.scrollHeight - T.line.scrollTop - T.line.clientHeight),
  row: n => T.rows().find(e => T.note(e) === n),
  seen: n => { const e = T.row(n), v = T.line.getBoundingClientRect(), r = e?.isConnected && e.getBoundingClientRect(); return !!r && r.height > 0 && r.bottom > v.top && r.top < v.bottom; },
  badge: () => Number(document.querySelector('#scroll-anchor .unread-badge').textContent),
  id: {},
}; 0"""


class Reader:
    def __init__(self, name, desk, room, writer, channel, spoken):
        self.name, self.desk, self.room, self.writer, self.channel, self.spoken = name, desk, room, writer, channel, spoken
        self.js = room.js
        self.js(HELP)
        self.count = 0
        room.call("Performance.enable")

    def check(self, what, ok, detail=""):
        check(f"{self.name}: {what}", ok, detail)

    def soon(self, expr, what, seconds=15):
        soon(self.room, expr, f"{self.name}: {what}", seconds)

    def say(self, count):
        for i in range(self.count, self.count + count):
            self.writer.send("message", text=f"note {i} of {self.spoken}\nsecond line", channel=self.spoken)
        self.count += count

    def came(self, before=None):
        """Every message sent so far has reached this page (the server gives them out in order)."""
        self.writer.send("message", text=f"note {self.count} of {self.spoken}", channel=self.spoken)
        self.count += 1
        self.room.wait(f"window.__last >= {self.count - 1}", "all messages reached the page", 2400)

    def nodes(self):
        self.room.call("HeapProfiler.collectGarbage")
        return next(int(m["value"]) for m in self.room.call("Performance.getMetrics")["metrics"] if m["name"] == "Nodes")

    def rows(self):
        return self.js("[T.rows().length, messageRows().length, rowsById.size]")

    def in_order(self, notes, what):
        good = all(b == a + 1 for a, b in zip(notes, notes[1:]))
        self.check(what, good and notes, next(((a, b) for a, b in zip(notes, notes[1:]) if b != a + 1), len(notes)))

    def go(self, note):
        """To an earlier message, as a jump goes there; then a hand on the wheel."""
        self.js(f"scrollToMessage(T.row({note}).dataset.id, true)")
        time.sleep(.4)
        self.js("T.line.dispatchEvent(new WheelEvent('wheel', {deltaY: -20})); T.line.scrollBy({top: -20, behavior: 'instant'})")
        time.sleep(.4)

    def through(self, down, until):
        """Scrolls page by page and gives every note that was on the page, checking that they stay in one piece."""
        seen, most, broken = set(), 0, None
        for _ in range(1500):
            self.js(f"T.line.dispatchEvent(new WheelEvent('wheel', {{deltaY: {300 if down else -300}}})); T.line.scrollBy({{top: {'' if down else '-'}T.line.clientHeight * .9, behavior: 'instant'}})")
            time.sleep(.03)
            notes, total = self.js("[T.notes(), messageRows().length]")
            most = max(most, total)
            broken = broken or next(((a, b) for a, b in zip(notes, notes[1:]) if b != a + 1), None)
            seen.update(notes)
            if self.js(until):
                break
        else:
            self.check("scrolling comes to the end", False, self.js("[T.at(), T.end(), T.notes().at(0), T.notes().at(-1), [...newerPages]]"))
        return seen, most, broken

    def run(self):
        js, check, soon = self.js, self.check, self.soon
        # What reached this page, whether it is drawn or not.
        js("""window.__last = -1; { const own = window.passBy; const note = t => { const m = /^note (\\d+) /.exec(t || ''); if (m) __last = Math.max(__last, +m[1]); };
            const list = document.getElementById('messages'); new MutationObserver(l => l.forEach(r => r.addedNodes.forEach(n => note(n.dataset?.rawText)))).observe(list, {childList: true});
            const old = ws.onmessage; ws.onmessage = e => { old(e); const d = JSON.parse(e.data); if (d.type === 'message') note(d.data.text); if (d.type === 'shared_messages') d.messages.forEach(m => note(m.text)); }; } 0""")
        self.say(OLD)
        self.came()
        soon("autoScroll && T.end() < 60", "follows the newest")
        self.go(300)
        start, place, nodes = self.rows(), js("T.at()"), self.nodes()
        check("reading far up", 280 < place[0] <= 300 and not js("autoScroll"), place)
        js("unreadCount = 0; updateScrollAnchor()")
        moved, most, grown = [], 0, []
        for _ in range(6):
            self.say(MANY // 6)
            self.came()
            time.sleep(.3)
            moved.append(js("T.at()"))
            most = max(most, self.rows()[1])
            grown.append(self.nodes())
        check("the row being read stays where it is", all(m[0] == place[0] and abs(m[1] - place[1]) <= 1 for m in moved), (place, moved))
        check(f"rows are bounded after {MANY} messages", most <= 1400 and self.rows()[2] <= 2000, (start, most, self.rows()))
        check("memory does not grow with them", grown[-1] - grown[1] < 6000, (nodes, grown))
        check("the arrow counts every new message", js("T.badge()") == MANY + 6, js("T.badge()"))
        self.in_order(js("T.notes()"), "what is here is in one piece")

        # Down to the end, by hand.
        first = js("T.at()[0]")
        seen, most, broken = self.through(True, f"T.end() < 60 && T.notes().at(-1) === {self.count - 1}")
        check("on the way down every message comes once and in order", broken is None and seen >= set(range(first, self.count)), (broken, len(seen), self.count))
        check("rows stay bounded on the way down", most <= 1500, most)
        soon("autoScroll && T.end() < 60 && document.getElementById('scroll-anchor').classList.contains('hidden')", "at the end it follows again")
        self.say(3)
        self.came()
        soon(f"T.seen({self.count - 1}) && T.end() < 60", "the next messages are shown at once")
        # All the way up and to the end with the arrow.
        seen, most, broken = self.through(False, "T.notes()[0] === 0 && T.line.scrollTop < 5")
        check("on the way up every message comes once and in order", broken is None and seen == set(range(self.count)), (broken, len(seen), self.count))
        check("rows stay bounded on the way up", most <= 1500, most)
        check("the newest were let go", js("newerPages.has(activeChannel)"))
        js("document.getElementById('scroll-anchor').click()")
        soon(f"T.seen({self.count - 1}) && autoScroll && T.end() < 60", "the arrow goes to the newest message")
        self.in_order(js("T.notes()"), "the newest page is in one piece")
        self.away()
        self.changed()

    def far(self):
        """Reading far up, with the newest messages let go."""
        if self.js("newerPages.has(activeChannel) && T.at()[0] < 1000"):
            return
        self.through(False, "T.notes()[0] < 200 && newerPages.has(activeChannel) && T.at()[0] < 400")

    def away(self):
        js, check, soon = self.js, self.check, self.soon
        ids = self.ids = self.numbers()
        self.far()
        quote = lambda n: json.dumps(str(ids[n]))
        # A jump into what was let go, and back: a search hit, a # link and an answer's quote end in scrollToMessage.
        last = self.count - 1
        js(f"scrollToMessage({quote(last - 300)})")
        soon(f"T.seen({last - 300}) && !autoScroll", "a jump down to a message that was let go")
        self.in_order(js("T.notes()"), "around it nothing is missing")
        js("scrollToMessage(%s)" % quote(5))
        soon("T.seen(5)", "a jump up to one that was let go")
        # The search opens a hit (its own path for private and for shared channels).
        if self.desk:
            js("document.querySelector('#local-search-toggle').click()")
            self.room.wait("!!document.querySelector('#local-search[open] .fb-text')", "search", 400)
            fill(self.desk, ".fb-text", f"note {last - 500} of")
            self.room.wait(f"[...document.querySelectorAll('.fb-row')].some(r => r.innerText.includes('note {last - 500} of'))", "the hit", 600)
            js(f"[...document.querySelectorAll('.fb-row')].find(r => r.innerText.includes('note {last - 500} of')).click()")
            soon(f"!document.querySelector('#local-search[open]') && T.seen({last - 500})", "a search hit that was let go")
        # Sending shows the own message, with the newest around it.
        self.far()
        js(f"(() => {{ const i = document.querySelector('#input'); i.value = 'note {self.count} of {self.spoken}'; i.dispatchEvent(new Event('input')); void sendMessage(); }})()")
        self.count += 1
        soon(f"T.seen({self.count - 1}) && autoScroll && T.end() < 60", "the own message is shown after sending from far up")
        self.in_order(js("T.notes()"), "with the newest ones around it")
        # To another channel and back: the same place.
        self.far()
        js("switchChannel('aside')")
        time.sleep(.3)
        first = self.count
        self.say(120)
        self.came()
        js(f"switchChannel({json.dumps(self.channel)})")
        soon(f"T.seen({first})", "coming back shows the first message that came while away")
        soon(f"channelUnread[{json.dumps(self.channel)}] === 0", "and the channel is read")
        self.far()
        time.sleep(.5)
        place = js("T.at()")
        js("switchChannel('aside')")
        time.sleep(.3)
        js(f"switchChannel({json.dumps(self.channel)})")
        soon(f"(p => p && Math.abs(p[0] - {place[0]}) <= 1)(T.at())", f"without news: the place that was left ({place[0]})")

    def numbers(self):
        """note -> its id on this page, from the server."""
        if self.channel.startswith("shared-"):
            path = f"/api/shared/{self.channel}/messages?limit=200&after=%d"
        else:
            path = f"/api/messages/window?channel={self.channel}&limit=200&after=%d"
        found = self.js("""(async () => { const all = []; let at = %s; for (;;) { const p = await (await fetch(%s.replace('%%d', at), {headers: {'X-Session-Token': SESSION_TOKEN}})).json();
            all.push(...p.messages.map(m => [m.id, m.text])); if (!p.more) return all; at = p.messages.at(-1).id; } })()""" % (0 if self.channel.startswith("shared-") else -1, json.dumps(path)))
        prefix = self.channel + "-" if self.channel.startswith("shared-") else ""
        return {int(m[1]): prefix + str(i) for i, text in found if (m := re.match(r"note (\d+) ", text))}

    def changed(self):
        js, check, soon = self.js, self.check, self.soon
        self.say(700)
        self.came()
        self.far()
        ids = self.numbers()
        last = self.count - 1
        host = lambda n: int(str(self.writer_ids[n])) if self.writer_ids else int(ids[n])
        self.writer_ids = self.host_numbers() if self.channel.startswith("shared-") else None
        # Deleted and reacted to while not here.
        self.writer.send("delete", ids=[host(last - 250)])
        self.writer.send("react", id=host(last - 251), emoji="\U0001F44D")
        time.sleep(1.5)
        place = js("T.at()")
        js(f"scrollToMessage({json.dumps(ids[last - 249])})")
        soon(f"T.seen({last - 249})", "near a message that was deleted while it was not here")
        check("the deleted one is gone", js(f"!T.row({last - 250})"))
        soon(f"T.row({last - 251})?.textContent.includes('\U0001F44D')", "the reaction is there")
        self.far()
        js(f"scrollToMessage({json.dumps(ids[last - 250])})")
        time.sleep(1)
        check("a jump to the deleted one moves nothing", js("T.at()[0]") < 1000, js("T.at()"))
        # The same while the page is on its way: an answer from before must not bring it back.
        with Held(self.room, "*/messages/window?*", "*/api/shared/*/messages?*") as held:
            js("document.getElementById('scroll-anchor').click()")
            self.room.wait("turning.size === 1", "the page is asked for")
            for _ in range(100):
                if held.waiting():
                    break
                time.sleep(.05)
            self.writer.send("delete", ids=[host(last - 20)])
            self.writer.send("react", id=host(last - 21), emoji="\U0001F44D")
            self.say(5)
            self.came()
            held.release()
        soon(f"T.seen({self.count - 1}) && autoScroll", "a message that came while the newest page was on its way is there")
        check("a message deleted meanwhile is not", js(f"!T.row({last - 20})"))
        soon(f"T.row({last - 21})?.textContent.includes('\U0001F44D')", "a reaction from meanwhile is there")
        notes = js("T.notes()")
        check("nothing twice, nothing missing", notes == [n for n in range(notes[0], self.count) if n not in (last - 20, last - 250)], (notes[:2], notes[-3:], len(notes)))
        # The person goes on reading before the newest page came: it does not pull him down.
        self.far()
        with Held(self.room, "*/messages/window?*", "*/api/shared/*/messages?*") as held:
            js("document.getElementById('scroll-anchor').click()")
            time.sleep(.3)
            js("T.line.dispatchEvent(new WheelEvent('wheel', {deltaY: -120})); T.line.scrollBy({top: -120, behavior: 'instant'})")
            time.sleep(.3)
            place = js("T.at()")
            held.release()
        time.sleep(.8)
        check("scrolling up again keeps the reader where he is", abs(js("T.at()")[0] - place[0]) <= 1 and not js("autoScroll"), (place, js("T.at()")))
        # A pinned message stays in the list of pins.
        if not self.channel.startswith("shared-"):
            js("document.getElementById('scroll-anchor').click()")
            soon("autoScroll && T.end() < 60", "at the end")
            pin = self.count - 3
            js(f"ws.send(JSON.stringify({{type: 'todo_add', id: Number({json.dumps(self.numbers()[pin])})}}))")
            soon(f"todos[{self.numbers()[pin]}] === 'todo'", "pinned")
            self.far()
            check("its row is not here", js(f"!T.row({pin})"))
            other = pin - 40  # pinned in another window while it is not here
            self.writer.send("todo_add", id=int(self.numbers()[other]))
            soon(f"todos[{self.numbers()[other]}] === 'todo'", "one more is pinned elsewhere")
            js("togglePinsPanel()")
            soon(f"document.getElementById('pins-list').innerText.includes('note {pin} of')", "a pinned message that was let go is in the list")
            soon(f"document.getElementById('pins-list').innerText.includes('note {other} of')", "and one that was pinned after it was let go")
            js(f"[...document.querySelectorAll('#pins-list .todo-item')].find(e => e.innerText.includes('note {pin} of')).click()")
            soon(f"T.seen({pin})", "and opens from there")
            js("if (!document.getElementById('pins-panel').classList.contains('hidden')) togglePinsPanel()")
        # A lost connection.
        self.far()
        place = js("T.at()")
        js("ws.close()")
        self.room.wait("historyLoading", "the connection is lost")
        self.say(30)
        self.room.wait("!historyLoading && ws.readyState === 1", "connected again", 600)
        time.sleep(1.5)
        check("after a lost connection the reader is where he was", abs(js("T.at()")[0] - place[0]) <= 1, (place, js("T.at()")))
        notes = [n for n in js("T.notes()")]
        check("and the rows are in order", notes == sorted(set(notes)) and notes[-1] < self.count - 100, (notes[0], notes[-1], len(notes)))
        js("document.getElementById('scroll-anchor').click()")
        soon(f"T.seen({self.count - 1}) && autoScroll", "what came meanwhile is at the end")
        js("ws.close()")
        self.room.wait("historyLoading", "the connection is lost again")
        self.say(10)
        self.room.wait("!historyLoading && ws.readyState === 1", "connected again", 600)
        soon(f"T.seen({self.count - 1}) && autoScroll", "at the end a lost connection adds only what is new")
        notes = js("T.notes()")
        check("in order", notes == sorted(set(notes)), next(((a, b) for a, b in zip(notes, notes[1:]) if b <= a), None))
        # Cleared while far up.
        self.far()
        self.writer.send("message", text="/clear", channel=self.spoken)
        soon("T.notes().length === 0", "a cleared channel is empty")
        soon("!newerPages.has(activeChannel) && !turning.has(activeChannel)", "and nothing of it is waiting")
        self.writer.send("message", text="after clearing", channel=self.spoken)
        soon("T.rows().at(-1)?.dataset.rawText === 'after clearing'", "the next message is shown")

    def host_numbers(self):
        found = {}
        at = -1
        while True:
            page = self.host.api(f"messages/window?channel={self.spoken}&limit=200&after={at}")
            for m in page["messages"]:
                if hit := re.match(r"note (\d+) ", m["text"]):
                    found[int(hit[1])] = m["id"]
            if not page["more"]:
                return found
            at = page["messages"][-1]["id"]


def main():
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else ""
    with LiveRoom() as host, LiveRoom() as member:
        maya, ben = Desk(host), Desk(member)
        for desk in (maya, ben):
            desk.open()
            desk.js("ws.send(JSON.stringify({type:'channel_create',name:'aside'}))")
            desk.wait("channelList.includes('aside')", "a second channel")
        writer = OtherWindow(host)
        if only in ("", "private"):
            Reader("private", maya, host, writer, "general", "general").run()
        if only in ("", "host", "member", "shared"):
            Agent(host, "claude")
            maya.wait("!!agentConfig.claude", "agent online")
            maya.share("launch", "claude")
            ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
            fill(ben, "#join-dialog input", maya.js("__copied"))
            ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview")
            fill(ben, "#join-dialog .shared-card ~ label input", "ben")
            ben.js("document.querySelector('#join-dialog .primary').click()")
            ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
            maya.js("document.querySelector('#invite-dialog')?.close()")
            if only != "member":
                maya.js("switchChannel('launch')")
                ben.js("switchChannel('aside')")
                Reader("host", maya, host, writer, "launch", "launch").run()
            if only != "host":
                key = ben.js("[...Shared.joinedKeys?.() || channelList.concat(_channelNames())].find(n => Shared.is(n))")
                maya.js("switchChannel('aside')")
                ben.js("switchChannel('aside')")
                time.sleep(.5)
                writer.send("message", text="one unread", channel="launch")
                time.sleep(1.5)
                ben.js(f"switchChannel({json.dumps(key)})")
                time.sleep(1)
                # One unread message, and everything fits: the arrow makes the page follow, although nothing can scroll.
                ben.js("document.getElementById('scroll-anchor').click()")
                check("member: the arrow follows the newest", ben.js("autoScroll"))
                reader = Reader("member", ben, member, writer, key, "launch")
                reader.host = maya
                reader.run()
        writer.close()
    finish("scrolled_up")


if __name__ == "__main__":
    main()
