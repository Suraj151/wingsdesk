"""A path typed quickly, at the end or in the middle of a sentence, and then a click or Enter: Send, Send in a file's discussion, Schedule and Save keep its tag, or the page says that nothing was sent."""
import json
import subprocess
import sys
import time
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Agent, Desk

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wingsdesk.server import workspaces

PATH = "#online-shop/src/pages/cart.py"
FILE = [["file", "src/pages/cart.py"]]
wrong = []


def check(what, ok, seen=""):
    """Every case is run and told, also after a red one."""
    print("ok:" if ok else "RED:", what, "" if ok else seen, flush=True)
    if not ok:
        wrong.append(what)


def main():
    with LiveRoom(1280, 800) as room:
        desk = Desk(room)
        desk.open()
        js = desk.js
        Agent(room, "claude")
        desk.wait("!!agentConfig.claude", "the agent")
        shop = room.tmp / "shop"
        (shop / "src/pages").mkdir(parents=True)
        (shop / "src/pages/cart.py").write_text("x\n")
        subprocess.run(["git", "init", "-q", shop], check=True)
        js("""fetch('/api/workspaces?channel=general', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN},
            body: JSON.stringify({name: 'online-shop'})}).then(r => r.json())""")
        made = js("fetch('/api/workspaces?channel=general', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json())")["workspaces"][0]
        workspaces.link(room.tmp / "data", made["link_id"], shop)
        js("Tags.load('general')")
        desk.wait("tagWorkspaces().some(w => w.linked)", "the workspace")
        js("""(async () => {
            await import('/static/live-people.js');
            await import('/static/file-feedback.js');
            const link = document.createElement('link');
            link.rel = 'stylesheet'; link.href = '/static/live.css'; document.head.append(link);
            window.told = []; window.out = []; window.late = 0; window.fail = false;
            const toast = window.showToast, ask = window.fetch, push = WebSocket.prototype.send;
            window.showToast = (...a) => { told.push(a[0]); return toast(...a); };
            const note = (text, refs) => out.push([text, (refs || []).map(r => [r.type, r.name])]);
            WebSocket.prototype.send = function (data) {
                const m = JSON.parse(data);
                if (m.type === 'message') note(m.text, m.refs);
                return push.call(this, data);
            };
            window.fetch = async (url, options) => {
                if (String(url).startsWith('/api/schedules') && ['POST', 'PATCH'].includes(options?.method)) {
                    const body = JSON.parse(options.body);
                    if (body.prompt) note(body.prompt, body.refs);
                }
                if (!String(url).startsWith('/api/tags?')) return ask(url, options);
                await new Promise(done => setTimeout(done, late));
                return fail ? new Response('{}', {status: 500}) : ask(url, options);
            };
            window.discuss = () => {
                window.side = document.createElement('div');
                side.style.cssText = 'position:fixed;right:0;top:0;bottom:0;width:380px;z-index:99;background:var(--bg)';
                document.body.append(side);
                FileFeedback.open(side, {path: 'online-shop/src/pages/cart.py', channel: activeChannel, selection: () => ({from: 0, to: 0, version: 1}),
                    items: [{id: 1, who: 'Ben', text: 'Count them?', at: 1700000000, answers: []}], send: async p => { note(p.text, p.refs); return {ok: true}; }});
                [...side.querySelectorAll('button')].find(b => b.textContent === 'Reply to thread').click();
            };
            const plan = await ask('/api/schedules', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN},
                body: JSON.stringify({prompt: 'look', targets: ['claude'], channel: activeChannel, spec: 'every 5h', created_by: username})});
            window.plan = plan.ok;
        })()""")
        assert js("plan"), "no schedule to edit"
        desk.wait("schedulesList.length === 1", "the schedule")

        def popover():
            js("closeSchedulePopover()")
            desk.click("#schedule-btn")
            js("document.querySelector('#sched-relative').checked || document.querySelector('#sched-relative').click()")

        def dialog():
            js("document.querySelectorAll('.schedule-dialog').forEach(d => d.close())")
            js("ScheduleEdit.open(schedulesList.find(s => s.interval_seconds === 18000))")

        def thread():
            js("side.querySelector('.ff-thread form').hidden = false")

        def discussion():
            js("window.side?.remove(); discuss()")

        places = (  # name, before the first case, before every case, field, button, words before the path, what the page says to do
            ("message box, Send", None, None, "#input", "#send", "@claude see", "press Enter again to send"),
            ("message box, Schedule", None, popover, "#input", ".sched-pop-submit", "@claude see", "click Schedule again to schedule it"),
            ("schedule window, Save", None, dialog, ".schedule-dialog textarea", ".schedule-dialog .review-main", "see", "click Save again to save it"),
            ("discussion, Send", discussion, None, ".file-feedback > form textarea", ".file-feedback > form .ff-submit", "see", "press Enter again to send"),
            ("discussion, Send reply", None, thread, ".ff-thread textarea", ".ff-thread .ff-submit", "see", "press Enter again to send"),
        )
        for name, first, each, field, press, words, again in places:
            box = f"document.querySelector({json.dumps(field)})"
            tagged, plain = "see #cart-py", f"see {PATH}"
            text = lambda got: [[t.replace("@claude ", "").strip(), refs] for t, refs in got]
            out, told = lambda: text(js("out")), lambda: js("told")
            if first:
                first()

            def write(late, fail=False, rest=0):
                """Something else first, so that nothing is known about the path; then the path."""
                if each:
                    each()
                js(f"{box}.focus(); {box}.value = ''; {box}.dispatchEvent(new Event('input', {{bubbles: true}})); 0")
                desk.type("x")
                js(f"{box}.value = ''; {box}.dispatchEvent(new Event('input', {{bubbles: true}})); 0")
                time.sleep(.3)
                js(f"told.length = out.length = 0; window.late = {late}; window.fail = {str(fail).lower()}; 0")
                desk.type(f"{words} {PATH}")
                time.sleep(rest)

            def go():
                """A click on the button. Where the open list covers it, the person leaves the field first, and the list closes."""
                try:
                    return desk.click(press)
                except AssertionError:
                    js(f"{box}?.blur()")
                time.sleep(.4)
                try:
                    desk.click(press)
                except AssertionError as e:
                    print("no button:", e, flush=True)

            for late, rest, what in ((0, 0, "an answer after 0 ms"), (300, 0, "an answer after 300 ms"), (0, 1, "the answer was there before the click")):
                write(late, rest=rest)
                go()
                time.sleep(late / 1000 + .8)
                check(f"{name}: {what}: sent once, with its tag", out() == [[tagged, FILE]] and told() == [], (out(), told()))
            for late, fail, says in ((1500, False, f"Still checking the path. {again[0].upper()}{again[1:]} as written."), (300, True, f"Check the path and {again}.")):
                case = f"{name}: {'a lookup that failed' if fail else 'an answer after 1500 ms'}"
                write(late, fail)
                go()
                time.sleep(1.3)
                check(f"{case}: not sent, and the page says so", out() == [] and told() == [says] and js(f"{box}.value") == f"{words} {PATH}", (out(), told()))
                go()
                time.sleep(.6)
                check(f"{case}: the next click sends as written", out() == [[plain, []]] and len(told()) == 1, (out(), told()))
            write(500)
            go()
            desk.type(" now")
            time.sleep(1.4)
            check(f"{name}: the person goes on writing: nothing is sent or said", out() == [] and told() == [], (out(), told()))
            if each and not js(f"!!document.querySelector({json.dumps(press)})?.checkVisibility()"):
                each()
            js(f"{box}.value = '{words} plain'; {box}.dispatchEvent(new Event('input', {{bubbles: true}})); 0")
            go()
            time.sleep(.5)
            check(f"{name}: words without a path go at once", out() == [["see plain", []]] and told() == [], (out(), told()))
            js("told.length = 0")

            def middle(before, typed, after, late, end=False):
                """`typed` is written between two pieces of text that stand there already; with `end` the cursor then goes to the end of all."""
                if each:
                    each()
                js(f"{box}.focus(); {box}.value = 'x'; {box}.dispatchEvent(new Event('input', {{bubbles: true}})); 0")
                time.sleep(.3)
                js(f"window.late = 0; window.fail = false; {box}.value = {json.dumps(before + after)}; {box}.setSelectionRange({len(before)}, {len(before)}); {box}.dispatchEvent(new Event('input', {{bubbles: true}})); 0")
                time.sleep(.4)
                js(f"told.length = out.length = 0; window.late = {late}; 0")
                desk.type(typed)
                if end:
                    js(f"{box}.setSelectionRange({box}.value.length, {box}.value.length)")

            sentence = ["see #cart-py and tell me", FILE]
            cut = PATH.index("t.py")
            for how, act in (("click", go), ("Enter", lambda: desk.key("Enter"))):
                if how == "Enter" and not again.startswith("press Enter"):
                    continue  # there Enter does not send
                for what, args in (("a path in the middle", (f"{words} ", PATH, " and tell me", 300)),
                                   ("a path in the middle, the cursor then at the end", (f"{words} ", PATH, " and tell me", 300, True)),
                                   ("a path changed in its middle", (f"{words} {PATH[:cut]}", "t", ".py and tell me", 300)),
                                   ("a path and quickly the rest of the sentence", (f"{words} ", f"{PATH} and tell me", "", 300))):
                    middle(*args)
                    act()
                    time.sleep(1.2)
                    check(f"{name}, {how}: {what}: sent once, with its tag", out() == [sentence] and told() == [], (out(), told(), js(f"{box}?.value")))
                middle(f"{words} ", PATH, " and tell me", 1500)
                act()
                time.sleep(1.3)
                check(f"{name}, {how}: a path in the middle, an answer after 1500 ms: not sent, and the page says so", out() == [] and told() == [f"Still checking the path. {again[0].upper()}{again[1:]} as written."], (out(), told()))
                act()
                time.sleep(.6)
                check(f"{name}, {how}: a path in the middle, sent again: as written", out() == [[f"see {PATH} and tell me", []]] and len(told()) == 1, (out(), told()))
                js("told.length = 0")
        # Without a lookup on its way nothing waits: it is gone before sendMessage returns.
        js("document.querySelectorAll('.schedule-dialog').forEach(d => d.close()); closeSchedulePopover(); window.late = 1500; 0")
        box = "document.querySelector('#input')"
        for what, before, typed, after, rest in (("no path", "@claude see that", "", "", 0), ("a # word", "@claude see #nothing here", "", "", 0),
                                                 ("a known path at the end", "@claude see ", PATH, "", 1.9), ("a known path in the middle", "@claude see ", PATH, " and tell me", 1.9)):
            js(f"{box}.focus(); {box}.value = 'x'; {box}.dispatchEvent(new Event('input', {{bubbles: true}})); 0")
            time.sleep(.3)
            js(f"{box}.value = {json.dumps(before + after)}; {box}.setSelectionRange({len(before)}, {len(before)}); {box}.dispatchEvent(new Event('input', {{bubbles: true}})); 0")
            desk.type(typed)
            time.sleep(.3 + rest)
            gone, took = js("(() => { out.length = 0; const t = performance.now(); sendMessage(); return [out.length, performance.now() - t]; })()")
            check(f"message box, {what}: sent at once, nothing waits", gone == 1, (gone, took))
            print(f"   sendMessage took {took:.1f} ms", flush=True)
        js("told.length = 0")
        dialog()
        js("const w = document.querySelector('.schedule-dialog textarea'); w.focus(); w.value = ''; w.dispatchEvent(new Event('input')); out.length = 0; window.late = 500; window.fail = false; 0")
        desk.type(f"see {PATH}")
        desk.click(".schedule-dialog .review-main")
        js("document.querySelector('.schedule-dialog').close()")
        time.sleep(1.4)
        check("schedule window closed while it waits: nothing is saved or said", js("out") == [] and js("told") == [], (js("out"), js("told")))
        assert not js("window.__errors || []"), js("__errors")
    assert not wrong, wrong
    print("paths_buttons: all passed")


if __name__ == "__main__":
    main()
