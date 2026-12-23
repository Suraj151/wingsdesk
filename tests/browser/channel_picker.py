"""The one channel field, in the skill form, with 150 channels: type a name and pick it, or tick all."""
import base64
import sys

from live_harness import LiveRoom
from panel_tools import Desk, check

PICK = "#skills-page .channel-picker input[role=combobox]"
TICK = "#skills-page .channel-picker input[type=checkbox]"
TAGS = "[...document.querySelectorAll('#skills-page .channel-tag')].map(t => t.firstChild.textContent)"
ROWS = "[...document.querySelectorAll('#skills-page .channel-picker-options button')].map(b => b.textContent)"

with LiveRoom(1280, 800) as room:
    d = Desk(room)
    d.open()
    js, wait = d.js, d.wait
    for n in range(150):
        js(f"ws.send(JSON.stringify({{type:'channel_create',name:'team-{n:03}'}}))")
    wait("channelList.length >= 151", "150 channels", 600)
    js("Skills.edit(null)")
    wait(f"!!document.querySelector('{TICK}')", "form")
    check("one tick, no list of channels", js("document.querySelectorAll('#skills-page .skill-channels :is(input[type=checkbox], .channel-tag)').length") == 1)
    check("with all channels there is nothing to type", js(f"!document.querySelector('{PICK}').checkVisibility({{visibilityProperty: true}})"))
    d.click(TICK)
    check("the open channel is proposed", js(TAGS) == ["#general"], js(TAGS))
    d.click(PICK)
    d.type("#TEAM-14")
    wait(f"{ROWS}.length === 10", "found by part of the name, with # and capitals")
    if "--shot" in sys.argv:
        js(f"document.querySelector('{PICK}').scrollIntoView({{block: 'center'}})")
        open(sys.argv[sys.argv.index("--shot") + 1], "wb").write(base64.b64decode(room.call("Page.captureScreenshot")["data"]))
    d.key("ArrowDown", times=2)
    d.key("Enter")
    check("arrows and Enter", js(TAGS) == ["#general", "#team-142"], js(TAGS))
    d.type("team-07")
    d.click("#skills-page .channel-picker-options button:nth-child(4)")
    check("by mouse", js(TAGS) == ["#general", "#team-142", "#team-073"], js(TAGS))
    d.type("team-142")
    wait("document.querySelector('#skills-page .channel-picker-options').textContent === 'No matching channels'", "a chosen one is not offered twice")
    d.fill(PICK, "")
    d.key("Escape")
    check("Escape closes only the list", js("!!document.querySelector('#skills-page form')"))
    d.key("Backspace")
    check("Backspace takes the last one away", js(TAGS) == ["#general", "#team-142"], js(TAGS))
    for name in ("devops", "ops"):
        js(f"ws.send(JSON.stringify({{type:'channel_create',name:'{name}'}}))")
        wait(f"channelList.includes('{name}')", name)
    d.type("ops")
    wait(f"{ROWS}.join() === '#ops,#devops'", "the exact name comes first")
    d.key("Enter")
    check("Enter takes the exact name", js(TAGS)[-1] == "#ops", js(TAGS))
    d.type("devops")
    js("window.__list = window.channelNames; window.channelNames = () => __list().filter(c => c !== 'devops')")
    d.key("Enter")
    check("a channel deleted meanwhile can't be chosen", js(TAGS)[-1] == "#ops", js(TAGS))
    check("and it is said aloud", js("document.querySelector('#skills-page .channel-picker-hint').textContent") == "No matching channels")
    d.fill(PICK, "")
    js("window.channelNames = () => __list().filter(c => c !== 'ops')")
    check("a chosen one that was deleted is named", "#ops no longer exists" in js("document.querySelector('#skills-page .skill-channels').problem()"))
    js("window.channelNames = __list")
    d.key("Backspace")
    js("ws.send(JSON.stringify({type:'channel_create',name:'zebra'}))")
    wait("channelList.includes('zebra')", "a channel made meanwhile")
    d.type("zeb")
    wait(f"{ROWS}.join() === '#zebra'", "found at once")
    d.key("Enter")
    d.click(TICK)
    check("all channels: the names are away", js(TAGS) == [] and js(f"!document.querySelector('{PICK}').checkVisibility({{visibilityProperty: true}})"), js(TAGS))
    d.click(TICK)
    check("back again: the names are kept", js(TAGS) == ["#general", "#team-142", "#zebra"], js(TAGS))
    d.fill("#skills-page input[name=name]", "wiring")
    d.fill("#skills-page input[name=description]", "How to wire")
    d.fill("#skills-page textarea[name=body]", "Use 5 V.")
    d.click("#skills-page [data-action=save]")
    wait("document.querySelector('#skills-page .skill-where')?.textContent.includes('#zebra')", "saved")
    skill = js("fetch('/api/skills?channel=zebra', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json())")
    got = next(s for s in skill["skills"] if s["name"] == "wiring")
    check("the server has the three", sorted(got["channels"]) == ["general", "team-142", "zebra"] and not got["all"], got)
    js(f"Skills.edit({got['id']})")
    wait(f"{TAGS}.length === 3", "Edit shows them")
    for width, height in ((375, 740), (1280, 480)):
        room.resize(width, height)
        js(f"document.querySelector('{PICK}').blur()")
        d.click(PICK)
        d.type("team-0")
        wait(f"{ROWS}.length > 50", "list")
        fits = js("""(() => { const r = document.querySelector('#skills-page .channel-picker-options').getBoundingClientRect(), b = document.querySelector('#skills-page .channel-picker-options button').getBoundingClientRect();
            return [r.left >= 0, r.right <= innerWidth, document.documentElement.scrollWidth <= innerWidth, b.bottom <= innerHeight]; })()""")
        check(f"{width}x{height}: the list fits", all(fits), fits)
        js(f"(i => {{ i.value = ''; }})(document.querySelector('{PICK}'))")
    js("Skills.edit(null)")

    # The other places: Send to… (one channel, chosen at once), the filter of the Rules page, the channels a session reads.
    js("closeReader(); CardSend.open('Job proposal', 'Paint', 'The door')")
    wait("!!document.querySelector('#card-send .channel-picker-options button')", "the list is in sight at once")
    check("Send to: no tick for all channels", not js("document.querySelectorAll('#card-send input[type=checkbox]').length"))
    d.type("team-14")
    wait("document.querySelectorAll('#card-send .channel-picker-options button').length === 10", "found")
    d.click("#card-send [data-channel=team-144]")
    wait("activeChannel === 'team-144' && document.querySelector('#input').value.includes('Copy of a job proposal: Paint') && !document.querySelector('#card-send')", "written there, not sent")
    js("document.querySelector('#input').value = ''; CardSend.open('Job proposal', 'Paint', 'The door')")
    d.click(("#card-send button", "Cancel"))
    wait("!document.querySelector('#card-send')", "Cancel")
    js("pageButton('rules-panel', true)")
    rules = "#rules-panel .rule-filters .channel-picker"
    d.click(rules + " input[role=combobox]")
    d.type("team-02")
    d.key("Enter")
    check("Rules filter: one channel", js("document.querySelector('#rule-filter').value") == "team-020" and js(f"document.querySelector('{rules} .channel-tag').firstChild.textContent") == "#team-020")
    check("the field gives way to it", js(f"!document.querySelector('{rules} input[role=combobox]').checkVisibility({{visibilityProperty: true}})"))
    d.click(rules + " .channel-tag button")
    check("× shows all rules again", js("document.querySelector('#rule-filter').value") == "" and js(f"document.querySelector('{rules} input[role=combobox]').checkVisibility({{visibilityProperty: true}})"))
    # The browser's own note about a list that is measured again while the window changes size; nothing is lost.
    errors = [e for e in js("__errors") if "ResizeObserver loop" not in e]
    assert not errors, errors
    print("PASS one channel field, 150 channels")
