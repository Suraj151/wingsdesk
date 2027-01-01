// expectations.js -- what you expected and what came of it, in one line under the answer (wingsdesk/server/expectations.py).
// The line stands under the newest answer that replies to your request, or under the request until there is one. It opens to your
// own words with the result and the proof. A second tag in the same line says what the message did to earlier points: "1 earlier decision
// retired", with Undo (Gmail: act, tell, undo). One list is open at a time. "Decisions" lists what holds for later work in the open channel.
// The server sends only which channel changed; the numbers of the open channel are fetched once for many changes, and rows are
// looked through at most once per frame, only when there is something to show.
// Stable selectors for tests: .expect-line[data-request], .expect-toggle, .expect-point[data-point], [data-expect=reject|scope|delete],
// .expect-changed, [data-expect=undo|only|replace|show|message|back], #expect-decisions, .expect-earlier.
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
    let counts = {}, countsOf = null, ticket = 0, timer = 0, frame = 0, asked = null;
    const open = new Map();  // request -> which list is open: 'points' or 'changes'
    let earlierOpen = false;  // "Earlier decisions" on the Decisions page
    let showDecisions, showPending, decisionsAsked = 0;

    async function ask(path, method = 'GET', body = null, signal) {
        const r = await fetch('/api/expectations' + path, {
            method, signal, cache: 'no-store', headers: { 'X-Session-Token': SESSION_TOKEN, ...(body ? { 'Content-Type': 'application/json' } : {}) },
            ...(body ? { body: JSON.stringify(body) } : {}),
        });
        const got = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof got.detail === 'string' ? got.detail : 'WingsDesk could not do this just now. Please try again.');
        return got;
    }

    async function load(second = false) {
        refreshPending();
        const channel = asked = here(), mine = ++ticket;
        try {
            const got = await ask('/counts?channel=' + encodeURIComponent(channel), 'GET', null, AbortSignal.timeout(30000));
            if (mine !== ticket || channel !== here()) return;
            counts = got.counts || {};
            countsOf = channel;
            place();
        } catch {  // the next message, change or channel switch asks again. If none comes: once more by itself
            if (!second) setTimeout(() => { if (mine === ticket && channel === here()) load(true); }, 10000);
        }
        finally { if (mine === ticket) asked = null; }
    }
    function changed() {
        clearTimeout(timer);
        timer = setTimeout(() => load(), 150);
    }
    /** A message was drawn, or the channel changed. */
    function schedule() {
        if (pendingChannel !== here()) refreshPending();
        if (frame) return;
        frame = requestAnimationFrame(() => {
            frame = 0;
            if (countsOf !== here()) { if (asked !== here()) load(); }  // once, not again for each message drawn until the answer is there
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

    /** The second tag: what this message did to earlier points. */
    function changes(c) {
        const out = [];
        if (c.retired) out.push(`${plural(c.retired, 'earlier decision')} retired`);
        if (c.dropped) out.push(`${plural(c.dropped, 'earlier point')} retired`);
        if (c.exceptions) out.push(plural(c.exceptions, 'exception'));
        if (c.ask) out.push(`${plural(c.ask, 'decision')} to confirm`);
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
            const tags = { points: line.querySelector('.expect-toggle'), changes: line.querySelector('.expect-changed') }, more = changes(c);
            const had = line.contains(document.activeElement) || line.dataset.acted && document.activeElement === document.body;
            line.querySelector('.expect-text').textContent = text;
            tags.points.hidden = !text;
            tags.changes.hidden = !more;
            tags.changes.dataset.ask = c.ask ? '1' : '';
            tags.changes.querySelector('.expect-text').textContent = more;
            const shown = open.get(request);
            if (shown && tags[shown].hidden) {
                show(line, null);
                if (had) line.querySelector('.expect-toggle:not([hidden])')?.focus();  // the button that was pressed is gone
            } else if (shown) fill(line);
            delete line.dataset.acted;
        }
        if (window.autoScrollNow?.()) window.scrollToBottom?.(true);
    }

    function makeLine(request) {
        const line = el('div', 'expect-line'), tags = el('div', 'expect-tags');
        line.dataset.request = request;
        for (const [list, cls, title] of [['points', '', 'What you expected, in your words, and what came of it'],
            ['changes', ' expect-changed', 'What this message changed in your earlier decisions']]) {
            const toggle = el('button', 'expect-toggle' + cls);
            toggle.type = 'button';
            toggle.title = title;
            toggle.dataset.list = list;
            toggle.append(el('span', 'expect-mark'), el('span', 'expect-text'));
            toggle.onclick = () => {
                show(line, open.get(request) === list ? null : list);
                fill(line);
            };
            tags.append(toggle);
        }
        line.append(tags, el('div', 'expect-points'));
        show(line, open.get(request));
        return line;
    }

    /** Opens one list of a line, or none. */
    function show(line, list) {
        const more = line.querySelector('.expect-points'), request = line.dataset.request;
        if (list) open.set(request, list);
        else open.delete(request);
        if ((more.dataset.list || '') !== (list || '')) more.replaceChildren();
        more.dataset.list = list || '';
        more.hidden = !list;
        for (const toggle of line.querySelectorAll('.expect-toggle')) toggle.setAttribute('aria-expanded', String(toggle.dataset.list === list));
    }

    async function fill(line) {
        const more = line.querySelector('.expect-points'), request = Number(line.dataset.request), channel = here();
        if (more.contains(document.activeElement) && more.querySelector('input')) return;  // a note is being written: it is not taken away
        const mine = line._ticket = (line._ticket || 0) + 1, list = open.get(line.dataset.request);
        if (!list) return;
        try {
            if (list === 'changes') {
                const got = await ask(`/changes?channel=${encodeURIComponent(channel)}&request=${request}`);
                if (mine !== line._ticket || !line.isConnected) return;
                const had = more.contains(document.activeElement);
                more.replaceChildren(...got.points.map(p => change(p, channel, request)));
                if (had) more.querySelector('button')?.focus();
                return;
            }
            const got = await ask(`?channel=${encodeURIComponent(channel)}&request=${request}`);
            if (mine !== line._ticket || !line.isConnected) return;
            const all = el('button', 'expect-link', 'All decisions of this channel');
            all.type = 'button';
            all.onclick = () => decisions();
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

    const link = (text, name, run) => {
        const b = el('button', 'expect-link', text);
        b.type = 'button';
        b.dataset.expect = name;
        b.onclick = run;
        return b;
    };
    const day = seconds => new Date(seconds * 1000).toLocaleDateString([], { day: 'numeric', month: 'short', year: 'numeric' });

    /** An earlier point and what became of it. `request`: the message that did it; null: on the Decisions page. */
    function change(p, channel, request) {
        const box = el('div', 'expect-point'), result = el('div', 'expect-result'), tools = el('div', 'expect-tools'), by = p.newer && `“${p.newer.words}”`;
        box.dataset.point = p.id;
        box.dataset.how = p.how;
        const [state, what] = {
            replaces: ['Retired', by ? `replaced by ${by}` : 'the newer decision was removed'],
            withdrawn: ['Retired', 'you took it back'],
            narrows: ['Still counts', p.newer?.scope === 'task' ? `except for this request: ${by}` : `with an exception: ${by}`],
            ask: ['Still counts', `replace it by ${by}?`],
        }[p.how];
        result.append(el('b', '', state), document.createTextNode(`: ${what}`));
        const when = el('div', 'expect-when', `Decided on ${day(p.created)} · `);
        when.append(link('Show message', 'message', e => toMessage(p.message_id, channel, e.currentTarget)));
        const restore = () => act(box, () => ask(`/${p.id}/restore`, 'POST', { request }), null, 'Your earlier decision counts again.');
        if (p.how === 'ask') tools.append(link('Replace', 'replace', () => act(box, () => ask(`/${p.id}/confirm`, 'POST', { request }))));
        tools.append(request == null ? link('Bring back', 'back', restore) : link(p.how === 'ask' ? 'Keep both' : 'Undo', 'undo', restore));
        if (request != null && p.scope !== 'task') {
            if (p.newer && p.newer.scope !== 'task' && p.how !== 'narrows') {
                const only = link('Only for this request', 'only', () => act(box, () => ask(`/${p.newer.id}/scope`, 'PUT', { scope: 'task' })));
                only.title = 'The earlier decision counts. The new one holds just for this request';
                tools.append(only);
            }
            tools.append(link('Show in Decisions', 'show', () => decisions(p.id)));
        }
        box.append(el('div', 'expect-words', `“${p.words}”`), result, when, tools);
        return box;
    }

    /** To a message of this channel, also one that isn't loaded yet. */
    async function toMessage(id, channel, control) {
        if (!hasMessage(id) && window.loadHistoryHit) {
            const load = () => window.loadHistoryHit(channel, id, { get open() { return channel === here() && control.isConnected; } });
            await (window.Busy ? Busy.run(control, 'Opening message…', load) : load());
        }
        if (channel !== here()) return;
        if (!hasMessage(id)) return window.showToast?.('This message is no longer available.', 'error');
        document.getElementById('expect-decisions')?.close();
        requestAnimationFrame(() => window.scrollToMessage(id, true));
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
    async function act(box, call, undo, done) {
        if (box.dataset.busy) return;
        box.dataset.busy = '1';
        const at = box.closest('.expect-line');
        if (at) at.dataset.acted = '1';
        try { await call(); load(); if (box.closest('#expect-decisions')) decisions(); if (done) window.showToast?.(done); } catch (e) {
            undo?.();
            window.showToast?.(e.message, 'error');
        }
        delete box.dataset.busy;
        const line = box.closest('.expect-line');
        if (line) fill(line);
    }

    /** Like Slack near a limit: the count always, and from nine tenths on what to do about it. */
    function room({ count, most }) {
        if (!count) return [];
        const line = el('p', 'expect-room', `${count} of ${most}`), left = most - count;
        if (count >= most * .9) {
            line.dataset.near = '';
            line.setAttribute('role', 'status');
            line.append(left > 0 ? `. Only ${left} more ${left === 1 ? 'fits' : 'fit'}: remove what no longer counts.` : '. No more fit: remove what no longer counts.');
        }
        return [line];
    }

    /** `at`: the number of the decision to show, one that holds or an earlier one. */
    async function decisions(at) {
        const channel = here(), page = document.getElementById('expect-decisions'), body = page.querySelector('.tool-body'), list = el('div', 'expect-list');
        const mine = ++decisionsAsked;
        showDecisions ||= window.toolPage(page, 'rules-panel');
        // The page first, then what stands on it: a slow answer never opens a page over where the person went meanwhile.
        if (!page.open || page.closest('[inert]')) {
            page.querySelector('#expect-title').textContent = `Decisions in #${channel}`;
            const wait = el('p', 'expect-hint', 'Loading…');
            wait.setAttribute('role', 'status');
            body.replaceChildren(wait);
            showDecisions();
        }
        let got = {}, before = [], failed = '';
        try {
            [got, { points: before }] = await Promise.all(['?', '/earlier?'].map(path => ask(path + 'channel=' + encodeURIComponent(channel))));
        } catch (e) { failed = e.message; }
        if (mine !== decisionsAsked || channel !== here() || !page.open) return;
        if (failed) list.append(el('div', 'expect-error', failed));
        else {
            list.append(...got.points.map(p => point(p, channel, null)));
            if (!got.points.length) list.append(el('p', '', got.team ? 'Team channels don’t keep decisions yet.' : 'Nothing yet. When you decide something for later work, agents note it here in your words.'));
        }
        const hint = el('p', 'expect-hint', 'Your words, taken down by the agents. They get these when they start work here.');
        const earlier = el('details', 'expect-earlier');
        const rows = () => { if (earlier.open && earlier.children.length === 1) earlier.append(...before.map(p => change(p, channel, null))); };
        earlier.append(el('summary', '', `Earlier decisions (${before.length})`));
        earlier.open = earlierOpen || before.some(p => p.id === at);
        rows();
        earlier.ontoggle = () => { earlierOpen = earlier.open; rows(); };
        body.replaceChildren(hint, ...room(got), list, ...(before.length ? [earlier] : []));
        const found = at != null && page.querySelector(`.expect-point[data-point="${at}"]`);
        if (found) {
            found.tabIndex = -1;
            found.focus();
            found.scrollIntoView({ block: 'center' });
        }
    }

    // Keep the owner view separate from decisions and from the message history cursor.
    let pendingChannel, pendingData, pendingFetch, detail;
    async function refreshPending() {
        const area = document.getElementById('pending-work');
        if (!area) return;
        const channel = here();
        if (pendingChannel !== channel) {
            pendingFetch?.abort();
            area.open = false;
            pendingChannel = channel;
            pendingData = null;
            area.hidden = true;
            detail?.close();
        }
        if (pendingFetch && !pendingFetch.signal.aborted) return;
        const controller = pendingFetch = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 12000);
        try {
            const result = await ask('/pending?channel=' + encodeURIComponent(channel), 'GET', null, controller.signal);
            if (controller !== pendingFetch || channel !== here()) return;
            const theirs = window.Shared?.is(channel) && window.CoOwner?.now(channel)?.reminders || [];  // a co-owner sees those of the host's agents too
            result.requests = [...result.requests, ...theirs.map(r => ({ ...r, host: Shared.host(channel), agent: Shared.host(channel) + '/' + r.agent }))];
            const gone = row => window.Recipients?.notHere(row.agent, channel) || '';  // taken out of the channel: its work stays listed, nobody waits for it
            const key = JSON.stringify([result, result.requests.map(gone)]);
            if (key === pendingData) return;
            pendingData = key;
            const groups = new Map();
            for (const row of result.requests) {
                const id = (row.host ? 'host/' : '') + row.job + '/' + row.request;
                if (!groups.has(id)) groups.set(id, []);
                groups.get(id).push(row);
            }
            const count = [...groups.values()].filter(group => group.some(r => r.phase !== 'no_work')).length;
            document.getElementById('pending-count').textContent = count ? 'Open requests (' + count + ')' : 'Request decisions';
            const list = document.getElementById('pending-list');
            list.replaceChildren();
            for (const [id, group] of groups) {
                const first = group[0];
                const dismissed = group.every(r => r.phase === 'no_work');
                const phase = dismissed ? 'No work' : group.every(gone) ? gone(first) : group.some(r => r.phase !== 'review') ? 'Open' : 'Review';
                const name = [...new Set(group.map(r => r.agent))].join(', ');
                const label = (first.job ? 'Job ' + first.job + ' · ' : '') + 'Message ' + first.request;
                const button = el('button', 'side-name', (dismissed ? 'No work · ' : '') + name + ' · ' + first.words);
                button.type = 'button';
                button.title = phase + ' · ' + label + ' · ' + first.words;
                const show = again => {
                    if (channel !== here()) return;
                    const page = detail = document.getElementById('pending-detail'), body = page.querySelector('.tool-body');
                    showPending ||= window.toolPage(page);
                    page.dataset.order = id;
                    page.querySelector('#pending-title').textContent = '#' + channel + ' · ' + label;
                    body.replaceChildren(el('p', 'expect-hint', first.host ? `Pending on the computer of ${first.host}` : 'Pending on this computer'));
                    for (const row of group) {
                        const status = row.phase === 'no_work' ? 'Classified as no work' : gone(row) ? gone(row) : row.phase === 'review' ? 'Awaiting independent review' : row.phase === 'reply' ? 'Awaiting a reply' : STATE[row.state];
                        const block = el('section', 'expect-point');
                        block.append(el('strong', '', row.words), el('p', '', row.agent + ' · ' + status + ' · ' + Math.max(0, Math.floor((Date.now() / 1000 - row.updated) / 60)) + ' min since update'));
                        if (row.reason) block.append(el('p', '', 'Reason — ' + row.reason));
                        if (row.proof) block.append(el('p', '', 'Evidence — ' + row.proof));
                        if (row.note) block.append(el('p', '', 'Review — ' + row.note));
                        const marks = [new Date(row.updated * 1000).toLocaleString()];
                        if (row.reminded) marks.push('Reminder requested');
                        if (row.alerted) marks.push('Owner notified');
                        block.append(el('small', 'expect-hint', marks.join(' · ')));
                        body.append(block);
                    }
                    const stop = el('button', 'expect-toggle', dismissed ? 'Dismiss' : 'Stop reminders');
                    stop.title = 'Close tracking for this request on this computer. Running processes continue.';
                    stop.onclick = async () => {
                        if (channel !== here()) return;
                        stop.disabled = true;
                        try {
                            if (first.host) await CoOwner.run(channel, 'reminder-stop', { job: first.job, request: first.request });
                            else await ask('/stop', 'POST', {channel, room: result.room || '', job: first.job, request: first.request});
                            page.close();
                            pendingFetch?.abort();
                            refreshPending();
                        } catch (e) {
                            stop.disabled = false;
                            window.showToast?.(e.message);
                        }
                    };
                    body.append(stop);
                    if (!again) showPending();
                };
                button.onclick = () => show();
                list.append(button);
                if (detail?.open && detail.dataset.order === id) show(true);  // the same page with what is new
            }
            if (detail?.open && !groups.has(detail.dataset.order)) detail.close();
            area.hidden = !groups.size;
            if (area.hidden) area.open = false;
        } catch {
            if (controller === pendingFetch) {
                area.hidden = true;
                pendingData = null;
                detail?.close();
            }
        } finally {
            clearTimeout(timeout);
            if (pendingFetch === controller) pendingFetch = null;
        }
    }
    setInterval(() => { if (!document.hidden) refreshPending(); }, 30000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshPending(); });
    window.Hub?.on('co_owner', refreshPending);  // what a co-owner sees of the host has changed

    window.Expect = {
        changed, decisions, schedule,
        membersChanged() { refreshPending(); },
        /** From appendMessage: which request a message answers. */
        row(row, msg, self) {
            if (!self && msg.reply_to != null) row.dataset.answers = msg.reply_to;
            if (countsOf !== here() || counts[msg.id] || counts[msg.reply_to]) schedule();
        },
    };
})();
