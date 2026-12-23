// The shared search bar (find-bar.js) on lists that already have their own rows: Rules, Sessions, All workspaces.
// The list stays as it is. The bar adds the search box with Aa / ab / .* and the result count; its results show only
// while words are typed, and a result opens the same thing a row of the list opens. Without the search engine
// (no /api/find, or it answers 404), or for a list too small to need it, nothing changes: the list keeps its own search.
(() => {
    'use strict';
    const engines = new Map();  // collection -> Promise<{regex}|null>, once per page; a failed look is asked again
    const token = () => window.__SESSION_TOKEN__ || window.SESSION_TOKEN || '';

    function probe(collection) {
        if (!engines.has(collection)) engines.set(collection, (async () => {
            if (!window.FindBar) return null;
            try {
                const response = await fetch('/api/find/' + encodeURIComponent(collection), {method: 'POST', cache: 'no-store',
                    headers: {'Content-Type': 'application/json', 'X-Session-Token': token()}, signal: AbortSignal.timeout(10000), body: JSON.stringify({probe: true})});
                const data = await response.json().catch(() => null);
                return response.ok && data?.available ? {regex: data.regex !== false} : null;
            } catch {
                engines.delete(collection);
                return null;
            }
        })());
        return engines.get(collection);
    }

    /**
     * attach(slot, options) puts the bar into `slot` (an element before the list) when the engine is there.
     * options: collection, key, label, placeholder, noun, context() -> {channel}, onOpen(hit), render(hit, row, tools),
     * hide: elements that give way to the bar (the list's own search box), small(): true while the list is too small.
     * Returns a handle with refresh(), reset() and destroy(); calling attach again on the same slot only refreshes the context.
     */
    function attach(slot, options) {
        if (!slot) return null;
        if (slot.__findList) {
            const handle = slot.__findList;
            handle.options = options;
            handle.check();
            return handle;
        }
        const handle = {options, finder: null, context: '', check, refresh: () => handle.finder?.refresh(), destroy, reset};
        slot.__findList = handle;
        slot.classList.add('find-list');
        slot.hidden = true;

        function shown(on) {
            slot.hidden = !on;
            for (const node of handle.options.hide || []) if (node) node.hidden = on;
        }
        function typing() {
            const input = slot.querySelector('.fb-text');
            slot.classList.toggle('fl-typing', !!input?.value.trim());
        }
        function destroy() {
            handle.finder?.destroy();
            handle.finder = null;
            shown(false);
            delete slot.__findList;
        }
        /** Back to an empty search, as the list's own "show all" does. */
        function reset() {
            handle.finder?.destroy();
            handle.finder = null;
            window.FindBar?.forget(handle.options.key || 'list-' + handle.options.collection);
            slot.classList.remove('fl-typing');
            return check();
        }
        async function check() {
            const o = handle.options;
            if (o.small?.() && !handle.finder?.state.text) { if (handle.finder) { handle.finder.destroy(); handle.finder = null; } return shown(false); }
            const engine = await probe(o.collection);
            if (slot.__findList !== handle) return;
            if (!engine) { if (handle.finder) { handle.finder.destroy(); handle.finder = null; } return shown(false); }
            const context = JSON.stringify(o.context?.() || {});
            if (handle.finder && context === handle.context) return;
            const typed = handle.finder?.state.text;
            handle.finder?.destroy();
            handle.context = context;
            shown(true);
            handle.finder = FindBar.mount(slot, {
                collection: o.collection, key: o.key || 'list-' + o.collection, label: o.label, placeholder: o.placeholder,
                listLabel: o.listLabel || o.label, noun: o.noun || ['result', 'results'], filters: false, sorts: [],
                regexAvailable: engine.regex, escapeClears: true, limit: 50, render: o.render,
                ...(typed != null ? {text: typed} : {}),
                // The list's own place (the open channel, its channel filter) goes with every question.
                fetch: (url, init) => {
                    const body = JSON.parse(init.body);
                    if (!('probe' in body)) body.context = JSON.parse(handle.context);
                    return fetch(url, {...init, body: JSON.stringify(body)});
                },
                onOpen: hit => o.onOpen?.(hit),
                onResults: () => typing(),
                // The engine went away: the list's own search is used again.
                onUnavailable: () => { engines.set(o.collection, Promise.resolve(null)); queueMicrotask(destroy); },
            });
            slot.querySelector('.fb-text')?.addEventListener('input', typing);
            typing();
        }
        check();
        return handle;
    }

    window.FindLists = {attach, probe, forget: collection => engines.delete(collection)};
})();
