"""Pick and reopen skills after paging through a 60,000-message channel."""
import json
import time
from panel_tools import Desk
from find_live import LiveRoom, former_name
from wingsdesk.server.skills import SkillStore

class HistoryRoom(LiveRoom):
    def _start_server(self):
        data = self.tmp / 'data'
        (data/'settings.json').write_text(json.dumps(dict(channels=['general'], history_limit='all')))
        skills = SkillStore(str(data / 'skills.json'))
        for name in ('review-code', 'verify-tests'):
            skills.create(name, 'Review', 'Instructions for ' + name, 'maya')
        old = skills.named('review-code', 'general')
        tag = dict(type='skill', id=old['uid'], name=old['name'], label=old['name'])
        with former_name.chat_file(data).open('x') as out:
            for i in range(60000):
                print(json.dumps(dict(id=i, sender='maya', text='#review-code' if i == 58999 else f'Board pin{i:06}',
                                      metadata={'refs':[tag]} if i == 58999 else {}, channel='general',
                                      timestamp=1700000000 + i, time='12:00', type='chat')), file=out)
        return super()._start_server()

with HistoryRoom() as p:
    p.call('Page.addScriptToEvaluateOnNewDocument', source="localStorage.setItem('help_seen','1')")
    p.open_page()
    p.wait("!historyLoading && hasMessage(59999)", "newest")
    assert not p.js("hasMessage(58999)")
    time.sleep(1)
    pos = p.js("(()=>{let r=document.querySelector('#timeline').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()")
    for _ in range(15):
        if p.js("hasMessage(58999)"):
            break
        count = p.js("undrawn.get(activeChannel)?.length || 0")
        p.call("Input.dispatchMouseEvent", type="mouseWheel", **pos, deltaX=0, deltaY=-30000)
        time.sleep(.2)
        p.wait(f"(undrawn.get(activeChannel)?.length || 0) < {count} || hasMessage(58999)", "older rows")
    assert p.js("hasMessage(58999) && !hasMessage(100)")

    p.wait("!!drawnRow(58999)?.querySelector('.msg-tag')", "older skill reference drawn")
    p.js("drawnRow(58999).querySelector('.msg-tag').click()")
    p.wait("document.querySelector('#skills-page .skill-view')?.innerText.includes('Instructions for review-code')", "older skill opened")
    p.js("document.querySelector('#skills-page').close()")
    desk = Desk(p)
    p.js("document.querySelector('#input').focus()")
    for name in ('review-code', 'verify-tests'):
        desk.type('#' + name)
        target = f"""[...document.querySelectorAll('#tag-menu .tag-item')].find(r =>
            r.querySelector('.tag-kind').innerText === 'Skill' &&
            r.querySelector('.mention-name').innerText.split(':')[0] === '{name}')"""
        p.wait(f"!!({target})", name)
        p.js(f"({target}).dispatchEvent(new MouseEvent('mousedown', {{bubbles:true,cancelable:true}}))")
    refs = p.js("Tags.refs(document.querySelector('#input').value)")
    assert [r['name'] for r in refs] == ['review-code', 'verify-tests'], refs
    p.js("sendMessage()")
    tags = "document.querySelectorAll('#messages .message[data-id=\"60000\"] .msg-tag')"
    p.wait(tags + ".length === 2", "sent both skills")
    desk.open()
    p.wait(tags + ".length === 2", "restored both skills")
    p.js(tags + "[1].click()")
    p.wait("document.querySelector('#skills-page .skill-view')?.innerText.includes('Instructions for verify-tests')", "correct saved skill")
    print('PASS 60k channel, wheel paging, two skills, send, reload and open')
