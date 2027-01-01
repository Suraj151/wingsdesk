// The commits that members showed to their channel.
// Only names, lines and words travel. Everything from others is shown as text.
(function () {
    'use strict';
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const button = (text, act, cls = 'review-plain') => { const b = el('button', cls, text); b.type = 'button'; b.onclick = act; return b; };
    const none = () => ({ me: '', people: {}, mine: [], work: [], met: [], commits: [], now: 0 });
    let data = none(), channel = '';

    async function ask(path, body) {
        const r = await fetch('/api/team-work' + path, { method: body ? 'POST' : 'GET', cache: 'no-store', body: body && JSON.stringify(body),
            headers: { 'X-Session-Token': SESSION_TOKEN, ...(body && { 'Content-Type': 'application/json' }) } }).catch(() => { throw new Error('WingsDesk can’t be reached. Check that it is running, then try again.'); });
        const got = await r.json().catch(() => ({}));
        if (!r.ok) throw Again.failed(r, (typeof got.detail === 'string' && got.detail) || 'Not possible now. Try again.');
        return got;
    }
    const shared = () => window.Shared?.is(activeChannel) || window.Shared?.host(activeChannel);

    /** Asked for when something changed, never on a timer. */
    let turns = 0;
    async function load() {
        const mine = activeChannel, turn = ++turns;  // an older answer must not replace a newer one
        if (!shared()) { data = none(); channel = mine; return; }
        try {
            const got = await ask('?channel=' + encodeURIComponent(mine));
            if (turn !== turns) return;
            data = got;
            channel = mine;
            Again.done('team work');
        } catch (e) {
            if (turn !== turns) return;
            if (channel !== mine) data = none();
            if (LastRead.passing(e)) Again.later('team work', e, () => { if (mine === activeChannel) load(); else Again.done('team work'); });
        }
    }
    async function changed(which) {
        if (which !== activeChannel) return;
        if (!document.getElementById('changes-panel').classList.contains('hidden')) await Workspaces.refresh();  // loads as well
        else await load();
    }

    const count = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
    const name = member => member === data.me ? 'You' : data.people[member] || 'A member';
    function ago(at) {
        const min = Math.round((data.now - at) / 60);
        return min < 2 ? 'now' : min < 60 ? `${min} min ago` : min < 1440 ? `${Math.round(min / 60)} h ago` : count(Math.round(min / 1440), 'day') + ' ago';
    }

    async function act(e, work, done) {
        const b = e?.currentTarget;
        return Busy.run(b, 'Updating workspace…', async () => {
            try { await work(); if (done) showToast(done, 'success'); await changed(activeChannel); }
            catch (error) { showToast(error.message, 'error'); }
        });
    }
    // --- In the Workspaces panel, under one workspace ---

    function row(title, text, warn) {
        const r = el('div', 'workspace-use' + (warn ? ' team-met' : '')), words = el('div', 'review-words');
        words.append(el('strong', '', title), el('span', 'review-dim', text));
        r.append(words);
        return r;
    }
    /** Only for a shared channel and a project with Git: alone, or without Git, there is nothing to show. */
    function tools(w) {
        if (channel !== activeChannel || !shared()) return [];
        const commit = button('Share a commit…', () => pick(w));
        commit.dataset.needs = 'commit';
        return [commit];
    }

    function commit(w, c) {
        const person = c.member === data.me ? 'You' : c.name, short = c.commit.slice(0, 7);
        const r = row(`${person} shared ${short}: ${c.subject}`, [c.branch, count(c.files, 'file'), c.pushed ? '' : 'not pushed when shared', ago(c.at)].filter(Boolean).join(' · '));
        r.dataset.commit = c.commit;
        r.firstChild.prepend(el('span', 'proposal-pill', 'Commit'));
        if (c.note) r.firstChild.append(el('span', '', c.note));
        const send = () => button('Send to…', () => CardSend.open('Commit', c.subject, `Workspace ${w.name}, branch ${c.branch || '(none)'}, commit ${c.commit}, ${count(c.files, 'file')}${c.note ? `\n${c.note}` : ''}`));
        if (c.member === data.me) { r.append(send()); return r; }
        const said = el('p', 'team-said');
        said.setAttribute('role', 'status');
        if (w.linked) r.append(button('Try it with my files', async e => {
            const b = e.currentTarget;
            b.disabled = true;
            said.textContent = 'Trying. Nothing in your folder changes…';
            try {
                const t = await Busy.wait('Checking files…', ask('/try', { channel, workspace: String(w.id), commit: c.commit }));
                said.textContent = {
                    missing: `This commit is not on your Git server yet. Ask ${c.name} to push it, then try again.`,
                    included: 'You have this commit already.',
                    clean: `It goes together with your files. ${count(t.files, 'file')} would change. Nothing was changed now.`,
                    conflict: `It clashes with your files in ${t.conflicts.slice(0, 5).join(', ')}${t.conflicts.length > 5 ? ` and ${t.conflicts.length - 5} more` : ''}. Nothing was changed.`,
                }[t.state] || 'Git could not try it.';
                r.classList.toggle('team-met', t.state === 'conflict');
            } catch (error) { said.textContent = error.message; } finally { b.disabled = false; }
        }));
        r.append(button('Review with my agent', () => { r.closest('dialog')?.close(); Tags.compose(`please review commit ${short} (“${c.subject}”) by ${c.name} in {w}. Read it only, do not merge or push.`, { id: w.id, name: w.name }); }), send(), said);
        return r;
    }

    function dialog(title) {
        const d = el('dialog', 'review-share'), h = el('h2', '', title);
        h.id = 'team-work-title';
        d.setAttribute('aria-labelledby', h.id);
        d.append(h);
        d.addEventListener('close', () => d.remove());
        document.body.append(d);
        return d;
    }

    async function pick(w) {
        const id = String(w.id), mine = channel;
        let found;
        try { found = (await Busy.wait('Loading commits…', ask('/commits', { channel: mine, workspace: id }))).commits; } catch (e) { return showToast(e.message, 'error'); }
        const d = dialog(`Share a commit of ${w.name}`), form = el('form'), list = el('div', 'team-commits'), note = el('input'), label = el('label', 'workspace-extra', 'A note for the others (optional)'), wrong = el('p', 'review-warn-text'), foot = el('div', 'review-share-row');
        list.setAttribute('role', 'radiogroup');
        list.setAttribute('aria-label', 'Commits');
        found.forEach((c, i) => {
            const l = el('label', 'review-share-file'), radio = el('input'), words = el('span', 'review-words');
            Object.assign(radio, { type: 'radio', name: 'commit', value: c.id, checked: !i });
            words.append(el('strong', '', c.subject || '(no text)'), el('span', 'review-dim', `${c.id.slice(0, 7)} · ${c.author} · ${count(c.files, 'file')}${c.pushed ? '' : ' · not pushed yet'}`));
            l.append(radio, words);
            list.append(l);
        });
        note.maxLength = 500;
        label.append(note);
        wrong.setAttribute('role', 'status');
        const ok = button('Share it', null, 'review-main');
        ok.type = 'submit';
        ok.disabled = !found.length;
        foot.append(el('span', 'review-words'), button('Cancel', () => d.close()), ok);
        form.append(found.length ? list : el('p', 'review-empty', 'This folder has no commits yet.'), label,
            el('p', 'review-dim', 'The others see its number, first line, branch and how many files it changes. The code goes through your Git server, so push it first if they should try it.'), wrong, foot);
        form.onsubmit = async e => {
            e.preventDefault();
            await Busy.run(ok, 'Sharing commit…', async () => {
                try {
                    await ask('/commit', { channel: mine, workspace: id, commit: new FormData(form).get('commit'), note: note.value });
                    d.close();
                    showToast('Shared with the channel.', 'success');
                    await changed(mine);
                } catch (error) { wrong.textContent = error.message; }
            });
        };
        d.append(form);
        d.showModal();
        (form.querySelector('input:checked') || note).focus();
    }

    /** A way from the grey line in the chat to the commit itself. */
    function line(row, msg) {
        const id = / shared commit ([a-f0-9]{7}) in /.exec(msg.text || '')?.[1];
        if (!id || !shared()) return;
        row.append(' ', button('Look at it', async () => {
            const known = () => data.commits.find(c => c.commit.startsWith(id));
            if (!known()) await load();  // the line can be quicker than the list
            find(known());
        }, 'team-look'));
    }
    /** A shared commit stands in the chat. This opens it, with what can be done with it. */
    function find(short) {
        if (!short) return showToast('This commit is no longer in the list.', 'error');
        const w = window.tagWorkspaces().find(x => String(x.id) === String(short.workspace));
        if (!w) return showToast('The workspace of this commit is no longer here.', 'error');
        const d = dialog(`Commit in ${w.name}`), foot = el('div', 'review-share-row');
        foot.append(el('span', 'review-words'), button('Close', () => d.close()));
        d.append(commit(w, short), foot);
        d.showModal();
    }

    const commits = q => data.commits.filter(c => c.subject.toLowerCase().replace(/\s+/g, '-').includes(q.toLowerCase())).slice(0, 8).map(c => ({ type: 'commit', id: c.id, name: `${c.subject} (${c.commit.slice(0, 12)})` }));

    window.TeamWork = { load, tools, line, commits, open: id => find(data.commits.find(c => c.id === id)) };
    Hub.on('team_work', e => changed(e.channel));
})();
