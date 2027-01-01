"""Agents, Approvals and Settings as pages in the middle: every way in and out, and that they use the room they have."""
import json
import os
from pathlib import Path
import time

from every_page import House
from live_harness import OPENED, ROOT, LiveRoom, file_text, open_file, wait_text
from page_tools import check, click, finish, key, soon, write

AGENTS = [dict(name=n, label=l, provider=p, state=s, model=m, models=["default", "opus"], nextModel="default", preset="default", updated=time.time(),
               choices=["default", "auto-review"], context_left=61, tokens=100883, weekly_left=100, reset=time.time() + 5e5, permissions="default",
               registered_at=1, children=[dict(name=f"worker {i}", state="working", updated=time.time()) for i in range(3)])
          for n, l, p, s, m in (("codex", "Codex", "codex", "idle", "gpt-6.3-astra"), ("claude", "Claude", "claude", "working", "claude-opus-5-5"),
                                ("gemini", "Gemini", "gemini", "offline", "default"))]
FAKE = """(() => { const real = window.fetch, agents = %s;
  window.fetch = (u, o) => String(u).startsWith('/api/overview') && !String(u).includes('preset') ? Promise.resolve(new Response(JSON.stringify({agents}), {headers: {'Content-Type': 'application/json'}})) : real(u, o);
  window.pywebview = {api: Object.fromEntries(['open_terminal', 'request_permissions', 'request_switch', 'request_compact', 'request_stop'].map(n => [n, async () => true]))}; })()"""
PAGES = {"agents": ("#overview-toggle", "#agent-overview"), "approvals": ("#approvals-toggle", "#approvals-dialog"), "settings": ("#settings-toggle", "#settings-dialog")}
SHOTS = os.environ.get("WD_SHOTS")


def shot(room, name):
    if SHOTS:
        import base64
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        (Path(SHOTS) / f"{name}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot")["data"]))


def opened(room):
    return room.js("[...document.querySelectorAll('.tool-page:not(.hidden)')].map(p => p.id.split('-')[0])")


with LiveRoom() as room:
    room.resize(1440, 880)
    room.open_page()
    room.wait("ws?.readyState === 1 && !historyLoading", "connected")
    room.js(FAKE % json.dumps(AGENTS))
    room.js("AgentsPanel.refresh(true)")
    for i in range(40):
        room.js(f"ws.send(JSON.stringify({{type: 'message', text: 'line {i}\\n\\nmore', sender: 'user', channel: 'general'}}))")
    room.wait("document.querySelectorAll('#messages .message').length >= 40", "messages")
    room.js("(() => { const i = document.querySelector('#input'); i.focus(); i.value = 'half a thought'; i.dispatchEvent(new Event('input')); document.querySelector('#timeline').scrollTop = 300; })()")
    where = None  # it glides there, slowly on a busy computer
    while where != (now := room.js("document.querySelector('#timeline').scrollTop")):
        where = now
        time.sleep(.5)

    def as_before(what):
        soon(room, "!document.querySelector('.tool-page:not(.hidden)') && !document.querySelector('#app-main').classList.contains('page-open')", f"{what}: back in the chat")
        check(f"{what}: draft and place are kept", room.js("[document.querySelector('#input').value, document.querySelector('#timeline').scrollTop]") == ["half a thought", where],
              room.js("[document.querySelector('#input').value, document.querySelector('#timeline').scrollTop]"))

    for name, (button, dialog) in PAGES.items():
        ways = {"Escape": lambda: key(room, "Escape"), "the ×": lambda: click(room, f"{dialog} .page-close"), "Back to chat": lambda: click(room, f"{dialog} .page-back"),
                "the same button": lambda b=button: click(room, b), "the open channel": lambda: click(room, ".channel-sidebar-row[data-channel=general], #channel-sidebar-list [data-channel=general]")}
        for way, act in ways.items():
            click(room, button)
            soon(room, f"document.querySelector('{dialog}').checkVisibility({{visibilityProperty: true}}) && !document.querySelector('{dialog}').matches(':modal')", f"{name}: opens as a page")
            check(f"{name}: its button is marked", room.js(f"document.querySelector('{button}').getAttribute('aria-current')") == "page")
            act()
            as_before(f"{name}, {way}")
            check(f"{name}: its button is not marked any more", room.js(f"document.querySelector('{button}').getAttribute('aria-current')") is None)
        click(room, button)
        box = room.js(f"(r => [r.left, r.top, r.right, r.bottom])(document.querySelector('{dialog}').getBoundingClientRect())")
        side = room.js("document.querySelector('#channel-sidebar').getBoundingClientRect().right")
        check(f"{name}: fills the middle, the left panel stays", abs(box[0] - side) <= 1 and box[2] >= 1439 and box[3] >= 879, [box, side])
        time.sleep(.3)
        shot(room, f"{name}-1440")
    # one page at a time, straight from one to the next
    check("only the last one is open", opened(room) == ["settings"], opened(room))
    click(room, "#overview-toggle")
    soon(room, "!document.querySelector('#settings-dialog').open && document.querySelector('#agent-overview').open", "from Settings straight to Agents")
    click(room, "#rules-toggle")
    time.sleep(.3)
    check("a rule opens instead", opened(room) == [], opened(room))
    room.js("closePages()")

    # --- Agents uses the width ---
    click(room, "#overview-toggle")
    soon(room, "document.querySelectorAll('.ov-pickitem').length === 3 && !!document.querySelector('.ov-settings')", "three agents")
    check("no scrolling at 1440 x 880", room.js("(b => b.scrollHeight <= b.clientHeight + 1)(document.querySelector('#agent-overview .tool-body'))"),
          room.js("(b => [b.scrollHeight, b.clientHeight])(document.querySelector('#agent-overview .tool-body'))"))
    check("list, agent and next launch are side by side", room.js("""(() => { const r = s => document.querySelector(s).getBoundingClientRect();
        return r('.ov-pick').right <= r('.ov-agent').left && r('.ov-metrics').right <= r('.ov-settings').left; })()"""))
    click(room, ".ov-pickitem[data-agent=claude]")
    soon(room, "document.querySelector('.ov-agent').dataset.agent === 'claude'", "another agent")
    room.js("document.querySelector('#ov-search').focus()")
    room.call("Input.insertText", text="gem")
    soon(room, "document.querySelector('.ov-agent')?.dataset.agent === 'gemini'", "search")
    key(room, "Escape")
    time.sleep(.2)
    check("Escape first empties the search", room.js("document.querySelector('#agent-overview').open && document.querySelector('#ov-search').value === ''"))
    key(room, "Escape")
    as_before("Escape in the empty search")

    # --- the settings of the pages beside the chat stay theirs ---
    room.js("localStorage.setItem('wingsdesk-page-beside', '1')")
    room.call("Page.reload")
    room.wait("window.ws?.readyState === 1 && !historyLoading", "again")
    room.js(FAKE % json.dumps(AGENTS))
    click(room, "#side-head-workspace ~ .side-list .side-more, #side-workspace .side-more")
    soon(room, "document.querySelector('#app-main').classList.contains('beside') && !document.querySelector('#changes-panel').classList.contains('hidden')", "workspaces beside the chat")
    click(room, "#settings-toggle")
    soon(room, "!document.querySelector('#app-main').classList.contains('beside') && document.querySelector('#settings-dialog').clientWidth > 1000", "Settings takes the whole width")
    key(room, "Escape")
    soon(room, "document.querySelector('#app-main').classList.contains('beside') && !document.querySelector('#settings-dialog').open", "and the choice is kept")

    # --- small windows ---
    for width, height in ((1024, 600), (760, 900), (375, 740)):
        room.resize(width, height)
        time.sleep(.3)
        for name, (button, dialog) in PAGES.items():
            room.js(f"document.querySelector('{button}').click()")
            soon(room, f"document.querySelector('{dialog}').open", f"{name} at {width}")
            time.sleep(.3)
            shot(room, f"{name}-{width}")
            wide = room.js(f"""[...document.querySelectorAll('{dialog} *')].filter(e => e.checkVisibility({{visibilityProperty: true}}) && (r => r.width && (r.right > innerWidth + 1 || r.left < -1))(e.getBoundingClientRect())).map(e => e.id || e.className || e.tagName).slice(0, 4)""")
            check(f"{name} at {width}: nothing is cut off", not wide and room.js("document.documentElement.scrollWidth <= innerWidth"), wide)
            check(f"{name} at {width}: there is a way back", room.js(f"document.querySelector('{dialog} .page-close').checkVisibility({{visibilityProperty: true}})"))
            key(room, "Escape")
            soon(room, f"!document.querySelector('{dialog}').open", f"{name} at {width} closes")
    check("no page errors", room.js("window.__errors || []") == [], room.js("window.__errors"))

# --- Above a file, a review or a question: the same page in the middle, never a popup, and the way back leads there ---
PAIR = (ROOT / "static/owner.html").read_text().replace("<form hidden>", "<form>").replace("<head>", "<head><style>" + (ROOT / "static/owner.css").read_text() + "</style>")
DIALOGS = {**{name: dialog for name, (_, dialog) in PAGES.items()}, "decisions": "#expect-decisions", "guide": "#guide-dialog", "members": "#members-dialog"}
WAYS = {  # every way to a page while a file is open
    "the button of Approvals": ("approvals", "document.querySelector('#approvals-toggle').click()"),
    "1 approval waiting": ("approvals", "document.querySelector('.workspace-window .waits-above').click()"),
    "the button of Agents": ("agents", "document.querySelector('#overview-toggle').click()"),
    "an agent's name": ("agents", "AgentsPanel.focus('claude')"),
    "the button of Settings": ("settings", "document.querySelector('#settings-toggle').click()"),
    "Help, Keyboard shortcuts": ("settings", "SettingsDialog.open('shortcuts')"),
    "Settings, Open Approvals": ("approvals", "SettingsDialog.open('agents'); [...document.querySelectorAll('#settings-dialog button')].find(b => b.textContent.startsWith('Open Approvals')).click()"),
    "Ctrl+,": ("settings", None),
    "Decisions": ("decisions", "Expect.decisions()"),
    "Help, Guide": ("guide", "toggleHelp()"),
    "Members": ("members", "document.querySelector('#members-btn').click()"),
}
with House(1521, 867) as house:
    room, js = house.room, house.room.js
    js("""(() => { const real = window.fetch, a = {name: 'codex', label: 'Codex', provider: 'codex', state: 'approval', approval: 'Run the tests?', registered_at: 1, updated: Date.now() / 1000};
        window.fetch = (u, o) => String(u).startsWith('/api/overview') && !String(u).includes('preset') ? Promise.resolve(new Response(JSON.stringify({agents: [a, {...a, name: 'claude', label: 'Claude', state: 'idle', approval: null}]}), {headers: {'Content-Type': 'application/json'}})) : real(u, o);
        AgentsPanel.refresh(true); })()""")
    house.go("files")
    open_file(room, "src/cart.py")
    wait_text(room, "TAX = 0.20\n\n\ndef total(net):\n    return round(net * (1 + TAX), 2)\n", "the file")
    js(f"{OPENED}.querySelector('.cm-content').focus()")
    write(room, "# half a thought")
    js("window.kept = document.querySelector('.workspace-window'); document.querySelector('.wt-find').value = 'car'; 0")
    text = file_text(room)
    check("typed in the file", "# half a thought" in text, text)
    MIDDLE = """(s => { const d = document.querySelector(s), r = d.getBoundingClientRect(), m = document.querySelector('.workspace-window').getBoundingClientRect(), b = d.querySelector('.tool-body');
        const bad = [];
        if (!d.open || document.querySelector('dialog:modal')) bad.push('popup');
        if (Math.abs(r.left - m.left) > 1 || Math.abs(r.right - m.right) > 2 || Math.abs(r.top - m.top) > 1 || Math.abs(r.bottom - m.bottom) > 1) bad.push('not in the place of the file: ' + [r.left, r.right, m.left, m.right]);
        if (b.scrollWidth > b.clientWidth + 1) bad.push('wider than the page: ' + b.scrollWidth + '>' + b.clientWidth);
        if (!d.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2))) bad.push('covered');
        if (!d.contains(document.activeElement)) bad.push('keyboard elsewhere: ' + document.activeElement.outerHTML.slice(0, 80));
        return bad.join('; '); })(%s)"""
    for width, height in ((1521, 867), (1024, 600), (760, 900), (375, 740)):
        room.resize(width, height)
        for beside in (False, True) if width > 900 else (False,):
            spot = f"{width}{', chat beside' if beside else ''}"
            if width > 900:
                js(f"document.querySelector('.workspace-window').classList.contains('with-chat') === {json.dumps(beside)} || [...document.querySelectorAll('.workspace-corner button')].find(b => /chat/i.test(b.textContent)).click()")
            for way, (name, act) in WAYS.items():
                dialog = DIALOGS[name]
                js(f"{OPENED}.querySelector('.cm-content').focus()")
                if way == "1 approval waiting":
                    if room.js("document.querySelector('#approvals-toggle').checkVisibility({visibilityProperty: true}) && !document.querySelector('.workspace-window .waits-above')"):
                        js("document.querySelector('.wt-find').focus(); 0")
                    soon(room, "!!document.querySelector('.workspace-window .waits-above')", f"{spot}: the waiting approval is offered in the file")
                    js(f"{OPENED}.querySelector('.cm-content').focus()")
                js(act + "; 0") if act else key(room, ",", 2)
                soon(room, f"document.querySelector('{dialog}').open", f"{spot}, {way}: opens")
                time.sleep(.15)
                bad = js(MIDDLE % json.dumps(dialog))
                check(f"{spot}, {way}: a page in the place of the file", not bad, bad)
                if beside:
                    check(f"{spot}, {way}: the chat stays usable", js("(i => i.checkVisibility({visibilityProperty: true}) && !i.closest('[inert]') && i.contains(document.elementFromPoint(i.getBoundingClientRect().left + 9, i.getBoundingClientRect().top + 9)))(document.querySelector('#input'))"))
                if name == "approvals":
                    js(f"(f => {{ f.hidden = false; f.srcdoc = {json.dumps(PAIR)}; }})(document.querySelector('#ov-panel')); 0")
                    soon(room, "!!document.querySelector('#ov-panel').contentDocument?.querySelector('form button')", f"{spot}: the pairing row")
                    seen = js("""(() => { const f = document.querySelector('#ov-panel'), b = f.contentDocument.querySelector('form button'); b.scrollIntoView({block: 'center'});
                        const o = f.getBoundingClientRect(), r = b.getBoundingClientRect(), d = document.querySelector('#approvals-dialog').getBoundingClientRect();
                        return [b.textContent, r.width > 20, o.left + r.left >= d.left, o.left + r.right <= d.right, o.top + r.bottom <= d.bottom, o.top + r.top >= d.top]; })()""")
                    check(f"{spot}, {way}: Pair is fully in sight", seen == ["Pair", True, True, True, True, True], seen)
                    if way == "1 approval waiting":
                        shot(room, f"approvals-over-file-{width}{'-beside' if beside else ''}")
                    js("(f => { f.hidden = true; f.removeAttribute('srcdoc'); })(document.querySelector('#ov-panel')); 0")
                    js(f"document.querySelector('{dialog} .page-close').focus()")
                key(room, "Escape") if way != "Members" else js(f"document.querySelector('{dialog} .page-close').click()")
                soon(room, f"!document.querySelector('{dialog}').open", f"{spot}, {way}: closes")
                check(f"{spot}, {way}: back in the same file, text and cursor kept", js(f"kept.open && !kept.inert && {OPENED}.querySelector('.cm-content') === document.activeElement && document.querySelector('.wt-find').value === 'car'")
                      and file_text(room) == text, js("[kept.open, kept.inert, document.activeElement.outerHTML.slice(0, 90)]"))
    room.resize(1280, 800)
    # a question that is open waits, filled in, and hears nothing of it
    js("""(() => { const d = document.createElement('dialog'); d.id = 'form'; d.innerHTML = '<input><button>Send</button>'; d.onclose = () => { window.closedForm = (window.closedForm || 0) + 1; };
        document.body.append(d); d.showModal(); d.firstChild.value = 'half filled in'; d.firstChild.focus(); })()""")
    soon(room, "!!document.querySelector('#form .waits-above')", "offered in a question too")
    js("document.querySelector('#form .waits-above').click()")
    time.sleep(.3)
    check("above a question: the page, no popup", not js(MIDDLE % "'#approvals-dialog'"), js(MIDDLE % "'#approvals-dialog'"))
    js("document.querySelector('#overview-toggle').click()")
    time.sleep(.3)
    check("on to Agents: the question still waits", js("document.querySelector('#agent-overview').open && !document.querySelector('#approvals-dialog').open && !document.querySelector('dialog:modal')"))
    key(room, "Escape")
    time.sleep(.3)
    check("then the question is back as it was", js("(d => d.matches(':modal') && d.firstChild.value === 'half filled in' && document.activeElement === d.firstChild && !window.closedForm)(document.querySelector('#form'))"),
          js("[document.querySelector('#form').matches(':modal'), document.activeElement.outerHTML.slice(0, 80), window.closedForm]"))
    js("document.querySelector('#form').close()")
    soon(room, "window.closedForm === 1", "and closing it is heard once")
    js("document.querySelector('#form').remove()")
    # a file that closes itself leaves the page
    js("document.querySelector('#settings-toggle').click()")
    js("closeReader()")
    check("the file closed below: the page stays", js("document.querySelector('#settings-dialog').open && !document.querySelector('.page-above') && !document.querySelector('.workspace-window')"))
    key(room, "Escape")
    # Decisions belongs to Rules
    house.go("rules")
    js("document.querySelector('#rules-decisions').focus(); document.querySelector('#rules-decisions').click()")
    soon(room, "document.querySelector('#expect-decisions').open && !document.querySelector('#expect-decisions [role=status]')", "Decisions from Rules")
    key(room, "Escape")
    soon(room, "!document.querySelector('#expect-decisions').open && !document.querySelector('#rules-panel').matches('.hidden, [inert]') && document.activeElement.id === 'rules-decisions'", "back in Rules, on its button")
    js("document.querySelector('#rules-decisions').click()")
    js("switchChannel('garden')")
    soon(room, "activeChannel === 'garden' && !document.querySelector('#app-main').classList.contains('page-open')", "another channel closes both")
    # Every pair and every three of them, in every order: the last one is on top and in use, and nothing stays locked at the end.
    house.reset()
    bad = js("""(async () => {
        const $ = s => document.querySelector(s), main = $('#app-main'), rest = () => new Promise(r => setTimeout(r, 0));
        const ways = {rules: [() => $('#rules-panel').matches('.hidden, [inert]') ? pageButton('rules-panel') : 0, '#rules-panel'], jobs: [() => $('#jobs-panel').matches('.hidden, [inert]') ? pageButton('jobs-panel') : 0, '#jobs-panel'],
            decisions: [() => Expect.decisions(), '#decisions-page'], approvals: [() => $('#approvals-toggle').click(), '#approvals-page'], agents: [() => $('#overview-toggle').click(), '#agents-page'],
            settings: [() => SettingsDialog.open(), '#settings-page'], guide: [() => toggleHelp(), '#guide-page'], members: [() => $('#members-btn').click(), '#members-page'], skills: [() => Skills.open(), '#skills-page']};
        const names = Object.keys(ways), orders = [], out = [];
        for (const a of names) for (const b of names) { if (a !== b) { orders.push([a, b]); for (const c of names) if (c !== b) orders.push([a, b, c]); } }
        for (const order of orders) {
            for (const name of order) {
                ways[name][0](); await rest(); await rest();
                const e = $(ways[name][1]), r = main.getBoundingClientRect(), top = document.elementFromPoint(r.left + r.width / 2, r.top + 80);
                if (!e?.contains(top)) out.push(order.join(' > ') + ': ' + name + ' is not on top but ' + (top?.closest('#app-main > *')?.id || top?.tagName));
            }
            for (let i = 0; i < 5; i++) { (document.activeElement || document.body).blur?.(); document.body.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true})); await rest(); await rest(); }
            const left = [...main.children].filter(e => e.inert || e.matches('.page-above') || e.matches('aside:not(.hidden), dialog[open]')).map(e => e.id || e.className);
            if (left.length || main.classList.contains('page-open')) { out.push(order.join(' > ') + ': left behind ' + left); [...main.children].forEach(e => { e.inert = false; }); closeReader(); closePages(true); await rest(); }
        }
        return [orders.length, out.length, out.slice(0, 12)]; })()""")
    check(f"{bad[0]} stacks of two and three pages: the last on top, nothing locked afterwards", bad[1] == 0 and bad[0] > 500, bad)
    check("no page errors above windows", js("window.__errors || []") == [], js("window.__errors"))
finish("tool_pages")
