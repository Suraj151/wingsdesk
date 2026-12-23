"""The agents of a channel (the list behind the top bar; the tags themselves are no longer shown) are the same as in Members, also while it is open.

Run: ../../.tools/desktop-qt/bin/python channel_agent_tags.py
"""
import json
import random

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

TAGS = "[...document.querySelectorAll('#agent-status .status-pill')].filter(p => !p.hidden).map(p => p.id.slice(7)).sort().join()"


with LiveRoom(1280, 800) as room:
    desk = Desk(room)
    desk.open()
    Agent(room, "claude"), Agent(room, "codex")
    desk.wait("Shared.canHost() && Shared.agentsIn().length === 2", "two agents")
    check("#general has both", desk.js(TAGS) == "claude,codex", desk.js(TAGS))

    def same(name, agents, why):
        desk.wait(f"activeChannel === '{name}' && {TAGS} === '{','.join(sorted(agents))}' && Shared.agentsIn().sort().join() === {TAGS}", f"{why}: {name} has {agents or 'nobody'}")

    def team(name, ticked):
        desk.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click()")
        desk.js("document.querySelectorAll('#channel-add-menu button')[2].click()")
        desk.fill("#new-shared-dialog input", name)
        for agent in ticked:
            desk.click(f"#new-shared-dialog input[value={agent}]")
        desk.click("#new-shared-dialog .primary")
        desk.wait(f"activeChannel === '{name}' && !!document.querySelector('#invite-dialog')", "made")
        desk.key("Escape")

    inside = {"general": ["claude", "codex"], "alone": [], "pair": ["claude"]}
    for name in ("alone", "pair"):
        team(name, inside[name])
        same(name, inside[name], "a new channel")

    def addressed(text):
        return desk.js(f"Recipients.address({text!r}, Recipients.current({text!r}))")

    def matrix(recipient):
        # Exercise the real composer without sending thousands of chat messages.
        cases = []
        for block in ("", "# ", "## ", "###### ", "- ", "* ", "+ ", "> ", "| ", "1. ", "12) ", "```js\n", "~~~\n"):
            for body in ("hello", "é漢字", "🙂", "a\nb", "x" * 1024, "file.py", "foo + bar", "0"):
                for explicit in ("", "@all ", "@claude ", "@codex ", "please @all "):
                    text = explicit + block + body
                    prefix = recipient + ("\n\n" if block else " ") if recipient and not explicit else ""
                    cases.append([text, prefix + text])
        result = desk.js("""(() => {
            const cases = %s, start = performance.now();
            for (const [text, expected] of cases) {
                const got = Recipients.address(text, Recipients.current(text));
                if (got !== expected) return {text, expected, got};
            }
            return {ms: performance.now() - start};
        })()""" % json.dumps(cases, ensure_ascii=False))
        check(f"{len(cases)} composer cases for {recipient or 'alone'}", "ms" in result, result)
        print(result)

    matrix("@" + desk.js("Shared.agentTag('claude')"))
    check("team owner and one agent use the full name", addressed("hello") == "@" + desk.js("Shared.agentTag('claude')") + " hello")
    check("explicit @all stays explicit", addressed("@all hello") == "@all hello")
    desk.go("alone")
    matrix("")
    check("alone leaves the message alone", addressed("hello") == "hello")
    desk.go("general")
    matrix("@all")
    check("two agents plus the sender", addressed("hello") == "@all hello")

    # Added and removed while the channel is open, from this window and from elsewhere
    desk.js("ws.send(JSON.stringify({type: 'channel_create', name: 'design'}))")
    desk.wait("channelList.includes('design')", "a private channel")
    inside["design"] = ["claude", "codex"]
    desk.js("ws.send(JSON.stringify({type: 'channel_create', name: 'direct'}))")
    desk.wait("channelList.includes('direct')", "private pair channel")
    inside["direct"] = ["claude", "codex"]

    def codex_in_pair(added):
        desk.js("fetch('/api/channel-agents', {method: 'POST', headers: {'Content-Type':'application/json', "
                "'X-Session-Token': SESSION_TOKEN}, body: JSON.stringify({channel: 'direct', agent: 'codex', "
                "added: " + str(added).lower() + "})}).then(r => r.ok)")

    desk.go("direct")
    codex_in_pair(False)
    same("direct", ["claude"], "only Claude left")
    matrix("@claude")
    check("private pair", addressed("hello") == "@claude hello")
    check("explicit mention is preserved", addressed("@codex hello") == "@codex hello")
    check("preserve markdown", addressed("> quote") == "@claude\n\n> quote")
    desk.fill("#input", "pair test")
    desk.key("Enter")
    desk.wait("messageRows().some(m => m.dataset.rawText === '@claude pair test')", "private pair sent with Enter")
    codex_in_pair(True)
    same("direct", inside["direct"], "Codex returned")
    check("back to everyone", addressed("hello") == "@all hello")
    desk.go("alone")
    desk.click("#members-btn")
    desk.js("[...document.querySelectorAll('#members-dialog button')].find(b => /^Add/.test(b.textContent)).click()")
    desk.wait(f"{TAGS}.split(',').filter(Boolean).length === 1", "one is added in Members")
    desk.js("[...document.querySelectorAll('#members-dialog button')].find(b => b.textContent === 'Remove').click()")
    desk.wait(f"{TAGS} === '' || !!document.querySelector('#ask-once .review-main')", "removed")
    desk.js("document.querySelector('#ask-once .review-main')?.click()")
    same("alone", [], "removed in Members")
    desk.key("Escape")

    # A third agent starts: it comes into channels that take everybody, and into no other
    Agent(room, "gemini")
    desk.wait("Object.keys(agentConfig).includes('gemini')", "a third agent")
    same("alone", [], "a third agent started")
    for name in ("general", "design"):
        inside[name].append("gemini")

    rnd = random.Random(20261220)
    for width in (1280, 900, 375):
        room.resize(width, 800)
        for _ in range(25):
            name = rnd.choice(list(inside))
            desk.go(name)
            if name not in ("general", "alone", "pair") and rnd.random() < .6:
                agent = rnd.choice(["claude", "codex", "gemini"])
                there = agent in inside[name]
                desk.js(f"fetch('/api/channel-agents', {{method: 'POST', headers: {{'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN}}, body: JSON.stringify({{channel: '{name}', agent: '{agent}', added: {str(not there).lower()}}})}}).then(r => r.ok)")
                (inside[name].remove if there else inside[name].append)(agent)
            if width > 620:
                same(name, inside[name], f"width {width}")
    room.resize(1280, 800)
    desk.open()
    desk.wait("Shared.canHost() && Object.keys(agentConfig).length >= 3", "loaded again")
    for name, agents in inside.items():
        desk.go(name)
        same(name, agents, "after loading the page again")
    check("no page errors", not desk.js("__errors"), desk.js("__errors"))
print("Agent tags passed")
