// Workspaces of a channel, at the top of the panel: a name everyone can tag with #, and this computer's folder behind it.
// The folder is chosen in the app's own dialog. The page gets its name and a token, never a path.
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

    async function ask(method, path = '', body) {
        const r = await fetch(`/api/workspaces${path}?channel=${encodeURIComponent(channel)}`, {
            method, cache: 'no-store', body: body && JSON.stringify(body),
            headers: { 'X-Session-Token': SESSION_TOKEN, ...(body && { 'Content-Type': 'application/json' }) } });
        const data = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(data.error || (typeof data.detail === 'string' && data.detail) || 'Workspaces are not available now. Try again.');
        return data;
    }

    /** Somebody answers a question or types a name in the list: drawing it again would throw that away. */
    const busy = () => !!$('workspace-list').querySelector('.workspace-removal, .workspace-manage input')
        || document.activeElement?.matches('#workspace-list :is(input:not([type=checkbox], [type=radio]), textarea, select)');
    let later = 0;
    /** After a change from elsewhere. It waits until the person is ready. */
    function refresh() {
        clearTimeout(later);
        return show('', true);
    }
    /** Draws the list when the panel opens, and again after a change. Nothing runs while the panel is closed. */
    async function show(problem = '', quiet = false) {
        const box = $('workspace-list'), mine = channel = activeChannel;
        let workspaces = [];
        try { [{ workspaces }] = await Promise.all([ask('GET'), window.WorkspaceUse?.load(), window.TeamWork?.load()]); } catch (e) { problem ||= e.message; }
        if (mine !== activeChannel) return;
        if (!problem) Tags.known(mine, workspaces);
        if (quiet && busy()) {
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
            const change = () => run(async () => { const got = await native(); if (got) await ask('PUT', `/${encodeURIComponent(id)}/link`, { folder: got.pick }); });
            card.setAttribute('aria-label', `Workspace ${w.name}`);
            const head = el('div', 'workspace-head');
            head.append(el('h3', '', w.name), removal(w, run, card));
            card.append(head);
            const tools = el('div', 'workspace-row');
            if (w.linked) {
                // Its changes already stand there: nothing to open.
                if (id !== chosen || !w.git) tools.append(button('View changes', () => view(id, w.name), w.git ? 'review-main' : 'review-plain'));
                tools.append(...(window.TeamWork?.tools(w) || []));
                if (tools.firstChild) card.append(tools);
                // What can't be used yet stays in sight, grey, and the missing step stands beside it.
                const share = tools.querySelector('[data-needs=commit]');
                if (!w.git) {
                    for (const b of [...tools.children]) { if (b === tools.firstChild || b === share) b.disabled = true; else b.remove(); }
                    const off = el('p', 'workspace-off');
                    const start = button('Start change tracking', () => run(() => ask('POST', `/${encodeURIComponent(id)}/track`)), 'workspace-start');
                    off.append(start, el('span', '', ` to enable ${share ? 'these' : 'View changes'}. Your files stay as they are.`));
                    card.append(off);
                } else if (share && w.commits === false) {
                    share.disabled = true;
                    card.append(el('p', 'workspace-off', 'Make your first commit in this folder to share it.'));
                }
            } else {
                card.append(el('p', 'review-dim', native ? 'Choose the project’s folder on this computer.' : 'To choose its folder, open WingsDesk’s own window.'));
                if (native) { tools.append(button('Choose folder…', change, 'review-main')); card.append(tools); }
            }
            if (w.linked) card.append(questions(w));
            card.append(...(window.WorkspaceUse?.rows(id) || []), ...(window.TeamWork?.rows(w) || []));
            if (w.linked) {
                const foot = el('div', 'workspace-row workspace-folder');
                const where = el('span', 'review-dim', 'Folder: ');
                where.append(el('strong', '', w.folder || 'on this computer'));
                if (w.link_id && !window.Shared?.is(mine)) labels.set(w.link_id, where);
                foot.append(where);
                if (native) foot.append(button('Change folder…', change));
                foot.append(button('Unlink', () => run(async () => { await ask('DELETE', `/${encodeURIComponent(id)}/link`); if (id === chosen) { chosen = null; Changes.workspace(null); } })));
                foot.append(manage(w, run));
                card.append(foot);
            } else {
                const foot = el('div', 'workspace-row workspace-folder');
                foot.append(manage(w, run));
                card.append(foot);
            }
            return card;
        });
        // Keep local paths out of the workspace objects used by chat and sharing.
        const resolve = window.pywebview?.api?.workspace_paths;
        if (resolve && labels.size) {
            Promise.resolve(resolve([...labels.keys()])).then(paths => {
                for (const [token, label] of labels) {
                    if (paths?.[token]) label.append(el('span', 'workspace-local-path', paths[token]));
                }
            }).catch(() => {}); // Keep the folder name if the bridge is unavailable.
        }
        const wrong = el('p', 'review-warn-text', problem);
        wrong.setAttribute('role', 'status');
        const add = !cards.length || making ? form(native, run) : button('New workspace…', () => { making = true; show().then(() => $('workspace-name').focus()); }, 'review-plain workspace-add');
        const at = box.contains(document.activeElement) && document.activeElement, home = at && at.closest('section')?.getAttribute('aria-label');
        box.replaceChildren(...cards, ...(cards.length ? [] : [el('p', 'workspace-about', 'A workspace is a project. Give it a name and a folder, then ask in the chat: “@claude show the changes in #helloworldapp”.')]), add, wrong);
        if (at && !box.contains(document.activeElement)) {  // the keyboard stays where it was
            const same = [...box.querySelectorAll('button, input')].find(b => b.textContent === at.textContent && b.id === at.id && b.closest('section')?.getAttribute('aria-label') == home);
            same?.focus({ preventScroll: true });
        }
    }

    const everyone = () => window.Shared?.is(activeChannel) || window.Shared?.host(activeChannel);
    /** The cross in the card's corner takes the workspace out of the list. It asks first, below the name. */
    function removal(w, run, card) {
        const x = button('×', () => {
            const yes = button('Remove', () => run(async () => {
                await ask('DELETE', `/${encodeURIComponent(w.id)}`);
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
        const where = el('div', 'workspace-row'), path = el('span', 'workspace-picked', draft.folder?.name || 'No folder chosen'), foot = el('div', 'workspace-row');
        const ready = () => { create.disabled = !draft.name.trim() || !!native && !draft.folder; };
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
        form.append(el('h3', '', 'New workspace'), label, name, el('span', 'workspace-label', 'Folder'), where, foot);
        form.onsubmit = e => {
            e.preventDefault();
            if (create.disabled) return;
            create.disabled = true;
            run(async () => {
                await ask('POST', '', { name: draft.name.trim().replace(/\s+/g, '-'), ...(draft.folder && { folder: draft.folder.pick }) });
                draft = { name: '', folder: null };
                making = false;
            });
        };
        ready();
        return form;
    }

    /** Ready questions for an agent. A click writes one into the message box, where it is read, changed and sent. */
    function questions(w) {
        const box = el('div', 'workspace-ask'), row = el('div', 'workspace-row');
        const add = (text, words) => row.append(button(text, () => toChat(words, w)));
        if (w.git) {
            add('Show me the changes', 'show me the changes in {w} and explain them');
            add('Review the changes', 'review the changes in {w} and tell me what could break');
        }
        add('Explain a file', 'explain the file [type its name] in {w}');
        box.append(el('strong', '', 'Ask an agent'), row, el('span', 'review-dim', 'A click writes the question into the message box. You send it.'));
        return box;
    }
    const toChat = (words, space) => Tags.compose(words, space);

    function view(id, name) {
        chosen = id;
        Changes.workspace({ id, channel, name });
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
        if (w?.linked) Changes.workspace({ id: chosen, channel, name: w.name });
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
    window.Workspaces = { current: () => chosen, show, refresh, open, hide, toChat, create, channel: switched };
})();
