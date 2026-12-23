// Local history is searched explicitly. Never send queries to the team host.
(() => {
    'use strict';
    const make = (tag, text) => {
        const node = document.createElement(tag);
        if (text != null) node.textContent = text;
        return node;
    };
    const toggle = make('button');
    toggle.innerHTML = '<svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="7" cy="7" r="4.6"/><path d="m10.5 10.5 3.6 3.6"/></svg><span>Search<i> messages</i></span>';
    toggle.setAttribute('aria-label', 'Search messages');
    toggle.id = 'local-search-toggle';
    toggle.type = 'button';
    toggle.className = 'settings-btn';
    toggle.title = 'Search messages and jobs (Ctrl+Shift+F)';
    toggle.setAttribute('aria-haspopup', 'dialog');
    toggle.setAttribute('aria-keyshortcuts', 'Control+Shift+F');
    document.querySelector('.header-left')?.after(toggle);
    const dialog = make('dialog');
    dialog.id = 'local-search';
    dialog.setAttribute('aria-labelledby', 'local-search-title');
    dialog.innerHTML = `
        <form>
          <h2 id="local-search-title">Search messages and jobs</h2>
          <button type="button" aria-label="Close search">×</button>
          <input name="q" type="search" placeholder="Messages, jobs or filenames" aria-label="Search text" maxlength="200">
          <button type="submit">Search</button>
          <details>
            <summary>Filters</summary>
            <div>
              <label>Look in<select name="scope"><option value="all">Chat and jobs</option><option value="chat">Chat</option><option value="jobs">Jobs</option></select></label>
              <label>Sender<input name="agent" placeholder="@agent" maxlength="100"></label>
              <label>Channel<input name="channel" placeholder="#channel" maxlength="100"></label>
              <label>From<input name="start" type="date"></label>
              <label>Through<input name="end" type="date"></label>
              <label class="choice"><input type="checkbox" name="file" value="true"> Has a file</label>
              <label class="choice"><input type="checkbox" name="code" value="true"> Has code</label>
            </div>
          </details>
        </form>
        <div class="local-find" hidden></div>
        <p role="status"></p>
        <section aria-label="Search results"></section>`;
    document.body.append(dialog);
    const form = dialog.querySelector('form');
    const status = dialog.querySelector('p');
    const results = dialog.querySelector('section');
    const findBox = dialog.querySelector('.local-find');
    let active, finder = null, engine = null, regexAvailable = true;

    // The shared search part (find-bar.js) is used when this room has the search engine (/api/find).
    // Until then, or when it answers 404, the search below works as before.
    const hasEngine = () => engine || (engine = (async () => {
        if (!window.FindBar) return false;
        try {
            // A probe is answered at once, without searching: is the engine there, and can it use regular expressions?
            const response = await fetch('/api/find/chat', {method: 'POST', cache: 'no-store',
                headers: {'Content-Type': 'application/json', 'X-Session-Token': window.__SESSION_TOKEN__ || window.SESSION_TOKEN || ''},
                signal: AbortSignal.timeout(10000), body: JSON.stringify({probe: true})});
            const data = await response.json().catch(() => null);
            if (!response.ok || !data?.available) return false;
            regexAvailable = data.regex !== false;
            return true;
        } catch {
            engine = null;  // asked again next time
            return false;
        }
    })());
    const tagged = v => '#' + v;
    const findOptions = () => ({
        collection: 'all', key: 'local-search', label: 'Search text', placeholder: 'Messages, jobs or filenames',
        listLabel: 'Search results', filtersOpen: false, regexAvailable, escapeClears: false,
        scopes: [{value: 'all', label: 'Chat and jobs'}, {value: 'chat', label: 'Chat'}, {value: 'jobs', label: 'Jobs'}],
        fields: [
            {name: 'channel', label: 'Channel', format: tagged}, {name: 'sender', label: 'Sender'},
            {name: 'tag', label: 'Tag', format: tagged}, {name: 'status', label: 'Job status'},
            {name: 'file', label: 'Has a file'}, {name: 'code', label: 'Has code'},
            {name: 'timestamp', label: 'Date', kind: 'date'}, {name: 'size', label: 'Size', kind: 'size'},
        ],
        sorts: [{field: 'timestamp', label: 'Date'}, {field: 'size', label: 'Size'}, {field: 'name', label: 'Name'}],
        sort: {field: 'timestamp', dir: 'desc'},
        render(hit, row, {paint}) {
            const when = hit.timestamp ? new Date(hit.timestamp * 1000).toLocaleString() : '';
            const excerpt = make('span');
            paint(excerpt, hit.excerpt ?? '', hit.highlights);
            row.append(make('strong', '#' + hit.channel + (hit.title ? ' · Job · ' + hit.title : '')),
                make('small', [hit.sender, when].filter(Boolean).join(' · ')), excerpt);
        },
        onOpen: hit => jump(hit),
        onUnavailable: () => { engine = Promise.resolve(false); useFinder(false); },
    });
    // In a channel someone else hosts, the host's app searches its messages (POST /api/shared/{key}/find), with this
    // member's rights: chat only, one channel, so no channel or status filters. A host without it answers 404: then the
    // messages on the page are searched as before.
    const guestOptions = key => Object.assign(findOptions(), {
        collection: 'chat', key: 'guest-search:' + key, placeholder: 'Messages in this channel', scopes: undefined,
        fields: findOptions().fields.filter(f => !['channel', 'status'].includes(f.name)),
        sorts: [{field: 'timestamp', label: 'Date'}, {field: 'size', label: 'Size'}],
        fetch: (url, init) => (window.Held?.fetch || fetch)('/api/shared/' + encodeURIComponent(key) + '/find', init),
        onOpen: hit => Shared.openSearchHit(key, hit.id, dialog, findBox.querySelector('.fb-text')),
        onUnavailable: () => { guestless.add(key); useFinder(false); },
    });
    const guestless = new Set();  // hosts whose app can't search for members yet
    function useFinder(on, typed = null, guest = null) {
        results.hidden = on;  // the heading and × of the form stay; its fields give way to the search part
        findBox.hidden = !on;
        dialog.classList.toggle('finding', on);
        if (finder && on && finder.guest !== guest) { finder.destroy(); finder = null; }
        if (on && !finder) {
            finder = FindBar.mount(findBox, Object.assign(guest ? guestOptions(guest) : findOptions(), typed == null ? {} : {text: typed}));
            finder.guest = guest;
        }
        if (!on && finder) { finder.destroy(); finder = null; }
        status.textContent = '';
    }
    const open = async () => {
        const away = window.Shared?.is(window.activeChannel);
        dialog.querySelector('h2').textContent = away ? 'Search #' + Shared.label(window.activeChannel) : 'Search messages and jobs';
        dialog.querySelector('details').hidden = !!away;
        if (!dialog.open) dialog.showModal();
        if (finder && finder.guest === (away ? window.activeChannel : null)) return finder.focus();
        form.elements.q.focus();
        form.elements.q.select();
        if (away) {
            const key = window.activeChannel;
            if (!window.FindBar || guestless.has(key)) return useFinder(false);
            useFinder(true, null, key);
            return finder.focus();
        }
        const before = form.elements.q.value;
        const found = await hasEngine();
        if (!dialog.open || window.Shared?.is(window.activeChannel)) return;
        if (found) {
            // Words typed while the engine was asked go with the person into the search bar.
            const typed = form.elements.q.value !== before ? form.elements.q.value : null;
            useFinder(true, typed);
            finder.focus(typed == null);
        }
    };
    toggle.onclick = open;
    window.LocalSearch = {open};
    document.addEventListener('keydown', e => {
        if (!e.defaultPrevented && (e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'f') {
            e.preventDefault();
            open();
        }
    });
    dialog.querySelector('[type="button"]').onclick = () => dialog.close();
    dialog.onclose = () => {
        // The close event comes a moment after closing: when the window was opened again in between, it stays as it is.
        if (dialog.open) return;
        active?.abort();
        active = null;
        if (finder) { finder.destroy(); finder = null; }  // its words, switches, filters and sort are kept for next time
        results.replaceChildren();
        status.textContent = '';
    };

    function show(hit, when) {
        const item = make('button');
        item.type = 'button';
        item.append(make('strong', '#' + hit.channel + (hit.title ? ' · Job · ' + hit.title : '')),
            make('small', hit.sender + ' · ' + when), make('span', hit.excerpt));
        item.onclick = () => jump(hit);
        results.append(item);
    }

    function navigation(index, more, go) {
        if (index || more) {
            for (const [label, step] of [['Previous', -1], ['Next', 1]]) {
                const b = make('button', label);
                b.type = 'button';
                b.disabled = step < 0 ? !index : !more;
                b.onclick = () => go(index + step);
                status.append(' ', b);
            }
        }
        results.scrollTop = 0;
    }

    function searchJoined(text) {
        const hits = Shared.search(text);
        function page(index) {
            const start = index * 50;
            results.replaceChildren();
            for (const hit of hits.slice(start, start + 50)) show(hit, hit.when);
            status.textContent = hits.length ? (start + 1) + '–' + Math.min(start + 50, hits.length)
                + ' of ' + hits.length + ' in loaded messages.' : 'No matches in loaded messages. Scroll up to load older ones.';
            navigation(index, start + 50 < hits.length, page);
        }
        page(0);
    }

    async function jump(hit) {
        if (hit.row) {
            dialog.close();
            window.scrollToMessage(hit.row);
            return;
        }
        if (hit.job_id == null) {
            if (!hasMessage(Number(hit.id)) && window.loadHistoryHit) {
                await Busy.wait('Opening message…', window.loadHistoryHit(hit.channel, Number(hit.id), dialog));
                if (!dialog.open) return;
            }
            if (!hasMessage(Number(hit.id))) {
                status.textContent = 'Message outside loaded history. Increase the history limit and reload to jump.';
                return;
            }
            dialog.close();
            window.switchChannel(hit.channel);
            // At once: the channel has just gone to its end, and a slow movement would lose against that.
            requestAnimationFrame(() => window.scrollToMessage(hit.id, true));
            return;
        }
        const draft = document.querySelector('#jobs-conv-input-text');
        if (draft?.value ||
            document.querySelector('#job-attachments > *')) {
            status.textContent = 'Finish your current job draft before switching jobs.';
            return;
        }
        dialog.close();
        window.switchChannel(hit.channel);
        if (document.querySelector('#jobs-panel')?.classList.contains('hidden')) window.toggleJobsPanel();
        await window.openJobConversation(hit.job_id);
        if (hit.id == null) return;
        const row = document.querySelector('.job-msg[data-msg-id="' + Number(hit.id) + '"]');
        if (row) {
            row.scrollIntoView({block: 'center'});
            row.classList.add('search-target');
            setTimeout(() => row.classList.remove('search-target'), 1800);
        }
    }

    form.onsubmit = async event => {
        event.preventDefault();
        active?.abort();
        if (window.Shared?.is(window.activeChannel)) return searchJoined(form.elements.q.value.trim());
        const params = new URLSearchParams(new FormData(form));
        for (const field of ['start', 'end']) {
            const value = params.get(field);
            if (!value) { params.delete(field); continue; }
            const date = new Date(value + 'T00:00:00');
            if (field === 'end') date.setDate(date.getDate() + 1);
            params.set(field, Math.floor(date.getTime() / 1000));
        }
        const positions = [''];
        await page(0);
        async function page(index) {
            active?.abort();
            const request = active = new AbortController();
            params.set('before', positions[index]);
            status.textContent = 'Searching…';
            results.replaceChildren();
            try {
                const response = await fetch('/api/search?' + params, {
                    headers: {'X-Session-Token': window.__SESSION_TOKEN__ || window.SESSION_TOKEN || ''},
                    signal: AbortSignal.any([request.signal, AbortSignal.timeout(10000)]), cache: 'no-store'
                });
                const data = await response.json();
                if (active !== request) return;
                if (!response.ok) throw new Error(data.error || 'Search unavailable.');
                positions[index + 1] = data.next;
                status.textContent = index || data.more ? 'Page ' + (index + 1) :
                    data.results.length ? data.results.length + ' found' : 'No matches.';
                for (const hit of data.results) {
                    show(hit, new Date(hit.timestamp * 1000).toLocaleString());
                }
                navigation(index, data.more, page);
            } catch (error) {
                if (active === request && !request.signal.aborted) status.textContent = error.name === 'TimeoutError' ? 'Search timed out. Try again.' : error.message;
            }
        }
    };
})();
