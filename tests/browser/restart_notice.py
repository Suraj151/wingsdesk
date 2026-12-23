"""The app is started again while text is being written in a dialog or on a page.

The page keeps the text and shows "WingsDesk was started again … Reload page" as a strip under the header (VS Code's
"restart required" banner): the header's search and tools stay free. Nothing claims to load or reconnect any more
(no history spinner, no "Reconnecting…"), and the agent strip stops asking the server every 3 s. When the dialog
closes, the notice goes back above the message box. Every way in: a dialog (search), a page (new rule), and none.
Run: ../../.tools/desktop-qt/bin/python restart_notice.py
"""
import time

from live_harness import LiveRoom

NOTICE = "document.querySelector('#connection-notice')"
FREE = """(() => { const out = [];
  for (const b of document.querySelectorAll('header button, header input, #local-search-toggle')) {
    if (!b.checkVisibility({visibilityProperty: true})) continue;
    const r = b.getBoundingClientRect(), top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    if (top?.closest('#connection-notice')) out.push((b.id || b.className) + ' under ' + (top.id || top.className));
  }
  return out; })()"""


# The open page's top tools (Back to chat, New rule, close): each one a person can see is free for the mouse.
PAGE_FREE = """(() => { const out = [];
  for (const b of document.querySelectorAll('#app-main > aside:not(.hidden) button')) {
    if (!b.checkVisibility({visibilityProperty: true})) continue;
    const r = b.getBoundingClientRect(); if (r.top > 140 || r.width < 3) continue;
    const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    if (top?.closest('#connection-notice')) out.push((b.textContent || b.className).trim().slice(0, 30));
  }
  return out; })()"""


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def soon(room, expr, what, tries=300):
    """Like room.wait, while the page may be loading again."""
    for _ in range(tries):
        try:
            if room.js(expr):
                return
        except (AssertionError, RuntimeError):
            pass
        time.sleep(.1)
    raise AssertionError(what)


def restart(room):
    port = int(room.base.rsplit(":", 1)[1])
    room.server.terminate()
    room.server.wait(timeout=15)
    key = room._start_server(port)
    room.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": key})


def asked(room):
    return room.js("performance.getEntriesByType('resource').filter(e => e.name.includes('/api/overview')).length")


def main():
    ways = {
        "a dialog (search)": ("document.querySelector('#local-search-toggle').click()", "dialog[open] .fb-text, dialog[open] input[type=search], dialog[open] input:not([type])",
                              "document.querySelector('dialog[open]').close()"),
        "a page (new rule)": ("pageButton('rules-panel'); const t = document.querySelector('#rules-panel .rule-create-text'); t ? t.focus() : document.querySelector('#rules-panel .jobs-create-btn').click()",
                              "#rules-panel .rule-create-text", "closePages()"),
    }
    for way, (open_it, field, close_it) in ways.items():
        with LiveRoom() as room:
            room.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
            room.open_page()
            room.wait("ws?.readyState === 1 && !historyLoading", "connected")
            # The page may still close a dialog of its own start; open again until the words are in the field.
            for n in range(60):
                if n % 20 == 0:  # a page button pressed again would close the page: only now and then
                    room.js(f"(() => {{ if (![...document.querySelectorAll({field!r})].some(e => e.checkVisibility({{visibilityProperty: true}}))) {{ {open_it} }} }})()")
                time.sleep(.1)
                if room.js(f"(i => {{ if (!i) return false; i.focus(); i.value = 'kept words'; i.dispatchEvent(new Event('input', {{bubbles: true}})); return true; }})([...document.querySelectorAll({field!r})].find(e => e.checkVisibility({{visibilityProperty: true}})))"):
                    break
            else:
                raise AssertionError("the field of " + way)
            time.sleep(.3)
            check(f"{way}: the words are in the field", room.js(f"[...document.querySelectorAll({field!r})].some(e => e.checkVisibility({{visibilityProperty: true}}) && e.value === 'kept words')"))
            restart(room)
            room.wait(f"!{NOTICE}.hidden && /started again/.test({NOTICE}.textContent)", "the notice", 400)
            check(f"{way}: the text stays", room.js(f"[...document.querySelectorAll({field!r})].some(e => e.value === 'kept words')"))
            if "dialog" in way:
                check(f"{way}: the notice floats over the dialog's backdrop", room.js(f"{NOTICE}.matches(':popover-open')"))
            else:
                check(f"{way}: the notice is a strip under the header that pushes the page down",
                      room.js(f"!{NOTICE}.matches(':popover-open') && {NOTICE}.previousElementSibling?.matches('#app > header')"),
                      room.js(f"[{NOTICE}.parentElement?.id, {NOTICE}.matches(':popover-open'), document.querySelector('#app-main').className, [...document.querySelectorAll('dialog[open]')].map(d => d.id + (d.matches(':modal') ? ':modal' : ''))]"))
                covered = room.js(PAGE_FREE)
                check(f"{way}: the page's own tools are not covered", not covered, covered)
            check(f"{way}: a strip under the header", room.js(f"{NOTICE}.getBoundingClientRect().top >= document.querySelector('#app > header').getBoundingClientRect().bottom - 1"))
            check(f"{way}: the header is not covered", not room.js(FREE), room.js(FREE))
            check(f"{way}: no history spinner", room.js("document.querySelector('#loading-indicator').classList.contains('hidden')"))
            time.sleep(1)
            before = asked(room)
            time.sleep(7)
            check(f"{way}: the agent strip stops asking", asked(room) - before == 0, asked(room) - before)
            check(f"{way}: and does not say it reconnects", "Reconnecting" not in room.js("document.querySelector('#agent-status')?.textContent || ''"))
            room.js(close_it)
            room.wait(f"!{NOTICE}.matches(':popover-open') && !{NOTICE}.hidden", "back above the message box")
            check(f"{way}: back above the message box", room.js(f"{NOTICE}.getBoundingClientRect().bottom <= document.querySelector('#input').getBoundingClientRect().top + 1"))
            room.js(f"{NOTICE}.querySelector('button').click()")
            soon(room, "typeof ws !== 'undefined' && ws?.readyState === 1 && !historyLoading && !window.sessionEnded", "reloaded")
            check(f"{way}: Reload page connects again", True)
    # Nothing being written: the page loads again by itself, as before.
    with LiveRoom() as room:
        room.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        room.open_page()
        room.wait("ws?.readyState === 1 && !historyLoading", "connected")
        room.js("window.__old = 1")
        restart(room)
        soon(room, "!window.__old && typeof ws !== 'undefined' && ws?.readyState === 1 && !historyLoading", "reloaded by itself")
        check("without text the page reloads by itself", True)


if __name__ == "__main__":
    main()
