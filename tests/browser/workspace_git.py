"""Git in the workspace window, as in VS Code: + and − on a file and on a group, fold the groups, refresh, commit.
Also: every dividing line lights up with the same thin line on hover."""
import os
import sys
from live_harness import LiveRoom, ROOT
from panel_tools import Desk

sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from submodule_fixture import nested, git
from wingsdesk.server import workspaces


with LiveRoom(1440, 860) as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    folder = nested(room.tmp).resolve()
    git(folder, "config", "user.name", "test")
    git(folder, "config", "user.email", "test@example.org")
    (folder / 'hello.txt').write_text('hello')
    partial = folder / 'partial.txt'
    partial.write_text('index_only_version\n')
    git(folder, 'add', 'partial.txt')
    partial.write_text('worktree_only_version\n')
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'station'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder)
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "sidebar")
    # Exercise a terminal status refresh after the Git controls have loaded.
    js("""(() => {
        const mount = TerminalPair.mount;
        TerminalPair.mount = opts => {
            window.refreshTerminalGuide = opts.onChange;
            return mount(opts);
        };
    })()""")
    desk.click('#side-workspace .side-name')
    wait("!!document.querySelector('.wt-commit:not([hidden])')", "commit box for an own Git workspace")
    js("window.toasts = []; const t = window.showToast; window.showToast = (m, k) => { toasts.push(m); return t?.(m, k); }")

    rows = "[...document.querySelectorAll('.wt-row[data-group]')].map(r => r.dataset.group + ':' + r.dataset.path)"
    has = lambda group, path: f"{rows}.includes('{group}:{path}')"
    button = lambda group, path: f"document.querySelector('.wt-row[data-group=\"{group}\"][data-path=\"{path}\"] .wt-git')"

    assert "Commit" in js("document.querySelector('.workspace-intro').innerText")
    assert js("""(() => {
        for (let i = 0; i < 50; ++i) refreshTerminalGuide();
        return [...document.querySelectorAll('.workspace-intro li')]
            .filter(li => li.textContent.includes('then Commit')).length === 1;
    })()"""), 'terminal status updates must preserve exactly one Git tip'
    # A partially staged file has two independent comparisons in the same tab.
    for group, caption in [('unstaged', 'Staged file → Working file'), ('staged', 'Last commit → Staged file')]:
        wait(has(group, 'partial.txt'), group)
        js(button(group, 'partial.txt') + ".closest('.wt-row').click()")
        wait(f"document.body.innerText.includes('{caption}')", caption)
        wait("document.querySelector('.diff-frame')?.textContent.includes('index_only_version')", group)
        assert js("document.querySelector('.diff-frame').textContent.includes('worktree_only_version')") == (group == 'unstaged')
        if os.environ.get("WINGSDESK_DIFF_SHOTS"):
            import base64
            from pathlib import Path
            target = Path(os.environ["WINGSDESK_DIFF_SHOTS"]) / f"workspace-{group}.png"
            target.write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))
    # Refresh and reopening the same file must preserve the active discussion.
    desk.click((".workspace-file:not([hidden]) .workspace-views button", "Discussion"))
    discussion = """document.querySelector('.workspace-file:not([hidden]) .workspace-views button[aria-pressed="true"]')?.textContent.startsWith('Discussion')"""
    wait(discussion, "discussion open")
    js("WorkspaceWindow.current().refresh()")
    assert js(discussion), "refresh changed view"
    js("WorkspaceWindow.current().show('partial.txt', 0)")
    assert js(discussion), "same-file navigation changed view"
    js(button('staged', 'partial.txt') + ".click()")
    wait("!" + has('staged', 'partial.txt'), "partial unstaged")
    # 1. Nothing staged: Commit is off and says why.
    wait(has('unstaged', 'same.txt') + " && " + has('unstaged', 'hello.txt'), "unstaged files")
    assert js("document.querySelector('.wt-commit-button').disabled") is True
    # The entire shortcut must fit when the pane is narrow, before any typing.
    for width in (180, 210, 240, 260, 310, 420):
        metrics = js("""(() => {
            const m = document.querySelector('.wt-commit-message'), box = m.parentElement;
            const b = box.querySelector('button');
            box.style.width = '%dpx';
            const result = [m.scrollHeight - m.clientHeight, box.scrollWidth - box.clientWidth,
                            b.getBoundingClientRect().height, m.clientWidth, m.clientHeight];
            box.style.width = '';
            return result;
        })()""" % width)
        assert metrics[:3] == [0, 0, 30], (width, metrics)
    # A taller message box (dragged by its corner) leaves Commit at one line, at the top.
    sizes = js("(() => { const m = document.querySelector('.wt-commit-message'), b = document.querySelector('.wt-commit-button');"
               " const before = b.getBoundingClientRect().height; m.style.height = '110px';"
               " const r = b.getBoundingClientRect(), t = m.getBoundingClientRect(); m.style.height = '';"
               " return [before, r.height, Math.round(r.top - t.top), t.height]; })()")
    assert sizes[0] == sizes[1] <= 32 and sizes[2] == 0 and sizes[3] >= 100, sizes

    # 2. + on a file stages it; − unstages it again.
    js(button('unstaged', 'same.txt') + ".click()")
    wait(has('staged', 'same.txt') + " && !" + has('unstaged', 'same.txt'), "same.txt staged")
    assert "M  same.txt" in git(folder, "status", "--porcelain")
    js(button('staged', 'same.txt') + ".click()")
    wait(has('unstaged', 'same.txt') + " && !" + has('staged', 'same.txt'), "same.txt unstaged")

    # The group buttons can be seen without hovering, as in the owner's request.
    assert js("[...document.querySelectorAll('.wt-group-head .wt-git')].every(b => getComputedStyle(b).visibility === 'visible')") is True
    # 2b. Two quick clicks one after the other: both are done.
    js(button('unstaged', 'same.txt') + ".click(); " + button('unstaged', 'hello.txt') + ".click()")
    wait(has('staged', 'same.txt') + " && " + has('staged', 'hello.txt'), "both staged")
    js("[...document.querySelectorAll('.wt-group-head')].find(h => h.textContent.includes('Staged (')).querySelector('.wt-git').click()")
    wait("!" + rows + ".some(r => r.startsWith('staged:'))", "both unstaged")

    # 3. Stage all from the group's heading; the heading folds and unfolds its group.
    js("[...document.querySelectorAll('.wt-group-head')].find(h => h.textContent.includes('Unstaged')).querySelector('.wt-git').click()")
    # A dirty submodule without a new commit has nothing to stage: it stays under Unstaged, as in Git.
    wait("!" + rows + ".some(r => r.startsWith('unstaged:') && r !== 'unstaged:apps/firmware') && " + has('staged', 'hello.txt') + " && " + has('staged', 'same.txt'), "everything staged")
    js("[...document.querySelectorAll('.wt-group-head')].find(h => h.textContent.includes('Staged (')).click()")
    wait("!" + rows + ".some(r => r.startsWith('staged:'))", "Staged folded")
    js("[...document.querySelectorAll('.wt-group-head')].find(h => h.textContent.includes('Staged (')).click()")
    wait(has('staged', 'hello.txt'), "Staged unfolded")

    # 4. Unstage all, then stage only hello.txt and commit it with a message (Ctrl+Enter).
    js("[...document.querySelectorAll('.wt-group-head')].find(h => h.textContent.includes('Staged (')).querySelector('.wt-git').click()")
    wait("!" + rows + ".some(r => r.startsWith('staged:'))", "everything unstaged")
    js(button('unstaged', 'hello.txt') + ".click()")
    wait(has('staged', 'hello.txt'), "hello.txt staged")
    if os.environ.get("WINGSDESK_SHOTS"):
        js(f"document.querySelector('.wt-row[data-group=\"unstaged\"][data-path=\"same.txt\"]')?.classList.add('wt-shot')")
        room.call("Input.dispatchMouseEvent", type="mouseMoved", **dict(zip("xy", js("(r => [r.x + r.width/2, r.y + r.height/2])(document.querySelector('.wt-row[data-group=\"unstaged\"][data-path=\"same.txt\"]').getBoundingClientRect())"))))
        import base64, time
        time.sleep(.5)
        open(os.environ["WINGSDESK_SHOTS"], "wb").write(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))
    js("document.querySelector('.wt-commit-message').focus()")
    room.call("Input.insertText", text="Add hello")
    wait("!document.querySelector('.wt-commit-button').disabled", "Commit on")
    for kind in ("rawKeyDown", "keyUp"):
        room.call("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", windowsVirtualKeyCode=13, modifiers=2)
    wait("!" + has('staged', 'hello.txt') + " && document.querySelector('.wt-commit-message').value === ''", "committed")
    assert git(folder, "log", "-1", "--format=%s").strip() == "Add hello"
    status = git(folder, "status", "--porcelain")
    assert "same.txt" in status, status  # what was not staged stays as it was
    assert " M apps/firmware" in status or " m apps/firmware" in status, status  # a dirty submodule without a new commit stays unstaged
    assert "MM same.txt" in git(folder / "apps/firmware", "status", "--porcelain"), "the submodule's own index stays intact"

    # 5. Refresh shows a change made outside the app at once.
    (folder / 'outside.txt').write_text('made in another editor')
    js("document.querySelector('.wt-refresh').click()")
    wait(has('unstaged', 'outside.txt'), "refresh lists the new file")

    # 6. A stale click: the file was staged elsewhere meanwhile. The list is shown as it really is.
    git(folder, "add", "outside.txt")
    js(button('unstaged', 'outside.txt') + ".click()")
    wait(has('staged', 'outside.txt'), "list follows the real state")

    # 6b. Counts are Git's own: a staged file hidden here (a key-like name) is counted and named a
    # hidden one, never listed. The header counts each changed file once, as `git status` does.
    (folder / '.gitignore').write_text('notes/\n')
    (folder / 'notes').mkdir()
    (folder / 'notes' / 'plan.md').write_text('tracked though ignored')
    (folder / 'deploy.key').write_text('not a real key')
    git(folder, "add", "-f", "notes/plan.md", "deploy.key", ".gitignore")
    js("document.querySelector('.wt-refresh').click()")
    lines = git(folder, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none").splitlines()
    staged = sum(1 for l in lines if l[0] not in " ?"); unstaged = sum(1 for l in lines if l[1] != " ")
    wait("[...document.querySelectorAll('.wt-row')].some(r => r.textContent.includes('not listed here'))", "hidden staged files counted")
    heads = js("[...document.querySelectorAll('.wt-group-head')].map(h => h.textContent.trim())")
    assert any(f"Staged ({staged})" in h for h in heads), (heads, staged)
    notes = js("[...document.querySelectorAll('.wt-row')].map(r => r.textContent).filter(t => t.includes('not listed here'))")
    assert notes and notes[0].startswith("1 not listed here") and "Still staged" in notes[0], notes
    assert not js(has('staged', 'deploy.key'))
    assert all(js(has('staged', p)) for p in ('notes/plan.md', '.gitignore'))
    total = js("+document.querySelector('.wt-count').textContent.replace(/[^0-9]/g, '')")
    assert total == len(lines), (total, lines)
    assert f"{staged} staged, {unstaged} unstaged" in js("document.querySelector('.wt-count').title")
    git(folder, "reset", "-q", "notes/plan.md", "deploy.key", ".gitignore")

    # 7. Every dividing line lights up with the same 3 px line.
    js("document.querySelector('.workspace-terminal-button').click()")
    wait("!!document.querySelector('.workspace-terminal:not([hidden]) .workspace-terminal-line')", "terminal panel")
    widths = []
    for sel in ('.workspace-tree-divider', '.workspace-terminal-line', '.wt-split'):
        box = js(f"(()=>{{const r=document.querySelector('{sel}')?.getBoundingClientRect(); return r && r.width ? [r.x+r.width/2, r.y+r.height/2] : null}})()")
        if not box:
            continue
        room.call("Input.dispatchMouseEvent", type="mouseMoved", x=box[0], y=box[1])
        size = js(f"(e => e.matches('.wt-split') ? getComputedStyle(e, '::before').height : getComputedStyle(e).backgroundSize)(document.querySelector('{sel}'))")
        widths.append((sel, size))
        room.call("Input.dispatchMouseEvent", type="mouseMoved", x=5, y=5)
    thin = {s: ('3px' in v) for s, v in widths}
    assert all(thin.values()), widths
    assert js("toasts.filter(t => !/moved on/.test(t))") == [], js("toasts")  # only the stale click in step 6 may say so
    print('workspace git passed', widths)
