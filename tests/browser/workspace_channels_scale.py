"""Scale the owner card and picker with a simulated grouped workspace and 4096-channel API limit."""
from workspace_channels import Desk, LiveRoom, MOCK, check

SCALE = r"""
(() => {
    const real = window.fetch;
    const roster = ['general', ...Array.from({length:4096}, (_,i) => 'group'+(10000+i))];
    window.channelNames = () => roster;
    window.fetch = async (url, opts) => {
        const path = new URL(url, location.href).pathname;
        if (path === '/api/workspaces/elsewhere') return Response.json({workspaces:[]});
        if (path === '/api/workspaces/own/shop/channels' && JSON.parse(opts.body).channels.length > 4096) {
            fixture.rejected = true;
            return Response.json({error:'Maximum 4096 channels'}, {status:422});
        }
        return real(url, opts);
    };
})();
"""

RUN = r"""
async n => {
    const q = s => document.querySelector(s);
    const frame = () => new Promise(r=>requestAnimationFrame(r));
    const times = {};
    let start = performance.now();
    const elapsed = key => {
        document.body.getBoundingClientRect();
        const now = performance.now();
        times[key] = Math.round(now-start);
        start = now;
    };
    async function scroll(selector) {
        // The picker opens after its channels have come ("Loading channels…"): under load that takes more than a frame.
        let e = q(selector);
        for (const until = performance.now() + 10000; !e && performance.now() < until; e = q(selector)) await new Promise(r => setTimeout(r, 20));
        if (!e) throw Error('Missing ' + selector);
        e.scrollTop = e.scrollHeight;
        const list = e.querySelector('.channel-picker-virtual');
        if (list) { await frame(); await frame(); }
        if (list && list.childElementCount > 17) throw Error('Unbounded selected rows');
        const last = list ? list.querySelector('[data-index="' + (n-1) + '"]') : e.lastElementChild;
        if (list && (last.offsetWidth < 150 || last.querySelector('span').clientWidth < 60))
            throw Error('Collapsed virtual row: '+last.offsetWidth);
        if (!e.scrollTop || !last.innerText.includes(channelNames()[n-1])
              || last.getBoundingClientRect().bottom > e.getBoundingClientRect().bottom + 1)
            throw Error('Cannot reach final item in '+selector);
    }
    fixture.channels = channelNames().slice(0,n);
    await Workspaces.show();
    const details = q('.workspace-extra-channels');
    if (details.innerText.trim() !== '+'+(n-4)+' channels') throw Error(details.innerText);
    elapsed('card');
    details.open = true;
    for (const until = performance.now() + 10000; details.childElementCount===1 && performance.now() < until;) await frame();
    await scroll('.workspace-extra-channels .workspace-row');
    details.open = false;
    elapsed('expandAndScroll');
    q('.workspace-edit-channels').click();
    await scroll('.workspace-picker .channel-picker-chosen');
    elapsed('openAndScroll');
    const canvas = q('.workspace-picker .channel-picker-virtual');
    const key = k => document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:k,bubbles:true}));
    canvas.lastElementChild.querySelector('button').focus();
    for (const [k, i] of [['Home',0],['ArrowDown',1],['End',n-1],['ArrowUp',n-2]]) {
        key(k);
        if (document.activeElement.parentElement.dataset.index !== String(i)) throw Error(k);
    }
    elapsed('keyboard');
    const input = q('.workspace-picker [role=combobox]');
    input.value = channelNames()[n];
    input.dispatchEvent(new Event('input',{bubbles:true}));
    const match = q('.workspace-picker [role=option]');
    if (match?.dataset.channel !== channelNames()[n]) throw Error('Missing exact search match');
    elapsed('search');
    match.click();
    elapsed('add');
    q('.workspace-picker .review-main').click();
    if (n===4096) {
        for (let i=0; i<30 && !fixture.rejected; i++) await frame();
        await frame();
        if (!fixture.rejected || !q('.workspace-picker').innerText.includes('Maximum 4096 channels')
            || fixture.channels.length !== n || q('.workspace-picker .channel-picker').selection().channels.length !== n+1)
            throw Error('422 failed to preserve draft');
    } else {
        for (let i=0; i<30 && details.isConnected; i++) await frame();
        const body = fixture.writes.at(-1);
        if (details.isConnected || body.previous.join() !== channelNames().slice(0,n).join()
            || fixture.channels.join() !== channelNames().slice(0,n+1).join()) throw Error('Save mismatch');
    }
    elapsed('submit');
    return times;
}
"""


def main():
    with LiveRoom() as room:
        d = Desk(room)
        d.open()
        d.js(MOCK)
        d.js(SCALE)
        d.js("switchChannel('general'); PageStart['changes-panel'].show()")
        d.wait("!!document.querySelector('.workspace-edit-channels')", 'own card')
        for n in (210, 2000, 4095, 4096):
            print(n, 'to', n+1, 'milliseconds', d.js(f"({RUN})({n})"))
        d.js("""(() => {
            const names = channelNames().slice(0,202);
            const field = ChannelPicker.make({virtual:true, names:channelNames, channels:names, label:''});
            document.body.append(field);
            const remove = () => field.querySelector('[data-index="1"] button').click();
            remove();
            remove();
            if (field.querySelector('.channel-picker-virtual') ||
                field.querySelectorAll('.channel-tag').length !== 200 ||
                field.selection().channels.join() !== [names[0], ...names.slice(3)].join())
                throw Error('Lost selection when shrinking to 200');
            field.remove();
        })()""")
        check('no browser errors', not d.js('__errors'), d.js('__errors'))


if __name__ == '__main__':
    main()
