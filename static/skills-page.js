// skills-page.js -- Skills: named instructions used by writing #skill-name in a message (wingsdesk/server/skills.py).
// The left panel lists the open channel's skills (side-lists.js, kind 'skill'); "All skills" and the Skills icon of the folded
// rail open every skill as cards in the middle, with search and "+ New skill". A card or a row opens that skill: its words,
// with Edit and Delete, and "← All skills" back to the list. Thousands stay fast: PAGE more cards each time the end comes into view.
// A skill is text only: nothing in it runs. Agents read it when a message names it (chat_skills in mcp_bridge.py).
// Stable selectors for tests: #skills-page[data-view=list|view|edit|gone], .skill-card[data-skill], [data-action=view|edit|delete|accept|save|cancel|new].
(function () {
    'use strict';
    const PAGE = 100;
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const NAME = /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/;
    const toast = (text, kind) => window.showToast?.(text, kind);

    let here = [], hereFor = null, loading = 0;  // the open channel's skills, for the left panel and the # list
    const unsent = new Map();  // a skill that is being written, by its number or 'new': kept until it is saved or cancelled
    let page = null;  // { dialog, view, skills, shown, names, id, text, ... }

    async function ask(path = '', method = 'GET', body) {
        const r = await fetch('/api/skills' + path, {
            method, cache: 'no-store',
            headers: { 'X-Session-Token': SESSION_TOKEN, ...(body ? { 'Content-Type': 'application/json' } : {}) },
            ...(body ? { body: JSON.stringify(body) } : {}),
        });
        const got = await r.json().catch(() => ({}));
        if (!r.ok) {
            const said = typeof got.detail === 'string' ? got.detail : Array.isArray(got.detail) ? 'Check the fields: one is too long or missing.' : got.error;
            const e = new Error(said || 'WingsDesk could not do this just now. Please try again.');
            e.status = r.status;
            throw e;
        }
        return got;
    }

    /** The open channel's skills, again. Of several answers on their way only the newest counts. */
    async function load() {
        const channel = window.activeChannel || 'general', ticket = ++loading;
        hereFor = channel;
        try {
            const got = await LastRead('skills', channel, () => ask('?channel=' + encodeURIComponent(channel)), 'side-skill', () => { if ((window.activeChannel || 'general') === channel) load(); });
            if (ticket !== loading) return;
            here = got.skills || [];
        } catch { if (ticket === loading) here = []; }
        window.SideLists?.draw();
    }
    /** The open channel's skills that can be used: for the left panel and the # list. */
    function mine() {
        const channel = window.activeChannel || 'general';
        if (hereFor !== channel) { here = []; load(); }
        return here.filter(s => s.status === 'active');
    }

    /** Kept in one function so a shared search box can replace it later: plain text, any case. */
    function matches(skill, text) {
        if (!text) return true;
        return (skill.name + '\n' + skill.description + '\n' + skill.body).toLowerCase().includes(text.toLowerCase());
    }

    const where = s => s.all ? 'All channels' : s.channels.length ? s.channels.map(c => '#' + c).join(', ') : 'No channel';

    function action(text, kind, run, cls = '') {
        const b = el('button', ('channel-card-action ' + cls).trim(), text);
        b.type = 'button';
        b.dataset.action = kind;
        if (run) b.onclick = run;
        return b;
    }

    function facts(s) {
        const f = el('div', 'channel-card-facts');
        if (s.status === 'proposed') f.append(el('span', 'channel-card-kind team skill-proposed', 'Proposal'));
        f.append(el('span', 'channel-card-kind skill-where', where(s)), el('span', 'skill-author', 'By ' + (s.author || 'user')));
        return f;
    }

    function card(s) {
        const c = el('div', 'channel-card skill-card');
        c.dataset.skill = s.name;
        c.setAttribute('role', 'listitem');
        const top = el('div', 'channel-card-top');
        top.append(el('strong', 'channel-card-name', '#' + s.name));
        const acts = el('div', 'channel-card-actions');
        acts.append(action('View', 'view', () => view(s.id)), action('Edit', 'edit', () => edit(s.id)),
            action(s.status === 'proposed' ? 'Dismiss' : 'Delete', 'delete', () => remove(s), 'danger'));
        c.append(top, el('p', 'skill-description', s.description), facts(s), acts);
        return c;
    }

    function more() {
        if (!page || page.view !== 'list' || page.shown >= page.names.length) return;
        const next = page.names.slice(page.shown, page.shown + PAGE);
        page.shown += next.length;
        page.more.before(...next.map(card));
        page.more.hidden = page.shown >= page.names.length;
    }

    function head(title, back, add) {
        const h = el('div', 'all-channels-head'), b = el('button', 'all-channels-back skills-back', back ? '← All skills' : '← Back to chat');
        b.type = 'button';
        b.onclick = () => back ? list() : page.dialog.close();
        const t = el('h2', 'skills-heading', title);
        t.id = 'skills-title';
        h.append(b, t);
        if (add) {
            const a = el('button', 'all-channels-add', '+ New skill');
            a.type = 'button';
            a.dataset.action = 'new';
            a.onclick = () => edit(null);
            h.append(a);
        }
        return { h, t };
    }

    const mark = on => document.querySelectorAll('#side-skill .side-more').forEach(b => b.setAttribute('aria-expanded', String(on)));

    /** The page in the middle, opened once; its views take turns inside it. */
    function shell() {
        if (page?.dialog.open) { window.showReader(); return true; }
        const d = el('dialog', 'all-channels skills-page');
        d.id = 'skills-page';
        d.setAttribute('aria-labelledby', 'skills-title');
        page = { dialog: d, view: '', skills: [], shown: PAGE, names: [], id: null, text: '' };
        d.addEventListener('close', () => { page?.watch?.disconnect(); if (page?.dialog === d) page = null; mark(false); });
        if (!window.openReader?.(d)) { page = null; return false; }
        mark(true);
        return true;
    }

    function swap(view, ...nodes) {
        page.watch?.disconnect();
        page.watch = null;
        page.view = view;
        page.dialog.dataset.view = view;
        page.dialog.replaceChildren(...nodes);
    }

    /** Every skill as cards, with search. */
    async function list(keepText = true) {
        if (!shell()) return;
        page.id = null;
        const { h, t } = head('All skills ', false, true), count = el('span', 'side-count');
        t.append(count);
        const tools = el('div', 'all-channels-tools'), search = el('input');
        search.type = 'search';
        search.placeholder = 'Find a skill';
        search.setAttribute('aria-label', 'Find a skill by name, description or instructions');
        search.value = keepText ? page.text || '' : '';
        tools.append(search);
        const cards = el('div', 'channel-cards skill-cards'), moreRow = el('p', 'channel-cards-more', 'More skills…');
        cards.setAttribute('role', 'list');
        cards.setAttribute('aria-label', 'Skills');
        swap('list', h, tools, cards);
        Object.assign(page, { list: cards, more: moreRow, search, count });
        const draw = () => {
            const text = search.value.trim();
            page.text = search.value;
            page.names = page.skills.filter(s => matches(s, text))
                .sort((a, b) => (b.status === 'proposed') - (a.status === 'proposed') || a.name.localeCompare(b.name));
            page.shown = Math.min(PAGE, page.names.length);
            cards.replaceChildren(...page.names.slice(0, page.shown).map(card));
            if (!page.names.length) cards.append(el('p', 'channel-cards-none', text ? 'No skill matches.' : 'No skills yet. A skill is instructions you use again: write #its-name in a message.'));
            count.textContent = text ? `${page.names.length} of ${page.skills.length}` : String(page.skills.length);
            cards.append(moreRow);
            moreRow.hidden = page.shown >= page.names.length;
        };
        page.redraw = draw;
        search.oninput = () => { draw(); cards.scrollTop = 0; };
        search.onkeydown = e => {  // Escape empties the search first, then leads back to the chat
            if (e.key === 'Escape' && search.value) { e.preventDefault(); e.stopPropagation(); search.value = ''; draw(); }
        };
        page.watch = new IntersectionObserver(es => { if (es.some(e => e.isIntersecting)) more(); }, { root: cards, rootMargin: '400px' });
        page.watch.observe(moreRow);
        search.focus();
        try { page.skills = (await ask()).skills || []; } catch (e) { cards.before(problem(e.message)); }
        if (page?.list === cards) draw();
    }

    function problem(text) {
        const p = el('p', 'work-problem skill-problem', text);
        p.setAttribute('role', 'alert');
        return p;
    }

    /** The skill that was open is gone: say so in its place, with the way back. */
    function gone() {
        const { h } = head('Skill deleted', true, false);
        swap('gone', h, el('p', 'skill-gone', 'This skill was deleted, here or in another window. Messages that named it keep their words.'));
        page.dialog.querySelector('.skills-back').focus();
    }

    async function fetchOne(id) {
        try { return await ask('/' + id); } catch (e) {
            if (!page) return null;
            if (e.status === 404) gone(); else { toast(e.message, 'error'); list(); }
            return null;
        }
    }

    /** One skill: its words, where it holds, who made it, and Edit and Delete. */
    async function view(id) {
        if (!shell()) return;
        page.id = id;
        const s = await fetchOne(id);
        if (!s || !page || page.id !== id) return;
        const { h } = head('#' + s.name, true, false);
        const box = el('article', 'skill-view');
        box.dataset.skill = s.name;
        const words = el('div', 'skill-body msg-text');
        if (typeof window.renderMarkdown === 'function') words.innerHTML = window.renderMarkdown(s.body);  // the app's safe renderer, as for messages
        else words.textContent = s.body;
        const acts = el('div', 'channel-card-actions skill-actions');
        if (s.status === 'proposed') acts.append(action('Accept', 'accept', () => accept(s)));
        acts.append(action('Edit', 'edit', () => edit(s.id)), action(s.status === 'proposed' ? 'Dismiss' : 'Delete', 'delete', () => remove(s), 'danger'));
        const use = el('p', 'skill-use', s.status === 'proposed'
            ? `An agent proposed this skill. Accept it to use it with #${s.name}.`
            : `Write #${s.name} in a message to use it. Agents read these instructions only then; nothing in them runs by itself.`);
        box.append(el('p', 'skill-description', s.description), facts(s), use, acts, words);
        swap('view', h, box);
        acts.querySelector('button').focus({ preventScroll: true });
    }

    const own = () => (window.channelNames?.() || window.channelList || ['general']).filter(c => !window.Shared?.is(c) && !window.Shared?.host(c));

    function channelPicker(s) {
        const box = el('fieldset', 'skill-channels'), there = own();
        const field = window.ChannelPicker.make({ all: !s || s.all, names: own,
            channels: s && !s.all ? s.channels.filter(c => there.includes(c)) : [window.activeChannel].filter(c => there.includes(c)) });
        box.append(el('legend', '', 'Where it can be used'), field, el('small', 'skill-hint', 'Team channels can’t use skills yet.'));
        box.read = field.selection;
        box.problem = field.problem;
        return box;
    }

    /** New (id null) or a change. */
    async function edit(id) {
        if (!shell()) return;
        page.id = id;
        let s = null;
        if (id != null) {
            s = await fetchOne(id);
            if (!s || !page || page.id !== id) return;
        }
        const { h } = head(s ? 'Edit #' + s.name : 'New skill', true, false);
        const form = el('form', 'skill-form');
        form.noValidate = true;
        const field = (label, input, hint) => {
            const l = el('label', 'skill-field');
            l.append(el('span', '', label), input, ...(hint ? [el('small', 'skill-hint', hint)] : []));
            return l;
        };
        const name = el('input'), description = el('input'), body = el('textarea');
        Object.assign(name, { name: 'name', maxLength: 64, value: s?.name || '', autocomplete: 'off', spellcheck: false, placeholder: 'release-checklist' });
        Object.assign(description, { name: 'description', value: s?.description || '', placeholder: 'One line: what it is for' });
        Object.assign(body, { name: 'body', value: s?.body || '', rows: 14, placeholder: 'The instructions, in Markdown. Agents follow them when a message names the skill.' });
        name.oninput = () => {  // as channel names: spaces become hyphens, capitals small letters
            const start = name.selectionStart, cleaned = name.value.toLowerCase().replace(/[\s_]+/g, '-').replace(/[^a-z0-9-]/g, '').replace(/--+/g, '-');
            if (cleaned !== name.value) { const at = Math.max(0, start - (name.value.length - cleaned.length)); name.value = cleaned; name.setSelectionRange(at, at); }
        };
        const mine = s?.id ?? 'new', begun = unsent.get(mine), from = begun?.since ?? s?.updated;
        if (begun) { name.value = begun.name; description.value = begun.description; body.value = begun.body; }
        form.oninput = () => unsent.set(mine, { name: name.value, description: description.value, body: body.value, since: from });
        const picker = channelPicker(s), said = el('p', 'work-problem skill-problem');
        said.setAttribute('role', 'alert');
        said.hidden = true;
        const row = el('div', 'channel-card-actions skill-actions');
        const save = action(s ? 'Save' : 'Make skill', 'save', null);
        save.type = 'submit';
        const back = () => s ? view(s.id) : list();
        row.append(save, action('Cancel', 'cancel', () => { unsent.delete(mine); back(); }));
        form.append(field('Name', name, 'Lowercase letters, digits and hyphens. Used as #name in messages.'),
            field('Description', description), field('Instructions', body), picker, said, row);
        FieldRoom.watch(description, 300, (most, length) => `The description can have at most ${most} characters; this one has ${length}.`);
        FieldRoom.watch(body, 100000, (most, length) => `The instructions can have at most ${most} characters; these have ${length}.`);
        form.onsubmit = async e => {
            e.preventDefault();
            const wanted = { name: name.value.trim().replace(/^-+|-+$/g, ''), description: description.value, body: body.value, ...picker.read(), ...(s ? { since: from } : {}) };
            const wrong = !wanted.name ? 'Give the skill a name.' : !NAME.test(wanted.name) ? 'Start the name with a letter and use lowercase letters, digits and single hyphens.'
                : !wanted.description.trim() ? 'Write one line that says what the skill is for.' : !wanted.body.trim() ? 'Write the instructions of the skill.'
                : picker.problem() ? picker.problem()
                : !wanted.all && !wanted.channels.length ? 'Choose at least one channel, or All channels.' : '';
            if (wrong) { said.textContent = wrong; said.hidden = false; return; }
            if (FieldRoom.refuse(description) || FieldRoom.refuse(body)) { said.hidden = true; return; }
            if (save.disabled) return;
            window.ChannelPicker.pending(save, true);  // the button shows a ring until the server answers; a second click sends nothing
            picker.setAttribute('aria-busy', 'true');
            said.hidden = true;  // an earlier error does not stay beside a new try
            try {
                const done = await ask(s ? '/' + s.id : '', s ? 'PUT' : 'POST', wanted);
                unsent.delete(mine);
                load();
                if (page) await view(done.id);
                if (save.isConnected) { window.ChannelPicker.pending(save, false); picker.removeAttribute('aria-busy'); }
            } catch (err) {
                window.ChannelPicker.pending(save, false);
                picker.removeAttribute('aria-busy');
                said.textContent = err.message;
                said.hidden = false;
                save.focus();
            }
        };
        form.onkeydown = e => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); form.requestSubmit(); }
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); back(); }
        };
        swap('edit', h, form);
        name.focus();
    }

    async function accept(s) {
        try { await ask(`/${s.id}/accept`, 'POST'); } catch (e) { toast(e.message, 'error'); return; }
        load();
        if (page) view(s.id);
    }

    function remove(s) {
        const proposal = s.status === 'proposed';
        const card = page?.view === 'list' && page.list.querySelector(`.skill-card[data-skill="${CSS.escape(s.name)}"]`);
        const near = card && (card.nextElementSibling?.matches('.skill-card') ? card.nextElementSibling : card.previousElementSibling);
        const next = near?.dataset?.skill;
        window.askOnce(proposal ? `Dismiss the proposal #${s.name}?` : `Delete #${s.name}?`,
            [s.description, proposal ? 'The proposal is removed.' : 'Messages that named it keep their words, but agents can no longer read it. A deleted skill can’t be brought back.'],
            proposal ? 'Dismiss' : 'Delete', async () => {
                try { await ask('/' + s.id, 'DELETE'); } catch (e) { toast(e.message, e.status === 404 ? 'info' : 'error'); }
                load();
                if (!page) return;
                if (page.view !== 'list') return list();
                page.skills = page.skills.filter(x => x.id !== s.id);
                redrawKeep();
                // The keyboard goes on at the card that took its place, or at the search.
                const at = next && page.list.querySelector(`.skill-card[data-skill="${CSS.escape(next)}"] [data-action="delete"]`);
                (at || page.search).focus({ preventScroll: true });
            });
    }

    function redrawKeep() {
        const scroll = page.list.scrollTop, n = page.shown;
        page.redraw();
        while (page.shown < n && page.shown < page.names.length) more();
        page.list.scrollTop = scroll;
    }

    /** A skill was made, changed or deleted, here or elsewhere: the left panel, the # list and the open page follow. */
    let waiting = 0;
    function changed(data = {}) {
        load();
        if (!page) return;
        if (page.view === 'view' && data.id === page.id) {
            if (data.action === 'delete') gone(); else view(page.id);
            return;
        }
        if (page.view === 'edit' && data.id === page.id && data.action === 'delete') {
            const said = page.dialog.querySelector('.skill-problem');
            if (said) { said.textContent = 'This skill was deleted elsewhere. Copy your words if you need them.'; said.hidden = false; }
            return;
        }
        if (page.view !== 'list') return;
        clearTimeout(waiting);
        waiting = setTimeout(async () => {
            if (!page || page.view !== 'list') return;
            let skills;
            try { skills = (await ask()).skills || []; } catch { return; }
            if (!page || page.view !== 'list') return;
            const focused = document.activeElement, at = focused?.closest?.('.skill-card')?.dataset.skill, act = focused?.dataset?.action;
            page.skills = skills;
            redrawKeep();
            if (at) (page.list.querySelector(`.skill-card[data-skill="${CSS.escape(at)}"] [data-action="${act}"]`) || page.search).focus({ preventScroll: true });
        }, 150);
    }

    // An agent's proposal in the chat: a card that opens it on the Skills page, where it is accepted or dismissed.
    (window._messageRenderers ||= {}).skill_proposal = (msgEl, msg) => {
        const meta = msg.metadata || {};
        msgEl.classList.add('proposal-msg');
        const c = el('div', 'proposal-card rule-proposal-card skill-proposal-card'), top = el('div', 'proposal-header');
        top.append(el('span', 'proposal-pill rule-proposal-pill', 'Skill Proposal'), el('span', 'proposal-author', msg.sender));
        const acts = el('div', 'proposal-actions'), b = el('button', 'proposal-accept', 'Open in Skills');
        b.type = 'button';
        b.onclick = () => view(meta.skill_id);
        acts.append(b);
        c.append(top, el('div', 'rule-proposal-text', `#${meta.name || ''}: ${meta.description || ''}`), acts);
        msgEl.replaceChildren(c);
    };

    window.Skills = { open: () => list(false), view, edit, load, changed, matches, mine };
    window.channelSkills = mine;
})();
