"""The Change review window, with /api/reviews answered by a fixture. change_review.py [--shots FOLDER]"""
import base64
import json
from pathlib import Path
import sys
import time

from diff_marks import marks
from live_harness import LiveRoom

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
DIFF = """diff --git a/app/window.py b/app/window.py
index 1..2 100644
--- a/app/window.py
+++ b/app/window.py
@@ -10,6 +10,7 @@ def close(self):
     self.timer.stop()
     for view in self.views:
-        view.profile.delete()
-        view.page.delete()
+        page = view.page  # the page goes first <img src=x onerror=window.__xss=1>
+        page.destroyed.connect(view.profile.delete)
+        page.delete()
     self.views.clear()
--- not a header
@@ -40,3 +41,4 @@ def open(self):
     self.show()
+    self.raise_()
     return self
"""
STEPS = [
    dict(title="Free the page before its profile", path="app/window.py", side="new", start=12, end=14, agent="claude", state="matched", rows=[8],
         note="The profile was deleted while its page still used it. Now the page goes first, and the profile follows when the page is gone."),
    dict(title="Test that closes the window", path="tests/test_window.py", side="new", start=1, end=4, agent="codex", state="matched", rows=[6],
         note="Opens and closes the window three times."),
    dict(title="Old note", path="app/window.py", side="new", start=99, end=99, agent="codex", state="unmatched", rows=[], note="Was here once."),
]
REVIEW = dict(id="r1", title="Closing a terminal window no longer crashes", agent="claude", created=time.time() - 120, channel="general",
              problem="Closing the window sometimes crashed the app.", fix="The window now closes its parts in the right order.",
              tests=["Window test: 3 of 3 runs passed", "Full suite: not run yet"], questions=["Should Escape close this window?"], steps=STEPS,
              files=[dict(path="app/window.py", status="modified", additions=4, deletions=2, binary=False, outdated=False, truncated=False,
                          edits=[dict(row=8, old=12, new=12, added=3, removed=2, section="close", explained=True),
                                 dict(row=17, old=41, new=42, added=1, removed=0, section="open", explained=False)]),
                     dict(path="tests/test_window.py", status="added", additions=2, deletions=0, binary=False, outdated=False, truncated=False,
                          edits=[dict(row=6, old=None, new=1, added=2, removed=0, section="", explained=True)]),
                     dict(path="logo.png", status="modified", additions=None, deletions=None, binary=True, outdated=False, truncated=False, edits=[]),
                     dict(path="huge.txt", status="modified", additions=9999, deletions=0, binary=False, outdated=False, truncated=True, edits=[]),
                     dict(path="app/old.py", status="deleted", additions=0, deletions=1, binary=False, outdated=False, truncated=False,
                          edits=[dict(row=6, old=1, new=None, added=0, removed=1, section="", explained=False)]),
                     dict(path="app/both.py", status="conflicted", additions=3, deletions=0, binary=False, outdated=False, truncated=False, edits=[])],
              outdated=True, truncated=False, folder="demo", head="abc1234")
TEST_DIFF = "diff --git a/tests/test_window.py b/tests/test_window.py\nnew file\n--- /dev/null\n+++ b/tests/test_window.py\n@@ -0,0 +1,2 @@\n+def test_close():\n+    open_window().close()\n"
MOCK = """(() => { const R = %s, D = %s, real = window.fetch; window.__headers = [];
  window.fetch = (url, o) => { const u = new URL(String(url), location.origin);
    if (!u.pathname.startsWith('/api/reviews')) return real(url, o);
    window.__headers.push(!!o?.headers?.['X-Session-Token']);
    const json = b => Promise.resolve(new Response(JSON.stringify(b), {headers: {'Content-Type': 'application/json'}}));
    if (u.pathname.endsWith('/export')) { const want = u.searchParams.getAll('path'); window.__want = want;
      return json({format: 1, title: R.title, problem: R.problem, fix: R.fix, tests: R.tests, questions: R.questions, agent: R.agent, created: R.created, workspace: {id: 'w', name: 'Shop'}, branch: 'dev', head: R.head, steps: R.steps,
        files: R.files.map(f => want.includes(f.path) ? {...f, diff: D[f.path] || ''} : f)}); }
    if (u.pathname.endsWith('/file')) { const p = u.searchParams.get('path'), f = R.files.find(f => f.path === p);
      return json({diff: D[p] || '', edits: f.edits, binary: f.binary, truncated: false, outdated: false}); }
    if (u.pathname === '/api/reviews') return json({reviews: u.searchParams.get('channel') === 'general' ? [R, {...R, id: 'r2', title: 'Older change'}] : []});
    return json(u.pathname.endsWith('/fresh') ? {...R, id: 'fresh', outdated: false} : R); }; })();""" % (json.dumps(REVIEW), json.dumps({"app/window.py": DIFF, "tests/test_window.py": TEST_DIFF}))


def main():
    with LiveRoom() as room:
        room.call("Page.addScriptToEvaluateOnNewDocument", source=MOCK)
        room.open_page()
        room.register("claude")
        room.register("codex")
        js = room.js
        js("localStorage.setItem('help_seen','1'); window.closeHelp?.()")

        def check(what, ok, seen=""):
            assert ok, (what, seen)
            print("ok:", what, flush=True)

        def shot(name):
            if SHOTS:
                time.sleep(.4)
                (SHOTS / f"review-{name}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))

        text = lambda selector: js(f"document.querySelector({selector!r})?.innerText || ''")
        room.wait("!document.querySelector('#review-card').hidden", "the card")
        check("the card names the newest review and who explained it", "Closing a terminal window" in text("#review-card") and "@claude" in text("#review-card"), text("#review-card"))
        shot("card")
        js("document.querySelector('#input').value = 'Draft before reviewing'")
        js("window.__errors = []; addEventListener('error', e => __errors.push(e.message)); addEventListener('unhandledrejection', e => __errors.push(String(e.reason?.stack || e.reason)))")
        js("document.querySelector('#review-card .review-main').click()")
        time.sleep(.7)
        check("no page errors", js("__errors.length") == 0, js("__errors.join()"))
        room.wait("document.querySelectorAll('.review-lines .changes-line').length === 18", "the file")
        check("review fills the center, sidebar stays interactive", js("""(() => {
            const main = document.querySelector('#app-main').getBoundingClientRect();
            const d = document.querySelector('#app-main > .review-dialog[open]:not(:modal)');
            const b = document.querySelector('#channel-sidebar .channel-sidebar-row');
            const r = b.getBoundingClientRect(), v = d.getBoundingClientRect();
            return r.width > 0 && r.right <= v.left + 1 && Math.abs(main.width-v.width)<1 && Math.abs(main.height-v.height)<1
                && b.contains(document.elementFromPoint(r.left + 10, r.top + 5));
        })()"""))
        check("one sentence on top, details closed", "right order" in text(".review-head") and js("document.querySelector('#review-details').hidden"))
        js("document.querySelector('.review-head .review-plain').click()")
        check("details: problem, tests, questions, and what no longer fits", all(w in text("#review-details") for w in ("sometimes crashed", "reported by @claude", "3 of 3", "Escape", "Was here once")), text("#review-details"))
        shot("details")
        js("document.querySelector('.review-head .review-plain').click()")
        check("an outdated review says so", "Out of date" in text(".review-head"))
        side = text(".review-side")
        check("left: the explained steps, then all files", side.index("What was changed") < side.index("Free the page") < side.index("Conflicting files (1)") < side.index("Changed files (3)") < side.index("New files (1)") < side.index("Deleted files (1)") and "1 not explained" in side and "not checked" in side and "Old note" not in side, side)
        visible = "[...document.querySelectorAll('.review-note')].filter(n => !n.hidden).map(n => n.innerText).join('|')"
        room.wait("[...document.querySelectorAll('.review-note')].some(n => !n.hidden)", "the first step, explained")
        check("the first step is open at its lines", "the profile follows" in js(visible) and js("document.querySelector('.review-place.active').nextElementSibling.dataset.row") == "8", js(visible))
        check("colours by file type", js("document.querySelector('[data-row=\"10\"] .cc').textContent").startswith("# the page goes first"))
        check("a removed line that looks like a header is a line", js("document.querySelector('[data-row=\"14\"]').className").endswith("del"))
        check("nothing from the code or an agent runs", js("window.__xss === undefined && !document.querySelector('.review-dialog img')"))
        check("requests carry the session token", js("__headers.every(Boolean)"))
        shot("window")
        marks(room, "        view.profile.delete()", "        page.delete()", """        view.profile.delete()
        view.page.delete()
        page = view.page  # the page goes first <img src=x onerror=window.__xss=1>
        page.destroyed.connect(view.profile.delete)
        page.delete()""")
        marks(room, "    for view in self.views:", "        view.page.delete()", "    for view in self.views:\n        view.profile.delete()\n        view.page.delete()")  # over an explanation
        js("document.documentElement.dataset.theme = 'light'")
        shot("light")
        js("document.documentElement.dataset.theme = 'default'")
        js("document.querySelector('.review-place.active .review-label').click()")
        check("a second click closes the explanation", js(visible) == "")
        js("document.querySelector('[aria-label=\"Next change\"]').click()")
        check("the next change is not explained", "Change 2 of 2" in text(".review-file") and "What’s this?" in text(".review-place.active"), text(".review-file"))
        js("document.querySelector('.review-place.active .review-label').click()")
        js("document.querySelector('.review-place.active form').requestSubmit()")
        room.wait("[...document.querySelectorAll('#messages .message')].some(m => m.innerText.includes('What is this change, and why?'))", "the question in the channel")
        number = js("[...document.querySelectorAll('#messages .message')].find(m => m.innerText.includes('What is this change, and why?')).dataset.id")
        js(f"Reviews.message({{id: 9999, sender: 'claude', text: 'It brings the window to the front.', reply_to: {number}}})")
        check("the answer shows at the line", "to the front" in text(".review-thread"), text(".review-thread"))
        shot("asked")
        js("document.querySelector('[aria-label=\"Next change\"]').click()")
        room.wait("document.querySelector('.review-file strong').textContent === 'tests/test_window.py' && !!document.querySelector('.review-place.active')", "on to the next file")
        js("document.querySelectorAll('.review-dialog .review-item')[1].click()")
        room.wait(visible + ".includes('three times')", "a step from the left")
        # A question stays with its change, also while its answer is on the way.
        steps = "[...document.querySelectorAll('.review-dialog .review-item')]"
        field = "[...document.querySelectorAll('.review-note:not([hidden]) .review-ask input')]"
        js(f"{steps}[0].click()")
        room.wait(visible + ".includes('the profile follows')", "back at the first step")
        js(f"(() => {{ const f = {field}[0]; f.value = 'Why before the profile?'; f.form.requestSubmit(); }})()")
        room.wait("[...document.querySelectorAll('#messages .message')].some(m => m.innerText.includes('Why before the profile?'))", "the second question in the channel")
        first = js("[...document.querySelectorAll('#messages .message')].find(m => m.innerText.includes('Why before the profile?')).dataset.id")
        room.wait(visible + ".includes('Waiting for')", "it waits")
        js(f"{steps}[1].click()")
        room.wait(visible + ".includes('three times')", "the other change")
        check("the other change has only its own talk", "Why before" not in js(visible), js(visible))
        js(f"(() => {{ const f = {field}[0]; f.value = 'An unsent thought'; f.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
        js(f"Reviews.message({{id: 10000, sender: 'claude', text: 'The profile is used by the page.', reply_to: {first}}})")
        check("the left list says that an answer came", "New answer" in js(f"{steps}[0].innerText") and "New answer" not in js(f"{steps}[1].innerText"))
        js(f"{steps}[0].click()")
        room.wait(visible + ".includes('The profile is used by the page.')", "question and answer are there again")
        check("nothing waits or is new any more", "Why before the profile?" in js(visible) and "Waiting for" not in js(visible).split("Why before")[1] and "New answer" not in text(".review-side"), js(visible))
        js(f"{steps}[1].click()")
        room.wait(f"{field}.some(f => f.value === 'An unsent thought')", "the unsent words are kept")
        # An approval that waits is seen above the review, and answering it comes back to the same place.
        waiting = "{name: 'codex', label: 'Codex', provider: 'codex', state: 'approval', approval: 'Run the tests?', registered_at: 1, updated: Date.now() / 1000}"
        js("""(() => { const real = window.fetch; window.__agents = [%s]; window.fetch = (url, o) => String(url).includes('/api/overview')
            ? Promise.resolve(new Response(JSON.stringify({agents: window.__agents}), {headers: {'Content-Type': 'application/json'}})) : real(url, o); })()""" % waiting)
        room.wait("document.querySelector('.review-head .waits-above')?.textContent === 'Codex waits for your approval'", "the waiting approval in the head of the review")
        check("beside the ×", js("document.querySelector('.waits-above').nextElementSibling.className") == "review-x")
        shot("waits")
        at = js("document.querySelector('.review-file-view').scrollTop")
        js("document.querySelector('.waits-above').click()")
        room.wait("document.querySelector('#approvals-dialog').open", "the approvals open")
        for width, height in ((1521, 867), (1024, 600), (760, 900), (375, 740), (1280, 800)):
            room.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)
            time.sleep(.2)
            check(f"at {width}: the page in the middle, never a popup, and the review below it", js("""(() => {
                const d = document.querySelector('#approvals-dialog'), r = d.getBoundingClientRect(), m = document.querySelector('#app-main').getBoundingClientRect(), b = d.querySelector('.tool-body');
                return document.querySelector('.review-dialog').open && !document.querySelector('dialog:modal') && Math.abs(r.left - m.left) < 2 && Math.abs(r.right - m.right) < 2
                    && b.scrollWidth <= b.clientWidth + 1 && d.contains(document.elementFromPoint(m.left + m.width / 2, m.top + m.height / 2)); })()"""))
        check("its way back leads to the review", js("document.querySelector('#approvals-dialog .page-back').textContent") == "← Back")
        js("document.querySelector('#approvals-close').click()")
        check("closing it leaves the review open and in use", js("document.querySelector('.review-dialog').open && !document.querySelector('.review-dialog').inert && !document.querySelector('#approvals-dialog').open"))
        check("back at the same line with the words", js("document.querySelector('.review-file-view').scrollTop") == at and js(f"{field}.some(f => f.value === 'An unsent thought')"))
        js("window.__agents[0] = {...window.__agents[0], state: 'idle', approval: undefined}")
        room.wait("!document.querySelector('.waits-above')", "gone when nothing waits")
        js("[...document.querySelectorAll('.review-dialog .review-item')].find(b => b.innerText.includes('logo.png')).click()")
        room.wait("document.querySelector('.review-file-view').innerText.includes('not a text file')", "a picture")
        js("document.querySelector('[aria-label=\"Next change\"]').click()")
        room.wait("document.querySelector('.review-file strong').textContent !== 'logo.png'", "on from a file without lines")
        check("a long line closes a text, and a comment needs no space", js(
            "(() => { const q = String.fromCharCode(34).repeat(3), r = Code.reader('a.py'); r(q); r('a'.repeat(2001) + q);"
            " return r('return 1')[0][0] === 'ck' && r('x=1# c').some(([c]) => c === 'cc'); })()"))
        room.call("Emulation.setDeviceMetricsOverride", width=375, height=740, deviceScaleFactor=1, mobile=False)
        js("document.querySelector('.review-dialog .review-item').click()")
        time.sleep(.5)
        check("fits a phone", js("document.querySelector('.review-dialog').scrollWidth <= 375 && document.documentElement.scrollWidth <= 375"))
        shot("phone")
        room.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)
        js("document.querySelector('.review-head .review-x').click()")
        room.wait("!document.querySelector('.review-dialog')", "closed")
        check("chat draft survives", js("document.querySelector('#input').value === 'Draft before reviewing'"))
        js("document.querySelector('#review-card .review-x').click()")
        check("a hidden card stays hidden", js("document.querySelector('#review-card').hidden"))
        js("Reviews.refresh()")
        time.sleep(.3)
        check("also after a refresh", js("document.querySelector('#review-card').hidden"))
        js("Changes.toggle(true)")
        check("but stays in the list in Changes", js("document.querySelectorAll('#review-list .review-item').length") == 2, text("#review-list"))
        shot("list")
        js("document.querySelector('#review-list .review-item').click()")
        room.wait("!!document.querySelector('.review-dialog')", "opened from the list")
        js("document.querySelector('.review-dialog .review-x').click()")
        check("close restores Workspaces", js("document.querySelector('#changes-panel:not(.hidden):not([inert])') !== null"))
        js("""toggleJobsPanel();
            const jobTag = document.createElement('div');
            jobTag.textContent = '#changes';
            document.querySelector('#jobs-panel').append(jobTag);
            Tags.decorate(jobTag, [{label:'changes', type:'review', id:'r1', name:'Changes'}]);
            jobTag.querySelector('button').click()""")
        room.wait("!!document.querySelector('.review-dialog .review-item')", "review from job tag")
        js(f"{steps}[1].click()")
        room.wait(f"{field}.some(f => f.value === 'An unsent thought')", "review draft survives reopening from a job")
        for kind in ('keyDown', 'keyUp'):
            room.call('Input.dispatchKeyEvent', type=kind, key='Escape', code='Escape', windowsVirtualKeyCode=27)
        room.wait("!document.querySelector('.review-dialog')", "Escape closes the review")
        check("Escape preserves the jobs page", js("!!document.querySelector('#jobs-panel:not(.hidden):not([inert])')"))
        js("jobTag.remove(); toggleJobsPanel()")

        # Sharing: choose, see exactly what is sent, send; then the card in the chat.
        js("window.__fresh = true; Reviews.show('r1')")
        room.wait("!!document.querySelector('.review-dialog')", "the review again")
        check("an outdated review can't be shared", "Share" not in text(".review-head"))
        js("document.querySelector('.review-head .review-x').click(); Reviews.show('fresh')")
        room.wait("document.querySelector('.review-head')?.innerText.includes('Share…')", "a current one can")
        js("[...document.querySelectorAll('.review-head button')].find(b => b.textContent === 'Share…').click()")
        room.wait("!!document.querySelector('.review-share')", "the Share window")
        check("no code is selected at first, pictures can't be", js("[...document.querySelectorAll('.review-share input')].every(b => !b.checked)") and "logo.png" not in text(".review-share-files"))
        js("document.querySelector('.review-share input').click()")
        if SHOTS:  # the picture is for the docs: without the attack this test hides in the code
            js("""(w => { while (w.nextNode()) w.currentNode.data = w.currentNode.data.replace(' <img src=x onerror=window.__xss=1>', ''); })(
                document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT))""")
        shot("share")
        js("document.querySelector('.review-share .review-main').click()")
        room.wait("document.querySelector('.review-from')?.innerText.includes('Not sent yet')", "the exact preview")
        check("it says what is sent and who reads it", "the full text of 1 file" in text(".review-from") and "only on this computer" in text(".review-from"), text(".review-from"))
        check("only the selected file has code", js("__want.join()") == "app/window.py" or js("__want.length") == 1, js("__want.join()"))
        check("nothing was sent yet", not js("!!document.querySelector('.review-file-card')"))
        shot("preview")
        js("document.querySelector('.review-head .review-main').click()")
        room.wait("!!document.querySelector('#messages .review-file-card')", "the card in the chat")
        room.wait("!document.querySelector('.review-dialog')", "the window closes after sharing")
        time.sleep(1)
        check("and stays closed", not js("!!document.querySelector('.review-dialog')"))
        js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        shot("shared-card")
        js("document.querySelector('#messages .review-file-card').click()")
        room.wait("document.querySelector('.review-from')?.innerText.includes('Shared by')", "opened from the card")
        check("with its code and explanation", "the profile follows" in text(".review-dialog") and "view.page.delete()" in text(".review-lines"))
        js("[...document.querySelectorAll('.review-dialog .review-item')].find(b => b.innerText.includes('old.py')).click()")
        room.wait("document.querySelector('.review-file-view').innerText.includes('was not shared')", "a file without code says so")
        shot("shared")
        bad = js("""[null, '{}', '[]', 'x', JSON.stringify({format: 1, title: 'a', agent: 'b', files: [{path: 5}], steps: []}),
            JSON.stringify({format: 2, title: 'a', agent: 'b', files: [], steps: []})].every(t => ReviewShare.clean(t ?? '') === null)""")
        check("a wrong file is refused", bad)
        check("nothing from a shared review runs", js("window.__xss === undefined && !document.querySelector('.review-dialog img')"))
        print("Change review passed", flush=True)


if __name__ == "__main__":
    main()
