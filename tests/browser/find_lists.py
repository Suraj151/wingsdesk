"""The shared search bar on the Rules page, the Sessions list and All workspaces (static/find-lists.js), used like a person.

A real room with the real engine (/api/find/rules|sessions|workspaces): typing, the three switches, a bad regular
expression, the count, opening a result, the channel filter, the bar staying away for small lists, and the old search
when the engine answers 404. Sessions with results take agents and minutes, so their rows (and one answer of the engine)
are made by the page's stand-in for the server; the probe and every other search go to the real engine.

Run: ../../.tools/desktop-qt/bin/python find_lists.py
"""
import json
import time

from live_harness import LiveRoom
from panel_tools import Desk, check


def rows(desk, slot):
    return desk.js(f"[...document.querySelectorAll('{slot} .fb-row')].filter(r => r.checkVisibility({{visibilityProperty: true}})).map(r => r.innerText.trim())")


def search(desk, slot, text):
    """Click into the bar, put the words in as a person types them, and wait for the answer."""
    desk.click(f"{slot} .fb-text")
    desk.js(f"(() => {{ const i = document.querySelector('{slot} .fb-text'); i.select(); }})()")
    desk.key("Backspace")
    if text:
        desk.type(text)
    time.sleep(.35)  # the bar waits 200 ms after the last key
    desk.wait(f"!document.querySelector('{slot} .find-bar').hasAttribute('aria-busy')", "answer")


def count(desk, slot):
    return desk.js(f"document.querySelector('{slot} .fb-count')?.textContent || ''")


def flip(desk, slot, name):
    desk.click(f"{slot} .fb-switch[data-switch='{name}']")
    time.sleep(.1)
    desk.wait(f"!document.querySelector('{slot} .find-bar').hasAttribute('aria-busy')", "answer after " + name)


SLOW = """(() => { const real = window.__fastFetch || (window.__fastFetch = window.fetch); window.__slowAsked = 0;
    window.fetch = function (url, init) {
        let text = null;
        try { text = init && init.method === 'POST' && String(url).includes('/find') ? JSON.parse(init.body).text : null; } catch {}
        if (text !== WORD) return real.call(this, url, init);
        window.__slowAsked++;
        return new Promise(done => setTimeout(done, 800)).then(() => real.call(this, url, init));
    }; return 1; })()"""


def fast_keys(desk, slot, first, rest, opened, what):
    """Typing fast with a slow server (MC13): ↓ onto a row drawn for the first letters while the answer for the whole
    word is ~800 ms late; that answer replaces the rows; the keyboard stays on a row and Enter opens it."""
    desk.js(SLOW.replace("WORD", json.dumps(first + rest)))
    try:
        search(desk, slot, first)
        desk.wait(f"!!document.querySelector('{slot} .fb-row')", f"{what}: rows for the first letters")
        desk.type(rest)
        desk.wait("window.__slowAsked > 0", f"{what}: the whole word is asked, slowly")
        check(f"{what}: still searching when ↓ is pressed", desk.js(f"document.querySelector('{slot} .find-bar').hasAttribute('aria-busy')"))
        desk.key("ArrowDown")
        desk.wait(f"!document.querySelector('{slot} .find-bar').hasAttribute('aria-busy')", f"{what}: the late answer")
        time.sleep(.1)
        check(f"{what}: the keyboard stays on a row after the rows were replaced",
              desk.js(f"!!document.activeElement?.matches('{slot} .fb-row')"), desk.js("document.activeElement?.outerHTML?.slice(0, 120)"))
        desk.key("Enter")
        desk.wait(opened, f"{what}: Enter opens it")
    finally:
        desk.js("window.fetch = window.__fastFetch || window.fetch; 1")


def rules_page(desk):
    for text, channel in (("Run the Tests before a push", "general"), ("tests stay tough", "design"),
                          ("Use plain words in the UI", "design"), ("Nothing to see", "general")):
        desk.api("rules", "POST", {"action": "propose", "text": text, "channel": channel})
    desk.js("toggleRulesPanel()")
    desk.wait("document.querySelectorAll('#rules-list .rule-card').length === 4", "four rules in the list")
    desk.wait("document.querySelector('#rule-find')?.checkVisibility({visibilityProperty: true}) && !document.querySelector('#rule-search').checkVisibility({visibilityProperty: true})",
              "the bar takes the place of the old search box")
    # The bar never takes the keyboard from the form for a new rule.
    desk.click("#rules-panel .jobs-create-btn")
    desk.type("typed into the form")
    check("+ New rule keeps the keyboard", desk.js("document.activeElement.value") == "typed into the form" and not desk.js("document.querySelector('#rule-find .fb-text').value"))
    desk.click(("#rules-list .job-create-form .cancel-btn", "Cancel"))
    check("before typing only the box shows, the list stays", not desk.sees("#rule-find .fb-list") and len(desk.texts("#rules-list .rule-card")) == 4)
    gap = desk.js("(() => { const f = document.querySelector('#rule-find'), b = f.querySelector('.fb-box').getBoundingClientRect(); "
                  "return {slot: Math.round(f.getBoundingClientRect().bottom - b.bottom), list: Math.round(document.querySelector('#rules-list').getBoundingClientRect().top - b.bottom)}; })()")
    check("before typing the results take no room under the box", gap["slot"] <= 2, gap)
    search(desk, "#rule-find", "tests")
    check("two rules found, counted", len(rows(desk, "#rule-find")) == 2 and count(desk, "#rule-find") == "2 rules", (rows(desk, "#rule-find"), count(desk, "#rule-find")))
    check("the found words are marked", desk.js("[...document.querySelectorAll('#rule-find .fb-row mark')].map(m => m.textContent.toLowerCase())").count("tests") == 2)
    flip(desk, "#rule-find", "case")
    check("Aa: only the small letters as typed", rows(desk, "#rule-find") and all("tests stay tough" in r for r in rows(desk, "#rule-find")) and count(desk, "#rule-find") == "1 rule",
          rows(desk, "#rule-find"))
    flip(desk, "#rule-find", "case")
    search(desk, "#rule-find", "test")
    check("a part of a word is found", count(desk, "#rule-find") == "2 rules")
    flip(desk, "#rule-find", "word")
    check("ab: not as a whole word", count(desk, "#rule-find") == "0 rules" and desk.sees("#rule-find .fb-empty"), count(desk, "#rule-find"))
    flip(desk, "#rule-find", "word")
    flip(desk, "#rule-find", "regex")
    search(desk, "#rule-find", "^(use|nothing)")
    check(".*: a regular expression", count(desk, "#rule-find") == "2 rules", rows(desk, "#rule-find"))
    search(desk, "#rule-find", "(")
    desk.wait("document.querySelector('#rule-find .fb-problem')?.checkVisibility({visibilityProperty: true})", "a bad expression is said")
    check("the list is still there", len(desk.texts("#rules-list .rule-card")) == 4)
    flip(desk, "#rule-find", "regex")
    search(desk, "#rule-find", "plain")
    desk.click("#rule-find .fb-row")
    desk.wait("document.querySelector('#rules-list .rule-card.fl-flash')?.innerText.includes('plain words')", "a result shows its card")
    desk.wait("!document.querySelector('#rules-list .rule-card.fl-flash')", "the flash of the click is over")
    fast_keys(desk, "#rule-find", "pl", "ain", "document.querySelector('#rules-list .rule-card.fl-flash')?.innerText.includes('plain words')", "Rules")
    # The channel filter of the page goes with the search.
    desk.js("(f => { f.value = 'general'; f.dispatchEvent(new Event('change')); })(document.getElementById('rule-filter'))")
    search(desk, "#rule-find", "e")
    desk.wait("document.querySelector('#rule-find .fb-count')?.textContent === '2 rules'", "only #general's rules")
    check("the words stayed when the filter changed", desk.js("document.querySelector('#rule-find .fb-text').value") == "e")
    desk.key("Escape")
    time.sleep(.3)
    check("Escape empties the box and the results go", desk.js("document.querySelector('#rule-find .fb-text').value") == "" and not desk.sees("#rule-find .fb-list"))
    desk.js("(f => { f.value = ''; f.dispatchEvent(new Event('change')); })(document.getElementById('rule-filter'))")
    desk.js("closePages()")


def workspaces_page(desk):
    for name, channel in (("shop", "general"), ("late", "general"), ("mockups", "design"), ("notes", "design")):
        desk.api(f"workspaces?channel={channel}", "POST", {"name": name})
    desk.js("switchChannel('general'); PageStart['changes-panel'].show()")
    desk.wait("document.querySelectorAll('#workspace-list .workspace').length === 4", "four cards")
    desk.wait("document.querySelector('#workspace-find')?.checkVisibility({visibilityProperty: true})", "the bar over All workspaces")
    search(desk, "#workspace-find", "o")
    check("all with an o", count(desk, "#workspace-find") == "3 workspaces", count(desk, "#workspace-find"))
    flip(desk, "#workspace-find", "case")
    search(desk, "#workspace-find", "Mock")
    check("Aa: names are small letters", count(desk, "#workspace-find") == "0 workspaces")
    flip(desk, "#workspace-find", "case")
    flip(desk, "#workspace-find", "word")
    search(desk, "#workspace-find", "mock")
    check("ab: mock is not a whole word", count(desk, "#workspace-find") == "0 workspaces")
    flip(desk, "#workspace-find", "word")
    flip(desk, "#workspace-find", "regex")
    search(desk, "#workspace-find", "^(no|sh)")
    check(".*: two", sorted(r.split("\n")[0] for r in rows(desk, "#workspace-find")) == ["notes", "shop"], rows(desk, "#workspace-find"))
    flip(desk, "#workspace-find", "regex")
    search(desk, "#workspace-find", "mockups")
    check("its channel is beside it", "#design" in rows(desk, "#workspace-find")[0])
    check("the name once (label), the channel and folder beside it (description)",
          desk.js("document.querySelector('#workspace-find .fb-row .fb-title').textContent") == "mockups")
    desk.click("#workspace-find .fb-row")
    # As its own "Open in #design" button: that channel, the Workspaces page, its card on the screen.
    desk.wait("activeChannel === 'design' && !document.querySelector('#changes-panel').classList.contains('hidden')"
              " && document.querySelector('#workspace-list [aria-label=\"Workspace mockups\"]')?.checkVisibility({visibilityProperty: true})",
              "a result goes to its channel and its card")
    check("the bar is still there in the other channel", desk.sees("#workspace-find .fb-text"))
    fast_keys(desk, "#workspace-find", "s", "hop", "activeChannel === 'general' && document.querySelector('#workspace-list [aria-label=\"Workspace shop\"]')?.checkVisibility({visibilityProperty: true})",
              "All workspaces")
    desk.js("closePages()")


def sessions_list(desk):
    past = [dict(id=i, name="Review", title=f"Result {i}" if i != 3 else "Release notes", channel="general", at=1_800_000_000 + i,
                 by="claude", message=None, text=f"The text of result {i}") for i in range(1, 7)]
    hit = dict(id=3, title="Release notes", name="Review", channel="general", status="complete", result=True, timestamp=1,
               key="session:3", excerpt="Release notes", highlights=[[0, 7]])
    # The page's stand-in: six results in #general, and one search answer. The probe goes to the real engine.
    desk.net(f"""(m, p) => p.startsWith('/api/sessions/past') ? [200, {json.dumps(past)}]
        : m === 'POST' && p === '/api/find/sessions' && window.__fakeSessions ? [200, {{items: [{json.dumps(hit)}], next_cursor: null, total: {{value: 1, exact: true}}, facets: {{}}, facet_more: {{}}}}]
        : null""")
    desk.js("SessionSetup.loadPast('general')")
    desk.wait("document.querySelectorAll('#session-dock-list .session-dock-past').length === 6", "six results on the left")
    desk.wait("document.querySelector('#session-find')?.checkVisibility({visibilityProperty: true})", "a long list gets the bar")
    search(desk, "#session-find", "nothing like this")
    check("the real engine answers: no sessions here", count(desk, "#session-find") == "0 sessions", count(desk, "#session-find"))
    for name in ("case", "word", "regex"):
        flip(desk, "#session-find", name)
        check(f"{name} switch is on", desk.js(f"document.querySelector('#session-find .fb-switch[data-switch={name}]').getAttribute('aria-pressed')") == "true")
        flip(desk, "#session-find", name)
    desk.js("window.__fakeSessions = true")
    search(desk, "#session-find", "release")
    check("one found", count(desk, "#session-find") == "1 session" and "Release notes" in rows(desk, "#session-find")[0])
    desk.click("#session-find .fb-row")
    desk.wait("document.querySelector('#session-launcher-modal[open] h2')?.textContent === 'Release notes'", "the result opens as its row does")
    desk.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    fast_keys(desk, "#session-find", "rel", "ease", "document.querySelector('#session-launcher-modal[open] h2')?.textContent === 'Release notes'", "Sessions")
    desk.js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); window.__fakeSessions = false")
    # A redraw of the rows under it keeps the words and the keyboard.
    desk.click("#session-find .fb-text")
    desk.js("redrawSessions()")
    check("typing goes on after a redraw", desk.js("document.activeElement === document.querySelector('#session-find .fb-text')"))
    # Two results only: the list is small, the bar goes away.
    desk.key("Escape")
    desk.net(f"(m, p) => p.startsWith('/api/sessions/past') ? [200, {json.dumps(past[:2])}] : null")
    desk.js("SessionSetup.loadPast('general')")
    desk.wait("document.querySelectorAll('#session-dock-list .session-dock-past').length === 2 && !document.querySelector('#session-find').checkVisibility({visibilityProperty: true})",
              "a small list has no bar")


def fallback(desk):
    """Without the engine (404) every list works as before."""
    desk.open()
    desk.net("(m, p) => m === 'POST' && p.startsWith('/api/find/') ? [404, {detail: 'Not Found'}] : null")
    desk.js("toggleRulesPanel()")
    desk.wait("document.querySelectorAll('#rules-list .rule-card').length === 4", "rules")
    time.sleep(.3)
    check("the old search box stays", desk.sees("#rule-search") and not desk.sees("#rule-find"))
    desk.click("#rule-search")
    desk.type("plain")
    desk.wait("document.querySelectorAll('#rules-list .rule-card').length === 1", "the old search still filters")
    desk.js("allRules(); closePages(); switchChannel('general'); PageStart['changes-panel'].show()")
    desk.wait("document.querySelectorAll('#workspace-list .workspace').length === 4", "cards")
    time.sleep(.3)
    check("All workspaces without the bar", not desk.sees("#workspace-find .fb-text"))
    desk.js("closePages()")
    check("no page errors", not desk.js("__errors"), desk.js("__errors"))


def main():
    with LiveRoom(1280, 800) as room:
        desk = Desk(room)
        desk.open()
        desk.js("ws.send(JSON.stringify({type: 'channel_create', name: 'design'}))")
        desk.wait("channelList.includes('design')", "design")
        rules_page(desk)
        workspaces_page(desk)
        desk.js("switchChannel('general')")
        sessions_list(desk)
        check("no page errors so far", not desk.js("__errors"), desk.js("__errors"))
        fallback(desk)
    print("find_lists: all passed")


if __name__ == "__main__":
    main()
