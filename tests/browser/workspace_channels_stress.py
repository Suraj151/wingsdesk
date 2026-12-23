"""Generated channel combinations and picker lifetime, with simulated workspace and channel lists."""
from workspace_channels import Desk, LiveRoom, MOCK, check

CYCLE = r"""
(rounds, offset = 0) => {
    const toggle = document.querySelector('.workspace-edit-channels');
    const count = () => document.querySelectorAll('#workspace-list *').length;
    const start = count();
    for (let j = offset; j < offset + rounds; j++) {
        toggle.click();
        const field = document.querySelector('.workspace-picker .channel-picker');
        const input = field.querySelector('[role=combobox]');
        const options = () => [...field.querySelectorAll('[role=option]')];
        input.click();
        if (options().length !== 200) throw Error('Unexpected unfiltered list size ' + options().length);
        const expected = ['general','launch'];
        for (let k = 0; k <= j % 5; k++) {
            const name = channelNames()[2 + (497 + 41*j + 73*k) % 498];
            input.value = name;
            input.dispatchEvent(new Event('input', {bubbles:true}));
            const matches = options();
            if (matches.length !== 1 || matches[0].dataset.channel !== name) throw Error(name);
            matches[0].click();
            expected.push(name);
        }
        if (j % 2) {
            field.querySelector('[aria-label="Remove from #launch"]').click();
            expected.splice(1,1);
        }
        if (field.selection().channels.join() !== expected.join()) throw Error(expected.join());
        toggle.click();
        if (document.querySelector('.workspace-picker') || count() !== start) throw Error('Picker DOM grew');
    }
    return start;
}
"""


def main():
    with LiveRoom() as room:
        d = Desk(room)
        d.open()
        d.js(MOCK)
        d.js("""const roster = ['general','launch', ...Array.from({length:498}, (_,i) => 'group'+(1000+i))];
            window.channelNames = () => roster;
            switchChannel('general'); PageStart['changes-panel'].show()""")
        d.wait("!!document.querySelector('.workspace-edit-channels')", 'owner card')
        d.js(f"({CYCLE})(5)")

        def counters():
            d.js("new Promise(resolve => setTimeout(resolve, 500))")
            room.call('HeapProfiler.collectGarbage')
            return room.call('Memory.getDOMCounters')

        before = counters()
        for block in range(5):
            size = d.js(f"({CYCLE})(20, {20*block})")
        after = counters()
        print('DOM before/after GC', before, after)
        check('500 channels, 100 open/close cycles, stable attached card DOM', size > 0, size)
        check('cancelled combinations send no requests', d.js('fixture.writes.length===0'))
        check('no browser errors', not d.js('__errors'), d.js('__errors'))


if __name__ == '__main__':
    main()
