// Working in another member's copy of a workspace: ask, choose what is allowed, read, suggest, accept.
// The owner's own app decides and writes. This file only shows and asks. Everything from others is shown as text.
(function () {
    'use strict';
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const button = (text, act, cls = 'review-plain') => { const b = el('button', cls, text); b.type = 'button'; b.onclick = act; return b; };
    const CHOICES = {
        read: ['Read only', 'Look at the files. Nothing can be changed.', { read: true, review: 'before' }],
        suggest: ['Suggest edits', 'You see each change first. Nothing is written until you accept it.', { read: true, create: true, modify: true, review: 'before' }],
        later: ['Edit', 'Writes together with you in the same files. Deleting files is off.', { read: true, create: true, modify: true, review: 'end' }],
        full: ['Full access', 'Like “Edit”, and files can be deleted too.', { read: true, create: true, modify: true, delete: true, review: 'full' }],
        // The same rights for files. The level itself is `system`, beside them (older apps read it as Full access).
        system: ['Full system access', 'Like your own account on this computer: every file, a terminal at any time, and your agents.', { read: true, create: true, modify: true, delete: true, review: 'full' }],
    };
    const TICKS = { read: 'Read files', create: 'Create files', modify: 'Change files', delete: 'Delete files' };
    let data = { workspaces: [] }, channel = '', asked = '';  // asked: the channel, and whether it was known as shared then
    let loadedAs = '';  // the channel, and whether it was shared, of what `data` holds
    /** `data` is of the open channel as it is now: not of another one, and not from before the page knew it is shared (a reload). */
    const current = () => loadedAs === `${activeChannel}|${!!shared()}`;

    /** The box a file is written in: the code editor, used like a text box. If it can't be loaded, a plain text box. */
    let editors = null;
    const loadEditor = () => editors ||= import('/static/code-editor.js?v=10').catch(() => { editors = null; return null; });
    function textBox(Editor, path, text, locked) {
        if (!Editor) {
            const box = el('textarea', 'workspace-text');
            Object.assign(box, { value: text, spellcheck: false, readOnly: locked, done() {} });
            box.setAttribute('aria-label', path);
            return box;
        }
        const box = el('div', 'workspace-text code'), editor = Editor.mount(box, { path, text, readOnly: locked, onChange: () => box.dispatchEvent(new Event('input')) });
        Object.defineProperties(box, {
            value: { get: editor.getText, set: editor.setText },
            readOnly: { get: editor.isReadOnly, set: editor.setReadOnly },
        });
        box.focus = editor.focus;
        box.done = editor.destroy;
        return box;
    }
    const STATES = { added: 'new', modified: 'changed', deleted: 'deleted', conflicted: 'conflict' };
    const HIDDEN = /(^\.|credential|password|secret|token(?!i[sz])|id_(rsa|dsa|ed25519|ecdsa)|(^|[._-])keys?([._-]|$)|\.(env|key|pem|p12|pfx|jks|kdbx|keystore)$)/i;  // the same as SECRET in workspace_files.py
    /** What is wrong with the name of a new file, said before its text is written. The owner's app checks it again. */
    function badName(path, all, exceptions = []) {
        const names = path.split('/'), folders = names.slice(0, -1).map((_, i) => names.slice(0, i + 1).join('/'));
        all = all.filter(f => f.status !== 'deleted');  // gone since the last commit: the name is free again
        if (!path) return 'Write a name.';
        if (/[\\:]/.test(path)) return 'A name can’t contain \\ or :. Folders are separated with /, for example src/cart.py.';
        if (names.some(n => ['', '.', '..'].includes(n.trim()))) return 'Write it like src/cart.py, without / at the start or end.';
        if (all.some(f => !f.folder && f.path === path)) return 'This file exists already.';
        if (all.some(f => f.folder && f.path === path || f.path.startsWith(path + '/'))) return `“${path}” is a folder. Add a file name behind it, for example ${path}/notes.txt.`;
        const file = all.find(f => !f.folder && folders.includes(f.path));
        if (file) return `“${file.path}” is a file, not a folder. Choose another name.`;
        if (!exceptions.includes(path) && names.some(n => HIDDEN.test(n))) return 'Names that start with a dot, or look like a password or key, are never shared. Choose another name.';
        return '';
    }
    async function ask(path, body) {
        const r = await (window.Held?.fetch || fetch)('/api/workspace-use' + path, { method: body ? 'POST' : 'GET', cache: 'no-store', body: body && JSON.stringify(body),
            headers: { 'X-Session-Token': SESSION_TOKEN, ...(body && { 'Content-Type': 'application/json' }) } }).catch(() => { throw new Error('WingsDesk can’t be reached. Check that it is running, then try again.'); });
        const got = await r.json().catch(() => ({}));
        if (!r.ok) throw Again.failed(r, (typeof got.detail === 'string' && got.detail) || 'Not possible now. Try again.');
        return got;
    }
    const shared = () => window.Shared?.status(activeChannel) !== 'removed'
        && (window.Shared?.is(activeChannel) || window.Shared?.host(activeChannel));

    let soon = 0, turns = 0, open = '';
    const grants = () => channel + JSON.stringify(data.workspaces.map(w => [w.id, w.copies.map(c => [c.member, c.state, c.rights, c.system, c.system_ask]), w.grants.map(g => [g.member, g.system]), w.system_stops, w.system_log]));
    /** What waits for this person, and everyone's copies. Asked for when something changed, never on a timer. */
    let newest = null;  // the load that counts now: one that a newer load took over ends with that newer one
    let listed = null;  // the last listing: it stays on the page while the app can't answer, or every card would go
    const syncPanels = new Map();
    /** `news`: the app itself told of a change and has already fetched what waits. Every other look is a person's (a click, an opened
     *  page, after an act of theirs): the app then asks the host for the newest permission, however late the host's news is. */
    let must = true;  // a person's look that has no answer yet: a later one, also one because of news, must not take it over unasked
    function load(listing = false, news = false) {
        must ||= !news;
        for (const [origin, panel] of syncPanels) panel.hidden = origin !== activeChannel;
        // News of the channel that was open until now can still have been on its way: from here on its line stands with the others.
        if (open && open !== activeChannel) farSoon(open);
        open = activeChannel;
        return newest = loadNow(listing);
    }
    async function loadNow(listing) {
        const mine = activeChannel, turn = ++turns;  // an older answer must not replace a newer one
        asked = `${mine}|${!!shared()}`;
        if (!shared()) { data = { workspaces: [] }; channel = mine; loadedAs = `${mine}|false`; return bar(); }
        try {
            const got = await ask('?channel=' + encodeURIComponent(mine) + (listing ? '&listing=true' : '') + (must ? '' : '&news=true'));
            if (mine !== activeChannel) return;
            if (turn !== turns) return newest;  // who waits for this load waits for the newer one: then the data is there
            const before = grants(), held = channel === mine ? data.workspaces.flatMap(w => w.copies.filter(c => c.system).map(c => [w, c])) : [];
            data = { me: got.me, workspaces: got.workspaces };
            Again.done('workspaces');
            must = false;
            channel = mine;
            if (got.listing) listed = { channel: mine, rows: got.listing };
            LastRead.say('workspaces', 'workspace-list', false);
            loadedAs = `${mine}|true`;
            batch?.delete(mine); etags.delete(mine);  // an older question about it no longer counts
            const waiting = waitsIn(got);
            if (waiting.length) far.set(mine, waiting); else far.delete(mine);  // shown once another channel is open
            const ended = new Set(held.filter(([w, c]) => !systemOf(mine, w.id, c.member)).map(([, c]) => c.name));
            for (const who of ended) showToast(`${SYSTEM} on ${who}’s computer has ended. You can ask for it again beside ${who}’s workspace.`, 'info');
            if (grants() !== before) {
                window.TerminalPair?.refresh();
                window.Tags?.forget();
                window.SideLists?.accessChanged?.();
            }
            WorkspaceWindow.current()?.refresh();
            window.WorkspaceLines?.refresh();  // grey lines that asked before the copies were known
            bar();
            return got;
        } catch (e) {
            if (mine !== activeChannel) return;
            if (turn !== turns) return newest;
            if (channel !== mine || !LastRead.passing(e)) { data = { workspaces: [] }; listed = null; }  // also when access was just lost
            LastRead.say('workspaces', 'workspace-list', LastRead.passing(e));
            // Too many requests this minute, or the host of a shared channel is starting (5xx, as Tags.load): look again,
            // more and more rarely, or an old or empty answer would stay on the screen. A new answer resets the wait.
            if (LastRead.passing(e)) {
                Again.later('workspaces', e, () => { if (mine === activeChannel) changed(mine); else Again.done('workspaces'); });
                bar();
                return listing && channel === mine && listed?.channel === mine ? { ...data, listing: listed.rows } : undefined;
            }
        }
        bar();
    }
    const closed = () => document.getElementById('changes-panel').classList.contains('hidden');
    /** Several changes at once are one look. */
    function came(which, wait = 250) {
        if (which !== activeChannel) { if (!closed()) window.Workspaces?.far(); farSoon(which); return; }     // its card may be in the list
        clearTimeout(soon);
        soon = setTimeout(() => { if (which === activeChannel) { if (closed()) Tags.load(which); changed(which, true); } }, wait);
    }
    async function changed(which, news = false) {
        if (which !== activeChannel) return;
        must ||= !news;
        if (!closed()) await Workspaces.refresh();  // loads as well
        else await load(false, news);
    }

    // --- The other channels: who waits for this person there. Shown in every channel until answered ---

    const far = new Map(), etags = new Map(), pending = new Set();
    const isShared = name => !!name && window.Shared?.status(name) !== 'removed' && !!(window.Shared?.is(name) || window.Shared?.host(name));
    const sharedNames = () => [...(window.channelList || []), ...(window.Shared?.keys() || [])].filter(isShared);
    const askTitle = (a, w) => a.want === 'system' ? `${a.name} asks for full system access to this computer (${w.name})` : `${a.name} wants to use your workspace ${w.name}`;
    const waitsIn = got => got.workspaces.flatMap(w => [
        ...w.asks.map(a => ({ key: `ask ${w.id} ${a.member} ${a.at}`, title: askTitle(a, w), words: a.note || 'You choose what is allowed.' })),
        ...w.requests.map(r => ({ key: `change ${w.id} ${r.id}`, title: `${r.name} suggests a change to ${w.name}`, words: r.note || count(r.files) }))]);
    // One background request in flight. Events arriving during it form the next batch.
    let timer = 0, batch = null;
    function farSoon(name, wait = 250) {
        if (!isShared(name)) {
            pending.delete(name);
            batch?.delete(name);
            etags.delete(name);
            keepFar(name, []);
            return;
        }
        pending.add(name);
        if (!batch && !timer) timer = setTimeout(flush, wait);
    }
    async function flush() {
        timer = 0;
        batch = new Set();
        for (const name of pending) {
            pending.delete(name);
            if (name !== activeChannel && isShared(name)) batch.add(name);
            if (batch.size === 4096) break;
        }
        if (!batch.size) { batch = null; return; }
        try {
            const channels = [...batch];
            const known = Object.fromEntries(channels.filter(c => etags.has(c)).map(c => [c, etags.get(c)]));
            const got = await ask('/summary', {channels, known});
            if (got.v !== 1) return void (batch = null);
            const missing = new Set(got.missing);
            let changed = false;
            for (const name of batch) {
                if (name === activeChannel || !isShared(name) || pending.has(name)) continue;
                if (missing.has(name)) {
                    etags.delete(name);
                    changed = keepFar(name, [], false) || changed;
                    continue;
                }
                const row = got.channels[name];
                if (!row || row.same) continue;
                if (row.workspaces.length) etags.set(name, row.etag); else etags.delete(name);
                changed = keepFar(name, waitsIn(row), false) || changed;
            }
            Again.done('far');
            if (changed) { bar(); window.updateNeeds?.(); }
        } catch (e) {
            if (LastRead.passing(e)) {  // a request that waits there must not be forgotten because of one bad moment
                for (const name of batch) pending.add(name);
                batch = null;
                timer = -1;  // until then the next news joins these
                return Again.later('far', e, flush);
            }
        }
        batch = null;
        if (pending.size) timer = setTimeout(flush, 250);
    }
    function keepFar(name, list, redraw = true) {
        if (!list.length && !far.has(name)) return false;
        const known = new Set((far.get(name) || []).map(w => w.key)), fresh = list.some(w => !known.has(w.key));
        if (list.length) far.set(name, list); else far.delete(name);
        if (fresh && window.soundEnabled && !document.hasFocus()) window.playNotificationSound?.('');
        if (redraw) { bar(); window.updateNeeds?.(); }
        return true;
    }
    /** What waits in a channel that isn't open, in words: for its mark in the list. */
    const waits = name => (far.get(name) || []).map(w => w.title);
    const farLines = () => [...far].filter(([name]) => name !== activeChannel).flatMap(([name, list]) => list.map(w => {
        const words = el('div', 'agent-request-words'), label = '#' + (window.Shared?.label(name) ?? name);
        words.append(el('strong', '', `${w.title} in ${label}`), note(w.words));
        return [words, button(`Open ${label}`, () => window.switchChannel(name), 'review-main')];
    }));
    /** A page learns a little after its start which channels are shared, and some come later. */
    let farKnown = new Set();
    function followFar() {
        const now = new Set(sharedNames());
        for (const name of now) if (!farKnown.has(name) && name !== activeChannel) farSoon(name);
        for (const name of farKnown) if (!now.has(name)) farSoon(name);
        farKnown = now;
    }

    const nameOf = rights => {
        const same = r => Object.keys(TICKS).every(k => !!rights[k] === !!r[k]) && rights.review === r.review;
        return Object.values(CHOICES).find(c => same(c[2]))?.[0] || 'Custom access';
    };
    const SYSTEM = CHOICES.system[0];
    /** Until when, in words. 0: until its owner ends it. */
    function untilText(until) {
        if (!until) return 'until ended';
        const at = new Date(until * 1000), today = at.toDateString() === new Date().toDateString();
        return 'until ' + at.toLocaleString([], { ...(today ? {} : { weekday: 'short', day: 'numeric', month: 'short' }), hour: '2-digit', minute: '2-digit' });
    }
    const levelOf = (rights, system) => system ? `${SYSTEM} · ${untilText(system.until)}` : nameOf(rights);
    /** The running full system access of this person to a member's copy, or null. */
    const systemOf = (origin, id, member) => origin === channel && data.workspaces.find(w => String(w.id) === String(id))?.copies.find(c => c.member === member)?.system || null;
    /** Who has it on this computer in the open channel: [{name, member, workspace, until, end}]. */
    const systemGrants = (origin, id, member) => origin !== channel ? [] : data.workspaces.flatMap(w => w.grants
        .filter(g => g.system && (id == null || String(w.id) === String(id)) && (member == null || g.member === member))
        .map(g => ({ name: g.name, member: g.member, workspace: w.name, until: g.system.until, end: e => endSystem(e, origin, w, g.member, g.name) })));
    const endSystem = (e, origin, w, member, who) => act(e, () => ask('/system-end', { channel: origin, workspace: w.id, member, side: who === 'you' ? 'held' : 'given' }),
        () => who !== 'you' && showToast(`${SYSTEM} ended for ${who}. The access from before is back. Programs already started can go on.`, 'success'));

    function sentence(who, what, r) {
        const can = [r.read && 'read', r.create && 'create', r.modify && 'change', r.delete && 'delete'].filter(Boolean);
        if (!can.length) return `${who} can’t do anything in ${what}. Select at least one.`;
        const list = can.length > 1 ? can.slice(0, -1).join(', ') + ' and ' + can.at(-1) : can[0];
        const writes = r.create || r.modify || r.delete;
        return `${who} can ${list} files in ${what}.` + (!writes ? ' Nothing can be changed.' : r.review === 'before' ? ' You accept each change before it is written.' : ' Changes are saved straight away.')
            + (writes && !r.delete ? ' Files can’t be deleted.' : '');
    }

    // --- The line above the message box: a request or a suggestion that waits for this person ---

    let shown = '';
    function bar() {
        const box = document.getElementById('workspace-asks'), lines = [];
        // The same questions stay as they are: a click on a button that is just being replaced would be lost.
        const now = JSON.stringify([channel, data.workspaces.filter(w => w.asks.length || w.requests.length || w.answers.length), [...far].filter(([name]) => name !== activeChannel), theirAsks(), theirChanges()]);
        if (now === shown) return window.SideLists?.draw();
        if (Press.wait(box, bar)) return;
        shown = now;
        for (const w of data.workspaces) {
            for (const a of w.asks) {
                const words = el('div', 'agent-request-words');
                words.append(el('strong', '', askTitle(a, w)), note(a.note || 'You choose what is allowed.'));
                lines.push([words, button('Choose access…', () => allow(w, a.member, a.name, w.grants.find(g => g.member === a.member), a.want), 'review-main'), button('Decline', e => act(e, () => a.want === 'system'
                    ? ask('/system-end', { channel, workspace: w.id, member: a.member, side: 'given' })  // what this person already has stays
                    : ask('/answer', { channel, workspace: w.id, member: a.member, rights: null })))]);
            }
            for (const r of w.requests) {
                const words = el('div', 'agent-request-words');
                words.append(el('strong', '', `${r.name} suggests a change to ${w.name}`), note(r.note || count(r.files)));
                lines.push([words, button('Look at it', () => suggestion(w, r), 'review-main')]);
            }
        }
        for (const a of theirAsks()) {  // the channel stays this one, whatever is opened meanwhile
            const key = activeChannel, w = { id: a.workspace, name: a.workspace_name, host: Shared.host(key), key }, words = el('div', 'agent-request-words');
            words.append(el('strong', '', `${a.name} wants to use the workspace ${w.name} of ${w.host}`), note(a.note || 'You choose what is allowed.'));
            lines.push([words, button('Choose access…', () => allow(w, a.member, a.name), 'review-main'),
                button('Decline', e => act(e, () => CoOwner.run(key, 'asks/answer', { workspace: w.id, member: a.member, rights: null })))]);
        }
        for (const r of theirChanges()) {
            const key = activeChannel, w = { id: r.workspace, name: r.workspace_name, host: Shared.host(key), key }, words = el('div', 'agent-request-words');
            words.append(el('strong', '', `${r.name} suggests a change to the workspace ${w.name} of ${w.host}`), note(r.note || count(r.files)));
            lines.push([words, button('Look at it', e => act(e, async () => {
                const full = await CoOwner.run(key, 'changes/look', { workspace: w.id, request: r.id });
                if (key === activeChannel) suggestion(w, { ...r, files: full.files });
            }), 'review-main')]);
        }
        for (const w of data.workspaces) for (const a of w.answers) {
            const what = `${a.owner}/${w.name}`, some = a.applied.length && a.applied.length < a.paths.length, words = el('div', 'agent-request-words'), few = list => list.slice(0, 3).join(', ') + (list.length > 3 ? ` and ${list.length - 3} more` : '');
            words.append(el('strong', '', a.undone ? `${a.owner} undid your change in ${what}` : some ? `${a.owner} accepted ${a.applied.length} of ${a.paths.length} files you sent to ${what}` : a.applied.length ? `${a.owner} accepted your change to ${what}` : `${a.owner} did not accept your change to ${what}`));
            if (a.reason) words.append(el('span', 'workspace-answer', `“${a.reason}”`));
            words.append(note(some ? `Not accepted: ${few(a.paths.filter(p => !a.applied.includes(p)))}. Accepted: ${few(a.applied)}.` : few(a.paths)));
            const seen = button('OK', e => act(e, () => ask('/seen', { channel, ref: a.ref })), a.again ? 'review-plain' : 'review-main');
            lines.push([words, ...(a.again ? [button('Edit again', e => act(e, () => editAgain(w, a)), 'review-main')] : []), seen]);
        }
        const others = farLines();
        lines.push(...others);
        box.replaceChildren(...lines.map(parts => { const line = el('div', 'agent-request'); line.append(...parts); return line; }));
        Busy.redrawn(box);
        box.dataset.answers = others.length || theirAsks().length || theirChanges().length || data.workspaces.some(w => w.asks.length || w.requests.length) ? '' : 'only';
        box.hidden = !lines.length;
        window.SideLists?.draw();
    }
    /** As co-owner of the host's computer: who waits for an answer to use a workspace there. Never this person's own request. */
    const theirAsks = () => (window.CoOwner?.now(activeChannel)?.asks || []).filter(a => a.member !== Shared.joinedMe(activeChannel));
    const theirChanges = () => (window.CoOwner?.now(activeChannel)?.changes || []).filter(r => r.member !== Shared.joinedMe(activeChannel));
    const note = text => { const e = el('span', '', text); e.title = text; return e; };
    const count = files => files.length === 1 ? '1 file' : `${files.length} files`;
    async function act(e, work, done) {
        try { await Busy.run(e?.currentTarget, 'Working…', async () => { await work(); done?.(); }, () => changed(activeChannel)); } catch (error) {
            showToast(error.message, 'error');
            changed(activeChannel);  // it may have been done all the same: no answer, or the person stopped waiting
        }
    }

    // --- In the Workspaces panel ---

    /** What belongs under one workspace: who may use this copy, and the other members' copies. */
    function rows(id) {
        const w = channel === activeChannel && data.workspaces.find(w => w.id === id), out = [];
        if (!w) return out;
        for (const grant of window.TerminalPair?.active(channel, w.id) || []) {
            if (grant.standing) continue;  // part of the full system access below
            const row = line(grant.name, 'Terminal access');
            row.append(TerminalPair.revoke(grant));
            out.push(row);
        }
        for (const g of w.grants) {
            const open = g.open > 0, row = line(g.name, levelOf(g, g.system));
            if (g.system) row.querySelector('.review-words').append(el('span', 'review-dim', `End access also stops agent work that ${g.name} ordered.`));
            if (g.system) row.append(button('End access', e => endSystem(e, channel, w, g.member, g.name)));
            if (open) row.append(button('See what changed', () => later(w, g.member, g.name)));
            row.append(button('Change…', () => allow(w, g.member, g.name, g)));
            if (!g.system) row.append(button('Remove access', e => act(e, () => ask('/answer', { channel, workspace: w.id, member: g.member, rights: null }), () => showToast(`${g.name} can’t use ${w.name} any more.`, 'success'))));
            out.push(row);
        }
        if (w.system_log) {
            const row = line(SYSTEM, 'What others did with it in this channel.');
            row.append(button('Show list', e => act(e, () => showLog(channel))));
            out.push(row);
        }
        for (const s of w.system_stops || []) {
            const said = {
                done: '',  // it ended by itself
                stopped: `@${s.agent} stopped working on ${s.name}’s message.`,
                stopping: `Stopping @${s.agent}…`,
                mixed: `Warning: @${s.agent} still works on ${s.name}’s message, together with a request of yours. Stopping it breaks off your request too.`,
            }[s.result] ?? `Warning: @${s.agent} may still work on ${s.name}’s message. Stop it in its window.`;
            if (!said) continue;
            const row = line(s.name, said);
            if (s.result === 'mixed') row.append(button('Stop it anyway', e => act(e, () => ask('/system-stop', { channel, grant: s.grant, number: s.number, agent: s.agent }))));
            out.push(row);
        }
        for (const c of w.copies) {
            const row = line(`${c.name}/${w.name}`, { removed: removedLabel(channel) + '. Ask for access.', waiting: `Waiting for ${c.name} to give permission.`, declined: `${c.name} denied access.`, moved: `${c.name} changed the folder. Ask for access to the new folder.`, allowed: c.rights && `Permission given: ${levelOf(c.rights, c.system)}${c.waiting ? ` · ${c.waiting} ${c.waiting === 1 ? 'change waits' : 'changes wait'} for ${c.name}` : ''}` }[c.state] || '');
            if (c.state === 'allowed' && c.rights?.read) row.append(button('Open files', () => files(w, c), 'review-main'));
            if (c.system) row.append(button('End access', e => endSystem(e, channel, w, c.member, 'you')));
            else if (window.TerminalPair) {
                const [grant] = TerminalPair.active(channel, w.id, c.member);
                if (!grant) row.append(TerminalPair.button(channel, w, c));
                else {
                    if (!(c.state === 'allowed' && c.rights?.read))
                        row.append(button('Open workspace', () => WorkspaceWindow.terminalOnly(w, c)));
                    row.append(button('End terminal access', () => grant.end()));
                }
            }
            if (w.linked && c.state === 'allowed' && c.rights?.review === 'full' && c.rights.read) {
                const origin = channel;
                row.append(button('Copy file…', () => copyFile(origin, w, c)),
                    button('Sync files…', () => syncFiles(origin, w, c)));
            }
            if (c.system_ask && !c.system) row.querySelector('.review-words').append(el('span', 'review-dim', c.system_ask === 'waiting'
                ? `Waiting for ${c.name} to give full system access.` : `You asked for full system access. ${c.name}’s app has not confirmed it yet; it may be closed or need an update.`));
            else if (c.state === 'allowed' && !c.system && c.terminal_host !== false)  // the first request is one button: the owner picks the level
                row.append(button('Ask for full system access', e => act(e, () => ask('/ask', { channel, workspace: w.id, owner: c.member, want: 'system' }), () => showToast(`${c.name} gets your request.`, 'success'))));
            if (canAsk(c.state)) row.append(button('Ask for access', e => act(e, () => ask('/ask', { channel, workspace: w.id, owner: c.member }), () => showToast(`${c.name} gets your request.`, 'success')), window.tagWorkspaces().some(t => String(t.id) === String(id) && t.linked) ? 'review-plain' : 'review-main'));
            out.push(row);
        }
        return out;
    }
    function line(title, text) {
        const row = el('div', 'workspace-use'), words = el('div', 'review-words');
        words.append(el('strong', '', title), ...(text ? [el('span', 'review-dim', text)] : []));
        row.append(words);
        return row;
    }

    function dialog(title, over) {
        const d = el('dialog', 'review-share'), h = el('h2', '', title);
        h.id = 'workspace-use-title';
        d.setAttribute('aria-labelledby', h.id);
        d.append(h);
        d.addEventListener('close', () => d.remove());
        (over || document.body).append(d);
        return d;
    }

    /** For the owner: what people with Full system access did in this channel, newest first. */
    async function showLog(name) {
        const { entries } = await ask('/system-log?channel=' + encodeURIComponent(name));
        const d = dialog(`Full system access in #${name}`), list = el('div', 'review-share-files'), foot = el('div', 'review-share-row');
        const when = at => new Date(at * 1000).toLocaleString(), until = text => text.replace(/^until (\d+)$/, (_, at) => `until ${when(at)}`);
        const titles = { given: `${SYSTEM} given`, ended: `${SYSTEM} ended`, order: 'order to an agent' };
        list.append(...entries.map(e => e.what === 'did' ? line(e.detail, when(e.at)) : line(`${e.name}: ${titles[e.what] || e.what}`, `${when(e.at)} · ${until(e.detail)}`)));
        if (!entries.length) list.append(el('p', 'review-dim', 'Nothing yet.'));
        foot.append(el('span', 'review-words'), button('Close', () => d.close()));
        d.append(list, foot);
        d.showModal();
    }

    function syncFiles(origin, w, c) {
        const existing = syncPanels.get(origin);
        if (existing) {
            existing.classList.remove('folded');
            existing.focus();
            return;
        }
        const d = dialog('Sync to ' + c.name + '/' + w.name);
        d.classList.add('sync-panel');
        syncPanels.set(origin, d);
        d.addEventListener('close', () => syncPanels.delete(origin));
        const base = {channel:origin, workspace:w.id, owner:c.member};
        const status = el('p', 'workspace-say'), list = el('div', 'sync-list');
        const tools = el('div', 'review-share-row'), actions = el('div', 'review-share-row');
        const go = button('Copy selected', copy, 'review-main');
        const refresh = button('Compare again', compare);
        const filter = el('input');
        filter.type = 'search';
        filter.placeholder = 'Filter files';
        filter.setAttribute('aria-label', filter.placeholder);
        let copying = false, stop = false, plan = [];
        const close = button('Cancel', () => {
            if (!copying) return d.close();
            stop = true;
            close.disabled = true;
            status.textContent = 'Stopping after this file…';
        });
        const fold = button('−', () => {
            const folded = d.classList.toggle('folded');
            fold.textContent = folded ? '+' : '−';
            fold.setAttribute('aria-label', folded ? 'Expand sync' : 'Minimise sync');
        }, 'sync-fold');
        fold.setAttribute('aria-label', 'Minimise sync');
        d.querySelector('h2').prepend(fold);
        d.addEventListener('cancel', e => {
            if (copying) { e.preventDefault(); close.click(); }
        });
        status.setAttribute('role', 'status');
        function select(checked) {
            if (copying) return;
            for (const x of plan) if (!x.row.hidden) x.box.checked = checked;
            update();
        }
        filter.oninput = () => {
            for (const x of plan) x.row.hidden = !x.item.path.toLowerCase().includes(filter.value.toLowerCase());
        };
        tools.append(filter, button('Select visible', () => select(true)), button('Clear visible', () => select(false)));
        actions.append(close, refresh, go);
        d.append(el('p', 'review-dim', 'Copies new and changed files from your folder. Removes nothing. Excludes Git metadata, ignored and protected files, links and files over 32 MiB.'), tools, list, status, actions);
        d.show();
        function update() {
            const selected = plan.filter(x => x.box.checked);
            const bytes = selected.reduce((n, x) => n + x.item.size, 0);
            go.textContent = 'Copy ' + selected.length + ' selected';
            go.disabled = !selected.length;
            status.textContent = selected.length + ' selected · ' + bytes.toLocaleString() + ' bytes';
        }
        async function copy() {
            if (copying || go.disabled || origin !== activeChannel) return;
            copying = go.disabled = refresh.disabled = true;
            stop = false;
            close.textContent = 'Stop';
            tools.hidden = true;
            const selected = plan.filter(x => x.box.checked);
            for (const x of plan) { x.box.disabled = true; x.row.hidden = !x.box.checked; }
            let done = 0, failed = 0;
            for (const {item, row} of selected) {
                if (stop || !d.open) break;
                status.textContent = 'Copying ' + (done + failed + 1) + ' of ' + selected.length + ' · ' + item.path;
                try {
                    const r = await ask('/copy', {...base, path:item.path, source:item.source, destination:item.destination});
                    if (!r.matched) throw Error('Files changed. Compare again.');
                    row.textContent = 'Verified · ' + item.path;
                    done++;
                } catch (err) {
                    row.textContent = 'Not copied · ' + item.path + ' · ' + err.message;
                    failed++;
                }
            }
            copying = close.disabled = refresh.disabled = false;
            close.textContent = 'Done';
            go.hidden = true;
            if (stop || failed) {
                status.textContent = (stop ? 'Stopped. ' : '') + done + ' verified · ' + failed + ' failed · ' +
                    (selected.length - done - failed) + ' remaining. Compare again to continue.';
                return;
            }
            await compare();
        }
        async function compare() {
            if (copying || refresh.disabled) return;
            refresh.disabled = go.disabled = go.hidden = tools.hidden = true;
            plan = [];
            filter.value = '';
            list.replaceChildren();
            status.textContent = 'Comparing folders…';
            try {
                const r = await ask('/copy', {...base, compare_all:true});
                if (!d.open) return;
                for (const item of r.changed) {
                    const row = el('label'), box = el('input');
                    box.type = 'checkbox';
                    box.checked = true;
                    box.onchange = update;
                    row.append(box, el('span', '', (item.destination ? 'Replace · ' : 'Add · ') + item.path));
                    list.append(row);
                    plan.push({item, row, box});
                }
                for (const path of r.skipped) list.append(el('p', '', 'Could not verify · ' + path));
                if (plan.length) {
                    tools.hidden = go.hidden = false;
                    update();
                } else {
                    status.textContent = '0 changed · ' + r.same + ' identical · ' + r.skipped.length + ' skipped';
                    close.textContent = 'Done';
                }
            } catch (err) {
                status.textContent = err.message;
            } finally {
                refresh.disabled = false;
            }
        }
        compare();
    }

    function copyFile(origin, w, c) {
        const d = dialog('Copy file to ' + c.name + '/' + w.name);
        const label = el('label', 'copy-path', 'File in your copy of ' + w.name);
        const field = el('input'), status = el('p', 'workspace-say'), actions = el('div', 'review-share-row');
        field.placeholder = 'src/example.ts';
        field.autocomplete = 'off';
        label.append(field);
        status.setAttribute('role', 'status');
        const close = button('Cancel', () => d.close());
        const go = button('Compare', submit, 'review-main');
        let preview;
        function reset() {
            preview = null;
            go.textContent = 'Compare';
            go.disabled = !field.value;
            status.textContent = 'Copy one file up to 32 MiB to the same path. Other files stay unchanged.';
        }
        async function submit() {
            if (go.disabled) return;
            const copying = !!preview;
            field.disabled = go.disabled = true;
            close.disabled = copying;
            status.textContent = copying ? 'Copying and verifying…' : 'Comparing files…';
            try {
                const result = await ask('/copy', { channel: origin, workspace: w.id, owner: c.member,
                    path: field.value, ...preview });
                if (!d.open) return;
                if (result.matched) {
                    status.textContent = copying ? 'Copied and verified. Both files match.' : 'Both files already match.';
                    close.textContent = 'Done';
                    go.hidden = true;
                    return;
                }
                preview = { source: result.source, destination: result.destination };
                go.textContent = result.destination ? 'Replace file' : 'Copy file';
                status.textContent = result.size.toLocaleString() + ' bytes · ' + (result.destination
                    ? 'The destination differs. Replace it with your copy?' : 'The destination has no file at this path.');
            } catch (error) {
                reset();
                status.textContent = error.message;
            } finally {
                field.disabled = close.disabled = false;
                go.disabled = !field.value;
            }
        }
        d.oncancel = e => { if (close.disabled) e.preventDefault(); };
        field.oninput = () => { go.hidden = false; close.textContent = 'Cancel'; reset(); };
        field.onkeydown = e => { if (e.key === 'Enter' && !preview) { e.preventDefault(); submit(); } };
        actions.append(close, go);
        d.append(label, status, actions);
        reset();
        d.showModal();
        field.focus();
    }

    // --- The owner chooses what is allowed ---

    /** Its terminal is a direct connection, which needs one of the two as the host of the channel. */
    const systemPossible = member => member === 'owner' || !window.Shared?.is(channel);

    function allow(w, member, name, now, want = '') {
        const d = dialog(`What may ${name} do in ${w.name}?`), list = el('div', 'review-share-files'), say = el('p', 'workspace-say'), wrong = el('p', 'review-warn-text');
        const radios = {}, ticks = {};
        wrong.setAttribute('role', 'status');
        say.setAttribute('aria-live', 'polite');
        for (const [key, [title, words]] of Object.entries(CHOICES)) {
            if (key === 'system' && w.host) {
                list.append(el('p', 'review-dim', `${SYSTEM}: only ${w.host} can give it.`));
                continue;
            }
            if (key === 'system' && !systemPossible(member)) {
                list.append(el('p', 'review-dim', `${SYSTEM}: only available with the person who hosts this channel.`));
                continue;
            }
            const row = el('label', 'review-share-file'), box = radios[key] = el('input'), texts = el('span');
            box.type = 'radio';
            box.name = 'workspace-access';
            box.onchange = () => { for (const k in ticks) ticks[k].checked = !!CHOICES[key][2][k]; before.checked = CHOICES[key][2].review === 'before'; update(); };
            texts.append(el('span', 'review-item-title', title), el('span', 'review-dim workspace-why', words));
            row.append(box, texts);
            list.append(row);
        }
        const more = el('details', 'workspace-more'), before = el('input'), extra = el('input');
        more.append(el('summary', '', 'Customize'));
        const tick = (box, text) => { const row = el('label', 'review-share-file'); box.type = 'checkbox'; box.onchange = () => { pick(); update(); }; row.append(box, el('span', '', text)); more.append(row); };
        for (const k in TICKS) tick(ticks[k] = el('input'), TICKS[k]);
        tick(before, `Ask ${w.host || 'me'} before every change`);
        const label = el('label', 'workspace-extra', 'Hidden files to open anyway, for example .env.example');
        label.append(extra);
        more.append(label);
        const warn = el('label', 'workspace-danger'), sure = el('input');
        sure.type = 'checkbox';
        sure.onchange = () => update();
        warn.append(sure, el('span', '', `I trust ${name}. ${name} and ${name}’s agents can change and delete any file in ${w.name} without asking ${w.host || 'me'}.`));
        // Full system access: how long, and what it means. Nothing of it is chosen for the owner.
        const times = el('div', 'workspace-system'), length = el('label', 'workspace-extra', 'Length in minutes'), forever = el('label', 'review-share-file'), always = el('input');
        const field = Object.assign(el('input'), { type: 'number', min: '1', max: '1440', step: '1', required: true, value: '15' });
        length.append(field);
        always.type = 'checkbox';
        always.onchange = field.oninput = () => update();
        forever.append(always, el('span', '', 'Until I end it'));
        times.append(length, forever);
        const system = () => !!radios.system?.checked;
        const minutes = () => always.checked ? 0 : field.valueAsNumber;
        const trust = warn.querySelector('span'), plain = trust.textContent;
        const rights = () => {
            const r = { review: before.checked ? 'before' : 'end', exceptions: extra.value.split(',').map(p => p.trim()).filter(Boolean) };
            for (const k in ticks) r[k] = ticks[k].checked;
            if (r.review === 'end' && Object.keys(TICKS).every(k => r[k])) r.review = 'full';
            return r;
        };
        function pick() {
            const name = nameOf(rights());
            for (const k in radios) radios[k].checked = CHOICES[k][0] === name;  // never the last one: it is only chosen by hand
        }
        function update() {
            field.disabled = always.checked;  // first: a disabled field counts as valid
            const r = rights(), all = system(), good = always.checked || field.checkValidity();
            if (all !== update.all) { sure.checked = false; update.all = all; }  // a tick for one level never counts for the other
            times.hidden = !all;
            more.hidden = all;
            d.querySelector('h2').textContent = all ? `What may ${name} do on this computer?` : `What may ${name} do in ${w.name}?`;
            say.replaceChildren(...(all ? [
                el('span', '', `${name} can use this computer like you, ${always.checked ? 'until you end it' : good ? untilText(Date.now() / 1000 + minutes() * 60) : 'for the time you choose'}. Only ${name} and only from this channel, but in every workspace you share here. Not ${name}’s agents.`),
                ...[`Read, change and delete everything your account can reach, also your personal files and saved passwords and keys (Git, SSH, browser).`,
                    `Open a terminal at any time and run any program as you.`,
                    `Give orders to your WingsDesk agents. An agent with full access does not ask you first.`,
                    `End access stops this at once, also agent work that ${name} ordered. It does not undo changes or stop programs already started, and ${name} could change this computer so that they keep access.`].map(t => el('span', 'workspace-system-point', t)),
            ] : [sentence(name, w.name, r) + (r.read ? ` What ${name}’s agents read can go to their AI service.` : '')]));
            trust.textContent = all ? `I trust ${name} with everything on this computer.` : plain;
            warn.hidden = r.review !== 'full';
            ok.disabled = !Object.keys(TICKS).some(k => r[k]) || !warn.hidden && !sure.checked || all && !good;
        }
        const ok = button(now && !want ? 'Save' : 'Allow', async () => {
            if (system() && !always.checked && !field.reportValidity()) return update();
            ok.disabled = true;
            try {
                await Busy.wait('Saving permissions…', w.host ? CoOwner.run(w.key, 'asks/answer', { workspace: w.id, member, rights: rights(), ack_full: sure.checked }) : ask('/answer', { channel, workspace: w.id, member, rights: rights(), ack_full: sure.checked,
                    ...(system() && { system: { minutes: minutes() }, ack_system: sure.checked }) }));
                d.close();
                showToast(`${name} can use ${w.name}: ${system() ? SYSTEM : nameOf(rights())}.`, 'success');
                changed(activeChannel);
            } catch (e) { wrong.textContent = e.message; update(); }
        }, 'review-main');
        const foot = el('div', 'review-share-row');
        foot.append(el('span', 'review-words'), button('Cancel', () => d.close()), ok);
        d.append(list, more, times, say, warn, wrong, foot);
        d.classList.add('workspace-allow');
        const start = now && Object.keys(TICKS).some(k => now[k]) ? now : CHOICES.suggest[2];
        for (const k in ticks) ticks[k].checked = !!start[k];
        before.checked = start.review === 'before';
        extra.value = (start.exceptions || []).join(', ');
        pick();
        if ((now?.system || want === 'system') && radios.system) {
            for (const k in radios) radios[k].checked = k === 'system';
            for (const k in ticks) ticks[k].checked = true;
            before.checked = false;
            if (now?.system) { always.checked = !now.system.until; if (now.system.until) field.value = Math.min(1440, Math.max(1, Math.round((now.system.until - Date.now() / 1000) / 60))); }
        }
        update();
        d.showModal();
        if (system()) foot.querySelector('button').focus();  // Cancel: Enter gives nothing away
    }

    // --- One window for a suggestion, and for everything that was changed since the last look ---

    function look(w, name, files, title, words, action, why = '') {
        const steps = files.map(f => ({ title: f.path.split('/').at(-1), note: f.note || why || 'No explanation was given.', path: f.path, agent: f.agent || name, state: 'matched', rows: (f.edits || []).map(e => e.row) }));
        Reviews.display({ id: '', title, problem: '', fix: words, agent: files.find(f => f.agent)?.agent || name, created: Date.now() / 1000, tests: [], questions: [], outdated: false, truncated: false, steps,
            files: files.map(f => ({ ...f, edits: (f.edits || []).map(e => ({ ...e, explained: true })) })) },
        { file: async path => ({ ...files.find(f => f.path === path), steps: steps.filter(s => s.path === path) }), main: true, shared: true, action, note: `From ${name}${files.find(f => f.agent) ? `’s agent @${files.find(f => f.agent).agent}` : ''}, for ${w.host ? `${w.host}’s` : 'your'} copy of ${w.name}.` });
    }
    function choose(files, title, words, yes, no, send, reason, trust) {
        const d = dialog(title, document.querySelector('.review-dialog')), list = el('div', 'review-share-files'), wrong = el('p', 'review-warn-text'), why = el('input'), always = el('input');
        wrong.setAttribute('role', 'status');
        const boxes = files.map(f => {
            const row = el('label', 'review-share-file'), box = el('input');
            box.type = 'checkbox';
            box.value = f.path;
            box.checked = true;
            box.onchange = update;
            row.append(box, el('span', 'review-item-title', f.path), el('span', 'review-dim', { added: 'new', deleted: 'deleted' }[f.status] || 'changed'));
            list.append(row);
            return box;
        });
        const ok = button('', async () => {
            const locked = [...boxes, why, none, always];  // what is being sent must not change meanwhile
            wrong.textContent = '';
            try {
                await Busy.run(ok, 'Sending your answer…', async () => {
                    locked.forEach(b => { b.disabled = true; });
                    await send(boxes.filter(b => b.checked).map(b => b.value), boxes.filter(b => !b.checked).map(b => b.value), why.value, always.checked);
                });
                d.close();
                document.querySelector('.review-dialog')?.close();
                changed(activeChannel);
            } catch (e) { wrong.textContent = e.message; } finally { locked.forEach(b => { b.disabled = false; }); update(); }
        }, 'review-main');
        function update() {
            const on = boxes.filter(b => b.checked).length;
            if (reason) none.hidden = !on;
            always.disabled = !on;
            if (!on) always.checked = false;
            ok.textContent = on === boxes.length ? yes : on ? `${yes.split(' ')[0]} ${on}, ${no.toLowerCase()} ${boxes.length - on}` : `${no} all`;
        }
        const foot = el('div', 'review-share-row');
        // Declining needs no unticking first.
        const none = button(`${no} all`, () => { boxes.forEach(b => { b.checked = false; }); update(); ok.click(); });
        foot.append(el('span', 'review-words'), button('Cancel', () => d.close()), ...(reason ? [none] : []), ok);
        d.append(el('p', '', words), list);
        if (reason) {
            const label = el('label', 'workspace-extra', typeof reason === 'string' ? reason : 'Your answer, for example what is missing (optional)');
            why.maxLength = 1000;
            label.append(why);
            d.append(label);
        }
        if (trust) {
            const label = el('label', 'review-share-file workspace-always'), texts = el('span');
            always.type = 'checkbox';
            texts.append(el('span', 'review-item-title', `Don’t ask me again for ${trust.name} in ${trust.w.name}`),
                el('span', 'review-dim workspace-why', `${trust.name} and the agents that work for ${trust.name} can then create and change files in this workspace straight away, also by hand. You can look at it later, and bring back an earlier text in the file’s Versions. Deleting a file still asks you. To stop it, open Workspaces and click Change… beside ${trust.name}.`));
            label.append(always, texts);
            d.append(label);
        }
        d.append(wrong, foot);
        update();
        d.showModal();
        ok.focus();
    }
    function suggestion(w, r) {
        look(w, r.name, r.files, r.note || `A change to ${w.name}`, `${r.name} suggests this. Nothing is written yet.`, ['Accept or decline…', () =>
            choose(r.files, 'Accept this change?', `The selected files are written to ${w.host ? `${w.host}’s` : 'your'} folder. The others stay as they are.`, 'Accept all', 'Decline',
                (on, off, reason, always) => w.host ? CoOwner.run(w.key, 'changes/decide', { workspace: w.id, request: r.id, paths: on, reason }) : ask('/decide', { channel, workspace: w.id, request: r.id, paths: on, reason, always }), true, !w.host && r.files.every(f => f.status !== 'deleted') && { w, name: r.name })], r.note);
    }
    async function later(w, member, name) {
        let r;
        try { r = await Busy.wait('Loading review…', ask('/review', { channel, workspace: w.id, member })); } catch (e) { showToast(e.message, 'error'); return; }
        if (!r.files.length) { showToast('Nothing is left to review.'); changed(activeChannel); return; }
        // Looked at is enough: who may write, writes. An earlier text is in the file's Versions.
        look(w, name, r.files, `What ${name} changed in ${w.name}`, 'These changes are in your folder. An earlier text is in the file’s Versions.', ['Seen', async () => {
            try {
                await ask('/close', { channel, workspace: w.id, member, keep: r.files.map(f => f.path), undo: [], revision: r.revision, reason: '' });
                document.querySelector('.review-dialog')?.close();
                changed(activeChannel);
            } catch (e) { showToast(e.message, 'error'); }
        }]);
    }

    /** From a grey line in the chat to the suggestion or the changes it tells about. */
    async function fromLine(name, who, written) {
        if (!current()) await load();  // clicked before this channel's requests and grants came (a reload)
        const w = channel === activeChannel && data.workspaces.find(x => x.name === name);
        const request = w && w.requests.find(r => r.name === who), grant = w && w.grants.find(g => g.name === who && g.open);
        if (!written && request) return suggestion(w, request);
        if (written && grant) return later(w, grant.member, who);
        showToast(written ? 'Nothing is left to review.' : 'This is answered already.');
    }

    // --- The files of a workspace (workspace-window.js) ---

    const canAsk = state => ['none', 'declined', 'moved', 'removed'].includes(state);
    const removedLabel = origin => 'Access removed from #' + (window.Shared?.label(origin) ?? origin);
    const kit = { canAsk, removedLabel, ask, loadEditor, textBox, badName, nameOf, dialog, sentence: (who, what, r, c) => c.own ? 'This folder is on your computer.' : sentence(who, what, r).replace(/ You accept.*?written\./, ` ${c.name} accepts each change before it is written.`) };
    const files = (w, c, how) => WorkspaceWindow.open(w, c, kit, how);
    /** The own copy, in every channel. Others who may edit write in the same text. */
    const own = (w, how) => files(w, { member: 'me', name: username, own: true }, how);
    /** From the left panel: opens the files of one's own ('me') or of a member's copy. False if its card is needed first: there is
     * no folder or no permission yet, or somebody waits for an answer, which is given on the card. */
    function enter(id, member, otherwise) {
        if (!current() && otherwise) {
            // Clicked before this channel's copies and permissions came (just after a start or a reload): the row was drawn
            // without them. Decide once they are here, so that the click still opens the files, or else the card.
            const where = activeChannel;
            load().then(() => { if (where === activeChannel && !enterNow(id, member)) otherwise(); });
            return true;
        }
        if (enterNow(id, member)) return true;
        if (!otherwise || !shared() || member === 'me' && window.tagWorkspaces().find(w => String(w.id) === id)?.linked) return false;
        // No permission is known. It can have been given a moment ago: asked once, but a slow host must not hold up the card.
        const where = activeChannel;
        Promise.race([load(), new Promise(done => setTimeout(done, 1000))]).then(() => { if (where === activeChannel && !enterNow(id, member)) otherwise(); });
        return true;
    }
    function enterNow(id, member) {
        const w = window.tagWorkspaces().find(w => String(w.id) === id);  // as it is now: the row may be older than its folder
        if (!w) return false;
        const all = holders(w.id);
        // A row drawn before the copies were known names the workspace only: with no own folder, it was its one copy.
        if (member === 'me' && !w.linked && all.length === 1) member = all[0].member;
        const c = member !== 'me' && all.find(c => c.member === member);
        if (c && !(c.state === 'allowed' && c.rights?.read) && window.TerminalPair?.active(activeChannel, w.id, member).length) {
            WorkspaceWindow.terminalOnly(w, c);
            return true;
        }
        if (member === 'me' ? !w.linked || waiting(w.id) : c?.state !== 'allowed' || !c.rights?.read) return false;
        if (member === 'me') own(w); else files(w, c);
        return true;
    }
    /** The file a grey line is about: {path, open()}, or null for who may not see it. Asked once for each. */
    const marked = new Map();
    async function fileOf(owner, name, mark, where, view = 'Versions') {
        if (where !== activeChannel) return null;
        if (!current()) await load();
        if (where !== activeChannel) return null;
        const mine = owner === (window.Shared?.me(where) || username);
        const w = shared() ? data.workspaces.find(x => x.name === name)
            : window.tagWorkspaces?.().find(x => x.linked && x.name === name);
        const c = mine ? { member: 'me', name: username, own: true } : w?.copies?.find(x => x.name === owner);
        if (!w || !mine && (c?.state !== 'allowed' || !c.rights?.read)) return null;
        const key = `${where}|${w.id}|${c.member}|${mark}`;
        if (!marked.has(key)) marked.set(key, ask('/live/files', { channel: where, workspace: w.id, owner: c.member, mark })
            .then(r => r.files[0]?.path || null, () => { marked.delete(key); return null; }));
        const path = await marked.get(key);
        return where === activeChannel && path && { path, open: () => files(w, c, { path, view }) };
    }
    /** A change that was not accepted, opened with the text that was sent. */
    async function editAgain(w, a) {
        const c = data.workspaces.find(x => x.id === w.id)?.copies.find(x => x.member === a.member);
        if (c?.state !== 'allowed') throw new Error(`You need ${a.owner}’s permission first.`);
        const { files: sent } = await ask('/again', { channel, ref: a.ref });
        await files(w, c, { draft: { files: sent, ref: a.ref, reason: a.reason } });
    }

    /** How many requests and suggestions for this workspace wait for this person. */
    const waiting = id => { const w = channel === activeChannel && data.workspaces.find(w => String(w.id) === String(id)); return w ? w.asks.length + w.requests.length : 0; };
    /** The other members' copies, for the left panel: whose it is, and in small letters how far this person is with it. */
    const holders = id => channel === activeChannel && data.workspaces.find(w => String(w.id) === String(id))?.copies || [];
    const copies = id => (channel === activeChannel && data.workspaces.find(w => String(w.id) === String(id))?.copies || []).map(c => ({
        owner: c.name, member: c.member, note: { removed: removedLabel(channel), waiting: `Waiting for ${c.name}`, declined: `${c.name} denied access`, moved: 'Folder changed. Ask for access', allowed: c.rights ? levelOf(c.rights, c.system) : '' }[c.state] ?? 'Ask for access' }));
    /** After a start the page learns a little later which channels are shared. */
    function follow() {
        followFar();
        if (asked === `${activeChannel}|${!!shared()}`) return;
        if (window.Shared?.status(activeChannel) === 'removed') {
            window.Tags?.known(activeChannel, []);
            window.Tags?.forget();
            load();  // invalidate pending answers even if the workspace page is open
        } else changed(activeChannel);
    }
    /** Connected again: what the others did meanwhile. */
    let first = true;
    /** At every connection. The first one comes with the page, which has just read everything. */
    function refresh() {
        if (first) { first = false; return; }
        asked = '';
        must = true;  // the connection was away: what was told meanwhile is not known
        came(activeChannel, 0);
        for (const name of sharedNames()) if (name !== activeChannel) farSoon(name);
    }
    window.WorkspaceUse = { systemOf, systemGrants, own, enter, fileOf, fromLine, load, rows, changed, waiting, waits, holders, copies, follow, refresh };
    Hub.on('co_owner', bar);
    Hub.on('workspace_access', e => {
        const channels = e.channels || [e.channel];
        if (channels.includes(activeChannel)) {
            clearTimeout(soon);
            if (closed()) Tags.load(activeChannel);
            changed(activeChannel, true);
        }
        let elsewhere = false;
        for (const name of channels) {
            if (name === activeChannel) continue;
            elsewhere = true;
            if (e.removed) {
                batch?.delete(name);
                etags.delete(name);
                keepFar(name, []);
            }
            farSoon(name);
        }
        if (elsewhere && !closed()) window.Workspaces?.far();
    });
    Hub.on('workspaces', e => {
        const channels = e.channels || [e.channel];
        let elsewhere = false;
        for (const name of channels) {
            if (name === activeChannel) continue;
            elsewhere = true;
            farSoon(name);
        }
        if (channels.includes(activeChannel)) came(activeChannel);
        else if (elsewhere && !closed()) window.Workspaces?.far();
    });
    Hub.on('channel_work', e => { if (shared()) came(e.channel, closed() ? 1000 : 250); });  // also with the page closed: the left list shows them
})();
