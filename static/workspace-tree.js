// No file access here. The workspace window supplies what it may show: either a whole list (`update`), or, for a workspace of
// any size, one folder at a time (`load`, `setFolder`): the top at the start, a folder when it is unfolded. `find` asks the owner's
// app for file names in folders that were never opened.
window.WorkspaceTree = (() => {
    const instances = new WeakMap(), memory = new Map();
    const compare = new Intl.Collator(undefined, {numeric: true, sensitivity: 'base'}).compare;
    const height = 28;
    let serial = 0;
    const statuses = new Map([['added','A'], ['modified','M'], ['deleted','D'], ['conflicted','!']]);
    const glyphs = {
        folder: 'M2 5h7l2 2h11v13H2z', file: 'M5 2h9l5 5v15H5z M14 2v6h5',
        badge: 'M5 1h14q4 0 4 4v14q0 4-4 4H5q-4 0-4-4V5q0-4 4-4Z',
        arduino: 'M12 12C4-2-4 19 6 18c6 0 8-16 14-11 5 5 0 19-8 5M4 12h4m8 0h4m-2-2v4',
        markdown: 'M1 5h22v14H1zM5 15V9l3 4 3-4v6m6-6v6m-3-3 3 3 3-3',
        text: 'M5 2h10l4 4v16H5zM8 9h8M8 13h8M8 17h5',
        terminal: 'M2 4h20v16H2zM6 9l3 3-3 3m6 0h5',
        config: 'M3 6h8m5 0h5M3 12h3m5 0h10M3 18h10m5 0h3M11 4h5v4h-5zM6 10h5v4H6zM13 16h5v4h-5z',
        database: 'M3 6a9 4 0 1 0 18 0a9 4 0 1 0-18 0v12a9 4 0 0 0 18 0V6M3 12a9 4 0 0 0 18 0',
        diff: 'M2 7h9M6.5 2.5v9M13 17h9M18 3 6 21',
        image: 'M2 3h20v18H2zM2 17l5-5 4 4 5-6 6 7M7 8h1',
        git: 'M12 1l11 11-11 11L1 12zM8 5l8 8M12 9v8m-1 0h2m2-4h2',
        archive: 'M4 2h16v20H4zM10 5h2m0 3h2m-4 3h2m0 3h2m-4 3h4v2h-4z',
        code: 'M8 6l-6 6 6 6m8-12 6 6-6 6M14 3l-4 18',
        fold: 'M5 4h14M5 20h14M8 8l4 4 4-4m-8 8 4-4 4 4',
        submodule: 'M2 5h7l2 2h11v13H2z M16 10l3.5 3.5-3.5 3.5-3.5-3.5z', repo: 'M2 5h7l2 2h11v13H2z M13 12h7v5h-7z',
        close: 'M5 5l14 14M19 5L5 19',
        new: 'M12 4v16M4 12h16', find: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6',
    };
    // Fixed local artwork only. File names never become markup or network URLs.
    const types = new Map();
    for (const [keys, name, mark, tone] of [
        ['c','C','C','blue'], ['h','C header','H','violet'],
        ['cpp cxx cc','C++','C++','blue'], ['hpp hxx hh','C++ header','H++','violet'],
        ['ino','Arduino','arduino','teal'], ['py pyw pyi','Python','Py','yellow'],
        ['js mjs cjs','JavaScript','JS','yellow'], ['ts mts cts','TypeScript','TS','blue'],
        ['jsx','JSX','JSX','teal'], ['tsx','TSX','TSX','blue'], ['vue','Vue','V','green'],
        ['html htm','HTML','code','orange'], ['xml','XML','code','teal'],
        ['css','CSS','#','blue'], ['less','Less','Le','blue'], ['scss sass','Sass','S','pink'],
        ['json jsonc','JSON','{}','yellow'], ['yaml yml','YAML','Y','pink'],
        ['toml','TOML','T','orange'], ['ini properties cfg conf','Configuration','config','muted'],
        ['md markdown','Markdown','markdown','blue'], ['txt log rst','Text','text','muted'],
        ['sh bash zsh','Shell','terminal','green'], ['ps1 psm1 psd1','PowerShell','terminal','blue'],
        ['rs','Rust','R','orange'], ['go','Go','Go','teal'], ['java','Java','J','orange'],
        ['cs','C#','C#','violet'], ['swift','Swift','Sw','orange'], ['kt kts','Kotlin','K','violet'],
        ['scala','Scala','Sc','pink'], ['dart','Dart','D','teal'], ['php phtml','PHP','php','violet'],
        ['pl pm','Perl','Pl','blue'], ['r','R','R','blue'], ['rb','Ruby','Rb','pink'], ['lua','Lua','Lu','blue'],
        ['v vh','Verilog','V','violet'], ['sv svh','SystemVerilog','SV','violet'],
        ['vhd vhdl','VHDL','VH','teal'], ['s asm','Assembly','ASM','orange'],
        ['sql sqlite db sqlite3','Database','database','blue'], ['diff patch','Diff','diff','green'],
        ['cmake cmakelists.txt','CMake','CM','green'], ['makefile gnumakefile mk','Make','Mk','orange'],
        ['dockerfile','Docker','D','blue'], ['.gitignore .gitattributes .gitmodules','Git','git','orange'],
        ['svg','SVG','image','yellow'], ['png jpg jpeg webp bmp gif ico','Image','image','violet'],
        ['zip tar gz bz2 7z','Archive','archive','yellow'], ['pdf','PDF','PDF','pink'],
    ]) for (const k of keys.split(' ')) types.set(k,{name,mark,tone});

    function fileIcon(filename) {
        const lower = filename.toLowerCase();
        const dot = lower.lastIndexOf('.');
        const key = lower === 'cmakelists.txt' || lower === 'dockerfile' || lower === 'makefile' || lower === 'gnumakefile' || dot === 0
            ? lower : dot > 0 ? lower.slice(dot + 1) : '';
        const type = types.get(key);
        if (!type) return icon('file');
        const svg = icon(glyphs[type.mark] ? type.mark : 'badge');
        svg.classList.add('wt-file', 'wt-' + type.tone);
        svg.dataset.type = type.name;
        if (!glyphs[type.mark]) {
            svg.classList.add('wt-badge');
            const text = document.createElementNS(svg.namespaceURI, 'text');
            text.setAttribute('x','12');
            text.setAttribute('y','12.5');
            text.setAttribute('font-size',type.mark.length === 3 ? '9' : type.mark.length === 2 ? '13' : '16');
            text.textContent = type.mark;
            svg.append(text);
        }
        return svg;
    }
    function icon(kind) {
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        svg.setAttribute('viewBox','0 0 24 24');
        svg.setAttribute('aria-hidden','true');
        const path = document.createElementNS(svg.namespaceURI, 'path');
        path.setAttribute('d', glyphs[kind]);
        svg.append(path);
        return svg;
    }
    function el(tag, cls, text) {
        const n = document.createElement(tag);
        n.className = cls;
        if (text != null) n.textContent = text;
        return n;
    }
    function gitButton(action, path, title) {
        const b = el('button', 'wt-git', action === 'stage' ? '+' : '−');
        b.type = 'button';
        b.tabIndex = -1;  // the row itself is reached with the keyboard; + and − are also its keys
        b.dataset.git = action + (path ? '' : '_all');
        if (path) b.dataset.path = path;
        b.title = title + (path ? ' ' + path : '');
        b.setAttribute('aria-label', b.title);
        return b;
    }
    function tool(kind, title, action) {
        const b = el('button', 'wt-tool');
        b.type = 'button';
        b.title = title;
        b.setAttribute('aria-label', title);
        b.append(icon(kind));
        b.onclick = action;
        return b;
    }
    const LIMIT = 50000;  // entries of one folder at most: one huge flat folder must not stop the page
    function mount(element, {key, channel, rights, onOpen, onAction, onSelect, onRepository, load, find, first, git}) {
        instances.get(element)?.destroy();
        const uid = 'wt-' + (++serial);
        const state = memory.get(key) || {expanded: new Set(), split: 50, scroll: [0,0]};
        let root, paths, active = '', unsaved = new Set(), people = new Map();
        let peopleNow = '';
        let files = [], changed = [], totals = null, query = '', menu, disposed = false;
        let repository = '', waiting = false, cut = false;  // whose changed files are listed: a submodule's path, '' for the workspace's own
        let found = null, finding = false, findTimer = 0, findTurn = 0;  // the owner's answer for Find a file
        const lazy = typeof load === 'function';
        // Git as in VS Code: stage and unstage a file or a whole group, fold the groups, refresh, commit. Only when the window gives `git`.
        const canGit = typeof git === 'function';
        let gitOn = false;  // shown only once the owner's app says the repository can take it (setGit)
        const folded = state.folded || (state.folded = new Set());
        let gitBusy = false;
        const pane = el('div','wt-pane'), head = el('div','wt-head');
        const search = el('label','wt-search'), input = el('input','wt-find');
        input.type = 'search';
        input.placeholder = 'Find a file by name';
        input.title = 'Type part of a file name or path. To find text inside files, use Search.';
        input.setAttribute('aria-label', 'Find a file by name or path');
        input.autocomplete = 'off';
        input.spellcheck = false;
        search.append(icon('find'), input);
        const suggest = rights.review === 'before';
        const create = folder => onAction('new', folder, true);
        head.append(search);
        if (rights.create) head.append(tool('new', suggest ? 'Suggest a new file' : 'New file', () => create('')));
        head.append(tool('fold', 'Collapse folders', () => {
            input.value = query = '';
            state.expanded.clear();
            rebuild();
        }));
        function section(label, index) {
            const box = el('div', 'wt-scroll'), pad = el('div','wt-pad');
            box.id = uid + '-' + index;
            box.tabIndex = 0;
            box.setAttribute('role','tree');
            box.setAttribute('aria-label', label);
            box.append(pad);
            const part = {box, pad, index, rows: [], current: 0, first: -1};
            box.onscroll = () => paint(part);
            box.onkeydown = event => keys(event, part);
            box.onfocus = () => { if (box.matches(':focus-visible')) reveal_(part); };
            box.onclick = event => {
                const act = event.target.closest('[data-git]');
                if (act) { event.stopPropagation(); return gitDo(act.dataset.git, act.dataset.path ? [act.dataset.path] : []); }
                const n = event.target.closest('[data-row]');
                if (!n) return;
                const h = part.rows[Number(n.dataset.row)];
                if (gitOn && h?.heading && h.group) { folded.has(h.group) ? folded.delete(h.group) : folded.add(h.group); return rebuild(); }
                part.current = Number(n.dataset.row);
                if (part.rows[part.current]?.folder && event.detail > 1) return;
                activate(part, event.detail > 1);
            };
            box.oncontextmenu = event => {
                event.preventDefault();
                const n = event.target.closest('[data-row]');
                if (n) part.current = Number(n.dataset.row);
                const row = n ? part.rows[part.current] : null;
                context(part, row?.note ? null : row, event.clientX, event.clientY);
            };
            return part;
        }
        const tree = section('Files', 0), changes = section('Changed files', 1);
        const top = el('div','wt-section'), bottom = el('div','wt-section');
        const title = el('div','wt-title'), heading = el('span','wt-heading-name','Changed files'), count = el('span','wt-count');
        heading.title = heading.textContent;
        const back = el('button','wt-back','All');
        back.type = 'button';
        back.title = 'Show the changes of the whole workspace';
        back.setAttribute('aria-label', back.title);
        back.onclick = () => { choice++; follow(''); changes.box.focus(); };
        back.hidden = true;
        title.append(heading, count, back);
        top.append(head, tree.box);
        bottom.append(title, changes.box);
        let message, commit, again, commitBox;
        if (canGit) {
            again = el('button', 'wt-git wt-refresh', '⟳');
            again.hidden = true;
            again.type = 'button';
            again.title = 'Refresh the changed files';
            again.setAttribute('aria-label', again.title);
            again.onclick = () => gitDo('refresh', []);
            title.append(again);
            const box = commitBox = el('div', 'wt-commit');
            box.hidden = true;
            message = el('textarea', 'wt-commit-message');
            message.rows = 2;
            message.placeholder = 'Message (Ctrl+Enter to commit)';
            message.setAttribute('aria-label', 'Commit message');
            commit = el('button', 'wt-commit-button', 'Commit');
            commit.type = 'button';
            commit.onclick = () => gitDo('commit', [], message.value.trim());
            message.oninput = () => commitState();
            message.onkeydown = e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); if (!commit.disabled) commit.click(); } };
            box.append(message, commit);
            title.after(box);
        }
        function commitState() {
            if (!commit) return;
            const staged = changed.filter(f => f.staged).length;
            commit.disabled = gitBusy || !staged || !message.value.trim();
            commit.title = !staged ? 'Stage files first (+)' : !message.value.trim() ? 'Write a commit message first' : `Commit ${staged} staged file${staged === 1 ? '' : 's'}`;
        }
        // Clicks are done one after the other, in the order made: a quick second click is never lost.
        // Waiting clicks are dropped when the list moves to another repository or a click finds the files changed (409):
        // they were made for a list that is no longer shown.
        let gitChain = Promise.resolve(), gitTurn = 0;
        function gitDo(action, paths, text = '') {
            if (!gitOn) return;
            if (action === 'commit' && (commitBox.hidden || commit.disabled)) return;
            const turn = gitTurn, from = repository;
            gitChain = gitChain.then(() => turn === gitTurn && from === repository ? gitRun(action, paths, text) : undefined);
            return gitChain;
        }
        async function gitRun(action, paths, text) {
            if (disposed) return;
            gitBusy = true;
            pane.classList.add('wt-git-busy');
            commitState();
            try {
                const done = await git(action, paths, text);
                if (done === false) gitTurn++;
                // Text typed while the commit was running is kept; only the message that was committed goes.
                else if (action === 'commit' && message.value.trim() === text) message.value = '';
            } finally {
                gitBusy = false;
                pane.classList.remove('wt-git-busy');
                commitState();
            }
        }
        const split = el('div','wt-split');
        split.tabIndex = 0;
        split.setAttribute('role','separator');
        split.setAttribute('aria-orientation','horizontal');
        split.setAttribute('aria-label','Resize file lists');
        split.setAttribute('aria-controls',tree.box.id + ' ' + changes.box.id);
        split.setAttribute('aria-valuemin','15');
        split.setAttribute('aria-valuemax','85');
        function resize(value) {
            state.split = Math.min(85, Math.max(15, value));
            pane.style.setProperty('--wt-top', state.split + '%');
            split.setAttribute('aria-valuenow', Math.round(state.split));
        }
        resize(state.split);
        window.DragLine.on(split, start => {
            const height = pane.getBoundingClientRect().height, before = state.split;
            return height ? {
                at(e) {
                    return Math.min(85, Math.max(15, before + (e.clientY - start.clientY) * 100 / height));
                },
                apply: resize,
                undo() { resize(before); },
            } : null;
        });
        split.ondblclick = () => resize(50);
        split.onkeydown = e => {
            const v = {ArrowUp: state.split-5, ArrowDown: state.split+5, Home: 15, End: 85, Enter: 50}[e.key];
            if (typeof v === 'number') { e.preventDefault(); resize(v); }
        };
        pane.append(top, split, bottom);
        element.replaceChildren(pane);

        function node(parent, path, folder) {
            const name = path.slice(path.lastIndexOf('/') + 1);
            return {path, name, folder, parent, level: parent.level + 1, lower: path.toLowerCase(), status: null,
                children: folder ? new Map() : null, loaded: !lazy};
        }
        function order(item) {
            item.sorted = Array.from(item.children.values()).sort((a,b) => Number(b.folder)-Number(a.folder) || compare(a.name,b.name));
            item.sorted.forEach((c,i) => { c.pos=i+1; c.size=item.sorted.length; });
        }
        function drop(item) {
            for (const child of item.children?.values() || []) { paths.delete(child.path); drop(child); }
        }
        function takeChanged(list) {
            changed = (list || []).map(f => ({path:f.path, lower:f.path.toLowerCase(), name:f.path.split('/').pop(), status:f.status,
                ignored:!!f.ignored, staged:f.staged || '', unstaged:f.unstaged || '', repo:f.repo || '', folder:!!f.folder, level:1}));
        }
        /** The innermost submodule or repository on the way to a path, as far as the folders were opened. */
        function holder(path) {
            const names = (path || '').split('/');
            for (let i = names.length; i > 0; i--) {
                const at = names.slice(0, i).join('/');
                if (paths?.get(at)?.repo) return at;
            }
            return '';
        }
        let choice = 0;  // counts what the person chose: a folder that opens later doesn't undo a newer choice
        /** Lists the changed files of this repository from now on. The window asks the owner's app for them. */
        function follow(base) {
            if (!lazy || !onRepository || base === repository) return;
            gitTurn++;
            repository = base;
            waiting = true;
            cut = false;
            changed = []; totals = null;
            changes.box.scrollTop = 0;
            name();
            rebuild();
            onRepository(base);
        }
        function name() {
            heading.textContent = heading.title = repository ? 'Changes in ' + repository.split('/').pop() : 'Changed files';
            title.title = repository;
            back.hidden = !repository;
            changes.box.setAttribute('aria-label', repository ? 'Changed files in ' + repository : 'Changed files');
        }
        /** The changed files as rows: what is staged, then what is not. An older app doesn't say which: one list then. */
        function grouped(list) {
            const sums = query ? null : totals;  // Git's own numbers, for the owner; a search counts what it finds
            if (!list.some(f => f.staged || f.unstaged) && !sums?.changed) return list;
            const rows = [];
            for (const [group, label] of [['staged','Staged'], ['unstaged','Unstaged']]) {
                const part = list.filter(f => f[group]), all = Math.max(sums?.[group] ?? 0, part.length), hidden = all - part.length;
                if (!all) continue;
                rows.push({path:'\u0000' + group, name:`${label} (${all.toLocaleString()})`, note:true, heading:true, group: gitOn ? group : '', level:1, pos:1, size:1});
                if (gitOn && folded.has(group)) continue;
                if (hidden > 0 && !cut) rows.push({path:'\u0000hidden-' + group, note:true, level:1, pos:1, size:1,
                    name:`${hidden.toLocaleString()} not listed here: ignored by .gitignore, or the name looks like a key or password. Still ${group === 'staged' ? 'staged' : 'changed'}.`});
                part.forEach((f, i) => rows.push({...f, status:f[group], group, pos:i+1, size:part.length}));
            }
            return rows;
        }
        /** The whole list at once: for a small workspace, or from an older app. */
        function update(data) {
            close();
            files = rights.read ? data.files || [] : [];
            const list = rights.read ? data.changed || files.filter(f => f.status) : [];
            const status = new Map(list.map(f => [f.path,f.status]));
            root = {path:'', folder:true, children:new Map(), level:0, loaded:true};
            paths = new Map();
            for (const file of files) {
                if (file.status === 'deleted') continue;
                let parent = root;
                const parts = file.path.split('/');
                for (let i=0; i<parts.length; i++) {
                    const name = parts[i], folder = i < parts.length-1 || !!file.folder;
                    let child = parent.children.get(name);
                    if (!child) {
                        child = node(parent, parent.path ? parent.path + '/' + name : name, folder);
                        child.loaded = true;
                        if (!folder) child.status = status.get(child.path) || file.status;
                        if (i === parts.length - 1) child.ignored = !!file.ignored;
                        parent.children.set(name, child);
                        paths.set(child.path, child);
                    }
                    parent = child;
                }
            }
            for (const item of [root, ...paths.values()]) if (item.children) order(item);
            takeChanged(list);
            rebuild();
        }
        function start() {
            root = {path:'', folder:true, children:new Map(), level:0, loaded:false};
            paths = new Map();
        }
        /** One page of a folder's entries from the owner's app: {rows, more, tag} or {same} or {error}. `next`: a later page. */
        function setFolder(folder, page, next = false) {
            if (!lazy || disposed || !page) return;
            if (!root) start();
            const item = folder ? paths.get(folder) : root;
            if (!item?.folder) return;
            item.loading = false;
            if (page.later) return request(folder);
            if (page.error) {
                drop(item); item.children = new Map(); item.loaded = true; item.note = page.error; item.tag = '';
                order(item); rebuild(); return settle(item);
            }
            if (page.same) return;
            if (next && page.tag !== item.tag) return request(folder);  // it changed between two pages: from the start again
            const kept = next ? item.children : new Map();
            if (!next) {
                const seen = new Set(page.rows.filter(r => r.status !== 'deleted').map(r => r.path));
                for (const [name, child] of item.children) if (!seen.has(child.path)) { paths.delete(child.path); drop(child); }
            }
            for (const r of rights.read ? page.rows : []) {
                if (r.status === 'deleted' || typeof r.path !== 'string' || !r.path.startsWith(folder ? folder + '/' : '')) continue;
                const name = r.path.slice(folder ? folder.length + 1 : 0);
                if (!name || name.includes('/')) continue;
                let child = item.children.get(name);
                if (!child || child.folder !== !!r.folder) {
                    if (child) { paths.delete(child.path); drop(child); }
                    child = node(item, r.path, !!r.folder);
                }
                child.status = r.folder ? null : r.status || null;
                child.changed = !!r.changed;
                child.ignored = !!r.ignored;
                child.repo = r.repo || '';
                kept.set(name, child);
                paths.set(child.path, child);
            }
            item.children = kept;
            item.loaded = true;
            item.tag = page.tag;
            item.note = '';
            order(item);
            if (page.more && kept.size < LIMIT) {
                item.loading = true;
                fetchPage(folder, page.more).then(p => setFolder(folder, p, true), e => setFolder(folder, {error: e.message}));
            } else if (page.more) item.note = `Only the first ${LIMIT.toLocaleString()} entries are shown here. Find a file finds the others.`;
            for (const child of item.sorted) if (child.folder && !child.loaded && state.expanded.has(child.path)) request(child.path, false);
            rebuild();
            settle(item);
        }
        function settle(item) { for (const ok of (item.waiters || []).splice(0)) ok(); }
        /** load(), but an error thrown right away also comes back as a rejection. */
        async function fetchPage(folder, after) { return load(folder, after); }
        /** Asks for a folder's entries. Resolves when they are there. `drawLoading` false: the caller rebuilds the list itself. */
        function request(folder, drawLoading = true) {
            const item = folder ? paths?.get(folder) : root;
            if (!lazy || !item?.folder) return Promise.resolve();
            const done = new Promise(ok => (item.waiters ||= []).push(ok));
            if (!item.loading) {
                item.loading = true;
                fetchPage(folder, '').then(p => setFolder(folder, p), e => setFolder(folder, {error: e.message}));
                if (drawLoading) rebuild();
            }
            return done;
        }
        /** Opens the folders on the way to a file, one by one. False if the file is not there. */
        async function reveal(path, expand = true) {
            if (!root) return false;
            const names = path.split('/');
            let open = true;  // the folders above are open: what they show is kept up to date
            for (let i = 1; i < names.length; i++) {
                const folder = names.slice(0, i).join('/'), item = paths.get(folder);
                if (!item?.folder) return false;
                const watched = open && state.expanded.has(folder);
                open = watched;
                if (expand) state.expanded.add(folder);
                if (!item.loaded || !watched) await request(folder);  // a closed folder may have changed since it was read
            }
            return paths.has(path);
        }
        function note(parent, text) {
            return {path: parent.path + '/\u0000' + text, name: text, note: true, level: parent.level + 1, parent, pos: 1, size: 1};
        }
        function rebuild() {
            if (!root) return;
            const rows = [];
            if (query) {
                const seen = new Set();
                for (const n of paths.values()) if (!n.folder && n.lower.includes(query)) { rows.push(n); seen.add(n.path); }
                const status = new Map(changed.map(f => [f.path, f.status]));
                for (const f of found || []) if (!seen.has(f.path)) {
                    rows.push(paths.get(f.path) || {path:f.path, name:f.path.split('/').pop(), lower:f.path.toLowerCase(), folder:false,
                        level:1, ignored:!!f.ignored, status:status.get(f.path) || null, found:true});
                    seen.add(f.path);
                }
                rows.sort((a,b) => a.lower.indexOf(query)-b.lower.indexOf(query) || compare(a.path,b.path));
                if (!finding && found?.cut) rows.push(note(root, 'More files match. Type more of the name.'));
            } else {
                const stack = root.sorted ? root.sorted.slice().reverse() : [];
                if (root.note) rows.push(note(root, root.note));
                if (!root.loaded && root.loading) rows.push(note(root, 'Loading…'));
                while (stack.length) {
                    const n = stack.pop();
                    rows.push(n);
                    if (n.folder && state.expanded.has(n.path)) {
                        const more = [];
                        if (!n.loaded && n.loading) more.push(note(n, 'Loading…'));
                        else if (n.note && !n.sorted?.length) more.push(note(n, n.note));
                        for (const m of more) rows.push(m);
                        if (n.note && n.sorted?.length) stack.push(note(n, n.note));
                        for (let i=(n.sorted?.length || 0)-1;i>=0;i--) stack.push(n.sorted[i]);
                    }
                }
            }
            search.classList.toggle('wt-busy', !!(query && finding));  // still looking in folders that were never opened
            search.title = query && finding ? 'Looking in all folders…' : '';
            replace(tree, rows);
            const list = query ? changed.filter(n => n.lower.includes(query)) : changed;
            const listed = grouped(list);
            // Every changed file has its mark in the tree above as well, also those that don't fit here.
            replace(changes, cut ? [{path:'\u0000cut', name:`Only the first ${changed.length.toLocaleString()} are listed. The folders above mark every change.`,
                note:true, level:1, pos:1, size:1}, ...listed] : listed);
            commitState();
            const sums = !query && totals, both = sums ? sums.staged + sums.unstaged - sums.changed : 0;
            count.textContent = waiting && !list.length ? '…' : (sums ? sums.changed : list.length).toLocaleString() + (cut ? '+' : '');
            count.title = sums ? `${sums.changed.toLocaleString()} changed file${sums.changed === 1 ? '' : 's'}, as Git counts them: ` +
                `${sums.staged.toLocaleString()} staged, ${sums.unstaged.toLocaleString()} unstaged` +
                (both ? `. ${both.toLocaleString()} ${both === 1 ? 'is' : 'are'} in both, with staged and newer unstaged changes` : '') + '.' : '';
        }
        function part_sig_reset() { tree.sig = changes.sig = null; }
        function replace(part, rows) {
            const same_ = (a, b) => a.path === b?.path && a.group === b?.group, previous = part.rows[part.current];
            // The same rows as shown: nothing is drawn again, so a row under the mouse stays the same element.
            const sig = (query ? '?' : '') + (part === changes ? repository + (waiting ? '…' : '') + '\n' : '') + rows.map(r => `${r.group || ''}${r.note ? r.name : ''}${r.path}\0${r.status || ''}${r.changed ? '*' : ''}${r.ignored ? '!' : ''}${r.repo || ''}${r.folder && state.expanded.has(r.path) ? '>' : ''}`).join('\n');
            const same = sig === part.sig;
            part.sig = sig;
            part.rows = rows;
            part.current = Math.max(0, rows.findIndex(r => same_(r, previous)));
            part.pad.style.height = rows.length * height + 'px';
            if (!part.restored && rows.length) {
                part.box.scrollTop = state.scroll[part.index];
                part.restored = true;
            }
            paint(part, !same);
        }
        function row(part, n, i) {
            const flat = part === changes || !!query;
            const node = el('div','wt-row');
            if (n.note) {
                node.classList.add(n.heading ? 'wt-heading' : 'wt-note');
                node.id = part.box.id + '-' + i;
                node.dataset.row = i;
                node.setAttribute('role','none');  // a line about the list, not an entry of it
                node.setAttribute('aria-live','polite');
                node.style.top = (i * height) + 'px';
                node.style.paddingLeft = (flat ? 6 : 4 + Math.min(6,n.level-1)*12 + 16) + 'px';
                if (n.heading && n.group) {
                    node.classList.add('wt-group-head');
                    node.setAttribute('aria-expanded', String(!folded.has(n.group)));
                    node.append(el('span','wt-arrow',folded.has(n.group) ? '▸' : '▾'));
                }
                node.append(el('span','wt-name',n.name));
                node.title = n.name;
                if (n.heading && n.group) {
                    node.append(el('span','wt-space'), gitButton(n.group === 'staged' ? 'unstage' : 'stage', '', n.group === 'staged' ? 'Unstage all' : 'Stage all'));
                    node.title = (folded.has(n.group) ? 'Show' : 'Hide') + ' ' + n.name;
                }
                return node;
            }
            node.id = part.box.id + '-' + i;
            node.dataset.row = i;
            node.dataset.path = n.path;
            if (n.group) node.dataset.group = n.group;
            node.setAttribute('role','treeitem');
            node.setAttribute('aria-level',flat ? 1 : n.level);
            node.setAttribute('aria-posinset',flat && !n.group ? i+1 : n.pos);
            node.setAttribute('aria-setsize',flat && !n.group ? part.rows.length : n.size);
            node.setAttribute('aria-selected', String(active === n.path));
            if (n.folder) node.setAttribute('aria-expanded', String(state.expanded.has(n.path)));
            node.style.top = (i * height) + 'px';
            node.style.paddingLeft = (flat ? 6 : 4 + Math.min(6,n.level-1)*12) + 'px';
            const label = [n.path];
            if (n.ignored) {
                node.dataset.ignored = 'true';
                label.push('Ignored by Git');
                node.setAttribute('aria-description', 'Ignored by Git');
            }
            if (!flat) node.append(el('span','wt-arrow',n.folder ? (state.expanded.has(n.path) ? '▾' : '▸') : ''));
            const symbol = n.folder ? icon(n.repo === 'submodule' || n.repo === 'repo' ? n.repo : 'folder') : fileIcon(n.name);
            if (n.repo) {
                symbol.classList.add('wt-repo');
                symbol.dataset.type = n.repo === 'submodule' ? 'Submodule' : 'Repository';
                node.dataset.repo = n.repo;
            }
            node.append(symbol);
            if (symbol.dataset.type) label.push(symbol.dataset.type);
            node.append(el('span','wt-name',n.name));
            const above = n.path.slice(part === changes && repository && n.path.startsWith(repository + '/') ? repository.length+1 : 0, -n.name.length-1);
            if (flat && above) node.append(el('span','wt-dir',above));
            node.append(el('span','wt-space'));
            const present = people.get(n.path);
            if (present?.length) {
                label.push(present.map(p=>p.name).join(', '));
                const group = el('span','wt-group');
                window.LivePeople?.show(group, present, channel, 2);
                node.append(group);
            }
            if (unsaved.has(n.path)) { node.append(el('span','wt-dirty','●')); label.push('unsaved'); }
            if (n.folder && (n.changed || part === changes && n.status)) {
                node.append(el('span','wt-dot','●'));
                label.push('has changes');
            }
            if (statuses.has(n.status) && !n.folder) {
                node.dataset.status = n.status;
                node.append(el('span','wt-status',statuses.get(n.status)));
                label.push(n.group ? `${n.group}, ${n.status}` : n.status);
            }
            if (gitOn && n.group) node.append(gitButton(n.group === 'staged' ? 'unstage' : 'stage', n.path, n.group === 'staged' ? 'Unstage' : 'Stage'));
            node.title = n.repo ? `${n.repo === 'submodule' ? 'Submodule' : 'Repository'}: ${n.name}` + (label.length > 2 ? ' · ' + label.slice(2).join(' · ') : '') : label.join(' · ');
            node.setAttribute('aria-label',node.title);
            return node;
        }
        // Only materialize visible rows, plus a small margin for wheel scrolling.
        function paint(part, force=false) {
            const {box,pad,rows,current} = part;
            const first = Math.max(0, Math.floor(box.scrollTop/height)-5);
            const end = Math.min(rows.length, first+Math.ceil(box.clientHeight/height)+12);
            if (force || first !== part.first || end !== part.end) {
                part.first=first; part.end=end;
                const fragment = document.createDocumentFragment();
                for (let i=first;i<end;i++) fragment.append(row(part,rows[i],i));
                if (!rows.length) fragment.append(el('div','wt-empty',query ? 'No matches' :
                    part === tree ? 'No files' : waiting ? 'Asking Git…' : repository ? 'No uncommitted changes here' : 'No changes'));
                pad.replaceChildren(fragment);
            }
            for (const n of pad.querySelectorAll('[data-row]')) {
                n.classList.toggle('wt-current', Number(n.dataset.row) === current);
                n.setAttribute('aria-selected', String(active === n.dataset.path));
            }
            if (current>=first && current<end) box.setAttribute('aria-activedescendant',box.id+'-'+current);
            else box.removeAttribute('aria-activedescendant');
        }
        function reveal_(part) {
            const y = part.current * height, box = part.box;
            if (y < box.scrollTop) box.scrollTop = y;
            else if (y+height > box.scrollTop+box.clientHeight) box.scrollTop = y+height-box.clientHeight;
            paint(part);
        }
        function select(path) {
            active = path;
            const mine = ++choice;
            if (lazy && path && root && [...ancestors(path)].some(f => !paths.get(f)?.loaded || !state.expanded.has(f))) {
                reveal(path).then(() => { if (!disposed && active === path) show(path, mine === choice); });
                return;
            }
            show(path);
        }
        function* ancestors(path) {
            const names = (path || '').split('/');
            for (let i = 1; i < names.length; i++) yield names.slice(0, i).join('/');
        }
        function show(path, latest = true) {
            const node = paths?.get(path);
            let folded = false;
            for (let p=node?.parent; p?.path; p=p.parent) if (!state.expanded.has(p.path)) {
                state.expanded.add(p.path); folded = true;
            }
            if (folded) rebuild();
            if (node && latest) follow(holder(node.path));
            for (const part of [tree,changes]) {
                // In both groups: the row that was chosen stays the current one.
                const i = part.rows[part.current]?.path === path ? part.current : part.rows.findIndex(r=>r.path===path);
                if (i>=0) { part.current=i; reveal_(part); } else paint(part);
            }
        }
        function activate(part, keep) {
            const n = part.rows[part.current];
            if (!n || n.note) return;
            const mine = ++choice;
            onSelect?.(n.path, !!n.folder);
            if (n.folder && part === changes) {
                if (n.repo) follow(n.path);  // a new folder in the changed files: shown open in the tree
                reveal(n.path + '/x').then(() => { state.expanded.add(n.path); if (paths.get(n.path) && !paths.get(n.path).loaded) request(n.path, false); rebuild(); show(n.path, mine === choice); });
            } else if (n.folder) {
                follow(holder(n.path));
                if (!state.expanded.delete(n.path)) {
                    state.expanded.add(n.path);
                    if (lazy) request(n.path, false);  // opened again: what it shows may have changed meanwhile
                }
                rebuild();
                reveal_(tree);
            } else {
                select(n.path);
                onOpen(n.path, {keep, changed: part === changes, side: n.group || "all"});
            }
        }
        let typed='', last=0;
        function keys(e, part) {
            const n = part.rows[part.current];
            if (!n || e.ctrlKey || e.metaKey || e.altKey) return;
            let next = part.current;
            switch (e.key) {
                case 'Home': next=0; break;
                case 'End': next=part.rows.length-1; break;
                case 'ArrowUp': next--; break;
                case 'ArrowDown': next++; break;
                case 'PageDown': next+=Math.max(1,Math.floor(part.box.clientHeight/height)); break;
                case 'PageUp': next-=Math.max(1,Math.floor(part.box.clientHeight/height)); break;
                case 'ArrowRight':
                    if (n.folder && !state.expanded.has(n.path)) activate(part,false);
                    else if (n.folder) next++;
                    break;
                case 'ArrowLeft':
                    if (n.folder && state.expanded.has(n.path)) activate(part,false);
                    else if (n.parent?.path && !query) next=part.rows.indexOf(n.parent);
                    else if (n.note && n.parent?.path && !query) next=part.rows.indexOf(n.parent);
                    break;
                case 'Enter': case ' ': activate(part,true); break;
                case 'ContextMenu': case 'F10': {
                    if (e.key==='F10' && !e.shiftKey) return;
                    const rect = part.box.getBoundingClientRect();
                    context(part,n,rect.left+16,rect.top+part.current*height-part.box.scrollTop+height);
                    break;
                }
                default: {
                    if (e.key.length !== 1) return;
                    const now=performance.now();
                    typed=(now-last<700 ? typed : '')+e.key.toLowerCase(); last=now;
                    for (let i=1;i<=part.rows.length;i++) {
                        const j=(part.current+i)%part.rows.length;
                        if (!part.rows[j].note && part.rows[j].name.toLowerCase().startsWith(typed)) { next=j; break; }
                    }
                }
            }
            e.preventDefault(); e.stopPropagation();
            part.current=Math.max(0,Math.min(part.rows.length-1,next));
            reveal_(part);
        }
        function close() { const old=menu; menu=null; old?.remove(); }
        function context(part,n,x,y) {
            close();
            const popup = el('div','wt-menu');
            popup.setAttribute('role','menu');
            function action(kind,label,path,folder) {
                const b = el('button','wt-command',suggest ? 'Suggest ' + label.toLowerCase() : label);
                b.type='button'; b.setAttribute('role','menuitem');
                b.onclick=()=>{ close(); onAction(kind,path,folder); };
                popup.append(b);
            }
            if (rights.create) action('new','New file', n?.folder ? n.path : (n?.path || '').split('/').slice(0,-1).join('/'), true);
            if (n && n.status !== 'deleted') {
                if (!n.folder && rights.create && rights.delete && rights.modify) action('rename','Rename', n.path, !!n.folder);
                if (!n.folder && rights.delete) action('delete','Delete',n.path,!!n.folder);
            }
            if (!popup.childElementCount) return;
            menu=popup;
            pane.append(popup);
            const r=popup.getBoundingClientRect();
            popup.style.left=Math.max(0,Math.min(x,innerWidth-r.width))+'px';
            popup.style.top=Math.max(0,Math.min(y,innerHeight-r.height))+'px';
            popup.onkeydown=e=>{
                const buttons=[...popup.children], i=buttons.indexOf(document.activeElement);
                if (e.key==='Escape') { close(); part.box.focus(); }
                else if (e.key==='ArrowDown' || e.key==='ArrowUp') buttons[(i+(e.key==='ArrowUp'?-1:1)+buttons.length)%buttons.length].focus();
                else return;
                e.preventDefault(); e.stopPropagation();
            };
            popup.addEventListener('focusout', e=>{ if (menu===popup && !popup.contains(e.relatedTarget)) close(); });
            popup.firstChild.focus();
        }
        input.oninput=()=>{
            query=input.value.trim().toLowerCase();
            tree.box.scrollTop=changes.box.scrollTop=0;
            found=null; finding=false; clearTimeout(findTimer);
            if (query && typeof find === 'function') {  // also in folders that were never opened
                finding=true;
                const asked=query, turn=++findTurn;
                findTimer=setTimeout(()=>find(asked).then(r=>{
                    if (disposed || turn!==findTurn) return;
                    found=Array.isArray(r?.files) ? r.files.filter(f=>typeof f?.path==='string') : [];
                    found.cut=!!r?.cut; finding=false; rebuild();
                }, ()=>{ if (!disposed && turn===findTurn) { finding=false; found=[]; rebuild(); } }), 200);
            }
            rebuild();
            tree.current=changes.current=0;
            paint(tree); paint(changes);
        };
        input.onkeydown=e=>{
            if (e.key==='Escape') { input.value=''; input.oninput(); }
            else if (e.key==='ArrowDown') tree.box.focus();
            else if (e.key==='Enter') activate(tree,true);
            else return;
            e.preventDefault(); e.stopPropagation();
        };
        const observer = new ResizeObserver(()=>requestAnimationFrame(()=>{ if (!disposed) { paint(tree); paint(changes); } }));
        observer.observe(tree.box); observer.observe(changes.box);
        const api = {update, select, setFolder,
            /** Stage, unstage and commit are offered: an own workspace whose repository takes them, with its whole list known. */
            setGit(on, canCommit = true) {
                on = canGit && !!on;
                commitBox.hidden = !on || !canCommit;  // also while staging stays as it is: who may commit can change alone
                if (on === gitOn) return;
                gitOn = on;
                again.hidden = !on;
                part_sig_reset(); rebuild();
            },
            /** The folders that are open now, with the tag of what is shown: the window asks only for these again. */
            watched() {
                if (!lazy || !root) return [{folder: ''}];
                const out = [{folder: '', known: root.tag || ''}];
                const walk = item => { for (const c of item.sorted || []) if (c.folder && c.loaded && state.expanded.has(c.path)) { out.push({folder: c.path, known: c.tag || ''}); walk(c); } };
                walk(root);
                return out.slice(0, 200);
            },
            /** `from`: the repository that answered (none from an older app). `busy`: Git is still looking. */
            /** `sums`: Git's own {staged, unstaged, changed}, given to the owner only. */
            setChanged(list, from, busy = false, more = false, sums = null) {
                if ((from || '') !== repository) { repository = from || ''; name(); }
                waiting = busy && !list?.length;
                cut = more;
                totals = sums && ['staged', 'unstaged', 'changed'].every(k => Number.isInteger(sums[k])) ? sums : null;
                takeChanged(list); rebuild();
            },
            repository: () => repository,
            /** What is known of a path now: {path, status, folder}, from an open folder or the changed files. */
            info(path) {
                const n = paths?.get(path);
                if (n) return {path, status: n.status, folder: n.folder};
                const c = changed.find(f => f.path === path);
                return c ? {path, status: c.status, folder: c.folder} : null;
            },
            /** true or false when it is known, undefined when its folder was never opened. */
            exists(path) {
                const n = paths?.get(path);
                if (n) return !n.folder;
                if (!lazy) return false;
                const folder = path.includes('/') ? paths?.get(path.slice(0, path.lastIndexOf('/'))) : root;
                return folder?.loaded && !folder.note ? false : undefined;
            },
            /** Loads the folders on the way to a file without unfolding them. Then `exists` knows. */
            async ensure(path) { if (lazy) await reveal(path, false); return api.exists(path); },
            known() { return paths ? [...paths.values()].map(n => ({path: n.path, folder: n.folder, status: n.status})) : []; },
            setUnsaved(values) {
                const next = new Set(values), other = next.size !== unsaved.size || [...next].some(p => !unsaved.has(p));
                unsaved = next;
                paint(tree,other); paint(changes,other);  // the same files: the rows stay, also under a pressed mouse
            },
            setPeople(values) {
                const next = JSON.stringify(values), other = next !== peopleNow;
                peopleNow = next;
                if (other) people=new Map(Object.entries(values).map(([path,list])=>[path,list.map(p=>typeof p==='string' ? {member:p,name:p} : p)]));
                paint(tree,other); paint(changes,other);
            },
            focusFind() { input.focus(); input.select(); },
            destroy() {
                if (disposed) return;
                disposed=true; observer.disconnect(); close(); clearTimeout(findTimer);
                if (key && rights.read) {
                    if (!query) state.scroll=[tree.box.scrollTop,changes.box.scrollTop];
                    memory.delete(key); memory.set(key,state);
                    if (memory.size>32) memory.delete(memory.keys().next().value);
                }
                pane.remove(); instances.delete(element);
            }};
        instances.set(element,api);
        if (lazy) { start(); if (!rights.read) root.loaded = true; else if (first) setFolder('', first); else request(''); }
        return api;
    }
    return {mount, icon};
})();
