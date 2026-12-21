"""Shared discussion tags in the composer with a simulated file owner."""
from live_harness import LiveRoom
from panel_tools import Desk

MOCK = """(() => {
    Shared.host = () => true;
    Shared.me = () => 'maya';
    Tags.known(activeChannel, [{id:'w1', name:'shop', linked:true}]);
    const real = window.fetch, path = 'src/cart.py';
    window.fetch = async (url, options) => {
        const u = new URL(url, location.origin);
        if (u.pathname === '/api/tags') {
            const file = {type:'file', name:path, id:'w1:'+path, used:path.length};
            return Response.json(u.searchParams.get('q') === path
                ? {tags:[file]} : {tags:[]});
        }
        if (u.pathname !== '/api/workspace-use/live/files') return real(url, options);
        window.requested = JSON.parse(options.body);
        if (window.mode === 'deny') return Response.json({}, {status:403});
        if (window.mode === 'slow') await new Promise(resolve => window.releaseFile = resolve);
        return Response.json({files:[{path, mark:'1234567890abcdef12345678'}]});
    };
})()"""


def main():
    with LiveRoom() as room:
        desk = Desk(room)
        desk.open()
        desk.js(MOCK)
        path = '#shop/src/cart.py'
        token = path + '#discussion'
        value = "document.querySelector('#input').value"
        refs = f"Tags.refs({value})"

        def linked():
            desk.wait(value + ".trim() === '#shop-discussion'", "path replaced", 15)
            ref, = desk.js(refs)
            assert ref['file'] == '1234567890abcdef12345678' and ref['owner'] == 'maya', ref
            assert desk.js("requested.path === 'src/cart.py' && requested.workspace === 'w1' && requested.owner === 'me'")

        desk.fill('#input', token)
        linked()
        desk.js("window.mode = 'deny'")
        desk.fill('#input', token)
        desk.told('Could not link')
        assert desk.js(value) == token and not desk.js(refs)

        desk.fill('#input', 'draft')
        desk.js("window.mode = 'slow'")
        desk.fill('#input', token)
        desk.wait("!!window.releaseFile", "lookup pending")
        desk.js("sendMessage()")
        assert desk.js(value) == token and not desk.js(refs)
        desk.fill('#input', 'edited')
        desk.js("releaseFile(); setTimeout(() => window.settled = true, 50)")
        desk.wait("window.settled", "delayed response processed")
        desk.js("window.mode = 'allow'")
        assert desk.js(value) == 'edited' and not desk.js(refs)

        desk.js("Tags.clear()")
        desk.fill('#input', path)
        desk.click(('#tag-menu .tag-kind', 'Discussion'))
        linked()
        print('Shared discussion picker passed')


if __name__ == '__main__':
    main()
