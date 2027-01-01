"""Two separate local profiles, using only disposable test data. Run on an isolated network."""
from live_harness import LiveRoom
from panel_tools import Desk
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

# Restrict the two disposable servers to loopback, including mDNS advertisements.
class LocalRoom(LiveRoom):
    def _start_server(self):
        with tempfile.TemporaryDirectory(dir=self.tmp) as directory:
            # Keep the module available through interpreter startup.
            Path(directory, 'sitecustomize.py').write_text("""import os, sys
sys.path.insert(0, os.getcwd())
from tests.loopback import sitecustomize  # no door to the network
from wingsdesk.sharing import network
network.private = lambda ip: ip == '127.0.0.1'
network.interfaces = lambda: ['127.0.0.1']
network.hostname = lambda: ''
os.environ["WINGSDESK_NEARBY"] = "on"
""")
            with patch.dict(os.environ, PYTHONPATH=directory):
                return super()._start_server()


with LocalRoom() as a, LocalRoom() as b:
    host, guest = Desk(a), Desk(b)
    def report(d):
        print(d.js("[document.querySelector('dialog[open]')?.innerText, window.__errors, window.__net?.calls.filter(x=>x.includes('nearby')).slice(-6)]"))
    try:
        host.open()
        host.click('#settings-toggle')
        host.wait("document.querySelector('#nearby-visible')?.checked", "default visibility")
        host.click('#nearby-visible')
        host.wait("!document.querySelector('#nearby-visible').disabled", "saved opt-out")
        for d in (host, guest):
            d.open()
            d.click('#settings-toggle')
            d.fill('#setting-username','maya')
            d.key('Tab')
            d.wait("username === 'maya'", "saved")
        assert not host.js("document.querySelector('#nearby-visible').checked")
        assert guest.js("document.querySelector('#nearby-visible').checked")
        guest.wait("document.querySelector('.nearby-settings').innerText.includes('Visible as maya')", 'visible', 350)
        guest.key('Escape')
        host.key('Escape')
        host.click('#channel-sidebar-add')
        host.click('#channel-add-menu button:nth-child(3)')
        host.fill('#new-shared-dialog input','launch')
        host.click('#new-shared-dialog .primary')
        host.wait("document.querySelector('.nearby-results')?.innerText.includes('maya')", 'found', 250)
        host.click('.nearby-results button')
        host.wait("document.querySelector('.nearby-card')?.innerText.includes('Waiting')", 'sent with one click')
        guest.click('#nearby-inbox button')
        guest.wait("document.querySelector('#nearby-dialog')?.innerText.includes('Join as')", 'ready', 250)
        guest.wait("document.querySelector('#nearby-dialog input').value === 'maya2'", 'automatic suggestion')
        guest.click('#nearby-dialog .primary')
        guest.wait("Shared.is(activeChannel) && username==='maya' && Shared.me() !== username", 'joined with alias', 200)
        host.wait("document.querySelector('.nearby-results')?.innerText.includes('In this channel')", 'success', 200)
        host.wait("!document.querySelector('.nearby-card') && !document.querySelector('.nearby-results button')", 'nothing to invite any more')
        print('PASS two profiles, same name, one channel alias, no invite code')
        host.key('Escape')
        host.click('#channel-sidebar-add')
        host.click('#channel-add-menu button:nth-child(3)')
        host.fill('#new-shared-dialog input', 'second')
        host.click('#new-shared-dialog .primary')
        host.wait("document.querySelector('.nearby-results')?.innerText.includes('Invited before')", 'known, but not in this channel')
        host.click('.nearby-results button')
        guest.click('#nearby-inbox button')
        guest.wait("document.querySelector('#nearby-dialog .primary')?.checkVisibility({visibilityProperty: true})", 'Join is there')
        assert guest.sees('#nearby-dialog .primary')
        guest.click(('#nearby-dialog button', 'Decline'))
        host.wait("document.querySelector('.nearby-card')?.innerText.includes('Declined')", 'declined')
        assert guest.js("Shared.keys().length === 1")
        print('PASS a second invitation, and decline keeps the channel private')
    except Exception:
        for d in (host,guest):
            report(d)
            print(d.room.server_err.read_text()[-450:])
        raise
