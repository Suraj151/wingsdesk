"""Every page button leads to the page's first view, whatever was open there last. Links to one place still lead there.

Each page is left from every inner view in every way there is, and opened again. Then random steps, with news arriving meanwhile.
Run: ../../.tools/desktop-qt/bin/python page_start.py [steps] [seed]
"""
import json
import random
import sys

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check
from side_lists import call

OPEN = "[...document.querySelectorAll('#app-main > aside:not(.hidden)')].map(e => e.id).join()"
shown = lambda s: f"!!document.querySelector({json.dumps(s)})?.checkVisibility({{visibilityProperty: true}})"
value = lambda s: f"document.querySelector({json.dumps(s)}).value"
JOBS = f"{shown('#jobs-list-view')} && !board.openId"
RULES = f"{value('#rule-search')} === '' && {value('#rule-filter')} === '' && document.querySelectorAll('#rules-list .rule-card').length === 2"
SPACES = f"!Workspaces.current() && !Changes._state.space && {shown('#workspace-list .workspace')} && !document.querySelector('#workspace-name')"
AGENTS = f"{shown('#agent-list-view')} && !{shown('#agent-tools')} && !{shown('#agent-add')} && {value('#ov-search')} === ''"
SETTINGS = f"document.querySelector('#settings-dialog [role=tab][aria-selected=true]').dataset.cat === 'general' && {shown('#setting-username')}"


def main(steps=60, seed=20261220):
    rnd = random.Random(seed)
    with LiveRoom(1280, 800) as room:
        desk = Desk(room)
        desk.open()
        Agent(room, "claude"), Agent(room, "codex")
        desk.wait("Object.keys(agentConfig).length >= 2", "two agents")
        job = call(desk, "/api/jobs", {"title": "Export the report", "channel": "general", "created_by": "maya"})["id"]
        space = call(desk, "/api/workspaces?channel=general", {"name": "online-shop"})
        for text in ("Prices with tax", "Test before you say it is done"):
            call(desk, "/api/rules/book", {"text": text, "channels": ["general"]})
        desk.js("Tags.load('general')")
        desk.wait("document.querySelectorAll('#side-job .side-item').length === 1 && document.querySelectorAll('#side-workspace .side-item').length === 1", "the left lists")
        wid = str(desk.js("window.tagWorkspaces()[0].id"))

        def put(selector, text):
            desk.js(f"(e => {{ e.value = {json.dumps(text)}; e.dispatchEvent(new Event('input', {{bubbles: true}})); e.dispatchEvent(new Event('change', {{bubbles: true}})); }})(document.querySelector({json.dumps(selector)}))")
        go = lambda selector: lambda: desk.js(f"document.querySelector({json.dumps(selector)}).click()")
        # page: its button, what the first view looks like, and the ways deeper into it with what is seen there
        PAGES = {
            "agents-page": ("#overview-toggle", AGENTS, [
                (go("#agent-tab-tools"), shown("#agent-tools")), (go("#ov-add"), shown("#agent-add"))]),
            "settings-page": ("#settings-toggle", SETTINGS, [
                (go("#settings-dialog [data-cat=appearance]"), shown("#appearance-theme")), (go("#settings-dialog [data-cat=about]"), "document.querySelector('[data-cat=about]').ariaSelected === 'true'"),
                (lambda: put("#settings-dialog input[type=search]", "font"), shown("#setting-font"))]),
            "rules-panel": ("#rules-toggle", RULES, [
                (lambda: put("#rule-search", "tax"), "document.querySelectorAll('#rules-list .rule-card').length === 1"),
                (lambda: put("#rule-filter", "general"), value("#rule-filter") + " === 'general'")]),
            "approvals-page": ("#approvals-toggle", shown("#approvals-title"), []),     # it has only this one view
            "jobs-panel": ("#side-job .side-more", JOBS, [
                (lambda: desk.js(f"openJobConversation({job})"), shown("#jobs-conversation-view"))]),
            "changes-panel": ("#side-workspace .side-more", SPACES, [
                (lambda: desk.js(f"Workspaces.open({json.dumps(wid)})"), f"Workspaces.current() === {json.dumps(wid)}"),
                (go(".workspace-add"), shown("#workspace-name"))]),
        }
        LEAVE = {
            "Back to chat": lambda page: desk.js(f"[...document.querySelectorAll('#{page} .page-back')].find(b => b.checkVisibility({{visibilityProperty: true}}))?.click()"),
            "the cross": lambda page: desk.js(f"[...document.querySelectorAll('#{page} .page-close')].find(b => b.checkVisibility({{visibilityProperty: true}}))?.click()"),
            "Escape": lambda page: (desk.js(f"[...document.querySelectorAll('#{page} .page-back')].find(b => b.checkVisibility({{visibilityProperty: true}})).focus()"), desk.key("Escape")),
            "another page": lambda page: desk.js(f"document.querySelector('{'#settings-toggle' if page != 'settings-page' else '#rules-toggle'}').click()"),
            "the channel": lambda page: desk.js("document.querySelector('.channel-sidebar-row.active').click()"),
        }

        def enter(page):
            desk.js(f"document.querySelector({json.dumps(PAGES[page][0])}).click()")
            desk.wait(f"{OPEN} === {json.dumps(page)}", page)
        first = lambda page, how: desk.wait(f"{OPEN} === {json.dumps(page)} && {PAGES[page][1]}", f"the first view of {page} {how}")

        for page, (_, _, deeper) in PAGES.items():
            enter(page)
            first(page, "at the start")
            for n, (act, seen) in enumerate(deeper):
                for way, leave in LEAVE.items():
                    act()
                    desk.wait(seen, f"{page}, inner view {n}")
                    leave(page)
                    desk.wait(f"{OPEN} !== {json.dumps(page)}", f"{page} is left by {way}")
                    enter(page)
                    first(page, f"after inner view {n} was left by {way}")
                act()
                desk.wait(seen, f"{page}, inner view {n}")
                enter(page)
                first(page, f"when its button is pressed in inner view {n}")
            desk.js("closePages()")
            desk.wait(f"{OPEN} === ''", "the chat")
        print("every page starts at its first view")

        # Pressed on the first view the button leads back, except "All …" in the left lists.
        for page in PAGES:
            enter(page)
            first(page, "")
            desk.js(f"document.querySelector({json.dumps(PAGES[page][0])}).click()")
            desk.wait(f"{OPEN} === {json.dumps(page if page in ('jobs-panel', 'changes-panel') else '')}", f"second press on {page}")
            desk.js("closePages()")

        # What was typed is kept, and stands in its form when that is opened again.
        enter("agents-page")
        desk.js("document.querySelector('#ov-add').click()")
        put("#agent-add input", "My own model")
        desk.js("closePages()")
        enter("agents-page")
        first("agents-page", "with something typed in the form")
        desk.js("document.querySelector('#ov-add').click()")
        check("the typed name is still there", desk.js(value("#agent-add input")) == "My own model")
        desk.js("window.__beforeReload = true; location.reload()")
        desk.wait("!window.__beforeReload && document.querySelectorAll('#side-job .side-item').length === 1 && !!window.AddAgent", "loaded again")
        enter("agents-page")
        first("agents-page", "after loading the page again")
        desk.js("document.querySelector('#ov-add').click()")
        check("also after loading the page again", desk.js(value("#agent-add input")) == "My own model")
        put("#agent-add input", "")
        desk.js("document.querySelector('[aria-label=\"New workspace\"]').click()")  # the left panel's +, as a person starts one
        desk.wait(shown("#workspace-name"), "the form for a workspace")
        put("#workspace-name", "half a name")
        desk.js("closePages()")
        # The closed page keeps the half name (it is only out of sight), so loading the page again would lose it: chat.js asks first.
        check("a reload asks first while a closed page holds typed words", desk.js("writingElsewhere()"))
        enter("changes-panel")
        first("changes-panel", "with something typed for a new workspace")
        desk.js("document.querySelector('.workspace-add').click()")
        desk.wait(shown("#workspace-name"), "the form again")
        check("the half name is still there", desk.js(value("#workspace-name")) == "half a name")
        put("#workspace-name", "")
        desk.js("closePages()")

        # A link to one place leads there, also when the page stood somewhere else.
        desk.js(f"openJobFromBreadcrumb({job})")  # what the line about a job in the chat does
        desk.wait(f"{shown('#jobs-conversation-view')} && board.openId === {job}", "the job itself")
        desk.js("SettingsDialog.open('shortcuts')")
        desk.wait("document.querySelector('[data-cat=shortcuts]').getAttribute('aria-selected') === 'true'", "that part of Settings")
        desk.js("AgentsPanel.focus('codex')")
        desk.wait(f"{OPEN} === 'agents-page' && {AGENTS}", "that agent")
        desk.js(f"Workspaces.open({json.dumps(wid)})")
        desk.wait(f"{OPEN} === 'changes-panel' && Workspaces.current() === {json.dumps(wid)}", "that workspace")
        desk.js("closePages()")

        # News never moves the person: an inner view stays open while messages, jobs and agents change.
        for page, (_, _, deeper) in PAGES.items():
            for act, seen in deeper:
                enter(page)
                act()
                desk.wait(seen, f"{page}, inner view")
                call(desk, "/api/jobs", {"title": "Another job", "channel": "general", "created_by": "maya"})
                desk.js("Workspaces.refresh(); AgentsPanel.refresh(true); Tags.load('general')")
                desk.js("new Promise(r => setTimeout(r, 400))")
                check(f"{page} stays where it is", desk.js(f"{OPEN} === {json.dumps(page)} && {seen}"))
                desk.js("closePages()")

        for width in (1280, 390):
            room.resize(width, 800)
            trail = []
            for _ in range(steps // 2):
                page = rnd.choice(list(PAGES))
                if desk.js(f"{OPEN} === {json.dumps(page)} && {PAGES[page][1]}"):
                    desk.js("closePages()")  # its button would lead back to the chat
                enter(page)
                first(page, f"at width {width} after {trail[-4:]}")
                trail.append(page)
                if PAGES[page][2] and rnd.random() < .7:
                    n = rnd.randrange(len(PAGES[page][2]))
                    act, seen = PAGES[page][2][n]
                    act()
                    desk.wait(seen, f"{page}, inner view {n}, width {width}")
                    trail.append(n)
                if rnd.random() < .6:
                    # a narrow window has the cross instead of "Back to chat", and its channels in a menu
                    way = rnd.choice(list(LEAVE) if width > 900 else ["the cross", "another page"])
                    LEAVE[way](page)
                    trail.append(way)
                    if way == "another page":
                        other = "settings-page" if page != "settings-page" else "rules-panel"
                        first(other, f"at width {width} after {trail[-4:]}")
        errors = desk.js("window.__errors || []")
        check("no page error", not errors, errors)
    print("Page start passed")


if __name__ == "__main__":
    main(*(int(a) for a in sys.argv[1:]))
