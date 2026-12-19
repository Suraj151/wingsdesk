// Changes panel: each agent's working folder changes vs HEAD (staged + unstaged), with an inline diff.
// Server contract (Codex): GET /api/changes?agent=NAME -> {agent, folder, branch, head, shared, files[], truncated}
//                          GET /api/changes?agent=NAME&path=REL -> {agent, path, diff, binary, truncated}
// Performance (owner #1719): no idle polling (refresh on open, on the button, and on window focus at most every
// 5 s); stale requests are aborted; the file list stays mounted while diffs change; rows are rendered in chunks
// (FILE_CHUNK / LINE_CHUNK) with "Show more"; a closed panel does no work. Text is only set as textContent.
(function () {
    'use strict';
    const FILE_CHUNK = 200, LINE_CHUNK = 800, FOCUS_REFRESH_MS = 5000;
    const ERRORS = {
        403: 'Only the room owner can view changes.',
        404: 'That agent, folder or file is not available.',
        409: 'This folder does not use Git, so there are no changes to show.',
        503: 'Git is not installed on the room’s computer.',
    };
    const STATUS = { added: 'A', modified: 'M', deleted: 'D', untracked: 'U', conflicted: '!' };
    const state = { agent: null, list: null, file: null, listCtl: null, diffCtl: null, loadedAt: 0, open: false };
    const CHOSEN = '.';  // in place of an agent's name: the folder the owner chose
    const folder = () => localStorage.getItem('changes-folder') || '';
    const $ = id => document.getElementById(id);

    function el(tag, cls, text) {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    }

    async function api(params, signal) {
        const token = window.__SESSION_TOKEN__ || (typeof SESSION_TOKEN === 'string' ? SESSION_TOKEN : '');
        const r = await fetch('/api/changes?' + new URLSearchParams(params), { headers: { 'X-Session-Token': token }, signal });
        let body = null;
        try { body = await r.json(); } catch (_) { /* not JSON */ }
        if (!r.ok) throw new Error(ERRORS[r.status] || (body && body.error) || ('Could not load changes (' + r.status + ').'));
        return body || {};
    }

    function agents() {
        return [...new Set([...document.querySelectorAll('#agent-status [id^="status-"]')].map(e => e.id.slice(7)).filter(Boolean))];
    }

    function count(n, sign) { return n == null ? '–' : sign + n; }

    // Picker, list and diff are separate containers, so changing the diff never rebuilds the list.
    function skeleton() {
        const body = $('changes-body');
        if (body && !body.firstChild) body.append(el('div', 'changes-agents'), el('div', 'changes-listbox'), el('div', 'changes-diffbox'));
        return body;
    }

    function renderPicker() {
        const row = skeleton().querySelector('.changes-agents');
        const names = agents();
        row.replaceChildren();
        if (!names.length) row.append(el('span', 'changes-muted', 'No agents online.'));
        for (const name of folder() ? [CHOSEN, ...names] : names) {
            const b = el('button', 'changes-agent' + (name === state.agent ? ' active' : ''), name === CHOSEN ? folder() : '@' + name);
            b.type = 'button';
            b.setAttribute('aria-pressed', String(name === state.agent));
            b.onclick = () => {
                if (name === state.agent) return;
                state.agent = name;
                state.file = null;
                state.diffCtl?.abort();
                renderPicker();
                renderDiff();
                load();
            };
            row.append(b);
        }
        const choose = chooseButton();
        if (choose) row.append(choose);
    }

    /** Opens the app's own folder dialog. Only in the desktop app. */
    function chooseButton() {
        const ask = window.pywebview?.api?.choose_changes_folder;
        if (!ask) return null;
        const b = el('button', 'changes-agent', 'Choose folder…');
        b.type = 'button';
        b.onclick = async () => {
            const name = await ask();
            if (!name) return;
            localStorage.setItem('changes-folder', name);
            state.list = null;
            state.agent = CHOSEN;
            state.file = null;
            state.diffCtl?.abort();
            renderPicker();
            renderDiff();
            load();
        };
        return b;
    }

    function gitPanel(agent, untracked) {
        const details = el('details', 'changes-git');
        details.append(el('summary', null, 'Git status and commit draft'));
        const body = el('div');
        details.append(body);
        let loaded = false;
        details.ontoggle = async () => {
            if (!details.open || loaded) return;
            loaded = true;
            body.textContent = 'Reading Git status…';
            try {
                const result = await api({agent, status: 'true'}, state.listCtl?.signal);
                if (!details.isConnected || agent !== state.agent) return;
                const tracking = result.upstream ?
                    result.upstream + (result.ahead == null ? '' : ' · ' + result.ahead + ' ahead · ' + result.behind + ' behind') :
                    'No upstream branch';
                body.replaceChildren(el('p', null, tracking),
                    el('small', null, 'Local tracking data · use Refresh after fetching'),
                    el('p', null, [result.staged + ' staged', result.unstaged + ' unstaged',
                        untracked + ' untracked shown', result.conflicts + ' conflicts'].join(' · ')));
                if (result.truncated) body.append(el('p', null, 'Counts are partial.'));
                if (!result.draft) return;
                const draft = el('textarea');
                draft.setAttribute('aria-label', 'Commit message draft for staged files');
                draft.value = result.draft;
                const copy = el('button', 'changes-agent', 'Copy draft');
                copy.type = 'button';
                copy.onclick = async () => {
                    try {
                        await copyChatContent(draft.value);
                        copy.textContent = 'Copied';
                    } catch (_) {
                        draft.select();
                        copy.textContent = 'Press Ctrl+C';
                    }
                };
                body.append(draft, copy);
            } catch (e) {
                body.textContent = e.message;
                loaded = false;
            }
        };
        return details;
    }

    function renderList() {
        const box = skeleton().querySelector('.changes-listbox');
        box.replaceChildren();
        if (!state.agent) { box.append(el('p', 'changes-muted', 'Choose an agent to see its working folder changes.')); return; }
        const L = state.list;
        if (!L) { box.append(el('p', 'changes-muted', 'Loading…')); return; }
        if (L.error) {
            box.append(el('p', 'changes-error', L.error));
            if (window.pywebview?.api?.choose_changes_folder) box.append(el('p', 'changes-muted', 'To see a project’s changes, use Choose folder… above.'));
            return;
        }
        const head = el('div', 'changes-head');
        head.append(el('strong', null, L.folder || ''),
            el('span', 'changes-muted', ' · ' + (L.branch || 'detached') + ' · vs ' + (L.head || 'HEAD')));
        box.append(head, el('p', 'changes-muted changes-scope', 'Working folder changes vs HEAD (staged + unstaged).'));
        if (L.shared) box.append(el('p', 'changes-note', 'Shared folder: changes may include other agents\' or your own edits.'));
        const files = L.files || [];
        box.append(gitPanel(state.agent, files.filter(f => f.status === 'untracked').length));
        if (!files.length) { box.append(el('p', 'changes-muted', 'No changes.')); return; }
        const list = el('ul', 'changes-files');
        list.setAttribute('role', 'listbox');
        list.setAttribute('aria-label', 'Changed files');
        // One delegated handler for the whole list instead of handlers per row.
        list.onclick = e => { const li = e.target.closest('.changes-file'); if (li) openFile(li.dataset.path); };
        list.onkeydown = e => {
            const li = e.target.closest('.changes-file');
            if (!li) return;
            if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openFile(li.dataset.path); }
            else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault();
                (e.key === 'ArrowDown' ? li.nextElementSibling : li.previousElementSibling)?.focus();
            }
        };
        box.append(list);
        let shown = 0;
        const more = el('button', 'changes-more');
        more.type = 'button';
        const addRows = () => {
            const frag = document.createDocumentFragment();
            for (const f of files.slice(shown, shown + FILE_CHUNK)) {
                const li = el('li', 'changes-file');
                li.setAttribute('role', 'option');
                li.tabIndex = 0;
                li.dataset.path = f.path;
                li.title = f.path;
                li.append(el('span', 'changes-status s-' + (f.status || 'modified'), STATUS[f.status] || '?'),
                    el('span', 'changes-path', f.path),
                    el('span', 'changes-add', f.binary ? 'bin' : count(f.additions, '+')),
                    el('span', 'changes-del', f.binary ? '' : count(f.deletions, '−')));
                frag.append(li);
            }
            list.append(frag);
            shown = Math.min(files.length, shown + FILE_CHUNK);
            more.hidden = shown >= files.length;
            more.textContent = 'Show ' + Math.min(FILE_CHUNK, files.length - shown) + ' more files';
            markActive();
        };
        more.onclick = addRows;
        box.append(more);
        addRows();
        if (L.truncated) box.append(el('p', 'changes-note', 'Too many changed files: the list is cut short.'));
    }

    function markActive() {
        const path = state.file && state.file.path;
        for (const li of document.querySelectorAll('#changes-panel .changes-file')) {
            const on = li.dataset.path === path;
            li.classList.toggle('active', on);
            li.setAttribute('aria-selected', String(on));
        }
    }

    /** A diff as rows with both line numbers, some at a time. `each(row, number)` sees every row, counted from 1. */
    function diffLines(text, each) {
        const lines = text.split('\n');
        if (lines.length && lines[lines.length - 1] === '') lines.pop();
        let i = 0, oldNo = 0, newNo = 0, started = false;
        const diff = { left: lines.length, first: 0, next(count) {
            const frag = document.createDocumentFragment();
            for (const end = Math.min(lines.length, i + count); i < end; i++) {
                const line = lines[i];
                const m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
                let cls = 'ctx', a = '', b = '';
                if (m) { oldNo = +m[1]; newNo = +m[2]; cls = 'hunk'; started = true; diff.first ||= newNo; }
                else if (!started || line[0] === '\\') cls = 'meta';  // before the first lines, a removed "-- x" can't be meant
                else if (line[0] === '+') { cls = 'add'; b = newNo++; }
                else if (line[0] === '-') { cls = 'del'; a = oldNo++; }
                else { a = oldNo++; b = newNo++; }
                const row = el('div', 'changes-line ' + cls);
                row.append(el('span', 'ln', String(a)), el('span', 'ln', String(b)), el('span', 'tx', line));
                frag.append(row);
                each?.(row, i + 1);
            }
            diff.left = lines.length - i;
            return frag;
        } };
        return diff;
    }

    function renderDiff() {
        const box = skeleton().querySelector('.changes-diffbox');
        box.replaceChildren();
        markActive();
        const f = state.file;
        if (!f) return;
        const wrap = el('section', 'changes-diff');
        const bar = el('div', 'changes-diff-bar');
        bar.append(el('strong', 'changes-path', f.path));
        const bridge = window.pywebview && window.pywebview.api && window.pywebview.api.open_in_editor;
        const openBtn = el('button', 'changes-open', 'Open in editor');
        openBtn.type = 'button';
        openBtn.hidden = !bridge || state.agent === CHOSEN;
        openBtn.onclick = () => bridge && bridge(state.agent, f.path, f.firstLine || 1);
        const close = el('button', 'changes-close', '×');
        close.type = 'button';
        close.setAttribute('aria-label', 'Close diff');
        close.onclick = () => { state.diffCtl?.abort(); state.file = null; renderDiff(); };
        bar.append(openBtn, close);
        wrap.append(bar);
        box.append(wrap);
        if (f.error) { wrap.append(el('p', 'changes-error', f.error)); return; }
        if (f.diff == null) { wrap.append(el('p', 'changes-muted', 'Loading diff…')); return; }
        if (f.binary) { wrap.append(el('p', 'changes-muted', 'Binary file: no text diff.')); return; }
        const diff = diffLines(f.diff);
        const pre = el('div', 'changes-lines');
        const more = el('button', 'changes-more');
        more.type = 'button';
        wrap.append(pre, more);
        const addLines = () => {
            pre.append(diff.next(LINE_CHUNK));
            if (!f.firstLine) f.firstLine = diff.first;
            more.hidden = !diff.left;
            more.textContent = 'Show ' + Math.min(LINE_CHUNK, diff.left) + ' more lines';
        };
        more.onclick = addLines;
        addLines();
        if (f.truncated) wrap.append(el('p', 'changes-note', 'Diff is too large: only the start is shown.'));
    }

    async function load() {
        state.listCtl?.abort();
        if (!state.agent) { renderList(); return; }
        const agent = state.agent, ctl = state.listCtl = new AbortController();
        if (!state.list || state.list.agent !== agent) { state.list = null; renderList(); }
        try {
            const L = await api({ agent }, ctl.signal);
            state.list = Object.assign({}, L, { agent });
            if (state.file && !(L.files || []).some(f => f.path === state.file.path)) { state.file = null; renderDiff(); }
        } catch (e) {
            if (ctl.signal.aborted) return;
            state.list = { agent, error: e.message };
        }
        if (ctl !== state.listCtl) return;
        state.loadedAt = Date.now();
        renderList();
    }

    async function openFile(path) {
        if (state.file && state.file.path === path && state.file.diff != null && !state.file.error) return;
        const f0 = ((state.list && state.list.files) || []).find(f => f.path === path) || {};
        state.diffCtl?.abort();
        const ctl = state.diffCtl = new AbortController();
        const file = state.file = { path, binary: !!f0.binary, diff: null };
        renderDiff();
        try {
            const D = await api({ agent: state.agent, path }, ctl.signal);
            Object.assign(file, { diff: D.diff || '', binary: !!D.binary, truncated: !!D.truncated });
        } catch (e) {
            if (ctl.signal.aborted) return;
            file.error = e.message;
        }
        if (ctl === state.diffCtl && state.file === file) renderDiff();
    }

    function onFocus() {
        if (state.open && !document.hidden && Date.now() - state.loadedAt > FOCUS_REFRESH_MS) load();
    }

    function toggle(force) {
        const p = $('changes-panel');
        if (!p) return;
        const show = force != null ? !!force : p.classList.contains('hidden');
        const apply = () => {
            const hadFocus = p.contains(document.activeElement);
            p.classList.toggle('hidden', !show);
            if (!show && hadFocus) $('changes-toggle')?.focus();
            $('changes-toggle')?.classList.toggle('active', show);
            $('changes-toggle')?.setAttribute('aria-expanded', String(show));
        };
        window._preserveScroll ? window._preserveScroll(apply) : apply();
        if (show === state.open) { if (show) load(); return; }
        state.open = show;
        if (show) {
            if (!state.agent) state.agent = folder() ? CHOSEN : agents()[0] || null;
            renderPicker();
            load();
            window.addEventListener('focus', onFocus);
            document.addEventListener('visibilitychange', onFocus);
        } else {
            state.listCtl?.abort();
            state.diffCtl?.abort();
            window.removeEventListener('focus', onFocus);
            document.removeEventListener('visibilitychange', onFocus);
        }
    }

    function show(agent) {
        if (agent && agent !== state.agent) { state.agent = agent; state.file = null; state.list = null; state.diffCtl?.abort(); }
        if (state.open) { renderPicker(); renderDiff(); load(); } else { toggle(true); renderDiff(); }
    }

    // Escape closes the panel when focus is in it or on its button.
    document.addEventListener('keydown', e => {
        const p = $('changes-panel'), at = document.activeElement;
        if (e.key !== 'Escape' || e.defaultPrevented || e.isComposing || !p || p.classList.contains('hidden')) return;
        if (p.contains(at) || at?.id === 'changes-toggle') { e.preventDefault(); toggle(false); }
    });

    window.Changes = { toggle, show, diffLines, _state: state };
})();
