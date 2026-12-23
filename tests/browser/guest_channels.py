"""Two local installations, one shared channel and two distinct private channels."""
import json
import time
from live_harness import LiveRoom
from panel_tools import Agent, Desk


def fill(desk, selector, value):
    desk.js(f"""(() => {{ const input = document.querySelector({json.dumps(selector)});
        input.value = {json.dumps(value)};
        input.dispatchEvent(new Event('input', {{bubbles:true}})); }})()""")


def main():
    with LiveRoom() as host, LiveRoom() as member:
        maya, ben = Desk(host), Desk(member)
        for desk, name in ((maya, 'maya'), (ben, 'ben')):
            desk.open()
            desk.js(f"ws.send(JSON.stringify({{type:'channel_create',name:'{name}-private'}}))")
            desk.wait(f"channelList.includes('{name}-private')", "private channel created")
        agent = Agent(host, 'claude')
        maya.wait("!!agentConfig.claude", "agent online")
        maya.share('launch', 'claude')
        ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
        fill(ben, '#join-dialog input', maya.js('__copied'))
        ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview")
        fill(ben, '#join-dialog .shared-card ~ label input', 'ben')
        ben.js("document.querySelector('#join-dialog .primary').click()")
        ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
        key = ben.js("activeChannel")
        for desk, own, other in [(maya,'maya','ben'), (ben,'ben','maya')]:
            desk.wait(f"!!document.querySelector('#channel-sidebar-list [data-channel={own}-private]')", "own channel")
            assert desk.js(f"!_channelNames().includes('{other}-private')")
        def guest_scope():
            row = f"document.querySelector('#channel-sidebar-list [data-channel=' + CSS.escape({json.dumps(key)}) + ']')"
            ben.wait(f"!!{row}", "joined channel listed")
            assert ben.js(f"!{row}.querySelector('.channel-sidebar-row-actions')")
            assert ben.js("!document.querySelector('#channel-sidebar-list').textContent.includes('maya-private')")
        guest_scope()
        def open_card(target):
            ben.click("#side-all-channels")
            ben.wait("!!document.querySelector('#all-channels-page[open] .channel-card')", "cards loaded")
            actions = ben.js("""Object.fromEntries([...document.querySelectorAll('.channel-card')].map(c =>
                [c.dataset.channel, [...c.querySelectorAll('[data-action]')].map(b=>b.dataset.action)]))""")
            assert 'maya-private' not in actions and 'open' in actions[key], actions
            assert not {'rename','delete'}.intersection(actions[key]), actions
            assert {'rename','delete'}.issubset(actions['ben-private']), actions
            assert 'leave' in actions[key] and 'leave' not in actions['ben-private'], actions
            people = ben.js(f"document.querySelector('.channel-card[data-channel=' + CSS.escape({json.dumps(key)}) + '] .channel-card-members')?.textContent")
            assert people == '2 members', people
            ben.click(f'.channel-card[data-channel="{target}"] [data-action="open"]')
        open_card('ben-private')
        ben.wait("activeChannel === 'ben-private'", 'private selected')
        guest_scope()
        open_card(key)
        ben.wait(f"activeChannel === {json.dumps(key)}", "team selected")
        guest_scope()
        # Leave from the card: the same question as in Members; Cancel keeps the channel
        ben.click("#side-all-channels")
        ben.wait("!!document.querySelector('#all-channels-page[open] .channel-card')", "cards again")
        ben.click(f'.channel-card[data-channel="{key}"] [data-action="leave"]')
        ben.wait("/You need a new invite/.test(document.querySelector('#ask-once')?.innerText)", "leave question")
        ben.js("[...document.querySelectorAll('#ask-once button')].find(b => b.textContent === 'Cancel').click()")
        ben.wait("!document.querySelector('#ask-once')", "cancel closes")
        assert ben.js(f"Shared.is({json.dumps(key)}) && _channelNames().includes({json.dumps(key)})")
        ben.js("document.querySelector('#all-channels-page').close()")
        # A second team channel, left for real from its card
        maya.share('second', 'claude')
        ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
        fill(ben, '#join-dialog input', maya.js('__copied'))
        ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "second preview")
        fill(ben, '#join-dialog .shared-card ~ label input', 'ben')
        ben.js("document.querySelector('#join-dialog .primary').click()")
        ben.wait(f"Shared.is(activeChannel) && activeChannel !== {json.dumps(key)} && !document.querySelector('#join-dialog')", "joined second", 400)
        second = ben.js("activeChannel")
        ben.click("#side-all-channels")
        sel = f".channel-card[data-channel={json.dumps(second)}]"
        ben.wait(f"!!document.querySelector({json.dumps(sel + ' [data-action=leave]')})", "second card")
        ben.click(f'.channel-card[data-channel="{second}"] [data-action="leave"]')
        ben.wait("!!document.querySelector('#ask-once .review-main')", "leave question 2")
        ben.js("document.querySelector('#ask-once .review-main').click()")
        ben.wait(f"!_channelNames().includes({json.dumps(second)}) && !document.querySelector('#ask-once')", "left second", 400)
        ben.wait(f"!document.querySelector({json.dumps(sel)})", "card gone after leaving")
        assert ben.js(f"Shared.is({json.dumps(key)})"), "the first team channel stays"
        # Leaving one team channel leaves the other one from the same host alone, on both sides
        time.sleep(3)
        assert ben.js(f"Shared.status({json.dumps(key)})") == 'live', f"leaving #second ended the other team channel too: {ben.js(f'Shared.status({json.dumps(key)})')}"
        maya.wait("Shared.memberCount('second') === 1", "the host sees ben gone from #second")
        hosted = maya.js("Shared.memberCount('launch')")
        assert hosted == 2, f"leaving #second removed ben from #launch on the host too: {hosted} member(s)"
        ben.js("document.querySelector('#all-channels-page')?.close()")
        ben.js(f"switchChannel({json.dumps(key)})")
        ben.wait(f"activeChannel === {json.dumps(key)}", "member back in the first team channel")
        maya.js("switchChannel('launch')")
        maya.wait("activeChannel === 'launch'", "host back in launch")
        maya.wait("""!!document.querySelector('#members-btn')""", "members")
        maya.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog [aria-label=\"Remove ben\"]').click(); document.querySelector('#ask-once .review-main').click()")
        ben.wait("document.querySelector('#input').disabled && /Access ended by/.test(document.querySelector('#shared-note').innerText)", "access removed", 600)
        ben.js("document.querySelector('#shared-forget').click()")
        ben.wait(f"!_channelNames().includes({json.dumps(key)})", "forgotten")
        assert ben.js("channelList.includes('ben-private')")
        print('guest channel boundaries passed')

if __name__ == '__main__':
    main()
