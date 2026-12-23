// One search, filter and sort part for every long list (chat, jobs, rules, sessions, members, files ...).
// It speaks POST /api/find/{collection}: the server searches, filters, sorts, counts and pages; this part only asks and shows.
// The search box with its three switches (Aa, ab, .*) is the same everywhere; filters and sort are compact and can be left out
// where a list already has its own. Mount it with FindBar.mount(container, options); see docs/features/search.md.
(() => {
    'use strict';
    const states = new Map();   // per list, while the page is open: leaving and coming back keeps it
    const off = new Map();      // collections whose server answered that regular expressions are unavailable
    const CAP = 8;              // chips shown per filter before "more…"
    const number = n => Number(n || 0).toLocaleString();
    const make = (tag, cls, text) => {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text != null) node.textContent = text;
        return node;
    };
    const key = value => JSON.stringify(value);
    const token = () => window.__SESSION_TOKEN__ || window.SESSION_TOKEN || '';
    const regexMissing = text => /regular expression|regex/i.test(text) && /unavailable|not available|not supported|disabled/i.test(text);
    const yesNo = value => value === true || value === 'true' ? 'Yes' : value === false || value === 'false' ? 'No' : String(value);
    const REGEX_OFF = 'Regular expressions are not available on this room, so the words are matched as typed.';

    // Marks the highlighted parts of a text (UTF-16 offsets), built from text nodes only: user text never becomes HTML.
    function paint(node, text, ranges) {
        node.replaceChildren();
        text = String(text ?? '');
        const spans = (Array.isArray(ranges) ? ranges : [])
            .map(r => [Math.max(0, Math.min(text.length, r[0] | 0)), Math.max(0, Math.min(text.length, r[1] | 0))])
            .filter(r => r[1] > r[0]).sort((a, b) => a[0] - b[0]);
        let at = 0;
        for (const [start, end] of spans) {
            if (end <= at) continue;
            const from = Math.max(start, at);
            if (from > at) node.append(text.slice(at, from));
            node.append(make('mark', null, text.slice(from, end)));
            at = end;
        }
        if (at < text.length) node.append(text.slice(at));
    }

    // Drops Markdown marks (**bold**, __bold__, ~~gone~~, *em*, `code`, # heading, > quote, [text](url)) from an excerpt
    // and moves the highlight ranges (UTF-16 offsets) along, so the marks stay on the same words.
    function plain(text, ranges) {
        text = String(text ?? '');
        const hide = new Uint8Array(text.length + 1);
        const cut = (from, to) => hide.fill(1, from, to);
        let m;
        const links = /(!?)\[([^\]\n]*)\]\([^)\s]*\)/g;
        while ((m = links.exec(text))) {
            const open = m.index + m[1].length;
            cut(m.index, open + 1);
            cut(open + 1 + m[2].length, m.index + m[0].length);
        }
        for (const re of [/(\*\*|__|~~)(?=\S)([^\n]*?\S)\1/g, /(`)([^`\n]+)`/g, /(?<![\w*])(\*)(?=[^\s*])([^*\n]*?[^\s*])\*(?![\w*])/g]) {
            while ((m = re.exec(text))) {
                const n = m[1].length;
                cut(m.index, m.index + n);
                cut(m.index + m[0].length - n, m.index + m[0].length);
            }
        }
        for (const re of [/(?<=^…?) {0,3}#{1,6}[ \t]+/gm, /(?<=^…?) {0,3}>[ \t]?/gm]) {
            while ((m = re.exec(text))) {
                if (!m[0].length) { re.lastIndex++; continue; }
                cut(m.index, m.index + m[0].length);
            }
        }
        const at = new Uint32Array(text.length + 1);
        let out = '';
        for (let i = 0; i < text.length; i++) {
            at[i] = out.length;
            if (!hide[i]) out += text[i];
        }
        at[text.length] = out.length;
        const clamp = v => at[Math.max(0, Math.min(text.length, v | 0))];
        const spans = (Array.isArray(ranges) ? ranges : []).map(r => [clamp(r[0]), clamp(r[1])]).filter(r => r[1] > r[0]);
        return {text: out, ranges: spans};
    }

    function defaultRender(item, row) {
        const title = item.title || item.name || (item.channel ? '#' + item.channel : '');
        const when = item.timestamp ? new Date(item.timestamp * 1000).toLocaleString() : '';
        row.append(make('strong', 'fb-title', title), make('small', 'fb-meta', [item.sender || item.author, when].filter(Boolean).join(' · ')));
        const excerpt = make('span', 'fb-excerpt');
        const shown = plain(item.excerpt ?? item.text ?? '', item.highlights);
        paint(excerpt, shown.text, shown.ranges);
        row.append(excerpt);
    }

    function mount(container, options) {
        const o = Object.assign({
            limit: 50, debounce: 200, fields: [], sorts: [{field: 'timestamp', label: 'Date'}],
            sort: {field: 'timestamp', dir: 'desc'}, placeholder: 'Search', label: 'Search', render: defaultRender,
            noun: ['result', 'results'], filters: true, escapeClears: true,
        }, options);
        const stateKey = o.key || o.collection;
        // Which row is active is kept by the item's id, not by its node: new results redraw the rows (VS Code quick open).
        const idOf = o.idOf || (item => item == null ? undefined : item.key ?? item.id ?? item.path ?? item.name);
        if (o.regexAvailable === false) for (const c of [o.collection, ...(o.scopes || []).map(x => x.value)]) off.set(c, true);
        let s = states.get(stateKey);
        if (!s) {
            s = {text: '', case: false, word: false, regex: false, filters: {}, sort: {...o.sort}, collection: o.collection,
                more: {}, open: o.filtersOpen ?? false, scrollTop: 0};
            states.set(stateKey, s);
        }
        if (o.text != null) s.text = String(o.text);
        const fieldOf = name => o.fields.find(f => f.name === name) || {name, label: name[0].toUpperCase() + name.slice(1), kind: 'facet'};

        // --- the search box: the three switches sit inside it at its right end, as in VS Code ---
        const root = make('div', 'find-bar');
        root.setAttribute('role', 'search');
        const top = make('div', 'fb-top');
        const box = make('div', 'fb-box');
        const input = make('input', 'fb-text');
        Object.assign(input, {type: 'text', placeholder: o.placeholder, maxLength: 500, autocomplete: 'off', spellcheck: false, value: s.text});
        input.setAttribute('aria-label', o.label);
        const switches = {};
        const toggles = make('div', 'fb-switches');
        for (const [name, text, label, letter] of [['case', 'Aa', 'Match case', 'C'], ['word', 'ab', 'Match whole word', 'W'], ['regex', '.*', 'Use regular expression', 'R']]) {
            const b = make('button', 'fb-switch fb-' + name, text);
            b.type = 'button';
            b.dataset.switch = name;
            b.setAttribute('aria-label', label);
            b.setAttribute('aria-keyshortcuts', 'Alt+' + letter);
            b.title = label + ' (Alt+' + letter + ')';
            b.onclick = () => flip(name);
            switches[name] = b;
            toggles.append(b);
        }
        box.append(input, toggles);
        box.onmousedown = e => { if (e.target === box) { e.preventDefault(); input.focus(); } };
        const problem = make('p', 'fb-problem');
        problem.id = 'fb-problem-' + Math.random().toString(36).slice(2);
        problem.setAttribute('role', 'alert');
        problem.hidden = true;
        const note = make('p', 'fb-note');
        note.hidden = true;
        top.append(box, problem, note);

        // --- one compact line: how many, sort, filters, clear ---
        const bar = make('div', 'fb-bar');
        const count = make('p', 'fb-count');
        count.setAttribute('role', 'status');
        count.setAttribute('aria-live', 'polite');
        const tools = make('div', 'fb-tools');
        let scopeSelect = null;
        if (o.scopes?.length) {
            scopeSelect = make('select', 'fb-scope');
            scopeSelect.setAttribute('aria-label', 'Look in');
            for (const scope of o.scopes) {
                const el = make('option', null, scope.label);
                el.value = scope.value;
                scopeSelect.append(el);
            }
            tools.append(scopeSelect);
        }
        const sortSelect = make('select', 'fb-sort');
        sortSelect.setAttribute('aria-label', 'Sort by');
        for (const option of o.sorts) {
            const el = make('option', null, option.label);
            el.value = option.field;
            sortSelect.append(el);
        }
        const dirButton = make('button', 'fb-dir');
        dirButton.type = 'button';
        if (o.sorts.length) tools.append(sortSelect, dirButton);
        const filterButton = make('button', 'fb-filter-toggle', 'Filters');
        filterButton.type = 'button';
        const clear = make('button', 'fb-clear', 'Clear all');
        clear.type = 'button';
        clear.setAttribute('aria-label', 'Clear all filters');
        if (o.filters) tools.append(filterButton, clear);
        bar.append(count, tools);

        const facetsBox = make('div', 'fb-facets');
        facetsBox.id = 'fb-facets-' + Math.random().toString(36).slice(2);
        facetsBox.setAttribute('role', 'group');
        facetsBox.setAttribute('aria-label', 'Filters');
        filterButton.setAttribute('aria-controls', facetsBox.id);
        facetsBox.hidden = !(o.filters && s.open);
        filterButton.onclick = () => {
            s.open = facetsBox.hidden;
            facetsBox.hidden = !s.open;
            showSwitches();
        };

        const list = make('div', 'fb-list');
        list.setAttribute('role', 'listbox');
        list.setAttribute('aria-label', o.listLabel || 'Search results');
        list.tabIndex = -1;
        const sizer = make('div', 'fb-sizer');
        const sentinel = make('div', 'fb-sentinel');
        sentinel.setAttribute('aria-hidden', 'true');
        sizer.append(sentinel);
        list.append(sizer);
        const empty = make('div', 'fb-empty');
        empty.hidden = true;
        root.append(top, bar, facetsBox, list, empty);
        container.replaceChildren(root);

        // --- what is shown ---
        let items = [], next = null, total = null, facets = {}, facetMore = {};
        let wantRow = false;  // ↓ pressed in the box before the first results: the first row gets the keyboard when they come
        let seq = 0, active = null, timer = 0, loading = false, startedAt = 0, rowHeight = 76, current = -1, destroyed = false;
        const rows = new Map();

        function showSwitches() {
            for (const name in switches) switches[name].setAttribute('aria-pressed', String(!!s[name]));
            switches.regex.disabled = !!off.get(s.collection);
            sortSelect.value = s.sort.field;
            if (sortSelect.selectedIndex < 0) sortSelect.selectedIndex = 0;
            const up = s.sort.dir === 'asc';
            dirButton.textContent = up ? '↑' : '↓';
            dirButton.setAttribute('aria-label', up ? 'Ascending, change to descending' : 'Descending, change to ascending');
            dirButton.title = up ? 'Oldest or smallest first' : 'Newest or largest first';
            if (scopeSelect) scopeSelect.value = s.collection;
            const used = Object.keys(s.filters).length;
            filterButton.textContent = used ? `Filters (${used})` : 'Filters';
            filterButton.setAttribute('aria-expanded', String(!facetsBox.hidden));
            clear.hidden = !used;
        }

        function setProblem(text) {
            problem.hidden = !text;
            problem.textContent = text || '';
            box.classList.toggle('fb-invalid', !!text);
            if (text) {
                input.setAttribute('aria-invalid', 'true');
                input.setAttribute('aria-describedby', problem.id);
            } else {
                input.removeAttribute('aria-invalid');
                input.removeAttribute('aria-describedby');
            }
        }

        function body(cursor) {
            const out = {};
            for (const [field, value] of Object.entries(s.filters)) {
                if (Array.isArray(value)) { if (value.length) out[field] = value; continue; }
                const range = {};
                if (fieldOf(field).kind === 'date') {
                    if (value.from) range.from = Math.floor(new Date(value.from + 'T00:00:00').getTime() / 1000);
                    if (value.to) { const d = new Date(value.to + 'T00:00:00'); d.setDate(d.getDate() + 1); range.to = Math.floor(d.getTime() / 1000); }
                } else {
                    if (value.from !== '' && value.from != null) range.from = Math.round(Number(value.from) * 1024);
                    if (value.to !== '' && value.to != null) range.to = Math.round(Number(value.to) * 1024) + 1;
                }
                if (Object.keys(range).length) out[field] = range;
            }
            const answer = {text: s.text, case: s.case, word: s.word, regex: s.regex && !off.get(s.collection),
                filters: out, sort: o.sorts.length ? [{field: s.sort.field, dir: s.sort.dir}] : [], limit: o.limit};
            if (cursor) answer.cursor = cursor;
            return answer;
        }

        // The server runs one search at a time and answers 503 "busy" to the next: wait a moment and ask again.
        async function ask(cursor, signal) {
            // One deadline covers the first request, any busy retries and reading the body.
            signal = AbortSignal.any([signal, AbortSignal.timeout(10000)]);
            for (let tries = 0; ; tries++) {
                const answer = await askOnce(cursor, signal);
                if (answer.response.status !== 503 || tries >= 8 || signal.aborted) return answer;
                await new Promise(done => setTimeout(done, 120 + tries * 60));
                if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
            }
        }

        async function askOnce(cursor, signal) {
            const response = await (o.fetch || fetch)((o.base || '/api/find/') + encodeURIComponent(s.collection), {
                method: 'POST', signal, cache: 'no-store',
                headers: {'Content-Type': 'application/json', 'X-Session-Token': token()},
                body: JSON.stringify(body(cursor)),
            });
            let data = null;
            try { data = await response.json(); } catch { data = null; }
            signal.throwIfAborted();
            return {response, data};
        }

        // A new question: the list starts again at the top. An older answer never replaces a newer one.
        function search(now) {
            clearTimeout(timer);
            if (now) return run();
            timer = setTimeout(run, o.debounce);
        }

        async function run() {
            if (destroyed) return;
            const mine = ++seq;
            active?.abort();
            const control = active = new AbortController();
            loading = false;
            startedAt = performance.now();
            root.setAttribute('aria-busy', 'true');
            if (!items.length) count.textContent = 'Searching…';
            try {
                const {response, data} = await ask(null, control.signal);
                if (mine !== seq || destroyed) return;
                if (response.status === 404 && !(data && data.error)) {
                    o.onUnavailable?.();
                    return fail('Search is not available on this room yet.');
                }
                if (!response.ok || !data || !Array.isArray(data.items)) {
                    const reason = (data && data.error) || `The search did not work (code ${response.status}).`;
                    if (s.regex && regexMissing(reason)) {
                        off.set(s.collection, true);
                        s.regex = false;
                        note.hidden = false;
                        note.textContent = REGEX_OFF;
                        showSwitches();
                        return run();
                    }
                    return fail(reason, response.status >= 400 && response.status < 500);
                }
                setProblem('');
                // The rows drawn for the first letters go away now. A keyboard user on one of them (or one who pressed
                // ↓ while it was still searching) stays on the same item, else on the same place, never on the page.
                const onRow = list.contains(document.activeElement) && document.activeElement !== list;
                const keep = current >= 0 ? idOf(items[current]) : undefined, was = current;
                items = data.items;
                next = data.next_cursor || null;
                total = data.total || {value: items.length, exact: true};
                facets = data.facets || {};
                facetMore = data.facet_more || {};
                current = -1;
                clearRows();
                measure();
                draw();
                list.scrollTop = s.restoreScroll || 0;
                s.restoreScroll = null;
                draw();
                if (o.filters) showFacets();
                showCount();
                if (onRow || wantRow) {
                    const found = keep === undefined ? -1 : items.findIndex(item => idOf(item) === keep);
                    if (items.length) focusRow(found >= 0 ? found : Math.max(0, Math.min(was, items.length - 1)));
                    else if (onRow) input.focus({preventScroll: true});
                }
                wantRow = false;
                done(false, data);
                near();
            } catch {
                if (mine !== seq || control.signal.aborted || destroyed) return;
                fail('Could not reach the room. Check the connection and try again.');
            }
        }

        async function more() {
            if (loading || !next || destroyed) return;
            loading = true;
            const mine = seq;
            const control = active || (active = new AbortController());
            startedAt = performance.now();
            showCount();
            try {
                const {response, data} = await ask(next, control.signal);
                if (mine !== seq || destroyed) return;
                loading = false;
                if (!response.ok || !data || !Array.isArray(data.items)) {
                    count.textContent = (data && data.error) || 'Could not load more. Scroll again to try once more.';
                    return;
                }
                items = items.concat(data.items);
                next = data.next_cursor || null;
                if (data.total) total = data.total;
                draw();
                showCount();
                done(true, data);
                near();
            } catch {
                if (mine !== seq || destroyed) return;
                loading = false;
                count.textContent = 'Could not load more. Scroll again to try once more.';
            }
        }

        function done(append, data) {
            root.removeAttribute('aria-busy');
            const ms = Math.round(performance.now() - startedAt);
            o.onResults?.(data, {append, items, ms});
            root.dispatchEvent(new CustomEvent('findbar:results', {detail: {append, ms, shown: items.length}}));
        }

        function fail(text, invalid) {
            root.removeAttribute('aria-busy');
            if (list.contains(document.activeElement)) input.focus({preventScroll: true});  // its rows go: back to the box
            wantRow = false;
            items = []; next = null; total = null;
            clearRows();
            draw();
            if (invalid && s.regex) {
                setProblem(text);
                count.textContent = 'Fix the regular expression to search.';
                showEmpty(null);
                list.hidden = true;
            } else {
                setProblem('');
                count.textContent = '';
                showEmpty(text, true);
            }
            root.dispatchEvent(new CustomEvent('findbar:results', {detail: {error: text}}));
        }

        function showCount() {
            if (!total) return;
            const n = total.value ?? items.length;
            count.textContent = (total.exact === false ? `At least ${number(n)} ${o.noun[1]}` : `${number(n)} ${n === 1 ? o.noun[0] : o.noun[1]}`)
                + (loading ? ' · loading more…' : '');
            showEmpty(items.length ? null : `No ${o.noun[1]}. Try other words, turn off a switch, or clear the filters.`);
        }

        function showEmpty(text, error) {
            empty.hidden = !text;
            list.hidden = !!text;
            empty.replaceChildren();
            empty.classList.toggle('fb-error', !!error);
            if (!text) return;
            empty.append(make('p', null, text));
            if (!error && !Object.keys(s.filters).length) return;
            const again = make('button', null, error ? 'Try again' : 'Clear all filters');
            again.type = 'button';
            again.onclick = error ? () => search(true) : clearAll;
            empty.append(again);
        }

        // --- the virtual list: only the rows that can be seen (and a few around them) are in the page ---
        function measure() {
            const size = parseFloat(getComputedStyle(list).fontSize) || 14;
            rowHeight = o.rowHeight || Math.round(size * 5) + 8;
            list.style.setProperty('--fb-row', rowHeight + 'px');
        }

        function clearRows() {
            for (const row of rows.values()) row.remove();
            rows.clear();
        }

        function draw() {
            sizer.style.height = items.length * rowHeight + 'px';
            sentinel.style.top = Math.max(0, items.length * rowHeight - 1) + 'px';
            const height = list.clientHeight || 400;
            const first = Math.max(0, Math.floor(list.scrollTop / rowHeight) - 6);
            const last = Math.min(items.length - 1, Math.ceil((list.scrollTop + height) / rowHeight) + 6);
            for (const [i, row] of rows) {
                if ((i < first || i > last) && !(i === current && row.contains(document.activeElement))) {
                    row.remove();
                    rows.delete(i);
                }
            }
            const size = String(total?.exact === false ? -1 : (total?.value ?? items.length));
            for (let i = first; i <= last; i++) {
                if (rows.has(i)) continue;
                const row = make('div', 'fb-row');
                row.setAttribute('role', 'option');
                row.setAttribute('aria-posinset', String(i + 1));
                row.setAttribute('aria-setsize', size);
                row.setAttribute('aria-selected', String(i === current));
                row.tabIndex = i === Math.max(0, current) ? 0 : -1;
                row.dataset.index = i;
                row.style.top = i * rowHeight + 'px';
                o.render(items[i], row, {paint});
                if (!row.title) row.title = [...row.children].map(c => c.textContent.trim()).filter(Boolean).join('\n') || row.textContent.trim();  // rows are cut to one height: the whole text on hover
                sizer.append(row);
                rows.set(i, row);
            }
        }

        let frame = 0;
        const onScroll = () => {
            if (frame) return;
            frame = requestAnimationFrame(() => { frame = 0; draw(); s.scrollTop = list.scrollTop; });
        };
        list.addEventListener('scroll', onScroll, {passive: true});
        const watcher = new IntersectionObserver(entries => {
            if (entries.some(e => e.isIntersecting)) more();
        }, {root: list, rootMargin: '0px 0px 600px 0px'});
        watcher.observe(sentinel);
        // When a page did not fill the space the end is still near: ask for the next one without waiting for a scroll.
        function near() {
            if (next && !loading && !list.hidden && list.scrollTop + list.clientHeight > items.length * rowHeight - 600) more();
        }
        const sizeWatch = new ResizeObserver(() => draw());
        sizeWatch.observe(list);

        function focusRow(i) {
            if (!items.length) return;
            i = Math.max(0, Math.min(items.length - 1, i));
            const previous = rows.get(current);
            if (previous) { previous.tabIndex = -1; previous.setAttribute('aria-selected', 'false'); }
            current = i;
            const edge = i * rowHeight;
            if (edge < list.scrollTop) list.scrollTop = edge;
            else if (edge + rowHeight > list.scrollTop + list.clientHeight) list.scrollTop = edge + rowHeight - list.clientHeight;
            draw();
            const row = rows.get(i);
            row.tabIndex = 0;
            row.setAttribute('aria-selected', 'true');
            row.focus({preventScroll: true});
            if (i >= items.length - 5) more();
        }

        const choose = i => { if (items[i]) o.onOpen?.(items[i], i); };
        list.addEventListener('click', e => {
            const row = e.target.closest('.fb-row');
            if (!row) return;
            current = Number(row.dataset.index);
            choose(current);
        });
        list.addEventListener('keydown', e => {
            const row = e.target.closest('.fb-row');
            if (!row) return;
            const i = Number(row.dataset.index);
            const page = Math.max(1, Math.floor(list.clientHeight / rowHeight) - 1);
            const moves = {ArrowDown: i + 1, ArrowUp: i - 1, PageDown: i + page, PageUp: i - page, Home: 0, End: items.length - 1};
            if (e.key in moves) {
                e.preventDefault();
                if (e.key === 'ArrowUp' && i === 0) return input.focus();
                focusRow(moves[e.key]);
            } else if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                choose(i);
            }
        });

        // --- filters with counts ---
        function chip(field, value, n, selected) {
            const f = fieldOf(field);
            const b = make('button', 'fb-chip');
            b.type = 'button';
            b.dataset.field = field;
            b.dataset.value = key(value);
            const label = f.format ? f.format(value) : (typeof value === 'boolean' ? yesNo(value) : String(value));
            b.append(make('span', null, label));
            if (n != null) b.append(make('span', 'fb-n', `(${number(n)})`));
            b.setAttribute('aria-pressed', String(selected));
            b.setAttribute('aria-label', `${f.label}: ${label}` + (n != null ? `, ${number(n)}` : ''));
            b.onclick = () => pick(field, value);
            return b;
        }

        let refocus = null;
        function pick(field, value) {
            const now = Array.isArray(s.filters[field]) ? s.filters[field] : [];
            const k = key(value);
            const kept = now.filter(v => key(v) !== k);
            if (kept.length === now.length) kept.push(value);
            if (kept.length) s.filters[field] = kept; else delete s.filters[field];
            refocus = refocus || {field, value: k};
            showSwitches();
            search(true);
        }

        function showFacets() {
            const had = facetsBox.contains(document.activeElement) ? document.activeElement : null;
            facetsBox.replaceChildren();
            const names = [...new Set([...o.fields.map(f => f.name), ...Object.keys(facets), ...Object.keys(s.filters)])];
            for (const name of names) {
                const f = fieldOf(name);
                if (f.kind === 'date' || f.kind === 'size') { facetsBox.append(rangeBox(f)); continue; }
                const values = facets[name] || [];
                const chosen = Array.isArray(s.filters[name]) ? s.filters[name] : [];
                if (!values.length && !chosen.length) continue;
                const group = make('fieldset', 'fb-facet');
                group.dataset.field = name;
                group.append(make('legend', null, f.label));
                const chips = make('div', 'fb-chips');
                const listed = new Set(values.map(v => key(v.value)));
                const open = !!s.more[name];
                const wanted = (s.more[name + ':text'] || '').toLowerCase();
                let shown = 0;
                for (const v of chosen) if (!listed.has(key(v))) chips.append(chip(name, v, null, true));
                for (const v of values) {
                    const selected = chosen.some(c => key(c) === key(v.value));
                    if (open && wanted && !String(f.format ? f.format(v.value) : v.value).toLowerCase().includes(wanted)) continue;
                    if (!open && shown >= CAP && !selected) continue;
                    chips.append(chip(name, v.value, v.count, selected));
                    shown++;
                }
                group.append(chips);
                if (values.length > CAP || facetMore[name] || open) {
                    const toggle = make('button', 'fb-more', open ? 'fewer' : 'more…');
                    toggle.type = 'button';
                    toggle.setAttribute('aria-expanded', String(open));
                    toggle.setAttribute('aria-label', (open ? 'Show fewer ' : 'Show more ') + f.label.toLowerCase() + ' values');
                    toggle.onclick = () => {
                        s.more[name] = !open;
                        if (open) delete s.more[name + ':text'];
                        refocus = open ? {more: name} : {find: name};
                        showFacets();
                    };
                    chips.append(toggle);
                    if (open) {
                        const find = make('input', 'fb-facet-find');
                        find.type = 'search';
                        find.dataset.field = name;
                        find.placeholder = 'Find a ' + f.label.toLowerCase();
                        find.setAttribute('aria-label', 'Find in ' + f.label.toLowerCase() + ', Enter adds it as a filter');
                        find.value = s.more[name + ':text'] || '';
                        find.oninput = () => { s.more[name + ':text'] = find.value; refocus = {find: name, at: find.selectionStart}; showFacets(); };
                        find.onkeydown = e => {
                            if (e.key !== 'Enter') return;
                            e.preventDefault();
                            const typed = find.value.trim().replace(/^[#@]/, '');
                            if (!typed) return;
                            const exact = values.find(v => String(v.value).toLowerCase() === typed.toLowerCase());
                            delete s.more[name + ':text'];
                            refocus = {find: name};
                            pick(name, exact ? exact.value : typed);
                        };
                        group.insertBefore(find, chips);
                        if (facetMore[name]) group.append(make('small', 'fb-hint', 'Showing the most used. Type one and press Enter to filter by it.'));
                    }
                }
                facetsBox.append(group);
            }
            if (!facetsBox.childElementCount) facetsBox.append(make('small', 'fb-hint', 'No filters for these results.'));
            // Keep the keyboard where it was after the chips are drawn again.
            const want = refocus;
            refocus = null;
            let target = null;
            if (want?.find) target = facetsBox.querySelector(`.fb-facet-find[data-field="${CSS.escape(want.find)}"]`);
            else if (want?.more) target = facetsBox.querySelector(`.fb-facet[data-field="${CSS.escape(want.more)}"] .fb-more`);
            else if (want?.field) target = [...facetsBox.querySelectorAll('.fb-chip')].find(c => c.dataset.field === want.field && c.dataset.value === want.value)
                || facetsBox.querySelector(`.fb-facet[data-field="${CSS.escape(want.field)}"] .fb-chip`);
            else if (had?.dataset.kind) target = facetsBox.querySelector(`input[data-kind="${had.dataset.kind}"][data-field="${CSS.escape(had.dataset.field)}"]`);
            if (target) {
                target.focus({preventScroll: true});
                if (want?.at != null && target.setSelectionRange) target.setSelectionRange(want.at, want.at);
            } else if (had && !facetsBox.contains(document.activeElement)) filterButton.focus({preventScroll: true});
        }

        function rangeBox(f) {
            const group = make('fieldset', 'fb-facet fb-range');
            group.dataset.field = f.name;
            group.append(make('legend', null, f.label));
            const value = s.filters[f.name] && !Array.isArray(s.filters[f.name]) ? s.filters[f.name] : {};
            const date = f.kind === 'date';
            for (const [end, text] of [['from', date ? 'From' : 'At least (KB)'], ['to', date ? 'Through' : 'At most (KB)']]) {
                const label = make('label', null, text);
                const field = make('input');
                field.type = date ? 'date' : 'number';
                if (!date) { field.min = '0'; field.step = 'any'; field.inputMode = 'decimal'; }
                field.dataset.kind = end;
                field.dataset.field = f.name;
                field.value = value[end] ?? '';
                field.onchange = () => {
                    const now = {...(s.filters[f.name] && !Array.isArray(s.filters[f.name]) ? s.filters[f.name] : {})};
                    if (field.value === '' || (!date && !(Number(field.value) >= 0))) delete now[end]; else now[end] = field.value;
                    if (Object.keys(now).length) s.filters[f.name] = now; else delete s.filters[f.name];
                    showSwitches();
                    search(true);
                };
                label.append(field);
                group.append(label);
            }
            return group;
        }

        function clearAll() {
            const wasHere = document.activeElement === clear || empty.contains(document.activeElement);
            s.filters = {};
            for (const k of Object.keys(s.more)) delete s.more[k];
            showSwitches();
            search(true);
            if (wasHere) input.focus();
        }

        // --- switches, keys and controls ---
        function flip(name) {
            if (name === 'regex' && off.get(s.collection)) return;
            s[name] = !s[name];
            setProblem('');
            showSwitches();
            search(true);
        }

        input.addEventListener('input', () => {
            s.text = input.value;
            setProblem('');
            search(false);
        });
        input.addEventListener('keydown', e => {
            if (e.key === 'Enter') { e.preventDefault(); if (!e.repeat) search(true); }  // Enter held down searches once
            else if (e.key === 'ArrowDown' && items.length) { e.preventDefault(); focusRow(Math.max(0, current)); }
            else if (e.key === 'ArrowDown' && root.hasAttribute('aria-busy')) { e.preventDefault(); wantRow = true; }
            else if (e.key === 'Escape' && input.value && o.escapeClears) {
                // In a list on a page the first Escape empties the box. In a window Escape closes the window, as before.
                e.preventDefault();
                e.stopPropagation();
                input.value = s.text = '';
                setProblem('');
                search(true);
            }
        });
        root.addEventListener('keydown', e => {
            if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
            const name = {KeyC: 'case', KeyW: 'word', KeyR: 'regex'}[e.code];
            if (!name) return;
            e.preventDefault();
            e.stopPropagation();
            flip(name);
        });
        sortSelect.onchange = () => {
            s.sort = {field: sortSelect.value, dir: o.sorts.find(x => x.field === sortSelect.value)?.dir || s.sort.dir};
            showSwitches();
            search(true);
        };
        dirButton.onclick = () => {
            s.sort = {field: s.sort.field, dir: s.sort.dir === 'asc' ? 'desc' : 'asc'};
            showSwitches();
            search(true);
        };
        if (scopeSelect) scopeSelect.onchange = () => {
            s.collection = scopeSelect.value;
            note.hidden = !off.get(s.collection);
            note.textContent = REGEX_OFF;
            showSwitches();
            search(true);
        };
        clear.onclick = clearAll;

        if (off.get(s.collection)) {
            s.regex = false;
            note.hidden = false;
            note.textContent = REGEX_OFF;
        }
        showSwitches();
        measure();
        s.restoreScroll = s.scrollTop || null;
        search(true);

        return {
            root,
            get state() { return s; },
            get items() { return items; },
            refresh: () => search(true),
            focus(select = true) {
                input.focus();
                if (select) input.select(); else input.setSelectionRange(input.value.length, input.value.length);
            },
            destroy() {
                destroyed = true;
                clearTimeout(timer);
                cancelAnimationFrame(frame);
                active?.abort();
                watcher.disconnect();
                sizeWatch.disconnect();
                list.removeEventListener('scroll', onScroll);
                clearRows();
                root.remove();
                items = [];
            },
        };
    }

    window.FindBar = {mount, paint, plain, forget: stateKey => states.delete(stateKey)};
})();
