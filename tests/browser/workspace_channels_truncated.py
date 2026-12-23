"""A real owner group larger than the card API limit retains every unseen channel after edits."""

from workspace_channels_live import Desk, EDIT, FIELD, LiveRoom, SAVE, check, workspaces


def main():
    with LiveRoom() as room:
        d = Desk(room)
        d.open()
        names = [f'group{i:03d}' for i in range(210)]
        for name in names:
            d.js(f"ws.send(JSON.stringify({{type:'channel_create',name:'{name}'}}))")
            d.wait(f"channelList.includes('{name}')", name)
        folder = room.tmp / 'shop'
        folder.mkdir()
        pick = workspaces.pick(room.tmp / 'data', folder)['pick']
        d.api('workspaces?channel=general', 'POST', {'name':'shop', 'folder':pick})

        def summary():
            return d.api('workspaces?channel=general')['workspaces'][0]

        path = f"workspaces/own/{summary()['own_id']}"
        initial = ['general', *names[:-1]]
        added = d.api(path + '/channels', 'PUT', {'channels':initial, 'previous':['general']})
        check('all private channels attached', not added.get('problems', True), added)
        row = summary()
        check('summary truncated', row['channels_more'] and row['channel_count'] == len(initial)
              and len(row['channels']) == workspaces.SHOWN)
        hidden = set(initial) - {r['channel'] for r in row['channels']}
        d.js("switchChannel('general'); PageStart['changes-panel'].show()")
        more = '.workspace-extra-channels summary'
        d.wait(f"!!document.querySelector('{more}')", 'more channels')
        check('only one workspace card', d.js("document.querySelectorAll('#workspace-list .workspace').length===1"))
        expected = f'+{len(initial)-4} channels'
        check('badge includes omitted channels', d.text(more)==expected, d.text(more))
        d.click(more)
        d.js("Workspaces.refresh()")
        d.wait(f"document.querySelectorAll('.workspace-title .workspace-channel').length==={len(initial)}", 'all badges')
        check('expanded list exact', set(d.texts('.workspace-title .workspace-channel')) == {'#'+c for c in initial})
        d.click(more)
        d.click(EDIT)
        chosen = "document.querySelector('.workspace-picker .channel-picker')?.selection().channels"
        d.wait(f"({chosen})?.length==={len(initial)}", 'all selected')
        check('picker includes all', set(d.js(chosen))==set(initial))
        check('selected channel labels and removal buttons fit the real card', d.js("""(() => {
            const row = document.querySelector('.workspace-picker .channel-picker-virtual .channel-tag');
            const label = row.querySelector('span'), button = row.querySelector('button');
            return row.offsetWidth >= 150 && label.clientWidth >= label.scrollWidth &&
                button.getBoundingClientRect().right <= row.getBoundingClientRect().right;
        })()"""))
        remove = names[0]
        d.click(f'.workspace-picker [aria-label="Remove from #{remove}"]')
        d.click(FIELD)
        d.type(names[-1])
        d.key('Enter')
        d.click(SAVE)
        d.click(('.workspace-picker button','Confirm removal'))
        d.wait("!document.querySelector('.workspace-picker')", 'saved')
        full = d.api(path)['workspace']['channels']
        active = {c['channel'] for c in full if not c['off']}
        check('all hidden links preserved', hidden <= active, hidden - active)
        check('only requested changes saved', active == (set(initial)-{remove}) | {names[-1]}, full)
        d.js('Workspaces.show()')
        d.click(EDIT)
        d.wait(f"({chosen})?.length==={len(active)}", 'full selection after save')
        check('off channel excluded on reopen', set(d.js(chosen))==active)
        check('no browser errors', not d.js('__errors'), d.js('__errors'))


if __name__ == '__main__':
    main()
