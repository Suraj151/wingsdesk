"""Synthetic local history for scale tests. No live identities or network requests."""
import json
import sys
from live_harness import LiveRoom, ROOT

sys.path.insert(0, str(ROOT))
from wingsdesk import former_name
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.store import MessageStore


class TeamRoom(LiveRoom):
    def _start_server(self):
        data = self.tmp / 'data'
        if not (data / 'settings.json').exists():
            seed(data)
        return super()._start_server()


def seed(data):
    if any(data.iterdir()):
        raise ValueError('Use a fresh temporary room')
    channels = ['general'] + [f'group-{n}' for n in range(100)]
    members = [f'person-{n}' for n in range(128)]
    (data / 'settings.json').write_text(json.dumps(dict(channels=channels, history_limit='all')))
    log = MessageStore(str(former_name.chat_file(data)))
    for n in range(15000):
        channel = 'general' if n < 12000 else channels[1 + n % 100]
        log.add(members[n % len(members)], f'checkpoint {n:05}', channel=channel,
                timestamp=1700000000 + n // 100, _bulk=True)
    log.flush_bulk()
    from wingsdesk.sharing.host import ChannelJoin, Host, InviteOptions
    host = Host(data, log, dict(channels=channels, username='maya'), set)
    try:
        for n, name in enumerate(members):
            if n % 32 == 0:
                secret = host.invite('group-0', InviteOptions(uses=32), lan=True)['invite']
            host.join(ChannelJoin(invite=secret, name=name), lan=True)
        assert len(host.info('group-0')['members']) == 129
    finally:
        host.db.close()
    jobs = JobStore(str(data / 'jobs.json'))
    for n in range(300):
        jobs.create(f'Build {n:03}', 'task', channels[n % len(channels)], members[n % len(members)])


if __name__ == '__main__':
    with TeamRoom() as page:
        page.call('Page.addScriptToEvaluateOnNewDocument', source="localStorage.setItem('help_seen','1')")
        page.open_page()
        page.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history loaded", 600)
        # The newest are here; the oldest page is fetched when a search result leads there.
        assert page.js('!hasMessage(0) && hasMessage(11999) && hasMessage(14999)')
        page.js("""document.querySelector('#local-search-toggle').click();
            const f = document.querySelector('#local-search form');
            f.elements.q.value = 'checkpoint 000'; f.requestSubmit()""")
        for label, target in [('Next', '00049'), ('Previous', '00099'), ('Next', '00049')]:
            page.wait("!!document.querySelector('#local-search p button:not(:disabled)')", 'navigation')
            page.js(f"""[...document.querySelectorAll('#local-search p button')]
                .find(b=>b.textContent==='{label}').click()""")
            page.wait(f"document.querySelector('#local-search section button')?.textContent.includes('{target}')", target)
            assert page.js("document.querySelectorAll('#local-search section button').length") == 50
        page.js("document.querySelector('#local-search section button:last-child').click()")
        page.wait("!!document.querySelector('.message.highlight[data-id=\"0\"]')", 'first message highlighted', 600)
        print('History, repeated search paging and jump to oldest message passed')
