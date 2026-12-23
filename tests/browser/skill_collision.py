"""Real workspace, channel and skill picker. No active agents required."""
import json
from live_harness import LiveRoom
from panel_tools import Desk
from live_harness import ROOT
import sys
sys.path.insert(0,str(ROOT))
from wingsdesk.server.skills import SkillStore
class SkillsRoom(LiveRoom):
    def _start_server(self):
        db=SkillStore(str(self.tmp/'data'/'skills.json'))
        for name in ('general','review-code'):
            db.create(name,'Example test','Check the file','maya')
        return super()._start_server()
with SkillsRoom() as room:
    d=Desk(room)
    d.open()
    js,wait=d.js,d.wait
    d.api('workspaces?channel=general','POST',dict(name='general'))
    js('Tags.load()')
    def pick(kind, name):
        d.type('#'+name)
        target=f"""[...document.querySelectorAll('#tag-menu .tag-item')].find(r=>r.querySelector('.tag-kind').innerText==={json.dumps(kind)} && r.querySelector('.mention-name').innerText.split(':')[0]==={json.dumps(name)})"""
        wait(f"!!({target})",kind+' '+name)
        js(f"({target}).dispatchEvent(new MouseEvent('mousedown',{{bubbles:true,cancelable:true}}))")
    def verify(kinds):
        refs=js("Tags.refs(document.querySelector('#input').value)")
        print(refs,flush=True)
        assert [r['type'] for r in refs]==kinds
        assert len({r['label'] for r in refs})==len(kinds)
        js('sendMessage()')
        wait(f"document.querySelectorAll('#messages .msg-tag').length==={len(kinds)}",'typed refs persisted')
        d.open()
        wait(f"document.querySelectorAll('#messages .msg-tag').length==={len(kinds)}",'restored refs')
    js("document.querySelector('#input').focus()")
    results=[]
    for folded in (False,True):
        if folded:
            d.click('#side-rail-toggle')
        order=js(r"""[...document.querySelectorAll('#channel-sidebar .side-fold')].filter(b=>b.checkVisibility({visibilityProperty: true})).map(b=>[b.textContent.trim().split(/\s/)[0],b.getBoundingClientRect().top])""")
        print('folded',folded,order,flush=True)
        names=[n for n,y in order]
        results.append(names == ['Channels', 'Workspaces', 'Jobs', 'Skills', 'Sessions'])
        assert [y for n,y in order]==sorted(y for n,y in order)
    d.click('#side-rail-toggle')
    js("document.querySelector('#input').focus()")
    assert all(results), results
    pick('Skill','general')
    pick('Workspace','general')
    pick('Skill','review-code')
    pick('Channel','general')
    verify(['skill','workspace','skill','channel'])
    print('skill collisions passed')
