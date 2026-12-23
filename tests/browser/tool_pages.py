"""Agents, Approvals and Settings as pages in the middle: every way in and out, and that they use the room they have."""
import json
import os
from pathlib import Path
import time

from live_harness import LiveRoom
from page_tools import check, click, finish, key, soon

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
finish("tool_pages")
