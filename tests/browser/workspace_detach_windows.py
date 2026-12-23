"""Two independent Chromium windows and one disposable desktop server."""
from live_harness import LiveRoom, open_file, type_text, wait_text, file_text
from workspace_channels_live import Desk, workspaces, check


def run(dirty):
    with LiveRoom() as a, LiveRoom() as b:
        b.base = a.base
        key = (a.home / '.local/state/wingsdesk' / f"desktop-{a.base.split(':')[-1]}.key").read_text().strip()
        b.call('Network.setExtraHTTPHeaders', headers={'x-wingsdesk-desktop':key})
        first, second = Desk(a), Desk(b)
        first.open()
        first.js("ws.send(JSON.stringify({type:'channel_create',name:'launch'}))")
        first.wait("channelList.includes('launch')", 'created')
        folder = a.tmp / 'shop'
        folder.mkdir()
        source = folder / 'cart.py'
        source.write_text('total = 1\n')
        pick = workspaces.pick(a.tmp / 'data', folder)['pick']
        first.api('workspaces?channel=general', 'POST', {'name':'shop', 'folder':pick})
        own = first.api('workspaces?channel=general')['workspaces'][0]['own_id']
        url = f'workspaces/own/{own}/channels'
        linked = first.api(url, 'PUT', {'channels':['general','launch']})
        check('same folder in two channels', not linked['problems'], linked)
        second.open()
        for d, name in [(first,'general'), (second,'launch')]:
            d.js(f"switchChannel('{name}'); PageStart['changes-panel'].show()")
            d.wait(f"document.querySelector('.workspace-channel')?.textContent==='#{name}'", name)
            d.click(('#workspace-list button','Open files'))
            open_file(d.room, 'cart.py')
            wait_text(d.room, 'total = 1\n', name)
        if dirty:
            second.js("""window.copyChatContent=async text=>{window.copied=text};
                __net.rule=(method,path)=>path.includes('/live/push')?new Promise(r=>window.release=r):null""")
            type_text(b, 'my unsent draft')
            second.wait('!!window.release','blocked push')
        result = first.api(url, 'PUT', {'channels':['general'], 'previous':['general','launch']})
        check('detach succeeded', not result['problems'], result)
        if dirty:
            second.wait("!!document.querySelector('.workspace-undone')", 'draft recovery', 40)
            second.click(('.workspace-undone button','Copy my text'))
            second.wait("window.copied==='my unsent draft'", 'exact draft recovered', 30)
            second.js("window.release(); new Promise(r=>setTimeout(r,500))")
            check('no write after detach', source.read_text()=='total = 1\n')
        else:
            second.wait("!document.querySelector('.workspace-window')",'matching window closed', 40)
        check('unrelated window stays open', file_text(a)=='total = 1\n')
        for d in [first,second]:
            check('no JS errors', not d.js('__errors'),d.js('__errors'))


if __name__=='__main__':
    run(True)
    run(False)
