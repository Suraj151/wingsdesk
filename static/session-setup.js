// The Sessions part of the left panel, and the window where a session is put together: choose a type, fill in its form,
// start. Types come from session_templates/ and from agents, so every name is shown as text.
(function () {
    'use strict';
    const $ = id => document.getElementById(id);
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const button = (text, act, cls = 'review-plain') => { const b = el('button', cls, text); b.type = 'button'; if (act) b.onclick = act; return b; };
    const nice = role => role.charAt(0).toUpperCase() + role.slice(1).replace(/_/g, ' ');
    const me = () => window.username;
    /** In a joined channel only the host's owner can have a turn, and he can be called like this person. */
    const isMe = (s, who) => who === me() && !window.Shared?.is(s.channel);

    async function ask(path, body, method = 'POST') {  // path is below /api/sessions/
        const r = await fetch('/api/sessions/' + path, { method, body: body && JSON.stringify(body),
            headers: { 'X-Session-Token': SESSION_TOKEN, 'Content-Type': 'application/json' } })
            .catch(() => { throw new Error('WingsDesk can’t be reached. Check that it is running, then try again.'); });
        const got = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(got.error || 'WingsDesk could not do this just now. Please try again.');
        return got;
    }

    // --- The left panel ---

    /** Every section folds open and closed, and stays as the person left them. */
    function folds() {
        for (const b of document.querySelectorAll('#channel-sidebar .side-fold')) {
            const key = 'wingsdesk-fold-' + b.getAttribute('aria-controls'), body = $(b.getAttribute('aria-controls'));
            const set = open => { b.setAttribute('aria-expanded', String(open)); body.hidden = !open; };
            set(localStorage.getItem(key) !== 'closed');
            b.onclick = () => {
                const open = body.hidden;
                if (open && b.dataset.auto) kept.add(body.id);  // opened by hand after the panel folded it: it stays open
                if (b.dataset.auto) { b.title = b.dataset.title || ''; delete b.dataset.auto; delete b.dataset.title; }
                set(open); localStorage.setItem(key, open ? 'open' : 'closed'); fit();
            };
        }
        const area = $('side-scroll');
        if (!area) return;
        let queued = false;
        const later = () => { if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; fit(); }); } };
        const watch = new ResizeObserver(later);
        watch.observe(area);
        for (const list of area.querySelectorAll('#channel-sidebar-list, .side-list, #session-dock-list')) watch.observe(list);
        new MutationObserver(later).observe(area, { childList: true, subtree: true });
    }

    /* When the open sections need more height than the window has, the panel folds the least used ones for the
       moment, from the bottom: Sessions, then Skills, then Jobs. Channels and Workspaces stay open. A folded
       heading still shows its count and opens with a click; when room comes back, the panel opens it again. */
    const SPARE = ['session-dock-list', 'side-skill', 'side-job'], kept = new Set();
    function fit() {
        const area = $('side-scroll');
        if (!area) return;
        const head = id => document.querySelector(`#channel-sidebar .side-fold[aria-controls="${id}"]`);
        const show = (id, open) => {
            const b = head(id), body = $(id);
            if (!b || !body) return;
            b.setAttribute('aria-expanded', String(open)); body.hidden = !open;
            if (open) { b.title = b.dataset.title || ''; delete b.dataset.auto; delete b.dataset.title; if (!b.title) b.removeAttribute('title'); }
            else { b.dataset.title = b.title; b.dataset.auto = '1'; b.title = 'Folded to make room. Click to open.'; }
        };
        for (const id of SPARE) if (head(id)?.dataset.auto) show(id, true);  // first everything as the person left it
        const over = () => area.scrollHeight > area.clientHeight + 1;
        const fold = id => { if (over() && !kept.has(id) && !$(id)?.hidden && !$(id)?.contains(document.activeElement)) show(id, false); };  // never folds away the keyboard's place
        if (!document.body.classList.contains('side-folded')) for (const id of SPARE) fold(id);
        area.classList.toggle('scrolls', over());
    }

    function state(s) {
        if (s.state === 'paused') return 'Paused';
        if (s.state === 'review') return 'Result ready: your decision';
        if (s.choice_message_id != null) return 'Waiting for your choice';
        const who = s.current_agent || s.waiting_on;
        return !who ? '' : isMe(s, who) ? 'Your turn' : `Waiting for ${who}`;
    }

    /** The session goes on only when this person decides or writes. */
    const needsYou = s => s.state === 'review' || s.state !== 'paused' && (s.choice_message_id != null || isMe(s, s.current_agent || s.waiting_on));

    /** What happens with your next message. Said in the bar, so nobody has to guess. */
    function help(s) {
        const far = window.Shared?.is(s.channel);
        if (s.state === 'review' && far) return 'Read the result below. Something missing? Click “Discuss more”.';
        if (s.state === 'review') return 'Read the result below. Something missing? Write it here: the agents discuss it and write a new result.';
        if (s.choice_message_id != null) return '';
        if (s.state === 'paused') return 'Nothing goes on until you click Continue.';
        if (isMe(s, s.current_agent)) return s.own_words == null ? 'Write your answer below. You can send several messages.' : 'Add more, or click “My answer is complete”.';
        if (far) return s.co_owner ? `It ends when the Full system access of ${s.co_owner.name} ends.` : '';
        return 'Write at any time. Every agent answers you when its turn comes.';
    }

    let running = [];
    /** The open channel's session and results. Other channels that need you get a dot on their row. */
    function dock(all) {
        const list = $('session-dock-list'), sessions = all.filter(s => s.channel === activeChannel);
        running = all;
        window.SideLists?.draw();
        if (!list) return;
        const rows = sessions.map(s => {
            const row = button('', () => switchChannel(s.channel), 'session-dock-row');
            row.dataset.session = s.id;
            row.dataset.initial = window.initialOf(s.template_name);
            row.setAttribute('aria-label', `${s.template_name}, ${state(s)}`);
            row.classList.toggle('active', s.channel === activeChannel);
            row.classList.toggle('needs-you', needsYou(s));
            row.append(el('strong', '', s.template_name), el('span', '', `Step ${s.current_phase + 1} of ${s.total_phases || '?'}`), el('span', 'session-dock-state', state(s)));
            row.title = s.goal || s.template_name;
            return row;
        });
        // The search bar stays where it is (and keeps the keyboard) while the rows under it are drawn again.
        const slot = $('session-find') || Object.assign(el('div'), {id: 'session-find', hidden: true});
        const shown = [...(rows.length ? rows : [el('p', 'session-dock-none', 'No session is running.')]), ...results()];
        for (const child of [...list.children]) if (child !== slot) child.remove();
        if (slot.parentNode !== list) list.prepend(slot);
        list.append(...shown);
        findSessions(slot, shown.length);
        const asks = sessions.filter(needsYou).length, count = $('session-dock-count');
        window.SideLists?.counted(count, String(asks ? `${asks} need${asks === 1 ? 's' : ''} you` : rows.length || ''));
        count.classList.toggle('hot', !!asks);
    }

    /** The shared search bar (find-lists.js) over the open channel's sessions and results, once the list is long. */
    function findSessions(slot, rows) {
        window.FindLists?.attach(slot, {
            collection: 'sessions', key: 'sessions-dock', label: 'Search sessions', placeholder: 'Search sessions',
            listLabel: 'Sessions found', noun: ['session', 'sessions'],
            small: () => rows <= 4, context: () => ({channel: activeChannel}),
            render(hit, row, {paint}) {
                const title = el('strong', 'fb-title');
                paint(title, hit.excerpt ?? hit.title, hit.highlights);
                const when = hit.timestamp ? new Date(hit.timestamp * 1000).toLocaleDateString() : '';
                row.append(title, el('small', 'fb-meta', [hit.result ? 'Result' : hit.status === 'paused' ? 'Paused' : 'Running', hit.name !== hit.title ? hit.name : '', when].filter(Boolean).join(' · ')));
            },
            onOpen: hit => openFound(hit),
        });
    }
    /** A session found by the search opens as its row does: a result in its window, a running one in its channel. */
    async function openFound(hit) {
        if (!hit.result) return switchChannel(hit.channel);
        let row = past.find(s => s.id === hit.id);
        if (!row) {
            const found = await ask('past?channel=' + encodeURIComponent(activeChannel), null, 'GET').catch(() => []);
            row = found.find(s => s.id === hit.id);
        }
        if (row) result(row); else switchChannel(hit.channel);
    }

    // Results of the channel on the screen. Asked for when the channel changes or a session ends.
    let past = [], pastOf = '', turn = 0;
    async function loadPast(channel = activeChannel) {
        const mine = ++turn;
        const found = window.Shared?.is(channel) ? (window.CoOwner?.now(channel)?.past || []).map(s => ({ ...s, channel })) : await ask('past?channel=' + encodeURIComponent(channel), null, 'GET').catch(() => []);
        if (mine !== turn) return;
        past = found;
        pastOf = channel;
        window.redrawSessions?.();
    }
    function results() {
        if (!past.length || pastOf !== activeChannel) return [];
        return [el('p', 'session-dock-title', `Results in #${window.Shared?.label(pastOf) || pastOf}`), ...past.map(s => {
            const b = button('', () => result(s), 'session-dock-row session-dock-past');
            b.dataset.initial = window.initialOf(s.title);
            b.title = s.title;
            b.setAttribute('aria-label', `${s.title}, result of ${s.name}`);
            b.append(el('strong', '', s.title), el('span', '', `${s.name} · ${new Date(s.at * 1000).toLocaleDateString()}`));
            return b;
        })];
    }
    function result(s) {
        if (!closeReader()) return;
        const d = win = el('dialog'), head = el('div', 'session-head'), title = el('h2', '', s.title), x = button('×', close, 'session-x'), text = el('div', 'session-result'), foot = el('div', 'session-foot');
        d.id = 'session-launcher-modal';
        title.id = 'session-title';
        d.setAttribute('aria-labelledby', title.id);
        x.setAttribute('aria-label', 'Close');
        head.append(title, x);
        text.innerHTML = renderMarkdown(s.text);  // makes everything that isn't Markdown plain text, as in the chat
        const far = window.Shared?.is(s.channel), shown = window.Shared?.label(s.channel) || s.channel;  // far: a co-owner reads the host's result
        const here = !far && hasMessage(Number(s.message));
        if (here) foot.append(button('Make it a job', () => { close(); showConvertToJobModal(s.message); }));
        foot.append(button('Send to…', () => { close(); CardSend.open('Session result', s.title, s.text); }));
        if (!far && s.message == null) foot.append(el('span', 'session-hint', `#${s.channel} was deleted. The result stays here.`));
        else if (!far) foot.append(button(s.channel === activeChannel ? 'Show in chat' : `Go to #${s.channel}`, () => {
            close();
            if (s.channel !== activeChannel) switchChannel(s.channel);
            requestAnimationFrame(() => window.scrollToMessage(s.message));
        }, 'review-main'));
        d.append(head, ...(far ? [] : [manage(s, title)]), el('p', 'session-hint', `${s.name} · by ${s.by} in #${shown} · ${new Date(s.at * 1000).toLocaleString()}`), text, foot);
        d.addEventListener('close', () => { d.remove(); if (win === d) win = null; });
        openReader(d);
    }

    /** Rename… and Remove… of a result, as a workspace has them. Only the list changes. */
    function manage(s, title) {
        const part = el('div', 'session-manage'), wrong = el('span', 'review-warn-text');
        wrong.setAttribute('role', 'alert');
        const put = (...parts) => { wrong.textContent = ''; part.replaceChildren(...parts, wrong); };
        const run = async (b, act) => { b.disabled = true; try { await Busy.wait('Updating session…', act()); } catch (e) { wrong.textContent = e.message; b.disabled = false; } };
        const start = () => put(button('Rename…', rename), button('Remove…', remove));
        function rename() {
            const name = el('input'), save = button('Save', () => run(save, async () => {
                await ask(`${s.id}/result`, { name: name.value }, 'PATCH');
                title.textContent = s.title = name.value.trim().replace(/\s+/g, ' ');
                start();
                loadPast();
            }), 'review-main');
            name.value = s.title;
            name.maxLength = 120;
            name.setAttribute('aria-label', 'New name for this result');
            name.oninput = () => { save.disabled = !name.value.trim() || name.value.trim() === s.title; };
            name.onkeydown = e => { if (e.key === 'Enter' && !save.disabled) save.click(); if (e.key === 'Escape') { e.preventDefault(); start(); } };
            name.oninput();
            put(name, save, button('Cancel', start));
            name.focus();
            name.select();
        }
        function remove() {
            const yes = button('Remove', () => run(yes, async () => { await ask(`${s.id}/result`, null, 'DELETE'); close(); loadPast(); }), 'review-main'), keep = button('Keep', start);
            put(el('span', 'session-sure', 'Remove this result from the list? You can’t put it back. ' + (s.message == null ? `#${s.channel} was deleted: copy the text first if you still need it.` : 'Its message stays in the chat.')), yes, keep);
            keep.focus();
        }
        start();
        return part;
    }

    // --- The window ---

    let win = null;

    function close() { win?.close(); }

    function select(choices, value, name) {
        const s = el('select');
        if (name) s.setAttribute('aria-label', name);
        s.append(...choices.map(c => Array.isArray(c) ? new Option(c[1], c[0], false, c[0] === value) : new Option(c, c, false, c === value)));
        return s;
    }
    function field(label, control, hint) {
        const l = el('label', 'session-field');
        l.append(el('span', '', label), control);
        if (hint) l.append(el('span', 'session-hint', hint));
        return l;
    }

    /** `draft`: {tmpl, id} of an agent's proposal. Its form opens at once. */
    function show(draft) {
        const far = window.CoOwner?.now();
        if (!far && window.Shared?.blocked('Sessions')) return;
        if (!closeReader()) return;
        const d = win = el('dialog');
        d.id = 'session-launcher-modal';
        d.setAttribute('aria-labelledby', 'session-title');
        const head = el('div', 'session-head'), title = el('h2', '', draft ? `Start “${draft.tmpl.name}”` : 'New session');
        title.id = 'session-title';
        const x = button('×', close, 'session-x');
        x.setAttribute('aria-label', 'Close');
        head.append(title, x);
        d.append(head);
        const form = el('form');
        form.id = 'session-form';
        if (!draft) {
            d.append(el('p', 'session-hint', `Agents work on one goal in #${window.Shared?.label(activeChannel) || activeChannel}, step by step, and end with one answer.` + (far ? '' : ' You can write in between at any time.')));
            if (far) d.append(el('p', 'session-hint', 'What you start here ends when your Full system access ends.'));
            const grid = el('div', 'session-grid');
            const pick = (b, draw) => {
                for (const o of grid.children) o.setAttribute('aria-pressed', String(o === b));
                draw();
                title.textContent = 'New session · ' + b.querySelector('.session-tmpl-name').textContent;
                form.scrollIntoView({ block: 'start' });
            };
            for (const t of far ? far.templates || [] : sessionTypes()) {
                const b = card(t.name, t.gives ? 'You get: ' + t.gives.charAt(0).toLowerCase() + t.gives.slice(1) : t.description, t.is_custom && 'Yours');
                b.dataset.id = t.id;
                b.onclick = () => pick(b, () => fill(form, t));
                grid.append(b);
            }
            const own = card('Design your own', 'Say what you need. An agent proposes the steps, and you decide.');
            own.classList.add('session-design-card');
            own.onclick = () => pick(own, () => design(form));
            if (!far) grid.append(own);
            d.append(grid);
        }
        d.append(form);
        d.addEventListener('close', () => { d.remove(); if (win === d) win = null; });
        d.addEventListener('cancel', e => { if (dirty(form) && !confirm('Discard this session draft?')) e.preventDefault(); });
        openReader(d);
        if (draft) fill(form, draft.tmpl, draft.id);
        else d.querySelector('.session-tmpl-card')?.focus();
    }
    /** A click beside the window must not throw away what was written. */
    const dirty = form => [...form.querySelectorAll('input:not([type=checkbox]), textarea')].some(i => i.value.trim());

    function card(name, about, mark) {
        const b = button('', null, 'session-tmpl-card');
        b.setAttribute('aria-pressed', 'false');
        b.append(el('span', 'session-tmpl-name', name), el('span', 'session-tmpl-desc', about || ''));
        if (mark) b.append(el('span', 'session-tmpl-mark', mark));
        return b;
    }

    function foot(form, text, act) {
        const row = el('div', 'session-foot'), wrong = el('p', 'review-warn-text'), ok = button(text, null, 'session-start-btn review-main');
        wrong.setAttribute('role', 'alert');
        ok.type = 'submit';
        row.append(wrong, button('Cancel', close), ok);
        form.onsubmit = async e => {
            e.preventDefault();
            if (ok.disabled) return;
            ok.disabled = true;
            wrong.textContent = '';
            try {
                await Busy.wait('Updating session…', act());
                // A later dialog or a different type can already be open.
                if (ok.isConnected) { ok.closest('dialog')?.close(); writeHere(); }  // what comes next happens in the chat
            } catch (error) { wrong.textContent = error.message; ok.disabled = false; }
        };
        return row;
    }

    function fill(form, t, draftId) {
        const here = activeChannel, far = !!window.CoOwner?.now(here), person = far ? Shared.host(here) : me(), you = far ? person : 'you';
        const agents = far ? CoOwner.agents(here) : agentsHere(), people = [...agents, person];
        const goal = el('textarea');
        goal.id = 'session-goal-input';
        goal.rows = 2;
        goal.maxLength = 500;
        goal.placeholder = t.goal || 'What should be there at the end?';
        goal.value = form.querySelector('#session-goal-input')?.value || '';  // kept when another type is chosen
        const basic = el('div', 'session-basic'), left = el('div', 'session-col'), right = el('div', 'session-col');
        basic.append(field('Goal', goal));
        const options = new Map();
        for (const o of t.options || []) {
            const c = o.choices ? select(o.choices, o.choices[0]) : el('input');
            if (!o.choices) { c.maxLength = 300; c.placeholder = o.placeholder || ''; }
            c.dataset.option = o.key;
            options.set(o.key, c);
            basic.append(field(o.label, c));
        }

        const work = el('fieldset', 'session-work');
        work.append(el('legend', '', 'What the agents get with it'));
        const space = select([['', 'No workspace']], ''), job = select([['', 'No job']], ''), rules = el('div', 'session-rules');
        space.id = 'session-workspace';
        job.id = 'session-job';
        for (const j of ((far ? window.channelJobs : window.tagJobs)?.() || []).filter(j => j.status !== 'archived')) job.append(new Option(j.title, j.id));
        work.append(field('Workspace', space), field('Job', job, 'They read it first. The result is added to it.'));
        const active = ((far ? window.channelRules : window.tagRules)?.() || []).filter(r => r.status === 'active');
        if (active.length) {
            const more = el('details');
            more.append(el('summary', '', 'Remind the agents of your rules'), el('p', 'session-hint', (far ? 'These are the active rules of this channel. ' : 'These are the active rules you saved under Rules. ') + 'All of them apply anyway. Select one to have it repeated in every turn.'), rules);
            rules.append(...active.map(r => { const l = el('label', 'session-rule'), c = el('input'); c.type = 'checkbox'; c.value = r.id; l.append(c, el('span', '', r.text)); return l; }));
            work.append(more);
        }
        const others = () => (window.channelList || []).filter(c => c !== here && !window.Shared?.is(c));
        const read = window.ChannelPicker.make({ all: false, channels: [], label: '', names: others });
        if (!far && others().length) {
            const more = el('details');
            more.id = 'session-read';
            more.append(el('summary', '', 'Channels to read first'), read);
            if (window.Shared?.host(here)) more.append(el('p', 'session-hint', `#${here} is shared. Its members can read what the agents say about these channels.`));
            work.append(more);
        }
        const ownBox = el('label', 'session-rule'), own = el('input');
        own.type = 'checkbox';
        own.id = 'session-own-channel';
        ownBox.append(own, el('span', '', `Give it a channel of its own. Only the result comes back to #${here}${window.Shared?.host(here) ? ', where its members can read it' : ''}.`));
        if (!far) work.append(ownBox);
        left.append(work);
        if (far) space.append(...(window.tagWorkspaces?.() || []).map(w => new Option(w.name, w.id)));
        else fetch('/api/workspaces?channel=' + encodeURIComponent(here), { headers: { 'X-Session-Token': SESSION_TOKEN }, cache: 'no-store' })
            .then(r => r.json()).then(r => space.append(...r.workspaces.map(w => new Option(w.name, w.id)))).catch(() => {
                space.append(new Option('The workspaces can’t be loaded. Open this page again.', ''));
                space.lastChild.disabled = true;
            });

        const cast = el('div', 'session-cast');
        cast.id = 'session-step-cast';
        right.append(el('h3', '', 'Who does what'));
        const casts = (t.roles || []).map((role, i) => {
            const s = select(people.map(p => [p, p !== person ? p : far ? `${p} (owner)` : `${p} (you)`]), agents.length ? agents[i % agents.length] : person);
            s.className = 'session-cast-select';
            s.dataset.role = role;
            const steps = (t.phases || []).filter(p => (p.participants || []).includes(role)).map(p => p.name).join(', ');
            cast.append(field(nice(role), s, steps));
            return s;
        });
        right.append(cast);
        const note = el('p', 'session-hint');
        const judge = () => {
            const used = new Set(casts.map(s => s.value).filter(v => v !== person));
            const turns = countTurns(t, Number(options.get('rounds')?.value) || 1);
            note.classList.toggle('review-warn-text', !agents.length);
            const names = [...new Set(casts.map(s => s.value === person ? you : s.value))];
            note.textContent = !agents.length ? 'No agent is running. You can start the session, but nobody answers in it until you start an agent.'
                : `${names.join(' and ')} ${names.length > 1 ? 'take turns' : 'takes every turn'}: ${turns} answers in all.` + (used.size === 1 && casts.length > 1 ? ' A second agent would check the first one better.' : '');
        };
        form.onchange = judge;
        judge();

        const row = foot(form, 'Start session', async () => {
            if (activeChannel !== here) throw new Error(`You changed the channel. This form is for #${window.Shared?.label(here) || here}.`);
            if (read.problem()) throw new Error(read.problem());
            if (!goal.value.trim()) { goal.focus(); throw new Error('Write the goal first: what should be there at the end?'); }
            const cast = Object.fromEntries(casts.map(s => [s.dataset.role, s.value]));
            const setup = { options: Object.fromEntries([...options].map(([k, c]) => [k, c.value])), workspace: space.value, job: Number(job.value) || 0,
                rules: [...rules.querySelectorAll('input:checked')].map(c => Number(c.value)) };
            if (far) return void await CoOwner.run(here, 'session-start', { template_id: t.id, goal: goal.value.trim(), cast, setup });
            const begun = await ask('start', { template_id: t.id, ...(draftId && { draft_message_id: draftId }), channel: here, goal: goal.value.trim(), started_by: me(),
                cast, setup: { ...setup, channels: read.selection().channels, own_channel: own.checked } });
            if (begun.channel !== here && goal.isConnected) {
                form.closest('dialog').close();  // the server accepted this draft
                enter(begun.channel);
            }
        });
        if (t.is_custom && !draftId && !far) {
            const gone = button('Delete this type', async () => {
                if (gone.dataset.sure) {
                    gone.disabled = true;
                    try {
                        await Busy.wait('Removing template…', ask('templates/' + encodeURIComponent(t.id), null, 'DELETE'));
                        await fetchSessionTemplates();
                        win?.querySelector(`.session-tmpl-card[data-id="${CSS.escape(t.id)}"]`)?.remove();
                        // Meanwhile another type may be open, with words in it: only this one's own form goes.
                        if (gone.isConnected) { form.replaceChildren(); form.onsubmit = form.onchange = null; win.querySelector('.session-tmpl-card')?.focus(); }
                    } catch (e) { showToast(e.message, 'error'); gone.disabled = false; }
                    return;
                }
                gone.dataset.sure = '1';
                gone.textContent = 'Really delete it?';
            }, 'review-plain session-delete');
            row.prepend(gone);
        }
        const cols = el('div', 'session-cols'), more = el('details', 'session-more');
        cols.append(left, right);
        more.append(el('summary', '', far ? 'More options: who does what, workspace, job' : 'More options: who does what, workspace, job, channels'), cols);
        form.replaceChildren(basic, note, more, row);
        goal.focus({ preventScroll: true });
    }

    /** The new channel may reach this page a moment later than the answer. */
    function enter(channel, tries = 40) {
        if (window.channelList?.includes(channel)) return switchChannel(channel);
        if (tries) setTimeout(() => enter(channel, tries - 1), 100);
    }

    function countTurns(t, rounds) {
        if ((t.phases || []).some(p => p.talk)) {  // a discussion ends early when all agree, but never after one round
            const n = p => (p.participants || []).length, least = t.phases.reduce((sum, p) => sum + n(p) * (p.talk ? Math.min(2, rounds) : 1), 0);
            const most = t.phases.reduce((sum, p) => sum + n(p) * (p.talk ? rounds : 1), 0);
            return least === most ? most : `${least} to ${most}`;
        }
        return (t.phases || []).reduce((n, p, i) => n + (p.participants || []).length * (t.rounds && i >= t.rounds[0] && i <= t.rounds[1] ? rounds : 1), 0);
    }

    function design(form) {
        const agents = agentsHere(), here = activeChannel, want = el('textarea');
        const who = select(agents.length ? agents : [['', 'No agent is running']], agents[0]);
        want.id = 'session-design-desc';
        want.rows = 3;
        want.maxLength = 1000;
        want.placeholder = 'For example: two agents check a translation, a third decides';
        form.onchange = null;
        form.replaceChildren(field('What should happen in this session?', want), field('Agent who proposes it', who), foot(form, 'Ask for a proposal', async () => {
            if (!who.value) throw new Error('Start an agent first.');
            if (!want.value.trim()) throw new Error('Say what you need first.');
            await ask('request-draft', { agent: who.value, description: want.value.trim(), channel: here, sender: me() });
        }));
        want.focus({ preventScroll: true });
    }

    // --- A running session: the bar above the chat ---

    /** Pause, Continue, Skip this turn, Ask again. */
    async function control(action, b) {
        const s = window.activeSessionNow?.();
        if (!s) return;
        if (b) b.disabled = true;
        try { await Busy.wait('Updating session…', window.Shared?.is(s.channel) ? CoOwner.run(s.channel, 'session-control', { id: s.id, do: action }) : ask(`${s.id}/${action}`, {})); } catch (e) { showToast(e.message, 'error'); } finally { if (b) b.disabled = false; }
    }

    window.SessionSetup = { show, dock, waits: name => running.some(s => s.channel === name && needsYou(s)), state, isMe, help, control, folds, loadPast };
    window.showSessionLauncher = () => show();
})();
