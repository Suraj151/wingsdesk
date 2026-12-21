// expectations.js -- what you expected and what came of it, in one line under the answer (wingsdesk/server/expectations.py).
// The line stands under the newest answer that replies to your request, or under the request until there is one. It opens to your
// own words with the result and the proof. "Decisions" lists what holds for later work in the open channel.
// The server sends only which channel changed; the numbers of the open channel are fetched once for many changes, and rows are
// looked through at most once per frame, only when there is something to show.
// Stable selectors for tests: .expect-line[data-request], .expect-toggle, .expect-point[data-point], [data-expect=reject|scope|delete], #expect-decisions.
(function () {
    'use strict';
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const STATE = { delivered: 'Delivered', not_delivered: 'Not delivered', not_tested: 'Not tested', open: 'Open' };
    const SCOPE = { task: 'Only this request', channel: 'This channel', everywhere: 'All private channels' };
    const here = () => window.activeChannel || 'general';
    let counts = {}, countsOf = null, ticket = 0, timer = 0, frame = 0;
    const open = new Set();  // requests whose points are open

    async function ask(path, method = 'GET', body) {
        const r = await fetch('/api/expectations' + path, {
            method, cache: 'no-store', headers: { 'X-Session-Token': SESSION_TOKEN, ...(body ? { 'Content-Type': 'application/json' } : {}) },
            ...(body ? { body: JSON.stringify(body) } : {}),
        });
        const got = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof got.detail === 'string' ? got.detail : 'WingsDesk could not do this just now. Please try again.');
        return got;
    }

    async function load() {
        const channel = here(), mine = ++ticket;
        try {
            const got = await ask('/counts?channel=' + encodeURIComponent(channel));
            if (mine !== ticket || channel !== here()) return;
            counts = got.counts || {};
            countsOf = channel;
            place();
        } catch { /* the next change or channel switch asks again */ }
    }
    function changed() {
        clearTimeout(timer);
        timer = setTimeout(load, 150);
    }
    /** A message was drawn, or the channel changed. */
    function schedule() {
        if (frame) return;
        frame = requestAnimationFrame(() => {
            frame = 0;
            if (countsOf !== here()) load();
            else if (Object.keys(counts).length) place();
        });
    }

    const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
    function words(c) {
        const all = Object.keys(STATE).reduce((n, k) => n + (c[k] || 0), 0), out = [];
        if (c.delivered) out.push(c.delivered === all ? `${all === 1 ? '1 point' : `All ${all} points`} delivered` : `${c.delivered} of ${plural(all, 'point')} delivered`);
        if (c.not_delivered) out.push(`${c.not_delivered} not delivered`);
        if (c.not_tested) out.push(`${c.not_tested} not tested`);
        if (c.open) out.push(c.open === all ? `${plural(all, 'point')} noted` : `${c.open} open`);
        if (c.checked) out.push(c.checked === all ? 'checked by a second agent' : `${c.checked} checked by a second agent`);
        return out.join(' · ');
    }

    /** Puts each line where it belongs now. Rows stay as they are when nothing changed. */
    function place() {
        const box = document.getElementById('messages');
        if (!box) return;
        const at = new Map();
        for (const row of box.children) {
            const id = row.dataset.id;
            if (!id || (row.dataset.channel || 'general') !== here()) continue;
            if (counts[id] && !at.has(id)) at.set(id, row);
            const to = row.dataset.answers;
            if (to && counts[to]) at.set(to, row);  // rows are in order: the newest answer stays
        }
        for (const line of box.querySelectorAll('.expect-line')) {
            const row = at.get(line.dataset.request);
            if (!row && line.closest('.message')?.dataset.channel === here() || row && line.closest('.message') !== row) line.remove();
        }
        for (const [request, row] of at) {
            const bubble = row.querySelector('.chat-bubble');
            if (!bubble) continue;
            let line = [...bubble.querySelectorAll('.expect-line')].find(l => l.dataset.request === request);
            if (!line) {
                line = makeLine(request);
                bubble.append(line);
            }
            const c = counts[request], text = words(c), key = JSON.stringify(c);
            if (line.dataset.shown === key) continue;
            line.dataset.shown = key;
            line.dataset.state = c.not_delivered ? 'bad' : c.open || c.not_tested ? 'part' : 'good';
            line.querySelector('.expect-text').textContent = text;
            if (open.has(request)) fill(line);
        }
        if (window.autoScrollNow?.()) window.scrollToBottom?.(true);
    }

    function makeLine(request) {
        const line = el('div', 'expect-line'), toggle = el('button', 'expect-toggle');
        line.dataset.request = request;
        toggle.type = 'button';
        toggle.title = 'What you expected, in your words, and what came of it';
        toggle.append(el('span', 'expect-mark'), el('span', 'expect-text'));
        const more = el('div', 'expect-points');
        more.hidden = !open.has(request);
        toggle.setAttribute('aria-expanded', String(!more.hidden));
        toggle.onclick = () => {
            more.hidden = !more.hidden;
            toggle.setAttribute('aria-expanded', String(!more.hidden));
            if (more.hidden) open.delete(request);
            else { open.add(request); fill(line); }
        };
        line.append(toggle, more);
        return line;
    }

    async function fill(line) {
        const more = line.querySelector('.expect-points'), request = Number(line.dataset.request), channel = here();
        if (more.contains(document.activeElement) && more.querySelector('input')) return;  // a note is being written: it is not taken away
        const mine = line._ticket = (line._ticket || 0) + 1;
        try {
            const got = await ask(`?channel=${encodeURIComponent(channel)}&request=${request}`);
            if (mine !== line._ticket || !line.isConnected) return;
            const all = el('button', 'expect-link', 'All decisions of this channel');
            all.type = 'button';
            all.onclick = decisions;
            more.replaceChildren(...got.points.map(p => point(p, channel, request)), all);
        } catch (e) { if (mine === line._ticket) more.replaceChildren(el('div', 'expect-error', e.message)); }
    }

    function point(p, channel, request) {
        const box = el('div', 'expect-point');
        box.dataset.point = p.id;
        const report = request == null ? null : p.reports.find(r => r.request === request && r.channel === channel);
        const head = el('div', 'expect-words', `“${p.words}”`);
        box.append(head);
        if (request != null) {
            const state = report?.state || 'open';
            const result = el('div', 'expect-result');
            result.dataset.state = state;
            result.append(el('b', '', STATE[state]), document.createTextNode(report?.proof ? `: ${report.proof}` : ''));
            if (report) result.append(el('span', 'expect-by', ` (${report.by}${report.checked_by ? `, checked by ${report.checked_by}` : ''})`));
            box.append(result);
            if (report?.note) box.append(el('div', 'expect-note', `${report.rejected ? 'You' : 'The check'}: ${report.note}`));
        }
        box.append(el('div', 'expect-when', `${p.kind === 'keep' ? 'Must stay when' : 'Applies to'}: ${p.when}`));
        const tools = el('div', 'expect-tools');
        if (report && report.state !== 'not_delivered') {
            const no = el('button', 'expect-link', 'Not what I meant');
            no.type = 'button';
            no.dataset.expect = 'reject';
            no.onclick = () => rejectForm(box, tools, p, channel, request);
            tools.append(no);
        }
        const label = el('label', 'expect-scope', 'Holds for '), select = el('select');
        select.dataset.expect = 'scope';
        for (const [value, name] of Object.entries(SCOPE)) select.append(new Option(name, value, false, value === p.scope));
        select.onchange = () => act(box, () => ask(`/${p.id}/scope`, 'PUT', { scope: select.value }), () => { select.value = p.scope; });
        label.append(select);
        tools.append(label);
        if (p.asked_scope) tools.append(el('span', 'expect-hint', `${p.by} thinks this holds in all private channels. You decide.`));
        const gone = el('button', 'expect-link', 'Remove');
        gone.type = 'button';
        gone.dataset.expect = 'delete';
        gone.title = 'Agents no longer get this point';
        gone.onclick = () => {
            if (gone.dataset.sure) return act(box, () => ask(`/${p.id}`, 'DELETE'));
            gone.dataset.sure = '1';
            gone.textContent = 'Remove it?';
            gone.onblur = () => { delete gone.dataset.sure; gone.textContent = 'Remove'; };
        };
        tools.append(gone);
        box.append(tools);
        return box;
    }

    function rejectForm(box, tools, p, channel, request) {
        const form = el('form', 'expect-reject'), note = el('input'), send = el('button', 'expect-send', 'Save'), no = el('button', 'expect-link', 'Cancel');
        note.maxLength = 300;
        note.placeholder = 'What did you mean? (optional)';
        note.setAttribute('aria-label', 'What did you mean?');
        no.type = 'button';
        const back = () => { form.replaceWith(tools); tools.querySelector('[data-expect=reject]')?.focus(); };
        no.onclick = back;
        form.onkeydown = e => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); back(); } };
        form.onsubmit = e => {
            e.preventDefault();
            note.blur();
            act(box, () => ask(`/${p.id}/reject`, 'POST', { channel, request, note: note.value.trim() }));
        };
        form.append(note, send, no);
        tools.replaceWith(form);
        note.focus();
    }

    /** One change at a time; the result comes back as `expectations_changed` like a change from elsewhere. */
    async function act(box, call, undo) {
        if (box.dataset.busy) return;
        box.dataset.busy = '1';
        try { await call(); load(); if (box.closest('#expect-decisions')) decisions(); } catch (e) {
            undo?.();
            window.showToast?.(e.message, 'error');
        }
        delete box.dataset.busy;
        const line = box.closest('.expect-line');
        if (line) fill(line);
    }

    async function decisions() {
        const channel = here();
        let page = document.getElementById('expect-decisions');
        if (!page) {
            page = el('dialog');
            page.id = 'expect-decisions';
            page.setAttribute('aria-labelledby', 'expect-title');
            page.onclick = e => { if (e.target === page) page.close(); };
            page.onclose = () => page.remove();
            document.body.append(page);
        }
        const title = el('h2', '', `Decisions in #${channel}`), close = el('button', 'expect-link', 'Close'), list = el('div', 'expect-list');
        title.id = 'expect-title';
        close.type = 'button';
        close.onclick = () => page.close();
        const top = el('div', 'expect-top');
        top.append(title, close);
        try {
            const got = await ask('?channel=' + encodeURIComponent(channel));
            if (!page.isConnected) return;
            list.append(...got.points.map(p => point(p, channel, null)));
            if (!got.points.length) list.append(el('p', '', got.team ? 'Team channels don’t keep decisions yet.' : 'Nothing yet. When you decide something for later work, agents note it here in your words.'));
        } catch (e) { list.append(el('div', 'expect-error', e.message)); }
        page.replaceChildren(top, el('p', 'expect-hint', 'Your words, taken down by the agents. They get these when they start work here.'), list);
        if (!page.open) page.showModal();
    }

    window.Expect = {
        changed, decisions, schedule,
        /** From appendMessage: which request a message answers. */
        row(row, msg, self) {
            if (!self && msg.reply_to != null) row.dataset.answers = msg.reply_to;
            if (countsOf !== here() || counts[msg.id] || counts[msg.reply_to]) schedule();
        },
    };
})();
