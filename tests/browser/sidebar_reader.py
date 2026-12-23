"""Sidebar controls that don't navigate must leave the open file in place."""
import sys
from live_harness import LiveRoom, ROOT, open_file
from panel_tools import Desk
from side_lists import call

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces

with LiveRoom(1280, 800) as room:
    d = Desk(room)
    d.open()
    js, wait = d.js, d.wait
    for i in range(16):
        js(f"ws.send(JSON.stringify({{type:'channel_create',name:'notes{i}'}}))")
        wait(f"channelList.includes('notes{i}')", "channel")
    d.go('general')
    folder = room.tmp / 'project'
    folder.mkdir()
    (folder / 'notes.md').write_text('# Notes\n\n' + 'Paragraph\n\n' * 100)
    made = call(d, '/api/workspaces?channel=general', {'name':'project'})
    workspaces.link(room.tmp / 'data', made['link_id'], folder.resolve())
    js("Tags.load('general')")
    wait("tagWorkspaces().some(w=>w.linked) && !!document.querySelector('#side-workspace .side-name')", 'linked')
    d.click('#side-workspace .side-name')
    open_file(room, 'notes.md')
    d.click(('.workspace-window button', 'Preview'))
    wait("!!document.querySelector('.workspace-preview h1')", 'preview')
    js("window.original=document.querySelector('.workspace-preview');original.scrollTop=160")

    def kept(action):
        assert js("activeChannel==='general' && original.isConnected && original.checkVisibility({visibilityProperty: true}) && original.scrollTop===160"), action
        print('PASS', action)

    for group in ('channel-sidebar-list', 'session-dock-list', 'side-skill', 'side-job', 'side-workspace'):
        for _ in range(2):
            d.click(f'.side-fold[aria-controls="{group}"]')
            kept(group)
    x, y = d.spot('.channel-sidebar-row[data-channel=notes0]')
    room.call('Input.dispatchMouseEvent', type='mouseWheel', x=x, y=y, deltaX=0, deltaY=450)
    wait("document.querySelector('#channel-sidebar-list').scrollTop>0", 'list scrolled')
    kept('channel scroll')
    x, y = js("""(() => {
        const b=document.querySelector('#side-foot').getBoundingClientRect();
        return [b.left+2,b.top+2];
    })()""")
    assert js(f"document.elementFromPoint({x},{y}).id==='side-foot'")
    for event in ('mousePressed', 'mouseReleased'):
        room.call('Input.dispatchMouseEvent', type=event, x=x, y=y, button='left', clickCount=1)
    kept('empty space')
    d.click('#channel-sidebar-add')
    kept('opening channel menu')
    if js("!!document.querySelector('#channel-add-menu')"):
        d.key('Escape')
        kept('dismiss menu')
        d.click('#channel-sidebar-add')
        d.click('#channel-add-menu button')
    d.click('.channel-inline-create .cancel-btn')
    kept('cancel create')
    for cancel in ('button', 'Escape'):
        row = '.channel-sidebar-row[data-channel=notes1]'
        x, y = d.spot(row)
        room.call('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y)
        d.click(row + ' button[title=Rename]')
        kept('start rename')
        if cancel == 'Escape':
            d.key('Escape')
        else:
            d.click('.channel-inline-create .cancel-btn')
        kept('cancel rename with ' + cancel)
    x, y = d.spot(row)
    room.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
    d.click(row + " button[title=Delete]")
    d.sure("Cancel")
    kept("cancel delete")
    # A reader that vetoes navigation must still be asked before a page opens.
    for kind in ('skill', 'job', 'workspace'):
        js("""window.vetoes=0; original.closest('dialog').addEventListener('cancel', e=>{
            window.vetoes++; e.preventDefault(); e.stopImmediatePropagation();
        }, {once:true, capture:true})""")
        d.click(f'#side-head-{kind} .channel-sidebar-header-add')
        assert js("window.vetoes") == 1, kind
        kept('veto navigation to ' + kind)
    d.click('.channel-sidebar-row[data-channel=notes1]')
    wait("activeChannel==='notes1' && !original.isConnected", 'intentional navigation')
    assert not js('__errors.length'), js('__errors')
