// Skills, Jobs and Workspaces in the left panel, under Channels and Sessions. The # of a row puts it into the message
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
        skill: {
            get none() { return window.Shared?.is(window.activeChannel) || window.Shared?.host(window.activeChannel) ? 'Skills are for private channels for now.' : 'No skills here yet.'; },
            all: 'All skills', kind: 'skill',
            show: () => window.Skills?.open(),
            items: () => (window.Skills?.mine() || []).slice().sort((a, b) => a.name.localeCompare(b.name))
                .map(s => ({ id: s.uid, name: s.name, note: '', on: document.querySelector('#skills-page[open]')?.querySelector(`.skill-view[data-skill="${CSS.escape(s.name)}"]`) ? true : false, act: () => window.Skills.view(s.id) })),
            tag: () => true,
        },
        job: {
            none: 'No open jobs.', all: 'All jobs', kind: 'job',
            show: () => pageButton('jobs-panel', true),
            items: () => board.jobs.filter(j => j.status !== 'archived' && (board.channel || (j.channel || 'general') === window.activeChannel))
                .sort((a, b) => !!b.ready - !!a.ready || (b.status === 'done') - (a.status === 'done') || (b.updated_at || 0) - (a.updated_at || 0))
                .map(j => ({ id: String(j.id), name: j.title, note: window.jobState(j), unread: board.unread[j.id] || 0, hot: !!j.ready, on: open('jobs-panel') && board.openId === j.id, act: () => openJobConversation(j.id) })),
            tag: () => true,
        },
        workspace: {
            none: 'No workspace yet.', all: 'All workspaces', kind: 'workspace',
            show: () => pageButton('changes-panel', true),
            // This person's own folder first, then every other member's copy with its state.
            items: () => window.tagWorkspaces().flatMap(w => {
                const id = String(w.id), copies = window.WorkspaceUse?.copies(id) || [], mine = w.linked || !copies.length;
                const row = { id, act: () => Workspaces.open(w.id) }, on = open('changes-panel') && Workspaces.current() === id, seen = member => window.WorkspaceWindow?.shows(id, member);
                const go = member => otherwise => window.WorkspaceUse?.enter(id, member, otherwise);  // its files, or else its card
                const hot = !!window.WorkspaceUse?.waiting(id);
                const guests = (window.TerminalPair?.active(activeChannel, id) || []).filter(s => s.count()).map(s => s.name);
                const note = [hot && 'Needs you', guests.length && guests.join(', ') + ' using terminal', terminals(window.WorkspaceTerminal?.shellCount(activeChannel, id) || 0)].filter(Boolean).join(' · ');
                return [...(mine ? [{ ...row, go: go('me'), name: w.name, on: on || seen('me'), shown: seen('me'), note, hot }] : []),
                    ...copies.map((c, i) => ({ ...row, go: go(c.member), name: `${c.owner}/${w.name}`, tag: w.name, owner: c.owner, note: [c.note, terminals(window.WorkspaceTerminal?.shellCount(activeChannel, id, c.member) || 0)].filter(Boolean).join(" · "), on: on && !mine && !i || seen(c.member), shown: seen(c.member) }))];
            }).sort((a, b) => !!b.hot - !!a.hot),
            tag: () => true,
        },
    };

    /** Shells still connected, whether their panel is shown or hidden (as VS Code keeps them). */
    function terminals(n) { return n ? (n > 1 ? `${n} terminals running` : 'Terminal running') : ''; }

    /** The number is seen. The words are heard, and shown on pointing: both don't fit beside "Workspaces". */
    function counted(count, said) {
        if (count.textContent === said) return;
        const [number, ...words] = said.split(' '), more = el('span', 'side-words', words.length ? ' ' + words.join(' ') : '');
        count.replaceChildren(...(said ? [number, more] : []));
        count.title = words.length ? said : '';
    }

    function draw(kind) {
        const list = LISTS[kind], box = $('side-' + kind), items = list.items(), tag = list.tag();
        // A number that waits for the person stands out, also while the list is closed.
        const hot = items.filter(i => i.hot).length, count = $(`side-${kind}-count`);
        const unread = items.reduce((n, i) => n + (i.unread || 0), 0);
        const said = String(hot ? `${hot} to check` : unread ? `${unread} new` : items.length || '');
        counted(count, said);
        count.classList.toggle('hot', !!(hot || unread));
        const key = JSON.stringify([tag, items.length ? "" : list.none, items.map(i => [i.id, i.name, i.note, i.hot, i.on, i.shown, i.unread])]);
        if (box.dataset.key === key) return;
        box.dataset.key = key;
        const rows = items.slice(0, MOST).map(item => {
            const row = el('div', 'side-item' + (item.hot ? ' hot' : '') + (item.on ? ' active' : ''));
            row.dataset.row = item.name;
            if (tag) {
                const hash = el('button', 'side-hash', '#');
                hash.type = 'button';
                hash.title = 'Put into your message';
                hash.setAttribute('aria-label', `Put ${item.name} into your message`);
                hash.onmousedown = e => e.preventDefault();  // the cursor stays in the message
                hash.onclick = () => Tags.insert({ type: kind, id: item.id, name: item.tag || item.name, ...(item.owner && {owner:item.owner}) });
                row.append(hash);
            }
            const name = el('button', 'side-name');
            name.type = 'button';
            name.dataset.initial = window.initialOf(item.tag || item.name);  // shown while the panel is folded (left-rail.css)
            name.title = `${item.name}${item.note ? ` (${item.note})` : ''}. Click to open.`;
            name.setAttribute('aria-label', item.name + (item.note ? `, ${item.note}` : '') + (item.unread > 0 ? `, ${item.unread} unread` : ''));
            name.append(el('span', '', item.name), ...(item.note ? [el('small', '', item.note)] : []));
            if (item.unread > 0) {
                const badge = el('b', 'job-unread-dot', item.unread > 99 ? '99+' : item.unread);
                badge.title = `${item.unread} unread message${item.unread === 1 ? '' : 's'}`;
                badge.setAttribute('aria-label', badge.title);
                name.append(badge);
            }
            if (item.shown) name.dataset.shown = '';  // its window is open: a click on it must not close and build it again
            const card = () => { if (!closeReader()) return; list.show(); item.act(); };
            name.onclick = () => { if (item.go?.(card)) return; if (kind === 'skill') return item.act(); card(); };
            row.append(name);
            return row;
        });
        if (!items.length) rows.push(el('p', 'session-dock-none', list.none));
        const more = el('button', 'side-more', items.length > MOST ? `${list.all} (${items.length})` : list.all);
        more.type = 'button';
        more.onclick = () => kind === 'job' ? window.showAllJobs() : list.show();
        // Only the rows scroll. "All jobs" stays in sight under them.
        const held = keepPlace(box, 'data-row', '.side-name'), scroll = el('div', 'side-rows'), was = box.querySelector('.side-rows')?.scrollTop || 0;
        scroll.append(...rows);
        box.replaceChildren(scroll, more);
        scroll.scrollTop = was;
        held();
    }

    let waiting = 0, pressed = false;
    // A row that is drawn again between press and release loses the click. News waits until the button is up.
    document.addEventListener('pointerdown', e => { pressed = !!e.target.closest?.('#channel-sidebar'); }, true);
    for (const kind of ['pointerup', 'pointercancel']) document.addEventListener(kind, () => {
        if (pressed) setTimeout(() => { pressed = false; soon(); });  // after the click
    }, true);
    /** Many changes at once draw once. */
    function soon() {
        if (pressed) return;
        waiting ||= requestAnimationFrame(() => {
            waiting = 0;
            if (pressed) return;
            window.Tags?.suggest();
            updateNeeds();
            if ($('channel-sidebar').classList.contains('hidden')) return;
            for (const kind of Object.keys(LISTS)) try { draw(kind); } catch (e) { console.error(e); }
        });
    }
    function add(kind) {
        if (kind !== 'skill') LISTS[kind].show();
        if (kind === 'skill') return window.Skills?.edit(null);
        if (kind === 'job') { if (board.openId) jobsBack(); if (!document.querySelector('#jobs-list .job-create-form')) showCreateJob(); }
        else Workspaces.create();
    }
    // Background windows may not get an animation frame until after they are shown again.
    function accessChanged() {
        if (document.hidden && !pressed) draw('workspace');
        else soon();
    }
    window.SideLists = { counted, draw: soon, add, accessChanged };
})();
