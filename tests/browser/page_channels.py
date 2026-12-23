"""The page buttons across channels: what stands on a page belongs to the channel it names, whatever was open before.

Three channels: two with their own things, one with none. Random steps switch channels, open things and press the buttons.
Run: ../../.tools/desktop-qt/bin/python page_channels.py [steps] [seed]
"""
import json
import random
import sys

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check
from side_lists import call

SPACES = "[...document.querySelectorAll('#workspace-list .workspace')].filter(c => c.checkVisibility({visibilityProperty: true})).map(c => [c.querySelector('h3').textContent, c.querySelector('.workspace-channel').textContent])"
SIDE = "[...document.querySelectorAll('#side-%s .side-name span')].map(e => e.textContent)"
# Each thing carries its channel in its name, so a wrong one is seen at once.
HAVE = ["general", "shop", "empty"]
FULL = HAVE[:2]


def main(steps=60, seed=1):
    rnd = random.Random(seed)
    with LiveRoom(1280, 800) as room:
        desk = Desk(room)
        desk.open()
        Agent(room, "claude"), Agent(room, "codex")
        desk.wait("Object.keys(agentConfig).length >= 2", "two agents")
        for name in HAVE[1:]:
            desk.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: '{name}'}}))")
            desk.wait(f"channelList.includes('{name}')", name)
        jobs = {}
        for name in FULL:
            call(desk, f"/api/workspaces?channel={name}", {"name": f"space-{name}"})
            jobs[name] = call(desk, "/api/jobs", {"title": f"job-{name}", "channel": name, "created_by": "maya"})["id"]
            call(desk, "/api/rules/book", {"text": f"rule-{name}", "channels": [name]})
        trail = []

        def go(name):
            desk.js(f"document.querySelector('.channel-sidebar-row[data-channel={name}]').click()")
            desk.wait(f"activeChannel === '{name}'", f"#{name}")
            want = [f"space-{name}"] if name in FULL else []
            desk.wait(f"JSON.stringify({SIDE % 'workspace'}) === {json.dumps(json.dumps(want, separators=(',', ':')))}", f"the left list of #{name} after {trail[-5:]}")

        def here():
            return desk.js("activeChannel")

        def workspaces():
            desk.click("#side-workspace .side-more")
            own = here()
            want = [[f"space-{n}", f"#{n}"] for n in sorted(FULL, key=lambda n: (n != own, HAVE.index(n)))]
            desk.wait(f"JSON.stringify({SPACES}) === {json.dumps(json.dumps(want, separators=(',', ':')))}", f"all workspaces in #{own} after {trail[-5:]}")
            assert here() == own and not desk.js("document.querySelector('#changes-body').innerText"), trail[-5:]

        def all_jobs():
            own = here()
            desk.click("#side-job .side-more")
            desk.wait("!board.openId && document.querySelector('#jobs-list-view').checkVisibility({visibilityProperty: true}) && !document.querySelector('#jobs-conversation-view').checkVisibility({visibilityProperty: true})", f"job list after {trail[-5:]}")
            rows = desk.js("""[...document.querySelectorAll('#jobs-list .job-card')].map(c =>
                [c.querySelector('.job-title').textContent, c.querySelector('.workspace-channel').textContent])""")
            assert sorted(rows) == sorted([[f"job-{n}", f"#{n}"] for n in FULL]), (rows, trail[-5:])
            assert here() == own and desk.js(SIDE % "job") == ([f"job-{own}"] if own in FULL else []), trail[-5:]

        def rules():
            desk.js("closePages()")
            desk.click("#rules-toggle")
            desk.wait("document.querySelectorAll('#rules-list .rule-card').length === 2", f"all rules after {trail[-5:]}")
            for card in desk.texts("#rules-list .rule-card"):
                name = next(n for n in FULL if f"rule-{n}" in card)
                assert f"#{name}" in card, (card, trail[-5:])

        def agents():
            desk.js("closePages()")
            desk.click("#overview-toggle")
            desk.wait("!!document.querySelector('#agent-list-view')?.checkVisibility({visibilityProperty: true})", f"agents after {trail[-5:]}")

        def open_space():
            if here() in FULL:
                desk.click("#side-workspace .side-name")
                desk.wait("!!document.querySelector('.workspace-window') || !!Workspaces.current()", "the workspace")

        def open_job():
            name = rnd.choice(FULL)
            all_jobs()
            desk.click((".job-title", f"job-{name}"))
            desk.wait(f"activeChannel === '{name}' && board.openId === {jobs[name]} && document.querySelector('#jobs-conversation-view').checkVisibility({{visibilityProperty: true}})", "the job")

        def chat():
            desk.js("closePages()")

        # The order the owner used: open something in one channel, then the list in another.
        for first in FULL:
            for then in HAVE:
                trail += [first, "open", then]
                go(first)
                open_space()
                go(then)
                workspaces()
        check("each channel shows all workspaces, its own first, whatever was open before", True)
        for first in FULL:
            go(first)
            desk.click("#side-job .side-name")
            desk.wait(f"board.openId === {jobs[first]}", "specific job from the sidebar")
            all_jobs()
            all_jobs()
            go("empty")
            all_jobs()
        check("All jobs returns to cards from a job and an empty channel", True)
        acts = [workspaces, workspaces, all_jobs, rules, agents, open_space, open_job, chat]
        for _ in range(steps):
            if rnd.random() < .5:
                name = rnd.choice(HAVE)
                trail.append(name)
                go(name)
            act = rnd.choice(acts)
            trail.append(act.__name__)
            act()
        check(f"{steps} random steps over three channels, seed {seed}", True)
        errors = desk.js("window.__errors || []")
        check("no page error", not errors, errors)
    print("Page channels passed")


if __name__ == "__main__":
    main(*(int(a) for a in sys.argv[1:]))
