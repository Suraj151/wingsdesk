"""Changes panel against a real throwaway server, with /api/changes answered by a fixture in the page
(the server endpoint is Codex's; this pins the agreed contract on the UI side).

Checks: file list (status letters, counts, nullable counts, binary), shared-folder note, truncated
note, inline diff with line numbers and add/del rows, diff text never parsed as HTML, error mapping (409),
close/refresh, keyboard open, and phone layout. Run: ../../.tools/desktop-qt/bin/python changes_panel.py
"""
import json
import time

from diff_marks import marks
from live_harness import LiveRoom

FIXTURE = {
    "list": {"agent": "claude", "folder": "room", "branch": "dev", "head": "abc1234", "shared": True, "truncated": True,
             "files": [{"path": "src/a.py", "status": "modified", "additions": 3, "deletions": 1, "binary": False},
                       {"path": "img/logo.png", "status": "added", "additions": None, "deletions": None, "binary": True},
                       {"path": "docs/<b>x</b>.md", "status": "untracked", "additions": 2, "deletions": 0, "binary": False}]},
    "diff": {"agent": "claude", "path": "src/a.py", "binary": False, "truncated": True,
             "diff": "diff --git a/src/a.py b/src/a.py\nindex 1..2 100644\n--- a/src/a.py\n+++ b/src/a.py\n"
                     "@@ -10,3 +10,5 @@ def f():\n ctx\n-old\n+new <img src=x onerror=window.__xss=1>\n+two\n+three\n ctx2\n"},
}
MOCK = r"""
(() => {
  const F = %s, real = window.fetch;
  window.__changesCalls = [];
  window.fetch = (url, opts) => {
    const u = new URL(String(url), location.origin);
    if (u.pathname !== '/api/changes') return real(url, opts);
    window.__changesCalls.push({q: u.search, token: !!(opts && opts.headers && opts.headers['X-Session-Token'])});
    const agent = u.searchParams.get('workspace'), path = u.searchParams.get('path');
    const json = (status, body) => Promise.resolve(new Response(JSON.stringify(body), {status, headers: {'Content-Type': 'application/json'}}));
    if (u.searchParams.has('status')) return json(200, {upstream:'origin/dev', staged:2, unstaged:3, conflicts:0, ahead:2, behind:1, draft:'Update demo'});
    if (agent === 'big') return json(200, path ? {agent, path, binary: false, truncated: false, diff: '@@ -1,2000 +1,2000 @@\n' + Array.from({length: 2000}, (_, i) => ' line ' + i).join('\n')}
                                          : {agent, folder: 'big', branch: 'main', head: null, shared: false, truncated: false,
                                             files: Array.from({length: 450}, (_, i) => ({path: 'f' + i + '.txt', status: 'modified', additions: 1, deletions: 1, binary: false}))});
    if (agent !== 'claude') return json(409, {error: 'not a worktree'});
    return path ? json(200, F.diff) : json(200, F.list);
  };
})();
""" % json.dumps(FIXTURE)

OPEN = "Changes.workspace({id: '%s', channel: 'general', name: '%s'})"


def main():
    with LiveRoom() as room:
        room.call("Page.addScriptToEvaluateOnNewDocument", source=MOCK)
        room.open_page()
        a = room.register("claude")[0]
        b = room.register("codex")[0]
        assert a == "claude", a
        room.wait(f"!!document.querySelector('#status-{b}')", "agent pills")
        assert room.js("document.querySelector('#changes-panel').classList.contains('hidden')")
        room.js("document.querySelector('#changes-toggle').click()")
        assert room.js("document.querySelector('#changes-body').childElementCount") == 0, "nothing is shown until a workspace is chosen"
        assert not room.js("!!document.querySelector('#changes-panel .changes-refresh')"), "no Refresh without a file list"
        assert room.js("__changesCalls.length") == 0
        room.js(OPEN % ("claude", "demo"))
        room.wait("document.querySelectorAll('.changes-file').length === 3", "file list")
        assert room.js("document.querySelector('.changes-title h3').textContent") == "Changes in demo"
        assert room.js("__changesCalls[0].q") == "?workspace=claude&channel=general"
        assert room.js("__changesCalls.every(c => c.token)"), "requests carry the session token"
        rows = room.js("[...document.querySelectorAll('.changes-file')].map(li => [...li.children].map(c => c.textContent))")
        assert rows[0] == ["M", "src/a.py", "+3", "−1"], rows
        assert rows[1] == ["A", "img/logo.png", "bin", ""], rows
        assert rows[2][0] == "U" and rows[2][1] == "docs/<b>x</b>.md", rows
        assert not room.js("!!document.querySelector('#changes-body b')"), "file path rendered as HTML"
        text = room.js("document.querySelector('#changes-body').innerText")
        assert "branch dev" in text and "Everything that changed since the last commit." in text, text
        assert "abc1234" in room.js("document.querySelector('.changes-head').title")
        assert room.js("__changesCalls.every(c => !c.q.includes('status='))")
        room.js("document.querySelector('.changes-git summary').click()")
        room.wait("!!document.querySelector('.changes-git textarea')", "Git status")
        assert room.js("document.querySelector('.changes-git textarea').value") == "Update demo"
        assert "2 commits not pushed" in room.js("document.querySelector('.changes-git').innerText")
        room.js("document.querySelector('.changes-git summary').click()")
        assert "Shared folder" in text and "list is cut short" in text, text

        # The files stand beside the code, over the whole middle.
        box = room.js("""(() => { const at = s => document.querySelector(s).getBoundingClientRect(), p = at('#changes-panel'), m = at('#app-main'), l = at('.changes-listbox'), d = at('.changes-diffbox');
            return [p.left - m.left, p.top - m.top, p.right - m.right, p.bottom - m.bottom, l.right <= d.left, d.width > l.width * 2]; })()""")
        assert box == [0, 0, 0, 0, True, True], box

        # Open a diff with the keyboard.
        room.js("document.querySelector('.changes-file').focus()")
        room.call("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13)
        room.call("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
        room.wait("document.querySelectorAll('.changes-line').length > 5", "diff lines")
        lines = room.js("[...document.querySelectorAll('.changes-line')].map(r => [r.className.split(' ')[1], ...[...r.children].map(c => c.textContent)])")
        body = [l for l in lines if l[0] in ("ctx", "add", "del")]
        assert body[0] == ["ctx", "10", "10", " ctx"], body
        assert body[1] == ["del", "11", "", "-old"], body
        assert body[2][:3] == ["add", "", "11"], body
        assert body[-1] == ["ctx", "12", "14", " ctx2"], body
        assert not room.js("!!document.querySelector('.changes-lines img') || !!window.__xss"), "diff parsed as HTML"
        assert "Only the first part is shown" in room.js("document.querySelector('.changes-diff').innerText")
        assert room.js("document.querySelector('.changes-file.active .changes-path').textContent") == "src/a.py"
        assert room.js("document.querySelector('.changes-open').hidden"), "no editor bridge in a browser"

        marks(room, "ctx", "three", "ctx\nold\nnew <img src=x onerror=window.__xss=1>\ntwo\nthree")
        room.js("window.dispatchEvent(new Event('focus'))")
        time.sleep(.5)
        assert room.js("getSelection().toString()").strip() == "three", "a refresh of the list takes the selection away"

        # Refresh updates both the list and the file already open.
        room.js("window.beforeRefresh = __changesCalls.length; document.querySelector('.changes-refresh').click()")
        room.wait("__changesCalls.length >= beforeRefresh + 2 && document.querySelectorAll('.changes-line').length > 5", "list and diff refreshed")
        assert room.js("__changesCalls.slice(beforeRefresh).map(c => new URLSearchParams(c.q).get('path'))") == [None, 'src/a.py']

        # Close the diff, then a folder without Git maps 409 to plain words.
        room.js("document.querySelector('.changes-close').click()")
        room.wait("!document.querySelector('.changes-diff')", "diff closed")
        room.js(OPEN % ("other", "other"))
        room.wait("document.querySelector('.changes-error')?.textContent.includes('doesn’t use Git')", "409 message")

        assert room.js("document.querySelector('.changes-title .changes-refresh').checkVisibility({visibilityProperty: true})"), "can retry on error"
        # Close the panel; phone layout covers the screen when open.
        room.js("document.querySelector('#changes-panel .page-back').click()")
        room.wait("document.querySelector('#changes-panel').classList.contains('hidden')", "panel hidden")
        assert not room.js("document.querySelector('#changes-toggle').classList.contains('active')")
        room.resize(375, 740)
        room.js("Changes.show()")
        room.js(OPEN % ("claude", "demo"))
        room.wait("document.querySelectorAll('.changes-file').length === 3", "phone list")
        r = room.js("(() => { const b = document.querySelector('#changes-panel').getBoundingClientRect(); return [b.left, b.width, innerWidth]; })()")
        assert r[0] == 0 and abs(r[1] - r[2]) < 1, (r, room.js("(() => { const p = document.querySelector('#changes-panel'), s = getComputedStyle(p); return [s.position, s.width, s.minWidth, s.left, s.right, s.boxSizing, p.style.cssText, matchMedia('(max-width: 600px)').matches, innerWidth, document.documentElement.clientWidth]; })()"))
        assert room.js("document.documentElement.scrollWidth <= innerWidth + 1"), "horizontal overflow on phone"
        for width in (375, 1280):
            room.resize(width, 800)
            room.wait("""(() => {
                const buttons = document.querySelectorAll('#changes-panel .changes-refresh');
                const button = buttons[0], list = document.querySelector('.changes-listbox').getBoundingClientRect();
                const b = button.getBoundingClientRect();
                return buttons.length === 1 && !!button.closest('.changes-title') &&
                    b.bottom <= list.top + 1 && b.left >= list.left - 1 && b.right <= list.right + 1;
            })()""", f"one Refresh above the list at {width}")

        # Joined channels use the short label even in a window with a desktop bridge.
        room.js("""window.oldSharedIs = Shared.is; Shared.is = () => true;
            window.pywebview = {api: {workspace_paths: () => { window.lookedUp = true; return {}; }}};
            Changes.workspace({id:'claude', channel:'joined', name:'demo', linkId:'guest-token'})""")
        room.wait("document.querySelector('.changes-head strong')?.textContent === 'room'", "joined channel fallback")
        assert not room.js("!!window.lookedUp")
        room.js("Shared.is = window.oldSharedIs")

        # An old desktop answer must never label a different workspace. No link token in HTTP.
        room.js("""window.pywebview = {api: {workspace_paths: ([t]) => new Promise(done => {
            window.finishPath = () => done({[t]: '/private/first/room'});
        })}}; Changes.workspace({id:'claude', channel:'general', name:'demo', linkId:'first-token'})""")
        room.wait("!!window.finishPath", "desktop lookup started")
        # Large lists and diffs render in chunks; no idle polling.
        room.js(OPEN % ("big", "big"))
        room.wait("document.querySelectorAll('.changes-file').length === 200", "first file chunk")
        assert room.js("document.querySelector('.changes-listbox .changes-more').textContent") == "Show 200 more files"
        room.js("window.finishPath(); delete window.pywebview")
        assert room.js("document.querySelector('.changes-head strong').textContent") == "big"
        assert not room.js("__changesCalls.some(c => c.q.includes('first-token') || c.q.includes('private'))")
        assert not room.js("document.querySelector('.changes-head').title"), "no commit yet"
        room.js("document.querySelector('.changes-listbox .changes-more').click()")
        room.js("document.querySelector('.changes-listbox .changes-more').click()")
        assert room.js("document.querySelectorAll('.changes-file').length") == 450
        assert room.js("document.querySelector('.changes-listbox .changes-more').hidden")
        room.js("document.querySelector('.changes-file').click()")
        room.wait("document.querySelectorAll('.changes-line').length === 800", "first diff chunk (800 rows)")
        list_node = room.js("(window.__listRef = document.querySelector('.changes-files'), true)")
        room.js("document.querySelectorAll('.changes-file')[1].click()")
        room.wait("document.querySelector('.changes-diff .changes-path').textContent === 'f1.txt' && document.querySelectorAll('.changes-line').length === 800", "second diff")
        assert room.js("window.__listRef === document.querySelector('.changes-files') && document.querySelectorAll('.changes-file').length === 450"), "file list rebuilt when switching diffs"
        before = room.js("__changesCalls.length")
        time.sleep(2.5)
        assert room.js("__changesCalls.length") == before, "panel polls while idle"
        room.js("Changes.toggle(false)")
        print("Changes panel passed (list, notes, diff, escaping, keyboard, 409, phone)", flush=True)


if __name__ == "__main__":
    main()
