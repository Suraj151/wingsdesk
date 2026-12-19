// # tags: workspaces, files, commits, reviews, session results, jobs, rules and channels in one list beside the message box.
// Only an entry the person picks becomes a tag (type, id and name travel with the message). Typed text stays text.
(function () {
    'use strict';
    const KINDS = { workspace: 'Workspace', file: 'File', commit: 'Commit', review: 'Review', result: 'Result', job: 'Job', rule: 'Rule', channel: 'Channel' };
    const MOST = 8;  // per kind
    let workspaces = [], loaded = null;
    let shown = [], at = -1, start = -1, closedAt = -1;  // closedAt: Escape keeps the list closed for that word
    let picked = [];  // {type, id, name, label}: what was picked for the message being written

    const $ = id => document.getElementById(id);
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    /** A short name without spaces, to stand in the text. */
    const base = path => path.split('/').pop();
    const word = name => name.trim().replace(/\s+/g, '-').replace(/[^\p{L}\p{N}_-]/gu, '').replace(/^[-\d]+(?=\p{L})/u, '').slice(0, 40).replace(/-+$/, '');

    let turns = 0;
    async function load(channel = activeChannel) {
        const turn = ++turns;  // an older answer must not replace a newer one
        loaded = channel;
        let found = [];
        try {
            const r = await fetch('/api/workspaces?channel=' + encodeURIComponent(channel), { headers: { 'X-Session-Token': SESSION_TOKEN }, cache: 'no-store' });
            if (r.ok) found = (await r.json()).workspaces;
        } catch { /* the other kinds still work */ }
        if (turn !== turns) return;
        workspaces = found;
        window.FirstSteps?.draw();
        window.SideLists?.draw();
        update();  // a # typed before the list arrived opens it now
    }

    // Files, commits, reviews and results are looked up on the server while the person types.
    let more = [], moreFor = '', timer = 0, lookup = 0;
    function look(q) {
        const want = activeChannel + '\n' + q;
        if (want === moreFor) return;
        const ticket = ++lookup;
        if (!moreFor.startsWith(activeChannel + '\n')) more = [];
        moreFor = want;
        clearTimeout(timer);
        timer = setTimeout(async () => {
            const channel = activeChannel;
            let found = [];
            try {
                if (window.Shared?.is(channel)) found = window.TeamWork?.commits(q) || [];
                else {
                    const r = await fetch(`/api/tags?channel=${encodeURIComponent(channel)}&q=${encodeURIComponent(q)}`, { headers: { 'X-Session-Token': SESSION_TOKEN }, cache: 'no-store' });
                    if (r.ok) found = (await r.json()).tags;
                }
            } catch { /* the other kinds still work */ }
            if (ticket !== lookup) return;
            more = found;
            update();
        }, 120);
    }

    function all() {
        const shared = window.Shared?.is(activeChannel) || window.Shared?.host();
        const list = [...workspaces.map(w => ({ type: 'workspace', id: String(w.id), name: w.name })), ...more];
        if (!shared) {  // another member's app has its own jobs, rules and channels
            for (const j of window.tagJobs?.() || []) list.push({ type: 'job', id: String(j.id), name: j.title });
            for (const r of window.tagRules?.() || []) list.push({ type: 'rule', id: String(r.id), name: r.text });
            for (const c of (window.channelList || []).filter(c => !window.Shared?.is(c))) list.push({ type: 'channel', id: c, name: c });
        }
        return list.map(t => ({ ...t, label: word(t.type === 'file' ? base(t.name).replace(/\./g, '-') : ['rule', 'commit', 'result', 'review'].includes(t.type) ? t.name.split(/\s+/).slice(0, 5).join(' ') : t.name) })).filter(t => t.label);
    }

    function hide() {
        $('tag-menu').classList.add('hidden');
        shown = [];
        at = -1;
        $('input').removeAttribute('aria-activedescendant');
    }

    /** Opens for a # at the start of a word followed by a letter: not for C#, #12 or "# title". */
    function update() {
        const input = $('input'), before = input.value.slice(0, input.selectionStart);
        const m = /(?:^|[\s(])#(\p{L}[\p{L}\p{N}_-]*)$/u.exec(before);
        if (!m) {
            closedAt = -1;
            clearTimeout(timer);
            ++lookup;
            moreFor = '';
            more = [];
            return hide();
        }
        if (document.activeElement !== input) return hide();
        const from = before.length - m[1].length - 1;
        if (closedAt === from) return hide();
        closedAt = -1;
        if (loaded !== activeChannel) load();
        look(m[1]);
        const q = m[1].toLowerCase(), hit = t => t.label.toLowerCase().includes(q) || t.name.toLowerCase().includes(q);
        const first = t => t.label.toLowerCase().startsWith(q) ? 0 : 1;
        const found = all().filter(hit), old = shown[at];
        shown = Object.keys(KINDS).flatMap(k => found.filter(t => t.type === k).sort((a, b) => first(a) - first(b)).slice(0, MOST));
        if (!shown.length) return hide();
        start = from;
        at = old ? shown.findIndex(t => t.type === old.type && t.id === old.id) : -1;
        draw();
    }

    function draw() {
        const menu = $('tag-menu');
        menu.replaceChildren(...shown.map((t, i) => {
            const row = el('div', 'mention-item tag-item' + (i === at ? ' active' : ''));
            row.id = 'tag-option-' + i;
            row.setAttribute('role', 'option');
            row.setAttribute('aria-selected', String(i === at));
            row.append(el('span', 'tag-kind', KINDS[t.type]), el('span', 'mention-name', t.name.length > 90 ? t.name.slice(0, 90) + '…' : t.name));
            row.onmousedown = e => { e.preventDefault(); pick(i); };
            return row;
        }), el('div', 'tag-hint', 'Click, or ↑ ↓ and Enter. Tab takes the first one.'));
        menu.classList.remove('hidden');
        const input = $('input');
        if (at >= 0) { menu.children[at].scrollIntoView({ block: 'nearest' }); input.setAttribute('aria-activedescendant', 'tag-option-' + at); }
        else input.removeAttribute('aria-activedescendant');
    }

    function pick(i) {
        const t = shown[i], input = $('input'), text = input.value;
        // Two picked things can't share one label: the second one says its kind.
        const label = picked.some(p => p.label === t.label && (p.type !== t.type || p.id !== t.id)) ? `${t.label}-${t.type}` : t.label;
        const put = `#${label} `;
        input.value = text.slice(0, start) + put + text.slice(input.selectionStart).replace(/^ /, '');
        input.setSelectionRange(start + put.length, start + put.length);
        picked = picked.filter(p => p.label !== label).concat({ type: t.type, id: t.id, name: t.name, label });
        hide();
        input.focus();
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }

    /** Writes a ready question about a workspace or job into the message box. What was typed before stays; the person sends it.
        {w} becomes the tag. Words in [ ] are selected, so typing replaces them. */
    function compose(words, space, type = 'workspace', start = false, agent = null) {
        window.showChat?.();
        const input = $('input'), label = word(space.name);
        const id = String(space.id), taken = picked.some(p => p.label === label && (p.type !== type || p.id !== id));
        const tag = taken ? `${label}-${type}` : label, who = agent || window.Recipients?.current('').names?.[0] || window.Recipients?.running()[0];
        picked = picked.filter(p => p.label !== tag).concat({ type, id, name: space.name, label: tag, ...(start && { start }) });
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
        const input = $('input'), here = document.activeElement === input || input.selectionStart !== 0 || input.selectionEnd !== 0;
        const at = here ? input.selectionStart : input.value.length;
        const before = input.value.slice(0, at).replace(/(^|[\s(])#[\p{L}\p{N}_-]*$/u, '$1'), after = input.value.slice(here ? input.selectionEnd : at);
        const name = word(['rule'].includes(t.type) ? t.name.split(/\s+/).slice(0, 5).join(' ') : t.name) || `${t.type}-${t.id}`;
        const label = picked.some(p => p.label === name && (p.type !== t.type || p.id !== t.id)) ? `${name}-${t.type}-${t.id}` : name;
        const put = `${before && !/[\s(]$/.test(before) ? ' ' : ''}#${label} `;
        picked = picked.filter(p => p.label !== label).concat({ ...t, label });
        input.value = before + put + after.replace(/^ /, '');
        input.focus();
        input.setSelectionRange(before.length + put.length, before.length + put.length);
        input.dispatchEvent(new Event('input', { bubbles: true }));
        hide();
    }

    /** True when the key belonged to the list. Enter sends as always until the arrows moved into the list. */
    function key(e) {
        if (!shown.length) return false;
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            at = e.key === 'ArrowDown' ? (at + 1) % shown.length : (at <= 0 ? shown.length : at) - 1;
            draw();
        } else if (e.key === 'Tab' && !e.shiftKey) pick(Math.max(at, 0));
        else if (e.key === 'Enter' && !e.shiftKey && at >= 0) pick(at);
        else if (e.key === 'Escape') { closedAt = start; hide(); }
        else return false;
        e.preventDefault();
        return true;
    }

    const has = (text, label) => new RegExp(`(^|[\\s(])#${label}(?![\\p{L}\\p{N}_-])`, 'u').test(text);
    /** The tags that are still in the text. */
    const refs = text => picked.filter(p => has(text, p.label)).slice(0, 10)
        .map(p => p.start && !new RegExp(`\\bstart #${p.label}(?![\\p{L}\\p{N}_-])`, 'u').test(text) ? { ...p, start: undefined } : p);  // reworded: then it is a question
    const restore = list => { for (const r of list || []) if (!picked.some(p => p.label === r.label)) picked.push(r); };
    const clear = () => { picked = []; hide(); };

    /** Turns the tags of a message into buttons. Other #words stay as they are. */
    function decorate(root, list) {
        if (!root || !Array.isArray(list) || !list.length) return;
        const known = new Map(list.map(r => ['#' + r.label, r]));
        const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), nodes = [];
        while (walk.nextNode()) if (!walk.currentNode.parentElement.closest('code, pre, a')) nodes.push(walk.currentNode);
        for (const node of nodes) {
            const parts = node.textContent.split(/(#[\p{L}\p{N}_-]+)/u);
            if (!parts.some(p => known.has(p))) continue;
            const frag = document.createDocumentFragment();
            for (const p of parts) {
                const r = known.get(p);
                if (!r || !KINDS[r.type]) { frag.append(p); continue; }
                const b = el('button', 'msg-tag');
                b.type = 'button';
                b.title = `${KINDS[r.type]}: ${r.name}`;
                b.append(el('span', 'tag-kind', KINDS[r.type]), r.type === 'file' ? base(r.name) : r.type === 'job' ? r.name : p.slice(1));
                if (r.type === 'job') { const s = el('span', 'msg-tag-state'); s.dataset.job = r.id; b.append(s); window.showJobState?.(s); }
                b.onclick = () => open(r);
                frag.append(b);
            }
            // The styled #word around it would draw a second box.
            const word = node.parentElement;
            (word.classList.contains('msg-hashtag') ? word : node).replaceWith(frag);
        }
    }

    function open(r) {
        if (r.type === 'channel') return window.switchChannel(r.id);
        if (r.type === 'job') {
            if ($('jobs-panel').classList.contains('hidden')) toggleJobsPanel();
            return openJobConversation(Number(r.id));
        }
        if (r.type === 'rule') { if ($('rules-panel').classList.contains('hidden')) toggleRulesPanel(); return; }
        if (r.type === 'review') return window.Reviews?.show(r.id);
        if (r.type === 'result') return window.scrollToMessage(Number(r.id));
        if (r.type === 'commit') return window.TeamWork?.open(r.id);
        window.Workspaces?.open(r.type === 'file' ? r.id.split(':')[0] : r.id);
    }

    window.tagWorkspaces = () => workspaces;
    window.Tags = { update, key, refs, clear, hide, restore, decorate, load, compose, insert };
})();
