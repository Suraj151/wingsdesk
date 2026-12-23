"""Invite stands beside Members on every channel that can be shared, from the first moment, at every width.

Run: ../../.tools/desktop-qt/bin/python invite_button.py
"""
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

INVITE = "#invite-btn"
IN_SIGHT = """(() => { const r = document.querySelector('#invite-btn').getBoundingClientRect(), m = document.querySelector('#members-btn').getBoundingClientRect();
    return r.width > 0 && r.left >= m.right - 1 && r.right <= innerWidth && document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)?.closest('#invite-btn') !== null
        && document.documentElement.scrollWidth <= innerWidth; })()"""


def opens(desk, channel):
    desk.click(INVITE)
    desk.wait(f"document.querySelector('#invite-dialog h2, #invite-dialog [id$=title]')?.textContent.includes('#{channel}')", "the window names the channel")
    desk.key("Escape")
    desk.wait("!document.querySelector('#invite-dialog')", "closed")


with LiveRoom(1280, 800) as room:
    desk = Desk(room)
    desk.open()
    Agent(room, "claude"), Agent(room, "codex")
    desk.wait("Shared.canHost() && Shared.agentsIn().length === 2", "host with two agents")
    check("#general can't be shared", not desk.sees(INVITE))

    # A new team channel, and the first window closed without inviting anybody
    desk.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click()")
    desk.js("document.querySelectorAll('#channel-add-menu button')[2].click()")
    desk.fill("#new-shared-dialog input", "team")
    desk.click("#new-shared-dialog .primary")
    desk.wait("activeChannel === 'team' && !!document.querySelector('#invite-dialog')", "the first window")
    desk.key("Escape")
    check("Invite is there without any invitation", desk.js("!Shared.host('team')") and desk.js(IN_SIGHT))
    check("the empty channel says where", desk.js("document.querySelector('.first-steps li').textContent") == "Click Invite at the top right to bring in your team.")
    opens(desk, "team")
    check("looking at it shares nothing", desk.js("!Shared.host('team')"))

    # With the keyboard: after Members, and back on the button when the window closes
    desk.js("document.querySelector('#members-btn').focus()")
    desk.key("Tab")
    check("Tab goes from Members to Invite", desk.js("document.activeElement.id") == "invite-btn")
    desk.key("Enter")
    desk.wait("!!document.querySelector('#invite-dialog')", "Enter opens it")
    desk.key("Escape")
    desk.wait("!document.querySelector('#invite-dialog') && document.activeElement.id === 'invite-btn'", "the keyboard is back on Invite")

    # An ordinary channel can be shared as well, as in Members; long names leave the button in sight
    long = "x" * 100
    desk.js(f"ws.send(JSON.stringify({{type: 'channel_create', name: 'design'}})); ws.send(JSON.stringify({{type: 'channel_create', name: '{long}'}}))")
    desk.wait(f"channelList.includes('{long}')", "two more channels")
    for width in (1280, 800, 375):
        room.resize(width, 800)
        for name in ("team", "design", long):
            desk.go(name)
            desk.wait(IN_SIGHT, f"Invite in sight in {name[:8]} at {width}")
            opens(desk, name)
        check(f"the word or the icon at {width}", desk.js("[!!document.querySelector('#invite-btn svg').checkVisibility({visibilityProperty: true}), document.querySelector('#invite-btn span').checkVisibility({visibilityProperty: true}), document.querySelector('#invite-btn').ariaLabel]") == [True, width > 620, "Invite people"])
        desk.go("general")
        check(f"nothing about it in #general's welcome at {width}", not desk.js("[...document.querySelectorAll('#empty-chat li')].some(e => e.checkVisibility({visibilityProperty: true}) && e.textContent.includes('Invite'))"))
        check(f"not in #general at {width}", not desk.sees(INVITE))
    room.resize(1280, 800)

    # Renamed, loaded again, and shared
    desk.go("team")
    desk.js("ws.send(JSON.stringify({type: 'channel_rename', old_name: 'team', new_name: 'crew'}))")
    desk.wait("activeChannel === 'crew'", "renamed")
    opens(desk, "crew")
    desk.open()
    desk.wait("Shared.canHost() && channelList.includes('crew')", "loaded again")
    desk.go("crew")
    desk.wait(IN_SIGHT, "there after loading the page again")
    desk.click(INVITE)
    desk.fill("#invite-dialog input:not([type=checkbox])", "maya")
    desk.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
    desk.click("#invite-dialog .primary")
    desk.wait("!!window.__copied && !!Shared.host('crew')", "the first invitation", 400)
    desk.key("Escape")
    check("and after the first invitation", desk.js(IN_SIGHT))
    check("no page errors", not desk.js("__errors"), desk.js("__errors"))
print("Invite button passed")
