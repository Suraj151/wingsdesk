"""Other boxes that borrow the # list: a path typed quickly and Enter keeps its tag there as in the message box, or the page says that it was not sent."""
import subprocess
import sys
import time
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Agent, Desk

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wingsdesk.server import workspaces

PATH = "#online-shop/src/pages/cart.py"
STILL = "Still checking the path. Press Enter again to send as written."
AGAIN = "Check the path and press Enter again to send."
WORDS = "document.querySelector('.schedule-dialog textarea')"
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
            window.side = document.createElement('div');
            side.style.cssText = 'position:fixed;right:0;top:0;bottom:0;width:380px;z-index:99;background:var(--bg)';
            document.body.append(side);
            window.sent = []; window.told = []; window.late = 0; window.fail = false;
            const toast = window.showToast, ask = window.fetch;
            window.showToast = (...a) => { told.push(a[0]); return toast(...a); };
            window.fetch = async (url, options) => {
                if (!String(url).startsWith('/api/tags?')) return ask(url, options);
                await new Promise(done => setTimeout(done, late));
                return fail ? new Response('{}', {status: 500}) : ask(url, options);
            };
            FileFeedback.open(side, {path: 'online-shop/src/pages/cart.py', channel: activeChannel, selection: () => ({from: 0, to: 0, version: 1}),
                items: [{id: 1, who: 'Ben', text: 'Count them?', at: 1700000000, answers: []}], send: async p => { sent.push(p); return {ok: true}; }});
            window.message = side.querySelector('.file-feedback > form textarea');
            [...side.querySelectorAll('button')].find(b => b.textContent === 'Reply to thread').click();
            window.answer = side.querySelector('.ff-thread textarea');
        })()""")
        chat = lambda: js("document.querySelectorAll('#messages .message').length")
        told, sent = lambda: js("told"), lambda: js("sent")

        def enter(field, words, late, fail=False):
            """Types the path at once after something else, so that nothing is known about it, and presses Enter."""
            js(f"(() => {{ const f = {field}; const form = f.closest('form'); if (form) form.hidden = false; f.focus(); f.value = ''; f.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
            desk.type("x")
            js(f"{field}.value = ''; {field}.dispatchEvent(new Event('input', {{bubbles: true}})); 0")
            time.sleep(.3)
            js(f"told.length = sent.length = 0; window.late = {late}; window.fail = {str(fail).lower()}; 0")
            desk.type(f"{words} {PATH}")
            desk.key("Enter")

        before = chat()
        for name, field in (("new message", "message"), ("reply", "answer")):
            value = lambda: js(f"{field}.value")
            for late in (0, 300):
                enter(field, "see", late)
                time.sleep(late / 1000 + .6)
                got = sent()
                check(f"{name}: an answer after {late} ms: sent once, with its tag", len(got) == 1 and got[0]["text"] == "see #cart-py" and
                      [(r["type"], r["name"]) for r in got[0]["refs"]] == [("file", "src/pages/cart.py")] and value() == "" and told() == [], (got, value(), told()))
            for late, fail, says in ((1500, False, STILL), (300, True, AGAIN)):
                case = f"{name}: {'a lookup that failed' if fail else 'an answer after 1500 ms'}"
                enter(field, "see", late, fail)
                time.sleep(1.2)
                check(f"{case}: not sent, and the page says so", sent() == [] and told() == [says] and value() == f"see {PATH}", (sent(), told(), value()))
                time.sleep(.8)
                check(f"{case}: nothing is sent later", sent() == [] and len(told()) == 1, (sent(), told()))
                desk.key("Enter")
                time.sleep(.3)
                check(f"{case}: the next Enter sends", len(sent()) == 1 and value() == "", (sent(), value()))
            enter(field, "see", 300)
            desk.key("Enter")
            time.sleep(.8)
            check(f"{name}: a second Enter while it waits: sent once, with its tag", [p["text"] for p in sent()] == ["see #cart-py"] and told() == [], (sent(), told()))
            enter(field, "see", 300)
            desk.key("Escape")
            time.sleep(1.2)
            check(f"{name}: Enter, then Escape: nothing is sent or said", sent() == [] and told() == [] and value() == f"see {PATH}", (sent(), told(), value()))
            # The person goes to the message box, which is empty or holds the same words: neither of the two may leave.
            for there, says in (("", STILL), (f"see {PATH}", AGAIN)):
                enter(field, "see", 500)
                js(f"document.querySelector('#input').value = '{there}'; document.querySelector('#input').focus()")
                time.sleep(1.3)
                check(f"{name}: the person went to the message box ({'same words' if there else 'empty'}): nothing is sent, and the page says so", sent() == [] and told() == [says] and chat() == before, (sent(), told(), chat()))
            js("document.querySelector('#input').value = ''; document.querySelector('#input').dispatchEvent(new Event('input', {bubbles: true}))")
            js(f"{field}.focus(); {field}.value = 'plain words'; {field}.dispatchEvent(new Event('input', {{bubbles: true}}))")
            desk.key("Enter")
            time.sleep(.2)
            check(f"{name}: words without a path go at once", [p["text"] for p in sent()] == ["plain words"], sent())

        # The message box waits, and the person goes to the discussion.
        js("document.querySelector('#input').focus(); told.length = sent.length = 0; window.late = 500; window.fail = false; 0")
        desk.type(f"main {PATH}")
        desk.key("Enter")
        js("message.focus()")
        time.sleep(1.3)
        check("message box: the person went to the discussion: nothing is sent, and the page says so", chat() == before and sent() == [] and told() == [STILL], (chat(), sent(), told()))
        js("Tags.clear(); document.querySelector('#input').value = ''; document.querySelector('#input').focus(); document.querySelector('#input').dispatchEvent(new Event('input', {bubbles: true}))")

        # In the schedule window Enter makes a new line, as before: nothing waits and nothing is said.
        js("ScheduleEdit.open({id: 'x1', prompt: 'look', channel: activeChannel, refs: [], targets: ['claude'], interval_seconds: 3600, next_run: Date.now() / 1000 + 3600})")
        enter(WORDS, "see", 300)
        time.sleep(1.3)
        check("schedule window: Enter is a new line, nothing is sent or said", js(f"{WORDS}.value") == f"see {PATH}\n" and told() == [] and sent() == [] and chat() == before, (js(f"{WORDS}.value"), told()))
        enter(WORDS, "see", 300)
        js(f"{WORDS}.value = ''; {WORDS}.dispatchEvent(new Event('input', {{bubbles: true}}))")
        desk.type(f"see {PATH} now")
        time.sleep(.9)
        check("schedule window: the path still becomes a tag there", js(f"{WORDS}.value") == "see #cart-py now", js(f"{WORDS}.value"))
        assert not js("window.__errors || []"), js("__errors")
    assert not wrong, wrong
    print("paths_borrowed: all passed")


if __name__ == "__main__":
    main()
