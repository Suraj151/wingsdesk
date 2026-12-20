// Working in another member's copy of a workspace: ask, choose what is allowed, read, suggest, accept.
// The owner's own app decides and writes. This file only shows and asks. Everything from others is shown as text.
(function () {
    'use strict';
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const button = (text, act, cls = 'review-plain') => { const b = el('button', cls, text); b.type = 'button'; b.onclick = act; return b; };
    const CHOICES = {
        read: ['Read only', 'Look at the files. Nothing can be changed.', { read: true, review: 'before' }],
        suggest: ['Suggest edits', 'You see each change first. Nothing is written until you accept it.', { read: true, create: true, modify: true, review: 'before' }],
        later: ['Edit and review later', 'Changes are written straight away. You check them all at the end and can undo them. Deleting files is off.', { read: true, create: true, modify: true, review: 'end' }],
        full: ['Full access', 'Like “Edit and review later”, and files can be deleted too.', { read: true, create: true, modify: true, delete: true, review: 'full' }],
    };
    const TICKS = { read: 'Read files', create: 'Create files', modify: 'Change files', delete: 'Delete files' };
    let data = { workspaces: [] }, channel = '', asked = '';  // asked: the channel, and whether it was known as shared then

    async function ask(path, body) {
        const r = await fetch('/api/workspace-use' + path, { method: body ? 'POST' : 'GET', cache: 'no-store', body: body && JSON.stringify(body),
            headers: { 'X-Session-Token': SESSION_TOKEN, ...(body && { 'Content-Type': 'application/json' }) } }).catch(() => { throw new Error('WingsDesk can’t be reached. Check that it is running, then try again.'); });
        const got = await r.json().catch(() => ({}));
        if (!r.ok) throw Object.assign(new Error((typeof got.detail === 'string' && got.detail) || 'Not possible now. Try again.'), { status: r.status });
        return got;
    }
    const shared = () => window.Shared?.is(activeChannel) || window.Shared?.host(activeChannel);

    let soon = 0, again = 0, turns = 0;
    /** What waits for this person, and everyone's copies. Asked for when something changed, never on a timer. */
    async function load() {
        const mine = activeChannel, turn = ++turns;  // an older answer must not replace a newer one
        asked = `${mine}|${!!shared()}`;
        if (!shared()) { data = { workspaces: [] }; channel = mine; return bar(); }
        try {
            const got = await ask('?channel=' + encodeURIComponent(mine));
            if (mine !== activeChannel || turn !== turns) return;
            data = got;
            channel = mine;
            checkReader?.();
        } catch (e) {
            if (mine !== activeChannel || turn !== turns) return;
            if (channel !== mine) data = { workspaces: [] };
            // Too many requests this minute: look again soon, or an old answer would stay on the screen.
            if (e.status === 429) { clearTimeout(again); again = setTimeout(() => changed(mine), 3000); }
        }
        bar();
    }
    const closed = () => document.getElementById('changes-panel').classList.contains('hidden');
    /** Several changes at once are one look. */
    function came(which, wait = 250) {
        if (which !== activeChannel) return;
        clearTimeout(soon);
        soon = setTimeout(() => { if (which === activeChannel) { if (closed()) Tags.load(which); changed(which); } }, wait);
    }
    async function changed(which) {
        if (which !== activeChannel) return;
        if (!closed()) await Workspaces.refresh();  // loads as well
        else await load();
    }

    const nameOf = rights => {
        const same = r => Object.keys(TICKS).every(k => !!rights[k] === !!r[k]) && rights.review === r.review;
        return Object.values(CHOICES).find(c => same(c[2]))?.[0] || 'Custom access';
    };
    function sentence(who, what, r) {
        const can = [r.read && 'read', r.create && 'create', r.modify && 'change', r.delete && 'delete'].filter(Boolean);
        if (!can.length) return `${who} can’t do anything in ${what}. Select at least one.`;
        const list = can.length > 1 ? can.slice(0, -1).join(', ') + ' and ' + can.at(-1) : can[0];
        const writes = r.create || r.modify || r.delete;
        return `${who} can ${list} files in ${what}.` + (!writes ? ' Nothing can be changed.' : r.review === 'before' ? ' You accept each change before it is written.' : ' Changes are written straight away, and you can review and undo them afterwards.')
            + (writes && !r.delete ? ' Files can’t be deleted.' : '');
    }

    // --- The line above the message box: a request or a suggestion that waits for this person ---

    let shown = '';
    function bar() {
        const box = document.getElementById('workspace-asks'), lines = [];
        // The same questions stay as they are: a click on a button that is just being replaced would be lost.
        const now = JSON.stringify([channel, data.workspaces.filter(w => w.asks.length || w.requests.length)]);
        if (now === shown) return window.SideLists?.draw();
        shown = now;
        for (const w of data.workspaces) {
            for (const a of w.asks) {
                const words = el('div', 'agent-request-words');
                words.append(el('strong', '', `${a.name} wants to use your workspace ${w.name}`), note(a.note || 'You choose what is allowed.'));
                lines.push([words, button('Choose access…', () => allow(w, a.member, a.name), 'review-main'), button('Decline', e => act(e, () => ask('/answer', { channel, workspace: w.id, member: a.member, rights: null })))]);
            }
            for (const r of w.requests) {
                const words = el('div', 'agent-request-words');
                words.append(el('strong', '', `${r.name} suggests a change to ${w.name}`), note(r.note || count(r.files)));
                lines.push([words, button('Look at it', () => suggestion(w, r), 'review-main')]);
            }
        }
        box.replaceChildren(...lines.map(parts => { const line = el('div', 'agent-request'); line.append(...parts); return line; }));
        box.hidden = !lines.length;
        window.SideLists?.draw();
    }
    const note = text => { const e = el('span', '', text); e.title = text; return e; };
    const count = files => files.length === 1 ? '1 file' : `${files.length} files`;
    async function act(e, work, done) {
        const b = e?.currentTarget;
        if (b) b.disabled = true;
        try { await work(); done?.(); await changed(activeChannel); } catch (error) { showToast(error.message, 'error'); } finally { if (b) b.disabled = false; }
    }

    // --- In the Workspaces panel ---

    /** What belongs under one workspace: who may use this copy, and the other members' copies. */
    function rows(id) {
        const w = channel === activeChannel && data.workspaces.find(w => w.id === id), out = [];
        if (!w) return out;
        for (const g of w.grants) {
            const open = w.history.some(h => h.member === g.member && !h.undone && h.open?.length), row = line(`${g.name} may use your copy`, nameOf(g));
            if (open) row.append(button('Review changes', () => later(w, g.member, g.name), 'review-main'));
            row.append(button('Change…', () => allow(w, g.member, g.name, g)), button('Remove access', e => act(e, () => ask('/answer', { channel, workspace: w.id, member: g.member, rights: null }), () => showToast(`${g.name} can’t use ${w.name} any more.`, 'success'))));
            out.push(row);
        }
        for (const c of w.copies) {
            const row = line(`${c.name}/${w.name}`, { waiting: `Waiting for ${c.name}`, declined: `${c.name} said no`, allowed: c.rights && nameOf(c.rights) }[c.state] || `${c.name}’s copy`);
            if (c.state === 'allowed' && c.rights?.read) row.append(button('Open files', () => files(w, c), 'review-main'));
            if (c.state === 'none' || c.state === 'declined') row.append(button('Ask to use', e => act(e, () => ask('/ask', { channel, workspace: w.id, owner: c.member }), () => showToast(`${c.name} gets your request.`, 'success'))));
            out.push(row);
        }
        for (const s of w.sent.slice(0, 3)) out.push(line(`Your change to ${s.owner}/${w.name}: ${s.paths.join(', ')}`,
            { waiting: 'Waiting for an answer', applied: 'Written', declined: 'Not accepted' }[s.state] + (s.reason ? `: ${s.reason}` : '')));
        return out;
    }
    function line(title, text) {
        const row = el('div', 'workspace-use'), words = el('div', 'review-words');
        words.append(el('strong', '', title), el('span', 'review-dim', text));
        row.append(words);
        return row;
    }

    function dialog(title, over) {
        const d = el('dialog', 'review-share'), h = el('h2', '', title);
        h.id = 'workspace-use-title';
        d.setAttribute('aria-labelledby', h.id);
        d.append(h);
        d.addEventListener('close', () => d.remove());
        (over || document.body).append(d);
        return d;
    }

    // --- The owner chooses what is allowed ---

    function allow(w, member, name, now) {
        const d = dialog(`What may ${name} do in ${w.name}?`), list = el('div', 'review-share-files'), say = el('p', 'workspace-say'), wrong = el('p', 'review-warn-text');
        const radios = {}, ticks = {};
        wrong.setAttribute('role', 'status');
        say.setAttribute('aria-live', 'polite');
        for (const [key, [title, words]] of Object.entries(CHOICES)) {
            const row = el('label', 'review-share-file'), box = radios[key] = el('input'), texts = el('span');
            box.type = 'radio';
            box.name = 'workspace-access';
            box.onchange = () => { for (const k in ticks) ticks[k].checked = !!CHOICES[key][2][k]; before.checked = CHOICES[key][2].review === 'before'; update(); };
            texts.append(el('span', 'review-item-title', title), el('span', 'review-dim workspace-why', words));
            row.append(box, texts);
            list.append(row);
        }
        const more = el('details', 'workspace-more'), before = el('input'), extra = el('input');
        more.append(el('summary', '', 'Customize'));
        const tick = (box, text) => { const row = el('label', 'review-share-file'); box.type = 'checkbox'; box.onchange = () => { pick(); update(); }; row.append(box, el('span', '', text)); more.append(row); };
        for (const k in TICKS) tick(ticks[k] = el('input'), TICKS[k]);
        tick(before, 'Ask me before every change');
        const label = el('label', 'workspace-extra', 'Hidden files to open anyway, for example .env.example');
        label.append(extra);
        more.append(label);
        const warn = el('label', 'workspace-danger'), sure = el('input');
        sure.type = 'checkbox';
        sure.onchange = () => update();
        warn.append(sure, el('span', '', `I trust ${name}. ${name} and ${name}’s agents can change and delete any file in ${w.name} without asking me.`));
        const rights = () => {
            const r = { review: before.checked ? 'before' : 'end', exceptions: extra.value.split(',').map(p => p.trim()).filter(Boolean) };
            for (const k in ticks) r[k] = ticks[k].checked;
            if (r.review === 'end' && Object.keys(TICKS).every(k => r[k])) r.review = 'full';
            return r;
        };
        function pick() {
            const name = nameOf(rights());
            for (const k in radios) radios[k].checked = CHOICES[k][0] === name;
        }
        function update() {
            const r = rights();
            say.textContent = sentence(name, w.name, r) + (r.read ? ` What ${name}’s agents read can go to their AI service.` : '');
            warn.hidden = r.review !== 'full';
            ok.disabled = !Object.keys(TICKS).some(k => r[k]) || !warn.hidden && !sure.checked;
        }
        const ok = button(now ? 'Save' : 'Allow', async () => {
            ok.disabled = true;
            try {
                await ask('/answer', { channel, workspace: w.id, member, rights: rights(), ack_full: sure.checked });
                d.close();
                showToast(`${name} can use ${w.name}: ${nameOf(rights())}.`, 'success');
                changed(activeChannel);
            } catch (e) { wrong.textContent = e.message; update(); }
        }, 'review-main');
        const foot = el('div', 'review-share-row');
        foot.append(el('span', 'review-words'), button('Cancel', () => d.close()), ok);
        d.append(list, more, say, warn, wrong, foot);
        const start = now || CHOICES.suggest[2];
        for (const k in ticks) ticks[k].checked = !!start[k];
        before.checked = start.review === 'before';
        extra.value = (start.exceptions || []).join(', ');
        pick();
        update();
        d.showModal();
    }

    // --- One window for a suggestion, and for everything that was changed since the last look ---

    function look(w, name, files, title, words, action, why = '') {
        const steps = files.map(f => ({ title: f.path.split('/').at(-1), note: f.note || why || 'No explanation was given.', path: f.path, agent: f.agent || name, state: 'matched', rows: (f.edits || []).map(e => e.row) }));
        Reviews.display({ id: '', title, problem: '', fix: words, agent: files.find(f => f.agent)?.agent || name, created: Date.now() / 1000, tests: [], questions: [], outdated: false, truncated: false, steps,
            files: files.map(f => ({ ...f, edits: (f.edits || []).map(e => ({ ...e, explained: true })) })) },
        { file: async path => ({ ...files.find(f => f.path === path), steps: steps.filter(s => s.path === path) }), main: true, shared: true, action, note: `From ${name}${files.find(f => f.agent) ? `’s agent @${files.find(f => f.agent).agent}` : ''}, for your copy of ${w.name}.` });
    }
    function choose(files, title, words, yes, no, send, reason) {
        const d = dialog(title, document.querySelector('.review-dialog')), list = el('div', 'review-share-files'), wrong = el('p', 'review-warn-text'), why = el('input');
        wrong.setAttribute('role', 'status');
        const boxes = files.map(f => {
            const row = el('label', 'review-share-file'), box = el('input');
            box.type = 'checkbox';
            box.value = f.path;
            box.checked = true;
            box.onchange = update;
            row.append(box, el('span', 'review-item-title', f.path), el('span', 'review-dim', { added: 'new', deleted: 'deleted' }[f.status] || 'changed'));
            list.append(row);
            return box;
        });
        const ok = button('', async () => {
            ok.disabled = true;
            try {
                await send(boxes.filter(b => b.checked).map(b => b.value), boxes.filter(b => !b.checked).map(b => b.value), why.value);
                document.querySelector('.review-dialog')?.close();
                changed(activeChannel);
            } catch (e) { wrong.textContent = e.message; update(); }
        }, 'review-main');
        function update() {
            const on = boxes.filter(b => b.checked).length;
            ok.disabled = false;
            ok.textContent = on === boxes.length ? yes : on ? `${yes.split(' ')[0]} ${on}, ${no.toLowerCase()} ${boxes.length - on}` : `${no} all`;
        }
        const foot = el('div', 'review-share-row');
        foot.append(el('span', 'review-words'), button('Cancel', () => d.close()), ok);
        d.append(el('p', '', words), list);
        if (reason) {
            const label = el('label', 'workspace-extra', 'Answer (optional)');
            why.maxLength = 1000;
            label.append(why);
            d.append(label);
        }
        d.append(wrong, foot);
        update();
        d.showModal();
        ok.focus();
    }
    function suggestion(w, r) {
        look(w, r.name, r.files, r.note || `A change to ${w.name}`, `${r.name} suggests this. Nothing is written yet.`, ['Accept or decline…', () =>
            choose(r.files, 'Accept this change?', 'The selected files are written to your folder. The others stay as they are.', 'Accept all', 'Decline',
                (on, off, reason) => ask('/decide', { channel, workspace: w.id, request: r.id, paths: on, reason }), true)], r.note);
    }
    async function later(w, member, name) {
        let r;
        try { r = await ask('/review', { channel, workspace: w.id, member }); } catch (e) { showToast(e.message, 'error'); return; }
        if (!r.files.length) { showToast('Nothing is left to review.'); changed(activeChannel); return; }
        look(w, name, r.files, `What ${name} changed in ${w.name}`, 'These changes are already in your folder.', ['Keep or undo…', () =>
            choose(r.files, 'Keep these changes?', 'The selected files stay as they are now. The others go back to how they were before.', 'Keep all', 'Undo',
                (on, off) => ask('/close', { channel, workspace: w.id, member, keep: on, undo: off, revision: r.revision }))]);
    }

    // --- Reading another member's files, and changing one by hand ---

    let opening = false, checkReader = null;
    // An open editor describes a particular grant. A changed review mode can even
    // turn a suggestion into a direct write, so the old controls must retire.
    function sameGrant(origin, w, c) {
        const copy = data.workspaces.find(item => item.id === w.id)?.copies.find(item => item.member === c.member);
        return origin === channel && origin === activeChannel && copy?.state === 'allowed'
            && JSON.stringify(copy.rights) === JSON.stringify(c.rights);
    }
    async function files(w, c) {
        if (opening) return;
        opening = true;
        const origin = activeChannel;
        let all;
        const list_ = () => ask('/files', { channel: origin, workspace: w.id, owner: c.member, folder: '' });
        try { ({ files: all } = await list_()); } catch (e) { showToast(e.message, 'error'); return; } finally { opening = false; }
        if (!sameGrant(origin, w, c)) return;
        const d = el('dialog', 'review-dialog'), head = el('div', 'review-head'), body = el('div', 'review-body'), side = el('nav', 'review-side'), main = el('section', 'workspace-file');
        const title = el('h2', '', `${c.name}/${w.name}`), words = el('div', 'review-words'), find = el('input', 'workspace-find'), list = el('div');
        const writes = c.rights.create || c.rights.modify || c.rights.delete;
        title.id = 'workspace-files-title';
        d.setAttribute('aria-labelledby', title.id);
        words.append(title, el('p', 'review-sentence', sentence('You', `${c.name}’s copy`, c.rights).replace(/ You accept.*?written\./, ` ${c.name} accepts each change before it is written.`).replace(/ Changes are written.*?afterwards\./, ' Your changes are written straight away.')));
        const leave = words => !opened?.changed() || confirm(words);
        const x = button('×', () => { if (leave('Close without sending your change?')) d.close(); }, 'review-x');
        x.setAttribute('aria-label', 'Close');
        head.append(words, x);
        find.placeholder = 'Find a file';
        find.setAttribute('aria-label', 'Find a file');
        find.oninput = draw;
        side.setAttribute('aria-label', 'Files');
        side.append(find, ...(c.rights.create ? [button('New file…', () => fresh())] : []), list, el('p', 'review-dim workspace-hidden', 'Files that Git ignores, and names like passwords or keys, are not shown.'));
        body.append(side, main);
        d.append(head, body);
        let shown = null, opened = null, retired = false;
        function recheck() {
            if (retired || !d.open || sameGrant(origin, w, c)) return;
            retired = true;
            shown = null;
            const message = 'Workspace access changed. Check your access before reopening files.';
            const note = main.querySelector('.workspace-note')?.value;
            if (!opened?.changed() && !note) {
                d.close();
                showToast(message, 'info');
                return;
            }
            // Keep an unsent draft available to copy, without any further file actions.
            d.querySelectorAll('dialog[open]').forEach(child => child.close());
            side.remove();
            main.style.gridArea = '1 / 1 / -1 / -1';
            words.lastElementChild.textContent = message;
            const box = main.querySelector('.workspace-text');
            box.readOnly = true;
            main.replaceChildren(el('p', 'review-sentence', 'Copy your unsent draft before closing.'), box);
            if (note) main.append(el('p', 'review-sentence', note));
            opened = { changed: () => true };
            box.focus();
        }
        function draw() {
            const q = find.value.toLowerCase(), hits = all.filter(f => f.path.toLowerCase().includes(q));
            list.replaceChildren(...hits.slice(0, 300).map(f => { const b = button(f.path, () => open(f.path), 'review-item' + (f.path === shown ? ' active' : '')); return b; }));
            if (hits.length > 300) list.append(el('p', 'review-dim', `${hits.length - 300} more. Type to find them.`));
            if (!hits.length) list.append(el('p', 'review-dim', all.length ? 'No file with this name.' : 'No files to show.'));
        }
        async function open(path) {
            if (!leave('Leave this file without sending your change?')) return;
            shown = path;
            opened = null;
            draw();
            main.replaceChildren(el('p', 'review-empty', 'Loading…'));
            let f;
            try { f = await ask('/read', { channel: origin, workspace: w.id, owner: c.member, path }); } catch (e) { if (shown === path) main.replaceChildren(el('p', 'review-empty', e.message)); return; }
            if (retired || shown !== path) return;
            edit(path, f.text, f.version);
        }
        /** A text box knows only one kind of line end, so the file's own kind is put back when it is sent. */
        function edit(path, text, version) {
            const made = !version, box = el('textarea', 'workspace-text'), foot = el('div', 'review-share-row'), note = el('input', 'workspace-note'), wrong = el('span', 'review-warn-text');
            const windows = /\r\n/.test(text), plain = text.replace(/\r\n/g, '\n'), mixed = plain.includes('\r') || windows && /[^\r]\n|^\n/.test(text);
            const may = made || c.rights.modify && !mixed;
            box.value = plain;
            box.spellcheck = false;
            box.readOnly = !may;
            box.setAttribute('aria-label', path);
            main.replaceChildren(el('strong', 'workspace-path', path), box);
            if (c.rights.modify && mixed && !made) main.append(el('p', 'review-dim', 'This file mixes two kinds of line ends. Ask your agent to change it, so that no other line is touched.'));
            if (!may && !(c.rights.delete && version)) return;
            opened = { changed: () => box.value !== plain };
            note.placeholder = 'What did you change, and why?';
            note.setAttribute('aria-label', note.placeholder);
            note.maxLength = 1000;
            wrong.setAttribute('role', 'status');
            const before = c.rights.review === 'before';
            async function put(op, b) {
                b.disabled = true;
                try {
                    const r = await ask('/change', { channel: origin, workspace: w.id, owner: c.member, note: note.value, files: [{ path, op, version, expected_review: c.rights.review, text: op === 'delete' ? '' : windows ? box.value.replace(/\n/g, '\r\n') : box.value }] });
                    showToast(r.said || r.status === 'applied' ? r.said || (op === 'delete' ? `Deleted in ${c.name}’s copy.` : `Written to ${c.name}’s copy.`) : `${c.name} gets your suggestion.`, 'success');
                    if (op !== 'modify' && r.status === 'applied') try { ({ files: all } = await list_()); } catch { /* the old list stays */ }
                    if (shown !== path || !box.isConnected) return draw();  // another file was opened meanwhile
                    opened = null;
                    if (r.status !== 'applied') return d.close();
                    if (op !== 'delete') return open(path);
                    shown = null;
                    draw();
                    main.replaceChildren(el('p', 'review-empty', 'Select a file.'));
                } catch (e) { wrong.textContent = e.message; b.disabled = false; }
            }
            const send = button(before ? `Suggest to ${c.name}` : 'Save', () => put(made ? 'create' : 'modify', send), 'review-main');
            send.disabled = !made;
            box.oninput = () => { send.disabled = !made && box.value === plain; };
            foot.append(note, wrong);
            if (version && c.rights.delete) {
                const gone = button(before ? 'Suggest deleting' : 'Delete', () => { if (confirm(`${before ? 'Suggest deleting' : 'Delete'} ${path}?`)) put('delete', gone); });
                foot.append(gone);
            }
            if (may) foot.append(send);
            main.append(foot);
            if (made) box.focus();
        }
        function fresh() {
            if (!leave('Leave this file without sending your change?')) return;
            const ask_ = dialog('New file', d), name = el('input'), label = el('label', 'workspace-extra', 'Name with its folder, for example src/cart.py'), wrong = el('p', 'review-warn-text'), foot = el('div', 'review-share-row'), form = el('form');
            name.maxLength = 1024;
            label.append(name);
            wrong.setAttribute('role', 'status');
            const ok = button('Next', null, 'review-main');
            ok.type = 'submit';
            foot.append(el('span', 'review-words'), button('Cancel', () => ask_.close()), ok);
            form.append(label, wrong, foot);
            form.onsubmit = e => {
                e.preventDefault();
                const path = name.value.trim();
                if (!path || all.some(f => f.path === path)) { wrong.textContent = path ? 'This file exists already.' : 'Write a name.'; return; }
                ask_.close();
                opened = null;
                shown = path;
                draw();
                edit(path, '', '');
            };
            ask_.append(form);
            ask_.showModal();
            name.focus();
        }
        d.addEventListener('cancel', e => { if (e.target === d && !leave('Close without sending your change?')) e.preventDefault(); });
        d.addEventListener('close', () => d.remove());
        draw();
        main.append(el('p', 'review-empty', writes ? 'Select a file to read or change it.' : 'Select a file to read it.'));
        if (openReader(d)) {
            checkReader = recheck;
            d.addEventListener('close', () => { if (checkReader === recheck) checkReader = null; });
            find.focus();
        }
    }

    /** How many requests and suggestions for this workspace wait for this person. */
    const waiting = id => { const w = channel === activeChannel && data.workspaces.find(w => String(w.id) === String(id)); return w ? w.asks.length + w.requests.length : 0; };
    /** The other members' copies, for the left panel: whose it is, and what this person can do with it now. */
    const copies = id => (channel === activeChannel && data.workspaces.find(w => String(w.id) === String(id))?.copies || []).map(c => ({
        owner: c.name, note: { waiting: `Waiting for ${c.name}`, declined: `${c.name} said no`, allowed: c.rights ? nameOf(c.rights) : '' }[c.state] ?? 'Ask to use' }));
    /** After a start the page learns a little later which channels are shared. */
    function follow() { if (asked !== `${activeChannel}|${!!shared()}`) changed(activeChannel); }
    /** Connected again: what the others did meanwhile. */
    let first = true;
    /** At every connection. The first one comes with the page, which has just read everything. */
    function refresh() {
        if (first) { first = false; return; }
        asked = '';
        came(activeChannel, 0);
    }
    window.WorkspaceUse = { load, rows, changed, waiting, copies, follow, refresh };
    Hub.on('workspace_access', e => came(e.channel));
    Hub.on('workspaces', e => came(e.channel));  // changed in this or another window of this person
    Hub.on('channel_work', e => { if (shared()) came(e.channel, closed() ? 1000 : 250); });  // also with the page closed: the left list shows them
})();
