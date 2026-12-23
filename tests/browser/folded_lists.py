"""A busy folded rail with quiet channels and duplicate initials, using native keyboard events."""
import base64
import json
from pathlib import Path
import sys

from layout_matrix import theme
from live_harness import LiveRoom, ROOT, open_file
from panel_tools import Desk
from side_lists import call

sys.path.insert(0, str(ROOT))
from wingsdesk.server import workspaces

with LiveRoom(1280, 800) as room:
    d = Desk(room)
    d.open()
    js, wait = d.js, d.wait
    theme(room, 'light')
    d.open()
    wait("document.querySelector('#channel-sidebar').firstElementChild.id==='side-rail-toggle'", 'top by default')
    for key, value in [('ArrowDown', 'bottom'), ('ArrowUp', 'top')]:
        d.click('#settings-toggle')
        d.click('#sd-tab-appearance')
        wait("document.querySelector('#setting-fold-place').checkVisibility({visibilityProperty: true})", 'position setting')
        js("document.querySelector('#setting-fold-place').focus()")
        d.key(key)
        wait(f"document.querySelector('#setting-fold-place').value==='{value}'", value)
        d.open()
        selector = "#side-foot + #side-rail-toggle" if value == "bottom" else "#side-rail-toggle:first-child"
        wait(f"!!document.querySelector('{selector}')", value + " after reload")
        assert js("document.querySelector('#setting-fold-place').value") == value
    print("PASS Settings, keyboard choice and reload in both positions")
    channels = ['shop', 'sales'] + [f'room{i}' for i in range(30)]
    for name in channels:
        js(f"ws.send(JSON.stringify({{type:'channel_create', name:'{name}'}}))")
        wait(f"channelList.includes('{name}')", name)
    d.go('general')
    for name in ('sensor', 'station'):
        folder = room.tmp / name
        folder.mkdir()
        (folder / (name + '.md')).write_text('# Weather ' + name + '\n\nConnect the sensor, then check the readings.\n\n## Quick check\n\n- Check the power indicator.\n- Open the serial monitor.\n- Compare readings with the reference sensor.\n')
        result = call(d, '/api/workspaces?channel=general', {'name': name})
        workspaces.link(room.tmp / 'data', result['link_id'], folder.resolve())
    for title in ('Trace sensor', 'Test station'):
        call(d, '/api/jobs', {'title': title, 'channel': 'general', 'created_by': 'maya'})
    js("Tags.load('general')")
    wait("document.querySelectorAll('#side-workspace .side-name').length===2 && document.querySelectorAll('#side-job .side-name').length===2", 'two jobs and workspaces')
    d.click('#side-rail-toggle')
    wait("document.body.classList.contains('side-folded')", 'folded')
    visible = """[...document.querySelectorAll('#channel-sidebar-list .channel-sidebar-row')]
        .filter(r=>r.checkVisibility({visibilityProperty: true})).map(r=>r.dataset.channel)"""
    assert set(channels + ['general']) <= set(js(visible)), js(visible)
    assert js("document.documentElement.dataset.theme==='light'")
    assert js("document.querySelector('#channel-sidebar-list').scrollHeight>document.querySelector('#channel-sidebar-list').clientHeight")

    def keyboard(selector, label):
        for _ in range(120):
            d.key('Tab')
            if js(f'document.activeElement.matches({json.dumps(selector)})'):
                break
        else:
            raise AssertionError('Tab did not reach ' + selector)
        title = js("document.activeElement.title")
        assert label in title, title
        assert js("document.activeElement.dataset.initial") == label[0].upper()
        assert '#' in js("getComputedStyle(document.activeElement,'::before').content")
        assert js("""(() => {const b=document.activeElement,r=b.getBoundingClientRect();
            return b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));})()"""), label
        d.key('Enter')

    for name in ('shop', 'sales', 'room29', 'general'):
        keyboard(f'.channel-sidebar-row[data-channel="{name}"]', name)
        wait(f"activeChannel==='{name}'", name)
    print('PASS quiet channels and duplicate initials via Tab and Enter')
    wait("document.querySelectorAll('#side-workspace .side-name').length===2", 'workspace list restored')
    for name in ('sensor', 'station'):
        selector = f'#side-workspace [data-row="{name}"] .side-name'
        d.click(selector)
        wait(f"""!!document.querySelector('.workspace-window [data-path="{name}.md"]')""", name)
        assert js("document.body.classList.contains('side-folded')")
    open_file(room, 'station.md')
    d.click(('.workspace-window button', 'Preview'))
    wait("!!document.querySelector('.workspace-preview h2')", 'readme')
    if sys.argv[1:2] == ['--shot']:
        Path(sys.argv[2]).write_bytes(base64.b64decode(room.call('Page.captureScreenshot', format='png')['data']))
    room.call('Emulation.setDeviceMetricsOverride', width=1100, height=560, deviceScaleFactor=1, mobile=False)
    wait("document.body.offsetHeight<=560", "short layout settled")
    for selector in ('#side-job .side-rows', '#side-workspace .side-rows', '#channel-sidebar-list'):
        height = js(f"document.querySelector('{selector}').clientHeight")
        assert height >= 34, (selector, height)
    d.click('.channel-sidebar-row[data-channel=room28]')
    wait("activeChannel==='room28'", 'last quiet channel in a short window')
    d.click('#side-rail-toggle')
    wait("!document.body.classList.contains('side-folded')", 'expanded')
    assert js("activeChannel==='room28' && document.querySelector('.channel-sidebar-row.active').dataset.channel==='room28'")
    assert not js('__errors.length'), js('__errors')
    print('PASS both workspaces, short window and expansion')
