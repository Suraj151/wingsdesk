/* Shared channels: the "+" menu, joining with an invite, the line above the chat with the members,
 * inviting people, and the channels other people host.
 *
 * A joined channel is a normal channel whose name is its key ("shared-" + 16 hex digits, never a valid
 * local name), so tabs, unread counts and the timeline work as for any other. appendMessage asks who()
 * who wrote a message from another computer. Their names and text are untrusted.
 *
 * Messages, members and files of a joined channel live on the host's computer: this file keeps them in
 * memory only. The one thing saved here is the username this person last joined with.
 */
(function () {
    'use strict';

    const KEY = /^shared-[0-9a-f]{16}$/;
    const NAME_KEY = 'wingsdesk-shared-name';
    const USERNAME = /^[a-z0-9][a-z0-9_-]{0,31}$/i;
    const USERNAME_RULE = 'Use 1 to 32 letters, digits, _ or -, starting with a letter or digit.';
    const PAGE = 100;
    const $ = id => document.getElementById(id);
    const ICON = '<svg class="shared-icon" width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" aria-hidden="true"><circle cx="6" cy="5.5" r="2.5"/><path d="M1.5 13.5c.3-2.7 2-4.2 4.5-4.2s4.2 1.5 4.5 4.2M10.5 3.2a2.5 2.5 0 0 1 0 4.6M12.3 9.8c1.3.6 2 1.8 2.2 3.7"/></svg>';

    const joined = new Map();   // key -> channel as GET /api/shared gives it
    const views = new Map();    // key -> {loaded, loading, more, error}
    let hosted = new Map();     // local channel name -> what GET /api/sharing says about it
    let canJoin = null, canHost = null;  // null: not answered yet
    let menuNews = null;  // an open "+" menu learns of the answer
    let news = 0;               // counts the lists the server sent by itself, which are always newer than an answer
    let known = false;          // the list of joined channels has arrived at least once
    const unsent = new Map();   // channel -> the last message that failed there, and its number
    const drafts = new Map();   // channel -> {text, files, reply} not sent yet, while another channel is open
    let sending = false, draftOf = null;  // `draftOf`: the channel the text box belongs to
    const asked = new Map();    // channel -> the questions for a co-owner that its rows show
    const waiting = [];         // sent while another was on its way

    const is = name => KEY.test(name || '');
    const view = key => views.get(key) || views.set(key, {}).get(key);
    const label = name => joined.get(name)?.channel ?? (is(name) ? 'team channel' : name);
    const shared = name => joined.get(name) || hosted.get(name);
    function host(name = activeChannel) {
        const c = joined.get(name);
        return c ? c.owner : hosted.has(name) ? username : null;
    }
    /** Members of an own channel who can't hear at once that it is deleted. */
    const absent = name => (hosted.get(name)?.members || []).filter(m => m.role !== 'owner' && window.People?.away(name, m.member_id)).map(m => m.name);
    /** This person's name in a shared channel. Null in other channels. */
    const me = (name = activeChannel) => joined.get(name)?.me.name ?? (hosted.has(name) ? username : null);

    // In a shared channel agents are called owner/agent, so everybody can have a Claude. In this page an own agent
    // keeps its short name ("claude"), and another person's is always known by the full one ("asha/claude").

    // Missing means all current and future agents. An explicit empty list means none.
    let privateLists = new Map();
    const registered = () => Object.keys(agentConfig).filter(n => agentConfig[n].state !== 'pending');
    function isIn(agent, channel = activeChannel) {
        const team = shared(channel);
        if (team?.agents) return team.agents.some(a => a.added && a.name === agent);
        if (is(channel)) return false;
        return !!team || !privateLists.has(channel) || privateLists.get(channel).includes(agent);
    }
    function agentsIn(channel = activeChannel) {
        return registered().filter(name => isIn(name, channel));
    }
    function applyLists(lists) {
        if (!lists) return;
        privateLists = new Map(Object.entries(lists));
        render();
        $('members-dialog')?.redraw?.();
    }
    async function setPrivateAgent(channel, agent, added) {
        const data = await ask('POST', '/api/channel-agents', {channel, agent, added});
        applyLists(data.channel_agents);
    }
    function addHint(missing) {
        const box = $('channel-agent-hint'), channel = activeChannel;
        const excluded = !shared(channel) && privateLists.has(channel)
            ? missing.filter(n => Object.hasOwn(agentConfig, n) && !isIn(n)) : [];
        const key = JSON.stringify([channel, excluded]);
        if (box._key === key) return;
        box._key = key;
        box.hidden = !excluded.length;
        box.replaceChildren();
        for (const agent of excluded) {
            const row = el('div'), error = problem();
            const add = button('Add', () => during(add, async () => {
                await setPrivateAgent(channel, agent, true);
                if (activeChannel === channel) $('input').focus();
            }, error), 'review-plain');
            add.setAttribute('aria-label', 'Add @' + agent + ' to #' + channel);
            row.append('@' + agent + ' is not in #' + channel + ' and won’t receive this message. ', add, error);
            box.append(row);
        }
    }
    /** Other people's agents in a shared channel, with what this person may do with each. */
    function offers(channel = activeChannel) {
        const c = shared(channel);
        return (c?.agent_access || []).map(a => {
            const owner = a.owner || c.owner;
            return { ...a, owner, owner_id: a.owner_id || 'owner', tag: a.tag || `${owner}/${a.name}`, online: a.online !== false };
        });
    }
    /** Every agent this person can ask here, own ones first. */
    const usable = (channel = activeChannel) => [...agentsIn(channel), ...offers(channel).filter(a => a.state === 'allowed' && a.online).map(a => a.tag)];
    const agentName = (agent, channel = activeChannel) => me(channel) && !agent.includes('/') ? `${me(channel)}/${agent}` : agent;
    /** The tag for an agent. A server that does not know owner/agent yet gets the short one. */
    const agentTag = (agent, channel = activeChannel) => shared(channel)?.agent_tags ? agentName(agent, channel) : agent.split('/').pop();
    /** Whose agent wrote a message, for in front of its name. */
    function ownerOf(msg) {
        const c = joined.get(msg.channel);
        if (msg.kind === 'agent' && msg.owner && shared(msg.channel)) return msg.owner;
        if (c) return msg.kind !== 'agent' ? '' : (c.members.find(m => m.member_id === msg.owner_member_id)?.name || c.owner);
        return hosted.has(msg.channel) && msg.origin !== 'guest' && resolveAgent(msg.sender.toLowerCase()) ? username : '';
    }
    /** The owner's name in front of agents, after a channel became shared, stopped being shared, or its host was renamed. */
    const drawnOwners = new Map();
    function renameOwners() {
        if (historyLoading) return void setTimeout(renameOwners, 300);
        const now = new Map([...hosted.keys(), ...joined.keys()].map(name => [name, host(name)]));
        const changed = new Set([...now.keys(), ...drawnOwners.keys()].filter(name => now.get(name) !== drawnOwners.get(name)));
        if (!changed.size) return;
        const before = new Map(drawnOwners);
        for (const name of changed) if (now.has(name)) drawnOwners.set(name, now.get(name)); else drawnOwners.delete(name);
        for (const slot of messageParts('.msg-owner')) {
            const row = slot.closest('.message');
            if (!changed.has(row.dataset.channel) || (!slot.dataset.agent && !resolveAgent(row.querySelector('.msg-sender').textContent.toLowerCase()))) continue;
            // Another member's agent keeps that member's name.
            if (slot.dataset.agent && slot.textContent && slot.textContent !== before.get(row.dataset.channel) + '/') continue;
            const owner = now.get(row.dataset.channel);
            slot.textContent = owner ? owner + '/' : '';
        }
    }
    const possessive = name => name + '’s';

    // --- Requests ---

    async function ask(method, path, body) {
        let response;
        try {
            response = await fetch(path, {
                method, cache: 'no-store',
                headers: { 'X-Session-Token': window.SESSION_TOKEN, ...(body ? { 'Content-Type': 'application/json' } : {}) },
                body: body && JSON.stringify(body),
            });
        } catch (_) {
            throw Object.assign(new Error('WingsDesk does not answer. Try again in a moment.'), { status: 0 });
        }
        const data = await response.json().catch(() => ({}));
        if (response.ok) return data;
        const text = [data.error, data.detail].find(t => typeof t === 'string');
        throw Object.assign(Again.failed(response, text || 'That did not work. Try again in a moment.'), { data });
    }
    const missing = error => [403, 404, 405].includes(error.status);

    // --- Small element helpers ---

    function el(tag, cls, text) {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    }
    function button(text, onclick, cls = '') {
        const b = el('button', cls, text);
        b.type = 'button';
        b.onclick = onclick;
        return b;
    }
    function html(text) {
        const box = document.createElement('template');
        box.innerHTML = text;
        return box.content;
    }

    // --- People, and who wrote a message ---

    const base = channel => is(channel) ? `/api/shared/${channel}` : `/api/sharing/${encodeURIComponent(channel)}`;
    const pictureOf = (channel, id) => `${base(channel)}/avatars/${encodeURIComponent(id)}`;

    function face({ id, name, label, agent, external, picture, access }) {
        // The same dot for the agents of other people, known by owner/agent. In messages there is none.
        const known = access ? label : name, dot = agent && (!external || access);
        const badge = dot ? `<span class="agent-dot" data-state="${agentStateOf(known)}" data-agent="${escapeHtml(known)}"></span>`
            : external ? '<span class="away-badge" title="From another computer"></span>' : '';
        return `<div class="avatar-wrap"${dot ? ` title="${escapeHtml(agentTitleOf(known))}"` : ''}><div class="avatar" style="background-color: ${agent ? getColor(name) : People.color(id)}">`
            + `${agent ? getAvatarSvg(name) : People.avatar({ name, picture })}</div>${badge}</div>`;
    }

    /** For a message from another computer: how to show its author. Null for this computer's own messages. */
    function who(msg) {
        const channel = joined.get(msg.channel);
        if (!is(msg.channel) && msg.origin !== 'guest') return null;
        const agent = msg.kind === 'agent', me = channel?.me.member_id;
        const self = !agent && !!channel && msg.member_id === me;
        const owner = agent && channel?.members.find(m => m.member_id === msg.owner_member_id);
        return {
            self, color: self ? 'var(--user-color)' : agent ? getColor(msg.sender) : People.color(msg.member_id),
            avatar: self ? '' : face({ id: msg.member_id, name: msg.sender, agent, external: !owner || owner.member_id !== me,
                picture: pictureOf(msg.channel, msg.member_id) }),
        };
    }

    /** Text from another computer: no pictures loaded from the web by itself, no links into this computer's files. */
    function safeText(text) {
        const holder = el('div');
        holder.append(html(text));
        for (const img of holder.querySelectorAll('img')) {
            const link = el('a', '', img.alt || img.getAttribute('src') || 'picture');
            if (img.hasAttribute('src')) Object.assign(link, { href: img.getAttribute('src'), target: '_blank', rel: 'noopener' });
            img.replaceWith(link);
        }
        for (const a of holder.querySelectorAll('a.file-link')) a.replaceWith(a.textContent);
        return holder.innerHTML;
    }

    function members(name = activeChannel) {
        const c = joined.get(name), people = [], agents = [];
        const add = (m, host, you) => {
            people.push({ id: m.member_id, name: m.name, you, host, external: !you, picture: you ? People.OWN : pictureOf(name, m.member_id) });
            if (!shared(name)?.agent_access) for (const a of m.agents || []) agents.push({ name: a, label: `${m.name}/${a}`, agent: true, external: !you, closed: !c?.allow_agents && !you });
        };
        if (shared(name)) for (const key of agentsIn(name)) agents.push({ name: key, label: agentName(key, name), agent: true });
        for (const a of offers(name)) agents.push({ name: a.name, label: a.tag, agent: true, external: true, access: a, closed: a.state !== 'allowed' || !a.online });
        if (c) {
            // Just after joining, or with the host away since the start, the list has not arrived: these two are known.
            const known = c.members.length || c.status === 'removed' ? c.members
                : [{ member_id: 'owner', name: c.owner, role: 'owner' }, { ...c.me, role: 'member' }];
            for (const m of known) add(m, m.role === 'owner', m.member_id === c.me.member_id);
            return { people, agents };
        }
        people.push({ id: 'owner', name: username, you: true, host: hosted.has(name), picture: People.OWN });
        if (!hosted.has(name)) for (const key of agentsIn(name)) agents.push({ name: key, label: agentConfig[key].label || key, agent: true });
        for (const m of hosted.get(name)?.members || []) if (m.role !== 'owner') add(m, false, false);
        return { people, agents };
    }
    // Count the same people and agents as Members, including agents we cannot ask.
    function otherParticipant() {
        const team = shared(activeChannel);
        if (team?.members?.length > 2 || (is(activeChannel) && !team?.members?.length)) return null;
        const { people, agents } = members();
        if (people.length + agents.length !== 2 || !people.some(p => p.you)) return null;
        return people.find(p => !p.you) || agents[0];
    }
    function updatePictures(name, list) {
        for (const m of list) if (m.member_id !== joined.get(name)?.me.member_id) People.setPicture(pictureOf(name, m.member_id), m.avatar_rev);
    }

    /** For the @ list: the other people here and their agents, and in a joined channel the own agents too. */
    function mentions() {
        const { people, agents } = members();
        const all = is(activeChannel), open = agents.filter(a => !a.closed && (all || a.access));
        return [...people.filter(m => !m.you), ...open]
            .map(m => ({ name: m.agent ? agentTag(m.access ? m.label : m.name) : m.name, label: m.label || m.name, avatar: face(m) }))
            .concat(all && open.length > 1 ? [{ name: 'all agents', label: 'all agents', color: 'var(--accent)' }] : []);
    }

    /** Names of the other people in this channel. */
    const people = () => is(activeChannel)
        ? (joined.get(activeChannel)?.members || []).filter(m => m.member_id !== joined.get(activeChannel).me.member_id).map(m => m.name)
        : (hosted.get(activeChannel)?.members || []).filter(m => m.role !== 'owner').map(m => m.name);

    // --- Messages of a joined channel, in the normal timeline ---

    const rows = key => messageRows().filter(e => e.dataset.channel === key);
    const number = id => Number(String(id).split('-').pop());

    const file = (channel, f) => ({ file_id: f.file_id, name: String(f.name || 'File'), size: f.size,
        kind: f.kind === 'image' ? 'image' : 'file', url: `${base(channel)}/files/${f.file_id}` });

    // Store only feed numbers and pin state on this device, never another member's text.
    const pins = new Map();
    const pinKey = key => 'wingsdesk.pins.' + key;
    function loadPins(key) {
        if (pins.has(key)) return;
        const entries = new Map();
        try {
            const saved = JSON.parse(localStorage.getItem(pinKey(key)) || '{}');
            for (const [id, state] of Object.entries(saved)) {
                if (/^[1-9]\d{0,15}$/.test(id) && ['todo', 'done'].includes(state)) entries.set(id, state);
            }
        } catch { /* private storage unavailable */ }
        pins.set(key, entries);
    }
    function pin(id, action) {
        const key = id.slice(0, id.lastIndexOf('-')), n = String(number(id)), entries = pins.get(key);
        if (!entries) return;
        const old = entries.get(n);
        if (action === 'remove' || action === 'cycle' && old === 'done') entries.delete(n);
        else entries.set(n, old === 'todo' ? 'done' : 'todo');
        try {
            if (entries.size) localStorage.setItem(pinKey(key), JSON.stringify(Object.fromEntries(entries)));
            else localStorage.removeItem(pinKey(key));
        } catch { showToast('Pins are only available until this window closes.', 'error'); }
        if (hasMessage(id)) updateTodoState(id, entries.get(n));
        else redrawPins();
    }
    function pinned() {
        const items = {};
        for (const [key, entries] of pins) {
            const channel = joined.get(key);
            if (!channel || channel.unsure || channel.status === 'removed') continue;
            for (const [n, status] of entries) items[key + '-' + n] = status;
        }
        return items;
    }
    // An old pin can outlive the most recent page. Read history only when the person opens it.
    async function openPin(key, id, control) {
        return openHistoryRow(key, id, control, null);
    }

    function openSearchHit(key, feedId, dialog, control) {
        if (!Number.isSafeInteger(feedId) || feedId < 1 || !joined.has(key)) return;
        return openHistoryRow(key, key + '-' + feedId, control, dialog);
    }

    async function openHistoryRow(key, id, control, dialog) {
        const v = view(key);
        try {
            await Busy.run(control, dialog ? 'Opening message…' : 'Opening pinned message…', async () => {
                if (!v.loaded && !v.loading) await load(key);
                await v.pending;
                while (views.get(key) === v && joined.has(key) && control.isConnected &&
                       (dialog ? dialog.open && activeChannel === key : pinState(id))) {
                    if (hasMessage(id)) {
                        if (await dialog?.close() === false) return;
                        if (!dialog?.stays) switchChannel(key);  // it would close a window that stays beside the chat
                        if (activeChannel === key) scrollToMessage(id, true);
                        return;
                    }
                    if (!v.loaded || v.loading || joined.get(key).unsure) throw Error('Try again when the channel finishes loading.');
                    if (!await fetchBack(key, id) || !hasMessage(id)) {
                        throw Error(dialog ? 'This message is no longer available.' : 'This pinned message is no longer available.');
                    }
                }
            });
        } catch (error) { showToast(error.message, 'error'); }
    }

    /** A co-owner (Full system access to the host's computer) does here what the host can, see server/co_owner.py. */
    const coOwner = key => joined.get(key)?.own === true && joined.get(key).status === 'live';
    const ownVersion = key => joined.get(key)?.own_version || '';
    async function own(key, action, data = {}) {
        try { return (await ask('POST', `${base(key)}/own`, { action, data })).result; }
        catch (error) {
            if (!error.status || error.status === 502) delete error.status;  // no answer: it may have been done
            throw error;
        }
    }
    /** As `ask` to the host's own routes, for the same pages. */
    function askHost(key, method, path, body) {
        if (!is(key)) return ask(method, `${base(key)}${path}`, body);
        const cancel = /^\/invites\/(.+)$/.exec(path);
        if (method === 'GET') return own(key, 'look');
        if (cancel) return CoOwner.run(key, 'invite-cancel', { id: decodeURIComponent(cancel[1]) });
        return CoOwner.run(key, { '/invites': 'invite', '/revoke': 'revoke' }[path] || path.slice(1), body);
    }

    function removeOwn(row, control) {
        const key = row.dataset.channel, n = number(row.dataset.id);
        if (!row.classList.contains('self')) return askOnce('Delete this message?', ['This removes it and its attachments for everyone in the channel.'], 'Delete', async () => {
            try { await Busy.run(control, 'Deleting message…', () => own(key, 'message-delete', { id: n })); }
            catch (error) { showToast(error.message, 'error'); }
        });
        askOnce('Delete this message?', ['This removes your message and its attachments for everyone in the channel.'], 'Delete', async () => {
            if (!row.isConnected || key !== activeChannel) return;
            try {
                await Busy.run(control, 'Deleting message…', () => ask('POST', `${base(key)}/messages/${n}/remove`, {}));
            } catch (error) { showToast(error.message, 'error'); }
        });
    }

    function local(key, m) {
        return {
            id: `${key}-${m.id}`, channel: key, type: m.kind === 'system' ? 'system' : 'chat', kind: m.kind, file: m.kind === 'system' ? m.file : undefined,
            sender: String(m.sender), text: String(m.text), timestamp: m.timestamp,
            time: /^[\d:]{4,8}$/.test(m.time) ? m.time : '', member_id: m.member_id, owner_member_id: m.owner_member_id, owner: USERNAME.test(m.owner) ? m.owner : '',
            reply_to: Number.isSafeInteger(m.reply_to) ? `${key}-${m.reply_to}` : null,
            metadata: Array.isArray(m.refs) ? { refs: m.refs } : undefined,
            attachments: (Array.isArray(m.attachments) ? m.attachments : []).map(f => file(key, f)),
            reactions: m.kind !== 'system' && m.reactions && typeof m.reactions === 'object' ? { ...m.reactions } : undefined,
        };
    }

    /** The buttons of a question that the host's agent asks, for a co-owner (Full system access to the host's computer). The
     *  host says which questions are open to this person, and looks at the access again when the answer comes. */
    function question(row, key, id) {
        const c = joined.get(key), n = Number(String(id).slice(key.length + 1)), card = c?.cards?.find(q => q.id === n);
        const state = card ? JSON.stringify(card) : '';
        if ((row._question || '') === state) return;
        row._question = state;
        let box = row.querySelector('.decision-choices');
        if (!card) return void box?.remove();
        if (!box) row.querySelector('.msg-text').after(box = el('div', 'decision-choices'));
        box.replaceChildren();
        const other = by => by.by_id === c.me.member_id ? '' : by.by;
        if (card.resolved) return showAnswer(box, card.chosen, card.custom, other(card));
        renderQuestion(box, { id, uid: id, metadata: { choices: card.choices }, answer: async (_, choice, text) => {
            try {
                const said = await ask('POST', `${base(key)}/messages/${n}/decide`, choice === null ? { other: text } : { choice });
                return { ...said, by: other(said) };
            } catch (error) { throw Object.assign(error, { replyHint: error.message }); }
        } });
    }

    // One reaction of mine on a message of a joined channel; the same emoji again takes it back.
    async function react(rowId, emoji) {
        const at = String(rowId).lastIndexOf('-'), key = String(rowId).slice(0, at), id = Number(String(rowId).slice(at + 1));
        if (at < 1 || !Number.isSafeInteger(id) || !joined.has(key)) return null;
        const result = await ask('POST', `${base(key)}/react`, { id, emoji });
        window.MessageReactions?.update(`${key}-${id}`, result?.reactions || {});
        return result?.reactions || {};
    }

    function add(key, m, options) {
        if (!Number.isSafeInteger(m.id) || messageRow(`${key}-${m.id}`)) return;
        appendMessage(local(key, m), options);
        window.Reviews?.message(local(key, m));
        const row = messageRow(`${key}-${m.id}`);
        if (!row) return;  // far below what is read: let go again at once
        // My own message can arrive before an earlier one from somebody else.
        let before = null;
        for (let e = row.previousElementSibling; e; e = e.previousElementSibling) {
            if (e.dataset.channel !== key || !e.dataset.id) continue;
            if (number(e.dataset.id) < m.id) break;
            before = e;
        }
        before?.before(row);
    }

    function prepend(key, messages) {
        const box = document.createDocumentFragment(), days = lastMessageDates;
        lastMessageDates = {};
        historyBatchRows = new Map();
        for (const m of messages) {
            if (Number.isSafeInteger(m.id) && !messageRow(`${key}-${m.id}`)) appendMessage(local(key, m), { history: true, container: box });
        }
        historyBatchRows = null;
        const lastDay = lastMessageDates[key];
        lastMessageDates = days;
        if (!box.childElementCount) return;
        let first = rows(key)[0];
        if (first?.classList.contains('date-divider') && first.dataset.date === lastDay) {
            first.remove();
            first = rows(key)[0];
        }
        if (!first) {
            if (lastDay) lastMessageDates[key] = lastDay;
            $('messages').append(box);
            return;
        }
        const timeline = $('timeline'), was = first.getBoundingClientRect().top;
        first.before(box);
        const moved = first.getBoundingClientRect().top - was;
        if (key === activeChannel && !autoScroll && moved) timeline.scrollTo({ top: timeline.scrollTop + moved, behavior: 'instant' });
    }

    function clearRows(key) {
        for (const row of rows(key)) {
            dropRow(row);
        }
        delete lastMessageDates[key];
        forgetPages(key);
        forgetPictures(base(key) + '/files/');
    }
    function forget(key) {
        clearRows(key);
        views.delete(key);
        pins.delete(key);
        try { localStorage.removeItem(pinKey(key)); } catch { /* unavailable */ }
        redrawPins();
    }

    async function load(key) {
        const v = view(key), channel = joined.get(key);
        if (v.loading || !channel || channel.status === 'removed') return;
        v.loading = true;
        render();
        try {
            const page = await (v.pending = ask('GET', `/api/shared/${key}/messages?limit=${PAGE}`));
            if (views.get(key) !== v) return;
            let have = rows(key).filter(e => e.dataset.id).map(e => number(e.dataset.id));
            // After a long break the newest page may not reach the messages already here: start again.
            if (have.length && !newerThere(key) && page.more && page.messages[0]?.id > Math.max(...have)) { clearRows(key); have = []; }
            if (newerThere(key)) { /* the newest ones come when somebody scrolls down to them */ }
            else if (have.length) for (const m of page.messages) add(key, m, { history: true });
            else prepend(key, page.messages);
            if (!v.loaded || !have.length) v.more = page.more;
            const reading = v.loaded && have.length && !autoScroll;  // read again after a lost connection: the reader stays where he is
            v.loaded = true;
            v.error = '';
            ReadMarks.came(key, newsIds(channel, page.messages), page.messages.map(m => m.id), true);
            if (v.welcome) welcome(key);
            if (key === activeChannel) {
                if (!reading) fillVisibleHistory();
                // Live notifications can span several pages before the first open.
                const target = unreadTarget;
                if (target?.channel === key) {
                    while (v.more && unreadTarget === target && key === activeChannel && !hasMessage(target.id)) {
                        const first = rows(key).find(row => row.dataset.id);
                        if (!first || number(first.dataset.id) <= number(target.id)) break;
                        await previousPage(key, v, first);
                        if (views.get(key) !== v || rows(key).find(row => row.dataset.id) === first) break;
                    }
                    if (key !== activeChannel || unreadTarget !== target) return;
                    if (showFirstUnread(key)) return;
                    unreadTarget = null;
                    autoScroll = true;
                }
                if (autoScroll) scrollToBottom(true);
            }
        } catch (error) {
            v.error = error.message;
        } finally {
            v.pending = null;
            v.loading = false;
            render();
        }
    }

    async function loadOlder() {
        const key = activeChannel, v = views.get(key), timeline = $('timeline');
        if (!is(key) || !v?.loaded || !v.more || v.loading || timeline.scrollTop > timeline.clientHeight) return;
        const parked = olderHistoryBox();
        if (parked && [...parked.children].some(isActiveRow)) return;  // those come first
        const first = rows(key).find(e => e.dataset.id);
        if (!first) return;
        try { await previousPage(key, v, first); } catch { /* scrolling again asks again */ }
    }

    async function previousPage(key, v, first) {
        v.loading = true;
        try {
            const page = await ask('GET', `/api/shared/${key}/messages?limit=${PAGE}&before=${number(first.dataset.id)}`);
            if (views.get(key) !== v || rows(key).find(e => e.dataset.id) !== first) return;  // let go meanwhile: scrolling asks again
            prepend(key, page.messages);
            v.more = page.more && page.messages.length > 0;
        } finally { v.loading = false; }
    }

    /** The number of the first message here when the host has older ones, else null. With `more`: whether it has. */
    function olderThere(key, more) {
        const v = view(key);
        if (more !== undefined) v.more = more;
        const first = v.more && rows(key).find(e => e.dataset.id);
        return first ? number(first.dataset.id) : null;
    }

    function welcome(key) {
        view(key).welcome = false;
        const row = el('div', 'message system-msg');
        row.dataset.channel = key;
        row.append(el('span', 'msg-text', 'You joined. You can see messages since sharing started.'));
        row.style.display = key === activeChannel ? '' : 'none';
        $('messages').append(row);
    }

    const isNews = (channel, m) => m.kind !== 'system' && (m.member_id !== channel.me.member_id || m.kind === 'agent');
    const newsIds = (channel, messages) => messages.filter(m => isNews(channel, m)).map(m => m.id);
    const counted = new Set();
    /** What came while this page was closed. An opened channel reads its messages anyway (load). */
    async function count(key) {
        counted.add(key);
        try {
            const { messages } = await ask('GET', `/api/shared/${key}/messages?limit=${PAGE}`);
            if (joined.has(key)) ReadMarks.came(key, newsIds(joined.get(key), messages), messages.map(m => m.id), true);
        } catch { counted.delete(key); }  // asked again with the next change of the list
    }

    function receive({ key, messages }) {
        const channel = joined.get(key);
        if (!channel || !Array.isArray(messages)) return;
        const v = view(key), others = messages.filter(m => isNews(channel, m));
        meanwhile(key, turn => turn.came.push(...messages.map(m => local(key, m))));
        if (others.length && soundEnabled && !document.hasFocus()) playNotificationSound('');
        if (v.loaded || v.loading) {
            for (const m of messages) if (newerThere(key)) passBy(local(key, m)); else add(key, m);
        } else if (key !== activeChannel && others.length) {
            ReadMarks.came(key, others.map(m => m.id), messages.map(m => m.id));  // read from the host when opened
        }
    }

    /** Messages of the open channel that are on the page, newest first. */
    function search(text) {
        const wanted = text.toLowerCase(), hits = [];
        if (!wanted) return hits;
        for (const row of rows(activeChannel).reverse()) {
            const said = row.dataset.rawText;
            if (said === undefined) continue;
            const sender = (row.querySelector('.msg-owner')?.textContent || '') + row.querySelector('.msg-sender').textContent;
            const files = [...row.querySelectorAll('.msg-attachments [title]')].map(f => f.alt || f.dataset.name).join(' ');
            const all = `${said} ${files}`, at = all.toLowerCase().indexOf(wanted);
            if (at < 0 && !sender.toLowerCase().includes(wanted)) continue;
            hits.push({ row: row.dataset.id, channel: label(activeChannel), sender, when: row.querySelector('.msg-time').textContent,
                excerpt: all.slice(Math.max(0, at - 60), Math.max(0, at) + 140) });
        }
        return hits;
    }

    // --- Which channels there are ---

    function setJoined(list) {
        const next = new Map(), old = new Map([...joined.keys()].map(key => [key, offers(key)]));
        for (const c of Array.isArray(list) ? list : []) if (is(c.key) && c.me && Array.isArray(c.members)) next.set(c.key, c);
        for (const [key, old] of joined) {
            if (!next.has(key)) { forget(key); counted.delete(key); ReadMarks.forget(key); }
            else if (next.get(key).status === 'removed' && old.status !== 'removed') { forget(key); ReadMarks.forget(key); }
        }
        const was = new Map([...joined].map(([key, c]) => [key, c.status]));
        let back = false;  // the host of a channel answers again
        joined.clear();
        for (const [key, c] of next) {
            if (c.status === 'live' && was.get(key) && was.get(key) !== 'live') back = true;
            joined.set(key, c);
            if (c.status !== 'removed') loadPins(key);
            tellAccess(key, old.get(key), c.status === 'live' && !!c.agent_access);
        }
        known = true;
        if (back) Again.now();
        for (const [key, c] of joined) updatePictures(key, c.members);
        for (const [key, c] of joined) {
            const cards = JSON.stringify(c.cards || []);
            if ((asked.get(key) || '[]') !== cards) for (const row of rows(key)) if (row.dataset.id) question(row, key, row.dataset.id);
            asked.set(key, cards);
        }
        renameOwners();
        window.WorkspaceLines?.refresh();  // the owner's buttons on grey lines drawn before this was known
        if (is(activeChannel) && !joined.has(activeChannel)) switchChannel('general');
        else if (joined.has(activeChannel) && !view(activeChannel).loaded) load(activeChannel);
        for (const [key, c] of joined) if (c.status === 'live' && key !== activeChannel && !view(key).loaded && !counted.has(key)) count(key);
        renderChannelTabs();
        render();
    }

    /** Says what changed about other people's agents: an answer arrived, or one can't be used any more. */
    function tellAccess(channel, before = [], complete = true) {
        const now = offers(channel), where = `in #${label(channel)}.`;
        for (const a of now) {
            const was = before.find(b => b.id === a.id)?.state;
            if (was === 'waiting' && a.state === 'allowed') showToast(`${a.owner} allowed you to use ${a.tag} ${where}`);
            if (was === 'waiting' && a.state === 'declined') showToast(`${a.owner} did not allow ${a.tag} ${where}`);
            if (was === 'allowed' && a.state !== 'allowed') showToast(`You can no longer use ${a.tag} ${where}`);
        }
        if (complete) for (const b of before) {  // taken out of the channel, or stopped
            if (b.state === 'allowed' && !now.some(a => a.id === b.id)) showToast(`You can no longer use ${b.tag} ${where}`);
        }
    }

    let hostedTurns = 0, hostProblem = null, hostedAnswer = '';  // why nobody can connect to the channels of this computer
    async function refreshHosted() {
        const turn = ++hostedTurns;
        try {
            const { channels, problem } = await ask('GET', '/api/sharing');
            if (turn !== hostedTurns) return;  // an older answer must not replace a newer one
            canHost = true;
            Again.done('hosted');
            menuNews?.();
            // Asked again every few seconds: when nothing changed, nothing is drawn again. A redrawn list loses the button
            // that is being pressed, and the keyboard that is on it.
            const answer = JSON.stringify([channels, problem]);
            if (answer === hostedAnswer) return;
            hostedAnswer = answer;
            const old = new Map([...hosted.keys()].map(name => [name, offers(name)]));
            hostProblem = problem;
            hosted = new Map(channels.filter(c => c.shared).map(c => [c.channel, c]));
            for (const name of hosted.keys()) tellAccess(name, old.get(name));
        } catch (error) {
            if (turn !== hostedTurns) return;
            if (missing(error)) { canHost = false; menuNews?.(); Again.done('hosted'); }
            else Again.later('hosted', error, refreshHosted);  // or "New team channel" stays away until the page is loaded again
            return;
        }
        for (const [name, c] of hosted) updatePictures(name, c.members.filter(m => m.role !== 'owner'));
        renderChannelTabs();
        render();
        shareLines();
        renameOwners();
        window.WorkspaceLines?.refresh();  // the owner's buttons on grey lines drawn before this was known
        $('members-dialog')?.redraw?.();
    }

    /** After a change to one channel, instead of waiting for the server's news about it. */
    async function readAgain(channel) {
        if (!is(channel)) return refreshHosted();
        const seen = news, { channels } = await ask('GET', '/api/shared');
        if (seen === news) setJoined(channels);
        $('members-dialog')?.redraw?.();
    }

    const AWAY_LONG = 60000, awaySince = new Map();

    /** At every connection: what was missed while disconnected is read again. */
    /** `retry`: only this read is made once more, nothing else is hurried by it. */
    async function refresh(retry) {
        nearby?.refresh();
        counted.clear();
        Again.begun('joined');
        Again.begun('hosted');
        if (retry !== true) Again.now();
        refreshHosted();
        try {
            const seen = news, { channels } = await ask('GET', '/api/shared');
            canJoin = true;
            Again.done('joined');
            menuNews?.();
            const before = [...views].filter(([, v]) => v.loaded).map(([key]) => key);
            if (seen === news) setJoined(channels);
            for (const key of before) load(key);
            window.ChannelWork?.reload();
            window.WorkspaceUse?.refresh();
        } catch (error) {
            if (missing(error)) { canJoin = false; menuNews?.(); Again.done('joined'); setJoined([]); }
            else Again.later('joined', error, () => refresh(true));  // or what came while the connection was away is never read
        }
    }

    /** The host's own timeline: the point from which people who join can read. */
    function shareLines() {
        if (historyLoading) return void setTimeout(shareLines, 300);
        const lines = new Map([...messageParts('.shared-from')].map(e => [e.dataset.channel, e]));
        for (const [name, line] of lines) if (!hosted.has(name)) line.remove();
        for (const [name, info] of hosted) {
            if (!Number.isFinite(info.shared_from)) continue;
            const messages = rows(name).filter(e => e.dataset.id), older = undrawnMessages.get(name)?.at(-1);
            if (older && !messages.length) continue;  // nothing of this channel is drawn yet: it comes when it is opened
            const at = messages.find(e => Number(e.dataset.id) >= info.shared_from);
            // Without an earlier message on the page the start may lie further back: no line then.
            if (!at && newerThere(name)) { lines.get(name)?.remove(); continue; }  // it is among the newer ones that were let go
            if (at && at === messages[0] && !lines.has(name) && !(older?.id < info.shared_from)) continue;
            const line = lines.get(name) || el('div', 'shared-from');
            if (!line.firstChild) line.append(html(ICON), el('span', '', 'Shared from here'));
            line.dataset.channel = name;
            line.style.display = name === activeChannel ? '' : 'none';
            if (at) at.before(line);
            else if (messages.length) messages[messages.length - 1].after(line);
            else if (!line.isConnected) $('messages').append(line);
        }
    }

    // --- Channel list, the line above the chat, and the composer ---

    function tooltip(name) {
        const c = joined.get(name), h = hosted.get(name);
        if (c) return `#${c.channel} · ${c.deleted ? `Deleted by ${c.owner}` : c.status === 'removed' ? `Access ended by ${c.owner}` : 'Hosted by ' + c.owner}`;
        if (!h) return '#' + name;
        const others = h.members.length - 1;
        return `#${name} · Shared by you with ${others === 1 ? '1 person' : others + ' people'}`;
    }

    /** Adds the shared icon to a tab or sidebar row. */
    function mark(row, name) {
        row.title = tooltip(name);
        // Two channels can have the same name, such as everyone's #general: then the host's name tells them apart.
        const c = joined.get(name);
        // First what is most important: the row is narrow and cuts the end off.
        // Beside the name, not in it: a long name is cut, and this must stay readable.
        if (ended(name)) row.firstElementChild.after(el('span', 'tab-host', '· ' + ended(name)));
        if (c && [...channelList, ...[...joined.values()].filter(x => x !== c).map(x => x.channel)].includes(c.channel)) {
            row.firstElementChild.append(el('span', 'tab-host', ' · ' + c.owner));
        }
        if (joined.has(name) || hosted.has(name)) row.firstElementChild.after(html(ICON));
        if (drafts.has(name) && name !== activeChannel) {
            const pen = el('span', 'tab-draft', '✎');
            pen.title = 'Not sent yet';
            pen.setAttribute('aria-label', 'Not sent yet');
            row.append(pen);
        }
    }

    const uploadPath = channel => is(channel) || hosted.has(channel) ? base(channel) + '/upload' : '/api/upload';
    /** False when a waiting file was uploaded for another channel: people here could not open it. */
    function filesFit(files) {
        const start = uploadPath(activeChannel) === '/api/upload' ? '/uploads/' : base(activeChannel) + '/files/';
        if (files.every(f => f.url.startsWith(start))) return true;
        $('attachment-status').textContent = 'These files were added for another channel. Remove them and attach them here.';
        return false;
    }

    /** Every own channel but #general can be shared, also before its first invitation. */
    const canInvite = (name = activeChannel) => is(name) ? coOwner(name) : !!canHost && name !== 'general';

    function render() {
        const input = $('input'), head = $('channel-head');
        const c = joined.get(activeChannel), inJoined = is(activeChannel), removed = c?.status === 'removed';
        const own = hosted.has(activeChannel);
        if (known) { window.ChannelWork?.follow(); window.WorkspaceUse?.follow(); window.CoOwner?.follow(); }
        $('channel-head-name').textContent = '# ' + label(activeChannel);
        head.title = tooltip(activeChannel);
        $('channel-head-icon').hidden = !c && !own;
        $('channel-head-by').textContent = c ? 'Hosted by ' + c.owner : '';
        const { people, agents } = members(), all = [...people, ...agents];
        const faces = all.slice(0, 4).map(face).join('');
        if (render.faces !== faces) $('members-faces').innerHTML = render.faces = faces;
        $('members-count').textContent = all.length;
        $('members-btn').setAttribute('aria-label', `Members: ${all.length}`);
        $('members-btn').hidden = inJoined && (!c || removed);
        $('invite-btn').hidden = !canInvite();
        showStatusPills();

        document.body.classList.toggle('in-joined-channel', inJoined);
        document.body.classList.toggle('membership-unsure', !!c?.unsure && !removed);
        document.body.classList.toggle('can-ask-agents', inJoined && !removed && !!(c?.agent_access?.length || agentsIn().length));
        const s = shared(activeChannel), access = JSON.stringify([activeChannel, s?.agent_access, s?.agents, s?.members?.map(m => [m.member_id, m.name, m.status, m.agents]), privateLists.get(activeChannel)]);
        if (render.access !== access) {
            render.access = access;
            window.Recipients?.agentsChanged();
            window.Expect?.membersChanged();
            if (!$('mention-menu').classList.contains('hidden')) updateMentionMenu();  // open while someone left or was taken out
        }
        requests();
        const note = $('shared-note'), away = c?.status === 'offline', stranger = away && c.problem === 'identity';
        // A short break heals by itself; only a longer one may need a new code.
        if (!away) awaySince.delete(activeChannel);
        else if (!awaySince.has(activeChannel)) { awaySince.set(activeChannel, Date.now()); setTimeout(render, AWAY_LONG); }
        const long = away && Date.now() - awaySince.get(activeChannel) >= AWAY_LONG;
        $('shared-reconnect').hidden = !(stranger || long);
        const closed = !c && hosted.has(activeChannel) && hostProblem;
        note.hidden = !c && !closed;
        $('shared-forget').hidden = !(removed || long);
        $('shared-forget').textContent = removed ? 'Remove from my list' : 'Leave channel';
        $('shared-renew').hidden = closed?.kind !== 'identity';
        const text = closed?.kind === 'identity' ? `Nobody can connect to your team channels: the security file ${closed.file} is damaged. If you have a copy, put it back and they connect again by themselves.`
            : closed ? `Nobody can connect to your team channels: another program uses port ${closed.port} of this computer. Close that program and they connect again by themselves.`
            : !c ? '' : c.deleted ? `${c.owner} deleted this channel, with all its messages. A new channel with the same name is a different one: ask ${c.owner} for an invite code.`
            : removed ? `Access ended by ${c.owner}. You can’t read or write in this channel any more. To come back, ask ${c.owner} for a new invite code.`
            : stranger ? `Another computer answered instead of ${possessive(c.owner)}. Nothing was sent to it. If ${c.owner} has a new computer or installed WingsDesk again, ask for a new invite code. Then click + beside Channels and join a team channel with it.`
            : c.unsure && long ? `${possessive(c.owner)} computer said that you are no member of this channel, and now it can’t be reached to ask again. So the messages stay hidden. Ask ${c.owner} whether you are still in it. If not, leave the channel here.`
            : c.unsure && c.problem === 'unreachable' ? `${possessive(c.owner)} computer can’t be reached right now. Reconnecting… The messages are hidden until it has confirmed that you are still a member.`
            : c.unsure ? `Checking whether you are still a member of this channel… The messages are hidden until ${possessive(c.owner)} computer has confirmed it.`
            : long ? `${possessive(c.owner)} computer can’t be reached. Both computers must be on the same network, with WingsDesk open. Still trying… If it doesn’t come back, ask ${c.owner} whether you are still in this channel, and for a new invite code.`
            : away ? `${possessive(c.owner)} computer can’t be reached right now. Reconnecting… You can send again when it is back.`
                : coOwner(activeChannel) ? `You have Full system access to ${possessive(c.owner)} computer: here you can do what ${c.owner} can. What you start ends with your access.`
                : 'Commands, sessions and scheduled messages work only in your own channels.';
        const online = c && !removed && !away && !c.unsure ? offers().filter(a => a.online && a.state !== 'allowed') : [];
        const available = online.filter(a => a.state !== 'waiting');
        const hint = available.length ? ' To use ' + (available.length === 1 ? available[0].tag : "other members’ agents") + ', ask in '
            : online.length === 1 ? ` Waiting for ${online[0].owner} to allow ${online[0].tag}.`
            : online.length ? ' Waiting for members to approve your requests.' : '';
        const message = $('shared-note-text');
        if (message.textContent !== text + hint + (available.length ? 'Members.' : '')) {
            message.textContent = text + hint;
            if (available.length) message.append(button('Members', openMembers, 'shared-link'), '.');
        }
        note.classList.toggle('problem', !!(removed || away || closed));

        sharedCommandHint(input.value);
        render.placeholder ??= input.dataset.placeholder || input.placeholder;
        input.dataset.placeholder = inJoined ? `Message #${label(activeChannel)}` : render.placeholder;
        if (!input.classList.contains('slash-hint-active')) input.placeholder = input.dataset.placeholder;
        input.disabled = $('attach-btn').disabled = removed;
        $('sender-label').textContent = c ? c.me.name : username;
        const empty = $('empty-chat'), v = views.get(activeChannel);
        if (!inJoined) window.FirstSteps?.draw();
        else empty.textContent = removed ? '' : v?.loading || !v ? 'Loading messages…' : v.error || 'No messages since sharing started.';
    }

    /** Members who ask to use one of this computer's agents. Shown in every channel until answered. */
    function requests() {
        const bar = $('agent-requests'), open = [...[...hosted, ...joined].flatMap(([channel, h]) => (h.requests || []).map(r => ({ ...r, channel }))),
            ...[...joined].flatMap(([channel, h]) => (window.CoOwner?.now(channel)?.requests || []).filter(r => r.member_id !== h.me.member_id)
                .map(r => ({ ...r, channel, host: h.owner, agent: `${h.owner}/${r.agent_name || r.agent}` })))];
        const key = JSON.stringify(open);
        if (requests.key === key || Press.wait(bar, requests)) return;
        const fresh = open.some(r => !requests.ids?.has(r.id));
        requests.key = key;
        requests.ids = new Set(open.map(r => r.id));
        bar.hidden = !open.length;
        bar.replaceChildren(...open.map(r => {
            const line = el('div', 'agent-request'), words = el('div', 'agent-request-words'), error = problem();
            words.append(el('strong', '', `${r.member} wants to use ${r.agent} in #${label(r.channel)}`),
                el('span', '', `${r.agent} will work in ${r.host ? possessive(r.host) : 'your'} project when ${r.member} asks. It can read and post in ${r.host ? 'their' : 'your'} other channels too, so accept only people you trust.`), error);
            const answer = allow => async e => {
                const all = [...line.querySelectorAll('button')];
                all.forEach(b => { b.disabled = true; });
                error.textContent = '';
                try {
                    await Busy.wait('Sending answer…', r.host ? CoOwner.run(r.channel, 'agents/decide', { id: r.id, allow }) : ask('POST', `${base(r.channel)}/agents/decide`, { id: r.id, allow }));
                    await readAgain(r.channel);
                    $('input').focus();
                } catch (problem) {
                    error.textContent = problem.message;
                    all.forEach(b => { b.disabled = false; });
                    e.target.focus();
                }
            };
            line.append(words, button('Accept', answer(true), 'accept'), button('Deny', answer(false)));
            return line;
        }));
        if (fresh && soundEnabled && !document.hasFocus()) playNotificationSound('');
    }

    /** True, with the reason shown, when the open channel is one someone else hosts. */
    function blocked(what) {
        if (!is(activeChannel)) return false;
        showToast(`${what} work only in your own channels. #${label(activeChannel)} is hosted by ${joined.get(activeChannel)?.owner || 'someone else'}.`);
        return true;
    }

    // --- "asha is typing…": the others in a shared channel see that this person types, never what ---

    let typingIn = null, typingSaid = 0;
    function sayTyping() {
        const text = $('input').value.trim(), here = shared(activeChannel)?.live && text && !text.startsWith('/') ? activeChannel : null;
        const tell = (channel, active) => { if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'typing', channel, active })); };
        if (typingIn && typingIn !== here) tell(typingIn, false);
        if (here && (typingIn !== here || Date.now() - typingSaid > 3000)) { tell(here, true); typingSaid = Date.now(); }
        typingIn = here;
    }
    /** Runs whenever the text box was redrawn: typing ends with an empty box or in another channel. */
    function endTyping() {
        if (!typingIn || (typingIn === activeChannel && $('input').value.trim())) return;
        if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'typing', channel: typingIn, active: false }));
        typingIn = null;
    }

    // --- Drafts: the text box belongs to the open channel, so nothing written for one goes to another ---

    const inBox = () => ({ text: $('input').value, files: pendingAttachments, reply: replyingTo, place: textPlace($('input')) });
    function toBox({ text, files, reply, place }) {
        const input = $('input');
        pendingAttachments = files;
        renderAttachments();
        if (reply) { replyingTo = reply; renderReplyPreview(); } else if (replyingTo) cancelReply();
        if (input.value !== text) {
            input.value = text;
            putTextPlace(input, place, false);  // before the box is told: the @ menu looks at the cursor
            input.dispatchEvent(new Event('input', { bubbles: true }));
        }
        putTextPlace(input, place);  // after it has its height
    }
    function swapDraft(name) {
        const from = draftOf, next = drafts.get(name);
        if (from === name) return;
        draftOf = name;
        const now = inBox(), some = now.text.trim() || now.files.length || now.reply;
        drafts.delete(name);
        if (some) drafts.set(from, now);
        toBox(next || { text: '', files: [], reply: null });
        if (some || next) redrawChannelRows(from, name);
    }
    /** Unsent text survives a reload of this window. Kept for this window only, until it closes.
     *  A reply quotes somebody's words, and those of a joined channel are stored at its host only: it is left out. */
    const DRAFTS = 'wingsdesk-drafts';
    function keepDrafts() {
        const now = inBox(), all = new Map(drafts);
        if (now.text.trim() || now.files.length || now.reply) all.set(draftOf, now);
        try {
            if (all.size) sessionStorage.setItem(DRAFTS, JSON.stringify([...all].map(([name, draft]) => [name, is(name) ? { ...draft, reply: null } : draft])));
            else sessionStorage.removeItem(DRAFTS);
        } catch (_) { /* no storage: as before */ }
    }
    function restoreDrafts() {
        try {
            for (const [name, draft] of JSON.parse(sessionStorage.getItem(DRAFTS)) || []) drafts.set(name, draft);
            sessionStorage.removeItem(DRAFTS);
        } catch (_) { return; }
        const mine = drafts.get(activeChannel);
        drafts.delete(activeChannel);
        if (mine) toBox(mine);
    }
    /** A message that was not sent returns to the box of its channel, before what was written there since.
     *  Several return in the order they were sent: the next one goes behind those that came back before. */
    const cameBack = new Map();  // channel -> the text and the number of files that came back
    function putBack(name, text, files = [], reply = null) {
        const now = name === activeChannel ? inBox() : drafts.get(name) || { text: '', files: [], reply: null };
        const last = cameBack.get(name), still = last && now.text.startsWith(last.text) && now.files.length >= last.files;
        const first = still ? last : { text: '', files: 0 }, join = (...parts) => parts.filter(t => t.trim()).join('\n\n');
        const back = { text: join(first.text, text), files: first.files + files.length };
        const draft = { text: join(back.text, now.text.slice(first.text.length).replace(/^\n\n/, '')),
                        files: [...now.files.slice(0, first.files), ...files, ...now.files.slice(first.files)], reply: now.reply || reply };
        cameBack.set(name, back);
        if (name === activeChannel) toBox(draft);
        else { drafts.set(name, draft); renderChannelTabs(); }
    }
    /** Its words were scheduled after the person had gone to another channel: they are no draft any more. */
    function sentElsewhere(name, text) {
        if (drafts.get(name)?.text.trim() === text) { drafts.delete(name); renderChannelTabs(); }
    }
    /** The open channel was renamed: its draft stays. */
    function renamed(from, to) {
        if (draftOf === from) draftOf = to;
        if (drafts.has(from)) { drafts.set(to, drafts.get(from)); drafts.delete(from); }
    }

    // --- Sending ---

    async function send(text) {
        const key = activeChannel, channel = joined.get(key), input = $('input');
        if (!channel || channel.status === 'removed' || !filesFit(pendingAttachments)) return;
        if (coOwner(key) && /^\/(clear|continue)$/i.test(text)) {
            input.value = '';
            input.dispatchEvent(new Event('input', { bubbles: true }));
            if (/clear/i.test(text)) return void window.clearChat();
            try { await own(key, 'continue'); } catch (error) { showToast(error.message, 'error'); }
            return;
        }
        if (sharedCommand(text)) {
            sharedCommandHint(text);
            blocked('Commands');
            return;
        }
        // Use the same recipient rules as the host, including two-person channels.
        const who = channel.agent_access || channel.agents ? Recipients.current(text) : null;
        if (who) text = Recipients.address(text, who);
        const body = { text }, files = pendingAttachments, reply = replyingTo;
        if (files.length) body.file_ids = files.map(f => f.file_id);
        if (reply) body.reply_to = number(reply.id);
        const refs = Tags.refs(text);
        if (refs.length) body.refs = refs;
        Tags.clear();
        const item = { key, channel, body, files, reply, who, draft: input.value };
        // The box is free for the next message at once. A message that can't be sent comes back to it.
        if (files.length) clearAttachments();
        if (reply) cancelReply();
        input.value = '';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        if (sending) waiting.push(item);
        else deliver(item);
    }

    /** Under an own message: which tagged agents never got it, why, and the way to change that. */
    function notAsked(key, message, who) {
        const bubble = messageRow(is(key) ? `${key}-${message.id}` : message.id)?.querySelector('.chat-bubble');
        const missed = offers(key).filter(a => who?.missing.includes(a.tag));
        if (!bubble || !missed.length) return;
        for (const a of missed) {
            const line = el('div', 'not-asked'), text = el('span', 'ask-text');
            line.setAttribute('role', 'status');
            const say = words => { text.textContent = `${a.tag} was not asked. ${words}`; };
            line.append(text);
            if (a.state === 'allowed') say('It is offline now.');
            else if (a.state === 'waiting') say(`${a.owner} has not answered yet whether you may use it.`);
            else {
                say(a.state === 'declined' ? `${a.owner} said no.` : `You need ${possessive(a.owner)} permission first.`);
                const go = button(a.state === 'declined' ? 'Ask again' : 'Ask to use', async () => {
                    go.disabled = true;
                    try {
                        await Busy.wait('Requesting access…', ask('POST', `${base(key)}/agents/${a.id}/request`, {}));
                        if (!is(key)) refreshHosted();
                        go.remove();
                        say(`${a.owner} gets your request. After a yes, send your message again.`);
                    } catch (error) { go.disabled = false; say(error.message); }
                }, 'ask-btn');
                line.append(go);
            }
            bubble.append(line);
        }
        if (autoScroll) scrollToBottom(true);
    }

    /** One message outside the message box, such as a shared review. Returns its number. */
    async function post(key, text, files = []) {
        const { message } = await Once.run('review ' + key, { text, ...(files.length && { file_ids: files }) }, sent => ask('POST', `/api/shared/${key}/messages`, sent));
        add(key, message);
        return `${key}-${message.id}`;
    }

    /** A message this page writes for the person, with its tags, in any channel. */
    async function say(key, text, refs) {
        if (joined.has(key)) {
            const { message } = await ask('POST', `/api/shared/${key}/messages`, { text, client_id: crypto.randomUUID(), refs });
            return add(key, message);
        }
        if (ws?.readyState !== WebSocket.OPEN) throw new Error('Not connected.');
        ws.send(JSON.stringify({ type: 'message', uid: crypto.randomUUID(), text, sender: username, channel: key, attachments: [], refs }));
    }

    async function deliver(item) {
        const { key, channel, body, who } = item, input = $('input'), status = $('attachment-status');
        // The same message sent again after a failure keeps its number, so the host shows it once.
        const same = JSON.stringify([key, body]);
        if (unsent.get(key)?.same !== same) unsent.set(key, { same, id: crypto.randomUUID() });
        sending = true;
        status.textContent = '';
        const done = beginActivity('Sending…');
        try {
            const { message } = await ask('POST', `/api/shared/${key}/messages`, { ...body, client_id: unsent.get(key).id });
            unsent.delete(key);
            if (who && key === activeChannel) Recipients.sent(who);
            if (joined.has(key)) {
                if (key === activeChannel) autoScroll = true;
                add(key, message);
                notAsked(key, message, who);
            }
        } catch (error) {
            // Everything meant for this channel comes back, in order, to this channel's own draft only.
            const back = [item, ...waiting.filter(i => i.key === key)];
            waiting.splice(0, waiting.length, ...waiting.filter(i => i.key !== key));
            const now = key === activeChannel ? inBox() : drafts.get(key) || { text: '', files: [], reply: null };
            const draft = { text: [...back.map(i => i.draft), now.text].filter(t => t.trim()).join('\n\n'),
                files: [...back.flatMap(i => i.files), ...now.files], reply: now.reply || item.reply };
            if (key === activeChannel) { toBox(draft); back.forEach(i => Tags.restore(i.body.refs)); }
            else if (joined.has(key)) { drafts.set(key, draft); renderChannelTabs(); }
            const reason = error.status === 502 ? `${possessive(channel.owner)} computer can’t be reached. Try again in a moment.` : error.message;
            if (key === activeChannel) status.textContent = 'Not sent. ' + reason;
            else showToast(`Not sent to #${channel.channel}. ${reason} Your message waits in that channel.`, 'error');
        } finally {
            done();
            sending = false;
            if (key === activeChannel && !document.querySelector('dialog[open]')) input.focus();
            if (waiting.length) deliver(waiting.shift());
        }
    }

    // --- The "+" menu ---

    function addMenu(event) {
        if (canJoin === false && canHost === false) return showChannelCreateDialog();
        const from = event.currentTarget;
        const menu = el('div', 'help-menu');
        menu.id = 'channel-add-menu';
        menu.setAttribute('role', 'menu');
        const close = back => {
            menu.remove();
            menuNews = null;
            from.setAttribute('aria-expanded', 'false');
            document.removeEventListener('pointerdown', outside, true);
            if (back) from.focus();
        };
        const outside = e => { if (!menu.contains(e.target)) close(false); };
        const fill = () => {
            const at = [...menu.children].indexOf(document.activeElement);
            const choices = [['New channel', 'Only you and your AI agents', showChannelCreateDialog, true],
                ['Join a team channel', 'Use the invite code you received', join, canJoin],
                ['New team channel', 'Invite other people. Everyone can bring their own AI agents', newShared, canHost]];
            menu.replaceChildren(...choices.filter(c => c[3] !== false).map(([text, hint, run, can]) => {
                const item = button('', () => { if (item.ariaDisabled !== 'true') { close(false); run(); } }, 'help-item add-item');
                item.append(el('span', '', text), el('small', '', can ? hint : 'Checking…'));
                item.setAttribute('role', 'menuitem');
                if (!can) item.ariaDisabled = 'true';
                return item;
            }));
            if (at >= 0) menu.children[Math.min(at, menu.children.length - 1)].focus();
        };
        fill();
        menuNews = fill;
        menu.onkeydown = e => {
            const items = [...menu.children], step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
            if (step) { e.preventDefault(); items[(items.indexOf(document.activeElement) + step + items.length) % items.length].focus(); }
            if (e.key === 'Escape') { e.stopPropagation(); close(true); }
            if (e.key === 'Tab') close(true);
        };
        document.body.append(menu);
        const at = from.getBoundingClientRect();
        menu.style.top = at.bottom + 4 + 'px';
        menu.style.left = Math.max(8, Math.min(at.left, innerWidth - menu.offsetWidth - 8)) + 'px';
        from.setAttribute('aria-expanded', 'true');
        menu.firstChild.focus();
        document.addEventListener('pointerdown', outside, true);
    }

    // --- Dialogs ---

    function dialog(id, title) {
        $(id)?.remove();
        const d = el('dialog', 'help-dialog shared-dialog');
        d.id = id;
        d.setAttribute('aria-labelledby', id + '-title');
        const top = el('div', 'help-top'), h = el('h2', '', title), x = button('×', () => d.close(), 'help-close');
        h.id = id + '-title';
        x.setAttribute('aria-label', 'Close');
        top.append(h, x);
        const body = el('div', 'help-body');
        d.append(top, body);
        window.closeOnClickBeside(d, () => d.close(), e => {  // only beside the window: a click on its own empty edge keeps it, and what was typed
            const r = d.getBoundingClientRect();
            return e.target === d && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom);
        });
        d.addEventListener('close', () => d.remove());
        document.body.append(d);
        d.showModal();
        return { d, body };
    }
    function field(text, input) {
        const l = el('label', 'shared-field', text);
        input.autocomplete = 'off';
        input.spellcheck = false;
        l.append(input);
        return l;
    }
    function nameField(value) {
        const input = el('input');
        input.maxLength = 32;
        input.value = USERNAME.test(value) && value.toLowerCase() !== 'user' ? value : '';
        return input;
    }
    function problem() {
        const p = el('p', 'shared-error');
        p.setAttribute('role', 'alert');
        return p;
    }
    /** Under a field: what it is for, or in the same place what is wrong with it. */
    function nameNote(error, text = '') {
        const box = el('div', 'name-note');
        box.append(error, el('p', 'help-muted', text));
        return box;
    }
    function actions(...buttons) {
        const box = el('div', 'help-actions');
        box.append(...buttons);
        return box;
    }
    async function during(b, work, error) {
        return Busy.run(b, 'Working…', async () => {
            error.textContent = '';
            try { await work(); } catch (e) { error.textContent = e.message; }
        });
    }
    const onEnter = (input, run) => { input.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); run(); } }; };

    async function saveProfileName(me) {
        const mine = me.value.trim();
        if (mine.toLowerCase() === 'user') { me.focus(); throw new Error('“user” is the default name everyone starts with. Choose your own, for example your first name.'); }
        if (!USERNAME.test(mine)) { me.focus(); throw new Error(mine ? USERNAME_RULE : 'Choose a username first.'); }
        if (ws?.readyState !== WebSocket.OPEN) throw new Error('Reconnecting. Try again in a moment.');
        ws.send(JSON.stringify({ type: 'update_settings', data: { username: mine } }));
        await until(() => username === mine, 'Your username could not be saved. Try again.');
    }

    function join() {
        const { d, body } = dialog('join-dialog', 'Join a team channel');
        let saved = '';
        try { saved = localStorage.getItem(NAME_KEY) || ''; } catch (_) { /* storage blocked */ }
        const invite = el('input'), name = nameField(saved || username);
        const card = el('div', 'shared-card'), inviteError = problem(), nameError = problem(), later = el('div', 'join-later'), what = el('ul', 'help-muted join-what');
        invite.placeholder = 'Paste the code here';
        later.hidden = true;
        let shown = '', turn = 0, checking = 0, timer, nameTimer;

        async function preview() {
            clearTimeout(timer);
            const text = codeIn(invite);
            if (text === shown) return;
            shown = text;
            const mine = ++turn;
            later.hidden = true;
            inviteError.textContent = nameError.textContent = '';
            if (!text) return;
            inviteError.className = 'help-muted';
            inviteError.textContent = 'Checking the code…';
            try {
                const [found] = await Promise.all([ask('POST', '/api/shared/preview', { invite: text }), agents]);  // both are drawn at once
                if (mine !== turn || !d.isConnected) return;
                inviteError.textContent = '';
                card.replaceChildren(el('strong', '', '# ' + found.channel), el('span', '', 'Hosted by ' + found.owner));
                what.replaceChildren(...[
                    `This code lets you in at once. The channel runs on ${found.owner}’s computer and works while WingsDesk is open there.`,
                    `You will see its messages since it was shared, its jobs and rules, and the names of its workspaces. To open files in one, choose Ask for access beside it; ${found.owner} decides.`,
                    'The others see your username, what you write here and the agents you add. They don’t see your own channels, files or workspaces.',
                ].map(line => el('li', '', line)));
                go.textContent = 'Join #' + found.channel;
                later.hidden = false;
                name.focus();
                name.select();
                checkName();
            } catch (e) {
                if (mine === turn) { inviteError.className = 'shared-error'; inviteError.textContent = e.message; shown = ''; }
            }
        }
        function suggest(text, suggestion) {
            nameError.textContent = text;
            if (!USERNAME.test(suggestion || '')) return;
            nameError.append(' ', button(`Use ${suggestion}`, () => { name.value = suggestion; nameError.textContent = ''; name.focus(); checkName(); }, 'shared-link'));
        }
        async function checkName() {
            clearTimeout(nameTimer);
            const text = name.value.trim(), mine = ++checking;
            if (!text) return;
            if (!USERNAME.test(text)) return void (nameError.textContent = USERNAME_RULE);
            try {
                const { available, reason, suggestion } = await ask('POST', '/api/shared/name', { invite: shown, name: text });
                if (mine !== checking || available !== false) return;
                if (reason === 'invalid') suggest(USERNAME_RULE, suggestion);
                else suggest(reason === 'reserved' ? `${text} can’t be used as a username.` : `${text} is already used in this channel.`, suggestion);
            } catch (_) { /* Join checks it again */ }
        }
        const go = button('Join', () => during(go, async () => {
            const mine = name.value.trim();
            if (!shown || codeIn(invite) !== shown) return void preview();
            if (!USERNAME.test(mine)) { name.focus(); throw new Error(USERNAME_RULE); }
            clearTimeout(nameTimer);  // a check after joining would ask with an invite that is used up
            checking++;
            let channel;
            try {
                const agents = pick ? { agents: pick.chosen() } : {};
                let saved;
                ({ channel, saved } = await ask('POST', '/api/shared/join', { invite: shown, name: mine, ...agents }));
                if (saved === false) showToast(NOT_SAVED, 'error');
            } catch (e) {
                if (e.data?.reason === 'identity') {
                    later.hidden = true;
                    shown = '';
                    inviteError.className = 'shared-error';
                    inviteError.textContent = e.message;
                    return void invite.focus();
                }
                if (e.data?.reason !== 'member' && [409, 422].includes(e.status)) name.select();
                throw e;
            }
            try { localStorage.setItem(NAME_KEY, mine); } catch (_) { /* asked again next time */ }
            view(channel.key).welcome = true;
            // Usually the server's own list came first and already says that the channel is connected.
            if (!joined.has(channel.key)) setJoined([...joined.values(), channel]);
            d.close();
            switchChannel(channel.key);
            $('input').focus();
        }, nameError), 'primary');
        invite.oninput = () => {
            if (codeIn(invite) === shown) return;
            // Another code may be another host: what was found, and the agents ticked for it, must not carry over.
            turn++; checking++;
            clearTimeout(nameTimer);
            shown = '';
            later.hidden = true;
            inviteError.textContent = nameError.textContent = '';
            pick?.box.querySelectorAll('input').forEach(i => { i.checked = false; });
            clearTimeout(timer);
            timer = setTimeout(preview, 250);
        };
        onEnter(invite, preview);
        name.oninput = () => { checking++; nameError.textContent = ''; clearTimeout(nameTimer); nameTimer = setTimeout(checkName, 300); };
        onEnter(name, () => go.click());
        const last = actions(go);
        let pick = null;  // an older server does not know members' own agents
        const agents = ask('GET', '/api/shared/agents').then(({ agents }) => {
            pick = chooseAgents(agents.map(a => a.name), name);
            pick.box.append(el('p', 'help-muted trust-host', TRUST));
            last.before(pick.box);
        }, () => {});
        later.append(card, what, field('Username', name), nameNote(nameError, 'This is how people tag you in this channel, with an @ in front.'), last);
        body.append(field('Invite code', invite), nameNote(inviteError), later);
        nearby?.offerVisibility(d, body, saveProfileName);
        invite.focus();
    }

    let showMembers;
    /** A page in the middle, as the list of all channels is. */
    function openMembers() {
        const name = activeChannel, c = joined.get(name);
        const d = $('members-dialog'), body = d.querySelector('.tool-body');
        if (!showMembers) {
            showMembers = window.toolPage(d);
            d.addEventListener('close', () => { if (!d.open) d.redraw = null; });
        }
        $('members-dialog-title').textContent = `Members of #${label(name)}`;
        body.replaceChildren();
        const find = el('input', 'members-find'), list = el('div', 'members-list'), error = problem(), foot = actions();
        find.type = 'search';
        find.placeholder = 'Find a member';
        find.setAttribute('aria-label', 'Find a member');
        find.oninput = draw;
        let opened = null;  // the agent whose people are shown

        const post = (path, data, then = '') => async () => {
            await ask('POST', base(name) + path, data);
            await readAgain(name);
            if (then) list.querySelector(then)?.focus();
        };
        /** A button which first asks, as Delete channel does: a double click must not answer the question. */
        function asking(text, spoken, question, about, act, cls = '') {
            const first = button(text, () => askOnce(question, [about], text.split(' ')[0], () => during(first, act, error)), cls);
            first.setAttribute('aria-label', spoken);
            return first;
        }
        function line(m, detail) {
            const row = el('div', 'member-row'), words = el('div', 'member-words');
            words.append(el('span', 'member-name', m.label || m.name));
            if (detail) words.append(el('span', 'member-detail', detail));
            if (m.access && m.access.online) {  // offline: the badge at the end of the row says it
                const now = el('span', 'member-detail member-state', Activity.memberText(m.label, name));
                now.dataset.memberAgent = m.label;
                words.append(now);
            }
            const pause = m.agent && !m.external && window.UsagePause?.text(String(m.name));
            if (pause) {  // Slack: a small clock beside a person in "Do not disturb"
                const note = el('span', 'member-paused');
                note.innerHTML = UsagePause.clock;
                note.append(pause);
                words.append(note);
            }
            row.append(html(face(m)), words);
            return row;
        }

        // --- This computer's agents in a shared channel: who can use them, and whether they are in it at all ---

        /** What a co-owner sees of the host's side of this joined channel. Null for everybody else. */
        const host = () => c && window.CoOwner?.now(name) || null;
        const byOwner = (action, data) => () => CoOwner.run(name, action, data);
        /** The host's agents, for a co-owner: in this channel or not. */
        function hostAgent(a) {
            const tag = `${c.owner}/${a.name}`, here = a.added && offers(name).find(o => o.owner_id === 'owner' && o.name === a.name);
            const row = line({ name: a.name, label: tag, agent: true, external: true, access: here }, a.added ? a.running ? '' : 'Not running' : 'Not in this channel');
            if (here) row.append(...accessButtons(name, { label: tag, access: here }, error));
            if (a.added) row.append(asking('Remove', `Remove ${tag} from this channel`, `Remove ${tag} from #${label(name)}?`, 'Nobody can ask it anything here.', byOwner('agents/drop', { agent: a.name })));
            else {
                const add = button('Add', () => during(add, byOwner('agents/add', { agent: a.name }), error), 'add-agent');
                add.setAttribute('aria-label', `Add ${tag} to this channel`);
                row.append(add);
            }
            const users = host().access.filter(u => u.agent_name === a.name && u.member_id !== c.me.member_id && !host().holders.includes(u.member_id)).map(u => {
                const user = c.members.find(m => m.member_id === u.member_id), each = user && line({ id: u.member_id, name: user.name, external: true, picture: pictureOf(name, u.member_id) }, 'Can use it');
                if (!each) return [];
                const stop = button('Stop', () => during(stop, byOwner('agents/remove', { member_id: u.member_id, agent_id: u.agent_id }), error));
                stop.setAttribute('aria-label', `Stop ${user.name} using ${tag}`);
                each.append(stop);
                return each;
            }).flat();
            if (!users.length) return [row];
            const box = el('div', 'agent-users');
            box.append(...users);
            return [row, box];
        }

        const access = () => shared(name)?.access || [];
        function myAgent(a) {
            const users = access().filter(x => x.agent_name === a.name), who = agentName(a.name, name);
            const gone = a.running === false, dropped = 'These people can’t use it any more, and nobody';
            if (gone && !users.length) {  // such as a second session of an earlier day: nothing to manage, only to remove
                const row = line({ name: a.name, label: who, agent: true });
                row.classList.add('member-gone');
                row.append(asking('Remove', `Remove ${who} from this channel`, `Remove ${who} from #${label(name)}?`, '',
                    post('/agents/drop', { agent: a.name }, '.add-agent')));
                return [row];
            }
            const row = line({ name: a.name, label: who, agent: true }, !users.length ? 'Only you can use it' : users.length === 1 ? '1 person can use it' : `${users.length} people can use it`);
            row.classList.toggle('member-gone', gone);
            const open = opened === a.name;
            const manage = button(open ? 'Close' : 'Manage', () => { opened = open ? null : a.name; draw(); list.querySelector(`[data-manage="${CSS.escape(a.name)}"]`)?.focus(); });
            manage.dataset.manage = a.name;
            manage.setAttribute('aria-expanded', String(open));
            manage.setAttribute('aria-label', `${open ? 'Close' : 'Manage'} ${who}`);
            row.append(manage);
            const drop = asking(open ? 'Remove from channel' : 'Remove', `Remove ${who} from this channel`, `Remove ${who} from #${label(name)}?`,
                `${users.length ? dropped : 'Nobody'} can ask it anything here.`, post('/agents/drop', { agent: a.name }, '.add-agent'));
            if (!open) {
                row.append(drop);
                return [row];
            }
            const box = el('div', 'agent-users');
            for (const u of users) {
                const user = shared(name)?.members.find(m => m.member_id === u.member_id);
                if (!user) continue;
                const each = line({ id: user.member_id, name: user.name, external: true, picture: pictureOf(name, user.member_id) });
                const stop = button('Stop', () => during(stop, post('/agents/remove', { member_id: u.member_id, agent_id: u.agent_id }, `[data-manage="${CSS.escape(a.name)}"]`), error));
                stop.setAttribute('aria-label', `Stop ${user.name} using ${who}`);
                each.append(stop);
                box.append(each);
            }
            const last = el('div', 'member-row');
            last.append(drop);
            box.append(last);
            return [row, box];
        }
        function addAgent(a) {
            const who = agentName(a.name, name), row = line({ name: a.name, label: who, agent: true }, 'Not in this channel');
            const act = post('/agents/add', { agent: a.name }, `[data-manage="${CSS.escape(a.name)}"]`);
            if (c) row.append(asking('Add', `Add ${who} to this channel`, `Add ${who} to #${label(name)}?`, TRUST, act, 'add-agent'));
            else {
                const add = button('Add', () => during(add, act, error), 'add-agent');
                add.setAttribute('aria-label', `Add ${who} to this channel`);
                row.append(add);
            }
            return [row];
        }

        function person(m) {
            const uses = m.you ? [] : access().filter(a => a.member_id === m.id).map(a => a.agent_name || a.agent);
            const row = line(m, [m.you && 'You', m.host && 'Host', uses.length && `Can use ${uses.join(', ')}`].filter(Boolean).join(' · '));
            // Who can use this whole computer stands beside the name, with the way to end it.
            const [g] = name === activeChannel && !m.you && window.WorkspaceUse?.systemGrants(name, null, m.id) || [];
            if (g) {
                row.append(el('span', 'access-badge', 'Full system access'), button('End access', e => g.end(e)));
            }
            if (c ? !host() || m.you || m.host || host().holders.includes(m.id) : !m.external) return [row];
            row.append(asking('Remove', `Remove ${m.name}`, `Remove ${m.name} from #${label(name)}?`, `${m.name} can no longer read or write here. Open invites stop working too.`, c ? byOwner('revoke', { member_id: m.id }) : post('/revoke', { member_id: m.id })));
            return [row];
        }
        function agent(m) {
            const row = line(m);
            if (m.access) {
                row.append(...accessButtons(name, m, error));
                if (m.access.id && (!c || host() && m.access.owner_id !== 'owner' && m.access.owner_id !== c.me.member_id && !host().holders.includes(m.access.owner_id))) row.append(asking('Remove', 'Remove ' + m.label, 'Remove ' + m.label + ' from #' + label(name) + '?', '',
                    c ? byOwner('member-agents/drop', {agent_id: m.access.id}) : post('/member-agents/drop', {agent_id: m.access.id})));
            }
            return [row];
        }

        function removedAgent(a) {
            const tag = a.owner + '/' + a.name;
            const row = line({name: a.name, label: tag, agent: true, external: true}, c ? 'Removed by the host' : 'Removed by you');
            const add = button('Add', () => during(add, c ? byOwner('member-agents/add', {member_id: a.member_id, name: a.name})
                : post('/member-agents/add', {member_id: a.member_id, name: a.name}), error), 'add-agent');
            add.setAttribute('aria-label', 'Add ' + tag + ' to this channel');
            row.append(add);
            return [row];
        }

        function privateAgent(a) {
            const added = isIn(a.name, name);
            const row = line(a, !added ? 'Not in this channel' : a.running ? '' : 'Not running');
            row.dataset.channelAgent = a.name;
            async function change() {
                await setPrivateAgent(name, a.name, !added);
                draw();
                list.querySelector('[data-channel-agent="' + CSS.escape(a.name) + '"] button')?.focus();
            }
            if (added) row.append(asking('Remove', 'Remove @' + a.name + ' from this channel',
                'Remove @' + a.name + ' from #' + name + '?', 'It stays available in other channels.', change));
            else {
                const add = button('Add', () => during(add, change, error), 'add-agent');
                add.setAttribute('aria-label', 'Add @' + a.name + ' to this channel');
                row.append(add);
            }
            return [row];
        }

        const invite = button('Invite people', () => { d.close(); invitePeople(); }, 'primary');  // in a joined channel: only for a co-owner
        function draw() {
            if (Press.wait(list, draw)) return;
            invite.hidden = !host();
            if (joined.get(name)?.status === 'removed') {
                find.hidden = true;
                const c = joined.get(name);
                list.replaceChildren(el('p', 'help-muted', c.deleted ? `${c.owner} deleted this channel.` : `Access ended by ${c.owner}. Ask ${c.owner} for a new invite code.`));
                return;
            }
            const all = members(name), wanted = find.value.trim().toLowerCase(), mine = shared(name)?.agents;
            const theirs = host()?.agents || [];  // these rows say whether this person may use the agent, too
            const others = all.agents.filter(a => a.access && !(a.access.owner_id === 'owner' && theirs.some(t => t.name === a.name))).sort((a, b) => a.label.localeCompare(b.label));
            const byName = (a, b) => (b.you || 0) - (a.you || 0) || (b.host || 0) - (a.host || 0) || a.name.localeCompare(b.name);
            const users = new Set(access().map(a => a.member_id)), people = [...all.people].sort(byName);
            const live = new Set(registered());
            const local = !shared(name) ? [...new Set([...live, ...(privateLists.get(name) || [])])].map(key => ({
                name: key, label: agentConfig[key]?.label || key, agent: true, running: live.has(key)
            })) : null;
            const removed = (hosted.get(name)?.removed_agents || host()?.removed_agents || []).filter(a => !c || a.member_id !== c.me.member_id);
            find.hidden = all.people.length + (local?.length ?? (mine?.length || 0) + others.length + removed.length) <= 8;
            const groups = [];
            if (local) {
                groups.push(['Your agents', local, privateAgent], ['People', people, person]);
            } else if (mine) {
                groups.push(['Your agents', mine.filter(a => a.running !== false || a.removed_by_host).sort((a, b) => b.added - a.added), a => a.removed_by_host ? [line({...a, agent: true}, 'Removed by the host')] : a.added ? myAgent(a) : addAgent(a)]);
                const gone = mine.filter(a => a.running === false && !a.removed_by_host).sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
                if (gone.length) groups.push(['Not running', gone, myAgent]);
                if (users.size) groups.push([`Can use your agents (${users.size})`, people.filter(m => users.has(m.id)), person]);
                if (others.length) groups.push(['Other people’s agents', others, agent]);
                if (removed.length) groups.push(['Removed agents', removed, removedAgent]);
                if (theirs.length) groups.push([`Agents of ${c.owner}`, [...theirs].sort((a, b) => b.added - a.added), hostAgent]);
                groups.push([users.size ? 'Everyone else' : 'People', people.filter(m => !users.has(m.id)), person]);
            } else groups.push(['People', people, person], ['Agents', all.agents, agent]);
            const scroll = list.scrollTop;
            list.replaceChildren();
            for (const [title, group, show] of groups) {
                const hits = group.filter(m => `${m.label || ''} ${m.owner || ''} ${m.name} ${mine?.includes(m) ? agentName(m.name, name) : ''}`.toLowerCase().includes(wanted));
                if (hits.length) list.append(el('h3', '', title), ...hits.flatMap(show));
            }
            if (!list.firstChild) list.append(el('p', 'help-muted', 'Nobody by that name.'));
            list.scrollTop = scroll;
            Busy.redrawn(list);
        }
        draw();
        if (c) foot.append(button('Leave channel', () => leave(name)), invite);
        else if (canHost && name === 'general') {
            body.append(el('p', 'help-lead', '#general stays private to you and your agents. To work with other people, click + beside Channels and make a new team channel.'));
        } else if (canInvite(name)) foot.append(button('Invite people', () => { d.close(); invitePeople(); }, 'primary'));
        body.append(find, list, error, foot);
        d.redraw = draw;
        showMembers();
    }

    const TRUST = 'The host passes on all messages here, including who wrote them. Add an agent only if you trust the host.';

    /** Check boxes for this computer's agents. Nothing is ticked: no agent gets into a shared channel by accident. */
    function chooseAgents(names = registered(), person = null, selected = []) {
        const box = el('fieldset', 'choose-agents');
        box.append(el('legend', '', 'Which of your agents may work in this channel?'));
        for (const name of names) {
            const row = el('label', 'choice'), tick = el('input');
            tick.type = 'checkbox';
            tick.value = name;
            tick.checked = selected.includes(name);
            const called = el('span'), show = () => {
                const owner = person ? person.value.trim() : username.toLowerCase() === 'user' ? '' : username;
                called.textContent = (owner && owner + '/') + name;
            };
            show();
            person?.addEventListener('input', show);
            row.append(tick, html(face({ name, agent: true })), called);
            box.append(row);
        }
        box.append(el('p', 'help-muted', names.length ? 'People must still ask you before they can use one. You can change this later in Members.' : 'No agent is running now. You can add one later in Members.'));
        return { box, chosen: () => [...box.querySelectorAll('input:checked')].map(t => t.value) };
    }

    /** "Ask to use" beside another person's agent, then that person's answer. */
    function accessButtons(channel, m, error) {
        const a = m.access, badge = (text, cls) => { const b = el('span', 'access-badge ' + cls, text); b.setAttribute('role', 'status'); return b; };
        if (!a.online) return [badge('Offline', 'waiting')];
        if (a.state === 'allowed') return [badge('✓ Allowed to use', 'allowed')];
        if (a.state === 'waiting') return [badge('Waiting for approval', 'waiting')];
        const go = button(a.state === 'declined' ? 'Ask again' : 'Ask to use', () => during(go, async () => {
            await ask('POST', `${base(channel)}/agents/${a.id}/request`, {});
            if (!is(channel)) await refreshHosted();
        }, error));
        go.title = `Asks ${a.owner} to let you use ${m.label}`;
        go.setAttribute('aria-label', `${go.textContent}: ${m.label}`);
        return a.state === 'declined' ? [badge('Not allowed', 'declined'), go] : [go];
    }

    /** Leave a channel someone else hosts: from its Members, or from the All channels page. */
    function leave(name) {
        const c = joined.get(name);
        if (!c) return false;
        const go = async forgetIt => {
            try {
                await Busy.wait('Leaving…', ask('POST', `/api/shared/${c.key}/leave`, forgetIt ? { forget: true } : {}));
            } catch (e) {
                if (!e.data?.unreachable) return showToast(e.message, 'error');
                return askOnce(`Leave #${c.channel} anyway?`, [`${possessive(c.owner)} computer can’t be reached, so it won’t know that you left.`], 'Leave anyway', () => go(true));
            }
            $('members-dialog')?.close();
            setJoined([...joined.values()].filter(x => x.key !== c.key));
            showToast(`You left #${c.channel}.`);
        };
        askOnce(`Leave #${c.channel}?`, ['You need a new invite to come back.'], 'Leave', () => go());
        return true;
    }
    /** What a channel that ended is called in lists: "deleted", "ended", or nothing while it is there. */
    const ended = name => { const c = joined.get(name); return c?.status !== 'removed' ? '' : c.deleted ? 'deleted' : 'ended'; };
    /** Takes a channel that ended off this person's list. */
    async function offTheList(key) {
        try { await ask('POST', `/api/shared/${key}/leave`, { forget: true }); } catch (e) { return showToast(e.message, 'error'); }
        setJoined([...joined.values()].filter(c => c.key !== key));
    }
    /** How many people are in a team channel, you included; null when it is not one. Read-only. */
    function memberCount(name) {
        return joined.has(name) || hosted.has(name) ? members(name).people.length : null;
    }

    /** Waits for an answer that comes over the WebSocket. */
    async function until(ready, message) {
        for (let i = 0; !ready(); i++) {
            if (i > 60) throw new Error(message);
            await new Promise(next => setTimeout(next, 50));
        }
    }

    function newShared() {
        const { d, body } = dialog('new-shared-dialog', 'New team channel');
        const name = el('input'), error = problem(), pick = chooseAgents();
        name.maxLength = CHANNEL_NAME_MOST;
        name.placeholder = 'channel-name';
        name.oninput = () => Channels.cleanName(name);
        const go = button('Create and invite', () => during(go, async () => {
            const wanted = name.value;
            if (!channelNameFits(wanted)) throw new Error('Start the channel name with a letter or number.');
            if (channelList.includes(wanted)) throw new Error(`There is already a channel called #${wanted}. Open it and choose Invite people, or use another name.`);
            window._setPendingChannelSwitch(wanted);
            const agents = pick.chosen();
            try { await Channels.create(wanted, agents); }
            catch (problem) { window._setPendingChannelSwitch(null); throw problem; }
            await until(() => activeChannel === wanted, 'The channel could not be made. Try again.');
            d.close();
            invitePeople(agents);
        }, error), 'primary');
        onEnter(name, () => go.click());
        body.append(field('Channel name', name), el('p', 'help-muted', `Up to ${CHANNEL_NAME_MOST} small letters, numbers or hyphens.`), pick.box, error, actions(go));
        name.focus();
    }

    const NOT_SAVED = 'You joined, but this computer can’t save the channel. Check the free disk space, and that only you can write to your settings folder. If that doesn’t help, you need a new invite after closing WingsDesk.';

    /** Shown only to the host, who alone can open the firewall of this computer. */
    function firewallHelp(box, port, network) {
        const ufw = `sudo ufw allow proto tcp from ${network} to any port ${port}`, linux = network && /Linux/.test(navigator.platform);
        box.replaceChildren(el('p', '', 'Check that you are both on the same Wi-Fi or cable network. Guest Wi-Fi and some VPNs keep computers apart.'),
            el('p', '', linux ? 'If a firewall is on, run this once in a terminal on this computer. It lets in only your own network:'
                : `If your system asks whether WingsDesk may accept connections, allow it for private networks. The port is ${port}.`));
        if (!linux) return;
        const copy = button('Copy command', async () => { await copyChatContent(ufw); copy.textContent = 'Copied'; });
        box.append(el('code', '', ufw), actions(copy));
    }

    /** A code copied out of a mail or chat may be wrapped over several lines. */
    const codeIn = input => input.value.replace(/\s+/g, '');

    /** The host is at a new address that could not be found by itself. Membership, name and agents stay. */
    function reconnect() {
        const c = joined.get(activeChannel);
        if (!c) return;
        const { d, body } = dialog('reconnect-dialog', `Reconnect to #${c.channel}`), code = el('input'), error = problem();
        code.placeholder = 'Paste the code here';
        const go = button('Reconnect', () => during(go, async () => {
            if (!codeIn(code)) { code.focus(); throw new Error('Paste the invite code first.'); }
            try { await ask('POST', `/api/shared/${c.key}/reconnect`, { invite: codeIn(code) }); } catch (e) {
                throw e.data?.reason === 'identity' ? new Error(`This code is for another computer or channel, so nothing was changed. To join that one, click + beside Channels and join a team channel with it.`) : e;
            }
            d.close();
        }, error), 'primary');
        onEnter(code, () => go.click());
        body.append(el('p', 'help-lead', `Ask ${c.owner} for a new invite code for #${c.channel}. You stay ${c.me.name} and keep your agents.`),
            field('Invite code', code), error, actions(go));
        code.focus();
    }

    /** No copy of the damaged security file is left. */
    function renewIdentity() {
        const { d, body } = dialog('renew-dialog', 'Make a new security file'), error = problem();
        const go = button('Make a new file', () => during(go, async () => {
            await ask('POST', '/api/sharing/identity/renew');
            d.close();
            await refreshHosted();
            showToast('Done. Now send everyone a new invite code.');
        }, error), 'primary');
        body.append(el('p', 'help-lead', 'The other people know this computer by that file. With a new one, everyone in all your team channels must join again with a new invite code. Messages, jobs and files stay. The damaged file is kept.'),
            error, actions(button('Cancel', () => d.close()), go));
    }

    /** `agents`: those chosen while the channel was made. Asked here for a channel that is not shared yet. */
    function invitePeople(agents = null) {
        const name = activeChannel, path = base(name) + '/invites', team = hosted.has(name) || is(name);
        const { d, body } = dialog('invite-dialog', `Invite people to #${label(name)}`);
        const error = problem(), uses = el('select'), time = el('select');
        for (const [value, text] of [[1, 'One person'], [5, '5 people'], [10, '10 people'], [50, '50 people']]) uses.append(new Option(text, value));
        for (const [value, text] of [[900, '15 minutes'], [3600, '1 hour'], [86400, '24 hours']]) time.append(new Option(text, value));
        const link = el('input'), made = field('Invite code', link), open = el('div');
        link.readOnly = true;
        link.onfocus = () => link.select();
        const limits = el('p', 'invite-limits'), words = el('span'), options = el('div', 'invite-options');
        const change = button('Change', () => {
            options.hidden = !options.hidden;
            change.setAttribute('aria-expanded', String(!options.hidden));
            if (!options.hidden) uses.focus();
        }, 'shared-link');
        change.setAttribute('aria-expanded', 'false');
        options.hidden = true;
        options.append(field('For', uses), field('Works for', time));
        const pick = team || agents ? null : chooseAgents(agentsIn(name), null, privateLists.get(name));
        const me = !is(name) && username.toLowerCase() === 'user' ? nameField('') : null;
        if (me) me.maxLength = 20;  // as in Settings

        async function prepare() {
            if (me && username.toLowerCase() === 'user') {
                await saveProfileName(me);
            }
            return team || hosted.has(name) ? undefined : agents || pick.chosen();
        }
        const copy = button('', () => during(copy, async () => {
            const selected = await prepare();
            if (made.hidden) {
                link.value = (await Once.run(path, { uses: Number(uses.value), expires_in: Number(time.value), agents: selected },
                    ({ agents, ...sent }) => askHost(name, 'POST', '/invites', agents ? { ...sent, agents } : sent), [uses.value, time.value, agents || pick?.chosen()])).invite;  // the ticks, as prepare() has none once the channel is shared
                if (pick) pick.box.hidden = true;
                made.hidden = false;
                refreshHosted();
                showOpen();
            }
            try { await copyChatContent(link.value); } catch (_) { link.focus(); throw new Error('Copying failed. Press Ctrl+C to copy the selected code.'); }
            copy.textContent = 'Code copied. Copy it again';
            another.hidden = false;
        }, error), 'primary');
        const another = button('Make another code', () => { fresh(); copy.focus(); });
        const fresh = () => {  // no code on show: the next copy makes one with the limits chosen
            words.textContent = `${uses.value === '1' ? 'Works once' : `Works for ${uses.value} people`}, for ${time.selectedOptions[0].text}.`;
            made.hidden = another.hidden = true;
            copy.textContent = 'Copy invite code';
        };
        uses.onchange = time.onchange = fresh;
        fresh();
        limits.append(words, ' ', change);
        if (!team) {
            body.append(el('p', 'help-lead', `People you invite will see messages in #${name} from the first invitation on, also if they join later. They also see its jobs and rules, and the names of its workspaces. They won’t see older messages or your other channels.`));
        }
        else body.append(el('p', 'help-lead', `Who joins #${label(name)} now can read what was written here since ${is(name) ? host(name) : 'you'} started sharing, and its jobs and rules. That includes what agents answered about files in a workspace.`));
        if (pick) body.append(pick.box);
        if (me) body.append(field('Your username', me), el('p', 'help-muted', 'People tag you with it. It is your name everywhere in WingsDesk; you can change it in Settings.'));
        const help = el('details', 'invite-help'), steps = el('div');
        help.append(el('summary', '', 'Someone can’t connect?'), steps);
        help.hidden = true;
        if (nearby && !is(name)) body.append(nearby.find(d, name, prepare, () => { if (pick) pick.box.hidden = true; }));
        // Who is near and the open invites come a moment later: they scroll above. What opens in the lower part grows upwards.
        const foot = el('div', 'help-foot');
        foot.append(options, made, error, el('p', 'help-muted', 'Or send an invite code privately. Stay on the same network and keep WingsDesk open.'),
            limits, actions(copy, another));
        body.append(open, help);
        d.classList.add('steady');
        d.append(foot);

        let listVersion = 0;
        const cancelling = new Map();
        async function showOpen() {
            if (!d.open) return;
            const version = ++listVersion;
            let invites;
            let port, network;
            try { ({ invites, port, network } = await askHost(name, 'GET', '/invites')); } catch (_) { return; }  // the list is extra
            if (!d.open || version !== listVersion) return;
            help.hidden = !port;
            if (port) firewallHelp(steps, port, network);
            if (!invites?.length) return void open.replaceChildren();
            open.replaceChildren(el('h3', '', 'Open invites'), ...invites.map(i => {
                const ends = new Date(i.expires_at * 1000).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' });
                const line = el('div', 'member-row');
                // A refresh can arrive while another cancellation is in flight. Keep its disabled button.
                const cancel = cancelling.get(i.id) || button('Cancel', () => during(cancel, async () => {
                    cancelling.set(i.id, cancel);
                    try { await askHost(name, 'DELETE', `/invites/${encodeURIComponent(i.id)}`); }
                    finally { cancelling.delete(i.id); }
                    cancel.closest('.member-row')?.remove();
                    if (!open.querySelector('.member-row')) open.replaceChildren();
                    fresh();
                    showOpen();  // the optional list refresh must not keep the completed action busy
                }, error));
                cancel.setAttribute('aria-label', `Cancel the invite that works until ${ends}`);
                line.append(el('span', 'member-words', `${i.uses_left === 1 ? 'One person' : i.uses_left + ' people'} can still join, until ${ends}`), cancel);
                return line;
            }));
        }
        if (team) showOpen();
        (me || copy).focus();
    }

    // --- Start ---

    const nearby = window.createNearby?.({ask, el, button, dialog, field, actions, problem, during,
        chooseAgents, nameField, nameNote, refreshHosted, trust: TRUST,
        joined({channel, saved}) {
            if (saved === false) showToast(NOT_SAVED, 'error');
            view(channel.key).welcome = true;
            if (!joined.has(channel.key)) setJoined([...joined.values(), channel]);
            switchChannel(channel.key);
            $('input').focus();
        }});

    function init() {
        if (nearby) Hub.on('nearby', nearby.refresh);
        Hub.on('settings', event => applyLists(event.data?.channel_agents));
        let mine = null;
        Hub.on('agents', () => queueMicrotask(() => {
            $('members-dialog')?.redraw?.();
            // A joined channel offers this person's agents from a list of the server: a new one, or one that stopped, is not in it yet.
            const now = registered().sort().join(' '), news = mine !== null && now !== mine;
            mine = now;
            if (news && joined.size) readAgain([...joined.keys()][0]).catch(() => {});
        }));
        $('input').addEventListener('input', sayTyping);
        $('channel-head-icon').append(html(ICON));
        $('members-btn').onclick = openMembers;
        $('invite-btn').onclick = () => invitePeople();
        $('shared-reconnect').onclick = reconnect;
        $('shared-renew').onclick = renewIdentity;
        $('shared-forget').onclick = () => {
            if (joined.get(activeChannel)?.status !== 'removed') return openMembers();  // its Leave channel asks first
            offTheList(activeChannel);
        };
        $('timeline').addEventListener('scroll', loadOlder, { passive: true });

        const soon = () => queueMicrotask(render);  // after chat.js has taken the same event in
        for (const type of ['agents', 'settings', 'base_colors']) Hub.on(type, soon);
        Hub.on('shared_channels', e => { news++; canJoin = true; menuNews?.(); setJoined(e.channels); $('members-dialog')?.redraw?.(); });
        Hub.on('co_owner', () => { requests(); $('members-dialog')?.redraw?.(); });
        Hub.on('sharing_changed', async () => { await refreshHosted(); $('members-dialog')?.redraw?.(); });
        Hub.on('shared_messages', receive);
        Hub.on('shared_reactions', ({ key, reactions }) => {
            for (const [id, r] of Object.entries(reactions || {})) {
                changedAway(`${key}-${Number(id)}`, { reactions: r || {} });
                window.MessageReactions?.update(`${key}-${Number(id)}`, r || {});
            }
        });
        Hub.on('shared_removed', ({ key, ids }) => {
            for (const id of ids || []) {
                const full = key + '-' + Number(id);
                ReadMarks.gone([id], key);
                meanwhile(key, turn => turn.gone.add(full));
                const row = messageRow(full);
                if (row) {
                    for (const img of row.querySelectorAll('img[data-file]')) forgetPictures(img.dataset.file);
                    dropRow(row);
                }
                if (pins.get(key)?.has(String(id))) pin(full, 'remove');
            }
            allGone(key);
            redrawPins();
        });
        Hub.on('channel_renamed', e => { renamed(e.old_name, e.new_name); refreshHosted(); });
        Hub.on('message', ({ data }) => {
            const info = hosted.get(data?.channel);
            if (data?.origin === 'guest' && !info?.members.some(m => m.member_id === data.member_id)) refreshHosted();
        });
        Hub.on('clear', e => queueMicrotask(() => {
            if (!e.channel) { views.clear(); if (is(activeChannel)) load(activeChannel); }
            shareLines();
        }));
        draftOf = activeChannel;
        restoreDrafts();
        addEventListener('pagehide', keepDrafts);
        Store.watch('activeChannel', name => {
            $('attachment-status').textContent = '';
            swapDraft(name);
            if (is(name)) {
                closeSchedulePopover();
                if (known && !view(name).loaded) load(name);
            } else if (hosted.has(name)) { refreshHosted(); shareLines(); }
            render();
        });
        // People join and leave without an event on the host's own page.
        setInterval(() => { if (!document.hidden && hosted.has(activeChannel)) refreshHosted(); }, 15000);
        render();
    }

    const pinState = id => pins.get(id.slice(0, id.lastIndexOf('-')))?.get(String(number(id)));
    document.addEventListener('usage-pause', () => $('members-dialog')?.redraw?.());
    document.addEventListener('member-agents', () => syncAgentDots());
    /** Is the computer that tells us about this channel there? */
    const reached = name => !joined.has(name) || joined.get(name).status === 'live';
    window.Shared = { question, coOwner, own, ownVersion, joinedMe: key => joined.get(key)?.me?.member_id, reached, olderThere, local, absent, leave, offTheList, ended, shareLines, memberCount, otherParticipant, notAsked, openSearchHit, openPin, pin, pinState, pinned, removeOwn, nearby, addHint, canInvite, canHost: () => !!canHost, canJoin: () => !!canJoin, endTyping, is, host, me, status: name => joined.get(name)?.status, agentsIn, isIn, offers, usable, agentName, agentTag, ownerOf, renameOwners, label, renamed, sentElsewhere, putBack, keys: () => [...joined.keys()], mark, who, safeText, mentions, people, uploadPath, file, filesFit, blocked, send, say, post, refresh, search, addMenu, react, init };
})();
