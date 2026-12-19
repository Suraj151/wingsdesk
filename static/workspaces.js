// Workspaces of a channel, at the top of the panel: a name everyone can tag with #, and this computer's folder behind it.
// The folder is chosen in the app's own dialog. The page never gets a path.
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

    /** Draws the list when the panel opens, and again after a change. Nothing runs while the panel is closed. */
    async function show(problem = '') {
        const box = $('workspace-list'), mine = channel = activeChannel;
        let workspaces = [];
        try { [{ workspaces }] = await Promise.all([ask('GET'), window.WorkspaceUse?.load(), window.TeamWork?.load()]); } catch (e) { problem ||= e.message; }
        if (mine !== activeChannel) return;
        const run = async act => {
            let wrong = '';
            channel = mine;
            try { await act(); } catch (e) { wrong = e.message; }
            Tags.load(mine);
            await show(wrong);
        };
        const native = window.pywebview?.api?.choose_changes_folder;
        const rows = workspaces.map(w => {
            const id = String(w.id), row = el('div', 'workspace' + (id === chosen ? ' active' : '')), words = el('div', 'review-words');
            words.append(el('strong', '', w.name));
            if (!w.linked) words.append(el('span', 'review-dim', 'No folder on this computer yet'));
            row.append(words);
            if (w.linked) row.append(button('View changes', () => view(id, w.name)));
            if (native) row.append(button(w.linked ? 'Change folder…' : 'Choose folder…', () => run(() => native(w.link_id)), w.linked ? 'review-plain' : 'review-main'));
            if (w.linked) row.append(button('Unlink', () => run(async () => { await ask('DELETE', `/${encodeURIComponent(id)}/link`); if (id === chosen) { chosen = null; Changes.workspace(null); } })));
            const all = el('div');
            all.append(row, ...(window.WorkspaceUse?.rows(id) || []), ...(window.TeamWork?.rows(w) || []));
            return all;
        });
        const form = el('form', 'review-ask'), name = el('input'), add = button('Add', null), wrong = el('p', 'review-warn-text', problem);
        name.maxLength = 60;
        name.placeholder = 'New workspace, for example simulator';
        name.setAttribute('aria-label', 'Name of the new workspace');
        add.type = 'submit';
        wrong.setAttribute('role', 'status');
        form.append(name, add);
        form.onsubmit = e => {
            e.preventDefault();
            const value = name.value.trim().replace(/\s+/g, '-');
            if (value) run(async () => { await ask('POST', '', { name: value }); name.value = ''; }); else name.focus();
        };
        const typed = box.querySelector('input');  // keep a name being typed
        if (typed?.value) name.value = typed.value;
        box.replaceChildren(...rows, ...(rows.length ? [] : [el('p', 'review-dim', 'A workspace is a project. Name it, choose its folder, and tag it in the chat: “@claude show the changes in #simulator”.')]), form, wrong);
    }

    function view(id, name) {
        chosen = id;
        Changes.workspace({ id, channel, name });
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
        if (chosen) { chosen = null; Changes.workspace(null); }
        show();
    }
    window.Workspaces = { show, open, channel: switched };
})();
