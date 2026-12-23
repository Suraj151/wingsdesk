"""Workspace channel picker in LiveRoom with controlled workspace API replies."""
from live_harness import LiveRoom
from panel_tools import Desk, check

EDIT = '#workspace-list .workspace-edit-channels'
FIELD = '.workspace-picker input[role=combobox]'
SAVE = ('.workspace-picker button', 'Save')
MOCK = r"""
(() => {
  const real = window.fetch;
  const state = window.fixture = {channels:['general','launch'], writes:[]};
  const row = () => ({own_id:'shop', name:'shop', linked:true, git:true, folder:'shop',
    channels: state.channels.map((channel,i) => ({channel, kind:'private', id:i+1, linked:true}))});
  window.fetch = async (url, opts={}) => {
    const path = new URL(url, location.href).pathname;
    if (path === '/api/workspaces/own/shop/channels' && opts.method === 'PUT') {
      const body = JSON.parse(opts.body);
      state.writes.push(body);
      if (state.pause) await new Promise(resolve => state.resume = resolve);
      if (state.stale) return Response.json({error:'Changed meanwhile, reload'}, {status:409});
      state.channels = body.channels.filter(c => c !== state.deny);
      const problems = state.deny ? [{channel:state.deny,error:'Host away'}] : [];
      return Response.json({workspace:row(), problems});
    }
    if (!opts.method || opts.method === 'GET') {
      if (path === '/api/workspaces/own') return Response.json([row()]);
      if (path === '/api/workspaces' && state.race) {  // a change from elsewhere redraws the list meanwhile
        state.race = false;
        setTimeout(() => { state.raced = true; Workspaces.refresh(); });
        await new Promise(resolve => setTimeout(resolve, 400));
      }
      if (path === '/api/workspaces') return Response.json({workspaces:[
        {...row(),id:1,channel:'general'}, {id:17,name:'peer',linked:false,channel:'general'}]});
      if (path === '/api/workspaces/elsewhere') return Response.json({workspaces:
        row().channels.slice(1).map(c => ({...row(),...c}))});
    }
    return real(url,opts);
  };
})();
"""


def main():
    with LiveRoom() as room:
        d = Desk(room)
        d.open()
        for name in ('launch','study','sample'):
            d.js(f"ws.send(JSON.stringify({{type:'channel_create',name:'{name}'}}))")
            d.wait(f"channelList.includes('{name}')", name)
        d.js(MOCK)
        d.js("switchChannel('general'); PageStart['changes-panel'].show()")
        d.wait(f"!!document.querySelector('{EDIT}')", 'own channel editor')
        check('one owner card and no peer editor', d.js(f"document.querySelectorAll('{EDIT}').length===1 && "
              "document.querySelectorAll('#workspace-list .workspace').length===2"))
        d.click(EDIT)
        d.click(FIELD)
        d.type('study')
        d.key('Escape')  # the list stays in sight under the field (open mode), so one Escape closes the field
        d.wait("!document.querySelector('.workspace-picker')", 'Escape cancels')
        check('the page stays', d.js("document.querySelector('#app-main').classList.contains('page-open') && document.activeElement?.matches('.workspace-edit-channels')"))
        check('cancel sends nothing', d.js('fixture.writes.length===0'))
        room.resize(360, 760)
        d.click(EDIT)
        d.click(FIELD)
        d.type('study')
        d.key('Enter')
        d.js('fixture.pause=true')
        d.click(SAVE)
        d.wait('!!fixture.resume', 'delayed request')
        d.js('Workspaces.refresh()')
        check('refresh preserves pending edit', d.js("!!document.querySelector('.workspace-picker')"))
        d.js('fixture.pause=false; fixture.resume()')
        d.wait("!document.querySelector('.workspace-picker')", 'save completed')
        check('one guarded write', d.js('fixture.writes') == [
            {'channels':['general','launch','study'],'previous':['general','launch']}], d.js('fixture.writes'))
        room.resize(1280,800)
        d.click(EDIT)
        d.click('.workspace-picker [aria-label="Remove from #launch"]')
        d.click(SAVE)
        check('detach waits for confirmation', d.js('fixture.writes.length===1'))
        d.click(('.workspace-picker button','Confirm removal'))
        d.wait("fixture.channels.join(',')==='general,study' && !document.querySelector('.workspace-picker')", 'detached')
        d.click(EDIT)
        d.click(FIELD)
        d.type('launch')
        d.click('.workspace-picker [data-channel=launch]')
        d.js('fixture.stale=true')
        d.click(SAVE)
        d.wait("document.querySelector('#workspace-list').innerText.includes('Changed meanwhile')", 'stale save warning')
        check('no stale overwrite',d.js("fixture.channels.join(',')==='general,study'"))
        d.js("fixture.stale=false; fixture.deny='sample'")
        d.click(('.workspace-picker button', 'Reload'))
        d.wait("!document.querySelector('.workspace-picker')", 'Reload discards stale draft')
        d.click(EDIT)
        d.click(FIELD)
        d.type('launch')
        d.key('Enter')
        d.click(FIELD)
        d.type('sample')
        d.key('Enter')
        d.click(SAVE)
        d.wait("document.querySelector('#workspace-list').innerText.includes('Host away')", 'partial failure warning')
        check('only successful channels retained', d.js("fixture.channels.join(',')==='general,study,launch'"))
        # The same partial refusal while a change from elsewhere redraws the list: the refusal stays.
        d.js("document.querySelector('#workspace-list p.review-warn-text').textContent = ''")
        d.click(EDIT)
        d.click(FIELD)
        d.type('sample')
        d.key('Enter')
        d.js('fixture.race=true')
        d.click(SAVE)
        d.wait("fixture.raced && document.querySelector('#workspace-list').innerText.includes('Host away')", 'partial failure warning after a redraw')
        check('no browser errors', not d.js('__errors'), d.js('__errors'))


if __name__ == '__main__':
    main()
