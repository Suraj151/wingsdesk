"""A job opened over a slow connection: its messages come at once after the answer. While messages are drawn, the page asks for the
numbers of its decisions once, not once for each message: a browser sends six requests at a time, and the job would wait behind them.
An answer that never comes, or WingsDesk closed meanwhile, doesn't leave "Loading job messages…" without a way on, also when the
page opened the job by itself, long after the last click."""
import time

from live_harness import Held, LiveRoom
from panel_tools import Agent, Desk, check

NOTICE = "[...document.querySelectorAll('.toast')].some(t => t.checkVisibility() && t.textContent.includes('Loading job messages'))"
STILL = "[...document.querySelectorAll('.app-still button')].filter(b => b.checkVisibility()).map(b => b.textContent).join()"
ROWS = "[...document.querySelectorAll('#jobs-conv-messages .job-msg-text')].some(m => m.textContent.trim() === 'the one word')"
VIEW = "#jobs-conv-messages"
TITLE = "#jobs-list .job-card .job-title"
DRAWN = 40  # Expect.schedule() is what each drawn message calls


def until(js, expr, limit):
    start = time.monotonic()
    while time.monotonic() - start < limit:
        if js(expr):
            return time.monotonic() - start
        time.sleep(.1)
    return limit


def main():
    with LiveRoom(1280, 800) as room:
        d = Desk(room)
        d.open()
        js = d.js
        js("ws.send(JSON.stringify({type: 'channel_create', name: 'garden'})); 0")
        d.wait("channelList.includes('garden')", "a second channel")
        job = d.api("jobs", "POST", {"title": "A slow job", "body": "", "channel": "garden", "created_by": "Maya"})["id"]
        d.api(f"jobs/{job}/messages", "POST", {"text": "the one word", "sender": js("username")})
        d.go("general")

        def page():
            """The list of jobs in that channel, freshly loaded."""
            d.reload()
            d.go("garden")
            if not d.sees("#jobs-panel"):
                d.click("#jobs-toggle")
            d.wait(f"!!document.querySelector('{TITLE}')", "the job")

        def slow(ms):
            room.call("Network.emulateNetworkConditions", offline=False, latency=ms, downloadThroughput=-1, uploadThroughput=-1)

        # 1. Another channel over a slow connection, its messages drawn one after the other, and a job clicked meanwhile
        page()
        d.go("general")
        time.sleep(1)
        slow(2500)
        d.net(None)
        d.go("garden")
        js(f"window.__drawn = 0; const t = setInterval(() => {{ Expect.schedule(); if (++__drawn >= {DRAWN}) clearInterval(t); }}, 40); 0")
        time.sleep(1.7)
        check("the messages were drawn before the first answer", js("__drawn") >= 30, js("__drawn"))
        d.click(TITLE)
        took, asked = until(js, ROWS, 60), d.calls("GET /api/expectations/counts")
        print(f"   {asked} questions for the numbers, the job after {took:.1f} s")
        check("the numbers are asked for once", asked == 1, asked)
        check("the job doesn't wait behind them", took < 8, took)
        slow(0)
        # A question that failed is asked again with the next message.
        d.go("general")
        time.sleep(1)
        d.net("(method, path) => path.includes('/expectations/counts') ? 'offline' : null")
        d.go("garden")
        js("Expect.schedule(); 0")
        time.sleep(1)
        before = d.calls("GET /api/expectations/counts")
        js("Expect.schedule(); 0")
        time.sleep(.5)
        check("after a failure the next message asks again", 1 <= before < d.calls("GET /api/expectations/counts"), before)

        # Nothing is drawn any more: it asks once more by itself, and then no more.
        d.go("general")
        time.sleep(1)
        d.net("(method, path) => path.includes('/expectations/counts') ? 'offline' : null")
        d.go("garden")
        time.sleep(1)
        before = d.calls("GET /api/expectations/counts")
        time.sleep(11)
        after = d.calls("GET /api/expectations/counts")
        time.sleep(11)
        check("a quiet channel: one new try", (before, after, d.calls("GET /api/expectations/counts")) == (1, 2, 2), (before, after, d.calls("GET /api/expectations/counts")))
        d.net(None)

        # A team channel's jobs arrive as a whole list: changed words load the open job, several of them once.
        loads = js("""(() => {
            const before = board, b = JobBoard.of('elsewhere'), list = text => [{ id: 1, title: 'A job', status: 'open', messages: [1, 2, 3, 4].map(id => ({ id, sender: 'Ben', text, time: '' })) }];
            syncBoard('elsewhere', list('old'));
            board = b; b.openId = 1; __net.calls.length = 0;
            try { syncBoard('elsewhere', list('new')); return __net.calls.filter(c => c.includes('/elsewhere/')); }
            finally { b.openId = null; board = before; JobBoard.all.delete('elsewhere'); }
        })()""")
        check("four changed messages, one load", loads == ["GET /api/channel-work/elsewhere/jobs/1/messages"], loads)

        # Somebody else changed a message there: this person did nothing, so nothing is said and the messages stay until the new ones are here.
        said = js("""(async () => {
            const before = board, b = JobBoard.of('elsewhere'), wait = ms => new Promise(r => setTimeout(r, ms));
            const list = (text, n = 60) => [{ id: 1, title: 'A job', status: 'open', messages: Array.from({length: n}, (_, i) => ({ id: i, sender: 'Ben', text: text + i, time: '' })) }];
            const box = document.querySelector('#jobs-conv-messages'), words = () => [...box.querySelectorAll('.job-msg-text')].map(e => e.textContent.trim());
            const notice = () => [...document.querySelectorAll('.toast')].some(t => t.textContent.includes('Loading job messages'));
            const got = {}, answer = text => [200, list(text)[0].messages];
            document.querySelector('#jobs-conversation-view').classList.remove('hidden'); document.querySelector('#jobs-list-view').classList.add('hidden');
            try {
                syncBoard('elsewhere', list('old '));
                board = b; b.openId = 1;
                __net.rule = () => answer('old ');
                await loadJobMessages(1);
                box.scrollTop = 0;
                let give, fail;
                __net.rule = (m, p) => p.includes('/elsewhere/') ? new Promise((ok, no) => { give = ok; fail = no; }) : null;
                syncBoard('elsewhere', list('new '));
                await wait(700);
                got.meanwhile = [notice(), words().length, words()[0]];
                give(answer('new '));
                await wait(300);
                got.then = [notice(), words().length, words()[0], box.scrollTop];
                syncBoard('elsewhere', list('newer '));
                await wait(100);
                fail(new TypeError('Failed to fetch'));
                await wait(300);
                got.failed = [notice(), words().length, words()[0]];
                // Two loads: the answer to the first one comes last, or never.
                for (const end of ['late', 'lost', 'open']) {
                    const asked = [];
                    __net.rule = (m, p) => p.includes('/elsewhere/') ? new Promise((ok, no) => asked.push({ ok, no })) : null;
                    loadJobMessages(1);
                    loadJobMessages(1);
                    await wait(50);
                    asked[1].ok(answer('second '));
                    await wait(200);
                    if (end === 'late') asked[0].ok(answer('first '));
                    if (end === 'lost') asked[0].no(new TypeError('Failed to fetch'));
                    await wait(300);
                    got[end] = [notice(), words().length, words()[0]];
                }
                // A person waits, and news comes meanwhile: they are still told, and get a button if it fails.
                const asked = [];
                __net.rule = (m, p) => p.includes('/elsewhere/') ? new Promise((ok, no) => asked.push({ ok, no })) : null;
                loadJobMessages(1);
                syncBoard('elsewhere', list('newest '));
                await wait(400);
                got.both = [asked.length, notice()];
                for (const a of asked) a.no(new TypeError('Failed to fetch'));
                await wait(200);
                appendJobMessage({ id: 99, sender: 'Ben', text: 'just now', time: '' });
                const again = () => [...box.querySelectorAll('button')].filter(b => b.textContent === 'Try again');
                got.button = [notice(), again().length, words()];
                // News comes, and fails too: the button still works, and the usual recipient is chosen when the messages are there.
                __net.rule = (m, p) => p.includes('/elsewhere/') ? Promise.reject(new TypeError('Failed to fetch')) : null;
                syncBoard('elsewhere', list('last '));
                await wait(200);
                __net.rule = (m, p) => p.includes('/elsewhere/') ? answer('last ') : null;
                again()[0]?.click();
                await wait(300);
                got.click = [notice(), words().length, words()[0]];
                const usual = resolveJobDefaultRecipient, given = [];
                resolveJobDefaultRecipient = (job, messages) => { given.push(messages.length); return ''; };
                __net.rule = (m, p) => p.includes('/elsewhere/') ? Promise.reject(new TypeError('Failed to fetch')) : null;
                await loadJobMessages(1);
                given.length = 0;
                __net.rule = (m, p) => p.includes('/elsewhere/') ? answer('repaired ') : null;
                syncBoard('elsewhere', list('repaired '));
                await wait(300);
                resolveJobDefaultRecipient = usual;
                got.repaired = [words().length, words()[0], given];
            } finally { __net.rule = null; b.openId = null; board = before; JobBoard.all.delete('elsewhere'); }
            return got;
        })()""")
        check("a change by somebody else: nothing is said, the messages stay", said["meanwhile"] == [False, 60, "old 0"], said)
        check("then the new ones, at the same place", said["then"] == [False, 60, "new 0", 0], said)
        check("if it fails the new words are there all the same: they came with the list", said["failed"] == [False, 60, "newer 0"], said)
        check("an older answer never takes the place of a newer one", said["late"] == [False, 60, "second 0"], said)
        check("nor does its failure", said["lost"] == [False, 60, "second 0"], said)
        check("a newer load ends the notice of one that hangs", said["open"] == [False, 60, "second 0"], said)
        check("who waits is told, also when news comes meanwhile", said["both"] == [2, True], said)
        check("the button stays above a new message", said["button"] == [False, 1, ["just now"]], said)

        check("Try again works also after news that failed", said["click"] == [False, 60, "last 0"], said)
        check("news that repairs a failed job chooses the recipient", said["repaired"] == [60, "repaired 0", [60]], said)

        # 2. The answer never comes: the page says so after 10 seconds, and Retry works.
        page()
        held = Held(room, f"*/api/jobs/{job}/messages")
        with held:
            d.click(TITLE)
            check("it says that it loads", until(js, NOTICE, 5) < 5)
            check("then Retry and Cancel", until(js, f"{STILL} === 'Retry,Cancel'", 15) < 15, js(STILL))
            held.done.update(held.waiting())  # this one stays lost
            d.click((".app-still button", "Retry"))
            for _ in range(50):
                if held.waiting():
                    break
                time.sleep(.1)
            held.release()  # the second one
            check("Retry shows the messages", until(js, ROWS, 10) < 10)
        check("nothing is left standing", not js(NOTICE) and not js(STILL))

        # The page opens it by itself: nobody clicked within the last seconds.
        page()
        until(js, "!navigator.userActivation.isActive", 15)
        with Held(room, f"*/api/jobs/{job}/messages", "*/api/version_check?probe*", "*/api/jobs?probe*") as held:
            js(f"openJobConversation({job}); 0")
            js("window.__other = 'waits'; Busy.wait('Asked before the notice…', fetch('/api/jobs?probe=1')).then(() => __other = 'done', () => __other = 'ended'); 0")
            js("fetch('/api/jobs?probe=2').catch(() => 0); 0")  # one of the page's own, with no notice
            check("nobody clicked", not js("navigator.userActivation.isActive"))
            check("Retry and Cancel all the same", until(js, f"{STILL} === 'Retry,Cancel,Retry,Cancel'", 15) < 15, js(STILL))
            time.sleep(1)
            check("a request of the page's own stays quiet", js(STILL) == "Retry,Cancel,Retry,Cancel", js(STILL))
            d.click((".app-still button", "Cancel"))
            check("Cancel ends the waiting", until(js, f"!({NOTICE})", 5) < 5)
            d.click((".app-still button", "Cancel"))
            check("also for what was asked before its notice", until(js, "__other === 'ended'", 5) < 5, js("__other"))
        check("nothing is left standing", until(js, f"!({STILL})", 5) < 5, js(STILL))
        check("a job that could not load has a button", d.texts(f"{VIEW} button") == ["Try again"], d.texts(f"{VIEW} button"))
        d.net("(method, path) => path.includes('/messages') ? 'offline' : null")
        d.click((f"{VIEW} button", "Try again"))
        time.sleep(1)
        check("still away: it says so again, once", d.texts(f"{VIEW} .jobs-empty") and len(d.texts(f"{VIEW} button")) == 1, d.texts(VIEW))
        d.net(None)
        d.js(f"document.querySelector('{VIEW} button').focus(); 0")
        d.key("Enter")
        check("Try again shows the messages, also with the keyboard", until(js, ROWS, 10) < 10)

        # The usual recipient is chosen then too: who wrote last in this job.
        claude = Agent(room, "claude")
        d.wait("!!agentConfig.claude", "the agent")
        claude.tool("chat_send", sender="claude", job_id=job, message="I looked at it")
        page()
        d.net("(method, path) => path.includes('/messages') ? 'offline' : null")
        d.click(TITLE)
        d.wait(f"!!document.querySelector('{VIEW} button')", "the button")
        d.net(None)
        d.click((f"{VIEW} button", "Try again"))
        until(js, ROWS, 10)
        time.sleep(.3)
        check("after Try again the usual agent answers", js("document.querySelector('#job-reply-target').value") == "claude", js("document.querySelector('#job-reply-target').value"))

        # A message whose answer is lost: Cancel, then Send again. It is there once.
        words = "document.querySelector('#jobs-conv-input-text').value"
        said = f"[...document.querySelectorAll('{VIEW} .job-msg-text')].filter(m => m.textContent.includes('only once')).length"
        page()
        d.click(TITLE)
        until(js, ROWS, 10)
        d.click("#jobs-conv-input-text")
        d.type("only once")
        js("window.__sent = window.fetch; window.fetch = (u, o) => __sent(u, o).then(r => o?.method === 'POST' && String(u).includes('/messages') ? Promise.reject(new TypeError('Failed to fetch')) : r); 0")
        d.key("Enter")
        check("it arrived, and the page says that it was not sent", until(js, f"{said} === 1", 5) < 5 and until(js, f"{words} === 'only once'", 5) < 5)
        d.told("The message was not sent")
        js("window.fetch = __sent; 0")
        d.key("Enter")
        check("sent again: the box is empty", until(js, f"{words} === ''", 5) < 5, js(words))
        time.sleep(.5)
        stored = [m["text"] for m in d.api(f"jobs/{job}/messages") if "only once" in m["text"]]
        check("and it is there once", js(said) == 1 and len(stored) == 1, stored)
        d.type("only once")
        d.key("Enter")
        check("the same words on purpose are a new message", until(js, f"{said} === 2", 5) < 5, js(said))

        # Cancelled though it arrived. The box is emptied and the same word is written on purpose: a new message.
        js("window.__sent = window.fetch; window.fetch = (u, o) => __sent(u, o).then(r => o?.method === 'POST' && String(u).includes('/messages') ? Promise.reject(new TypeError('Failed to fetch')) : r); 0")
        d.type("okay")
        d.key("Enter")
        okay = said.replace("only once", "okay")
        until(js, f"{okay} === 1", 5)
        js("window.fetch = __sent; 0")
        d.key("Backspace", times=4)
        check("the box is empty", until(js, f"{words} === ''", 5) < 5, js(words))
        d.type("okay")
        d.key("Enter")
        check("written anew it is a new message", until(js, f"{okay} === 2", 5) < 5, js(okay))

        # The person leaves the job before its answers come: nobody waits any more, so no notice stays, now or after ten seconds.
        SHUT = "document.querySelector('#jobs-panel').classList.contains('hidden')"
        AT = f"!{SHUT} && !document.querySelector('#jobs-conversation-view').classList.contains('hidden')"
        ways = {"another channel": lambda: d.go("general"), "the Jobs button": lambda: d.click("#jobs-toggle"),
                "back to the list": lambda: d.click(".jobs-back-btn"), "Back to chat": lambda: d.click("#jobs-conversation-view .page-back"),
                "Escape": lambda: d.key("Escape"), "another page": lambda: d.click("#rules-toggle"),
                "another channel in a small window": lambda: d.go("general")}
        for name, leave in ways.items():
            if "small" in name:
                room.call("Emulation.setDeviceMetricsOverride", width=360, height=740, deviceScaleFactor=1, mobile=False)
            page()
            with Held(room, f"*/api/jobs/{job}/messages", f"*/api/jobs/{job}/copy*"):
                d.click(TITLE)
                check(f"{name}: it loads", until(js, NOTICE, 5) < 5)
                leave()
                gone = until(js, f"!({NOTICE})", 2)
                check(f"{name}: the job is left, and so is its notice", gone < 2 and not js(AT), gone)
                if name in ("another channel", "Escape"):
                    time.sleep(10.5)
                    check(f"{name}: nothing says that it still works", js(STILL) == "", js(STILL))
            d.go("garden")
            if js(SHUT):
                d.click("#jobs-toggle")
            d.click(TITLE)
            check(f"{name}: opened again it is all there", until(js, ROWS, 5) < 5 and until(js, "document.querySelector('#job-copy').dataset.known === '1'", 5) < 5
                  and "Failed" not in d.text(VIEW), d.text(VIEW))
        room.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)

        # 3. WingsDesk ends while the answer is on its way.
        page()
        with Held(room, f"*/api/jobs/{job}/messages") as held:
            d.click(TITLE)
            until(js, NOTICE, 5)
            room.server.terminate()
            room.server.wait(timeout=15)
            held.release()
            check("the notice goes", until(js, f"!({NOTICE})", 10) < 10)
        check("and the job says that it could not load", "Failed to load messages." in d.text(VIEW) and "Try again" in d.text(VIEW), d.text(VIEW))
        print("Job over a slow connection passed")


if __name__ == "__main__":
    main()
