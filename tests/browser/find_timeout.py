"""A connection that never answers must release search and pagination, including after a retry."""
from live_harness import LiveRoom


with LiveRoom() as room:
    room.open_page()
    room.wait("!!window.FindBar", "search loaded")
    room.js("""(() => {
        const mount = (name, next) => {
            const box = document.createElement('section');
            document.body.append(box);
            box.id = name;
            return FindBar.mount(box, {collection: name, filters: false,
                fetch: async (_, {body, signal}) => {
                    if (window.recovered || (next && !JSON.parse(body).cursor))
                        return Response.json({items: [{id: 1, text: 'kept'}], next_cursor: window.recovered ? null : 'more'});
                    return new Promise((resolve, reject) =>
                        signal.addEventListener('abort', () => reject(signal.reason), {once: true}));
                }});
        };
        window.first = mount('first-query', false);
        window.pages = mount('next-query', true);
    })()""")
    room.wait("first.root.hasAttribute('aria-busy') && pages.items.length === 1", "both searches started")
    room.wait("!first.root.hasAttribute('aria-busy') && first.root.querySelector('.fb-error button') !== null",
              "first search offers retry", 380)
    room.wait("pages.root.textContent.includes('Could not load more')", "next page ends with previous result retained")
    assert room.js("pages.items.length === 1")
    room.js("window.recovered = true; first.root.querySelector('.fb-error button').click(); pages.refresh()")
    room.wait("first.items.length === 1 && !pages.root.hasAttribute('aria-busy')", "both recover")
    print("ok: first request, next page, retained rows and retry")
