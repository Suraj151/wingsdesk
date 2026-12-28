"""The file of the team channels can't be opened at the start: the page says that they are off, in one of them only its own
agents are left, and Members says why that can't be changed. At the next start everything is as it was."""
from live_harness import LiveRoom
from panel_tools import Agent, Desk

TOAST = "[...document.querySelectorAll('.toast, [role=alert], [role=status]')].map(e => e.innerText).join(' ')"

with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    agents = [Agent(room, name) for name in ('claude', 'codex')]
    wait("Shared.agentsIn().length === 2", "both agents")
    js("ws.send(JSON.stringify({type:'channel_create',name:'design'}))")
    wait("channelList.includes('design')", "second channel")
    made = js("""fetch('/api/sharing/design/invites', {method: 'POST', headers: {'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json'},
        body: JSON.stringify({uses: 1, agents: ['claude']})}).then(r => r.status)""")
    assert made == 200, made
    file = room.tmp / "data" / "channel-sharing.sqlite3"
    room.restart_server(lambda: file.chmod(0))
    desk.open()
    wait(f"/Team channels are off now: only the agents you had added to them can work there. Restart WingsDesk/.test({TOAST})", "the sentence")
    wait("agentConfig.claude && agentConfig.codex", "both agents are here again")
    desk.go('design')
    wait("Shared.agentsIn().join() === 'claude' && Shared.agentsIn('general').length === 2", "only its own agent")
    desk.click('#members-btn')
    desk.click('[data-channel-agent=codex] .add-agent')
    wait("/Team channels are off now, so their agents can't be changed/.test(document.querySelector('#members-dialog').innerText)", "why not")
    assert not js("Shared.isIn('codex')")
    desk.key('Escape')
    room.restart_server(lambda: file.chmod(0o600))
    desk.open()
    desk.go('design')
    wait("!!Shared.host('design') && Shared.agentsIn().join() === 'claude'", "it is a team channel again")
    assert "Team channels are off" not in js(TOAST)
    assert not js('__errors'), js('__errors')
    print('PASS team channels off: told, closed to other agents, not to be changed, back at the next start')
