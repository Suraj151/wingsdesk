'use strict';
// Owner-only team invitations. Network names are display text, never identifiers.
window.createNearby = function ({ask, el, button, dialog, field, actions, problem, during,
                                 chooseAgents, nameField, nameNote, joined, refreshHosted, trust}) {
    const read = path => ask('GET', '/api/nearby' + path);
    const send = (path, body = {}) => ask('POST', '/api/nearby' + path, body);
    const route = (direction, entry, action) => '/' + direction + '/' + encodeURIComponent(entry.id) + '/' + action;
    const label = person => [person.name, person.device].filter(Boolean).join(' · ');
    const muted = text => el('p', 'help-muted', text);
    const inbox = document.getElementById('nearby-inbox');
    let state, revision = 0, finder, review, settings, joinPanel;

    async function refresh() {
        const ticket = ++revision;
        let next;
        try { next = await read(''); }
        catch (error) {
            if (ticket !== revision) return;
            if (![403, 404, 405].includes(error.status)) {
                if (settings) settings.error.textContent = error.message;
                return;
            }
            next = null;
        }
        if (ticket !== revision) return;
        state = next;
        joinPanel?.draw();
        renderSettings();
        renderInbox();
        finder?.draw();
        review?.draw();
    }

    function setup(row) {
        const visible = el('input'), device = el('input'), error = problem(), people = el('div');
        visible.type = 'checkbox';
        visible.id = 'nearby-visible';
        device.id = 'nearby-device';
        device.type = 'text';
        device.maxLength = 40;
        device.placeholder = 'Device nickname (optional)';
        device.setAttribute('aria-label', device.placeholder);
        const wrap = el('div', 'nearby-settings');
        const toggle = el('label');
        toggle.append(visible, ' Let teammates find me');
        const save = button('Save nickname', () => saveSettings(save), 'review-plain');
        async function saveSettings(control) {
            if (!state || control.disabled) return;
            visible.disabled = device.disabled = save.disabled = true;
            error.textContent = '';
            try {
                await Busy.wait('Saving settings…', send('/settings', {visible: visible.checked, device: device.value.trim()}));
                settings.dirty = false;
                await refresh();
            } catch (e) {
                await refresh();
                visible.checked = state?.visible || false;
                error.textContent = e.message;
            } finally {
                visible.disabled = device.disabled = save.disabled = false;
                save.disabled = !settings.dirty;
            }
        }
        visible.onchange = () => saveSettings(visible);
        device.oninput = () => { settings.dirty = device.value !== state.device; save.disabled = !settings.dirty; };
        device.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); save.click(); } };
        const note = muted('');
        wrap.append(toggle, device, save, note, error, people);
        row.control.append(wrap);
        settings = {row, visible, device, save, note, error, people, dirty: false};
        renderSettings();
    }

    function renderSettings() {
        if (!settings) return;
        const {row, visible, device, save, note, people, error} = settings;
        row.wrap.hidden = !state;
        if (!state) return;
        visible.checked = state.visible;
        if (!settings.dirty) { device.value = state.device || ''; save.disabled = true; }
        note.textContent = state.problem || (state.visible ? 'Visible as ' + label(state) : 'You can still find and invite teammates.');
        people.replaceChildren();
        for (const [list, title, action] of [[state.known, 'Devices you know', 'Forget'], [state.blocked, 'Blocked devices', 'Unblock']]) {
            if (!list.length) continue;
            people.append(el('strong', '', title));
            for (const person of list) {
                const line = el('div', 'member-row');
                const change = button(action, () => during(change, async () => {
                    await Busy.wait('Updating invitation…', send('/' + action.toLowerCase(), {id: person.id}));
                    await refresh();
                }, error), 'review-plain');
                line.append(el('span', 'member-words', label(person)), change);
                people.append(line);
            }
        }
    }

    function checkName(entry, input, hint) {
        let timer, version = 0;
        input.oninput = () => {
            const current = ++version, name = input.value.trim();
            clearTimeout(timer);
            hint.replaceChildren();
            if (!name) return;
            timer = setTimeout(async () => {
                if (!input.isConnected) return;
                try {
                    const result = await send(route('incoming', entry, 'name'), {name});
                    if (version !== current || result.available !== false) return;
                    // Only replace the original profile name, never a choice typed later.
                    if (current === 1 && result.suggestion && input.value === name) {
                        input.value = result.suggestion;
                        input.dispatchEvent(new Event('input', {bubbles: true}));
                        hint.textContent = name + ' is unavailable here. You can change the suggested name.';
                        return;
                    }
                    hint.textContent = result.reason === 'invalid' ? 'Enter a valid username.' : 'That name is taken in this channel.';
                    if (result.suggestion) hint.append(' ', button('Use ' + result.suggestion, () => {
                        input.value = result.suggestion;
                        input.oninput();
                        input.focus();
                    }, 'shared-link'));
                } catch (_) { /* Join validates again. */ }
            }, 300);
        };
        input.oninput();
    }

    function renderInbox() {
        const entries = state?.incoming || [];
        inbox.hidden = !entries.length;
        if (!entries.length) return inbox.replaceChildren();
        const first = entries[0];
        const text = entries.length > 1 ? entries.length + ' team invitations' : label(first) + ' invited you to #' + first.channel;
        inbox.replaceChildren(el('span', '', text), button('Review', openInbox, 'review-plain'));
    }

    function openInbox() {
        const {d, body} = dialog('nearby-dialog', 'Team invitations');
        const cards = new Map();
        const loading = muted('Loading invitations…');
        loading.setAttribute('role', 'status');
        body.append(loading);
        let names = null;  // this person's agents. The cards wait for them: they stand above Join
        ask('GET', '/api/shared/agents').then(r => r.agents.map(a => a.name), () => []).then(got => { names = got; loading.remove(); draw(); });
        function draw() {
            if (!d.open) return;
            const entries = state?.incoming || [];
            if (!entries.length) return d.close();
            if (!names) return;
            for (const [id, card] of cards) {
                if (!entries.some(i => i.id === id && i.state === card.dataset.state)) {
                    card.remove();
                    cards.delete(id);
                }
            }
            for (const entry of entries) {
                if (cards.has(entry.id)) continue;
                const card = el('section', 'nearby-card'), error = problem();
                card.dataset.state = entry.state;
                cards.set(entry.id, card);
                body.append(card);
                card.append(el('h3', '', label(entry) + ' invited you to #' + entry.channel));
                if (entry.changed) card.append(el('strong', '', 'This name is on another device than before. Check with your teammate first.'));
                const name = nameField(username);
                let pick;
                const controls = el('div');
                if (names.length) {
                    pick = chooseAgents(names, name);
                    pick.box.append(el('p', 'help-muted trust-host', trust));
                    controls.append(pick.box);
                }
                const hint = problem();
                checkName(entry, name, hint);
                card.append(field('Join as', name), nameNote(hint, 'This name is only for this channel. Your profile stays the same.'), controls);
                function action(text, kind, cls) {
                    const b = button(text, () => during(b, async () => {
                        const joining = kind === 'join';
                        if (joining && !name.value.trim()) { name.focus(); throw new Error('Enter a name for this channel.'); }
                        const result = await Busy.wait('Updating invitation…', send(route('incoming', entry, kind),
                            joining ? {name: name.value.trim(), agents: pick?.chosen() || []} : {}));
                        if (joining) { d.close(); joined(result); }
                        await refresh();
                    }, error), cls);
                    return b;
                }
                card.append(actions(action('Join', 'join', 'primary'),
                    action('Decline', 'decline'), action('Block device', 'block', 'shared-link')), error);
            }
        }
        review = {draw};
        d.addEventListener('close', () => { if (review?.draw === draw) review = null; });
        draw();
    }

    // Poll only while this dialog is visible. Search stays local to this page.
    function find(d, channel, prepare, delivered) {
        const root = el('section', 'nearby-search'), search = el('input'), error = problem();
        const results = el('div', 'nearby-results'), note = el('p', 'nearby-unsure'), pending = el('div'), status = muted('Looking for teammates…');
        status.setAttribute('role', 'status');
        search.type = 'search';
        search.placeholder = 'Name or device nickname';
        const found = el('div', 'nearby-found'), order = new Map();
        found.append(status, error, pending, results, note);
        root.append(field('Find teammates', search), found);
        note.setAttribute('role', 'status');
        let people = [], issue = '', last, timer, busy = false, asked = false;
        function draw() {
            root.hidden = state === null || !d.open;  // null: this app can't look for teammates
            if (!state || root.hidden || !asked) return;  // until the first answer it says that it looks
            // Only the latest invitation of each person. Whether somebody is in the channel is said in the list.
            const latest = new Map(state.outgoing.filter(i => i.channel === channel).map(i => [i.person.id, i]));
            const inside = p => p.standing === 'member', listed = new Map(people.map(p => [p.id, p]));
            const sent = [...latest.values()].filter(i => !listed.has(i.person.id) || !inside(listed.get(i.person.id)));
            const active = new Set(sent.filter(i => i.state === 'sent').map(i => i.person.id));
            const term = search.value.trim().toLowerCase();
            const matches = people.filter(p => !active.has(p.id) && label(p).toLowerCase().includes(term));
            const key = JSON.stringify([matches, sent, issue, term, busy]);
            if (key === last) return;
            last = key;
            status.textContent = issue || (matches.length || active.size ? '' : term ? 'No matching teammates.'
                : 'No one found yet. Ask your teammate to turn on “Let teammates find me” in Settings → General, or use an invite code.');
            results.replaceChildren();
            pending.replaceChildren();
            for (const person of matches) {
                const line = el('div', 'member-row');
                const invite = button('Invite', async () => {
                    if (busy) return;
                    busy = true;
                    draw();
                    error.textContent = '';
                    try {
                        const agents = await prepare();
                        if (!d.open) return;
                        const entry = await Busy.wait('Sending invitation…', send('/invite', {person: person.id, channel, agents}));
                        if (entry.state === 'sent') delivered();
                        await refresh();
                        refreshHosted();
                    } catch (e) { error.textContent = e.message; }
                    finally { busy = false; draw(); }
                });
                invite.disabled = busy;
                const words = el('span', 'member-words', label(person));
                const about = inside(person) ? 'In this channel' : person.standing === 'name' ? 'A member has this name'
                    : person.known ? 'Invited before' : '';
                if (about) words.append(el('small', '', about));
                line.append(words, ...(inside(person) ? [] : [invite]));
                results.append(line);
            }
            // A direct invite stays possible: the user may well know who it is.
            const open = matches.some(p => p.unsure && !inside(p));     // nobody left to choose: no note
            const names = why => !open ? '' : [...new Set(matches.filter(p => p.unsure === why).map(p => p.name))].join(', ');
            const similar = names('similar'), changed = names('changed');
            note.textContent = !similar && !changed ? '' : (similar ? `Similar names: ${similar}. ` : '')
                + (changed ? `On another device than before: ${changed}. ` : '')
                + 'Not sure who is who? Copy an invite code and send it privately. A direct invite could bring in the wrong person.';
            for (const i of sent.slice().reverse()) {
                const card = el('div', 'nearby-card');
                const title = {sent: 'Waiting for a reply', joined: 'Joined',
                    declined: 'Declined', expired: 'Expired', failed: 'Could not deliver'}[i.state];
                card.append(el('strong', '', label(i.person) + ' · ' + title));
                function change(text, kind) {
                    const b = button(text, () => during(b, async () => {
                        await Busy.wait('Updating invitation…', send(route('outgoing', i, kind)));
                        await refresh();
                    }, error));
                    return b;
                }
                if (i.state === 'sent') card.append(actions(change('Cancel', 'cancel')));
                pending.append(card);
            }
        }
        async function poll() {
            if (!d.open || !d.isConnected) return;
            if (!document.hidden && state) {
                try {
                    const response = await read('/people?channel=' + encodeURIComponent(channel));
                    // Somebody new comes below those on show: nobody's Invite moves to another person's place.
                    for (const p of response.people) if (!order.has(p.id)) order.set(p.id, order.size);
                    people = response.people.sort((a, b) => order.get(a.id) - order.get(b.id));
                    issue = response.problem || '';
                } catch (e) { people = []; issue = e.message; }
                asked = true;
                draw();
            }
            if (d.open && d.isConnected) timer = setTimeout(poll, 2000);
        }
        search.oninput = draw;
        finder = {draw};
        d.addEventListener('close', () => { clearTimeout(timer); if (finder?.draw === draw) finder = null; });
        draw();
        poll();
        return root;
    }

    function offerVisibility(d, body, saveName) {
        const box = el('section', 'nearby-card'), toggle = el('input'), caption = el('label');
        const note = muted(''), error = problem(), prompt = el('div'), name = el('input');
        toggle.type = 'checkbox';
        toggle.id = 'join-visible';
        caption.append(toggle, ' Let teammates find me');
        name.maxLength = 20;
        prompt.hidden = true;
        let needsName = false;
        const save = button('Save name and turn on', () => update(true, true));
        prompt.append(field('Your profile name', name), muted('This is your name throughout WingsDesk.'), actions(save));
        const review = button('Review invitations', () => { d.close(); openInbox(); }, 'shared-link');
        box.append(el('strong', '', 'No code?'), muted('Teammates can invite you without a code. Anyone on this network can see your name and device nickname while this is on.'),
            caption, note, prompt, error, review);
        body.append(box);
        function draw() {
            box.hidden = !state;
            if (!state) return;
            toggle.checked = state.visible;
            const unnamed = !state.name || ['user', 'host'].includes(state.name.toLowerCase());
            if (!unnamed) needsName = false;
            prompt.hidden = !(needsName || (state.visible && unnamed));
            save.textContent = state.visible ? 'Save name' : 'Save name and turn on';
            note.textContent = state.problem || (state.visible ? 'Visible as ' + label(state) : '');
            review.hidden = !state.incoming.length;
        }
        async function update(visible, rename = false) {
            toggle.disabled = save.disabled = true;
            error.textContent = '';
            try {
                if (rename) await Busy.wait('Saving settings…', saveName(name));
                if (d.open && (!rename || !state.visible)) await Busy.wait('Saving settings…', send('/settings', {visible}));
            } catch (e) {
                if (e.data?.reason === 'name') { needsName = true; prompt.hidden = false; name.focus(); }
                error.textContent = e.message;
            } finally {
                await refresh();
                toggle.disabled = save.disabled = false;
                draw();
            }
        }
        toggle.onchange = () => update(toggle.checked);
        joinPanel = {draw};
        d.addEventListener('close', () => { if (joinPanel?.draw === draw) joinPanel = null; });
        draw();
    }

    return {find, setup, refresh, offerVisibility};
};
