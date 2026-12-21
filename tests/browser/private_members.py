"""Private membership through the real Members dialog and a temporary server."""
from live_harness import LiveRoom
from panel_tools import Agent, Desk


with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    agents = [Agent(room, name) for name in ('claude', 'codex')]
    wait("Shared.agentsIn().length === 2", "both agents")
    js("ws.send(JSON.stringify({type:'channel_create',name:'design'}))")
    wait("channelList.includes('design')", "second channel")
    desk.go('design')
    desk.click('#members-btn')

    def remove(name):
        row = '[data-channel-agent="' + name + '"]'
        desk.click(row + ' button')
        desk.click(row + ' .member-ask + button')
        wait(f"!Shared.isIn('{name}')", "removed " + name)

    remove('codex')
    assert js("Shared.agentsIn('general').length === 2 && Shared.agentsIn().join() === 'claude'")
    assert js("!getMentionCandidates().some(a => a.name === 'codex') && Recipients.current('@all').names.join() === 'claude'")
    room.resize(375, 740)
    remove('claude')
    assert not desk.fits('#members-dialog, #members-dialog button')
    desk.key('Escape')
    desk.open()
    desk.go('design')
    wait("agentConfig.codex && agentConfig.claude && !Shared.agentsIn().length", "empty list survives reload")
    desk.fill('#input', '@codex draft')
    wait("!!document.querySelector('#channel-agent-hint button')", "hint")
    desk.net("(m,p) => p === '/api/channel-agents' ? [507, {error:'Could not save'}] : null")
    desk.click('#channel-agent-hint button')
    wait("document.querySelector('#channel-agent-hint').innerText.includes('Could not save')", "save failed")
    assert not js("Shared.isIn('codex')")
    desk.net('null')
    desk.click('#channel-agent-hint button')
    wait("Shared.isIn('codex') && document.querySelector('#channel-agent-hint').hidden", "added")
    assert js("document.querySelector('#input').value === '@codex draft' && !Shared.isIn('claude')")
    desk.click('#members-btn')
    desk.click('[data-channel-agent=claude] .add-agent')
    wait("Shared.agentsIn().length === 2", "added from Members")
    assert not js('__errors'), js('__errors')
    print('PASS private channel membership, reload, failed save, Add and draft preservation')
