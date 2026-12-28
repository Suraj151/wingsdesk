// A job's own copy of a project, shown in the open job: make it, review it, bring its changes into the project, remove it.
// GET /api/jobs/ID/copy -> {copy: null | {workspace, branch, folder, changes, commits, problem, state}}. Event: job_copy.
// Every path and name is text, never HTML. The page sends a workspace's ID, never a folder.
(function () {
    'use strict';
    const $ = id => document.getElementById(id), box = () => $('job-copy');
    const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
    const many = (n, one, more) => `${n} ${n === 1 ? one : more}`;
    let shown = null, copy = null, ticket = 0, busy = false, making = false, loading = null;

    const job = () => board.channel ? null : board.jobs.find(j => j.id === board.openId) || null;
    async function ask(id, method = 'GET', path = '', body, signal) {
        const r = await fetch(`/api/jobs/${id}/copy${path}`, { method, signal, cache: 'no-store', body: body && JSON.stringify(body),
            headers: { 'X-Session-Token': SESSION_TOKEN, ...(body && { 'Content-Type': 'application/json' }) } });
        const data = await r.json().catch(() => ({}));
        if (!r.ok) throw Object.assign(new Error(data.error || (typeof data.detail === 'string' && data.detail) || 'That did not work. Try again.'), { clashes: data.clashes });
        return data;
    }

    /** Called whenever the open job is drawn. Another job starts afresh. */
    function follow() {
        const now = job(), key = now && `${now.id}|${now.status}`;
        if (key !== shown) {
            if (!now || !shown?.startsWith(now.id + '|')) { box().hidden = true; box().replaceChildren(); copy = null; making = false; }
            shown = key;
            if (now) return load();
        }
        offer();
    }
    const offer = () => { const b = $('job-copy-start'); if (b) b.hidden = copy !== null || making || !box().dataset.known; };

    async function load(problem = []) {
        const now = job(), mine = ++ticket;
        delete box().dataset.known;
        loading?.abort();
        loading = null;
        if (!now) return;
        const control = loading = new AbortController();
        let found;
        try { found = (await ask(now.id, 'GET', '', undefined, control.signal)).copy; } catch (e) {
            if (mine === ticket && job()?.id === now.id) draw([el('p', 'review-warn-text', e.message), row(jobButton('Try again', () => load()))]);
            return;
        } finally { if (loading === control) loading = null; }
        if (mine !== ticket || job()?.id !== now.id) return;
        copy = found;
        box().dataset.known = '1';
        if (copy) { making = false; details(now, problem); } else if (!making) draw([]);
        offer();
    }

    /** The job is left before the answer: the wait ends, and the next opening asks again. */
    function leave() {
        if (!loading) return;
        loading.abort();
        loading = shown = null;
        ticket++;
    }

    function row(...parts) { const r = el('div', 'job-copy-row'); r.append(...parts); return r; }
    /** Draws the box. The keyboard stays on the button with the same words. */
    function draw(parts) {
        const at = box().contains(document.activeElement) && document.activeElement.textContent;
        box().replaceChildren(...parts);
        box().hidden = !parts.length;
        if (at) ([...box().querySelectorAll('button')].find(b => b.textContent === at) || box().querySelector('button'))?.focus({ preventScroll: true });
    }
    function say(text) {
        const p = el('p', '', text);
        p.setAttribute('role', 'status');
        draw([p]);
    }
    /** One step at a time. While it runs the box says so instead of showing buttons. */
    async function step(words, act) {
        if (busy) return;
        busy = true;
        const id = job()?.id, keyboard = box().contains(document.activeElement) || document.activeElement === document.body;
        say(words);
        let wrong = [];
        try { await Busy.wait('Updating job copy…', act(id)); } catch (e) { wrong = [e.message, e.clashes]; }
        busy = false;
        if (job()?.id !== id) return wrong[0] && showToast(wrong[0], 'error');
        if (making && wrong[0]) await start(wrong[0]); else await load(wrong);
        if (keyboard && job()?.id === id && document.activeElement === document.body) box().querySelector('button')?.focus({ preventScroll: true });
    }

    async function start(problem = '') {
        const now = job();
        if (!now || busy) return;
        making = true;
        offer();
        say('Looking at the projects of this channel…');
        let spaces = [];
        try { spaces = (await Busy.wait('Loading workspaces…', ask(now.id, 'GET', '/choices'))).workspaces; } catch (e) { problem ||= e.message; }
        if (job()?.id !== now.id || !making) return;
        const cancel = jobButton('Cancel', () => { making = false; draw([]); offer(); $('job-copy-start')?.focus(); });
        const warn = el('p', 'review-warn-text', problem);
        warn.setAttribute('role', 'status');
        if (!spaces.some(s => !s.missing)) {
            draw([el('p', '', spaces.length ? 'No project of this channel can be copied yet: ' + spaces.map(s => `${s.name}: ${s.missing}`).join('; ') + '.' : 'This channel has no project yet. Add its folder under Workspaces first.'),
                ...(problem ? [warn] : []), row(jobButton('Open Workspaces', () => { making = false; Changes.toggle(true); }, 'review-main'), cancel)]);
            return box().querySelector('button').focus();
        }
        const list = el('select'), label = el('label', 'job-copy-row', 'Project');
        for (const s of spaces) {
            const o = el('option', '', s.name + (s.missing ? ` (${s.missing})` : ''));
            o.value = s.id;
            o.disabled = !!s.missing;
            list.append(o);
        }
        list.value = spaces.find(s => !s.missing).id;
        label.append(list);
        const need = el('p', 'review-dim'), make = jobButton('Make the copy', () => step('Making the copy…', id => ask(id, 'POST', '', { workspace: list.value })), 'review-main');
        need.setAttribute('role', 'status');
        list.onchange = async () => {
            const chosen = list.value;
            need.className = 'review-dim';
            need.textContent = 'Reading the size…';
            make.disabled = true;
            let text, bad = false;
            try { text = `The copy needs about ${(await Busy.wait('Checking size…', ask(now.id, 'GET', '/size?workspace=' + encodeURIComponent(chosen)))).size} of disk space.`; } catch (e) { text = e.message; bad = true; }
            if (list.value !== chosen) return;
            need.className = bad ? 'review-warn-text' : 'review-dim';
            need.textContent = text;
            make.disabled = bad;
        };
        draw([el('p', '', 'The agent works in its own copy of the project. Your files stay as they are until you bring the changes over.'),
            el('p', '', 'Changes you have not committed yet are not in the copy. It starts from your last commit.'), label, need, ...(problem ? [warn] : []), row(make, cancel)]);
        list.focus();
        list.onchange();
    }

    function details(now, [problem, clashes] = []) {
        if (copy.state !== 'ready') return draw([el('p', '', 'Making the copy…'), row(jobButton('Look again', () => load()))]);
        const title = el('p');
        title.append('Separate copy of ', el('strong', '', copy.workspace), '. The agent is told to work there when it next reads this job.');
        const parts = [title, el('p', 'review-dim', `Branch: ${copy.branch}`), el('p', 'review-dim', `Folder: ${copy.folder}`), el('p', 'review-dim', `Disk space: ${copy.size}`)];
        if (problem) {
            const warn = el('p', 'review-warn-text', problem);
            warn.setAttribute('role', 'alert');
            parts.push(warn);
            if (clashes?.length) parts.push(...explain(clashes));
        }
        const remove = jobButton('Remove copy…', () => askRemove(now));
        if (copy.problem) parts.push(el('p', 'review-warn-text', copy.problem), row(remove));
        else {
            const open = copy.changes > 0;
            parts.push(el('p', '', open ? `${many(copy.changes, 'changed file is', 'changed files are')} not in the project yet.` : 'Nothing in it waits to be brought over.'));
            const review = jobButton('Review changes', () => { Changes.toggle(true); Changes.workspace({ job: now.id, name: copy.workspace }); });
            const bring = jobButton('Bring into the project…', () => look(now), open && !document.querySelector('.jobs-conv-header .review-main') ? 'review-main' : 'review-plain');  // one main button at a time
            bring.disabled = !open;
            parts.push(row(bring, review, remove));
        }
        draw(parts);
    }
    function explain(clashes) {
        const list = el('ul');
        for (const c of clashes.slice(0, 20)) list.append(el('li', '', `${c.path}: ${c.why}`));
        if (clashes.length > 20) list.append(el('li', '', `and ${clashes.length - 20} more`));
        return [list, el('p', '', 'Make these files the same in both folders, or undo one of the two changes. Then try again.')];
    }

    /** First what comes over, then a click. If something doesn't fit, only that is said. */
    function look(now) {
        step('Looking at both folders…', async id => {
            const plan = await ask(id, 'GET', '/bring');
            if (plan.clashes.length) throw Object.assign(new Error('Nothing was written. These files don’t fit into the project as it is now.'), { clashes: plan.clashes });
            const go = () => step('Bringing the changes over…', async () => {
                const done = await ask(id, 'POST', '/bring', { seen: plan.seen });
                showToast(done.files ? `${many(done.files, 'file', 'files')} changed in ${plan.workspace}. Nothing is committed.` : 'The project already has these changes.');
            });
            if (job()?.id !== id) return;
            const names = plan.files.slice(0, 12).map(f => `${f.path} (${{ merged: 'changed in both, put together' }[f.what] || f.what})`);
            if (plan.files.length > 12) names.push(`and ${plan.files.length - 12} more. Review changes shows them all.`);
            queueMicrotask(() => askOnce('Bring these changes into the project?', [...names, plan.same ? `${many(plan.same, 'file is', 'files are')} already the same in the project.` : '',
                `They are written into ${plan.project} as ordinary changes. Nothing is committed or pushed. The app has no undo for this.`], 'Bring over', go));
        });
    }

    function askRemove(now) {
        step('Looking at the copy…', async id => {
            const fresh = (await ask(id, 'GET', '?removing=true')).copy;
            if (!fresh || job()?.id !== id) return;
            const n = fresh.changes, lost = n === null ? 'The app can’t tell whether it has changes that are not in the project.'
                : n ? `${many(n, 'changed file is', 'changed files are')} not in the project yet and will be lost.` : 'Nothing in it waits to be brought over.';
            queueMicrotask(() => askOnce('Remove this copy?', [lost, fresh.commits ? 'It has commits. If they are nowhere else, its branch is kept.' : '',
                'The copy’s folder is deleted, also files that Git ignores, such as build results. This can’t be undone. Your project stays as it is.'], 'Remove copy', () => step('Removing the copy…', async () => {
                const gone = await ask(id, 'DELETE', `?seen=${fresh.seen}` + (n === null ? '' : `&changes=${n}`));
                showToast(gone.kept ? `The copy is removed. Its commits are kept in the branch ${gone.kept}.` : 'The copy is removed.');
            })));
        });
    }

    Hub.on('job_copy', e => { if (!busy && job()?.id === e.job_id) { making = false; load(); } });
    /** The agent works in the copy meanwhile: coming back to the window reads the number again. */
    addEventListener('focus', () => { if (!busy && copy && !box().hidden && $('jobs-conversation-view').checkVisibility({ visibilityProperty: true }) && !document.getElementById('ask-once')) load(); });
    window.JobCopy = { follow, start, load, leave };
})();
