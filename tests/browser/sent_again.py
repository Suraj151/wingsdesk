"""The answer to a click is lost, though WingsDesk did what was asked: the page says that it failed, and the person clicks again.

A job, a rule, a scheduled message, a file, an invite code: each is there once (static/core.js, Once; wingsdesk/server/once.py).
The same again on purpose, after a click that worked, makes a second one. After a clear no the next click is a new request.
What the person changed in between counts: an agent unticked after a failed invite is not shared. Run: ../../.tools/desktop-qt/bin/python sent_again.py
"""
import time

from live_harness import LiveRoom
from panel_tools import Desk, check
from shared_channels import FAKE, KEY


def main():
    with LiveRoom(1280, 800) as room:
        room.register("claude")
        d = Desk(room)
        d.open()
        js = d.js

        def lost(on):
            """Every POST arrives and is answered, and the page never sees the answer."""
            js("window.__sent ||= window.fetch; window.__lost = 0; window.fetch = " + (
                "(u, o) => __sent(u, o).then(r => o?.method === 'POST' && !String(u).includes('/find/') ? (__lost++, Promise.reject(new TypeError('Failed to fetch'))) : r)" if on else "__sent") + "; 0")

        def twice(what, act, count, start=0):
            """Clicked, lost, clicked again."""
            lost(True)
            act()
            d.until(lambda: js("__lost") >= 1, what + ": the answer is lost")
            d.until(lambda: count() == start + 1, what + ": it was made")
            time.sleep(.5)
            lost(False)
            act()
            time.sleep(1.2)
            check(what + ": clicked again it is there once", count() == start + 1, count())

        # A job
        d.click("#jobs-toggle")
        d.click("#jobs-panel .jobs-create-btn")
        d.fill(".job-create-title", "Paint the fence")
        jobs = lambda: len(d.api("jobs"))  # noqa: E731
        make = "document.querySelector('.job-create-form .create-btn')?.click(); 0"
        twice("a job", lambda: js(make), jobs)
        check("the form is closed", not js("!!document.querySelector('.job-create-form')"))
        d.reload()
        if not d.sees("#jobs-panel"):
            d.click("#jobs-toggle")
        d.click("#jobs-panel .jobs-create-btn")
        d.fill(".job-create-title", "Paint the fence")
        js(make)
        d.until(lambda: jobs() == 2, "the same job on purpose")

        # A rule
        d.click("#rules-toggle")
        d.click("#rules-panel .jobs-create-btn")
        d.type("Test first")
        rules = lambda: len(d.api("rules"))  # noqa: E731
        twice("a rule", lambda: d.click((".create-btn", "Save draft")), rules)
        d.click("#rules-panel .jobs-create-btn")
        d.type("Test first")
        d.click((".create-btn", "Save draft"))
        d.until(lambda: rules() == 2, "the same rule on purpose")
        d.click("#rules-toggle")

        # A scheduled message "in 45 minutes": the second click is another moment, and still the same message
        def later():
            d.fill("#input", "@claude look again")
            d.click("#schedule-btn")
            js("(() => { const c = document.querySelector('#sched-relative'); if (!c.checked) c.click(); const m = document.querySelector('#sched-rel-m'); m.value = 45; m.dispatchEvent(new Event('change', {bubbles: true})); })()")

        later()
        planned = lambda: len(d.api("schedules"))  # noqa: E731
        twice("a scheduled message", lambda: js("document.querySelector('.sched-pop-submit').click(); 0"), planned)
        later()
        js("document.querySelector('.sched-pop-submit').click(); 0")
        d.until(lambda: planned() == 2, "the same message on purpose")

        # A clear no ends the id: the next click is a new request. After no answer, 429 or a failure it is the same one.
        js("""window.__ids = []; window.fetch = (u, o) => String(u) === '/api/schedules' && o?.method === 'POST'
            ? (__ids.push(JSON.parse(o.body).client_id), Promise.resolve(new Response('{"error": "no"}', {status: __say}))) : __sent(u, o); 0""")
        later()
        for status, new in ((400, True), (404, True), (413, True), (422, True), (429, False), (503, False)):
            js(f"__ids = []; __say = {status}; 0")
            for n in (1, 2):
                js("document.querySelector('.sched-pop-submit').click(); 0")
                d.until(lambda: js("__ids.length") == n, f"{status}: click {n}")
                time.sleep(.2)
            check(f"{status}: the next click is {'a new' if new else 'the same'} request", js("__ids[0] !== __ids[1]") == new, js("__ids"))
        d.reload()
        js("window.__sent = window.fetch; 0")

        # A file: the same one picked again
        # What the first try stored: the server gives the same address for the same id.
        js("window.__seen = []; window.fetch = (u, o) => __sent(u, o).then(async r => { if (String(u) === '/api/upload') { __seen.push((await r.clone().json()).url); if (__seen.length === 1) throw new TypeError('Failed to fetch'); } return r; }); window.__file = new File(['y'], 'two.txt', {type: 'text/plain'}); 0")
        js("uploadAttachment(__file, null).catch(() => 0)")
        js("uploadAttachment(__file, null)")
        js("uploadAttachment(__file, null)")
        seen = js("__seen")
        check("picked again it is the same file, and on purpose another one", seen[0] == seen[1] != seen[2], seen)
        js("window.fetch = __sent; 0")

        # An invite code
        d.share("team", "claude")
        links = lambda: len(d.api("sharing/team/invites")["invites"])  # noqa: E731
        start = links()
        d.click("#invite-btn")
        d.wait("!!document.querySelector('#invite-dialog .primary')", "the window")
        js("window.__copied = ''; 0")
        twice("an invite code", lambda: js("document.querySelector('#invite-dialog .primary').click(); 0"), links, start)
        check("and the code is copied", js("__copied").startswith("WD1_"), js("__copied"))
        d.click(("#invite-dialog button", "Make another code"))
        js("document.querySelector('#invite-dialog .primary').click(); 0")
        d.until(lambda: links() == start + 2, "another code on purpose")
        js("document.querySelectorAll('dialog[open]').forEach(e => e.close()); 0")

        # A channel that is not shared yet: refused, the agent unticked, clicked again. The ticks on the screen are sent.
        js("ws.send(JSON.stringify({type: 'channel_create', name: 'shop'})); 0")
        d.wait("channelList.includes('shop')", "the private channel")
        js("switchChannel('shop'); 0")
        d.click("#invite-btn")
        d.wait("!!document.querySelector('#invite-dialog .choose-agents input')", "the agents to choose")
        js("""window.__asked = []; window.fetch = (u, o) => String(u).endsWith('/shop/invites') && o?.method === 'POST'
            ? (__asked.push(JSON.parse(o.body)), Promise.resolve(new Response('{"detail": "Could not start"}', {status: 503}))) : __sent(u, o); 0""")
        tick = "document.querySelector('#invite-dialog .choose-agents input')"
        for n, on in enumerate((True, True, False, True), 1):
            js(f"{tick}.checked === {str(on).lower()} || {tick}.click(); document.querySelector('#invite-dialog .primary').click(); 0")
            d.until(lambda: js("__asked.length") == n, f"invite, click {n}")
            time.sleep(.2)
        asked = js("__asked")
        check("the ticked agents are those on the screen", [a["agents"] for a in asked] == [["claude"], ["claude"], [], ["claude"]], asked)
        check("the same ticks are the same request, other ticks another one", asked[0]["client_id"] == asked[1]["client_id"] != asked[2]["client_id"], asked)
        js("window.fetch = __sent; document.querySelectorAll('dialog[open]').forEach(e => e.close()); 0")

        # A review shared in a team channel: the answer to its message is lost. The same file and the same message go again.
        js(FAKE)
        js(f"__fake.joined = true; __fake.status = 'live'; __fake.list(); switchChannel('{KEY}'); 0")
        d.wait(f"activeChannel === '{KEY}' && Shared.is(activeChannel)", "the team channel")
        js("""window.__team = window.fetch; window.__posts = []; window.__uploads = 0;
            window.fetch = async (u, o) => {
                const path = String(u);
                if (path.startsWith('/api/reviews/')) return new Response(JSON.stringify({format: 1, title: 'Cart', fix: 'Totals', agent: 'claude', files: [], steps: []}));
                if (path.endsWith('/upload')) { __uploads++; return __team(u, o); }
                if (path.endsWith('/messages') && o?.method === 'POST') {
                    __posts.push(JSON.parse(o.body));
                    if (__posts.length === 1) { await __team(u, o); throw new TypeError('Failed to fetch'); }
                }
                return __team(u, o);
            };
            ReviewShare.choose({id: 'r', files: []}, document.body); 0""")
        d.click(".review-share .review-main")
        d.wait("document.querySelector('.review-from')?.innerText.includes('Not sent yet')", "the preview")
        send = "document.querySelector('.review-head .review-main')"
        js(send + ".click(); 0")
        d.wait(f"__posts.length === 1 && !{send}.disabled", "the answer is lost")
        js(send + ".click(); 0")
        d.wait("!document.querySelector('.review-dialog')", "sent")
        posts = js("__posts")
        check("a review: one file, and the same message again", js("__uploads") == 1 and len(posts) == 2 and posts[0] == posts[1] and len(posts[0]["file_ids"]) == 1, posts)
    print("Sent again passed")


if __name__ == "__main__":
    main()
