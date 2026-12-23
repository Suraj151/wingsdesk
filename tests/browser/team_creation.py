"""A team channel keeps the owner's choice before the first invitation exists."""
from live_harness import LiveRoom
from panel_tools import Agent, Desk


with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    agents = [Agent(room, name) for name in ('claude', 'codex')]
    wait("Shared.canHost() && Shared.agentsIn().length === 2", "host with two agents")
    for channel, expected in [('alone', []), ('pair', ['claude'])]:
        js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click()")
        js("document.querySelectorAll('#channel-add-menu button')[2].click()")
        desk.fill('#new-shared-dialog input', channel)
        if expected:
            desk.click('#new-shared-dialog input[value=claude]')
        desk.click('#new-shared-dialog .primary')
        wait(f"activeChannel === '{channel}' && !!document.querySelector('#invite-dialog')", 'invite')
        assert js("Shared.agentsIn()") == expected
        desk.key('Escape')
        desk.click('#members-btn')
        assert js("Number(document.querySelector('#members-count').textContent)") == 1 + len(expected)
        desk.key('Escape')

    agents.append(Agent(room, 'gemini'))
    desk.open()
    wait("Shared.canHost() && Shared.agentsIn('general').length === 3", "third agent")
    for channel, expected in [('alone', []), ('pair', ['claude'])]:
        desk.go(channel)
        assert js("Shared.agentsIn()") == expected
        desk.click('#members-btn')
        desk.click('#members-dialog .primary')
        wait("!!document.querySelector('#invite-dialog')", 'reopen invite')
        assert js("[...document.querySelectorAll('#invite-dialog .choose-agents input:checked')].map(t => t.value)") == expected
        if channel == 'alone':
            desk.fill('#invite-dialog input:not([type=checkbox])', 'maya')
        js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
        desk.click('#invite-dialog .primary')
        wait(f"!!window.__copied && !!Shared.host('{channel}')", 'first invite created', 400)
        assert js("Shared.agentsIn()") == expected
        desk.key('Escape')
        if channel == 'alone':
            assert not desk.sees('#recipients-note')
            assert desk.text('#recipients-names') == 'Everyone'
            desk.fill('#input', 'Hello team')
            desk.key('Enter')
            wait("document.querySelector('.message.self')?.innerText.includes('Hello team')", 'team message')
            assert 'No agent was asked' not in desk.text('.message.self')
            assert 'No agent was asked' not in desk.text('#recipients-status')
    assert not js('__errors'), js('__errors')
    print('PASS creation, cancelled invites, later agents, reload and first invitation defaults')
