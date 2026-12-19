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
    toggle.title = 'Search local history (Ctrl+Shift+F)';
    toggle.setAttribute('aria-haspopup', 'dialog');
    toggle.setAttribute('aria-keyshortcuts', 'Control+Shift+F');
    document.querySelector('.header-left')?.after(toggle);
    const dialog = make('dialog');
    dialog.id = 'local-search';
    dialog.setAttribute('aria-labelledby', 'local-search-title');
    dialog.innerHTML = `
        <form>
          <h2 id="local-search-title">Search local history</h2>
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
        <p role="status"></p>
        <section aria-label="Search results"></section>`;
    document.body.append(dialog);
    const form = dialog.querySelector('form');
    const status = dialog.querySelector('p');
    const results = dialog.querySelector('section');
    let active;
    const open = () => {
        // Messages of a channel someone else hosts are not saved here: only those on the page can be searched.
        const away = window.Shared?.is(window.activeChannel);
        dialog.querySelector('h2').textContent = away ? 'Search #' + Shared.label(window.activeChannel) : 'Search local history';
        dialog.querySelector('details').hidden = !!away;
        if (!dialog.open) dialog.showModal();
        form.elements.q.focus();
        form.elements.q.select();
    };
    toggle.onclick = open;
    window.LocalSearch = {open};
    document.addEventListener('keydown', e => {
        if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'f') {
            e.preventDefault();
            open();
        }
    });
    dialog.querySelector('[type="button"]').onclick = () => dialog.close();
    dialog.onclose = () => {
        active?.abort();
        active = null;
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

    function searchJoined(text) {
        const hits = Shared.search(text);
        results.replaceChildren();
        for (const hit of hits.slice(0, 50)) show(hit, hit.when);
        status.textContent = (hits.length > 50 ? 'Newest 50 matches' : hits.length ? hits.length + ' found' : 'No matches')
            + ' in the messages loaded so far. Scroll up in the channel to load older ones.';
        results.scrollTop = 0;
    }

    async function jump(hit) {
        if (hit.row) {
            dialog.close();
            window.scrollToMessage(hit.row);
            return;
        }
        if (hit.job_id == null) {
            if (!document.querySelector('.message[data-id="' + Number(hit.id) + '"]')) {
                status.textContent = 'Message outside loaded history. Increase the history limit and reload to jump.';
                return;
            }
            dialog.close();
            window.switchChannel(hit.channel);
            requestAnimationFrame(() => window.scrollToMessage(hit.id));
            return;
        }
        const draft = document.querySelector('#jobs-conv-input-text');
        if ((draft?.value && !draft.classList.contains('job-starter-prefill')) ||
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
        const request = active = new AbortController();
        const params = new URLSearchParams(new FormData(form));
        for (const field of ['start', 'end']) {
            const value = params.get(field);
            if (!value) { params.delete(field); continue; }
            const date = new Date(value + 'T00:00:00');
            if (field === 'end') date.setDate(date.getDate() + 1);
            params.set(field, Math.floor(date.getTime() / 1000));
        }
        status.textContent = 'Searching…';
        results.replaceChildren();
        try {
            const response = await fetch('/api/search?' + params, {
                headers: {'X-Session-Token': window.__SESSION_TOKEN__ || window.SESSION_TOKEN || ''},
                signal: request.signal, cache: 'no-store'
            });
            const data = await response.json();
            if (active !== request) return;
            if (!response.ok) throw new Error(data.error || 'Search unavailable.');
            status.textContent = data.more ? 'Newest 50 matches. Narrow the filters to see others.' :
                data.results.length ? data.results.length + ' found' : 'No matches.';
            for (const hit of data.results) {
                show(hit, new Date(hit.timestamp * 1000).toLocaleString());
            }
            results.scrollTop = 0;
        } catch (error) {
            if (active === request && !request.signal.aborted) status.textContent = error.message;
        }
    };
})();
