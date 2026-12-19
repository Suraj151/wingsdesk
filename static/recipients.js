/* Who a chat message is for: the "To:" button beside Send, its picker, and the
 * "No agent was asked" line under a message that reached nobody.
 *
 * One rule decides the recipients of the text in the composer, in this order:
 *   1. @tags typed in the message: those agents only; only people of a shared channel tagged: no agent
 *   2. a reply: its author, agent or person, for this message only (the picker can change it)
 *   3. the choice made in the picker for this channel
 *   4. the "Messages without a name" setting (Everyone unless changed)
 * Choices are kept on this device, per channel. A chosen agent that is not running keeps its place.
 */
(function () {
    'use strict';

    const KEY = 'wingsdesk-recipients';
    const DEFAULT_KEY = 'wingsdesk-default-recipients';
    const DEFAULT = 'everyone';  // 'everyone' | 'ask' (nobody, offer Ask buttons) | 'last' (agent asked last)
    const MODES = ['everyone', 'ask', 'last'];
    const $ = id => document.getElementById(id);
    const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key) ? object[key] : undefined;

    // --- Saved choices: localStorage is shared by every window, so it is read each time ---

    const memory = {};  // used only when storage is blocked
    function read(key) {
        try { return localStorage.getItem(key); } catch (_) { return memory[key] ?? null; }
    }
    function write(key, value) {
        memory[key] = value;
        try { localStorage.setItem(key, value); } catch (_) { /* kept until the page closes */ }
    }
    // Choices for a channel someone else hosts name that person's agents: kept only while the page is open.
    const away = { channels: {}, last: {}, lastAny: [] };
    const offers = () => window.Shared?.offers() || [];  // other people's agents, known as owner/agent
    const guest = () => !!window.Shared?.is(activeChannel);
    function load() {
        if (window.Shared?.is(activeChannel)) return away;
        let saved = null;
        try { saved = JSON.parse(read(KEY)); } catch (_) { /* unreadable: start again */ }
        const map = value => value && typeof value === 'object' && !Array.isArray(value) ? value : {};
        saved = map(saved);
        return { channels: map(saved.channels), last: map(saved.last), lastAny: names(saved.lastAny) };
    }
    function change(edit) {
        const state = load();
        edit(state);
        if (state !== away) write(KEY, JSON.stringify(state));
        render();
    }
    function names(value) { return Array.isArray(value) ? value.filter(n => typeof n === 'string' && n) : []; }
    function mode() {
        const value = read(DEFAULT_KEY);
        return MODES.includes(value) ? value : DEFAULT;
    }

    // A choice is {all: true}, {note: true} or {names: [...]}; null means none was made.
    function clean(choice) {
        if (choice?.all === true) return { all: true };
        if (choice?.note === true) return { note: true };
        const list = names(choice?.names);
        return list.length ? { names: list } : null;
    }

    let reply = null;  // a choice for the message being written as a reply
    function chosen() { return reply || clean(own(load().channels, activeChannel)); }
    function choose(choice) {
        if (reply) { reply = choice || { names: [] }; render(); return; }
        change(state => {
            if (choice) state.channels[activeChannel] = choice;
            else delete state.channels[activeChannel];
        });
    }

    // --- Agents ---

    function running() {
        return window.Shared ? Shared.usable(activeChannel) : Object.keys(agentConfig).filter(name => agentConfig[name].state !== 'pending');
    }
    function label(name) {
        if (name.includes('/')) return name;
        if (window.Shared?.me() && Object.keys(agentConfig).some(n => n.toLowerCase() === name.toLowerCase())) return Shared.agentName(name);
        const config = own(agentConfig, name) || own(baseColors, name);
        return (config && config.label) || name;
    }
    // The server renames "claude" to "claude-1" while a second Claude runs, and back again.
    // Follow that even when it happened while no window was open.
    function find(name, live) {
        if (live.includes(name)) return [name];
        if (live.includes(name + '-1')) return [name + '-1'];
        const first = name.replace(/-1$/, '');
        if (live.includes(first)) return [first];
        return live.filter(n => own(agentConfig, n)?.base === name);
    }
    function split(list) {
        const live = running(), found = [], missing = [];
        for (const name of list) {
            const match = find(name, live);
            if (match.length) found.push(...match); else missing.push(name);
        }
        return { names: [...new Set(found)], missing };
    }

    // Same rule as wingsdesk/server/router.py, so the label says what the server will do.
    function typed(text) {
        if (!text.includes('@')) return null;
        const live = running();
        const others = offers(), host = window.Shared?.host()?.toLowerCase();
        const known = [...new Set([...live.filter(n => !n.includes('/')), ...others.map(a => a.name), ...Object.keys(baseColors).map(n => n.toLowerCase())])]
            .sort((a, b) => b.length - a.length).map(n => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
        const here = window.Shared?.me()?.toLowerCase();
        // In a shared channel owner/agent. A short name is the writer's own agent, or else the host's.
        const foreign = [], asked = [];
        const theirs = (owner, name) => others.find(a => a.owner.toLowerCase() === owner && a.name.toLowerCase() === name)?.tag;
        const tags = [...text.matchAll(new RegExp(`@(?:([\\w-]+)/)?(${[...known, 'both', 'all'].join('|')})(?![\\w-])`, 'gi'))].filter(m => {
            const name = m[2].toLowerCase(), own = !m[1] || (here && m[1].toLowerCase() === here);
            if (own && (['all', 'both'].includes(name) || !here || here === host || live.includes(name))) return true;
            const tag = here && theirs(m[1] ? m[1].toLowerCase() : host, name);
            if (tag) asked.push(tag);
            else if (own) return true;
            else if (here) foreign.push(m[0].slice(1));
            return false;
        }).map(m => m[2].toLowerCase());
        if (!tags.length && !asked.length) return foreign.length ? { kind: 'typed', note: true, people: foreign, names: [], missing: [] } : null;
        if (tags.includes('all') || tags.includes('both')) return { kind: 'typed', all: true, names: live, missing: [] };
        const found = asked.filter(t => live.includes(t)), missing = [...new Set(asked.filter(t => !live.includes(t)))];
        for (const name of new Set(tags)) {
            const match = live.includes(name) ? [name] : live.filter(n => own(agentConfig, n)?.base === name);
            if (match.length) found.push(...match); else missing.push(name);
        }
        return { kind: 'typed', names: [...new Set(found)], missing };
    }

    /** People of this shared channel tagged in the text. */
    function taggedPeople(text) {
        const known = text.includes('@') ? window.Shared?.people() || [] : [];
        if (!known.length) return [];
        const pattern = known.sort((a, b) => b.length - a.length).map(n => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
        const tags = [...text.matchAll(new RegExp(`(?<![\\w.-])@(${pattern})(?![\\w-]|/\\w)`, 'gi'))].map(m => m[1].toLowerCase());
        return known.filter(n => tags.includes(n.toLowerCase()));
    }

    function inSession() {
        return typeof activeSessionsByChannel === 'object' && !!own(activeSessionsByChannel, activeChannel);
    }

    /** {kind, names, missing, all?, note?, people?} for this composer text. */
    function current(text) {
        if (window.composerCommand?.(text)) return { kind: 'command', names: [], missing: [] };
        const tagged = typed(text);
        if (tagged) return tagged;
        const people = taggedPeople(text);
        if (people.length) return { kind: 'typed', note: true, people, names: [], missing: [] };
        const choice = chosen();
        const kind = reply ? 'reply' : choice ? 'picked' : 'default';
        if (choice?.note) return { kind, note: true, people: names(choice.people), names: [], missing: [] };
        if (choice?.all) return { kind, all: true, names: running(), missing: [] };
        if (choice) return { kind, ...split(choice.names) };
        // A structured session gives agents turns; waking everyone would break them.
        if (inSession()) return { kind, session: true, names: [], missing: [] };
        if (mode() === 'ask') return { kind, names: [], missing: [] };
        if (mode() === 'last') {
            const state = load(), here = names(own(state.last, activeChannel));
            return { kind, ...split(here.length ? here : state.lastAny) };
        }
        return { kind, all: true, names: running(), missing: [] };
    }

    /** The text to send, with the chosen agents tagged in front. */
    function address(text, who) {
        if (who.kind === 'typed' || !who.names.length) return text;
        const tags = who.all ? '@all' : who.names.map(n => '@' + (window.Shared?.agentTag(n) || n)).join(' ');
        // A code block, heading, list, quote or table only works at the start of a line.
        const block = /^(```|~~~|#{1,6}\s|[-*+>]\s|>|\||\d+[.)]\s)/.test(text);
        return (tags + (block ? '\n\n' : ' ') + text).trim();
    }
    function sent(who) {
        if (!who.all && who.names.length) remember(activeChannel, who.names);
    }
    function remember(channel, list) {
        // Another person's agent is there in this channel only.
        const own = list.filter(n => !n.includes('/'));
        change(state => { state.last[channel] = list; if (own.length) state.lastAny = own; });
    }

    // --- The button ---

    function list(all) {
        const shown = all.length > 3 ? all.slice(0, 2) : all;
        return shown.map(label).join(', ') + (all.length > shown.length ? ` +${all.length - shown.length}` : '');
    }
    function describe(who) {
        const off = who.missing.map(n => why(n, true)).join(' ');
        if (who.kind === 'command') return { text: 'Command', more: 'This is a command, not a message to agents.' };
        if (who.people?.length) return { text: list(who.people), more: `${who.kind === 'reply' ? 'Your reply is for a person' : 'Only people are tagged'}, so no agent is asked.` };
        if (who.note) return { text: 'Nobody, just a note', more: 'No agent will be asked.' };
        if (who.all) {
            if (guest() && !who.names.length) return { text: 'People only', more: 'You are not allowed to use an agent here yet. Ask in the members list.' };
            if (window.Shared?.me() && (guest() || offers().length)) return { text: 'Everyone', more: `All people here, and the agents you may use: ${who.names.map(label).join(', ')}.` };
            if (!who.names.length) return { text: 'Everyone (none running)', more: 'No agent is running now.' };
            return { text: 'Everyone', more: `All running agents: ${who.names.map(label).join(', ')}.` };
        }
        if (who.names.length) {
            const only = who.kind === 'typed' ? 'Tagged in your message, so only they are asked.'
                : who.kind === 'reply' ? 'For this reply only.' : '';
            return { text: list(who.names), more: [who.names.map(label).join(', ') + '.', only, off].filter(Boolean).join(' ') };
        }
        if (who.missing.length) return { text: `${guest() ? 'People only' : 'Nobody'} (${list(who.missing)} ${why(who.missing[0])})`, more: off };
        return { text: who.session ? 'Next agent in the session' : 'Nobody yet', more: who.session
            ? 'A session is running here. The agent whose turn comes next reads your message. Tag an agent to ask it now.'
            : 'You can pick an agent here, or ask one after sending.' };
    }

    /** Why a chosen agent can't be asked now. */
    function why(name, sentence) {
        const a = offers().find(o => o.tag === name);
        if (!name.includes('/') && window.Shared && !Shared.isIn(name)) return sentence ? `${label(name)} is not in this channel.` : 'not here';
        if (!name.includes('/')) return sentence ? `${label(name)} is not running.` : 'not running';
        if (a?.state === 'allowed') return sentence ? `${name} is offline, so it can’t be asked now.` : 'offline';
        return sentence ? `You are not allowed to use ${name} yet. Ask in the members list.` : 'not allowed';
    }

    /** The running agents above the message box: one click asks an agent, another click takes it back. */
    function renderQuick() {
        const box = $('recipients-quick'), live = running();
        const who = current(''), on = who.all ? [] : who.names, color = n => colorOverrides[n] || own(agentConfig, n)?.color || '';
        const key = JSON.stringify(live.map(n => [n, label(n), color(n), on.includes(n)]));
        if (box._key === key) return;
        box._key = key;
        const focused = box.contains(document.activeElement) ? document.activeElement.dataset.agent : null;
        box.replaceChildren(...live.map(name => {
            const b = document.createElement('button'), active = on.includes(name);
            b.type = 'button';
            b.className = 'recipient-quick' + (active ? ' active' : '');
            b.dataset.agent = name;
            b.textContent = '@' + label(name);
            b.title = active ? `${label(name)} answers here. Click to change it.` : `Ask ${label(name)}`;
            b.setAttribute('aria-pressed', String(active));
            if (color(name)) b.style.setProperty('--agent-color', color(name));
            b.onclick = () => pick({ value: 'agent:' + name, checked: !active });
            return b;
        }));
        if (focused) [...box.children].find(b => b.dataset.agent === focused)?.focus();
    }

    let announced = null;
    function render() {
        if (!$('recipients-btn')) return;
        renderQuick();
        window.FirstSteps?.draw();
        renderInput();
    }

    // Only the recipient summary and open menus depend on draft text.
    function renderInput() {
        const button = $('recipients-btn');
        if (!button) return;
        window.Shared?.endTyping();
        const who = current($('input').value.trim());
        const { text, more } = describe(who);
        const state = who.kind === 'command' ? 'command' : who.people?.length ? 'some' : who.names.length ? (who.all ? 'all' : 'some') : 'none';
        // Runs on every key press: writing the same text again would lay out the whole input bar.
        const names = $('recipients-names'), title = `To: ${text}. ${more}`;
        if (names.textContent !== text) names.textContent = text;
        if (button.title !== title) button.title = button.firstElementChild.title = title;
        if (button.dataset.state !== state) button.dataset.state = state;
        const spoken = `Message goes to: ${text}`;
        if (announced !== null && announced !== spoken) $('recipients-status').textContent = spoken;
        announced = spoken;
        if (!$('recipients-menu').hidden) renderMenu();
        window.updateSchedulePopoverState?.();
    }

    // --- The picker ---

    function option(value, text, checked, hint) {
        const row = document.createElement('label');
        row.className = 'recipient-option choice';
        const box = document.createElement('input');
        box.type = 'checkbox';
        box.value = value;
        box.checked = checked;
        const name = document.createElement('span');
        name.className = 'recipient-name';
        name.textContent = text;
        name.title = text;
        row.append(box, name);
        if (hint) {
            const note = document.createElement('span');
            note.className = 'recipient-hint';
            note.textContent = hint;
            row.append(note);
        }
        return row;
    }

    function renderMenu() {
        const menu = $('recipients-menu');
        const focused = menu.contains(document.activeElement) ? document.activeElement.value : null;
        const choice = chosen();
        const who = current('');  // what applies when nothing is tagged
        const tagged = current($('input').value.trim());
        const live = running();
        // Show who will really be asked, so "agent I asked last" is ticked as well.
        const picked = choice?.names ? split(choice.names) : who.all || who.note ? { names: [], missing: [] } : who;
        const title = document.createElement('div');
        title.className = 'recipients-title';
        title.id = 'recipients-title';
        title.textContent = reply ? 'Who should answer this reply?' : `Who should answer in #${activeChannel}?`;
        const rows = [option('all', 'Everyone', !!who.all, window.Shared?.me() && (guest() || offers().length) ? (live.length ? `people and ${live.length} agent${live.length > 1 ? 's' : ''}` : 'people only') : live.length ? `all ${live.length} running` : 'none running')];
        for (const name of live) rows.push(option('agent:' + name, label(name), picked.names.includes(name)));
        for (const name of picked.missing) rows.push(option('agent:' + name, label(name), true, why(name)));
        rows.push(option('note', who.people?.length ? `Only ${list(who.people)}, no agent` : 'Nobody, just a note', !!who.note));
        const foot = document.createElement('div');
        foot.className = 'recipients-foot';
        foot.textContent = tagged.people?.length ? describe(tagged).more
            : tagged.kind === 'typed' ? `Your message tags ${describe(tagged).text}, so only they are asked this time.`
            : reply ? 'This choice is for this reply only.' : 'Remembered for this channel. Type @name to ask someone once.';
        menu.replaceChildren(title, ...rows, foot);
        if (focused !== null) (boxes().find(b => b.value === focused) || boxes()[0]).focus();
    }
    function boxes() { return [...$('recipients-menu').querySelectorAll('input')]; }

    function pick(box) {
        if (box.value === 'all' || box.value === 'note') {
            const value = box.value === 'all' ? { all: true } : { note: true };
            return choose(box.checked ? value : null);
        }
        const name = box.value.slice(6);
        const saved = chosen();
        const before = saved ? names(saved.names) : current('').all ? [] : current('').names;
        const same = find(name, running());
        const rest = before.filter(n => n !== name && !find(n, running()).some(x => same.includes(x)));
        const next = box.checked ? [...rest, name] : rest;
        choose(next.length ? { names: next } : null);
    }

    function open() {
        $('recipients-menu').hidden = false;
        $('recipients-btn').setAttribute('aria-expanded', 'true');
        renderMenu();
        (boxes().find(b => b.checked) || boxes()[0]).focus();
    }
    function close(focus) {
        if ($('recipients-menu').hidden) return;
        $('recipients-menu').hidden = true;
        $('recipients-btn').setAttribute('aria-expanded', 'false');
        if (focus) focus.focus();
    }

    // --- "No agent was asked" ---

    function waiting(msg) {
        const asked = msg.metadata?.asked;
        return Array.isArray(asked) ? names(asked) : null;
    }
    /** Add the line to a message element when the server marked it as having reached nobody. */
    function addLine(el, msg, live) {
        const asked = msg.origin !== 'guest' && waiting(msg);
        const bubble = el.querySelector('.chat-bubble');
        if (!asked || !bubble) return;
        const line = document.createElement('div');
        line.className = 'ask-line';
        line.setAttribute('role', 'group');
        line.setAttribute('aria-label', 'Ask an agent about this message');
        line._asked = asked;
        bubble.append(line);
        renderLine(line);
        if (live && !asked.length) $('recipients-status').textContent = 'No agent was asked. Ask buttons are under your message.';
    }
    function renderLine(line) {
        const left = running().filter(n => !n.includes('/') && !line._asked.includes(n));
        const key = JSON.stringify([line._asked.map(label), left.map(n => [n, label(n)])]);
        if (line._key === key) return;
        line._key = key;
        const refocus = line.contains(document.activeElement);
        const text = document.createElement('span');
        text.className = 'ask-text';
        text.textContent = line._asked.length ? `Asked ${line._asked.map(label).join(', ')}`
            : left.length ? 'No agent was asked' : 'No agent was asked. None is running.';
        const buttons = left.map(name => askButton(line, `Ask ${label(name)}`, { agents: [name] }));
        if (left.length > 1) buttons.push(askButton(line, 'Ask all', { all: true }));
        line.replaceChildren(text, ...buttons);
        if (refocus) (buttons[0] || $('input')).focus();
    }
    /** Names, labels or running agents changed. Not part of render(), which runs on every key press. */
    function agentsChanged() {
        render();
        everywhere('.ask-line').forEach(renderLine);
    }

    function askButton(line, text, body) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'ask-btn';
        button.textContent = text;
        button.title = text;
        button.addEventListener('click', async () => {
            // Stays busy a moment longer: the line moves, so the second click of a double
            // click, or a held Enter key, would land on the next agent's button.
            if (line._busy) return;
            line._busy = true;
            line.classList.add('busy');
            try {
                const message = line.closest('.message');
                const res = await fetch(`/api/messages/${message.dataset.id}/ask`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN },
                    body: JSON.stringify(body),
                });
                const data = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(data.error || 'The agent could not be asked. Try again.');
                update(message.dataset.id, data.asked);
                if (body.agents) remember(message.dataset.channel || 'general', body.agents);
            } catch (error) {
                showToast(error instanceof TypeError ? 'Not connected. Try again in a moment.' : error.message, 'error');
            } finally {
                setTimeout(() => { line._busy = false; line.classList.remove('busy'); }, 400);
            }
        });
        return button;
    }
    function update(id, asked) {
        const line = messageRow(id)?.querySelector('.ask-line');
        if (!line) return;
        line._asked = [...new Set([...line._asked, ...names(asked)])];
        renderLine(line);
        if (line._asked.length) $('recipients-status').textContent = line.querySelector('.ask-text').textContent;
    }

    // --- Renames ---

    function rename(before, after) {
        const swap = value => names(value).map(n => n === before ? after : n);
        if (reply?.names) reply = { names: swap(reply.names) };
        for (const line of everywhere('.ask-line')) line._asked = swap(line._asked);
        change(state => {
            for (const choice of Object.values(state.channels)) if (choice?.names) choice.names = swap(choice.names);
            for (const channel of Object.keys(state.last)) state.last[channel] = swap(state.last[channel]);
            state.lastAny = swap(state.lastAny);
        });
    }
    function renameChannel(before, after) {
        change(state => {
            for (const map of [state.channels, state.last]) {
                if (own(map, before) === undefined) continue;
                map[after] = map[before];
                delete map[before];
            }
        });
    }

    function init() {
        const button = $('recipients-btn'), menu = $('recipients-menu'), setting = $('setting-default-recipients');
        button.addEventListener('click', () => menu.hidden ? open() : close(button));
        menu.addEventListener('change', e => pick(e.target));
        menu.addEventListener('keydown', e => {
            const all = boxes(), at = all.indexOf(document.activeElement);
            const to = { ArrowDown: at + 1, ArrowUp: at - 1 + all.length, Home: 0, End: all.length - 1 }[e.key];
            if (to !== undefined) all[to % all.length].focus();
            else if (e.key === 'Enter') close($('input'));
            else if (e.key === 'Escape') close(button);
            else return;
            e.preventDefault();
            e.stopPropagation();
        });
        // Moving on, by mouse or keyboard, closes the picker.
        document.addEventListener('mousedown', e => {
            if (!menu.contains(e.target) && !button.contains(e.target)) close();
        });
        menu.addEventListener('focusout', e => {
            if (e.relatedTarget && !menu.contains(e.relatedTarget) && e.relatedTarget !== button) close();
        });
        setting.value = mode();
        setting.addEventListener('change', () => { write(DEFAULT_KEY, setting.value); render(); });
        window.addEventListener('storage', e => {
            if (e.key !== KEY && e.key !== DEFAULT_KEY && e.key !== null) return;
            setting.value = mode();
            render();
        });
        Store.watch('activeChannel', render);
        Hub.on('asked', event => update(event.id, event.asked));
        render();
    }

    window.Recipients = { running,
        init, render, renderInput, agentsChanged, current, describe, address, sent, rename, renameChannel, addLine,
        replyTo(name, person) { reply = person ? { note: true, people: [person] } : name ? { names: [name] } : null; render(); },
    };
})();
