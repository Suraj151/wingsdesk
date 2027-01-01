// # tags: workspaces, jobs, rules and channels in one list beside the message box, then reviews, results and commits.
// Files and folders come only after a workspace and are written like a path: #online-shop/src/cart.py.
// Picked tags carry an ID. Typed skills and explicit #owner/workspace names resolve against the current channel.
(function () {
    'use strict';
    const KINDS = { workspace: 'Workspace', job: 'Job', rule: 'Rule', skill: 'Skill', channel: 'Channel', review: 'Review', result: 'Result', commit: 'Commit', folder: 'Folder', file: 'File' };
    const most = kind => ['review', 'result', 'commit'].includes(kind) ? 3 : 8;  // the list shows the kinds in the order above
    let workspaces = [], loaded = null;
    let query = '', files = false;
    let shown = [], at = -1, start = -1, closedAt = -1;  // closedAt: Escape keeps the list closed for that word
    let picked = [];  // {type, id, name, label}: what was picked for the message being written

    const $ = id => document.getElementById(id);
    let other = null;  // a dialog with a message of its own borrows the list
    const box = () => other || $('input');
    /** The list works for this text field, right below it, until the returned function gives it back. */
    function borrow(field, refs) {
        const menu = $('tag-menu'), home = menu.parentNode, next = menu.nextSibling, mine = picked;
        hide();
        other = field;
        picked = (refs || []).map(r => ({ ...r }));
        closedAt = -1;
        field.after(menu);
        const lifetime = new AbortController(), options = { signal: lifetime.signal };
        field.addEventListener('input', update, options);
        // Not at once: the dialog gets smaller, and the button being clicked would move away from the mouse.
        field.addEventListener('blur', () => setTimeout(() => { if (other === field && document.activeElement !== field) hide(); }, 250), options);
        let closedList = 0;
        field.addEventListener('keydown', e => {
            if (!key(e)) return;
            e.stopPropagation();
            if (e.key === 'Escape') closedList = performance.now();
        }, options);
        // The same Escape must not close the dialog as well.
        field.closest('dialog')?.addEventListener('cancel', e => { if (performance.now() - closedList < 300) e.preventDefault(); }, options);
        return () => {
            lifetime.abort();
            if (other !== field) return;
            home.insertBefore(menu, next);  // first: the dialog may be out of the page already, with the list in it
            hide();
            other = null;
            picked = mine;
        };
    }
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    /** A short name without spaces, to stand in the text. */
    const base = path => path.split('/').pop();
    const word = name => name.trim().replace(/\s+/g, '-').replace(/[^\p{L}\p{N}_-]/gu, '').replace(/^[-\d]+(?=\p{L})/u, '').slice(0, 40).replace(/-+$/, '');

    const pathLabel = t => { const l = word(base(t.name).replace(/\./g, '-')); return /^\p{L}/u.test(l) ? l : `${t.type}-${l || 'x'}`; };

    let turns = 0;
    /** The Workspaces page has just asked for the same list. */
    function known(channel, list) {
        if (channel !== activeChannel) return;
        ++turns;
        Again.done('tags');
        loaded = channel;
        workspaces = list;
        window.FirstSteps?.draw();
        window.SideLists?.draw();
    }
    async function load(channel = activeChannel) {
        const turn = ++turns;  // an older answer must not replace a newer one
        if (loaded !== channel) workspaces = [];
        loaded = channel;
        let found = null, wrong = {};  // the host of a shared channel may be starting: ask again, more and more rarely
        try {
            const r = await fetch('/api/workspaces?channel=' + encodeURIComponent(channel), { headers: { 'X-Session-Token': SESSION_TOKEN }, cache: 'no-store' });
            if (r.ok) found = (await r.json()).workspaces || [];
            wrong = r.ok ? null : Again.failed(r, '');
        } catch { /* the other kinds still work */ }
        if (turn !== turns) return;
        if (wrong && LastRead.passing(wrong)) Again.later('tags', wrong, () => { if (turn === turns && channel === activeChannel) load(channel); });
        else Again.done('tags');
        workspaces = found || workspaces;  // no answer: what was known stays in sight
        window.FirstSteps?.draw();
        window.SideLists?.draw();
        update();  // a # typed before the list arrived opens it now
    }

    // Commits, reviews, results and the files of one workspace are looked up on the server while the person types.
    let more = [], exact = null, moreFor = '', lookOwner = '', timer = 0, lookup = 0;
    let pending = null, sendWhenReady = null;  // the path being looked up {input, text, end: where it ends}, and the message that waits for it
    /** The message that waits still stands there. */
    const stands = send => send.input.isConnected && send.input.value === send.text;
    /** The person goes on in the field of the waiting message, so the waiting is over. In another field it stays: then the page still says that nothing was sent. */
    const goOn = () => { if (sendWhenReady?.input === box()) sendWhenReady = null; };
    let problem = '', busy = false, asked = 0, told = false, done = '';  // of the list of files; done: a path that was picked, so its list stays closed
    /** A permission was given, changed or taken back: what was listed or is still on its way belongs to the old one. */
    function forget() {
        if (!moreFor || moreFor.split('\n')[1] === '') {
            if (document.activeElement === box()) update();
            return;
        }
        ++lookup;
        clearTimeout(timer);
        [more, exact, moreFor, pending, sendWhenReady, busy, problem] = [[], null, '', null, null, false, ''];
        if (document.activeElement === box()) update();
    }
    function look(q, space = '', owner = '') {
        const want = activeChannel + '\n' + space + '\n' + q;
        const here = { input: box(), text: box().value, end: box().selectionStart };
        if (want === moreFor && owner === lookOwner) {
            if (pending) pending = here;
            return;
        }
        if (owner !== lookOwner) {
            moreFor = '';
            more = [];
            exact = null;
        }
        lookOwner = owner;
        problem = '';
        busy = !!space;
        asked = performance.now();
        const ticket = ++lookup;
        pending = space && q && !shared() ? here : null;
        goOn();
        if (!moreFor.startsWith(activeChannel + '\n' + space + '\n')) more = [];
        moreFor = want;
        clearTimeout(timer);
        timer = setTimeout(async () => {
            const channel = activeChannel;
            let found = [], whole = null, said = '';
            const slow = setTimeout(() => { if (ticket === lookup && space) update(); }, 200);  // says that it is looking
            try {
                if (window.Shared?.is(channel) && !space) found = window.TeamWork?.commits(q) || [];
                else {
                    const r = await fetch(`/api/tags?channel=${encodeURIComponent(channel)}&q=${encodeURIComponent(q)}&workspace=${encodeURIComponent(space)}&owner=${encodeURIComponent(owner)}`, { headers: { 'X-Session-Token': SESSION_TOKEN }, cache: 'no-store' });
                    const answer = await r.json();
                    if (r.ok) ({ tags: found, exact: whole = null } = answer);
                    else said = typeof answer.detail === 'string' ? answer.detail : 'The files can’t be listed now.';
                }
            } catch { said = 'The files can’t be listed now.'; }  // the other kinds still work
            clearTimeout(slow);
            if (ticket !== lookup || channel !== activeChannel) return;
            [problem, busy] = [said, false];
            const send = sendWhenReady;
            pending = sendWhenReady = null;
            more = found;
            exact = whole && { ...whole, space, q };
            const input = box();
            const unchanged = send?.input === input && channel === activeChannel && document.activeElement === input &&
                stands(send) && input.selectionStart === send.end && input.selectionEnd === send.end;
            update();
            // A slow answer must never send a message after the user has moved on.
            const inTime = unchanged && performance.now() - send.time < 1000;
            if (inTime && whole && input.value !== send.text) send.go();  // words after the path: update() has just made the tag
            else if (inTime && whole?.used === q.length && shown.length && String(files?.id) === space) {
                put(exact, send.end);
                send.go();
            } else if (send && stands(send)) showToast(`Check the path and ${send.again}.`);
        }, 120);
    }

    // A shared ID names the project. The owner distinguishes its copies without granting access.
    const myName = () => window.Shared?.me(activeChannel) || username;
    function workspaceRows() {
        return workspaces.flatMap(w => {
            const row = { type: 'workspace', id: String(w.id), name: w.name };
            if (!shared()) return [row];
            const owners = (window.WorkspaceUse?.holders(w.id) || []).map(c => c.name);
            if (w.linked) owners.unshift(myName());
            return owners.length ? owners.map(owner => ({
                ...row, owner, label: owner + '/' + word(w.name), shows: owner + '/' + w.name,
            })) : [row];
        });
    }

    function all() {
        const shared = window.Shared?.is(activeChannel) || window.Shared?.host();
        const list = [...workspaceRows(), ...more];
        for (const j of window.channelJobs?.() || []) list.push({ type: 'job', id: String(j.id), name: j.title });
        for (const r of window.channelRules?.() || []) list.push({ type: 'rule', id: String(r.id), name: r.text });
        if (!shared) {  // skills are for private channels in this version
            for (const s of window.channelSkills?.() || []) list.push({ type: 'skill', id: s.uid, name: s.name, shows: `${s.name}: ${s.description}` });
        }
        if (!shared) {  // the names of this person's other channels are nobody else's business
            for (const c of (window.channelList || []).filter(c => !window.Shared?.is(c))) list.push({ type: 'channel', id: c, name: c });
        }
        return list.map(t => {
            if (t.label) return t;
            const short = ['rule', 'commit', 'result', 'review'].includes(t.type);
            const name = short ? t.name.split(/\s+/).slice(0, 5).join(' ') : t.name;
            return { ...t, label: ['file', 'folder'].includes(t.type) ? pathLabel(t) : word(name) };
        }).filter(t => t.label);
    }

    /** Only the list. An Enter that waits for the answer stays: the list also goes when it is drawn again without rows. */
    function hide() {
        told = false;
        $('tag-menu').classList.add('hidden');
        shown = [];
        at = -1;
        box().removeAttribute('aria-activedescendant');
    }

    // Never send a discussion path as plain text while the owner checks access.
    const discussion = /#([\p{L}\p{N}_-]+) ?\/([^#\n]+?) ?#discussion\b/iu;
    const resolving = new WeakMap();
    function ready(input) {
        if (!discussion.test(input.value)) return true;
        resolveDiscussion(input);
        showToast('Check the discussion tag before sending.');
        return false;
    }
    async function resolveDiscussion(input) {
        const match = discussion.exec(input.value);
        if (!match) return;
        const channel = activeChannel, text = input.value;
        const old = resolving.get(input);
        if (old?.text === text && old.channel === channel) return;
        const selected = shared() && workspaceRows().find(r => r.owner === match[1] && match[2].startsWith(word(r.name) + '/'));
        const space = selected || workspaces.find(w => word(w.name).toLowerCase() === match[1].toLowerCase());
        if (!space || loaded !== channel) return;
        const path = selected ? match[2].slice(word(space.name).length + 1) : match[2], owner = copyOf(space, text) || 'me';
        const who = owner === 'me' ? window.Shared?.me(channel) || username
            : window.WorkspaceUse?.holders(space.id).find(c => c.member === owner)?.name;
        if (!who) return;
        const request = {text, channel};
        resolving.set(input, request);
        const current = () => resolving.get(input) === request && input.isConnected &&
            input === box() && activeChannel === channel && input.value === text &&
            (copyOf(space, text) || 'me') === owner;
        const slow = setTimeout(() => { if (current()) say('Checking discussion…', match.index); }, 200);
        try {
            const response = await fetch('/api/workspace-use/live/files', {
                method:'POST', cache:'no-store',
                headers:{'X-Session-Token':SESSION_TOKEN, 'Content-Type':'application/json'},
                body:JSON.stringify({channel, workspace:space.id, owner, path})
            });
            if (!response.ok) throw Error();
            const file = (await response.json()).files.find(f => f.path === path)?.mark;
            if (!current()) return;
            if (typeof file !== 'string' || !file || refs(text).length >= 10) throw Error();
            const base = word(space.name) + '-discussion';
            let label = base, n = 2;
            while (picked.some(p => p.label === label) || has(text, label)) label = base + '-' + n++;
            picked.push({type:'workspace', id:String(space.id), name:space.name, label, file, owner:who});
            const end = match.index + match[0].length;
            input.setRangeText('#' + label + (end === text.length ? ' ' : ''), match.index, end, 'preserve');
            hide();
            input.dispatchEvent(new Event('input', {bubbles:true}));
        } catch {
            if (current()) showToast('Could not link this discussion. Check the file and your access.');
        } finally {
            clearTimeout(slow);
            if (resolving.get(input) === request) {
                resolving.delete(input);
                if (input === box() && input.value === text) hide();
            }
        }
    }

    const PATH = /(?:^|[\s(])#((\p{L}[\p{L}\p{N}_-]*) ?\/([^\n#]{0,299}))$/u;
    /** Opens for a # at the start of a word, alone or with letters: not for C#, #12 or "# title". */
    function update() {
        const input = box(), before = input.value.slice(0, input.selectionStart);
        if (pending?.input === input && pending.text === input.value && pending.end !== input.selectionStart) return hide();  // only the cursor moved: the lookup goes on
        if (discussion.test(input.value)) {
            ++lookup;
            clearTimeout(timer);
            pending = null;
            goOn();
            moreFor = '';
            hide();
            resolveDiscussion(input);
            return;
        }
        resolving.delete(input);
        const normalize = value => value.toLowerCase().replace(/[\s_-]+/gu, ' ');
        // A picked workspace ends with a space, so "#online-shop /" means the same as "#online-shop/".
        let inside = PATH.exec(before);
        const qualified = shared() && /(?:^|[\s(])#(([\p{L}\p{N}_-]+\/[\p{L}\p{N}_-]*) ?\/([^\n#]{0,299}))$/u.exec(before);
        const prefix = shared() && /(?:^|[\s(])#([\p{L}\p{N}_-]+\/[\p{L}\p{N}_-]*)$/u.exec(before);
        const rows = qualified || prefix ? workspaceRows() : [];
        // Resolve the two-part name before treating the first slash as a file path.
        const selected = qualified && rows.find(t => t.label === qualified[2]);
        if (selected) inside = qualified;
        else if (prefix && rows.some(t => t.label?.toLowerCase().startsWith(prefix[1].toLowerCase()))) inside = null;
        const space = selected || inside && (workspaces.find(w => picked.some(p => p.type === 'workspace' && p.id === String(w.id) && p.label === inside[2]))
            || workspaces.find(w => normalize(word(w.name)) === normalize(inside[2])));
        const m = space ? inside : prefix || /(?:^|[\s(])#((?:[\p{L}\p{N}][\p{L}\p{N}_ -]{0,159})?)$/u.exec(before);
        if (!m || !space && picked.some(p => m[1].startsWith(p.label + ' '))) {
            closedAt = -1;
            clearTimeout(timer);
            ++lookup;
            pending = null;
            goOn();
            moreFor = '';
            more = [];
            done = problem = '';
            return hide();
        }
        if (document.activeElement !== input) return hide();
        const from = before.length - m[1].length - 1;
        if (closedAt === from) return hide();
        closedAt = -1;
        if (loaded !== activeChannel) load();
        // Only send the first token to the server. Later words may be ordinary chat.
        if (space && done && m[0].slice(m[0].indexOf('#')).startsWith(done)) {
            if (shared() && m[0].endsWith(done)) {
                const name = inside[3].trimEnd();
                [files, query, start, at] = [space, inside[1], from, -1];
                shown = [{type:'file', name, shows:base(name), discussion:true}];
                return draw();
            }
            return hide();
        }  // picked: the sentence goes on
        done = '';
        look(space ? inside[3] : m[1].split(' ', 1)[0], space ? String(space.id) : '', space ? copyOf(space, input.value) : '');
        const q = normalize(m[1].trimEnd());
        const hit = t => normalize(t.label).includes(q) || normalize(t.name).includes(q);
        const first = t => normalize(t.label).startsWith(q) ? 0 : 1;
        if (space) return path(space, inside, from);
        const found = all().filter(hit), old = shown[at];
        shown = Object.keys(KINDS).flatMap(k => found.filter(t => t.type === k).sort((a, b) => first(a) - first(b)).slice(0, most(k)));
        if (!shown.length) return hide();
        files = false;
        query = m[1];
        start = from;
        at = old ? shown.findIndex(t => t.type === old.type && t.id === old.id && t.owner === old.owner) : -1;
        draw();
    }

    /** #workspace/folder/part: one folder at a time, like typing a path. Who knows the path types it to the end. */
    function path(space, inside, from) {
        const rest = inside[3], old = shown[at];
        const fresh = moreFor === activeChannel + '\n' + space.id + '\n' + rest && exact?.q === rest ? exact : null;
        // The whole path stands there and the sentence goes on: it becomes the tag, unless a longer name is possible.
        if (fresh && fresh.used < rest.length && /^[\s.,;:!?)]/.test(rest.slice(fresh.used)) && /\s/.test(rest.slice(fresh.used)) && !more.length) {
            start = from;
            return put(fresh, from + 1 + inside[1].length - (rest.length - fresh.used));
        }
        const folder = rest.slice(0, rest.lastIndexOf('/') + 1), here = folder === rest && folder && fresh?.type === 'folder';
        // Until the next answer arrives, the last rows stay, but only those that still fit what stands there now.
        const part = rest.slice(folder.length).toLowerCase();
        const fits = t => ['file', 'folder'].includes(t.type) && t.name.toLowerCase().startsWith(folder.toLowerCase()) && t.name.slice(folder.length).toLowerCase().includes(part);
        shown = [...(here ? [{ ...fresh, use: true }] : []), ...more.filter(fits)].map(t => ({ ...t, label: pathLabel(t), shows: t.use ? 'Use this folder: ' + t.name : t.name.slice(folder.length) + (t.type === 'folder' ? '/' : '') }));
        const match = !busy && shown.find(t => t.type === 'file' && t.name === rest);
        if (match) shown.push({...match, discussion:true, shows:base(match.name)});
        if (!shown.length) {
            hide();
            if (/\s/.test(rest)) return;  // a sentence goes on, or a name with spaces that is new
            return say(busy ? (performance.now() - asked > 190 ? 'Looking for files…' : '') : problem
                || (!window.Shared?.is(activeChannel) && !shared() && !space.linked ? 'This workspace has no folder on this computer.'
                    : part ? `Nothing here matches “${rest.slice(folder.length)}”. You can type a new name.` : folder ? 'No files in this folder.' : 'No files here yet.'), from);
        }
        [files, query, start] = [space, inside[1], from];
        at = old ? shown.findIndex(t => t.type === old.type && t.id === old.id && t.use === old.use && t.discussion === old.discussion) : -1;
        draw();
    }

    const shared = () => !!(window.Shared?.is(activeChannel) || window.Shared?.host());
    /** Whose copy a path means in a shared channel: that of the agent or person asked, else the own folder, else one this person may use. */
    function copyOf(space, text) {
        if (!shared()) return '';
        const others = window.WorkspaceUse?.holders(space.id) || [];
        if (space.owner) return space.owner === myName() ? '' : others.find(c => c.name === space.owner)?.member;
        const asked = others.find(c => new RegExp(`(^|\\s)@${c.name.replace(/[^\p{L}\p{N}_-]/gu, '\\$&')}(?![\\p{L}\\p{N}_-])`, 'iu').test(text));
        return (asked || !space.linked && (others.find(c => c.state === 'allowed') || others[0]) || {}).member || '';
    }
    /** One line in place of the list: why nothing stands there. It takes no key but Escape. */
    function say(text, from) {
        if (!text) return;
        const menu = $('tag-menu');
        menu.replaceChildren(el('div', 'tag-hint tag-said', text));
        menu.firstChild.setAttribute('role', 'status');
        menu.classList.remove('hidden');
        start = from;
        told = true;
    }

    function draw() {
        const menu = $('tag-menu');
        told = false;
        menu.replaceChildren(...shown.map((t, i) => {
            const row = el('div', 'mention-item tag-item' + (i === at ? ' active' : ''));
            if (t.ignored) row.dataset.ignored = 'true';
            row.id = 'tag-option-' + i;
            row.setAttribute('role', 'option');
            row.setAttribute('aria-selected', String(i === at));
            row.append(el('span', 'tag-kind', t.discussion ? 'Discussion' : KINDS[t.type]), el('span', 'mention-name', (t.shows || t.name).length > 90 ? (t.shows || t.name).slice(0, 90) + '…' : t.shows || t.name));
            row.onmousedown = e => { e.preventDefault(); pick(i); };
            return row;
        }), el('div', 'tag-hint', files ? '↑ ↓ and Enter, or click. A folder opens its own list. Or type the whole path.'
            : 'Click, or ↑ ↓ and Enter. Tab takes the first one.' + (shown.some(t => t.type === 'workspace') ? ' Type / after a workspace for its files.' : '')));
        menu.classList.remove('hidden');
        const input = box();
        if (at >= 0) { menu.children[at].scrollIntoView({ block: 'nearest' }); input.setAttribute('aria-activedescendant', 'tag-option-' + at); }
        else input.removeAttribute('aria-activedescendant');
    }

    function pick(i) {
        const t = shown[i], input = box();
        if (t.discussion) {
            input.setRangeText('#' + (files.label || word(files.name)) + '/' + t.name + '#discussion', start, input.selectionStart, 'end');
            input.dispatchEvent(new Event('input', {bubbles:true}));
            return;
        }
        if (shared() && ['file', 'folder'].includes(t.type)) return write(t, input);
        if (t.type !== 'folder' || t.use) return put(t, input.selectionStart);
        // Into the folder: the path grows in the message box and the next list opens.
        const way = `#${word(files.name)}/${t.name}/`;
        input.value = input.value.slice(0, start) + way + input.value.slice(input.selectionStart);
        input.setSelectionRange(start + way.length, start + way.length);
        at = -1;
        shown = [];
        input.focus();
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }

    /** In a shared channel the workspace is the tag, and the path stands behind it as text: the others know no files of this list. */
    function write(t, input) {
        const label = files.label || query.slice(0, query.search(/ ?\//)), id = String(files.id), end = input.selectionStart;
        if (!picked.some(p => p.label === label)) picked = picked.concat({ type: 'workspace', id, name: files.name, label, ...(files.owner && {owner: files.owner}) });
        const way = `#${label}/${t.name}${t.type === 'folder' ? '/' : ' '}`;
        input.value = input.value.slice(0, start) + way + input.value.slice(end).replace(/^ /, '');
        input.setSelectionRange(start + way.length, start + way.length);
        done = t.type === 'folder' ? '' : way;
        hide();
        input.focus();
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }

    /** The picked thing stands in the text from `start` to `end` as #label and travels with the message. */
    function put(t, end) {
        const input = box(), text = input.value, caret = input.selectionStart;
        t = { ...t, label: t.label || pathLabel(t) };
        // Two picked things can't share one label: the second one says its kind.
        const label = picked.some(p => p.label === t.label && (p.type !== t.type || p.id !== t.id)) ? `${t.label}-${t.type}` : t.label;
        const rest = text.slice(end), gap = /^[\s.,;:!?)]/.test(rest) && caret > end ? '' : ' ';
        input.value = text.slice(0, start) + '#' + label + gap + (gap ? rest.replace(/^ /, '') : rest);
        const to = caret > end ? caret + input.value.length - text.length : start + label.length + 2;
        input.setSelectionRange(to, to);
        picked = picked.filter(p => p.label !== label).concat({ type: t.type, id: t.id, name: t.name, label, ...(t.owner && {owner: t.owner}) });
        hide();
        input.focus();
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }

    /** Writes a ready question about a workspace or job into the message box. What was typed before stays; the person sends it.
        {w} becomes the tag. Words in [ ] are selected, so typing replaces them. */
    function compose(words, space, type = 'workspace', start = false, agent = null) {
        window.showChat?.();
        const owner = type === 'workspace' && shared() && (space.owner || workspaceRows().find(t => t.id === String(space.id) && t.owner === myName())?.owner);
        const input = box(), label = (owner ? owner + '/' : '') + word(space.name);
        const id = String(space.id), taken = picked.some(p => p.label === label && (p.type !== type || p.id !== id));
        const tag = taken ? `${label}-${type}` : label, who = agent || window.Recipients?.current('').names?.[0] || window.Recipients?.running()[0];
        picked = picked.filter(p => p.label !== tag).concat({ type, id, name: space.name, label: tag, ...(owner && {owner}), ...(start && { start }) });
        const text = `${who ? `@${who} ` : ''}${words.replace('{w}', '#' + tag)}`, old = input.value.trimEnd();
        const from = old ? old.length + 1 : 0, gap = text.indexOf('[');
        input.value = (old ? old + '\n' : '') + text;
        input.focus();
        if (gap >= 0) input.setSelectionRange(from + gap, from + text.indexOf(']') + 1);
        else input.setSelectionRange(input.value.length, input.value.length);
        input.dispatchEvent(new Event('input', { bubbles: true }));
        hide();
    }

    /** Puts one thing at the cursor, or in place of the # word being typed. What stands in the box stays. */
    function insert(t) {
        window.showChat?.();
        const input = box(), here = document.activeElement === input || input.selectionStart !== 0 || input.selectionEnd !== 0;
        const at = here ? input.selectionStart : input.value.length;
        const prefix = input.value.slice(0, at), after = input.value.slice(here ? input.selectionEnd : at);
        const before = shown.length && prefix.slice(start) === '#' + query
            ? prefix.slice(0, start)
            : prefix.replace(/(^|[\s(])#[\p{L}\p{N}_-]*$/u, '$1');
        if (shared() && t.type === 'workspace') {
            const row = workspaceRows().find(r => r.id === String(t.id) && (!t.owner || t.owner === r.owner));
            if (row) t = row;
        }
        const name = t.label || word(['rule'].includes(t.type) ? t.name.split(/\s+/).slice(0, 5).join(' ') : t.name) || `${t.type}-${t.id}`;
        const label = picked.some(p => p.label === name && (p.type !== t.type || p.id !== t.id)) ? `${name}-${t.type}-${t.id}` : name;
        const put = `${before && !/[\s(]$/.test(before) ? ' ' : ''}#${label} `;
        picked = picked.filter(p => p.label !== label).concat({ ...t, label });
        input.value = before + put + after.replace(/^ /, '');
        input.focus();
        input.setSelectionRange(before.length + put.length, before.length + put.length);
        input.dispatchEvent(new Event('input', { bubbles: true }));
        hide();
    }

    /** Every way to send asks this first, Enter and buttons alike: a path typed to its end becomes its tag.
        True while that path is still looked up: `go` is called with the answer, or the page says that nothing was sent and what to do `again`. */
    function waits(input, go, again = 'press Enter again to send') {
        const looking = () => pending?.input === input;
        const rest = at => /^\S*?(?=[.,;:!?)]*(?:\s|$))/.exec(input.value.slice(at))[0].length;  // what is left of the word there
        if (!looking() && !PATH.test(input.value.slice(0, input.selectionStart))) return false;
        if (document.activeElement !== input) input.focus();  // from the button back to the text: going on there ends the waiting
        if (box() !== input) return false;
        if (looking()) {  // wherever the cursor is now: back to the end of that path, which is longer when it was changed in its middle
            const left = rest(pending.end), to = pending.end + left;
            if (left) pending = null;
            input.setSelectionRange(to, to);
        }
        if (!shown.length || !looking()) update();
        const end = input.selectionStart;
        if (looking()) {
            const request = { input, go, again, text: input.value, end, time: performance.now() };
            sendWhenReady = request;
            setTimeout(() => {
                if (sendWhenReady !== request) return;
                pending = sendWhenReady = null;
                if (stands(request)) showToast(`Still checking the path. ${again[0].toUpperCase() + again.slice(1)} as written.`);
            }, 1000);
            return true;
        }
        if (shown.length && !rest(end) && files && exact?.q === query.slice(query.indexOf('/') + 1) && exact.used === exact.q.length) put(exact, end);
        return false;
    }

    /** True when the key belonged to the list. Enter sends as always until the arrows moved into the list. */
    function key(e) {
        if (e.repeat && sendWhenReady && e.key === 'Enter') { e.preventDefault(); return true; }
        goOn();
        if (told && e.key === 'Escape') { closedAt = start; hide(); e.preventDefault(); return true; }
        if (!shown.length) return false;
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            at = e.key === 'ArrowDown' ? (at + 1) % shown.length : (at <= 0 ? shown.length : at) - 1;
            draw();
        } else if (e.key === 'Tab' && !e.shiftKey) pick(at >= 0 ? at : shown[0].use && shown.length > 1 ? 1 : 0);
        else if (e.key === 'Enter' && !e.shiftKey && at >= 0) pick(at);
        else if (e.key === 'Escape') { closedAt = start; hide(); }
        else return false;
        e.preventDefault();
        return true;
    }

    const has = (text, label) => new RegExp(`(^|[\\s(])#${label}(?![\\p{L}\\p{N}_-])`, 'u').test(text);
    /** A #skill-name typed by hand, not picked from the list, travels as that skill too, unless the word was picked as something else. */
    const typedSkills = text => window.Shared?.is(activeChannel) || window.Shared?.host() ? [] : (window.channelSkills?.() || [])
        .filter(s => has(text, s.name) && !picked.some(p => p.label === s.name)).map(s => ({ type: 'skill', id: s.uid, name: s.name, label: s.name }));
    function typedCopies(text) {
        if (!shared() || !text.includes('#') || !text.includes('/')) return [];
        const labels = new Set(Array.from(text.matchAll(/(?:^|[\s(])#([\w-]+\/[\w-]+)/g), m => m[1]));
        for (const p of picked) labels.delete(p.label);
        return labels.size ? workspaceRows().filter(t => t.owner && labels.has(t.label)) : [];
    }
    /** The tags that are still in the text. */
    const refs = text => [...picked.filter(p => has(text, p.label)), ...typedSkills(text),
        ...typedCopies(text)
            .map(({type, id, owner, name, label}) => ({type, id, owner, name, label}))].slice(0, 10)
        .map(p => p.start && !new RegExp(`\\bstart #${p.label}(?![\\p{L}\\p{N}_-])`, 'u').test(text) ? { ...p, start: undefined } : p);  // reworded: then it is a question
    const restore = list => { for (const r of list || []) if (!picked.some(p => p.label === r.label)) picked.push(r); };
    const clear = () => { picked = []; goOn(); hide(); };

    /** Turns the tags of a message into buttons. Other #words stay as they are. */
    function decorate(root, list) {
        if (!root || !Array.isArray(list) || !list.length) return;
        const known = new Map(list.map(r => ['#' + r.label, r]));
        const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), nodes = [];
        while (walk.nextNode()) if (!walk.currentNode.parentElement.closest('code, pre, a')) nodes.push(walk.currentNode);
        for (const node of nodes) {
            const parts = node.textContent.split(/(#[\p{L}\p{N}_-]+(?:\/[\p{L}\p{N}_-]+)?)/u)
                .flatMap(p => p.startsWith('#') && p.includes('/') && !known.has(p) ? [p.slice(0,p.indexOf('/')), p.slice(p.indexOf('/'))] : [p]);
            if (!parts.some(p => known.has(p))) continue;
            const frag = document.createDocumentFragment();
            for (const p of parts) {
                const r = known.get(p);
                if (!r || !KINDS[r.type]) { frag.append(p); continue; }
                const b = el('button', 'msg-tag');
                b.type = 'button';
                b.title = `${KINDS[r.type]}: ${r.name}`;
                b.append(el('span', 'tag-kind', r.file ? 'Discussion' : KINDS[r.type]), r.file ? `${r.owner}/${r.name}` : r.type === 'file' ? base(r.name) : r.type === 'folder' ? r.name + '/' : r.type === 'job' ? r.name : p.slice(1));
                if (r.type === 'job') { const s = el('span', 'msg-tag-state'); s.dataset.job = r.id; if (r.own) s.dataset.own = 'true'; b.append(s); window.showJobState?.(s); }
                b.onclick = () => open(r);
                frag.append(b);
            }
            // The styled #word around it would draw a second box.
            const word = node.parentElement;
            (word.classList.contains('msg-hashtag') ? word : node).replaceWith(frag);
        }
    }

    async function open(r) {
        if (r.file) {
            const found = await window.WorkspaceUse?.fileOf(r.owner, r.name, r.file, activeChannel, 'Discussion');
            return found ? found.open() : showToast(`You can’t open this file. ${r.owner} decides who may use this workspace.`, 'info');
        }
        if (r.type === 'workspace' && r.owner) {
            const channel = activeChannel;
            await window.WorkspaceUse.load();
            if (channel !== activeChannel) return;
            const member = r.owner === myName() ? 'me' : window.WorkspaceUse.holders(r.id).find(c => c.name === r.owner)?.member;
            if (member && window.WorkspaceUse.enter(r.id, member)) return;
            return window.Workspaces?.open(r.id);
        }
        if (r.type === 'channel') return window.switchChannel(r.id);
        if (r.type === 'job') {
            if ($('jobs-panel').classList.contains('hidden')) toggleJobsPanel();
            return r.own ? openJobFromBreadcrumb(Number(r.id), true) : openJobConversation(Number(r.id));
        }
        if (r.type === 'rule') { if ($('rules-panel').classList.contains('hidden')) toggleRulesPanel(); return; }
        if (r.type === 'skill') { const s = window.channelSkills?.().find(x => x.uid === r.id); return s ? window.Skills.view(s.id) : showToast('This skill was deleted, or isn’t used in this channel.', 'info'); }
        if (r.type === 'review') return window.Reviews?.show(r.id);
        if (r.type === 'result') return window.scrollToMessage(Number(r.id));
        if (r.type === 'commit') return window.TeamWork?.open(r.id);
        window.Workspaces?.open(['file', 'folder'].includes(r.type) ? r.id.split(':')[0] : r.id);
    }

    // Suggest only items from this channel. Inserting the example never sends it.
    function suggest() {
        if (loaded !== activeChannel) load();  // also right after the start: the left panel lists the workspaces
        if (window.activeSessionNow?.() || window.Shared?.is(activeChannel) || window.Shared?.host()) return window.Suggestions?.show(null);
        const jobs = (window.tagJobs?.() || []).filter(j => j.channel === activeChannel && word(j.title));
        const spaces = loaded === activeChannel ? workspaces.filter(w => w.linked && word(w.name)) : [];
        const entry = (type, item, name) => ({ type, id: String(item.id), name, label: word(name), ready: !!item.ready });
        window.Suggestions?.show(jobs.slice(0, 3).map(j => entry('job', j, j.title)), spaces.slice(0, 2).map(w => entry('workspace', w, w.name)));
    }

    // A tag for words that are written into the message box by a click.
    function add({ type, id, name, label }) { picked.push({ type, id, name, label }); }

    window.tagWorkspaces = () => workspaces;
    window.Tags = { ready, waits, forget, update, key, refs, clear, hide, restore, decorate, load, known, compose, insert, suggest, add, borrow, word };
})();
