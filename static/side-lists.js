// Jobs, Rules and Workspaces in the left panel, under Channels and Sessions. The # of a row puts it into the message
// being written; its name opens the details on the right. It shows what the open channel has and draws nothing else.
(function () {
    'use strict';
    const $ = id => document.getElementById(id);
    const MOST = 30;
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const open = id => !$(id).classList.contains('hidden');
    const LISTS = {
        job: {
            none: 'No open jobs.', all: 'All jobs', kind: 'job',
            show: () => { if (!open('jobs-panel')) toggleJobsPanel(); },
            items: () => board.jobs.filter(j => j.status !== 'archived' && (board.channel || (j.channel || 'general') === window.activeChannel))
                .sort((a, b) => !!b.ready - !!a.ready || (b.status === 'done') - (a.status === 'done') || (b.updated_at || 0) - (a.updated_at || 0))
                .map(j => ({ id: String(j.id), name: j.title, note: board.channel ? '' : window.jobState(j), unread: board.unread[j.id] || 0, hot: !!j.ready, on: open('jobs-panel') && board.openId === j.id, act: () => openJobConversation(j.id) })),
            tag: () => !board.channel,
        },
        rule: {
            none: 'No active rules.', all: 'All rules', kind: 'rule',
            show: () => { if (!open('rules-panel')) toggleRulesPanel(); },
            items: () => {
                // A rule that waits for a decision stands first. A draft counts until its page was opened, as on the Rules button.
                const asks = r => r.status === 'pending' || ['draft', 'proposed'].includes(r.status) && !ruleBook.channel && !ruleBook.seen?.has(r.id);
                const rules = ruleBook.here();
                return [...rules.filter(asks).map(r => ({ id: String(r.id), name: r.text, note: 'Needs you', hot: true, act: () => {} })),
                    ...rules.filter(r => ['active', 'approved'].includes(r.status)).map(r => ({ id: String(r.id), name: r.text, act: () => {} }))];
            },
            tag: () => !ruleBook.channel,
        },
        workspace: {
            none: 'No workspace yet.', all: 'All workspaces', kind: 'workspace',
            show: () => { if (!open('changes-panel')) Changes.toggle(true); },
            items: () => window.tagWorkspaces().map(w => ({ id: String(w.id), name: w.name, ...(window.WorkspaceUse?.waiting(w.id) ? { note: 'Needs you', hot: true } : {}), on: open('changes-panel') && Workspaces.current() === String(w.id), act: () => Workspaces.open(w.id) })),
            tag: () => true,
        },
    };

    function draw(kind) {
        const list = LISTS[kind], box = $('side-' + kind), items = list.items(), tag = list.tag();
        // A number that waits for the person stands out, also while the list is closed.
        const badge = kind === 'rule' && $('rules-badge'), fresh = badge && !badge.classList.contains('hidden') ? badge.textContent : 0;
        const hot = items.filter(i => i.hot).length, count = $(`side-${kind}-count`);
        const unread = items.reduce((n, i) => n + (i.unread || 0), 0);
        count.textContent = hot ? kind === 'job' ? `${hot} to check` : `${hot} need${hot === 1 ? 's' : ''} you` : fresh ? `${fresh} new` : unread ? `${unread} new` : items.length || '';
        count.classList.toggle('hot', !!(hot || fresh || unread));
        const key = JSON.stringify([tag, items.map(i => [i.id, i.name, i.note, i.hot, i.on, i.unread])]);
        if (box.dataset.key === key) return;
        box.dataset.key = key;
        const rows = items.slice(0, MOST).map(item => {
            const row = el('div', 'side-item' + (item.hot ? ' hot' : '') + (item.on ? ' active' : ''));
            if (tag) {
                const hash = el('button', 'side-hash', '#');
                hash.type = 'button';
                hash.title = 'Put into your message';
                hash.setAttribute('aria-label', `Put ${item.name} into your message`);
                hash.onmousedown = e => e.preventDefault();  // the cursor stays in the message
                hash.onclick = () => Tags.insert({ type: kind, id: item.id, name: item.name });
                row.append(hash);
            }
            const name = el('button', 'side-name');
            name.type = 'button';
            name.title = `${item.name}${item.note ? ` (${item.note})` : ''}. Click to open.`;
            name.append(el('span', '', item.name), ...(item.note ? [el('small', '', item.note)] : []));
            if (item.unread > 0) {
                const badge = el('b', 'job-unread-dot', item.unread > 99 ? '99+' : item.unread);
                badge.title = `${item.unread} unread message${item.unread === 1 ? '' : 's'}`;
                badge.setAttribute('aria-label', badge.title);
                name.append(badge);
            }
            name.onclick = () => { list.show(); item.act(); };
            row.append(name);
            return row;
        });
        if (!items.length) rows.push(el('p', 'session-dock-none', list.none));
        const more = el('button', 'side-more', items.length > MOST ? `${list.all} (${items.length})` : list.all);
        more.type = 'button';
        more.onclick = () => { if (kind === 'job' && board.openId) jobsBack(); list.show(); };
        // Only the rows scroll. "All jobs" stays in sight under them.
        const scroll = el('div', 'side-rows'), was = box.querySelector('.side-rows')?.scrollTop || 0;
        scroll.append(...rows);
        box.replaceChildren(scroll, more);
        scroll.scrollTop = was;
    }

    let waiting = 0;
    /** Many changes at once draw once. */
    function soon() {
        waiting ||= requestAnimationFrame(() => {
            waiting = 0;
            window.Tags?.suggest();
            updateNeeds();
            if ($('channel-sidebar').classList.contains('hidden')) return;
            for (const kind of Object.keys(LISTS)) try { draw(kind); } catch (e) { console.error(e); }
        });
    }
    function add(kind) {
        LISTS[kind].show();
        if (kind === 'job') { if (board.openId) jobsBack(); if (!document.querySelector('#jobs-list .job-create-form')) showCreateJob(); }
        else if (kind === 'rule') { if (!document.querySelector('#rules-list .job-create-form')) showCreateRule(); }
        else Workspaces.create();
    }
    window.SideLists = { draw: soon, add };
})();
