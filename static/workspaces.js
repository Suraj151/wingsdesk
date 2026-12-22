// Workspaces of a channel, at the top of the panel: a name everyone can tag with #, and this computer's folder behind it.
// The folder is chosen in the app's own dialog. The page shows its path, and sends only a token.
(function () {
    'use strict';
    const $ = id => document.getElementById(id);
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const button = (text, act, cls = 'review-plain') => { const b = el('button', cls, text); b.type = 'button'; b.onclick = act; return b; };
    let channel = '', chosen = null;
    const unfolded = new Set();

    async function ask(method, path = '', body) {
        const r = await fetch(`/api/workspaces${path}?channel=${encodeURIComponent(channel)}`, {
            method, cache: 'no-store', body: body && JSON.stringify(body),
            headers: { 'X-Session-Token': SESSION_TOKEN, ...(body && { 'Content-Type': 'application/json' }) } });
        const data = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(data.error || (typeof data.detail === 'string' && data.detail) || 'Workspaces are not available now. Try again.');
        return data;
    }

    const tag = c => '#' + (window.Shared?.label(c) ?? c);
    /** The workspaces of all the other channels. The list of the open channel works without them. */
    async function elsewhere(mine) {
        const r = await fetch('/api/workspaces/elsewhere?channel=' + encodeURIComponent(mine), { cache: 'no-store', headers: { 'X-Session-Token': SESSION_TOKEN } });
        return r.ok ? (await r.json()).workspaces : [];
    }

    /** Somebody answers a question or types a name in the list: drawing it again would throw that away. */
    const busy = () => !!$('workspace-list').querySelector('.workspace-removal, .workspace-manage input')
        || document.activeElement?.matches('#workspace-list :is(input:not([type=checkbox], [type=radio]), textarea, select)');
    let later = 0, drawn = null, elsewhereOf = { channel: null, rows: [] };
    /** After a change from elsewhere. It waits until the person is ready. */
    function refresh() {
        clearTimeout(later);
        return show('', true);
    }
    /** Draws the list when the panel opens, and again after a change. Nothing runs while the panel is closed. */
    async function show(problem = '', quiet = false) {
        const box = $('workspace-list'), mine = channel = activeChannel, typing = busy();
        let workspaces = [], others = elsewhereOf.channel === mine ? elsewhereOf.rows : null;
        if (drawn !== mine) { drawn = mine; keep(box); }     // never the cards of the channel before
        const coming = elsewhere(mine).catch(() => []).then(rows => (elsewhereOf = { channel: mine, rows }).rows);
        try { [{ workspaces }] = await Promise.all([ask('GET'), window.WorkspaceUse?.load(), window.TeamWork?.load()]); } catch (e) { problem ||= e.message; }
        if (mine !== activeChannel) return;
        // A slow host must not hold up what is here. Only a channel without its own waits: what it shows depends on the others.
        if (!workspaces.length) others = await coming;
        if (mine !== activeChannel) return;
        if (!problem) Tags.known(mine, workspaces);
        if (busy() && (quiet || !typing && !problem)) {  // also what was begun while this answer was on its way
            clearTimeout(later);
            const again = () => {
                if ($('changes-panel').classList.contains('hidden')) return;  // opening it draws it anew
                if (busy()) later = setTimeout(again, 500); else refresh();
            };
            later = setTimeout(again, 500);
            return;
        }
        const run = async act => {
            let wrong = '';
            channel = mine;
            try { await act(); } catch (e) { wrong = e.message; }
            await show(wrong);
        };
        const native = window.pywebview?.api?.choose_workspace_folder;
        // One card for each workspace: what it is, what can be done now, the team's part, and its folder last.
        const labels = new Map();
        const cards = workspaces.map(w => {
            const id = String(w.id), card = el('section', 'workspace' + (id === chosen ? ' active' : ''));
            const change = () => run(async () => {
                const got = await native();
                if (!got) return;
                await Busy.wait('Updating workspace…', ask('PUT', `/${encodeURIComponent(id)}/link`, { folder: got.pick }));
                window.WorkspaceTerminal?.forget(mine, id);
            });
            card.setAttribute('aria-label', `Workspace ${w.name}`);
            card.dataset.id = id;
            const head = el('div', 'workspace-head');
            head.append(title(w.name, mine, w.linked ? 'Yours' : ''), removal(w, run, card));
            card.append(head);
            const tools = el('div', 'workspace-row'), theirs = !w.linked && !!window.WorkspaceUse?.copies(id).length;
            if (w.linked) {
                tools.append(button('Open files', () => window.WorkspaceUse.own(w), 'review-main'));
                card.append(tools);
                if (!w.git) {
                    const off = el('p', 'workspace-off');
                    const start = button('Start change tracking', () => run(() => ask('POST', `/${encodeURIComponent(id)}/track`)), 'workspace-start');
                    off.append(start, el('span', '', ' to see what changed in a file. Your files stay as they are.'));
                    card.append(off);
                }
            } else if (!theirs) {
                card.append(el('p', 'review-dim', native ? 'Choose the project’s folder on this computer.' : 'To choose its folder, open WingsDesk’s own window.'));
                if (native) { tools.append(button('Choose folder…', change, 'review-main')); card.append(tools); }
            }
            card.append(...(window.WorkspaceUse?.rows(id) || []));
            if (w.linked) {
                // Rarely needed, so it is folded. It stays open when the list is drawn again.
                const more = el('details', 'workspace-more'), share = w.git ? window.TeamWork?.tools(w)[0] : null, foot = el('div', 'workspace-row workspace-folder');
                more.open = unfolded.has(id);
                more.ontoggle = () => { if (more.open) unfolded.add(id); else unfolded.delete(id); };
                // Its files and their changes are in the window. Here is what belongs to the whole folder: Git status and commit draft.
                const row = el('div', 'workspace-row');
                if (w.git && id !== chosen) row.append(button('View changes', () => view(id, w.name, w.link_id)));
                if (row.firstChild) more.append(row);
                if (share) {
                    row.append(share);
                    if (w.commits === false) { share.disabled = true; row.append(el('span', 'workspace-off', 'Make your first commit in this folder to share it.')); }
                    more.append(row);
                }
                const where = el('span', 'review-dim', 'Folder: ');
                where.append(el('strong', '', w.folder || 'on this computer'));
                if (w.link_id && !window.Shared?.is(mine)) labels.set(w.link_id, where);
                foot.append(where);
                if (native) foot.append(button('Change folder…', change));
                foot.append(button('Unlink', () => run(async () => { await Busy.wait('Updating workspace…', ask('DELETE', `/${encodeURIComponent(id)}/link`)); window.WorkspaceTerminal?.forget(mine, id); if (id === chosen) { chosen = null; Changes.workspace(null); } })));
                foot.append(manage(w, run));
                more.prepend(el('summary', '', 'More'));
                more.append(foot);
                card.append(more);
            } else {
                // A teammate's: what can be done with it stands beside their name. An own copy is added with "New workspace…", under the same name.
                const foot = el('div', 'workspace-row workspace-folder');
                foot.append(manage(w, run));
                if (!theirs || !w.kept) card.append(foot);
            }
            return card;
        });
        const far = (others || []).map(w => other(w, labels));
        // Keep local paths out of the workspace objects used by chat and sharing.
        const resolve = window.pywebview?.api?.workspace_paths;
        const place = labels => {
            if (!resolve || !labels.size) return;
            Promise.resolve(resolve([...labels.keys()])).then(paths => {
                for (const [token, label] of labels) {
                    if (paths?.[token]) label.append(el('span', 'workspace-local-path', paths[token]));
                }
            }).catch(() => {}); // Keep the folder name if the bridge is unavailable.
        };
        place(labels);
        const wrong = el('p', 'review-warn-text', problem);
        wrong.setAttribute('role', 'status');
        const add = !cards.length && !far.length || making ? form(native, run) : button('New workspace…', create, 'review-plain workspace-add');
        const at = box.contains(document.activeElement) && document.activeElement, home = at && at.closest('section')?.getAttribute('aria-label');
        keep(box, ...cards, ...(far.length && !cards.length ? [el('p', 'workspace-about', `No workspace in ${tag(mine)} yet. These belong to other channels:`)] : []), ...far, ...(cards.length || far.length ? [] : [el('p', 'workspace-about', 'A workspace is a project. Give it a name and a folder, then ask in the chat: “@claude show the changes in #helloworldapp”.')]), add, wrong);
        finder(mine, workspaces, others || []);
        if (workspaces.length) coming.then(rows => {
            if (!add.isConnected || JSON.stringify(rows) === JSON.stringify(others || [])) return;
            const held = document.activeElement, found = new Map(), cards = rows.map(w => other(w, found));
            if (held?.closest?.('.workspace-other')) return;    // the keyboard is on one of them: the next look has the news
            box.querySelectorAll('.workspace-other').forEach(c => c.remove());
            add.before(...cards);
            place(found);
            finder(mine, workspaces, rows);
        });
        if (at && !box.contains(document.activeElement)) {  // the keyboard stays where it was
            const same = [...box.querySelectorAll('button, input')].find(b => b.textContent === at.textContent && b.id === at.id && b.closest('section')?.getAttribute('aria-label') == home);
            same?.focus({ preventScroll: true });
        }
    }

    /** The list is drawn again under the search bar, which stays as it is and keeps the keyboard. */
    function keep(box, ...nodes) {
        const slot = $('workspace-find') || Object.assign(el('div'), { id: 'workspace-find', hidden: true });
        for (const child of [...box.children]) if (child !== slot) child.remove();
        if (slot.parentNode !== box) box.prepend(slot);
        box.append(...nodes);
    }
    /** The shared search bar (find-lists.js) over all workspaces. Those of channels hosted by someone else are not on
     *  this computer: while the list has any, or only a few cards, the list stays without the bar. */
    function finder(mine, own, others) {
        const all = [...own.map(w => ({ ...w, channel: mine })), ...others];
        const away = all.some(w => window.Shared?.is(w.channel) || window.Shared?.host(w.channel));
        window.FindLists?.attach($('workspace-find'), {
            collection: 'workspaces', key: 'all-workspaces', label: 'Search workspaces', placeholder: 'Search workspaces',
            listLabel: 'Workspaces found', noun: ['workspace', 'workspaces'], small: () => away || all.length <= 3, context: () => ({}),
            render(hit, row, { paint }) {
                const name = el('strong', 'fb-title');
                paint(name, hit.excerpt ?? hit.name, hit.highlights);
                row.append(name, el('small', 'fb-meta', [tag(hit.channel), hit.linked ? 'Folder: ' + (hit.folder || 'on this computer') : 'No folder yet'].join(' · ')));
            },
            onOpen: hit => go({ id: hit.id, channel: hit.channel }),
        });
    }

    /** The name, and the channel it belongs to. */
    function title(name, where, whose) {
        const box = el('div', 'workspace-title');
        box.append(el('h3', '', name), el('span', 'workspace-channel', tag(where)), ...(whose ? [el('span', 'workspace-may', whose)] : []));
        return box;
    }
    /** A workspace of another channel. What is done with it happens in that channel: its agents and members are there. */
    function other(w, labels) {
        const card = el('section', 'workspace workspace-other'), head = el('div', 'workspace-head'), tools = el('div', 'workspace-row');
        card.setAttribute('aria-label', `Workspace ${w.name} in ${tag(w.channel)}`);
        head.append(title(w.name, w.channel));
        if (w.linked) tools.append(button('Open files', () => go(w, true), 'review-main'));
        tools.append(button(`Open in ${tag(w.channel)}`, () => go(w)));
        card.append(head, tools);
        if (w.linked) {
            const where = el('span', 'review-dim', 'Folder: ');
            where.append(el('strong', '', w.folder || 'on this computer'));
            if (w.link_id && !window.Shared?.is(w.channel)) labels.set(w.link_id, where);
            card.append(where);
        }
        return card;
    }
    async function go(w, files) {
        switchChannel(w.channel);
        if (activeChannel !== w.channel) return;    // something unsaved is open, and they stay with it
        if (files) return window.WorkspaceUse.own(w);
        PageStart['changes-panel'].show();
        await show();
        const card = [...$('workspace-list').children].find(c => c.dataset.id === String(w.id));
        card?.scrollIntoView({ block: 'nearest' });
        card?.querySelector('button:not(.workspace-x)')?.focus({ preventScroll: true });
    }

    const everyone = () => window.Shared?.is(activeChannel) || window.Shared?.host(activeChannel);
    /** The cross in the card's corner takes the workspace out of the list. It asks first, below the name. */
    function removal(w, run, card) {
        const x = button('×', () => {
            const yes = button('Remove', () => run(async () => {
                const origin = channel;
                await Busy.wait('Updating workspace…', ask('DELETE', `/${encodeURIComponent(w.id)}`));
                window.WorkspaceTerminal?.forget(origin, w.id);
                if (String(w.id) === chosen) { chosen = null; Changes.workspace(null); }
            }), 'review-main');
            const sure = el('div', 'workspace-row workspace-removal'), back = () => { sure.remove(); x.disabled = false; x.focus(); }, keep = button('Keep', back);
            sure.append(el('span', 'workspace-sure', `Remove the workspace ${w.name} ${everyone() ? 'from this channel, for everyone' : 'from the list'}? The folder and all its files stay. An agent that is working in the folder goes on.`), yes, keep);
            sure.onkeydown = e => { if (e.key === 'Escape') { e.stopPropagation(); back(); } };
            x.disabled = true;
            card.querySelector('.workspace-head').after(sure);
            keep.focus();
        }, 'workspace-x');
        x.setAttribute('aria-label', `Remove workspace ${w.name}`);
        x.title = w.kept ? 'Someone else still uses it. Only the channel’s host can remove it.' : 'Remove workspace. The folder and its files stay.';
        x.disabled = !!w.kept;
        return x;
    }

    /** Rename…: the question stands in the same place. The files are never touched. */
    function manage(w, run) {
        const part = el('span', 'workspace-manage'), put = (...parts) => { part.replaceChildren(...parts); };
        const path = `/${encodeURIComponent(w.id)}`;
        const start = () => {
            const again = button('Rename…', rename);
            again.disabled = !!w.kept;
            put(again, ...(w.kept ? [el('span', 'review-dim', 'Someone else still uses it. Only the channel’s host can rename or remove it.')] : []));
        };
        const rename = () => {
            const name = el('input'), save = button('Save', () => run(() => ask('PATCH', path, { name: name.value.trim().replace(/\s+/g, '-') })), 'review-main');
            name.value = w.name;
            name.maxLength = 40;
            name.setAttribute('aria-label', `New name for ${w.name}`);
            name.oninput = () => { save.disabled = !name.value.trim() || name.value.trim() === w.name; };
            name.onkeydown = e => { if (e.key === 'Enter' && !save.disabled) save.click(); if (e.key === 'Escape') { e.stopPropagation(); start(); } };
            name.oninput();
            put(name, save, button('Cancel', start));
            name.focus();
            name.select();
        };
        start();
        return part;
    }

    // A new workspace needs both: a name, and a folder of this computer. What was filled in stays until it is created.
    let making = false, draft = { name: '', folder: null };
    function form(native, run) {
        const form = el('form', 'workspace-new'), name = el('input'), label = el('label', '', 'Name'), create = button('Create', null, 'review-main');
        const where = el('div', 'workspace-row'), path = el('span', 'workspace-picked', draft.folder?.path || draft.folder?.name || 'No folder chosen'), foot = el('div', 'workspace-row');
        const note = el('p', 'review-dim');
        note.setAttribute('role', 'status');
        const ready = () => {
            create.disabled = !draft.name.trim() || !!native && !draft.folder;
            const label = draft.name.trim().replace(/\s+/g, '-'), same = window.tagWorkspaces().find(w => !w.linked && w.name.toLowerCase() === label.toLowerCase());
            note.hidden = !same || !window.WorkspaceUse?.copies(same.id).length;
            note.textContent = note.hidden ? '' : `Yours is listed as ${window.Shared?.me() || username}/${same.name}.`;
        };
        name.maxLength = 60;
        name.id = 'workspace-name';
        name.value = draft.name;
        name.placeholder = 'For example helloworldapp';
        name.oninput = () => { draft.name = name.value; ready(); };
        label.htmlFor = name.id;
        create.type = 'submit';
        where.append(path);
        if (native) where.append(button(draft.folder ? 'Change…' : 'Choose folder…', async () => {
            const got = await native();
            if (!got) return;
            draft.folder = got;
            show();
        }));
        else path.textContent = 'To choose a folder, open WingsDesk’s own window.';
        if (making) foot.append(button('Cancel', () => { making = false; draft = { name: '', folder: null }; show(); }));
        foot.append(create);
        form.append(el('h3', '', 'New workspace'), label, name, note, el('span', 'workspace-label', 'Folder'), where, foot);
        form.onsubmit = e => {
            e.preventDefault();
            if (create.disabled) return;
            create.disabled = true;
            run(async () => {
                await Busy.wait('Updating workspace…', ask('POST', '', { name: draft.name.trim().replace(/\s+/g, '-'), ...(draft.folder && { folder: draft.folder.pick }) }));
                draft = { name: '', folder: null };
                making = false;
            });
        };
        ready();
        return form;
    }

    const toChat = (words, space) => Tags.compose(words, space);

    function view(id, name, linkId) {
        chosen = id;
        Changes.workspace({ id, channel, name, linkId });
        show();
    }
    function hide() {
        chosen = null;
        Changes.workspace(null);
        show();
    }
    /** From a # tag in a message. */
    async function open(id) {
        chosen = String(id);
        if ($('changes-panel').classList.contains('hidden')) Changes.toggle(true); else show();
        channel = activeChannel;
        const w = await ask('GET').then(r => r.workspaces.find(w => String(w.id) === chosen), () => null);
        if (w?.linked) Changes.workspace({ id: chosen, channel, name: w.name, linkId: w.link_id });
    }
    /** Another channel has its own workspaces. */
    function switched() {
        window.WorkspaceUse?.load();
        window.TeamWork?.load();
        if ($('changes-panel').classList.contains('hidden') || channel === activeChannel) return;
        if (chosen || Changes._state.space?.job) { chosen = null; Changes.workspace(null); }
        show();
    }
    /** The form for a new one, from the left panel. */
    async function create() { making = true; await show(); $('workspace-name')?.focus(); }
    (window.PageStart ||= {})['changes-panel'] = {
        at: () => !chosen && !making && !Changes._state.space,
        /** The list. What was typed for a new workspace comes back with its form. */
        show() {
            chosen = null;
            making = false;
            Changes.workspace(null);
            if ($('changes-panel').classList.contains('hidden')) Changes.toggle(true); else show();
        },
    };
    let farther = 0;
    const far = () => { clearTimeout(farther); farther = setTimeout(() => { if (!$('changes-panel').classList.contains('hidden')) refresh(); }, 250); };
    let known = '';
    /** The channels, whenever they are drawn: one that was deleted, renamed or left changes the cards. */
    const channels = names => { if (known !== (known = names.join('\n'))) far(); };
    window.Workspaces = { current: () => chosen, show, refresh, far, channels, open, hide, toChat, create, channel: switched };
})();
