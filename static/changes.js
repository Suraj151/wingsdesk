// Changes of the workspace chosen in the panel vs HEAD (staged + unstaged), with an inline diff.
// Server contract: GET /api/changes?workspace=ID&channel=NAME -> {folder, branch, head, shared, files[], truncated}
//                  the same with &path=REL -> {path, diff, binary, truncated}
// Performance (owner #1719): no idle polling (refresh on open, on the button, and on window focus at most every
// 5 s); stale requests are aborted; the file list stays mounted while diffs change; rows are rendered in chunks
// (FILE_CHUNK / LINE_CHUNK) with "Show more"; a closed panel does no work. Text is only set as textContent.
(function () {
    'use strict';
    const FILE_CHUNK = 200, LINE_CHUNK = 800, FOCUS_REFRESH_MS = 5000;
    const ERRORS = {
        403: 'Only the room owner can view changes.',
        404: 'This folder or file is not available.',
        409: 'This folder doesn’t use Git, or it was moved. Choose the folder again.',
        503: 'Git is not installed on the room’s computer.',
    };
    const STATUS = { added: 'A', modified: 'M', deleted: 'D', untracked: 'U', conflicted: '!' };
    const state = { key: null, space: null, list: null, file: null, listCtl: null, diffCtl: null, loadedAt: 0, open: false };
    /** Whose changes to ask for. */
    const from = () => state.space.job ? { job: state.space.job } : { workspace: state.space.id, channel: state.space.channel, ...(state.selected ? { selected: state.selected } : {}) };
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

    function count(n, sign) { return n == null ? '–' : sign + n; }

    // Picker, list and diff are separate containers, so changing the diff never rebuilds the list.
    function skeleton() {
        const body = $('changes-body');
        if (body && !body.firstChild) body.append(el('div', 'changes-title'), el('div', 'changes-listbox'), el('div', 'changes-diffbox'));
        return body;
    }

    /** Which workspace these changes belong to, and a way to put them away. */
    function renderTitle() {
        const body = $('changes-body');
        if (!state.space) { body?.replaceChildren(); return; }
        const job = state.space.job, x = el('button', 'review-plain', job ? 'Back to the job' : 'All workspaces');
        x.type = 'button';
        x.onclick = () => job ? (workspace(null), openJobFromBreadcrumb(job)) : window.Workspaces ? Workspaces.hide() : workspace(null);
        const refresh = el('button', 'review-plain changes-refresh', '↻ Refresh');
        refresh.type = 'button';
        refresh.onclick = show;
        const title = job ? `Changes in the separate copy of ${state.space.name}` : `Changes in ${state.space.name}`;
        skeleton().querySelector('.changes-title').replaceChildren(el('h3', null, title), x, refresh);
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
                const result = await api({ ...from(), status: 'true' }, state.listCtl?.signal);
                if (!details.isConnected || agent !== state.key) return;
                const tracking = result.upstream ?
                    result.upstream + (result.ahead == null ? '' : ' · ' + result.ahead + ' commits not pushed · ' + result.behind + ' not pulled') :
                    'This branch is not linked to an online copy';
                body.replaceChildren(el('p', null, tracking),
                    el('small', null, 'As of your last git fetch. Click Refresh after the next one.'),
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

    function historyPanel(L) {
        const details = el('details', 'changes-git');
        const body = el('div');
        details.append(el('summary', null, 'Git history'), body);
        async function page(offset) {
            body.textContent = 'Reading commits…';
            try {
                const result = await api({ ...from(), history: true, offset }, state.listCtl.signal);
                if (state.list !== L || !details.isConnected) return;
                if (result.repo_path !== L.repo_path) throw new Error('Repository changed. Refresh Changes.');
                body.replaceChildren();
                if (!result.commits.length) body.textContent = 'No commits yet.';
                for (const c of result.commits) {
                    const line = el('p', null, c.id.slice(0, 8) + ' · ' + c.subject);
                    line.title = c.when;
                    body.append(line);
                }
                for (const [label, at] of [['Newer', offset - 25], ['Older', result.next_offset]]) {
                    if (at == null || at < 0) continue;
                    const b = el('button', 'review-plain', label);
                    b.type = 'button';
                    b.onclick = () => page(at);
                    body.append(b);
                }
            } catch (error) { body.textContent = error.message; }
        }
        details.ontoggle = () => { if (details.open && !body.textContent) page(0); };
        return details;
    }

    function renderList() {
        if (!state.space) return;
        const box = skeleton().querySelector('.changes-listbox');
        box.replaceChildren();
        const L = state.list;
        if (!L) { return; }
        if (L.error) {
            box.append(el('p', 'changes-error', L.error));
            return;
        }
        const head = el('div', 'changes-head');
        const folder = el('strong', null, L.folder || '');
        // Keep paths local to this heading. A later workspace gets a different element.
        const { linkId, channel } = state.space;
        const resolve = window.pywebview?.api?.workspace_paths;
        if (linkId && resolve && !window.Shared?.is(channel)) {
            Promise.resolve(resolve([linkId])).then(paths => {
                if (folder.isConnected && paths?.[linkId]) folder.textContent = paths[linkId];
            }).catch(() => {}); // The folder name remains if the desktop lookup is unavailable.
        }
        head.append(folder,
            el('span', 'changes-muted', ' · ' + (L.branch ? 'branch ' + L.branch : 'no branch')));
        if (L.head) head.title = 'Compared with commit ' + L.head;
        if (L.repo_path) {
            const back = el('button', 'review-plain', 'Main repository');
            back.type = 'button';
            back.onclick = () => scope(state.space.id, '');
            head.append(el('div', 'changes-scope', 'Git · ' + L.repo_path + ' (submodule)'), back);
        } else if (L.repo_kind === 'main') head.append(el('span', 'changes-muted', ' · Main repository'));
        if (!L.head && !(L.files || []).length) {  // a new, empty project
            box.append(head, el('p', 'changes-muted changes-scope', 'Change tracking is on. Add or edit a file to see changes here.'));
            return;
        }
        box.append(head, el('p', 'changes-muted changes-scope', state.space.job ? 'Everything that changed since the copy was made.' : L.head ? 'Everything that changed since the last commit.' : 'Change tracking is on. Nothing is committed yet, so every file is new.'));
        if (L.shared) box.append(el('p', 'changes-note', 'Shared folder: changes may include other agents\' or your own edits.'));
        const files = L.files || [];
        if (!state.space.job) box.append(gitPanel(state.key, files.filter(f => f.status === 'untracked').length));
        if (!state.space.job && L.repo_kind) box.append(historyPanel(L));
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
                    el('span', 'changes-path', f.path + (f.repo ? ' · Submodule' : '')),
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
        if (L.offset || L.next_offset != null) {
            const controls = el('div', 'changes-scope');
            const go = (text, offset) => {
                const b = el('button', 'changes-more', text);
                b.type = 'button';
                b.onclick = () => load(null, offset);
                controls.append(b);
            };
            if (L.offset) go('Previous files', Math.max(0, L.offset - L.page_size));
            controls.append(el('span', 'changes-muted', ' ' + (L.offset + 1) + '–' + (L.offset + files.length) + ' '));
            if (L.next_offset != null) go('Next files', L.next_offset);
            box.append(controls);
        }
        if (L.truncated && L.next_offset == null) box.append(el('p', 'changes-note', 'Too many changed files: the list is cut short.'));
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
    function diffLines(text, each, short = false) {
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
                // Git's own header says nothing the panel does not: the file's name stands above.
                if (short && cls === 'meta' && /^(diff --git|index|---|\+\+\+) /.test(line)) continue;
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
        if (!state.space) return;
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
        openBtn.hidden = !bridge || !!state.space;
        openBtn.onclick = () => bridge && bridge(state.key, f.path, f.firstLine || 1);
        const close = el('button', 'changes-close', '×');
        close.type = 'button';
        close.setAttribute('aria-label', 'Close comparison');
        close.onclick = () => { state.diffCtl?.abort(); state.file = null; renderDiff(); };
        if (state.space && !state.space.job && window.Workspaces) {
            const space = state.space, ask = el('button', 'review-plain changes-ask', 'Explain this file');
            ask.type = 'button';
            ask.title = 'Writes the question into the message box. You send it.';
            ask.onclick = () => Workspaces.toChat(`explain the file ${f.path} in {w}`, space);
            bar.append(ask);
        }
        bar.append(openBtn, close);
        wrap.append(bar);
        box.append(wrap);
        if (f.error) { wrap.append(el('p', 'changes-error', f.error)); return; }
        if (f.diff == null) { wrap.append(el('p', 'changes-muted', 'Loading changes…')); return; }
        if (f.binary) { wrap.append(el('p', 'changes-muted', 'This file is not text, so its changes can’t be shown.')); return; }
        const diff = diffLines(f.diff, Code.painter(f.path, f.diff), true);
        const pre = el('div', 'changes-lines review-colors');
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
        if (f.truncated) wrap.append(el('p', 'changes-note', 'There are too many changes. Only the first part is shown.'));
    }

    async function load(refreshFile = null, offset = state.list?.offset || 0) {
        state.listCtl?.abort();
        if (!state.space) return;
        const agent = state.key, ctl = state.listCtl = new AbortController();
        if (!state.list || state.list.agent !== agent) { state.list = null; renderList(); }
        const pending = el('p', 'changes-muted', 'Reading changes…');
        pending.setAttribute('role', 'status');
        const start = performance.now();
        const delay = setTimeout(() => {
            if (ctl === state.listCtl && !ctl.signal.aborted) skeleton().querySelector('.changes-listbox').prepend(pending);
        }, 200);
        const clock = setInterval(() => {
            pending.textContent = 'Reading changes… ' + Math.floor((performance.now() - start) / 1000) + ' s';
        }, 1000);
        try {
            const L = await api(offset ? { ...from(), offset } : from(), ctl.signal);
            if (ctl !== state.listCtl || ctl.signal.aborted) return;
            if (offset && !L.files?.length) return load(null, 0);
            if (offset !== state.list?.offset) skeleton().querySelector('.changes-listbox').scrollTop = 0;
            state.list = Object.assign({}, L, { agent });
            if (state.file && !(L.files || []).some(f => f.path === state.file.path)) { state.file = null; renderDiff(); }
        } catch (e) {
            if (ctl.signal.aborted) return;
            state.list = { agent, error: e.message };
        } finally {
            clearTimeout(delay);
            clearInterval(clock);
            pending.remove();
        }
        if (ctl !== state.listCtl) return;
        state.loadedAt = Date.now();
        renderList();
        // A click on another file or Close during the request takes precedence.
        if (refreshFile && refreshFile === state.file && !state.list.error) await openFile(refreshFile.path, true);
    }

    async function openFile(path, force = false) {
        if (!force && state.file && state.file.path === path && state.file.diff != null && !state.file.error) return;
        const f0 = ((state.list && state.list.files) || []).find(f => f.path === path) || {};
        if (f0.repo === 'submodule') return scope(state.space.id, path);
        state.diffCtl?.abort();
        const ctl = state.diffCtl = new AbortController();
        const file = state.file = { path, binary: !!f0.binary, diff: null };
        renderDiff();
        try {
            const D = await api({ ...from(), path }, ctl.signal);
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
            showPage(p, show);
            $('changes-toggle')?.classList.toggle('active', show);
            $('changes-toggle')?.setAttribute('aria-expanded', String(show));
        };
        window._preserveScroll ? window._preserveScroll(apply) : apply();
        if (show === state.open) { if (show) load(); return; }
        state.open = show;
        if (show) {
            window.Workspaces?.show();
            renderTitle();
            load(state.file);
            window.addEventListener('focus', onFocus);
            document.addEventListener('visibilitychange', onFocus);
        } else {
            state.listCtl?.abort();
            state.diffCtl?.abort();
            window.removeEventListener('focus', onFocus);
            document.removeEventListener('visibilitychange', onFocus);
            if (state.space?.job) workspace(null);  // it was opened from its job, not from the list
        }
    }

    /** Opens the panel, or reads everything in it again. */
    function show() {
        if (!state.open) return toggle(true);
        window.Workspaces?.show();
        load(state.file);
    }

    /** Shows a workspace's changes; null puts them away. */
    function workspace(space) {
        state.selected = '';
        state.space = space;
        state.key = space && (space.job ? 'job:' + space.job : 'workspace:' + space.id);
        state.file = null;
        state.list = null;
        state.listCtl?.abort();
        state.diffCtl?.abort();
        renderTitle();
        renderDiff();
        renderList();
        load();
    }

    function scope(id, path) {
        if (!state.space || state.space.job || state.space.id !== id || state.selected === path) return;
        state.selected = path;
        state.diffCtl?.abort();
        state.listCtl?.abort();
        state.file = state.list = null;
        renderDiff();
        renderList();
        if (state.open) load();
    }

    window.Changes = { scope, toggle, show, workspace, diffLines, _state: state };
})();
