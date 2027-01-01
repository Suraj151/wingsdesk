// Change review: an agent explains a change, and this window shows it at the lines Git really changed.
// GET /api/reviews?channel= -> {reviews: [{id, title, agent, created, channel}]}, newest first
// GET /api/reviews/ID -> the same with problem, fix, tests, questions, steps, files, outdated, folder, head
// GET /api/reviews/ID/file?path= -> {diff, edits, binary, truncated, outdated}. Event: reviews_changed.
// An explained file (kind "file") has the same shape: the whole file, with one place per explanation. POST the same path to save an edit.
// Everything an agent wrote is text, never HTML. Files, lines and "not explained" come from Git.
(function () {
    'use strict';
    const LINES = 800, SEEN = 'wingsdesk.reviews-closed';
    const $ = id => document.getElementById(id);
    let open = null;  // the review on screen: {data, dialog, parts, path, places, at, talk}
    // Questions, answers and unsent words stay with their change while this page is open. review id -> {asked, drafts}
    const talks = new Map();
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
        if (!r.ok) throw Object.assign(new Error(r.status === 404 ? 'This review or file is no longer available.'
            : r.status === 409 ? 'This review belongs to another folder. Choose that folder in Changes, then open it again.' : 'The review could not be read. Try again.'), { status: r.status });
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
        let data = {};
        try { data = await LastRead('reviews', channel, () => read('?channel=' + encodeURIComponent(channel)), 'review-list', () => { if (channel === activeChannel) refresh(); }); } catch { /* none to show */ }
        if (mine !== ticket || channel !== activeChannel) return;
        list = data.reviews || [];
        const wait = waits.get(channel);
        if (wait && list.some(r => r.created >= wait.since)) waits.delete(channel);
        card();
        panel(list, data.next);
    }
    /** In the Changes panel: every review of this channel, also the hidden ones. */
    function panel(rows = list, next, previous = []) {
        const box = $('review-list');
        box.hidden = !list.length;
        box.replaceChildren(el('h3', '', 'Past reviews'));
        for (const r of rows) {
            const b = button('', () => show(r.id), 'review-item');
            b.append(el('span', 'review-item-title', r.title), el('span', 'review-dim', [r.workspace?.name, `@${r.agent}`, ago(r.created)].filter(Boolean).join(' · ')));
            box.append(b);
        }
        const mine = ticket, channel = activeChannel;
        async function go(before, stack) {
            const params = new URLSearchParams({channel, before});
            try {
                const data = await read('?' + params);
                if (mine !== ticket || activeChannel !== channel || !controls.isConnected) return;
                panel(data.reviews, data.next, stack);
                box.scrollTop = 0;
            } catch (error) { if (controls.isConnected) showToast(error.message, 'error'); }
        }
        const controls = el('div');
        if (previous.length) controls.append(button('Newer reviews',
            () => go(previous.at(-2) || '', previous.slice(0, -1)), 'review-plain'));
        if (next) controls.append(button('Older reviews', () => go(next, [...previous, next]), 'review-plain'));
        if (controls.childElementCount) box.querySelector('h3').after(controls);
    }
    function card() {
        const box = $('review-card'), first = list[0], wait = waits.get(activeChannel);
        if (wait) return preparing(box, wait);
        box.replaceChildren();
        box.hidden = !first || closed().includes(first.id);
        if (box.hidden) return;
        const words = el('span', 'review-card-words');
        words.title = first.title;
        words.append(el('strong', '', first.title), el('span', 'review-dim', ` · explained by @${first.agent} · ${ago(first.created)}`));
        const x = button('×', () => { localStorage.setItem(SEEN, JSON.stringify([first.id, ...closed()].slice(0, 50))); card(); }, 'review-x');
        x.setAttribute('aria-label', 'Hide this review. It stays in the list.');
        x.title = 'Hide';
        box.append(el('span', 'review-tag', first.kind === 'file' ? 'Explained file' : 'Change review'), words);
        box.append(button(first.kind === 'file' ? 'Open file' : 'Open review', () => show(first.id), 'review-main'), x);
    }

    // --- While an agent makes a review: the same card says so, until the review is there or nobody works on it any more ---

    const waits = new Map();  // channel -> {since, kind, agents, started, idle, answered, problem}
    const LONGEST = 30 * 60;  // seconds; nothing is announced for ever
    let status = null, clock = 0;

    // A request starts with its verb: "show me the changes", "@codex can you please explain this file".
    const REQUEST = /^(?:(?:@[\w/-]+|and|now|then|ok|okay|hi|hello|hey|please|pls|kindly|can|could|would|will|you|both|i|want|need|like|to|also|just|let|us)[\s,:]+)*(show|review|explain)\b(?!\s+(?:window|button|card|option|view)\b)(.*)$/i;
    /** What a person asks for: 'file', 'changes' or nothing. Talking about a review is not asking for one. */
    function wanted(m) {
        const place = (m.metadata?.refs || []).some(r => ['workspace', 'file', 'folder'].includes(r.type));
        for (const part of (m.text || '').split(/[\n!?;]+|[.,]\s+/)) {
            const [, verb, rest] = part.trim().match(REQUEST) || [];
            if (!verb) continue;
            if (/^.{0,60}\b(changes?|diff)\b(?!\s+(?:window|button|card|option|view)\b)/i.test(rest)) return 'changes';
            if (/explain/i.test(verb) && (place || /^.{0,60}\bfiles?\b/i.test(rest))) return 'file';
            if (/review/i.test(verb) && place) return 'changes';
        }
        return '';
    }
    /** The local agents that a message goes to. Without a name it goes to everyone. */
    function asked(m) {
        if (Array.isArray(m.metadata?.asked)) return m.metadata.asked;
        const known = Object.keys(window.agentConfig || {}), tags = [...m.text.matchAll(/(?:^|[^\w/])@([\w-]+)(?![\w/-])/g)].map(t => t[1].toLowerCase());
        const named = known.filter(n => tags.includes(n.toLowerCase()));
        return named.length ? named : (window.Recipients?.running() || []).filter(n => !n.includes('/'));
    }
    function waitFor(m) {
        const where = m.channel || 'general', wait = waits.get(where), person = m.type === 'chat' && m.origin !== 'guest' && !resolveAgent(m.sender) && !(m.sender in baseColors);
        if (wait && wait.agents.includes(m.sender)) wait.answered.add(m.sender);
        if (!person || window.Shared?.is(where) || Date.now() / 1000 - m.timestamp > LONGEST) return;
        const kind = wanted(m);
        if (kind) begin(where, kind, asked(m), m.timestamp);
    }
    function begin(where, kind, agents, since) {
        if (!agents.length) return;
        waits.set(where, { since, kind, agents: [...agents], started: new Set(), idle: new Map(), answered: new Set(), problem: '' });
        check();
    }
    /** Nobody works on it any more: an answer in the chat explains itself, anything else is said here. */
    function check() {
        const now = Date.now() / 1000;
        for (const [where, wait] of waits) {
            if (wait.problem) continue;
            let offline = 0;
            const left = wait.agents.filter(n => {
                if (!status) return true;  // not told yet
                const is = status[n];
                if (!is?.available) { offline++; return false; }
                if (is.busy) { wait.started.add(n); wait.idle.delete(n); }
                else if (!wait.idle.has(n)) wait.idle.set(n, now);
                const still = wait.idle.has(n) ? now - wait.idle.get(n) : 0;
                return !(wait.answered.has(n) ? still >= 5 : wait.started.has(n) && still >= 15);
            });
            if (left.length && now - wait.since < LONGEST) wait.left = left;
            else if (wait.answered.size) waits.delete(where);
            else {
                const who = names(wait.agents), one = wait.agents.length === 1;
                wait.problem = offline === wait.agents.length ? `${who} ${one ? 'is' : 'are'} offline. Start ${one ? 'the agent' : 'an agent'} and ask again.`
                    : `${who} stopped without ${wait.kind === 'file' ? 'an explanation' : 'a review'}. Please ask again.`;
            }
        }
        clearTimeout(clock);
        if ([...waits.values()].some(w => !w.problem)) clock = setTimeout(check, 2000);
        card();
        updateNeeds();
    }
    const names = list => { const all = list.map(n => window.agentConfig?.[n]?.label || n); return all.length > 2 ? 'The agents' : all.join(' and '); };
    function preparing(box, wait) {
        const who = wait.left || wait.agents, spent = Math.floor((Date.now() / 1000 - wait.since) / 60);
        const begun = who.some(n => wait.started.has(n)) || Date.now() / 1000 - wait.since < 60;
        const text = wait.problem || (begun ? `${names(who)} ${who.length > 1 ? 'are' : 'is'} preparing the ${wait.kind === 'file' ? 'explanation' : 'review'}…`
            : `${names(who)} ${who.length > 1 ? 'have' : 'has'} not answered yet.`);
        let words = box.querySelector('.review-waiting');
        box.hidden = false;
        if (!words) {  // drawn once, so that a screen reader says each sentence once
            words = el('span', 'review-card-words review-waiting');
            words.setAttribute('role', 'status');
            const x = button('×', () => { waits.delete(activeChannel); card(); }, 'review-x');
            x.setAttribute('aria-label', 'Hide this notice. The agent goes on.');
            x.title = 'Hide';
            box.replaceChildren(el('span', 'review-tag'), words, el('span', 'review-dim review-spent'), x);
        }
        box.querySelector('.review-tag').textContent = wait.kind === 'file' ? 'Explained file' : 'Change review';
        if (words.textContent !== text) words.textContent = text;
        box.querySelector('.review-spent').textContent = !wait.problem && spent ? `${spent} min` : '';
    }
    Hub.on('status', e => { status = e.data || {}; if (waits.size) check(); });
    Hub.on('asked', e => {  // an Ask button under a message that had reached nobody
        const row = messageRow(e.id), kind = row && wanted({ text: row.dataset.rawText, metadata: { refs: row.tagRefs } });
        if (kind && e.asked?.length) begin(row.dataset.channel || 'general', kind, e.asked, Date.now() / 1000);
    });

    // --- The window: the changed files, and one whole file with its changes ---

    async function show(id) {
        const channel = activeChannel;
        try {
            const data = await Busy.wait('Opening review…', read('/' + encodeURIComponent(id))), from = { file: (path, signal) => read(`/${encodeURIComponent(id)}/file?path=${encodeURIComponent(path)}&full=1`, signal) };
            if (channel !== activeChannel) return;
            if (data.kind === 'file') from.save = (path, version, text) => save(id, path, version, text);
            else from.action = ['Share…', () => ReviewShare.choose(open.data, open.dialog)];
            display(data, from);
        } catch (e) { showToast(e.message, 'error'); }
    }
    async function save(id, path, version, text) {
        const r = await fetch(`/api/reviews/${encodeURIComponent(id)}/file`, { method: 'POST', headers: { 'X-Session-Token': window.__SESSION_TOKEN__ || '', 'Content-Type': 'application/json' }, body: JSON.stringify({ path, version, text }) });
        const got = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(got.error || 'The file could not be saved.');
        return got;
    }

    /** One window for a review of this computer and for a shared one. `from`: {file(path, signal), action, note, owner, shared}. */
    function display(data, from) {
        if (!closeReader()) return;
        const d = el('dialog', 'review-dialog');
        d.setAttribute('aria-labelledby', 'review-title');
        const parts = { head: el('div', 'review-head'), details: el('section', 'review-details'), side: el('nav', 'review-side'), main: el('section', 'review-file-view') };
        parts.details.id = 'review-details';
        parts.details.hidden = true;
        parts.side.setAttribute('aria-label', data.kind === 'file' ? 'Explanations and files' : 'Changed files');
        const body = el('div', 'review-body');
        body.append(parts.side, parts.main);
        d.append(parts.head, parts.details, body);
        const talkKey = data.id || from.draftKey;
        const mine = open = { data, from, dialog: d, parts, path: null, at: -1, talk: talks.get(talkKey) || { asked: [], drafts: new Map() } };
        if (talkKey) talks.set(talkKey, mine.talk);
        // Escape or × with unsaved words asks once.
        mine.leave = () => !mine.unsaved?.() || window.confirm('Close without saving your edit?');
        d.addEventListener('cancel', e => { if (!mine.leave()) e.preventDefault(); });
        d.addEventListener('close', () => { document.removeEventListener('selectionchange', mine.marked); mine.load?.abort(); mine.watch?.disconnect(); d.remove(); if (open === mine) open = null; });
        head();
        details();
        openReader(d);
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
        const x = button('×', () => { if (open.leave()) dialog.close(); }, 'review-x');
        x.setAttribute('aria-label', 'Close');
        parts.head.append(words);
        const old = parts.warn = el('span', 'review-warn', 'Out of date');
        old.title = `The code changed after @${data.agent} explained it. Ask again for a fresh one.`;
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
        const file = data.kind === 'file';
        if (data.outdated) fact('Out of date', `The code changed after this was written. Ask @${data.agent} ${file ? 'to explain it again' : 'to show the changes again'}.`);
        if (!file) fact('Problem', data.problem, 'Not described.');
        fact(file ? 'What it is for' : 'What changed', data.fix, 'Not described.');
        if (!file) fact(`Tests, reported by @${data.agent}`, data.tests, 'No tests reported.');
        if (data.questions.length) fact('Open questions', data.questions);
        const lost = data.steps.filter(s => s.state !== 'matched');
        if (lost.length) fact('Explanations that no longer fit the code', lost.map(s => `${s.path}: ${s.note} (@${s.agent})`));
        fact('Explained by', `${names.map(n => '@' + n).join(', ')} · ${ago(data.created)}`);
    }

    /** How many places of a file no agent explained. A file without lines counts once, unless a step names it. */
    const bare = f => f.edits.length ? f.edits.filter(e => !e.explained).length : open.data.steps.some(s => s.path === f.path) ? 0 : 1;
    const unchecked = f => f.truncated && !f.edits.length && !f.binary;
    const MARKS = 'wingsdesk.reviewed-files';
    function reviewedKeys() {
        try {
            const saved = JSON.parse(localStorage.getItem(MARKS));
            return new Set(Array.isArray(saved) ? saved : []);
        } catch { return new Set(); }
    }
    function progress(now, got, bar) {
        const file = now.data.files.find(f => f.path === now.path);
        if (!file || now.from.shared) return;
        // A fresh read may be newer than the file list.
        if (file.review_key !== got.review_key) {
            file.review_key = got.review_key;
            side();
        }
        if (!got.review_key) return;
        const toggle = button('', () => {
            const saved = reviewedKeys();
            if (!saved.delete(got.review_key)) saved.add(got.review_key);
            try { localStorage.setItem(MARKS, JSON.stringify([...saved].slice(-1500))); }
            catch { showToast('Could not save review progress on this device.', 'error'); return; }
            update();
            side();
        }, 'review-plain review-mark');
        function update() {
            const on = reviewedKeys().has(got.review_key);
            toggle.textContent = on ? '✓ Reviewed' : 'Mark reviewed';
            toggle.title = on ? 'Mark this file as unread' : 'Remember this version on this device';
            toggle.setAttribute('aria-pressed', String(on));
        }
        update();
        bar.append(toggle);
    }
    function side() {
        const { data, parts, path, step } = open;
        const item = (on, act, mark, title, detail, news) => {
            const b = button('', act, 'review-item' + (on ? ' active' : '')), words = el('span', 'review-item-words');
            b.setAttribute('aria-current', String(on));
            words.append(el('span', 'review-item-title', title), ...(detail ? [el('span', 'review-dim', detail)] : []));
            if (news) words.append(el('span', 'review-new', 'New answer'));
            b.append(mark, words);
            return b;
        };
        const news = (path, title) => open.talk.asked.some(q => q.news && q.path === path && q.title === title);
        parts.side.replaceChildren();
        const saved = reviewedKeys(), reviewed = new Set(data.files.filter(f => f.review_key && saved.has(f.review_key)).map(f => f.path));
        const finished = open.remaining && reviewed.size === data.files.length;
        for (const arrow of open.bar?.querySelectorAll('.review-x') || []) {
            arrow.disabled = !!finished;
            arrow.title = finished ? 'All files reviewed. Choose Show all files to navigate again.' : arrow.getAttribute('aria-label');
        }
        if (reviewed.size || open.remaining) {
            const filter = button(open.remaining ? 'Show all files' : 'Hide reviewed', () => {
                open.remaining = !open.remaining;
                side();
                parts.side.querySelector('.review-filter')?.focus();
            }, 'review-plain review-filter');
            parts.side.append(el('span', 'review-dim', reviewed.size + ' of ' + data.files.length + ' reviewed '), filter);
            if (finished) {
                const done = el('p', 'review-dim', 'All files reviewed. Choose Show all files to navigate again.');
                done.setAttribute('role', 'status');
                parts.side.append(done);
            }
        }
        const visible = f => !open.remaining || !reviewed.has(f.path);
        const steps = data.steps.filter(s => s.state === 'matched' && visible(s));
        if (steps.length) parts.side.append(el('h3', '', data.kind === 'file' ? 'Step by step' : 'What was changed'), ...steps.map((s, i) =>
            item(s === step, () => view(s.path, s), el('span', 'review-num', String(i + 1)), s.title, `${s.path.split('/').pop()} · @${s.agent}`, news(s.path, s.title))));
        const base = f => f.path.split('/').pop();
        const twice = f => data.files.some(o => o !== f && base(o) === base(f));
        const kind = f => f.status === 'conflicted' ? 'Conflicting' : f.status === 'deleted' ? 'Deleted' : f.status === 'added' || f.status === 'untracked' ? 'New' : 'Changed';
        if (data.kind === 'file') {
            parts.side.append(el('h3', '', data.files.length === 1 ? 'File' : `Files (${data.files.length})`), ...data.files.map(f =>
                item(!step && path === f.path, () => view(f.path), el('span', 'review-num', '#'), base(f), twice(f) ? f.path : '', news(f.path))));
        } else for (const name of ['Conflicting', 'Changed', 'New', 'Deleted']) {
            const files = data.files.filter(f => kind(f) === name && visible(f));
            if (!files.length) continue;
            parts.side.append(el('h3', '', `${name} files (${files.length})`));
            for (const f of files) {
                const cut = f.path.lastIndexOf('/') + 1, missing = bare(f);
                const mark = el('span', `changes-status s-${f.status}`, ({ Conflicting: '!', New: 'A', Deleted: 'D' })[name] || 'M');
                mark.title = name === 'Changed' ? 'Modified' : name;
                const b = item(!step && path === f.path, () => view(f.path), mark,
                    f.path.slice(cut), [twice(f) ? f.path.slice(0, Math.max(0, cut - 1)) : '', unchecked(f) ? 'not checked' : missing ? `${missing} not explained` : ''].filter(Boolean).join(' · '), news(f.path));
                b.title = `${f.path}\n${f.binary ? 'Not a text file' : `${many(f.additions ?? 0, 'line', 'lines')} added, ${f.deletions ?? 0} removed`}`;
                if (reviewed.has(f.path)) b.querySelector('.review-item-words').append(el('span', 'review-dim', '✓ Reviewed'));
                parts.side.append(b);
            }
        }
        if (data.truncated) parts.side.append(el('p', 'review-dim', 'This change is very large. Some files or lines were not checked.'));
        parts.side.querySelector('.active')?.scrollIntoView({ block: 'nearest' });
    }

    /** Opens a file at its first or last change, or at a step, whose explanation is then open. */
    async function view(path, from = 'first') {
        if (!open.leave()) return;
        open.unsaved = null;
        const now = open, { parts, data } = now, wanted = from.rows ? from : null;
        Object.assign(now, { path, at: -1, places: [], step: wanted, total: 0, more: () => false });
        now.load?.abort();
        now.watch?.disconnect();
        const load = now.load = new AbortController();
        for (const q of now.talk.asked) if (q.path === path && q.title === wanted?.title) q.news = false;
        side();
        const bar = el('div', 'review-file'), count = now.count = el('span', 'review-dim');
        const arrow = (by, sign, name) => { const b = button(sign, () => step(by), 'review-x'); b.title = name; b.setAttribute('aria-label', name); return b; };
        const whole = data.kind === 'file';
        now.bar = bar;
        bar.append(el('strong', '', path), ...(whole ? [] : [el('span', 'review-key was', 'Before'), el('span', 'review-key now', 'Now')]), count,
            ...(whole ? [button('Back', () => step(-1), 'review-plain'), button('Next', () => step(1), 'review-main')] : [arrow(-1, '↑', 'Previous change'), arrow(1, '↓', 'Next change')]));
        const wait = el('p', 'review-empty', 'Opening the file…');
        parts.main.replaceChildren(bar, wait);
        let got;
        try { got = await Busy.wait('Loading file…', now.from.file(path, load.signal)); }
        catch (e) { if (!load.signal.aborted) wait.textContent = e.message; return; }
        if (load.signal.aborted || open !== now) return;
        if (got.outdated) parts.warn.hidden = false;
        if (!whole) progress(now, got, bar);
        if (got.images?.old || got.images?.new) { wait.replaceWith(pictures(got.images)); return; }
        if (got.binary || !got.diff) { wait.textContent = got.missing ? 'The code of this file was not shared. Its explanations are on the left.' : got.binary ? 'This is not a text file, so there are no lines to show.' : 'This file has no changed lines now.'; return; }
        wait.remove();
        if (whole) tools(now, got);
        const steps = (got.steps || data.steps).filter(s => s.path === path && s.state === 'matched');
        const places = new Map(got.edits.map((e, i) => [e.row, { ...e, i, notes: steps.filter(s => s.rows.includes(e.row)) }]));
        const box = el('div', 'changes-lines review-lines' + (whole ? ' whole' : ''));
        const paint = Code.painter(path, got.diff);
        const diff = Changes.diffLines(got.diff, (row, n) => {
            row.dataset.row = n;
            if (!paint(row)) return;
            if (whole && wanted && n > wanted.start && n <= wanted.end + 1) row.classList.add('told');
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
        if (whole) for (const q of now.talk.asked) if (q.path === path && q.lines) lineBox(now, q.lines);
        count.textContent = whole ? now.total ? many(now.total, 'explanation', 'explanations') : 'No explanation fits this version' : many(now.total, 'change', 'changes');
        if (!now.total) return;
        const same = s => wanted && s.title === wanted.title && s.note === wanted.note && s.agent === wanted.agent;
        const all = [...places.values()], found = wanted ? all.findIndex(p => p.notes.some(same)) : -1;
        goTo(found >= 0 ? found : from === 'last' ? now.total - 1 : 0);
        const label = found >= 0 && now.places[found]?.querySelectorAll('.review-label')[all[found].notes.findIndex(same)];
        if (label && label.getAttribute('aria-expanded') !== 'true') label.click();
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
        const told = open.data.steps.filter(s => s.state === 'matched');
        open.count.textContent = open.data.kind === 'file' ? open.step ? `${told.indexOf(open.step) + 1} of ${told.length}` : many(told.length, 'explanation', 'explanations') : `Change ${i + 1} of ${open.total}`;
        place.scrollIntoView({ block: 'center' });
    }
    /** To the next change, also when it is in the next file. */
    function step(by) {
        if (open.data.kind === 'file') {  // in the order in which the agent tells it
            const told = open.data.steps.filter(s => s.state === 'matched'), at = told.indexOf(open.step);
            if (told.length) { const s = told[(at + by + told.length) % told.length]; view(s.path, s); }
            return;
        }
        const to = open.at + by;
        if (to >= 0 && to < open.total) return goTo(to);
        const files = open.data.files, at = files.findIndex(f => f.path === open.path), saved = reviewedKeys();
        for (let n = 1; n <= files.length; n++) {
            const next = files[(at + by * n + files.length) % files.length];
            if (!open.remaining || !saved.has(next.review_key)) return view(next.path, by < 0 ? 'last' : 'first');
        }
    }

    // --- The labels above a change. One click explains, another closes it. ---

    function labels(place, row) {
        const line = el('div', 'review-labels'), bodies = el('div', 'review-bodies');
        const open1 = (label, make, title) => {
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
            const key = keyOf(open.path, place, title);
            if (open.talk.drafts.has(key) || open.talk.asked.some(q => q.key === key)) b.click();  // a talk is never hidden
        };
        for (const s of place.notes) open1(open.data.kind === 'file' ? s.title : 'What changed?', box => {
            box.append(el('strong', '', s.title), el('p', '', s.note), el('span', 'review-dim', `Explained by @${s.agent}`));
            question(box, s.agent, 'Ask more about this', row, place, s.title);
        }, s.title);
        if (!place.notes.length) open1('What’s this?', box => {
            box.append(el('p', 'review-dim', 'No agent has explained this change yet.'));
            question(box, open.data.agent, 'What is this change, and why?', row, place);
        });
        const all = el('div', 'review-place');
        all.append(line, bodies);
        return all;
    }

    const keyOf = (path, place, title) => JSON.stringify([path, place.new, place.old, place.added, title]);

    /** Asks in the channel, as a normal message. The answer shows here as well. */
    function question(box, agent, text, row, place, title, lines) {
        if (open.from.main) return;  // a preview: nobody else has this review yet
        const form = el('form', 'review-ask'), field = el('input'), send = el('button', 'review-main', `Ask @${agent}`), whom = tag(agent), problem = el('span', 'review-warn-text');
        field.maxLength = 1000;
        field.placeholder = text;
        field.setAttribute('aria-label', text);
        send.type = 'submit';
        form.append(field, send, problem);
        const { data, path, from, talk: { asked, drafts } } = open, key = keyOf(path, place, title), channel = activeChannel, whole = data.kind === 'file';
        // Code goes into a channel with other people only from a review that was shared there.
        const quote = from.shared || !(window.Shared?.is(channel) || window.Shared?.host(channel));
        field.value = drafts.get(key) || '';
        field.oninput = () => { if (field.value) drafts.set(key, field.value); else drafts.delete(key); };
        form.onsubmit = async e => {
            e.preventDefault();
            const words = field.value.trim() || (place.notes.length ? '' : text);
            if (!words) return field.focus();
            const code = [];
            for (let r = quote && !whole ? row : null; r && code.length < place.added + place.removed && code.length < 12; r = r.nextElementSibling) code.push(r.lastChild.textContent);
            const full = `@${whom} ${words}\n\nAbout \`${path}\`, ${place.added > 1 && whole ? `lines ${place.new}–${place.new + place.added - 1}` : `line ${place.new || place.old}`}, in ${whole ? 'the explained file' : 'the review'} “${data.title}”${code.length ? `:\n\`\`\`diff\n${code.join('\n').slice(0, 1200)}\n\`\`\`` : '.'}`;
            const question = { full, thread: null, id: null, key, path, title, lines };
            asked.push(question);
            problem.textContent = '';
            const thread = el('div', 'review-thread');
            thread.append(el('strong', '', words), el('p', 'review-dim', `Waiting for @${agent}. The answer also comes in the channel.`));
            question.thread = thread;
            send.disabled = true;
            try { question.id = await Busy.wait('Sending question…', ReviewShare.post(channel, full)) ?? question.id; drafts.delete(key); field.value = ''; if (form.isConnected) form.before(thread); }
            catch (error) { problem.textContent = error.message; asked.splice(asked.indexOf(question), 1); }
            finally { send.disabled = false; }
        };
        box.append(...asked.filter(q => q.key === key).map(q => q.thread), form);
    }
    // --- An explained file: ask about marked lines, and a small edit ---

    /** Questions about marked lines stand under the last of them. */
    function lineBox(now, lines) {
        const [from, to] = lines, rowOf = () => now.parts.main.querySelector(`.review-lines .changes-line[data-row="${to + 1}"]`);
        while (!rowOf() && now.more()) { /* lines further down */ }
        const id = `${from}-${to}`, there = now.parts.main.querySelector(`.review-asked[data-lines="${id}"]`);
        if (there || !rowOf()) return there;
        const box = el('div', 'review-note review-asked');
        box.dataset.lines = id;
        box.append(el('strong', '', from === to ? `Line ${from}` : `Lines ${from} to ${to}`));
        question(box, now.data.agent, 'What does this do, and why?', null, { new: from, added: to - from + 1, removed: 0, notes: [] }, undefined, lines);
        rowOf().after(box);
        return box;
    }

    function tools(now, got) {
        const { bar, parts } = now;
        const ask = button('Ask about these lines', () => {
            parts.main.querySelectorAll('.review-asked:not(:has(.review-thread))').forEach(b => b.remove());
            const box = lineBox(now, now.lines);
            ask.hidden = true;
            getSelection().removeAllRanges();
            box?.querySelector('input')?.focus();
            box?.scrollIntoView({ block: 'nearest' });
        }, 'review-plain review-ask-lines');
        ask.hidden = true;
        document.removeEventListener('selectionchange', now.marked);
        now.marked = () => {
            const range = getSelection().rangeCount ? getSelection().getRangeAt(0) : null;
            const row = node => (node?.nodeType === 1 ? node : node?.parentElement)?.closest('.review-lines .changes-line.ctx');
            const a = range && !range.collapsed && row(range.startContainer), b = a && (row(range.endContainer) || a);
            if (!a || !parts.main.contains(a)) { if (!ask.matches(':focus, :active')) ask.hidden = true; return; }
            // A selection that ends at the very start of a line doesn't mean that line.
            const numbers = [a, b].map(r => Number(r.dataset.row) - 1);
            const ends = b !== a && range.endOffset === 0 && numbers[1] > numbers[0];
            now.lines = [numbers[0], Math.max(numbers[0], numbers[1] - (ends ? 1 : 0))];
            now.last = b;
            ask.textContent = now.lines[0] === now.lines[1] ? `Ask about line ${now.lines[0]}` : `Ask about lines ${now.lines[0]} to ${now.lines[1]}`;
            ask.hidden = false;
        };
        document.addEventListener('selectionchange', now.marked);
        ask.onmousedown = e => e.preventDefault();  // keeps the lines marked
        bar.append(ask);
        if (now.from.save) bar.append(button('Edit', () => editor(now, got), 'review-plain review-edit'));
    }

    /** The text of the file in one field. First the owner sees what changes, then saves. */
    function editor(now, got) {
        const { parts, path } = now, old = got.diff.split('\n').slice(1, -1).map(l => l.slice(1).replace(/\r$/, ''));
        const before = old.join('\n') + (got.ended ? '\n' : ''), field = el('textarea', 'review-editor'), problem = el('p', 'review-warn-text');
        const bar = el('div', 'review-file'), seen = el('div', 'changes-lines review-lines review-preview');
        const at = now.places[now.at]?.nextElementSibling?.dataset.row - 1 || 1;
        field.value = before;
        field.spellcheck = false;
        field.wrap = 'off';
        field.setAttribute('aria-label', `Text of ${path}`);
        now.watch?.disconnect();
        now.more = () => false;
        now.unsaved = () => field.value !== before;
        seen.hidden = true;
        problem.setAttribute('role', 'alert');
        const back = () => { now.unsaved = null; view(path, now.step || 'first'); };
        const cancel = button('Cancel', () => { if (now.leave()) back(); }, 'review-plain');
        const look = button('See my change', () => {
            problem.textContent = '';
            if (seen.hidden && !now.unsaved()) { problem.textContent = 'Nothing is changed yet.'; return field.focus(); }
            seen.hidden = !seen.hidden;
            field.hidden = !seen.hidden;
            send.hidden = seen.hidden;
            look.textContent = seen.hidden ? 'See my change' : 'Keep editing';
            look.className = seen.hidden ? 'review-main' : 'review-plain';
            if (seen.hidden) return field.focus();
            const text = difference(old, field.value.replace(/\n$/, '').split('\n')), diff = Changes.diffLines(text, Code.painter(path, text));
            seen.replaceChildren(diff.next(Infinity));
            send.focus();
        }, 'review-main');
        const send = button('Save', async () => {
            send.disabled = look.disabled = true;
            problem.textContent = '';
            try {
                const done = await Busy.wait('Saving file…', now.from.save(path, got.version, field.value));
                if (open !== now) return;
                now.unsaved = null;
                const fresh = await read('/' + encodeURIComponent(now.data.id));
                if (open !== now) return;
                Object.assign(now.data, { steps: fresh.steps, files: fresh.files, outdated: fresh.outdated });
                await view(path);
                showToast(`Saved ${path}: ${many(done.added, 'line', 'lines')} added, ${done.removed} removed.`);
            } catch (e) { problem.textContent = e.message; }
            finally { send.disabled = look.disabled = false; }
        }, 'review-main review-save');
        send.hidden = true;
        bar.append(el('strong', '', path), cancel, look, send);
        parts.main.replaceChildren(bar, problem, field, seen);
        field.focus();
        const start = old.slice(0, at - 1).join('\n').length + (at > 1 ? 1 : 0);
        field.setSelectionRange(start, start);
        field.scrollTop = Math.max(0, (at - 6) * parseFloat(getComputedStyle(field).lineHeight));
    }
    /** What was edited, as one block with three lines around it. */
    function difference(a, b) {
        let top = 0, tail = 0;
        while (top < Math.min(a.length, b.length) && a[top] === b[top]) top++;
        while (tail < Math.min(a.length, b.length) - top && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
        const from = Math.max(0, top - 3), after = a.slice(a.length - tail, a.length - tail + 3);
        return [`@@ -${from + 1} +${from + 1} @@`, ...a.slice(from, top).map(l => ' ' + l), ...a.slice(top, a.length - tail).map(l => '-' + l),
            ...b.slice(top, b.length - tail).map(l => '+' + l), ...after.map(l => ' ' + l)].join('\n') + '\n';
    }

    /** How this agent is called in this channel. */
    function tag(agent) {
        const { owner } = open.from;
        if (owner) return `${owner}/${agent}`;
        return window.Shared?.is(activeChannel) || window.Shared?.host(activeChannel) ? Shared.agentTag(agent) : agent;
    }
    /** Every new message: finds the number of our question, then its answer. */
    function message(m) {
        waitFor(m);
        for (const { asked } of talks.values()) for (const q of asked) {
            if (q.id === null && m.text === q.full) q.id = m.id;
            else if (q.id !== null && m.reply_to === q.id) {
                q.thread.querySelector('.review-dim')?.remove();
                q.thread.append(el('span', 'review-dim', `@${m.sender}`), el('p', '', m.text));
                if (open?.talk.asked !== asked || q.thread.isConnected && (!q.title || open.step?.title === q.title)) continue;
                q.news = true;  // it belongs to another change than the one on screen
                side();
            }
        }
    }

    let last = null;
    const fresh = new Set();  // own channels with a review that was not seen yet
    /** A review was saved. In another channel it gets a mark on the channel's row. */
    function changed(where) {
        if (!where || where === activeChannel) return refresh();
        const wait = waits.get(where);
        if (wait && !wait.problem) waits.delete(where);
        fresh.add(where);
        updateNeeds();
    }
    const marks = name => [...fresh.has(name) ? ['A review is ready'] : [], ...waits.get(name)?.problem ? [waits.get(name).problem] : []];
    Hub.on('channel_renamed', e => {
        if (waits.has(e.old_name)) { waits.set(e.new_name, waits.get(e.old_name)); waits.delete(e.old_name); }
        if (fresh.delete(e.old_name)) fresh.add(e.new_name);
        if (last === e.old_name) last = e.new_name;
    });
    Hub.on('channel_deleted', e => { waits.delete(e.name); fresh.delete(e.name); });
    function channel() { fresh.delete(activeChannel); if (activeChannel !== last) { last = activeChannel; list = []; $('review-card').hidden = true; if (waits.has(last)) card(); refresh(); } }
    window.Reviews = { refresh, changed, waits: marks, show, display, message, channel, wanted };
})();
