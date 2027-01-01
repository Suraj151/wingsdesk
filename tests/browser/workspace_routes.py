"""Start with a closed panel, then follow workspace names through real receiving pages."""
import json
import sys
from live_harness import ROOT, LiveRoom
sys.path.insert(0, str(ROOT))
from member_scope import fill
from panel_tools import Agent, Desk
from wingsdesk.server import workspaces


def create(desk, name, start):
    folder = desk.room.tmp / name
    folder.mkdir()
    (folder / 'sample.txt').write_text(name)
    desk.js(f"window.picked = {json.dumps(workspaces.pick(desk.room.tmp / 'data', folder))}; true")
    desk.click(start)
    desk.wait("!!document.querySelector('#workspace-name, #workspace-list .workspace-add')?.checkVisibility({visibilityProperty: true})", "form or New workspace")
    if not desk.sees('#workspace-name'):
        # The + opens the form by itself a moment after the list: then the button is gone already.
        desk.js("document.querySelector('#workspace-list .workspace-add')?.click()")
        desk.wait("!!document.querySelector('#workspace-name')", "the form")
    desk.fill("#workspace-name", name)
    desk.click(('.workspace-new button', 'Choose folder…'))
    desk.wait(f"document.querySelector('.workspace-picked').textContent === '{name}'", 'picked folder')
    desk.click(('.workspace-new button', 'Create'))
    desk.wait(f"document.querySelector('#workspace-list').innerText.includes('{name}') && !document.querySelector('#workspace-name')", 'created')
    desk.key('Escape')
    desk.wait("document.querySelector('#changes-panel').classList.contains('hidden')", 'closed')
    print('PASS create', name)


def main():
    with LiveRoom() as host, LiveRoom() as guest:
        host.call('Page.addScriptToEvaluateOnNewDocument', source="window.pywebview={api:{choose_workspace_folder:async()=>window.picked}}")
        a, b = Desk(host), Desk(guest)
        a.open()
        b.open()
        create(a, 'privateproject', ('#side-workspace button', 'All workspaces'))
        agent = Agent(host, 'claude')
        a.wait("!!agentConfig.claude", "agent ready")
        a.share('launch', 'claude')
        create(a, 'early', '#side-head-workspace .channel-sidebar-header-add')
        b.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(x => x.checkVisibility({visibilityProperty: true})).click();document.querySelectorAll('#channel-add-menu button')[1].click()")
        fill(b, '#join-dialog input', a.js('__copied'))
        b.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", 'host')
        fill(b, '#join-dialog .shared-card ~ label input', 'ben')
        b.js("document.querySelector('#join-dialog .primary').click()")
        b.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", 'joined', 400)
        key = b.js('activeChannel')
        side = "document.querySelector('#side-workspace').textContent"
        b.wait(f"{side}.includes('early')", 'before join')
        assert not b.js(f"{side}.includes('privateproject')")
        print('PASS existing workspace and private isolation')
        create(a, 'later', '#side-workspace .side-more')
        b.fill('#input','please review #lat')
        b.wait("document.querySelector('#tag-menu .tag-item')?.innerText.includes('later')", 'new suggestion', 160)
        b.key('Tab')
        b.key('Enter')
        a.wait("!!document.querySelector('#messages .msg-tag')", 'delivered')
        print('PASS keyboard tag after join')
        a.click('#messages .msg-tag')
        a.wait("document.querySelector('.workspace-window[open] .review-side')?.innerText.includes('later')", 'received link opens the tagged workspace')
        print('PASS received tag')
        b.click('#side-workspace .side-more')
        b.wait("document.querySelector('#workspace-list').innerText.includes('maya/later')", 'All workspaces')
        b.key('Escape')
        b.go('general')
        b.wait(f"!{side}.includes('later')", 'no shared names in private channel')
        b.go(key)
        b.wait(f"{side}.includes('maya/later')", 'returned')
        print('PASS All workspaces and switch')
        for who in [None, guest, host]:
            if who:
                who.restart_server()
            if who is host:
                a.open()
                a.go('launch')
            b.open()
            b.wait(f"Shared.keys().includes({json.dumps(key)})", "joined channels restored", 400)
            b.go(key)
            b.wait(f"{side}.includes('maya/later')", 'same workspace', 160)
            b.fill('#input','#lat')
            b.wait("document.querySelector('#tag-menu .tag-item')?.innerText.includes('maya/later')", 'still offered')
            b.key('Escape')
            print('PASS', 'reload' if not who else 'restart member' if who is guest else 'restart host')
        guest.resize(375,740)
        b.fill('#input','#ear')
        b.wait("document.querySelector('#tag-menu .tag-item')?.innerText.includes('maya/early')", 'mobile')
        b.click('#tag-menu .tag-item')
        assert b.js("document.querySelector('#input').value") == '#maya/early '
        print('PASS narrow click')
        agent.on = False


if __name__ == '__main__':
    main()
