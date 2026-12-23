"""Owner attaches a real folder to two private channels. WD_SHOTS keeps the picker screenshot."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys

from live_harness import LiveRoom, ROOT
from panel_tools import Desk, check

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces  # noqa: E402

EDIT = '#workspace-list .workspace-edit-channels'
FIELD = '.workspace-picker input[role=combobox]'
SAVE = ('.workspace-picker button', 'Save')


def main():
    with LiveRoom(1280, 800) as room:
        d = Desk(room)
        d.open()
        d.js("ws.send(JSON.stringify({type:'channel_create',name:'launch'}))")
        d.wait("channelList.includes('launch')", 'private channel created')
        folder = room.tmp / 'shop'
        folder.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=folder, check=True)
        (folder / 'cart.py').write_text('total = 1\n')
        token = workspaces.pick(room.tmp / 'data', folder)['pick']
        body = json.dumps({'name': 'shop', 'folder': token})
        created = d.js("""fetch('/api/workspaces?channel=general', {method:'POST',
            headers:{'X-Session-Token':SESSION_TOKEN,'Content-Type':'application/json'},
            body:""" + json.dumps(body) + "}).then(r => r.json())")
        check('created shop', 'id' in created, created)

        def rows(channel):
            return d.js(f"fetch('/api/workspaces?channel={channel}', "
                        "{headers:{'X-Session-Token':SESSION_TOKEN}}).then(r => r.json()).then(r => r.workspaces)")

        def cards(channel, count):
            d.js(f"switchChannel('{channel}'); PageStart['changes-panel'].show()")
            d.wait(f"activeChannel === '{channel}' && document.querySelector('#workspace-list .workspace-channel')"
                   f"?.textContent === '#{channel}' && document.querySelectorAll('#workspace-list .workspace-channel')"
                   f".length === {count}", 'channel badges')
            check('one owner card', d.js("document.querySelectorAll('#workspace-list .workspace').length === 1"))

        def attach():
            d.click(EDIT)
            d.click(FIELD)
            d.type('launch')
            d.key('Enter')
            d.click(SAVE)
            d.wait("!document.querySelector('.workspace-picker') && document.querySelector("
                   "'#workspace-list button.workspace-channel')?.textContent === '#launch'", 'launch attached')
            linked = rows('launch')
            check('same owner group in launch', len(linked) == 1 and linked[0]['own_id'] == group and linked[0]['linked'])

        source = rows('general')
        check('owner group exposed by server', len(source) == 1 and source[0].get('own_id'))
        group = source[0]['own_id']
        cards('general', 1)
        attach()
        d.click(('button.workspace-channel', '#launch'))
        d.wait("activeChannel === 'launch' && document.querySelector('.workspace-channel')?.textContent === '#launch'",
               'navigate by badge')
        d.click(('#workspace-list button', 'Open files'))
        d.wait("document.querySelector('.workspace-window')?.innerText.includes('cart.py')", 'same file in launch')
        check('no errors before reload', not d.js('__errors'), d.js('__errors'))
        d.open()
        cards('general', 2)
        d.click(EDIT)
        if os.environ.get('WD_SHOTS'):
            d.js("document.querySelector('.workspace-picker input[role=combobox]').blur()")
            dest = Path(os.environ['WD_SHOTS'])
            dest.mkdir(parents=True, exist_ok=True)
            (dest / 'workspace-channels.png').write_bytes(base64.b64decode(room.call('Page.captureScreenshot')['data']))
        d.click('.workspace-picker [aria-label="Remove from #launch"]')
        d.click(SAVE)
        check('still linked until confirmation', len(rows('launch')) == 1)
        d.click(('.workspace-picker button', 'Confirm removal'))
        d.wait("!document.querySelector('.workspace-picker') && document.querySelectorAll("
               "'#workspace-list .workspace-channel').length === 1", 'launch detached')
        check('only launch detached', not rows('launch') and rows('general')[0]['own_id'] == group)
        attach()
        check('folder unchanged after retag', (folder / 'cart.py').read_text() == 'total = 1\n')
        check('no errors', not d.js('__errors'), d.js('__errors'))


if __name__ == '__main__':
    main()
