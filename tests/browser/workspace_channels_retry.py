"""Workspace picker request races against simulated transport in a real page."""
from workspace_channels import EDIT, FIELD, SAVE, MOCK, Desk, LiveRoom, check


def main():
    with LiveRoom() as room:
        d = Desk(room)
        d.open()
        for name in ('launch','study','sample'):
            d.js(f"ws.send(JSON.stringify({{type:'channel_create',name:'{name}'}}))")
            d.wait(f"channelList.includes('{name}')", name)
        d.js(MOCK)
        d.js("""
          const transport = window.fetch;
          window.fetch = async (url, options) => {
            if (options?.method !== 'PUT' || !url.includes('/own/shop/channels')) return transport(url, options);
            if (fixture.offline) throw new TypeError('Failed to fetch');
            try { return await transport(url, options); }
            finally { fixture.completed = true; }
          };
          switchChannel('general'); PageStart['changes-panel'].show()
        """)
        d.click(EDIT)
        d.click(FIELD)
        d.type('study')
        d.key('Enter')
        d.js('fixture.offline=true')
        d.click(SAVE)
        d.wait("!!document.querySelector('.workspace-picker .review-warn-text')?.textContent", 'network warning')
        check('failed save keeps choices', d.js("document.querySelector('.workspace-picker .channel-picker').selection().channels.includes('study')"))
        d.js('fixture.offline=false')
        d.click(SAVE)
        d.wait("fixture.channels.includes('study') && !document.querySelector('.workspace-picker')", 'retry')
        d.wait("!!document.querySelector('.workspace-title button[title=\"Open in #study\"]')", 'redrawn owner channels')

        d.click(EDIT)
        d.click(FIELD)
        d.type('sample')
        d.key('Enter')
        d.js("""fixture.completed=false; fixture.pause=true;
            const submit = document.querySelector('.workspace-picker .review-main');
            submit.click(); submit.click()""")
        d.wait('!!fixture.resume', 'waiting for save')
        check('one write per submission', d.js('fixture.writes.length===2'), d.js('fixture.writes'))
        d.js("switchChannel('launch'); PageStart['changes-panel'].show()")
        d.wait("activeChannel==='launch' && !document.querySelector('.workspace-picker')", 'switched')
        d.click(EDIT)
        d.click(FIELD)
        d.type('stu')
        d.js("fixture.pause=false; fixture.resume()")
        d.wait('fixture.completed', 'original request settled')
        d.js('new Promise(resolve=>setTimeout(resolve, 300))')
        check('late reply preserves new channel draft', d.js(f"activeChannel==='launch' && document.querySelector('{FIELD}')?.value==='stu'"))
        d.click(EDIT)
        d.js('Workspaces.show()')
        d.click(EDIT)
        d.js("document.querySelector('.workspace-picker .review-main').click()")
        check('saving unchanged selection skips write', d.js('fixture.writes.length===2'))
        check('no browser errors', not d.js('__errors'), d.js('__errors'))


if __name__ == '__main__':
    main()
