// Who is working on what: each member's card, where two change the same lines, and the commits they showed.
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
    let data = none(), channel = '', all = new Set();  // all: workspaces whose whole list of commits is open

    async function ask(path, body) {
        const r = await fetch('/api/team-work' + path, { method: body ? 'POST' : 'GET', cache: 'no-store', body: body && JSON.stringify(body),
            headers: { 'X-Session-Token': SESSION_TOKEN, ...(body && { 'Content-Type': 'application/json' }) } }).catch(() => { throw new Error('WingsDesk can’t be reached. Check that it is running, then try again.'); });
        const got = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error((typeof got.detail === 'string' && got.detail) || 'Not possible now. Try again.');
        return got;
    }
    const shared = () => window.Shared?.is(activeChannel) || window.Shared?.host(activeChannel);

    /** Asked for when something changed, never on a timer. */
    let turns = 0;
    async function load() {
        const mine = activeChannel, turn = ++turns;  // an older answer must not replace a newer one
        if (!shared()) { data = none(); channel = mine; return bar(); }
        try {
            const got = await ask('?channel=' + encodeURIComponent(mine));
            if (turn !== turns) return;
            data = got;
            channel = mine;
        } catch {
            if (turn !== turns) return;
            if (channel !== mine) data = none();
        }
        bar();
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
    /** Boundaries between lines, as people count lines. */
    const lines = ([lo, hi]) => hi - lo > 1 ? `lines ${lo + 1}–${hi}` : `line ${Math.max(1, hi > lo ? hi : lo)}`;
    const places = files => files.slice(0, 3).map(f => `${f.path} (${lines(f.lines)})`).join(', ') + (files.length > 3 ? ` and ${files.length - 3} more` : '');

    async function act(e, work, done) {
        const b = e?.currentTarget;
        if (b) b.disabled = true;
        try { await work(); if (done) showToast(done, 'success'); await changed(activeChannel); } catch (error) { showToast(error.message, 'error'); } finally { if (b) b.disabled = false; }
    }
    /** Puts words into the message box. The person sends them, or not. */
    function write(text) {
        const input = document.getElementById('input');
        if (input.value.trim() && !input.value.endsWith(' ')) input.value += ' ';
        input.value += text;
        input.focus();
        input.setSelectionRange(input.value.length, input.value.length);
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }

    const other = m => m.members.find(x => x !== data.me);
    const open = m => m.files.filter(f => !f.quiet);
    const ours = (m, w) => m.members.includes(data.me) && (!w || m.workspace === w) && open(m).length;
    const discuss = (m, title) => button('Discuss', () => write(`@${data.people[other(m)]} we are both changing ${places(open(m))} in ${title}. `), 'review-main');
    const fine = m => button('Not a problem', e => act(e, () => ask('/quiet', { channel, workspace: m.workspace, member: other(m) })));

    /** Above the message box: only what this person is part of. */
    function bar() {
        const box = document.getElementById('team-asks');
        const rows = data.met.filter(m => ours(m)).map(m => {
            const line = el('div', 'agent-request'), words = el('div', 'agent-request-words');
            words.append(el('strong', '', `You and ${name(other(m))} are changing the same lines`), el('span', '', places(open(m))));
            line.append(words, discuss(m, 'our workspace'), fine(m));
            return line;
        });
        box.replaceChildren(...rows);
        box.hidden = !rows.length;
    }

    // --- In the Workspaces panel, under one workspace ---

    function row(title, text, warn) {
        const r = el('div', 'workspace-use' + (warn ? ' team-met' : '')), words = el('div', 'review-words');
        words.append(el('strong', '', title), el('span', 'review-dim', text));
        r.append(words);
        return r;
    }
    function rows(w) {
        const out = [], id = String(w.id);
        if (channel !== activeChannel || !shared()) return out;
        for (const m of data.met.filter(m => m.workspace === id && open(m).length)) {
            const mine = ours(m), r = row(`${mine ? 'You' : name(m.members[0])} and ${name(mine ? other(m) : m.members[1])} change the same lines`, places(open(m)), true);
            if (mine) r.append(discuss(m, '#' + w.name), fine(m));
            out.push(r);
        }
        const mine = data.mine.find(m => m.workspace === id);
        for (const c of data.work.filter(c => c.workspace === id)) {
            const own = c.member === data.me;
            const r = row(`${name(c.member)}: ${c.task}`, c.paused ? 'Paused' : [c.branch, count(c.files.length + c.more, 'file'), ago(c.at)].filter(Boolean).join(' · '));
            if (own && mine?.paused && mine.paused !== 'stopped') r.querySelector('span').textContent = `Paused. ${mine.paused}`;
            if (c.files.length) {
                const more = el('details', 'workspace-more'), list = el('ul', 'team-files');
                list.append(...c.files.slice(0, 100).map(f => el('li', '', f.path + (f.new ? ' (new)' : ''))));
                if (c.files.length + c.more > 100) list.append(el('li', '', `and ${c.files.length + c.more - 100} more`));
                more.append(el('summary', '', 'Files'), list);
                r.append(more);
            }
            if (own && mine && mine.paused !== 'stopped') r.append(
                mine.paused ? button('Show it again…', () => share(w, mine)) : button('Pause', e => act(e, () => ask('/pause', { channel, workspace: id, on: true }))),
                button('Stop showing', e => act(e, () => ask('/stop', { channel, workspace: id }), 'The others no longer see your work.')));
            out.push(r);
        }
        if (mine?.paused === 'stopped') out.push(row('You stopped showing your work', 'Your card goes away when the host answers.'));
        const found = data.commits.filter(c => c.workspace === id);
        for (const c of found.slice(0, all.has(id) ? 50 : 2)) out.push(commit(w, c));
        if (found.length > 2 && !all.has(id)) out.push(button(`Show all ${found.length} commits`, () => { all.add(id); Workspaces.show(); }));
        return out;
    }

    /** Only for a shared channel and a project with Git: alone, or without Git, there is nothing to show. */
    function tools(w) {
        if (channel !== activeChannel || !shared()) return [];
        const mine = data.mine.some(m => m.workspace === String(w.id));
        const commit = button('Share a commit…', () => pick(w));
        commit.dataset.needs = 'commit';
        return [...(mine ? [] : [button('Show what I’m working on…', () => share(w))]), commit];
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
                const t = await ask('/try', { channel, workspace: String(w.id), commit: c.commit });
                said.textContent = {
                    missing: `This commit is not on your Git server yet. Ask ${c.name} to push it, then try again.`,
                    included: 'You have this commit already.',
                    clean: `It goes together with your files. ${count(t.files, 'file')} would change. Nothing was changed now.`,
                    conflict: `It clashes with your files in ${t.conflicts.slice(0, 5).join(', ')}${t.conflicts.length > 5 ? ` and ${t.conflicts.length - 5} more` : ''}. Nothing was changed.`,
                }[t.state] || 'Git could not try it.';
                r.classList.toggle('team-met', t.state === 'conflict');
            } catch (error) { said.textContent = error.message; } finally { b.disabled = false; }
        }));
        r.append(button('Review with my agent', () => write(`@${(window.agentNames?.() || [])[0] || ''} please review commit ${short} (“${c.subject}”) by ${c.name} in #${w.name}. Read it only, do not merge or push. `)), send(), said);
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

    /** What exactly the others will see, before anything is shared. */
    async function share(w, again) {
        const id = String(w.id), mine = channel;
        let seen;
        const look = team => ask('/preview', { channel: mine, workspace: id, team });
        try { seen = await look(again?.team || ''); } catch (e) { return showToast(e.message, 'error'); }
        const d = dialog(`Show what you are working on in ${w.name}`), form = el('form'), task = el('input'), label = el('label', 'workspace-extra', 'What are you working on?');
        const base = el('select'), compare = el('label', 'workspace-extra', 'Compare with the team’s branch'), shown = el('div', 'team-preview'), wrong = el('p', 'review-warn-text'), foot = el('div', 'review-share-row');
        task.maxLength = 160;
        task.required = true;
        task.placeholder = 'For example: online shop checkout';
        task.value = again?.task || '';
        label.append(task);
        wrong.setAttribute('role', 'status');
        const draw = () => {
            base.replaceChildren(...seen.teams.map(t => new Option(t, t, false, t === seen.team)));
            compare.hidden = !seen.teams.length;
            const list = el('ul', 'team-files');
            list.append(...seen.files.map(f => el('li', '', `${f.path} · ${f.new ? 'new file' : count(f.lines, 'line')}`)));
            shown.replaceChildren(el('strong', '', 'The others in this channel will see'), el('p', '', `The words above, your branch ${seen.branch || '(no branch)'}, and ${seen.files.length ? `${seen.files.length === 1 ? 'this file name' : `these ${seen.files.length} file names`} with line numbers` : 'the names of files you change, with line numbers'}${seen.more ? ` (${seen.more} more are only counted)` : ''}. Never your code.`), list,
                el('p', 'review-dim', 'This follows your folder by itself. It pauses when you switch the branch. Names like passwords or keys are left out.'));
        };
        base.onchange = async () => { wrong.textContent = ''; try { seen = await look(base.value); } catch (e) { wrong.textContent = e.message; } draw(); };
        compare.append(base);
        const ok = button('Show it to the channel', null, 'review-main');
        ok.type = 'submit';
        foot.append(el('span', 'review-words'), button('Cancel', () => d.close()), ok);
        form.append(label, compare, shown, wrong, foot);
        form.onsubmit = async e => {
            e.preventDefault();
            ok.disabled = true;
            try {
                await ask('/share', { channel: mine, workspace: id, task: task.value, team: base.value || '' });
                d.close();
                await changed(mine);
            } catch (error) { wrong.textContent = error.message; ok.disabled = false; }
        };
        draw();
        d.append(form);
        d.showModal();
        task.focus();
    }

    async function pick(w) {
        const id = String(w.id), mine = channel;
        let found;
        try { found = (await ask('/commits', { channel: mine, workspace: id })).commits; } catch (e) { return showToast(e.message, 'error'); }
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
            ok.disabled = true;
            try {
                await ask('/commit', { channel: mine, workspace: id, commit: new FormData(form).get('commit'), note: note.value });
                d.close();
                showToast('Shared with the channel.', 'success');
                await changed(mine);
            } catch (error) { wrong.textContent = error.message; ok.disabled = false; }
        };
        d.append(form);
        d.showModal();
        (form.querySelector('input:checked') || note).focus();
    }

    /** A way from the grey line in the chat to the commit itself. */
    function line(row, msg) {
        const id = / shared commit ([a-f0-9]{7}) in /.exec(msg.text || '')?.[1];
        if (!id || !shared()) return;
        row.append(' ', button('Look at it', () => find(data.commits.find(c => c.commit.startsWith(id))), 'team-look'));
    }
    async function find(short) {
        if (!short) return showToast('This commit is no longer in the list.', 'error');
        all.add(short.workspace);
        if (document.getElementById('changes-panel').classList.contains('hidden')) await Changes.toggle(true);
        await Workspaces.show();
        const at = document.querySelector(`#workspace-list [data-commit="${short.commit}"]`);
        at?.scrollIntoView({ block: 'nearest' });
        at?.querySelector('button')?.focus();
    }

    const commits = q => data.commits.filter(c => c.subject.toLowerCase().replace(/\s+/g, '-').includes(q.toLowerCase())).slice(0, 8).map(c => ({ type: 'commit', id: c.id, name: `${c.subject} (${c.commit.slice(0, 12)})` }));

    window.TeamWork = { load, rows, tools, line, commits, open: id => find(data.commits.find(c => c.id === id)) };
    Hub.on('team_work', e => changed(e.channel));
})();
