"""Re-enter an open workspace or reopen it after leaving Chat visible."""
import base64
import os
import sys
from live_harness import LiveRoom, ROOT
from panel_tools import Desk

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces

with LiveRoom(1280, 800) as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    folder = room.tmp / "notes"
    folder.mkdir()
    (folder / "todo.md").write_text("# Todo\nPrepare release notes\n")
    made = js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN},
        body:JSON.stringify({name:'notes'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / "data", made["link_id"], folder.resolve())
    js("localStorage.setItem('wingsdesk-window-chat','1'); Tags.load('general')")
    side = '#side-workspace .side-name'
    window = "document.querySelector('.workspace-window')"
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", "sidebar")
    desk.click(side)
    wait(f"!!{window}?.querySelector('[role=treeitem]')", "tree", 300)
    intro = "document.querySelector('.workspace-intro')"
    wait(f"{intro}?.checkVisibility({{visibilityProperty: true}})", "workspace guide")
    words = js(f"{intro}.innerText")
    assert words.count('Edit channels') == 1 and 'any channel' in words and 'own access settings' in words, words
    assert all(word in words for word in ('Filter the file list', 'search icon', 'Close search', 'Discussion', 'Ask an agent', 'Terminal', 'real time')), words
    assert 'Commit' not in words and 'Get started' not in words, words
    assert 'name or path' in words and 'find text across the workspace' in words, words
    assert js("document.querySelector('.wt-find').placeholder") == 'Find a file by name'
    if os.getenv("WINGSDESK_SHOTS"):
        with open(os.environ["WINGSDESK_SHOTS"], "wb") as shot:
            shot.write(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))
    for width, height in [(360, 640), (420, 640), (900, 510), (1536, 864), (1280, 800)]:
        room.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)
        wait(f"{intro}.clientHeight > 0 && {intro}.scrollWidth <= {intro}.clientWidth", "guide fits")
        assert js("""(() => {
            const b = document.querySelector('.workspace-name .workspace-search-toggle');
            const r = b.getBoundingClientRect(), tag = document.querySelector('.workspace-may').getBoundingClientRect();
            const terminal = document.querySelector(".workspace-terminal-button").getBoundingClientRect();
            if (terminal.width && terminal.left - r.right < 8) return false;
            return !document.querySelector('.workspace-modes') && r.left >= tag.right &&
                Math.abs(r.y + r.height / 2 - tag.y - tag.height / 2) <= 1 &&
                b.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
        })()"""), (width, height)
        offset = js("""(() => {
            const box = document.querySelector('.workspace-intro');
            const stage = box.parentElement.getBoundingClientRect();
            const top = box.firstElementChild.getBoundingClientRect();
            const end = box.lastElementChild.getBoundingClientRect();
            return [Math.abs(top.x + end.right - stage.left - stage.right),
                box.scrollHeight > box.clientHeight ? 0 : Math.abs(top.y + end.bottom - stage.top - stage.bottom)];
        })()""")
        assert max(offset) <= 2, (width, height, offset)
        js(f"{intro}.scrollTop = {intro}.scrollHeight")
        assert js(f"{intro}.scrollTop + {intro}.clientHeight >= {intro}.scrollHeight - 1")
        js(f"{intro}.scrollTop = 0")
    # A phrase inside the document matches only when searching file contents.
    desk.fill(".wt-find", "Prepare release notes")
    wait("document.querySelector('.wt-empty')?.textContent === 'No matches'", "filename filter skips content")
    desk.fill(".wt-find", "todo")
    wait("document.querySelector('.wt-row')?.textContent.includes('todo.md')", "filename match")
    desk.fill(".wt-find", "")
    desk.click(".workspace-search-toggle")
    assert js("document.activeElement.matches('.workspace-find') && document.querySelector('.workspace-search-toggle').ariaExpanded === 'true'")
    assert js("document.querySelector('.workspace-search-toggle').ariaLabel === 'Close search'")
    desk.fill(".workspace-find", "Prepare release notes")
    wait("document.querySelector('.workspace-hit strong')?.textContent === 'todo.md'", "text match")
    desk.click(".workspace-find-more")
    assert js("document.activeElement.matches('.workspace-find-extra input')")
    for width in (1280, 760, 375, 1280):
        room.resize(width, 800)
        wait("""(() => {
            const rect = e => e.getBoundingClientRect();
            const [a,b] = [...document.querySelectorAll('.workspace-find-extra label')];
            const box = rect(document.querySelector('.workspace-find-top .fb-box'));
            const more = rect(document.querySelector('.workspace-find-more'));
            const inputs = [a,b].map(l=>rect(l.querySelector('input')));
            const focus = getComputedStyle(a.querySelector("input"));
            if (focus.outlineStyle !== "none" || focus.borderColor === getComputedStyle(b.querySelector("input")).borderColor) return false;
            return box.width > 0 && [more.top-box.bottom,rect(a).top-more.bottom,rect(b).top-inputs[0].bottom]
                .every(g=>Math.abs(g-8)<1) && [a,b].every((l,i)=>
                    Math.abs(inputs[i].top-rect(l).top-24)<1 && Math.abs(inputs[i].width-box.width)<1);
        })()""", f"even search filter spacing at {width}")
    assert js("getComputedStyle(document.querySelector('.workspace-find-more')).borderTopColor === 'rgba(0, 0, 0, 0)'")
    if os.environ.get("SEARCH_SHOT"):
        with open(os.environ["SEARCH_SHOT"], "wb") as shot:
            shot.write(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))
    desk.key("Tab")
    assert js("document.activeElement.matches('.workspace-find-extra label:last-child input')")
    assert js("getComputedStyle(document.activeElement).outlineStyle === 'none' && getComputedStyle(document.activeElement).borderColor !== getComputedStyle(document.querySelector('.workspace-find-extra input')).borderColor")
    hit = "document.querySelector('.workspace-hit strong')?.textContent === 'todo.md'"
    miss = "!document.querySelector('.workspace-hit') && document.querySelector('.workspace-search [role=status]').textContent === 'Nothing found.'"
    include = ".workspace-find-extra label:first-child input"
    exclude = ".workspace-find-extra label:last-child input"
    desk.fill(include, "*.js")
    wait(miss, "include filters out markdown")
    desk.fill(include, "*.md")
    wait(hit, "include markdown")
    desk.fill(exclude, "todo.md")
    wait(miss, "exclude wins over include")
    desk.fill(exclude, "")
    wait(hit, "clearing exclude restores result")
    desk.fill(include, "")
    desk.click(".workspace-find-more")
    assert js("document.querySelector('.workspace-find-extra').hidden")
    desk.click(".workspace-search-toggle")
    assert js("document.activeElement.matches('.wt-find') && document.querySelector('.workspace-search-toggle').ariaExpanded === 'false'")
    assert js("document.querySelector('.workspace-search-toggle').ariaLabel === 'Search text across workspace'")
    desk.click(".workspace-search-toggle")
    assert js("document.querySelector('.workspace-find').value === 'Prepare release notes'")
    desk.key("Escape")
    wait("document.activeElement.matches('.wt-find')", "Escape returns to file names")
    wide = """(() => {
        const w=document.querySelector('.workspace-window');
        return w && !w.classList.contains('with-chat') && w.querySelector('.workspace-chat').textContent==='Chat'
            && Math.abs(w.offsetWidth-document.querySelector('#app-main').offsetWidth)<3;
    })()"""
    wait(wide, "ignore saved split from an older version", 80)
    js(f"{window}.querySelector('[role=treeitem]').dispatchEvent(new MouseEvent('click',{{bubbles:true,detail:2}}))")
    file = "document.querySelector('.workspace-file:not([hidden]) .cm-content')?.innerText.includes('Todo')"
    wait(file, "file open", 300)
    assert not js(f"{intro}.checkVisibility({{visibilityProperty: true}})")
    desk.click('.workspace-tab-x')
    wait(f"{intro}.checkVisibility({{visibilityProperty: true}})", "guide after closing the last file")
    js(f"{window}.querySelector('[role=treeitem]').dispatchEvent(new MouseEvent('click',{{bubbles:true,detail:2}}))")
    wait(file, "file reopened", 300)
    for action in ('Chat', 'Ask an agent'):
        for close in (False, True):
            js(f"""[...{window}.querySelectorAll('button')].find(b=>b.checkVisibility({{visibilityProperty: true}}) && b.textContent==='{action}').click()""")
            wait(f"{window}.classList.contains('with-chat')", action)
            draft = js("document.querySelector('#input').value")
            if close:
                desk.click('.workspace-window .review-x')
                wait(f"!{window}", "closed")
            desk.click(side)
            wait(wide + " && " + file, "full file view on return", 300)
            assert js("document.querySelector('#input').value") == draft
            print('PASS', action, 'close and reopen' if close else 'sidebar re-entry')
    assert not js('__errors.length'), js('__errors')

    # Pause restoration in a nested folder. A click during the wait must win,
    # even if the clicked tab is also scheduled for restoration.
    desk.click('.workspace-window .review-x')
    wait(f"!{window}", "closed before restoring")
    (folder / "sub").mkdir()
    (folder / "sub/saved.md").write_text("Previously active")
    js("""(() => {
        const key = 'wingsdesk-workspace-window', state = JSON.parse(localStorage.getItem(key));
        const saved = Object.values(state)[0];
        saved.tabs = ['sub/saved.md', 'todo.md'];
        saved.active = saved.tabs[0];
        localStorage.setItem(key, JSON.stringify(state));
        const mount = WorkspaceTree.mount;
        WorkspaceTree.mount = (...args) => {
            const tree = mount(...args), ensure = tree.ensure;
            tree.ensure = async path => {
                if (path === 'sub/saved.md') await new Promise(r => window.resumeFolder = r);
                return ensure(path);
            };
            return tree;
        };
    })()""")
    desk.click(side)
    wait("!!window.resumeFolder", "restore paused", 300)
    js("""[...document.querySelectorAll('.workspace-window [role=treeitem]')]
        .find(e=>e.innerText.includes('todo.md')).click()""")
    wait(file, "tree click opens file during restore", 300)
    js("resumeFolder()")
    wait("document.querySelectorAll('.workspace-tab').length===2", "both tabs restored", 300)
    assert js("document.querySelector('.workspace-tab.active .workspace-tab-name').textContent") == 'todo.md'
    assert js("document.querySelectorAll('.workspace-file').length") == 2
    assert js(file) and not js('__errors.length'), js('__errors')
