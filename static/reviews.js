// Change review: an agent explains a change, and this window shows it at the lines Git really changed.
// GET /api/reviews?channel= -> {reviews: [{id, title, agent, created, channel}]}, newest first
// GET /api/reviews/ID -> the same with problem, fix, tests, questions, steps, files, outdated, folder, head
// GET /api/reviews/ID/file?path= -> {diff, edits, binary, truncated, outdated}. Event: reviews_changed.
// Everything an agent wrote is text, never HTML. Files, lines and "not explained" come from Git.
(function () {
    'use strict';
    const LINES = 800, SEEN = 'wingsdesk.reviews-closed';
    const $ = id => document.getElementById(id);
    let open = null;  // the review on screen: {data, dialog, parts, path, places, at, asked}
    let list = [], ticket = 0;

    function el(tag, cls, text) {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    }
    function button(text, act, cls = '') {
        const b = el('button', cls, text);
        b.type = 'button';
        b.onclick = act;
        return b;
    }
    async function read(path, signal) {
        const r = await fetch('/api/reviews' + path, { headers: { 'X-Session-Token': window.__SESSION_TOKEN__ || '' }, signal, cache: 'no-store' });
        if (!r.ok) throw new Error(r.status === 404 ? 'This review or file is no longer available.'
            : r.status === 409 ? 'This review belongs to another folder. Choose that folder in Changes, then open it again.' : 'The review could not be read. Try again.');
        return r.json();
    }
    const many = (n, one, more) => `${n} ${n === 1 ? one : more}`;
    function ago(t) {
        const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60));
        return m < 1 ? 'just now' : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : new Date(t * 1000).toLocaleDateString();
    }

    // --- The card above the message box, and the list in Changes ---

    const closed = () => { try { return JSON.parse(localStorage.getItem(SEEN)) || []; } catch { return []; } };
    async function refresh() {
        const channel = activeChannel, mine = ++ticket;
        let found = [];
        try { found = (await read('?channel=' + encodeURIComponent(channel))).reviews || []; } catch { /* none to show */ }
        if (mine !== ticket || channel !== activeChannel) return;
        list = found;
        card();
        panel();
    }
    /** In the Changes panel: every review of this channel, also the hidden ones. */
    function panel() {
        const box = $('review-list');
        box.replaceChildren(el('h3', '', 'Past reviews'));
        for (const r of list) {
            const b = button('', () => show(r.id), 'review-item');
            b.append(el('span', 'review-item-title', r.title), el('span', 'review-dim', [r.workspace?.name, `@${r.agent}`, ago(r.created)].filter(Boolean).join(' · ')));
            box.append(b);
        }
        if (!list.length) box.append(el('p', 'review-dim', 'None yet. Ask an agent, for example “@claude show the changes”. It explains what it changed and why, at the lines themselves.'));
    }
    function card() {
        const box = $('review-card'), first = list[0];
        box.replaceChildren();
        box.hidden = !first || closed().includes(first.id);
        if (box.hidden) return;
        const words = el('span', 'review-card-words');
        words.append(el('strong', '', first.title), el('span', 'review-dim', ` · explained by @${first.agent} · ${ago(first.created)}`));
        const x = button('×', () => { localStorage.setItem(SEEN, JSON.stringify([first.id, ...closed()].slice(0, 50))); card(); }, 'review-x');
        x.setAttribute('aria-label', 'Hide this review. It stays in the list.');
        x.title = 'Hide';
        box.append(el('span', 'review-tag', 'Change review'), words);
        box.append(button('Open review', () => show(first.id), 'review-main'), x);
    }

    // --- The window: the changed files, and one whole file with its changes ---

    async function show(id) {
        try { display(await read('/' + encodeURIComponent(id)), {
            file: (path, signal) => read(`/${encodeURIComponent(id)}/file?path=${encodeURIComponent(path)}&full=1`, signal),
            action: ['Share…', () => ReviewShare.choose(open.data, open.dialog)] }); } catch (e) { showToast(e.message, 'error'); }
    }

    /** One window for a review of this computer and for a shared one. `from`: {file(path, signal), action, note, owner, shared}. */
    function display(data, from) {
        open?.dialog.close();
        const d = el('dialog', 'review-dialog');
        d.setAttribute('aria-labelledby', 'review-title');
        const parts = { head: el('div', 'review-head'), details: el('section', 'review-details'), side: el('nav', 'review-side'), main: el('section', 'review-file-view') };
        parts.details.id = 'review-details';
        parts.details.hidden = true;
        parts.side.setAttribute('aria-label', 'Changed files');
        const body = el('div', 'review-body');
        body.append(parts.side, parts.main);
        d.append(parts.head, parts.details, body);
        const mine = open = { data, from, dialog: d, parts, path: null, at: -1, asked: [] };
        d.addEventListener('close', () => { mine.load?.abort(); mine.watch?.disconnect(); d.remove(); if (open === mine) open = null; });
        document.body.append(d);
        head();
        details();
        d.showModal();
        if (!data.files.length) { side(); parts.main.append(el('p', 'review-empty', 'Git shows no changes in this folder now.')); return; }
        const first = data.steps.find(s => s.state === 'matched');
        view(first?.path || data.files[0].path, first);
    }

    function head() {
        const { data, parts, dialog, from } = open;
        const h = el('h2', '', data.title), words = el('div', 'review-words');
        h.id = 'review-title';
        words.append(h, el('p', 'review-sentence', data.fix));
        const more = button('Details', () => {
            parts.details.hidden = !parts.details.hidden;
            more.setAttribute('aria-expanded', String(!parts.details.hidden));
        }, 'review-plain');
        more.setAttribute('aria-expanded', 'false');
        more.setAttribute('aria-controls', 'review-details');
        const x = button('×', () => dialog.close(), 'review-x');
        x.setAttribute('aria-label', 'Close');
        parts.head.append(words);
        const old = parts.warn = el('span', 'review-warn', 'Out of date');
        old.title = `The code changed after @${data.agent} explained it. Ask for the changes again.`;
        old.hidden = !data.outdated;
        parts.head.append(old);
        if (from.action && !data.outdated) parts.head.append(button(from.action[0], from.action[1], from.main ? 'review-main' : 'review-plain'));
        parts.head.append(more, x);
        if (from.note) parts.head.after(el('p', 'review-from', from.note));
    }

    function details() {
        const { data, parts } = open, names = [...new Set([data.agent, ...data.steps.map(s => s.agent)])];
        const fact = (title, lines, none) => {
            const box = el('div', 'review-fact');
            box.append(el('h3', '', title));
            if (Array.isArray(lines) && lines.length) {
                const ul = el('ul');
                for (const l of lines) ul.append(el('li', '', l));
                box.append(ul);
            } else box.append(el('p', lines?.length ? '' : 'review-dim', lines?.length ? lines : none));
            parts.details.append(box);
        };
        if (data.outdated) fact('Out of date', `The code changed after this was written. Ask @${data.agent} to show the changes again.`);
        fact('Problem', data.problem, 'Not described.');
        fact('What changed', data.fix, 'Not described.');
        fact(`Tests, reported by @${data.agent}`, data.tests, 'No tests reported.');
        if (data.questions.length) fact('Open questions', data.questions);
        const lost = data.steps.filter(s => s.state !== 'matched');
        if (lost.length) fact('Explanations that no longer fit the code', lost.map(s => `${s.path}: ${s.note} (@${s.agent})`));
        fact('Explained by', `${names.map(n => '@' + n).join(', ')} · ${ago(data.created)}`);
    }

    /** How many places of a file no agent explained. A file without lines counts once, unless a step names it. */
    const bare = f => f.edits.length ? f.edits.filter(e => !e.explained).length : open.data.steps.some(s => s.path === f.path) ? 0 : 1;
    const unchecked = f => f.truncated && !f.edits.length && !f.binary;
    function side() {
        const { data, parts, path, step } = open;
        const item = (on, act, mark, title, detail) => {
            const b = button('', act, 'review-item' + (on ? ' active' : '')), words = el('span', 'review-item-words');
            b.setAttribute('aria-current', String(on));
            words.append(el('span', 'review-item-title', title), ...(detail ? [el('span', 'review-dim', detail)] : []));
            b.append(mark, words);
            return b;
        };
        parts.side.replaceChildren();
        const steps = data.steps.filter(s => s.state === 'matched');
        if (steps.length) parts.side.append(el('h3', '', 'What was changed'), ...steps.map((s, i) =>
            item(s === step, () => view(s.path, s), el('span', 'review-num', String(i + 1)), s.title, `${s.path.split('/').pop()} · @${s.agent}`)));
        const base = f => f.path.split('/').pop();
        const twice = f => data.files.some(o => o !== f && base(o) === base(f));
        const kind = f => f.status === 'conflicted' ? 'Conflicting' : f.status === 'deleted' ? 'Deleted' : f.status === 'added' || f.status === 'untracked' ? 'New' : 'Changed';
        for (const name of ['Conflicting', 'Changed', 'New', 'Deleted']) {
            const files = data.files.filter(f => kind(f) === name);
            if (!files.length) continue;
            parts.side.append(el('h3', '', `${name} files (${files.length})`));
            for (const f of files) {
                const cut = f.path.lastIndexOf('/') + 1, missing = bare(f);
                const mark = el('span', `changes-status s-${f.status}`, ({ Conflicting: '!', New: 'A', Deleted: 'D' })[name] || 'M');
                mark.title = name === 'Changed' ? 'Modified' : name;
                const b = item(!step && path === f.path, () => view(f.path), mark,
                    f.path.slice(cut), [twice(f) ? f.path.slice(0, Math.max(0, cut - 1)) : '', unchecked(f) ? 'not checked' : missing ? `${missing} not explained` : ''].filter(Boolean).join(' · '));
                b.title = `${f.path}\n${f.binary ? 'Not a text file' : `${many(f.additions ?? 0, 'line', 'lines')} added, ${f.deletions ?? 0} removed`}`;
                parts.side.append(b);
            }
        }
        if (data.truncated) parts.side.append(el('p', 'review-dim', 'This change is very large. Some files or lines were not checked.'));
        parts.side.querySelector('.active')?.scrollIntoView({ block: 'nearest' });
    }

    /** Opens a file at its first or last change, or at a step, whose explanation is then open. */
    async function view(path, from = 'first') {
        const now = open, { parts, data } = now, wanted = from.rows ? from : null;
        Object.assign(now, { path, at: -1, places: [], step: wanted, total: 0, more: () => false });
        now.load?.abort();
        now.watch?.disconnect();
        const load = now.load = new AbortController();
        side();
        const bar = el('div', 'review-file'), count = now.count = el('span', 'review-dim');
        const arrow = (by, sign, name) => { const b = button(sign, () => step(by), 'review-x'); b.title = name; b.setAttribute('aria-label', name); return b; };
        bar.append(el('strong', '', path), el('span', 'review-key was', 'Before'), el('span', 'review-key now', 'Now'), count, arrow(-1, '↑', 'Previous change'), arrow(1, '↓', 'Next change'));
        const wait = el('p', 'review-empty', 'Opening the file…');
        parts.main.replaceChildren(bar, wait);
        let got;
        try { got = await now.from.file(path, load.signal); }
        catch (e) { if (!load.signal.aborted) wait.textContent = e.message; return; }
        if (load.signal.aborted || open !== now) return;
        if (got.outdated) parts.warn.hidden = false;
        if (got.images?.old || got.images?.new) { wait.replaceWith(pictures(got.images)); return; }
        if (got.binary || !got.diff) { wait.textContent = got.missing ? 'The code of this file was not shared. Its explanations are on the left.' : got.binary ? 'This is not a text file, so there are no lines to show.' : 'This file has no changed lines now.'; return; }
        wait.remove();
        const steps = (got.steps || data.steps).filter(s => s.path === path && s.state === 'matched');
        const places = new Map(got.edits.map((e, i) => [e.row, { ...e, i, notes: steps.filter(s => s.rows.includes(e.row)) }]));
        const box = el('div', 'changes-lines review-lines');
        // The old and the new file each have their own open comments and texts.
        const older = Code.reader(path), newer = Code.reader(path);
        const diff = Changes.diffLines(got.diff, (row, n) => {
            row.dataset.row = n;
            const cell = row.lastChild, line = cell.textContent, code = line.slice(1);
            if (row.classList.contains('hunk') || row.classList.contains('meta')) return;
            const removed = row.classList.contains('del'), colored = removed ? older(code) : newer(code);
            if (row.classList.contains('ctx')) older(code);
            cell.replaceChildren(el('span', 'review-sign', line[0] || ' '), ...colored.map(([cls, s]) => cls ? el('span', cls, s) : document.createTextNode(s)));
            const place = places.get(n);
            if (place) { now.places[place.i] = labels(place, row); row.before(now.places[place.i]); }
        });
        const more = el('div', 'review-more');
        const add = () => { box.append(diff.next(LINES)); if (!diff.left) { now.watch?.disconnect(); more.remove(); } };
        now.more = () => diff.left && (add(), true);
        parts.main.append(box, more);
        if (got.truncated) parts.main.append(el('p', 'review-dim review-empty', 'This file is too large to show completely.'));
        now.watch = new IntersectionObserver(seen => { if (seen.some(s => s.isIntersecting)) add(); }, { root: parts.main, rootMargin: '1500px' });
        now.total = got.edits.length;
        add();
        if (diff.left) now.watch.observe(more);
        count.textContent = many(now.total, 'change', 'changes');
        if (!now.total) return;
        const same = s => wanted && s.title === wanted.title && s.note === wanted.note && s.agent === wanted.agent;
        const all = [...places.values()], found = wanted ? all.findIndex(p => p.notes.some(same)) : -1;
        goTo(found >= 0 ? found : from === 'last' ? now.total - 1 : 0);
        if (found >= 0) now.places[found]?.querySelectorAll('.review-label')[all[found].notes.findIndex(same)]?.click();
    }

    function pictures(images) {
        const box = el('div', 'review-pictures');
        for (const [name, url] of [['Before', images.old], ['After', images.new]]) {
            const side = el('figure');
            side.append(el('figcaption', '', name));
            if (url?.startsWith('data:image/')) { const img = el('img'); img.alt = name; img.src = url; side.append(img); }
            else side.append(el('p', 'review-dim', name === 'Before' ? 'No earlier picture to show.' : 'No picture to show now.'));
            box.append(side);
        }
        return box;
    }

    function goTo(i) {
        while (!open.places[i] && open.more()) { /* lines further down */ }
        const place = open.places[i];
        if (!place) return;
        open.places[open.at]?.classList.remove('active');
        open.at = i;
        place.classList.add('active');
        open.count.textContent = `Change ${i + 1} of ${open.total}`;
        place.scrollIntoView({ block: 'center' });
    }
    /** To the next change, also when it is in the next file. */
    function step(by) {
        const to = open.at + by;
        if (to >= 0 && to < open.total) return goTo(to);
        const files = open.data.files, next = files[(files.findIndex(f => f.path === open.path) + by + files.length) % files.length];
        view(next.path, by < 0 ? 'last' : 'first');
    }

    // --- The labels above a change. One click explains, another closes it. ---

    function labels(place, row) {
        const line = el('div', 'review-labels'), bodies = el('div', 'review-bodies');
        const open1 = (label, make) => {
            const b = button(label, () => {
                const shown = b.getAttribute('aria-expanded') === 'true';
                b.setAttribute('aria-expanded', String(!shown));
                if (shown) { body.hidden = true; return; }
                if (!body.firstChild) make(body);
                body.hidden = false;
            }, 'review-label');
            const body = el('div', 'review-note');
            body.hidden = true;
            b.setAttribute('aria-expanded', 'false');
            line.append(b);
            bodies.append(body);
        };
        for (const s of place.notes) open1('What changed?', box => {
            box.append(el('strong', '', s.title), el('p', '', s.note), el('span', 'review-dim', `Explained by @${s.agent}`));
            question(box, s.agent, 'Ask more about this', row, place);
        });
        if (!place.notes.length) open1('What’s this?', box => {
            box.append(el('p', 'review-dim', 'No agent has explained this change yet.'));
            question(box, open.data.agent, 'What is this change, and why?', row, place);
        });
        const all = el('div', 'review-place');
        all.append(line, bodies);
        return all;
    }

    /** Asks in the channel, as a normal message. The answer shows here as well. */
    function question(box, agent, text, row, place) {
        if (open.from.main) return;  // a preview: nobody else has this review yet
        const form = el('form', 'review-ask'), field = el('input'), send = el('button', 'review-main', `Ask @${agent}`), whom = tag(agent), problem = el('span', 'review-warn-text');
        field.maxLength = 1000;
        field.placeholder = text;
        field.setAttribute('aria-label', text);
        send.type = 'submit';
        form.append(field, send, problem);
        const { data, path, asked, from } = open, channel = activeChannel;
        // Code goes into a channel with other people only from a review that was shared there.
        const quote = from.shared || !(window.Shared?.is(channel) || window.Shared?.host(channel));
        form.onsubmit = async e => {
            e.preventDefault();
            const words = field.value.trim() || (place.notes.length ? '' : text);
            if (!words) return field.focus();
            const lines = [];
            for (let r = quote ? row : null; r && lines.length < place.added + place.removed && lines.length < 12; r = r.nextElementSibling) lines.push(r.lastChild.textContent);
            const full = `@${whom} ${words}\n\nAbout \`${path}\`, line ${place.new || place.old}, in the review “${data.title}”${lines.length ? `:\n\`\`\`diff\n${lines.join('\n').slice(0, 1200)}\n\`\`\`` : '.'}`;
            const question = { full, thread: null, id: null };
            asked.push(question);
            problem.textContent = '';
            const thread = el('div', 'review-thread');
            thread.append(el('strong', '', words), el('p', 'review-dim', `Waiting for @${agent}. The answer also comes in the channel.`));
            question.thread = thread;
            send.disabled = true;
            try { question.id = await ReviewShare.post(channel, full) ?? question.id; form.before(thread); field.value = ''; }
            catch (error) { problem.textContent = error.message; asked.splice(asked.indexOf(question), 1); }
            finally { send.disabled = false; }
        };
        box.append(form);
    }
    /** How this agent is called in this channel. */
    function tag(agent) {
        const { owner } = open.from;
        if (owner) return `${owner}/${agent}`;
        return window.Shared?.is(activeChannel) || window.Shared?.host(activeChannel) ? Shared.agentTag(agent) : agent;
    }
    /** Every new message: finds the number of our question, then its answer. */
    function message(m) {
        for (const q of open?.asked || []) {
            if (q.id === null && m.text === q.full) q.id = m.id;
            else if (q.id !== null && m.reply_to === q.id) {
                q.thread.querySelector('.review-dim')?.remove();
                q.thread.append(el('span', 'review-dim', `@${m.sender}`), el('p', '', m.text));
            }
        }
    }

    let last = null;
    function channel() { if (activeChannel !== last) { last = activeChannel; $('review-card').hidden = true; refresh(); } }
    window.Reviews = { refresh, show, display, message, channel };
})();
