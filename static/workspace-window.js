// The window of a workspace: files on the left, several files open as tabs, and everyone in the same text.
// The same for the owner, the members and a private channel. What a person may do decides what works in it.
// The app of the folder's owner has the one valid text (server/workspace_live.py). Everything from others is shown as text.
(function () {
    'use strict';
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const button = (text, act, cls = 'review-plain') => { const b = el('button', cls, text); b.type = 'button'; b.onclick = act; return b; };
    const remembered = key => { try { return JSON.parse(localStorage.getItem(key)) || {}; } catch { return {}; } };
    const lineAt = (text, position) => text.slice(0, position).split('\n').length;
    const startOf = (text, line) => { let at = 0; while (--line > 0) { const next = text.indexOf('\n', at); if (next < 0) break; at = next + 1; } return at; };
    let current = null;
    const sent = new Map();  // suggestions sent from this page, to be read again: channel, workspace, owner and path -> {text, at}

    /** `w`: {id, name}. `c`: whose copy: {member, name, rights, own}. `kit`: what workspace-use.js shares. */
    async function open(w, c, kit, { path = '', line = 0, draft = null, view = '' } = {}) {
        if (current && current.is(activeChannel, w.id, c.member)) {
            window.showReader();
            return path ? current.show(path, line, view) : current.start();
        }
        const origin = activeChannel, key = `${origin}|${w.id}|${c.member}`, kept = remembered('wingsdesk-workspace-window')[key] || {};
        // What this window keeps for the next time it opens, as VS Code does: open files and the search.
        const store = patch => {
            const all = remembered('wingsdesk-workspace-window'), names = Object.keys(all);
            all[key] = { ...all[key], ...patch };
            if (names.length > 30) delete all[names.find(n => n !== key)];
            try { localStorage.setItem('wingsdesk-workspace-window', JSON.stringify(all)); } catch { /* this session only */ }
        };
        let saveSearch = () => {}, searchNow = () => {};
        // Many people opening one file at once: the owner's app answers 503 at once (mc19 admission control); try again
        // a little later, with jitter, so the retries do not all come back together. Retries stop when the window
        // closes or detaches, or `stop()` says that tab was closed (each tab has its own client ID): an open that still
        // comes back then is left at once with THAT client ID only. When the channel's access changed during an open
        // (also during a wait for a retry), that answer may rest on old rights: it is left and asked again, so the
        // owner's app decides with the rights of now. A change that keeps access never closes the tab; a real loss is
        // refused there with its own notice.
        const live = async (op, data, stop = null) => {
            // (read safely: an open can start before the window's later state is declared)
            const state = () => { try { return { closed, detached, access: accessVersion, removals }; } catch { return null; } };
            const lost = state()?.removals;
            const ended = () => { const now = state(); return !!now && (now.closed || now.detached || (lost !== undefined && now.removals !== lost) || !!stop?.()); };
            const closedError = () => Object.assign(new Error('Closed'), { status: 499 });
            const leave = got => kit.ask('/live/leave', { channel: origin, doc: got.doc, client: data.client }).catch(() => {});
            let busy = 0;
            for (let fresh = 0; ; fresh++) {
                const since = state()?.access;
                let got;
                try { got = await kit.ask('/live/' + op, { channel: origin, ...data }); } catch (e) {
                    const retries = op === 'open' ? 8 : op === 'files' ? 1 : 0;
                    if (e?.status !== 503 || busy >= retries || ended()) throw e;
                    await new Promise(r => setTimeout(r, 250 * 2 ** Math.min(busy++, 3) * (0.5 + Math.random())));
                    if (ended()) throw closedError();
                    continue;  // asked again with the rights of now, also when the access changed meanwhile
                }
                if (op !== 'open') return got;
                if (ended()) {  // closed while the answer was on its way (with or without a retry)
                    leave(got);
                    throw closedError();
                }
                if (state()?.access === since) return got;
                await leave(got);  // access changed meanwhile: never kept, asked again with the rights of now
                if (ended()) throw closedError();
                if (fresh >= 3) throw Object.assign(new Error('The access kept changing while this file opened. Try again.'), { status: 409 });
            }
        };
        // One folder at a time, as the tree has them open; and the list of changed files once, with its tag.
        // `repo`: the repository whose changed files are listed, a submodule or '' for the workspace's own.
        let repo = '';
        const look = (folders, changes = '', force = false) => {
            const asked = repo;
            return live('files', { workspace: w.id, owner: c.member, folders, changes, repo, ...(force && { force: true }) }).then(r => {
                if (asked !== repo) delete r.changed;  // the person went to another submodule meanwhile
                return r;
            });
        };
        let got;
        try { got = await Busy.wait('Opening files…', look([{ folder: '' }])); } catch (e) { showToast(e.message, 'error'); return; }
        if (origin !== activeChannel) return;
        // An older app of the owner sends every file at once (`files`): then the tree gets the whole list.
        const lazy = Array.isArray(got.folders);
        let all = lazy ? [] : got.files, tag = lazy ? '' : got.tag, changesTag = '', first = lazy ? got.folders[0] : null;
        let selectionChanged = false;
        let shown = '', narrow = false, rights = got.rights, crowd = got.people || {}, allowed = got.members || [], active = null, closed = false;
        let detached = false, refused = false, lostReason = '', checkingAccess;
        // Several open tabs can lose access together. Refresh the sidebar once for all of them.
        function lostCopy() {
            if (origin !== activeChannel) return Promise.resolve(null);
            return checkingAccess ??= WorkspaceUse.load().then(info => origin === activeChannel
                ? info?.workspaces.find(item => item.id === w.id)?.copies.find(item => item.member === c.member) : null)
                .finally(() => { checkingAccess = null; });
        }
        const tabs = new Map(), Editor = await kit.loadEditor();
        const whole = c.own ? w.name : `${c.name}/${w.name}`, suggests = () => rights.review === 'before';

        // --- The parts of the window ---
        const d = el('dialog', 'review-dialog workspace-window'), corner = el('div', 'workspace-corner'), crowdBox = el('div', 'workspace-crowd'), body = el('div', 'review-body'), side = el('nav', 'review-side'), main = el('section', 'workspace-main');
        const title = el('h2', '', whole), may = el('span', 'workspace-may'), faces = el('div', 'workspace-faces'), words = el('div', 'workspace-name');
        title.id = 'workspace-window-title'; title.title = whole;
        d.setAttribute('aria-labelledby', title.id);
        side.setAttribute('aria-label', 'Files');
        faces.setAttribute('aria-label', 'Who is here');
        words.append(title, may);
        const chat = button('Chat', () => innerWidth > 900 ? beside(!d.classList.contains('with-chat')) : close()), x = button('×', () => close(), 'review-x');
        chat.classList.add('workspace-chat');
        x.setAttribute('aria-label', 'Close');
        crowdBox.hidden = true;
        corner.append(faces, chat, x, crowdBox);
        const treeBox = el('div', 'workspace-tree-box'), searchBox = el('div', 'workspace-search');
        const searchMode = button('', () => {
            const open = searchBox.hidden;
            mode(open);
            if (!open) tree.focusFind();
        }, 'workspace-search-toggle');
        searchBox.id = 'workspace-text-search';
        searchMode.setAttribute('aria-controls', searchBox.id);
        searchBox.addEventListener('keydown', e => {
            if (e.key !== 'Escape' || e.isComposing || e.defaultPrevented) return;
            e.preventDefault();
            e.stopPropagation();
            mode(false);
            tree.focusFind();
        });
        words.append(searchMode);
        side.append(words, treeBox, searchBox);
        const bar = el('div', 'workspace-tabs'), stage = el('div', 'workspace-stage'), empty = el('section', 'workspace-intro');
        empty.setAttribute('aria-labelledby', 'workspace-tools-title');
        const tips = el('ul', 'first-steps');
        const gitTip = el('li', '', 'In Changed files, use + to stage a file, then Commit to save staged changes.');
        const heading = el('h2', '', 'Workspace tools');
        heading.id = 'workspace-tools-title';
        empty.append(heading, tips);
        bar.setAttribute('role', 'tablist');
        bar.setAttribute('aria-label', 'Open files');
        stage.append(empty);
        const top = el('div', 'workspace-top');
        top.append(bar, corner);
        main.append(top, stage);
        // Local and approved peer shells use the same workspace panel.
        let shell = c.own ? window.WorkspaceTerminal?.attach({ main, corner, where: { channel: origin, workspace: w.id, owner: 'me' }, name: w.name, link: w.link_id, folder: w.folder }) : null;
        let unmountPair;
        const divider = el('div', 'workspace-tree-divider');
        body.append(side, divider, main);
        divider.tabIndex = 0;
        divider.title = 'Resize file list · Double-click to reset';
        divider.setAttribute('role', 'separator');
        divider.setAttribute('aria-label', 'Resize file list');
        const pref = 'wingsdesk-tree-size';
        const savedSize = remembered(pref);
        const sizes = {width: savedSize.width, height: savedSize.height};
        let drag;
        function bounds() {
            const stacked = divider.offsetWidth > divider.offsetHeight;
            const length = stacked ? body.clientHeight : body.clientWidth;
            const min = stacked ? Math.min(120, Math.floor(length / 3)) : 200;
            const max = Math.max(min, length - (stacked ? 180 : 326));
            return {stacked, min, max, axis: stacked ? 'height' : 'width'};
        }
        function resizeTree(value) {
            const {stacked, min, max, axis} = bounds();
            if (value === null) delete sizes[axis];
            else if (Number.isFinite(value)) sizes[axis] = Math.round(Math.max(min, Math.min(max, value)));
            const fallback = stacked ? body.clientHeight * .34 : body.clientWidth <= 760 ? 200 : 280;
            const px = Math.round(Math.max(min, Math.min(max, Number.isFinite(sizes[axis]) ? sizes[axis] : fallback)));
            body.style.setProperty('--tree-size', px + 'px');
            divider.setAttribute('aria-orientation', stacked ? 'horizontal' : 'vertical');
            divider.setAttribute('aria-valuemin', min);
            divider.setAttribute('aria-valuemax', max);
            divider.setAttribute('aria-valuenow', px);
            divider.setAttribute('aria-valuetext', px + ' pixels');
        }
        function rememberSize() {
            try { localStorage.setItem(pref, JSON.stringify(sizes)); } catch { /* session only */ }
        }
        window.DragLine.on(divider, start => {
            const {stacked, min, max, axis} = bounds(), before = sizes[axis], from = stacked ? side.offsetHeight : side.offsetWidth;
            return {
                at(e) {
                    return Math.round(Math.max(min, Math.min(max, from + (stacked ? e.clientY - start.clientY : e.clientX - start.clientX))));
                },
                apply(size) { if (bounds().stacked === stacked) resizeTree(size); },
                done: rememberSize,
                undo() { resizeTree(before ?? null); },
            };
        });
        divider.ondblclick = () => { resizeTree(null); rememberSize(); };
        divider.onkeydown = e => {
            const {stacked, min, max} = bounds();
            const px = Number(divider.getAttribute('aria-valuenow'));
            const step = e.shiftKey ? 40 : 10;
            const keys = stacked ? {ArrowUp: px - step, ArrowDown: px + step} : {ArrowLeft: px - step, ArrowRight: px + step};
            const value = {Home: min, End: max, Enter: null, ...keys}[e.key];
            if (value === undefined) return;
            e.preventDefault();
            e.stopPropagation();
            resizeTree(value);
            rememberSize();
        };
        d.append(body, grip());
        /** Between the chat and the files. The arrow keys move it too. */
        function grip() {
            const g = el('div', 'workspace-grip'), room = document.getElementById('app-main'), saved = Number(localStorage.getItem('wingsdesk-window-width'));
            const set = part => { const p = Math.min(80, Math.max(35, part)); room.style.setProperty('--reader-w', p + '%'); g.setAttribute('aria-valuenow', Math.round(p)); };
            const keep = () => localStorage.setItem('wingsdesk-window-width', parseFloat(room.style.getPropertyValue('--reader-w')));
            for (const [k, v] of Object.entries({ role: 'separator', 'aria-orientation': 'vertical', 'aria-label': 'Width of the files', 'aria-valuemin': 35, 'aria-valuemax': 80, tabindex: 0 })) g.setAttribute(k, v);
            set(saved || 62);
            window.DragLine.on(g, start => {
                const all = room.getBoundingClientRect().width, from = g.parentElement.offsetWidth, before = parseFloat(room.style.getPropertyValue('--reader-w'));
                const most = Math.min(80, (all - 340) / all * 100);  // the chat keeps 340 pixels (style.css)
                return {
                    at(e) {
                        return Math.min(most, Math.max(35, (from + e.clientX - start.clientX) / all * 100));
                    },
                    apply(size) {  // the chat takes its new width in the same frame as the files
                        set(size);
                        room.style.setProperty('--reader-px', Math.min(size / 100 * all, all - 340) + 'px');
                    },
                    done: keep,
                    undo() { set(before); },
                };
            });
            g.onkeydown = e => { const step = { ArrowLeft: -3, ArrowRight: 3 }[e.key]; if (step) { e.preventDefault(); set(Number(g.getAttribute('aria-valuenow')) + step); keep(); } };
            return g;
        }

        function guide() {
            const rows = [
                el('li', '', 'Filter the file list by typing part of a file name or path.'),
                el('li', '', 'Use the search icon beside the workspace name to find text across the workspace. Close search with ×.'),
            ];
            if (c.own) rows.unshift(el('li', '', 'In All workspaces, choose Edit channels to tag this workspace in any channel. Each channel keeps its own access settings.'));
            if (rights.modify) rows.push(el('li', '', suggests()
                ? 'Choose Suggest a change to send your edits to the owner for review.'
                : 'Edit text files together in real time. Changes are saved as you type.'));
            rows.push(el('li', '', 'Open Discussion to comment on a file or reply to a teammate.'));
            if (!c.gone) rows.push(el('li', '', 'Select lines and choose Ask an agent to add them to your Chat draft.'));
            if (shell) rows.push(el('li', '', 'Use Terminal to run commands in this folder on Linux or macOS.'));
            else if (!c.own && window.TerminalPair?.active(origin, w.id, c.member).length) {
                rows.push(el('li', '', 'Use Terminal to run commands in this folder on the workspace owner’s computer.'));
            }
            if (gitTip.parentNode === tips) rows.push(gitTip);
            tips.replaceChildren(...rows);
        }
        function showGit(changed) {
            const available = (c.own ? changed?.git : changed?.index && rights.modify && rights.review !== 'before') && !changed.pending && !changed.cut;
            const commits = c.own || holdsSystem();
            tree?.setGit?.(available, commits);
            if (!available || !commits) gitTip.remove();
            else if (!gitTip.parentNode) tips.append(gitTip);
        }
        /** Full system access: in the folder this person may do what its owner may. */
        function holdsSystem() { return !c.own && !!window.WorkspaceUse?.systemOf(origin, w.id, c.member); }
        let wasSystem = false;  // Full access and Full system access give the same rights for the files
        function access() {
            wasSystem = holdsSystem();
            guide();
            may.textContent = c.own ? 'Yours' : holdsSystem() ? 'Full system access' : kit.nameOf(rights);
            may.title = kit.sentence('You', whole, rights, c);
        }
        /** Only for now: a workspace always opens at full width. */
        function beside(on) {
            d.classList.toggle('with-chat', on);
            chat.textContent = on ? 'Hide chat' : 'Chat';
            chat.title = on ? 'Give the files the whole width again' : 'Keep the chat beside the files';
            d.beside(on);
        }
        function mode(searching) {
            treeBox.hidden = searching;
            searchBox.hidden = !searching;
            searchMode.setAttribute('aria-expanded', String(searching));
            searchMode.replaceChildren(WorkspaceTree.icon(searching ? 'close' : 'find'));
            const label = searching ? 'Close search' : 'Search text across workspace';
            searchMode.setAttribute('aria-label', label);
            searchMode.setAttribute('aria-keyshortcuts', searching ? 'Control+P' : 'Control+Shift+F');
            searchMode.title = label + (searching ? ' (Ctrl+P)' : ' (Ctrl+Shift+F)');
            if (searching) searchBox.querySelector('input').select();
            saveSearch();
        }

        // --- The files ---
        let tree;
        const plant = () => {
            tree?.destroy();
            shown = '';
            repo = '';
            const page = folder => look([folder], changesTag).then(r => { take(r); return r.folders[0]; });
            tree = WorkspaceTree.mount(treeBox, { key, channel: origin, rights, onOpen: (path, how = {}) => show(path, 0, how.keep, how.changed, how.side, true), onAction: action,
                onRepository: base => { repo = base; changesTag = ''; refresh(); },
                // The owner commits. A teammate stages; only Full system access commits too. The owner’s app checks both.
                ...(lazy ? { git: async (action, paths, message) => {
                    try {
                        if (action !== 'refresh') await live(c.own ? 'git' : 'index', { workspace: w.id, owner: c.member, repo, action, paths, message, state: changesTag });
                        return true;
                    } catch (e) { showToast(e.message, 'error'); return false; }
                    finally { changesTag = ''; try { take(await look(tree.watched(), '', action === 'refresh')); } catch (e) { showToast(e.message, 'error'); } }
                } } : {}),
                onSelect: path => { if (typeof window.Changes?.scope === 'function') try { window.Changes.scope(w.id, path); } catch { /* the Changes panel decides itself */ } },
                ...(lazy ? { first, load: (folder, after) => page({ folder, after }), find: words => live('files', { workspace: w.id, owner: c.member, find: words }) } : {}) });
            if (lazy && first) tree.setChanged(got.changed?.files || [], got.changed?.repo_path, got.changed?.pending, got.changed?.cut, got.changed?.totals);
            if (lazy && first) showGit(got.changed);
            else changesTag = '';  // a new tree: the changed files once more
            first = null;
        };
        access();
        plant();
        /** What every answer brings besides the folders: who is here, and the changed files. */
        function take(r) {
            if (r.changed && !r.changed.same) {
                changesTag = r.changed.tag;
                repo = r.changed.repo_path || '';  // the workspace's own, if the submodule is gone or not shared any more
                tree?.setChanged(r.changed.files || [], repo, r.changed.pending, r.changed.cut, r.changed.totals);
                showGit(r.changed);
            }
            if (r.changed?.pending || r.folders?.some(f => f.pending)) soon(1500);  // Git is still busy: its marks come a little later
        }
        if (lazy) changesTag = got.changed?.same ? '' : got.changed?.tag || '';
        const known = () => lazy ? tree.known() : all;
        const info = path => lazy ? tree.info(path) : all.find(f => f.path === path);
        const there = path => lazy ? tree.exists(path) : all.some(f => f.path === path && f.status !== 'deleted');
        /** What is wrong with a new name. In a large workspace the folders on its way are read first, as they are now. */
        const badNow = async path => {
            if (lazy) { await refresh(); if (!closed) await tree.ensure(path); }
            return kit.badName(path, known(), rights.exceptions);
        };
        // A reply started before an access change must not restore outdated rights.
        let accessVersion = 0, removals = 0;  // removals: the channel said access was taken away (no more tries then)
        let lastRefreshError = '';
        async function refresh() {
            if (detached) return;
            const version = accessVersion;
            let got;
            try { got = await (lazy ? look(tree.watched(), changesTag) : live('files', { workspace: w.id, owner: c.member, known: tag })); } catch (e) {
                if (closed || version !== accessVersion) return;
                if (e.status === 403 || e.status === 404) gone(e.message);
                else if (e.message !== lastRefreshError && origin === activeChannel) {
                    lastRefreshError = e.message;
                    showToast(e.message, 'error');
                }
                return;
            }
            if (closed || version !== accessVersion) return;
            lastRefreshError = '';
            active?.answers?.();  // messages missed without a connection
            crowd = got.people || {};
            allowed = got.members || [];
            const other = refused || JSON.stringify(rights) !== JSON.stringify(got.rights) || holdsSystem() !== wasSystem;
            refused = false;
            lostReason = '';
            if (lazy) {
                if (other) {
                    rights = got.rights;
                    access();
                    plant();  // what can be done with a file depends on it; the tree asks for its folders again
                    for (const t of tabs.values()) t.rights?.();
                } else {
                    for (const f of got.folders || []) tree.setFolder(f.folder, f);
                    take(got);
                }
                return draw();
            }
            if (got.same && !other) { for (const t of tabs.values()) t.revive(); return people(); }
            if (!got.same) { all = got.files; tag = got.tag; }
            if (other) {
                rights = got.rights;
                access();
                plant();  // what can be done with a file depends on it
                for (const t of tabs.values()) t.rights?.();
            }
            draw();
        }
        function draw() {
            if (!lazy) tree.update({ files: all, changed: all.filter(f => f.status), rights });
            for (const t of tabs.values()) t.revive();
            tree.setUnsaved([...tabs.values()].filter(t => t.dirty()).map(t => t.path));
            people();
        }
        /** For @ in a discussion: people who may open these files, and agents of them or of this person. */
        function mentions() {
            const may = new Set(allowed.map(n => n.toLowerCase())), others = new Set((window.Shared?.people?.() || []).map(n => n.toLowerCase()));
            return getMentionCandidates().filter(m => {
                const name = m.name.toLowerCase(), [owner, agent] = name.split('/');
                return name !== 'all agents' && (agent ? may.has(owner) : !others.has(name) || may.has(name));
            });
        }
        /** Everyone in this workspace now. A click goes to where that person is. */
        function people() {
            const seen = new Map(), here = { ...crowd };
            for (const t of tabs.values()) if (t.people) here[t.path] = t.people;
            narrow = main.clientWidth < 640;
            const now = JSON.stringify([narrow, Object.entries(here).map(([path, list]) => [path, list.map(p => [p.member, p.name, p.writing])])]);
            if (now === shown) return;  // only a cursor moved
            shown = now;
            for (const [path, list] of Object.entries(here)) for (const p of list) {
                const before = seen.get(p.member);
                if (!before || p.writing && !before.writing) seen.set(p.member, { ...p, path });
            }
            tree.setPeople(here);
            const everyone = [...seen.values()], room = narrow ? 2 : 6;
            faces.replaceChildren(...everyone.slice(0, everyone.length > room ? room - 1 : room).map(p => {
                const b = button('', () => follow(p), 'workspace-face');
                LivePeople.show(b, [p], origin, 1);
                b.title = `${p.name} · ${p.path}${p.writing ? ' · writes' : ''}`;
                b.setAttribute('aria-label', `Go to ${p.name} in ${p.path}`);
                return b;
            }));
            if (everyone.length <= room) {
                crowdBox.hidden = true;
                crowdBox.replaceChildren();
                return;
            }
            function renderList() {
                more.setAttribute('aria-expanded', !crowdBox.hidden);
                if (crowdBox.hidden) return crowdBox.replaceChildren();
                crowdBox.replaceChildren(...everyone.map(p => button(`${p.name} · ${p.path}${p.writing ? ' · writes' : ''}`, () => {
                    crowdBox.hidden = true;
                    renderList();
                    follow(p);
                }, 'workspace-crowd-row')));
            }
            const more = button(`+${everyone.length - room + 1}`, () => {
                crowdBox.hidden = !crowdBox.hidden;
                renderList();
            }, 'workspace-face more');
            more.title = 'Everyone who is here';
            more.setAttribute('aria-label', more.title);
            faces.append(more);
            renderList();
        }
        async function follow(p) {
            const t = await show(p.path, 0, true);
            const there = t?.people?.find(q => q.member === p.member && Number.isInteger(q.head));
            if (there) t.editor?.goTo?.(there.head);
        }

        /** To a message in the chat. The files stay open beside it; where there is no room for both, they are closed, after a question if text waits. */
        async function toChat(r, control) {
            const leave = { get open() { return !closed; }, stays: true, async close() {
                if (innerWidth <= 900) return close();
                beside(true);
                for (let i = 0; i < 3; i++) await new Promise(requestAnimationFrame);  // the chat has its width now: the rows stay where they are
            } };
            if (window.Shared?.is(origin)) return Shared.openSearchHit(origin, r.id, leave, control);
            if (!hasMessage(r.id)) await Busy.run(control, 'Opening message…', () => loadHistoryHit(origin, r.id, leave));
            if (closed || origin !== activeChannel) return;
            if (!hasMessage(r.id)) return showToast('This message is no longer available.', 'error');
            if (await leave.close() !== false) requestAnimationFrame(() => scrollToMessage(r.id, true));
        }

        // --- Search in all files ---
        (() => {
            // The box looks like the shared search (static/find-bar.js, find.css): Aa, ab and .* inside it, "…" for files to include and exclude.
            const form = el('form', 'find-bar workspace-find-form'), box = el('div', 'fb-box'), find = el('input', 'workspace-find fb-text'), list = el('div', 'workspace-hits'), say = el('p', 'review-dim');
            find.placeholder = 'Search in all files';
            find.setAttribute('aria-label', find.placeholder);
            find.maxLength = 200;
            find.autocomplete = 'off';
            find.spellcheck = false;
            say.setAttribute('role', 'status');
            const opts = { case: false, word: false, regex: false }, switches = {}, toggles = el('div', 'fb-switches');
            let regexOff = false;
            for (const [name, text, label, letter] of [['case', 'Aa', 'Match case', 'C'], ['word', 'ab', 'Match whole word', 'W'], ['regex', '.*', 'Use regular expression', 'R']]) {
                const b = button(text, () => flip(name), 'fb-switch fb-' + name);
                b.dataset.switch = name;
                b.setAttribute('aria-label', label);
                b.setAttribute('aria-keyshortcuts', 'Alt+' + letter);
                b.setAttribute('aria-pressed', 'false');
                b.title = label + ' (Alt+' + letter + ')';
                switches[name] = b;
                toggles.append(b);
            }
            box.append(find, toggles);
            box.onmousedown = e => { if (e.target === box) { e.preventDefault(); find.focus(); } };
            const more = button('…', () => { const open = more.getAttribute('aria-expanded') !== 'true'; more.setAttribute('aria-expanded', String(open)); extra.hidden = !open; if (open) include.focus(); }, 'fb-filter-toggle workspace-find-more');
            more.title = 'Files to include or exclude';
            more.setAttribute('aria-label', more.title);
            more.setAttribute('aria-expanded', 'false');
            const top = el('div', 'workspace-find-top'), extra = el('div', 'workspace-find-extra');
            top.append(box, more);
            extra.hidden = true;
            const field = (text, hint) => {
                const label = el('label', 'fb-note', text), input = el('input', 'fb-facet-find');
                Object.assign(input, { type: 'text', placeholder: hint, maxLength: 1000, autocomplete: 'off', spellcheck: false });
                input.oninput = () => { saveSearch(); clearTimeout(timer); timer = setTimeout(run, 300); };
                label.append(input);
                extra.append(label);
                return input;
            };
            const include = field('files to include', 'e.g. src/**, *.c'), exclude = field('files to exclude', 'e.g. build/**, *.min.js');
            function flip(name) {
                if (name === 'regex' && regexOff) return;
                opts[name] = !opts[name];
                switches[name].setAttribute('aria-pressed', String(opts[name]));
                saveSearch();
                run();
            }
            function noRegex() {
                regexOff = true;
                opts.regex = false;
                switches.regex.disabled = true;
                switches.regex.setAttribute('aria-pressed', 'false');
                switches.regex.title = 'Regular expressions are not available here: install google-re2.';
            }
            find.onkeydown = e => {
                if (!e.altKey || e.ctrlKey || e.metaKey) return;
                const name = { KeyC: 'case', KeyW: 'word', KeyR: 'regex' }[e.code];
                if (name) { e.preventDefault(); flip(name); }
            };
            let turn = 0, timer;
            const run = async () => {
                const words = find.value, mine = ++turn;
                clearTimeout(timer);
                box.classList.remove('fb-invalid');
                if (words.trim().length < 2) { list.replaceChildren(); say.textContent = words ? 'Type at least two letters.' : ''; return; }
                say.textContent = 'Searching…';
                let got;
                try {
                    got = await live('search', { workspace: w.id, owner: c.member, words, ...opts, include: include.value, exclude: exclude.value });
                } catch (e) {
                    if (mine !== turn) return;
                    if (/regex unavailable/i.test(e.message)) noRegex();
                    if (/regex/i.test(e.message)) box.classList.add('fb-invalid');
                    say.textContent = e.message;
                    list.replaceChildren();
                    return;
                }
                if (got.regex === false && !regexOff) noRegex();
                if (mine !== turn || closed) return;
                const n = got.files.reduce((n, f) => n + f.lines.length, 0);
                say.textContent = !n ? (got.cut ? 'Nothing found in the first seconds. Search for a more exact word.' : 'Nothing found.') : `${n} ${n === 1 ? 'line' : 'lines'} in ${got.files.length} ${got.files.length === 1 ? 'file' : 'files'}${got.cut ? '. There are more: type more letters.' : ''}`;
                list.replaceChildren(...got.files.map(f => {
                    const group = el('div', 'workspace-hit'), name = el('strong', '', f.path);
                    if (f.ignored) name.dataset.ignored = 'true';
                    group.append(name, ...f.lines.map(l => {
                        const b = button('', () => show(f.path, l.line), 'workspace-hit-line');
                        b.append(el('span', 'review-dim', String(l.line)), el('span', 'workspace-hit-text'));
                        // Every match of the line is marked, as in VS Code (UTF-16 ranges; an older app sends only at/size).
                        const ranges = Array.isArray(l.ranges) && l.ranges.length ? l.ranges : [[l.at, l.at + l.size]];
                        let done = 0;
                        for (const [from, to] of ranges) {
                            if (from < done || to <= from) continue;
                            const before = l.text.slice(done, from);
                            b.lastChild.append(done ? before : before.trimStart(), el('mark', '', l.text.slice(from, to)));
                            done = to;
                        }
                        b.lastChild.append(l.text.slice(done));
                        b.setAttribute('aria-label', `${f.path}, line ${l.line}`);
                        return b;
                    }));
                    return group;
                }));
            };
            find.oninput = () => { saveSearch(); clearTimeout(timer); timer = setTimeout(run, 300); };
            form.onsubmit = e => { e.preventDefault(); run(); };
            form.append(top, extra);
            searchBox.append(form, say, list);
            // The search as it was left: its words, Aa ab .*, the files to include or exclude.
            const was = kept.search;
            if (was) {
                find.value = String(was.words || '');
                for (const name of Object.keys(opts)) { opts[name] = !!was[name]; switches[name].setAttribute('aria-pressed', String(opts[name])); }
                include.value = String(was.include || '');
                exclude.value = String(was.exclude || '');
                if (include.value || exclude.value) { extra.hidden = false; more.setAttribute('aria-expanded', 'true'); }
            }
            saveSearch = () => store({ search: { words: find.value, ...opts, include: include.value, exclude: exclude.value, open: !searchBox.hidden } });
            searchNow = run;
        })();

        // --- New, renamed and deleted files ---
        async function change(files, note = '') {
            const body = { channel: origin, workspace: w.id, owner: c.member, note, files: files.map(f => ({ expected_review: rights.review, ...f })) };
            return Once.run(`change ${origin} ${w.id} ${c.member}`, body, sent => kit.ask('/change', sent), [note, files.map(f => ({ ...f, expected_review: '' }))]);
        }
        const readNow = path => kit.ask('/read', { channel: origin, workspace: w.id, owner: c.member, path });
        const said = (r, done) => showToast(r.said || (r.status === 'applied' ? done : `${c.name} gets your suggestion.`), 'success');
        function named(heading, label, start, act, say) {
            const box = kit.dialog(heading, d), form = el('form'), name = el('input'), field = el('label', 'workspace-extra', label), wrong = el('p', 'review-warn-text'), foot = el('div', 'review-share-row'), ok = button(say, null, 'review-main');
            name.maxLength = 1024;
            name.value = start;
            field.append(name);
            wrong.setAttribute('role', 'status');
            ok.type = 'submit';
            foot.append(el('span', 'review-words'), button('Cancel', () => box.close()), ok);
            form.append(field, wrong, foot);
            let checking = false, again = false;
            form.onsubmit = async e => {
                e.preventDefault();
                if (checking) { again = true; return; }  // pressed again while the folder is read
                let path;
                checking = true;
                try {
                    do {  // the name was changed and sent again meanwhile: the answer is about the name that is there now
                        again = false;
                        path = name.value.trim();
                        const said = !path ? 'Write a name.' : path === start ? '' : await badNow(path);
                        if (!again || name.value.trim() === path) { wrong.textContent = said; again = false; }
                    } while (again);
                } finally { checking = false; }
                if (wrong.textContent || path === start) return;
                try { if (await Busy.run(ok, 'Working…', () => act(path).then(() => true))) box.close(); } catch (error) { wrong.textContent = error.message; }
            };
            box.append(form);
            box.showModal();
            name.focus();
            name.setSelectionRange(start.lastIndexOf('/') + 1, start.length);
        }
        async function action(what, path, folder) {
            if (['rename', 'delete'].includes(what) && tabs.get(path)?.pending()) {
                showToast('Finish your pending edit or discussion first.');
                return;
            }
            if (what === 'new') return named('New file', 'Name with its folder, for example src/cart.py', folder && path ? path + '/' : '', async name => {
                if (suggests()) return manual(name, '', '');
                said(await change([{ path: name, op: 'create', version: '', text: '' }]), `${name} is there.`);
                await refresh();
                await show(name, 0, true);
            }, suggests() ? 'Write it' : 'Create');
            if (what === 'rename' && !folder) return named(suggests() ? 'Suggest a new name' : 'Rename file', 'New name with its folder', path, async name => {
                const f = await readNow(path);
                said(await change([{ path, op: 'delete', version: f.version, text: '' }, { path: name, op: 'create', version: '', text: f.text }], `Renamed ${path} to ${name}`), `Renamed to ${name}.`);
                if (suggests()) return;
                tabs.get(path)?.end();
                await refresh();
                await show(name, 0, true);
            }, suggests() ? 'Suggest' : 'Rename');
            if (what === 'delete' && !folder && confirm(`${suggests() ? 'Suggest deleting' : 'Delete'} ${path}?`)) try {
                const f = await readNow(path);
                said(await change([{ path, op: 'delete', version: f.version, text: '' }]), `${path} is deleted.`);
                if (!suggests()) tabs.get(path)?.end();
                await refresh();
            } catch (e) { showToast(e.message, 'error'); }
        }

        // --- Tabs ---
        async function show(path, line = 0, keep = false, changed = false, side = 'all', fromTree = false) {
            if (!path || closed || detached) return;
            let t = tabs.get(path);
            if (!t) {
                [...tabs.values()].find(t => t.preview && !t.pending())?.end();  // only looked at: the next file takes its place
                t = tab(path);
                tabs.set(path, t);
                stage.append(t.box);
            }
            if (keep || line) t.preview = false;
            select(t);
            const request = t.request = {};
            await (t.ready ||= t.start());
            if (closed || tabs.get(path) !== t || t.request !== request) return;
            if (changed || t.deleted) t.view('Changes', side);
            else if (fromTree || line) t.home();
            if (line) t.line(line);
            return t;
        }
        function select(t) {
            selectionChanged = true;
            active = t;
            t?.pull?.();
            for (const other of tabs.values()) other.box.hidden = other !== t;
            empty.hidden = !!t;
            tree.select(t?.path || null);
            strip();
        }
        function strip() {
            bar.replaceChildren(...[...tabs.values()].map(t => {
                const one = el('span', 'workspace-tab' + (t === active ? ' active' : '') + (t.preview ? ' preview' : '') + (t.dirty() ? ' dirty' : ''));
                const name = button(t.path.split('/').at(-1), () => select(t), 'workspace-tab-name'), x = button('×', () => t.close(), 'workspace-tab-x');
                name.setAttribute('role', 'tab');
                name.setAttribute('aria-selected', String(t === active));
                name.title = t.path;
                name.ondblclick = () => { t.preview = false; strip(); };
                name.onauxclick = e => { if (e.button === 1) { e.preventDefault(); t.close(); } };
                name.onkeydown = e => {
                    const list = [...tabs.values()], step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
                    if (step) { e.preventDefault(); select(list[(list.indexOf(t) + step + list.length) % list.length]); bar.querySelector('[aria-selected=true]')?.focus(); }
                    if (e.key === 'Delete') { e.preventDefault(); t.close(); }
                };
                x.setAttribute('aria-label', `Close ${t.path}`);
                one.append(name, x);
                return one;
            }));
            bar.querySelector('.active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
            store({ tabs: [...tabs.values()].filter(t => !t.preview).map(t => t.path).slice(-12), active: active?.path || '' });
        }

        /** One open file. */
        function tab(path) {
            const box = el('div', 'workspace-file'), tools = el('div', 'workspace-views'), state = el('span', 'workspace-state'), place = el('div', 'workspace-place'), view = el('div', 'workspace-view'), aside = el('div', 'workspace-aside');
            const client = crypto.randomUUID(), queue = [];
            let doc = '', editor = null, field = null, opened = null, note = null, feedback = null, items = [], hand = null, write = false, which = 'File', beat = 0, dead = false, over = false, opening = false, problem = '', reading = 0, seen = new Set(), replies = [], replied = 0;
            state.setAttribute('role', 'status');
            view.hidden = aside.hidden = true;
            box.dataset.path = path;
            tools.setAttribute('role', 'group');
            tools.setAttribute('aria-label', 'View');
            const views = {}, t = { path, box, preview: true, people: null, get editor() { return editor; } };
            const send = (op, data) => live(op, { doc, client, ...data });
            let saved = -1;
            const recovery = () => box.querySelector('.workspace-undone');
            const needsSave = () => write && (problem || editor?.version?.() > saved);
            const tell = (text, bad) => {
                if (text === 'Saved') {
                    if (recovery()) { text = 'Unsaved text'; bad = true; }
                    else if (problem) { text = 'Not saved: ' + problem; bad = true; }
                    else if (needsSave() || editor?.unsent?.()) text = 'Saving…';
                }
                state.textContent = text;
                state.classList.toggle('review-warn-text', !!bad);
            };
            t.dirty = () => !!(hand ? hand.changed() : editor?.unsent?.() || write && problem);
            t.pending = () => t.dirty() || !!(needsSave() || feedback?.hasDraft() || recovery());
            let wasDirty = false, asked = 0;
            const typed = () => {
                if (t.preview) { t.preview = false; strip(); }
                if (!hand && write) tell('Saving…');
                if (wasDirty !== t.dirty()) { wasDirty = t.dirty(); strip(); tree.setUnsaved([...tabs.values()].filter(t => t.dirty()).map(t => t.path)); }
            };

            t.start = async () => {
                box.replaceChildren(el('p', 'review-empty', 'Loading…'));
                const about = info(path), old = draft?.files?.find(f => f.path === path && f.op !== 'delete');
                if (about?.status === 'deleted') {
                    frame(['Changes']);
                    t.deleted = true;
                    tell('Deleted');
                    over = true;
                    return;
                }
                if (!about && old) return t.hand('', '', old.text);
                try { opened = await live('open', { workspace: w.id, owner: c.member, path, client, deltas: true }, () => dead); } catch (e) {
                    box.replaceChildren(el('p', 'review-empty', e.message), button('Try again', () => { t.ready = t.start(); }));
                    return;
                }
                if (dead || detached) return;
                doc = opened.doc;
                mount();
                if (old && suggests()) await suggest(old.text);
            };
            function frame(names) {
                tools.replaceChildren(...names.map(name => views[name] = button(name, () => t.view(which === name && views.File && name !== 'File' ? 'File' : name))), el('span', 'review-words workspace-path', path.split('/').slice(0, -1).join('/')), state);
                box.replaceChildren(tools, place, view, aside);
                box.classList.remove('split');
                view.hidden = aside.hidden = true;
                which = 'File';
                views.File?.setAttribute('aria-pressed', 'true');
                if (names.includes('Discussion') && !c.gone) {
                    const ask = button('Ask an agent', about);
                    ask.title = 'Writes the file and the selected lines into the message box';
                    tools.insertBefore(ask, tools.querySelector('.workspace-path'));
                }
            }
            function mount() {
                const { text, version, people: list } = opened;
                const discussing = which === 'Discussion', previous = [...box.querySelectorAll('.workspace-undone')];
                saved = opened.saved ?? -1;
                write = opened.write && !suggests();
                frame(['File', ...(window.MarkdownPreview && /\.(md|markdown)$/i.test(path) ? ['Preview'] : []), 'Changes', 'Discussion', 'Versions']);
                tools.after(...previous);
                place.replaceChildren();
                editor?.destroy();
                field?.done();
                field = editor = null;
                if (Editor) {
                    const holder = el('div', 'workspace-text code');
                    place.append(holder);
                    editor = Editor.mount(holder, { path, text, readOnly: !write, onChange: () => { typed(); if (which === 'Preview') { clearTimeout(reading); reading = setTimeout(preview, 150); } }, live: {
                        channel: origin, version, client,
                        push: (updates, version) => send('push', { updates, version }),
                        pull: since => send('pull', { since }).then(r => { if (!r.gone && !r.reset) came([{ t: 'people', people: r.people }, { t: 'feedback', items: r.feedback }, { t: 'write', write: r.write }]); return r; }),
                        cursor: (anchor, head, version) => send('cursor', { anchor, head, version }),
                        onReset: (text, version, why) => { const kept = editor.reset(text, version); if (kept != null) left(kept, why); },
                        onGone: again,
                        onRefused: (error, kept) => { editor.reset(kept.base, editor.version()); left(kept, error.message); },
                        onError: () => tell('Not connected. Keep this window open: new text is not saved until the connection is back.', true),
                        onFeedback: id => { t.view('Discussion'); feedback?.focus(id); },
                    } });
                } else {  // the editor could not be loaded: a plain box to read in
                    field = kit.textBox(null, path, text, true);
                    place.append(field);
                }
                feedback?.useEditor(editor);
                if (discussing) t.view('Discussion');
                came([{ t: 'people', people: list }, { t: 'feedback', items: opened.feedback }]);
                if (opened.saved === version) editor?.savedAt?.(version);
                for (const events of queue.splice(0)) came(events);
                problem = opened.problem || '';
                t.rights();
                if (problem) tell(`Not saved: ${problem}`, true);
            }
            t.canWrite = () => !!editor && write && !suggests();
            /** The file has the text that was suggested. */
            const taken = () => { const mine = opened && sent.get(key + '|' + path); return !!mine && mine.text === (editor?.getText() ?? opened.text).replace(/\r\n/g, '\n'); };
            /** What this person may do here, said in the line of the file. */
            t.rights = () => {
                if (hand || !editor && !field) return;
                tools.querySelector('.workspace-suggest')?.remove();
                const can = write && !suggests();
                editor?.setReadOnly(!can);
                if (!can && suggests() && rights.modify && opened) {
                    const b = button('Suggest a change', () => suggest(), 'review-main workspace-suggest');
                    tools.insertBefore(b, state);
                }
                tools.querySelector('.workspace-mine')?.remove();
                if (taken()) sent.delete(key + '|' + path);
                const mine = suggests() && opened && sent.get(key + '|' + path);
                if (mine) tools.insertBefore(button(`Your suggestion of ${mine.at}`, () => {
                    const box = kit.dialog(`${path}, as you suggested it at ${mine.at}`, d), text = kit.textBox(Editor, path, mine.text, true), foot = el('div', 'review-share-row');
                    box.classList.add('workspace-sent');
                    foot.append(el('span', 'review-words', `${c.name} has it. The file changes when ${c.name} accepts it.`), button('Close', () => box.close()));
                    box.append(text, foot);
                    box.addEventListener('close', () => text.done());
                    box.showModal();
                }, 'review-plain workspace-mine'), state);
                tell(can ? 'Saved' : rights.modify && !suggests() ? 'This file mixes two kinds of line ends and can only be read here. Ask your agent to change it.' : suggests() && rights.modify ? '' : 'Read only');
            };

            // --- What comes from the owner's app ---
            t.came = events => { if (editor || field) came(events); else if (!dead) queue.push(events); };
            function came(events) {
                for (const e of events) {
                    if (dead || detached) return;
                    if (e.t === 'update') { editor?.receive([e]); if (hand && e.client !== client) hand.older(); else if (taken()) t.rights(); }
                    else if (e.t === 'saved') {
                        if (e.version < saved) continue;
                        // A periodic pull can repeat the same acknowledgement before the first edit.
                        if (e.version > saved && !info(path)?.status) soon();
                        saved = e.version;
                        problem = '';
                        editor?.savedAt?.(saved);
                        if (write && !hand && !editor?.unsent?.()) {
                            if (wasDirty) typed();
                            tell('Saved');
                        }
                    }
                    else if (e.t === 'problem') { problem = e.why; tell(`Not saved: ${e.why}`, true); if (wasDirty !== t.dirty()) { wasDirty = t.dirty(); strip(); } }
                    else if (e.t === 'write') { if (write !== e.write) { write = e.write; t.rights(); soon(); } }
                    else if (e.t === 'people' && e.people) { t.people = e.people; editor?.setPeople?.(e.people); people(); }
                    else if (e.t === 'crowd') {
                        // Keep the order of existing clients, including multiple windows of one member.
                        const byClient = new Map(t.people?.map(p => [p.client, p]));
                        for (const id of e.gone || []) byClient.delete(id);
                        for (const p of e.set || []) byClient.set(p.client, p);
                        t.people = [...byClient.values()];
                        editor?.setPeople?.(t.people);
                        people();
                    }
                    else if (e.t === 'feedback' && e.items) {
                        if (!items.length && e.items.length) t.answers(0);
                        items = e.items;
                        editor?.setFeedback?.(items);
                        feedback?.update(items);
                        dot();
                    } else if (e.t === 'reset') { const kept = editor?.reset(e.text, e.version); if (kept != null) left(kept, e.why); }
                    else if (e.t === 'closed' && (!e.client || e.client === client)) ended(e.why, e.draft);
                }
            }
            t.doc = () => doc;
            /** The owner's app was started again, or forgot this window. The text typed here is put in again. */
            async function again() {
                if (dead || detached || opening || !doc) return;
                opening = true;
                const at = editor?.selection?.(), before = doc;
                tell('Connecting…');
                for (let wait = 500; !dead && !closed && !detached; wait = Math.min(wait * 2, 8000)) {
                    try { opened = await live('open', { workspace: w.id, owner: c.member, path, client, deltas: true }, () => dead); break; } catch (e) {
                        if (dead || detached || closed || e.status === 499) { opening = false; return; }  // cancelled: no more tries
                        if (e.status === 403 || e.status === 404) { opening = false; return ended(e.message); }
                        tell('Not connected. Keep this window open: new text is not saved until the connection is back.', true);
                        await new Promise(r => setTimeout(r, wait));
                    }
                }
                opening = false;
                if (dead || closed || detached || !doc) return;
                doc = opened.doc;
                // Taken now: this person could go on typing all the time. The owner's app may have ended before it saved.
                const kept = editor?.kept?.(), lost = kept && doc !== before && kept.unsaved && kept.saved === opened.text;
                if (lost) Object.assign(kept, { base: kept.saved, changes: null });
                mount();
                if (kept && (kept.unsent || lost) && kept.text !== opened.text) left(kept, 'The connection was interrupted.');
                else if (at) editor?.goTo?.(Math.min(at.head, opened.text.length));
            }
            /** Text that could not be sent stays in reach until this person decides. */
            function left(kept, why) {
                const text = kept.text ?? kept;
                function dismiss() {
                    say.remove();
                    if (state.textContent === 'Unsaved text') tell(write ? 'Saved' : 'Read only');
                    t.revive();
                }
                const say = el('div', 'workspace-undone');
                say.setAttribute('role', 'status');
                say.append(el('span', '', `${why || 'The file changed meanwhile.'} What you typed last was not saved.`));
                if (write) say.append(button('Put my text in', () => {
                    if (!write || !doc) return;
                    if (kept.text == null) editor.setText(text); else editor.putIn(kept);
                    dismiss();
                }, 'review-plain workspace-restore'));
                say.append(button('Copy my text', () => copyChatContent(text).then(() => showToast('Copied.', 'success'), () => showToast('Copying is not possible here.', 'error'))),
                    button('Leave it', dismiss));
                if (over && !c.own && !detached) {
                    const notice = say.querySelector('span');
                    const explain = reason => { notice.textContent = reason + ' Your edits were not saved. Copy your text before closing.'; };
                    explain('You no longer have access to this file.');
                    const currentCopy = async () => {
                        const info = await kit.ask('?channel=' + encodeURIComponent(origin));
                        return info.workspaces.find(item => item.id === w.id)?.copies.find(item => item.member === c.member);
                    };
                    const request = button('Ask for access', async () => {
                        request.disabled = true;
                        try {
                            const copy = await currentCopy();
                            if (closed || dead || !say.isConnected) return;
                            if (copy?.state === 'waiting') request.textContent = 'Waiting for approval';
                            else if (kit.canAsk(copy?.state)) {
                                await kit.ask('/ask', { channel: origin, workspace: w.id, owner: c.member });
                                request.textContent = 'Waiting for approval';
                            } else {
                                request.remove();
                                showToast('Check the current folder and permissions in Workspaces.', 'info');
                            }
                        } catch (error) {
                            request.disabled = false;
                            showToast(error.message, 'error');
                        }
                    });
                    say.append(request);
                    lostCopy().then(copy => {
                        if (closed || dead || !say.isConnected || request.disabled || !over) return;
                        if (copy?.state === 'removed') {
                            lostReason = kit.removedLabel(origin);
                            may.title = may.textContent = lostReason;
                            tell(lostReason, true);
                            explain(lostReason + '. Ask for access.');
                        } else if (copy?.state === 'declined' || copy?.state === 'moved') {
                            lostReason = copy.state === 'declined' ? 'Access denied by owner' : 'Folder changed';
                            may.title = may.textContent = lostReason;
                            tell(lostReason, true);
                            explain(copy.state === 'declined' ? 'The owner denied access to this workspace.' :
                                'The owner changed the folder. Ask for access to the new folder.');
                        } else if (copy?.state === 'waiting') {
                            request.disabled = true;
                            request.textContent = 'Waiting for approval';
                        } else if (copy?.state === 'allowed') {
                            explain(why || 'This file is unavailable.');
                        }
                    }).catch(() => {}); // Keep the neutral notice if the owner is offline.
                }
                tools.after(say);
                if (state.textContent === 'Saved') tell('Unsaved text', true);
            }
            t.ended = ended;
            /** `draft`: typed text the owner's app could not save before the access ended (Access removed from #channel). */
            function ended(why, draft) {
                if (!doc && !hand) return;
                clearInterval(beat);
                over = true;
                // What this person loses with the access, and only that, keeps the tab for recovery. For the owner, text that is
                // not in the file yet. For anyone else, only what they typed and never sent: text the owner's app already has
                // (theirs or the owner's) is saved by the owner's app, which goes on (VS Code Live Share closes the guest's editors).
                const own = !hand && write && editor?.kept?.(), mine = own && (c.own ? own.unsaved || problem : own.unsent);
                const kept = hand ? hand.changed() && hand.text() : mine ? own : typeof draft === 'string' && write ? draft : null;
                editor?.setReadOnly?.(true);
                tell(why, true);
                doc = '';
                write = false;
                for (const b of box.querySelectorAll('.workspace-restore')) b.remove();
                if (feedback?.hasDraft()) t.view('Discussion');
                feedback?.lock();
                for (const b of tools.querySelectorAll('button')) b.disabled = true;
                if (kept) left(kept, why);
                soon();
            }
            /** The file is there again, or the permission is: the tab goes on. Text that is still kept in it stays until it is decided. */
            async function resumeDiscussion() {
                if (opening || refused || closed) return;
                opening = true;
                try {
                    const fresh = await live('open', { workspace: w.id, owner: c.member, path, client, deltas: true }, () => dead);
                    if (dead || closed || refused || !over) return;
                    opened = fresh;
                    doc = fresh.doc;
                    over = false;
                    mount();
                    feedback?.unlock();
                    pulse();
                } catch (e) {
                    tell(e.message, true);
                } finally {
                    opening = false;
                }
            }
            t.revive = () => {
                if (detached || !over || dead || hand || there(path) === false) return;
                if (feedback?.hasDraft()) {
                    t.ready = resumeDiscussion();
                    return;
                }
                if (recovery()) return;
                over = false;
                feedback?.destroy();
                feedback = null;
                pulse();
                t.ready = t.start();
            };

            /** How a Markdown file reads, as it stands in the editor now. The same box stays, and with it the place in the text. */
            function preview() {
                if (dead || which !== 'Preview') return;
                let pane = view.querySelector('.workspace-preview');
                if (!pane) view.replaceChildren(pane = el('div', 'workspace-preview'));
                MarkdownPreview.show(pane, editor?.getText() ?? field?.value ?? '', { path, open: async to => (there(to) ?? (lazy ? await tree.ensure(to) : false)) ? show(to, 0, true) : showToast(`${to} isn’t in this workspace.`) });
            }
            // --- Beside the text ---
            let viewVersion = 0;
            t.view = (name, side = 'all') => {
                viewVersion++;
                which = name;
                for (const n in views) views[n].setAttribute('aria-pressed', String(n === name));
                place.hidden = ['Preview', 'Changes', 'Versions'].includes(name);
                view.hidden = !place.hidden;
                aside.hidden = name !== 'Discussion';
                box.classList.toggle('split', name === 'Discussion');
                view.replaceChildren();
                if (name === 'Preview') preview();
                if (name === 'Changes') changes(side, viewVersion);
                if (name === 'Versions') versions();
                if (name === 'Discussion') {
                    feedback ||= FileFeedback.open(aside, { items, editor, path, channel: origin, mentions, onDraft: dot, replies: inChat, toChat,
                        // The owner's app decides it, this only shows it.
                        mayClose: i => !!opened?.own || holdsSystem() || i.member === opened?.me && i.who === (window.Shared?.me(origin) || username),
                        send: data => send('feedback', data).then(r => {
                        if (r.gone) throw new Error('The file was opened again. Please send it once more.');
                        if (data.text && !r.stale) call(data.text, data.id || r.id).catch(e => showToast(`Your message is there, but the people in it were not told: ${e.message}`, 'error'));
                        return r;
                    }) });
                    feedback.update(items);
                    dot();
                }
                if (name === 'File') (editor || field)?.focus();
            };
            /** Who is named with @ gets a message in the channel. It says neither the name of the file nor what was written. */
            async function call(text, thread) {
                const low = text.toLowerCase(), names = mentions().map(m => m.name).filter(n => {
                    for (let at = low.indexOf('@' + n.toLowerCase()); at >= 0; at = low.indexOf('@' + n.toLowerCase(), at + 1))
                        if (!/[\w@]/.test(low[at - 1] || '') && !/[\w\/-]/.test(low[at + n.length + 1] || '')) return true;
                });
                // Named, but nobody gets a message: someone who may not open this file, or an agent this person may not ask.
                const missed = [...new Set([...text.matchAll(/(?:^|[\s(])@([\w.-]+(?:\/[\w.-]+)?)/g)].map(m => m[1].replace(/[.-]+$/, '')))]
                    .filter(n => !names.some(x => x.toLowerCase() === n.toLowerCase()));
                if (missed.length) showToast(`${missed.map(n => '@' + n).join(', ')} ${missed.length === 1 ? 'gets' : 'get'} no message: only people who may open this file, and agents you may ask, can be called here.`, 'info');
                if (!names.length) return;
                const tag = { type: 'workspace', id: w.id, name: w.name, label: Tags.word(w.name) || 'workspace', file: opened.mark, owner: c.own ? window.Shared?.me(origin) || username : c.name, ...(thread && { thread }) };
                await window.Shared.say(origin, `${names.map(n => '@' + n).join(' ')} please look at the discussion of a file in #${tag.label}.`, [tag]);
            }
            /** Agents that were called from here and answered in the chat: read from its messages again whenever some come or go. */
            t.answers = (wait = 300, deleted = []) => {
                if (deleted.length) replies = replies.filter(r => !deleted.includes(r.id) && !deleted.includes(r.call));
                clearTimeout(replied);
                replied = setTimeout(async () => {
                    if (dead || over || !items.length || !opened?.mark) return;
                    const mark = opened.mark;
                    let got;
                    // Older messages than the app keeps are asked for once; what is known of them stays.
                    try { got = await live('answers', { mark, since: t.old === mark ? 0 : items[0].at }); } catch { return; }
                    if (dead || over) return;
                    replies = [...(t.old === mark ? replies.filter(r => r.call < got.first) : []), ...got.answers].filter((r, i, all) => all.findIndex(x => x.id === r.id && x.call === r.call) === i);
                    t.old = mark;
                    feedback?.update(items);
                    dot();
                }, wait);
            };
            /** Without what an agent only wrote in the chat because it had answered here. */
            const inChat = () => replies.filter(r => r.reply || !items.some(i => (!r.thread || i.id === r.thread) &&
                i.answers.some(a => a.agent === r.agent && a.member === r.member && a.at >= r.asked && a.at <= r.at)));
            /** A dot for feedback that was not looked at yet. */
            function dot() {
                const said = inChat(), stamp = i => i.id + (i.answers.length + said.filter(r => r.thread === i.id).length);
                const open = items.filter(i => !i.done), loose = said.filter(r => !items.some(i => i.id === r.thread));
                if (which === 'Discussion') { items.forEach(i => seen.add(stamp(i))); loose.forEach(r => seen.add(r.id)); }
                const fresh = open.some(i => !seen.has(stamp(i))) || loose.some(r => !seen.has(r.id));
                if (!views.Discussion) return;
                views.Discussion.textContent = open.length ? `Discussion ${open.length}` : 'Discussion';
                if (feedback?.hasDraft()) views.Discussion.textContent += ' · Draft';
                views.Discussion.classList.toggle('news', fresh);
            }
            async function changes(side, version) {
                view.append(el('p', 'review-empty', 'Loading…'));
                try {
                    const got = await kit.ask('/read', { channel: origin, workspace: w.id, owner: c.member, path, want: 'changes', side });
                    if (dead || version !== viewVersion) return;
                    if ((got.side || 'all') !== side) throw Error('Update WingsDesk on the workspace owner’s computer to see this comparison.');
                    if (!got.diff) return view.replaceChildren(el('p', 'review-empty', side === 'all' ? 'Nothing changed since the last commit.' : 'No ' + side + ' changes.'));
                    Changes.workspaceDiff(view, got, path);
                } catch (e) { if (!dead && version === viewVersion) view.replaceChildren(el('p', 'review-empty', e.message)); }
            }
            /** Earlier texts. Bringing one back is a change like any other: everyone sees it, and it can be taken back the same way. */
            async function versions() {
                view.append(el('p', 'review-empty', 'Loading…'));
                let list;
                try { ({ versions: list = [] } = await send('versions')); } catch (e) { if (which === 'Versions') view.replaceChildren(el('p', 'review-empty', e.message)); return; }
                if (which !== 'Versions') return;
                if (!list.length) return view.replaceChildren(el('p', 'review-empty', 'No earlier versions yet. They are kept from the first change made here.'));
                const rows = el('div', 'workspace-versions'), text = el('div', 'workspace-version');
                rows.append(...list.map((v, i) => {
                    const b = button('', async () => {
                        rows.querySelectorAll('.active').forEach(r => r.classList.remove('active'));
                        b.classList.add('active');
                        let got;
                        try { got = await send('version', { id: v.id }); } catch (e) { text.replaceChildren(el('p', 'review-empty', e.message)); return; }
                        if (!b.classList.contains('active')) return;
                        const old = got.text.replace(/\r\n/g, '\n'), pane = el('div', 'workspace-text code'), foot = el('div', 'review-share-row');
                        foot.append(el('span', 'review-words', `${when(v.at)} · ${by(v)}`));
                        if (write) {
                            const back = button('Bring this version back…', () => {
                                if (!confirm(`Bring back ${path} as it was ${when(v.at)}? Everyone sees the change. The text of now stays in the list.`)) return;
                                t.view('File');
                                editor.setText(old);
                            }, 'review-main');
                            back.disabled = old === editor?.getText();
                            foot.append(back);
                        }
                        text.replaceChildren(foot, pane);
                        text.shown?.destroy();
                        text.shown = Editor?.mount(pane, { path, text: old, readOnly: true });
                        if (!Editor) pane.textContent = old;
                    }, 'review-item');
                    const words = el('span', 'review-item-words');
                    words.append(el('span', 'review-item-title', i ? when(v.at) : `${when(v.at)} (newest)`), el('span', 'review-dim', by(v)));
                    b.append(words);
                    return b;
                }));
                view.replaceChildren(rows, text);
                rows.firstChild.click();
            }
            const when = at => new Date(at * 1000).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
            const by = v => v.who.length ? v.who.join(', ') : 'before the first change here';

            // --- A suggestion, written apart from the common text ---
            async function suggest(text) {
                if (t.pending()) { showToast('Finish your pending edit or discussion first.'); return; }
                let f;
                try { f = await Busy.wait('Loading file…', readNow(path)); } catch (e) { showToast(e.message, 'error'); return; }
                if (!dead) t.hand(f.text, f.version, text);
            }
            t.hand = (text, version, start) => {
                const asked = rights.review, windows = /\r\n/.test(text), plain = text.replace(/\r\n/g, '\n'), made = !version, foot = el('div', 'review-share-row'), wrong = el('span', 'review-warn-text');
                editor?.destroy();
                editor = null;
                feedback?.destroy();
                feedback = null;
                frame(['File', 'Changes'].slice(0, made ? 1 : 2));
                t.preview = false;
                field = kit.textBox(Editor, path, plain, false);
                note = el('input', 'workspace-note');
                note.placeholder = 'What did you change, and why?';
                note.setAttribute('aria-label', note.placeholder);
                note.maxLength = 1000;
                wrong.setAttribute('role', 'status');
                const ok = button(`Suggest to ${c.name}`, async () => {
                    wrong.textContent = '';
                    try {
                        const r = await Busy.run(ok, `Sending to ${c.name}…`, () => change([{ path, op: made ? 'create' : 'modify', version, text: windows ? field.value.replace(/\n/g, '\r\n') : field.value, expected_review: asked }], note.value));
                        if (!r) return;
                        said(r, 'It is written.');
                        if (r.status !== 'applied' && !made) sent.set(key + '|' + path, { text: field.value, at: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) });
                        if (draft?.ref) { kit.ask('/seen', { channel: origin, ref: draft.ref }).catch(() => {}); draft = null; }
                        back();
                    } catch (e) { wrong.textContent = e.message; }
                }, 'review-main');
                const back = () => {
                    hand = null; field?.done(); field = null;
                    if (made) return t.end();
                    wasDirty = false;  // sent or left: no dot for unsent text any more
                    strip();
                    tree.setUnsaved([...tabs.values()].filter(t => t.dirty()).map(t => t.path));
                    t.ready = t.start();
                };
                hand = { changed: () => !!field && (made || field.value !== plain), text: () => field.value, older() { tell('The file was changed meanwhile. Open it again before you send.', true); } };
                place.replaceChildren(field);
                foot.append(note, wrong, button('Cancel', () => { if (!hand.changed() || confirm('Leave your suggestion? What you typed is lost.')) back(); }), ok);
                box.append(foot);
                field.oninput = () => { if (!Busy.is(ok)) ok.disabled = !made && field.value === plain; typed(); };
                if (start != null) field.value = start.replace(/\r\n/g, '\n');
                ok.disabled = !made && field.value === plain;
                if (draft?.reason) tools.after(el('p', 'review-dim workspace-why', `${c.name}: “${draft.reason}”`));
                tell(made ? 'New file, not sent yet' : 'Your suggestion, not sent yet');
                strip();
                field.focus();
            };

            function about() {
                const text = editor?.getText() ?? field?.value ?? '', at = editor?.selection?.();
                const from = at ? lineAt(text, at.from) : 0, to = at ? lineAt(text, Math.max(at.from, at.to - 1)) : 0;
                if (!d.classList.contains('with-chat') && innerWidth > 900) beside(true);
                else if (innerWidth <= 900) close();
                Tags.compose(`[your question] (in {w}, file ${path}${from ? `, ${from === to ? `line ${from}` : `lines ${from}–${to}`}` : ''})`, { id: w.id, name: w.name, owner: c.name });
            }
            t.home = () => { if (views.File && which !== 'File') t.view('File'); };
            t.line = line => { if (editor) editor.goTo?.(startOf(editor.getText(), line)); };
            t.end = () => {
                if (dead) return;
                dead = true;
                clearInterval(beat);
                clearTimeout(reading);
                clearTimeout(replied);
                if (doc) send('leave').catch(() => {});
                feedback?.destroy();
                view.querySelector('.workspace-version')?.shown?.destroy();
                editor?.destroy();
                field?.done?.();
                box.remove();
                const list = [...tabs.values()], at = list.indexOf(t);
                tabs.delete(path);
                if (closed) return;
                if (active === t) select([...tabs.values()][Math.min(at, tabs.size - 1)] || null); else strip();
                people();
            };
            t.close = () => {
                if (hand?.changed() && !confirm('Close this file? Your suggestion was not sent.')) return;
                if (!hand && t.pending() && !confirm('This file has unsaved text or an unsent discussion. Close anyway?')) return;
                t.end();
            };
            // Missed events are found here, and the owner's app learns that this window is still open.
            // A file that nobody looks at is asked for less often, but before the owner's app gives the window up (QUIET).
            const pulse = () => { clearInterval(beat); beat = setInterval(() => { if (t === active && !document.hidden || performance.now() - asked > 20000) t.pull(); }, 8000); };
            pulse();
            t.pull = async () => {
                if (!doc || hand || opening) return;
                asked = performance.now();
                const pulling = doc;
                try {
                    const r = await send('pull', { since: editor?.version?.() ?? 0 });
                    if (dead || hand || pulling !== doc || opening) return;
                    if (r.gone) return again();
                    if (r.reset) return came([{ t: 'reset', ...r.reset }]);
                    came([...(r.updates || []).map(u => ({ t: 'update', ...u })), { t: 'people', people: r.people }, { t: 'feedback', items: r.feedback }, { t: 'write', write: r.write }]);
                    if (r.problem) came([{ t: 'problem', why: r.problem }]);
                    else if (Number.isInteger(r.saved) && r.saved === editor?.version?.() &&
                             (r.saved > saved || problem || state.textContent.startsWith('Not connected')))
                        came([{ t: 'saved', version: r.saved }]);
                } catch (e) {
                    if (dead || hand || pulling !== doc || opening) return;
                    if (e.status === 403) ended(e.message);
                    else tell('Not connected. Keep this window open: new text is not saved until the connection is back.', true);
                }
            };
            return t;
        }
        async function manual(path, text, version) {
            const t = tab(path);
            tabs.set(path, t);
            stage.append(t.box);
            t.ready = Promise.resolve();
            select(t);
            t.hand(text, version, null);
        }

        // --- Opening and closing the window ---
        let timer = 0;
        const soon = (wait = 250) => { clearTimeout(timer); timer = setTimeout(refresh, wait); };
        const onLive = e => { for (const t of tabs.values()) if (t.doc() === e.doc || !t.doc()) if (t.doc()) t.came(e.events); };
        const news = { message: e => e.data?.channel === origin, shared_messages: e => e.key === origin, delete: () => !window.Shared?.is(origin), clear: () => !window.Shared?.is(origin), shared_removed: e => e.key === origin };
        const onNews = Object.entries(news).map(([type, here]) => [type, e => { if (here(e)) for (const t of tabs.values()) t.answers(300, e.ids); }]);
        const onAccess = e => {
            if (!(e.channels || [e.channel]).includes(origin)) return;
            accessVersion++;
            if (e.removed) removals++;
            if (!e.removed) return soon();
            clearTimeout(timer);
            refresh();
        };
        const onRemoved = e => {
            if (detached || !(e.removed || [e]).some(item =>
                item.channel === origin && String(item.workspace) === String(w.id))) return;
            accessVersion++;
            clearTimeout(timer);
            detached = true;
            unmountPair?.();
            unmountPair = null;
            shell?.destroy();
            shell = null;
            if (c.own) window.WorkspaceTerminal?.forget(origin, w.id);
            lostReason = 'Access removed from #' + (window.Shared?.label(origin) || origin) + '.';
            if (hasUnsaved()) {
                // Keep only the tabs needed for private recovery. Never reconnect this detached link.
                for (const t of [...tabs.values()]) if (!t.pending()) t.end();
                treeBox.hidden = searchBox.hidden = searchMode.hidden = true;
                clearInterval(every);
            }
            gone(lostReason);
        };
        const onFocus = () => { soon(); active?.pull?.(); };
        const every = setInterval(() => { if (!document.hidden) refresh(); }, 10000);
        function gone(why) {
            if (hasUnsaved()) {
                refused = true;  // the full list again when the permission is back
                tag = changesTag = '';
                may.title = may.textContent = lostReason || why;
                if (lazy) { rights = { ...rights, read: false }; plant(); } else tree.update({ files: [], changed: [], rights: {} });
                for (const t of tabs.values()) {
                    if (detached || t.doc()) t.ended(why);
                    if (detached) t.box.querySelectorAll('.review-share-row').forEach(row => { row.inert = true; });
                }
                // Decided again once every tab has ended: the owner's unsaved text, or a reconnect after the owner's app was
                // started again, makes a tab look busy until then, but only this person's own text keeps the window open.
                if (hasUnsaved()) return;
            }
            finish();
            showToast(why, 'info');
        }
        const hasUnsaved = () => [...tabs.values()].some(t => t.pending());
        function beforeUnload(event) {
            if (!hasUnsaved()) return;
            event.preventDefault();
            event.returnValue = true;
        }
        function close() {
            const left = [...tabs.values()].filter(t => t.pending());
            if (left.length && !confirm(`Close the workspace? ${left.length === 1 ? `${left[0].path} has` : `${left.length} files have`} text that was not sent.`)) return false;
            finish();
            return true;
        }
        function finish() {
            if (closed) return;
            closed = true;
            clearInterval(every);
            clearTimeout(timer);
            Hub.off('live_file', onLive);
            Hub.off('workspace_access', onAccess);
            Hub.off('workspace-access-removed', onRemoved);
            for (const [type, act] of onNews) Hub.off(type, act);
            removeEventListener('focus', onFocus);
            removeEventListener('beforeunload', beforeUnload);
            current = null;
            window.SideLists?.draw();
            for (const t of [...tabs.values()]) t.end();
            unmountPair?.();
            unmountPair = null;
            shell?.destroy();
            size.disconnect();
            tree.destroy();
            d.close();
        }
        d.addEventListener('cancel', e => { if (e.target === d && !close()) e.preventDefault(); });
        d.addEventListener('keydown', e => {
            if (detached || !(e.ctrlKey || e.metaKey) || e.altKey || e.isComposing) return;
            const k = e.key.toLowerCase();
            if (k === 'p' && !e.shiftKey) { e.preventDefault(); mode(false); tree.focusFind(); }
            else if (k === 'f' && e.shiftKey) { e.preventDefault(); mode(true); }
            else if (k === 's' && !e.shiftKey) { e.preventDefault(); if (active) showToast(active.box.querySelector('.workspace-note') ? 'Not sent yet. The button below sends it.' : active.canWrite?.() ? 'Saved by itself while you type.' : active.box.querySelector('.workspace-suggest') ? 'You can’t change this file directly. Click Suggest a change.' : 'You can only read this file. Nothing is saved.', 'info'); }
        });
        mode(false);
        if (!openReader(d)) { tree.destroy(); clearInterval(every); return; }
        unmountPair = window.TerminalPair?.mount({main, corner, channel:origin, w, c, onChange:guide});
        // The chat gets exactly what the window leaves free.
        const size = new ResizeObserver(() => requestAnimationFrame(() => {
            if (closed) return;
            resizeTree();
            const px = d.offsetWidth, room = document.getElementById('app-main'), few = main.clientWidth < 640;  // read first, then write
            if (Math.abs(parseFloat(room.style.getPropertyValue('--reader-px')) - px) > 1 || !room.style.getPropertyValue('--reader-px')) room.style.setProperty('--reader-px', px + 'px');
            if (few !== narrow) people();
        }));
        resizeTree();
        size.observe(d);
        beside(false);
        Hub.on('live_file', onLive);
        Hub.on('workspace_access', onAccess);
        Hub.on('workspace-access-removed', onRemoved);
        for (const [type, act] of onNews) Hub.on(type, act);
        addEventListener('focus', onFocus);
        addEventListener('beforeunload', beforeUnload);
        current = { hasUnsaved, is: (a, b, m) => a === origin && String(b) === String(w.id) && m === c.member, show: (path, line, view) => show(path, line, true).then(t => { if (view) t?.view?.(view); }), refresh, close, finish,
            /** Opened again from the left panel or its card: the files as at the start, without the chat. */
            start() { beside(false); active?.home(); } };
        window.SideLists?.draw();
        draw();
        strip();
        if (draft) for (const f of draft.files) { if (f.op !== 'delete') await show(f.path, 0, true); }
        else if (path) { const t = await show(path, line, true); if (view) t?.view?.(view); }
        else {
            for (const p of kept.tabs || []) {
                if (!(there(p) ?? await tree.ensure(p)) || closed) continue;  // its folder is read first in a large workspace
                // A user may have opened this file while its folder was loading. Keep their editor.
                if (tabs.has(p)) continue;
                const t = tab(p); t.preview = false; tabs.set(p, t); t.box.hidden = true; stage.append(t.box);
            }
            strip();
            if (!selectionChanged && tabs.has(kept.active)) await show(kept.active, 0, true);
        }
        if (kept.search?.open && !draft && !path) { mode(true); searchNow(); }  // the search was open when the window closed
        else if (!active) tree.focusFind();
        return current;
    }
    // Terminal permission is independent of file access. No editor or file API is
    // opened when the member has only terminal permission.
    function terminalOnly(w, c) {
        const channel = activeChannel;
        if (!window.TerminalPair?.active(channel, w.id, c.member).length) return;
        const d = el('dialog', 'review-dialog workspace-window');
        const body = el('div', 'review-body'), main = el('section', 'workspace-main');
        const top = el('div', 'workspace-top'), corner = el('div', 'workspace-corner');
        const name = c.name + '/' + w.name;
        d.setAttribute('aria-label', name);
        const x = button('×', () => closeReader(), 'review-x');
        x.setAttribute('aria-label', 'Close');
        corner.append(x);
        top.append(el('div', 'workspace-tabs', name), corner);
        main.append(top, el('div', 'workspace-stage'));
        body.append(main);
        d.append(body);
        if (!openReader(d)) return;
        const destroy = TerminalPair.mount({main, corner, channel, w, c});
        d.addEventListener('cancel', destroy, {once:true});
    }
    window.WorkspaceWindow = { open, terminalOnly, current: () => current, shows: (id, member) => !!current?.is(activeChannel, id, member) };
})();
