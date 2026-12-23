"""Two local installations, one shared channel and two distinct private channels."""
import json
from live_harness import LiveRoom
from panel_tools import Agent, Desk
from find_lists import SLOW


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
        maya.js("""for(let i=0;i<110;i++) ws.send(JSON.stringify({type:'message',text:'past-'+i+'-marker',channel:'launch'}))""")
        maya.wait("document.querySelector('#messages').innerText.includes('past-109-marker')", 'history seeded', 500)
        ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
        fill(ben, '#join-dialog input', maya.js('__copied'))
        ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview")
        fill(ben, '#join-dialog .shared-card ~ label input', 'ben')
        ben.js("document.querySelector('#join-dialog .primary').click()")
        ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
        key = ben.js("activeChannel")
        path = f'shared/{key}/find'
        assert ben.api(path, 'POST', dict(probe=True))['available']
        maya.js("ws.send(JSON.stringify({type:'message',text:'marker-orange',channel:'launch'}))")
        ben.wait("document.querySelector('#messages').innerText.includes('marker-orange')", "message arrived")
        result = ben.api(path, 'POST', dict(text="marker-orange"))
        assert result['total']['value'] == 1 and result['items'][0]['channel'] == key, result
        ben.click('#local-search-toggle')
        ben.wait("!!document.querySelector('.fb-text')", 'guest bar')
        fill(ben, '.fb-text', 'marker-orange')
        ben.wait("document.querySelector('.fb-row')?.innerText.includes('marker-orange')", 'host match')
        ben.click('.fb-row')
        ben.wait("!document.querySelector('#local-search[open]')", 'opened hit')
        ben.click('#local-search-toggle')
        fill(ben, '.fb-text', 'past-0-marker')
        ben.wait("document.querySelector('.fb-row')?.innerText.includes('past-0-marker')", 'old match')
        ben.click('.fb-row')
        ben.wait("!document.querySelector('#local-search[open]') && document.querySelector('#messages').innerText.includes('past-0-marker')", 'old message opened')
        # The host answers the whole word ~800 ms late (MC13): ↓ onto a row of the first letters, the rows are replaced,
        # the keyboard stays on a row and Enter opens it.
        ben.click('#local-search-toggle')
        ben.wait("!!document.querySelector('#local-search[open] .fb-text')", 'guest bar again')
        ben.js(SLOW.replace("WORD", json.dumps("past-105-marker")))
        ben.js("(i => { i.focus(); i.select(); })(document.querySelector('#local-search .fb-text'))")
        ben.type("past-10")
        ben.wait("!!document.querySelector('#local-search .fb-row') && !document.querySelector('#local-search .find-bar').hasAttribute('aria-busy')", 'rows for the first letters')
        ben.type("5-marker")
        ben.wait("window.__slowAsked > 0", "the whole word is asked, slowly")
        ben.key("ArrowDown")
        ben.wait("!document.querySelector('#local-search .find-bar').hasAttribute('aria-busy')", 'the late answer')
        assert ben.js("!!document.activeElement?.matches('#local-search .fb-row')"), ben.js("document.activeElement?.outerHTML?.slice(0, 120)")
        ben.key("Enter")
        ben.wait("!document.querySelector('#local-search[open]') && document.querySelector('#messages').innerText.includes('past-105-marker')", 'Enter opened the late hit')
        ben.js("window.fetch = window.__fastFetch; 1")
        maya.wait("""!!document.querySelector('#members-btn')""", "members")
        maya.js("document.querySelector('#members-btn').click(); document.querySelector('#members-dialog [aria-label=\"Remove ben\"]').click(); document.querySelector('#ask-once .review-main').click()")
        ben.wait("document.querySelector('#input').disabled && /Access ended by/.test(document.querySelector('#shared-note').innerText)", "access removed", 600)
        assert "error" in ben.api(path, "POST", dict(text="marker-orange"))
        ben.js("document.querySelector('#shared-forget').click()")
        ben.wait(f"!_channelNames().includes({json.dumps(key)})", "forgotten")
        assert ben.js("channelList.includes('ben-private')")
        print('guest channel boundaries passed')

if __name__ == '__main__':
    main()
