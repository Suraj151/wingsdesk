// The terminal of a workspace window, as in VS Code: a panel under the files, opened with the Terminal button or Ctrl+`.
// Each tab is one shell on this computer, started in the workspace's folder by the server (/api/terminal). Tabs live independently of the workspace reader.
(() => {
    const parked = new Map();
    const live = new Map();
    const hasShell = (channel, workspace) => live.has(workspaceKey(channel, workspace));
    // How many shells of this workspace are still connected, shown or hidden.
    const shellCount = (channel, workspace, owner) => live.get(workspaceKey(channel, workspace, owner)) || 0;
    const workspaceKey = (channel, workspace, owner = "me") => JSON.stringify([channel, String(workspace), owner]);
    function forget(channel, workspace, owner) {
        const key = workspaceKey(channel, workspace, owner);
        parked.get(key)?.dispose();
        parked.delete(key);
    }
    // A parked terminal outlives the file window and its access listener.
    Hub.on('workspace-access-removed', e => {
        for (const item of e.removed || [e]) forget(item.channel, item.workspace);
    });
    let loading = null;
    // xterm.js is loaded once, the first time somebody opens a terminal.
    function loadXterm() {
        if (window.Terminal && window.FitAddon) return Promise.resolve();
        if (loading) return loading;
        const add = (tag, attrs) => new Promise((done, fail) => {
            const node = Object.assign(document.createElement(tag), attrs);
            node.onload = done;
            node.onerror = () => fail(new Error('The terminal could not be loaded.'));
            document.head.append(node);
        });
        loading = Promise.all([
            add('link', { rel: 'stylesheet', href: '/static/vendor/xterm/xterm.css' }),
            add('script', { src: '/static/vendor/xterm/xterm.js' }).then(() => add('script', { src: '/static/vendor/xterm/addon-fit.js' })),
        ]).catch(e => { loading = null; throw e; });
        return loading;
    }

    const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
    const colors = () => {
        const s = getComputedStyle(document.body), v = (name, alt) => s.getPropertyValue(name).trim() || alt;
        const back = v('--bg', '#1e1e1e'), text = v('--text', '#e6e6e6');
        return { background: back, foreground: text, cursor: text, cursorAccent: back, selectionBackground: v('--accent-soft', '#264f78') };
    };

    /**
     * Adds the Terminal button to `corner` and the panel under `stage` in `main`.
     * `where`: { channel, workspace, owner } as the workspace window knows them. Returns { toggle, destroy }.
     */
    function attach({ main, corner, where, name, link, folder, connect }) {
        const key = workspaceKey(where.channel, where.workspace, where.owner);
        const identity = JSON.stringify([link, folder]);
        const previous = parked.get(key);
        if (previous) {
            parked.delete(key);
            if (previous.identity === identity) return previous.mount(main, corner);
            previous.dispose();
        }
        return create(key, identity, where, name, connect).mount(main, corner);
    }

    function create(key, identity, where, name, connect) {
        let main = null;
        const panel = el('section', 'workspace-terminal');
        panel.hidden = true;
        panel.setAttribute('aria-label', 'Terminal');
        const line = el('div', 'workspace-terminal-line');
        line.tabIndex = 0;
        line.title = 'Resize the terminal · Double-click to reset';
        line.setAttribute('role', 'separator');
        line.setAttribute('aria-orientation', 'horizontal');
        line.setAttribute('aria-label', 'Resize the terminal');
        const head = el('div', 'workspace-terminal-head'), list = el('div', 'workspace-terminal-tabs'), screens = el('div', 'workspace-terminal-screens');
        list.setAttribute('role', 'tablist');
        list.setAttribute('aria-label', 'Terminals');
        const plus = el('button', 'workspace-terminal-new', '+'), hide = el('button', 'workspace-terminal-hide', '⌄');
        plus.type = hide.type = 'button';
        plus.title = 'New terminal';
        plus.setAttribute('aria-label', 'New terminal');
        // As in VS Code: the panel only hides and its shells keep running; × on a tab ends that shell.
        hide.title = 'Hide the terminal; its shells keep running (Ctrl+`)';
        hide.setAttribute('aria-label', 'Hide the terminal');
        head.append(el('span', 'workspace-terminal-title', 'Terminal'), list, plus, hide);
        panel.append(line, head, screens);


        const open = el('button', 'review-plain workspace-terminal-button', 'Terminal');
        open.type = 'button';
        open.title = `Open a terminal in ${name || 'this workspace'} (Ctrl+\`)`;
        open.setAttribute('aria-pressed', 'false');


        const shells = [];
        let active = null, count = 0;
        const pref = 'wingsdesk-terminal-height';
        let height = Number(localStorage.getItem(pref)) || 0;
        const size = px => {
            const max = Math.max(120, main.clientHeight - 140);
            height = px == null ? 0 : Math.round(Math.max(90, Math.min(max, px)));
            panel.style.height = height ? height + 'px' : '';
            line.setAttribute('aria-valuenow', panel.offsetHeight);
            active?.fit();
        };

        function draw() {
            list.replaceChildren(...shells.map(s => {
                const tab = el('div', 'workspace-terminal-tab' + (s === active ? ' active' : ''));
                tab.setAttribute('role', 'tab');
                tab.setAttribute('aria-selected', String(s === active));
                tab.tabIndex = s === active ? 0 : -1;
                const label = el('span', '', s.label + (s.ended ? ' (ended)' : ''));
                const x = el('button', 'workspace-terminal-close', '×');
                x.type = 'button';
                x.title = 'Close this terminal';
                x.setAttribute('aria-label', `Close ${s.label}`);
                x.onclick = e => { e.stopPropagation(); end(s); };
                tab.onclick = () => select(s);
                tab.onkeydown = e => {
                    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
                    if (step) { e.preventDefault(); const next = shells[(shells.indexOf(s) + step + shells.length) % shells.length]; select(next); list.children[shells.indexOf(next)]?.focus(); }
                    if (e.key === 'Delete') end(s);
                };
                tab.append(label, x);
                return tab;
            }));
        }
        function select(s) {
            active = s;
            for (const other of shells) other.box.hidden = other !== s;
            draw();
            if (s) requestAnimationFrame(() => { if (panel.isConnected && !panel.hidden && active === s) { s.fit(); s.term.focus(); } });
        }
        function end(s) {
            s.stop();
            s.term.dispose();
            s.box.remove();
            const at = shells.indexOf(s);
            shells.splice(at, 1);
            if (active === s) select(shells[Math.min(at, shells.length - 1)] || null); else draw();
            if (!shells.length) show(false);
        }

        async function start() {
            try { await loadXterm(); } catch (e) { showToast?.(e.message, 'error'); return null; }
            if (!main) return null;
            const box = el('div', 'workspace-terminal-screen');
            screens.append(box);
            const term = new window.Terminal({ fontFamily: 'monospace', fontSize: 13, cursorBlink: true, scrollback: 5000, minimumContrastRatio: 4.5, theme: colors() });
            const fit = new window.FitAddon.FitAddon();
            term.loadAddon(fit);
            term.open(box);
            const s = { label: `Terminal ${++count}`, box, term, ended: false };
            const url = new URL('/api/terminal', location.href);
            url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
            url.searchParams.set('channel', where.channel);
            url.searchParams.set('workspace', where.workspace);
            if (where.owner) url.searchParams.set('owner', where.owner);
            const ws = connect ? connect() : where.owner === 'me' || !where.owner ? sessionSocket(url) : null;
            if (!ws) { term.dispose(); box.remove(); return null; }
            const send = msg => { if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg)); };
            function connected(on) {
                if (on === !!s.connected) return;
                s.connected = on;
                const count = (live.get(key) || 0) + (on ? 1 : -1);
                if (count) live.set(key, count);
                else live.delete(key);
                label();
                window.SideLists?.draw();
            }
            const finished = text => {
                connected(false);
                if (s.ended) return;
                s.ended = true;
                if (text) term.write(`\r\n\x1b[2m${text}\x1b[0m\r\n`);
                draw();
            };
            ws.onopen = () => { if (s.closed) return; connected(true); s.fit(); send({ type: 'resize', cols: term.cols, rows: term.rows }); };
            ws.onmessage = e => {
                let m;
                try { m = JSON.parse(e.data); } catch { return; }
                // The server pauses after a fixed amount of unacknowledged text; acknowledge each frame once it is drawn.
                if (m.type === 'output') { const size = m.data.length; term.write(m.data, () => send({ type: 'ack', size })); }
                else if (m.type === 'exit') finished(`The shell ended${m.code ? ` (code ${m.code})` : ''}. Close this tab or press + for a new one.`);
                else if (m.type === 'error') finished(m.text || 'The terminal could not start.');
            };
            ws.onclose = () => finished('The connection to the terminal ended.');
            term.onData(data => send({ type: 'input', data }));
            term.onResize(({ cols, rows }) => send({ type: 'resize', cols, rows }));
            term.attachCustomKeyEventHandler(e => {
                if (e.ctrlKey && e.code === 'Backquote') return false;  // the window's own Ctrl+` handler hides the panel
                const key = e.ctrlKey && e.shiftKey && !e.altKey && e.code;
                if (key !== 'KeyC' && key !== 'KeyV') return true;
                e.preventDefault();
                if (e.type === 'keydown') {
                    if (key === 'KeyC' && term.hasSelection()) copyChatContent(term.getSelection()).catch(() => showToast('Could not copy the selection.', 'error'));
                    if (key === 'KeyV') navigator.clipboard?.readText().then(t => term.paste(t)).catch(() => {});
                }
                return false;
            });
            s.fit = () => { if (panel.isConnected && !panel.hidden && !box.hidden) try { fit.fit(); } catch { /* not laid out yet */ } };
            s.stop = () => { s.closed = true; connected(false); try { ws.close(); } catch { /* already closed */ } };
            shells.push(s);
            select(s);
            return s;
        }

        // The corner button tells how many shells run while the panel is hidden, so nothing runs unseen.
        function label() {
            const n = live.get(key) || 0;
            open.textContent = n && panel.hidden ? `Terminal · ${n}` : 'Terminal';
            open.title = n && panel.hidden
                ? `${n} terminal${n > 1 ? 's' : ''} still running in ${name || 'this workspace'}; show (Ctrl+\`)`
                : `Open a terminal in ${name || 'this workspace'} (Ctrl+\`)`;
        }
        function show(on) {
            panel.hidden = !on;
            label();
            open.setAttribute('aria-pressed', String(on));
            open.classList.toggle('on', on);
            if (on) { size(height || null); active?.fit(); active?.term.focus(); }
        }
        async function toggle() {
            if (!panel.hidden) { show(false); return; }
            show(true);
            if (!shells.length) await start();
        }
        open.onclick = toggle;
        plus.onclick = () => start();
        hide.onclick = () => show(false);

        window.DragLine?.on(line, startEvent => {
            const from = panel.offsetHeight, before = height;
            return {
                at: e => from - (e.clientY - startEvent.clientY),
                apply: px => size(px),
                done: () => { try { localStorage.setItem(pref, String(height)); } catch { /* session only */ } },
                undo: () => size(before || null),
            };
        });
        line.ondblclick = () => { size(null); localStorage.removeItem(pref); };
        line.onkeydown = e => {
            const step = e.shiftKey ? 40 : 10, value = { ArrowUp: panel.offsetHeight + step, ArrowDown: panel.offsetHeight - step }[e.key];
            if (value === undefined) return;
            e.preventDefault();
            size(value);
            try { localStorage.setItem(pref, String(height)); } catch { /* session only */ }
        };
        const keys = e => { if (e.ctrlKey && !e.shiftKey && !e.altKey && e.code === 'Backquote' && main?.isConnected && !main.closest('[inert]')) { e.preventDefault(); e.stopPropagation(); toggle(); } };
        const resized = new ResizeObserver(() => active?.fit());

        // A reader owns the keyboard and layout only while mounted. The workspace
        // owns the tabs, including xterm's bounded scrollback and output acknowledgments.
        function mount(host, corner) {
            main = host;
            main.append(panel);
            corner.prepend(open);
            document.addEventListener('keydown', keys, true);
            resized.observe(panel);
            return { toggle, destroy };
        }
        function destroy() {
            document.removeEventListener('keydown', keys, true);
            resized.disconnect();
            main = null;
            panel.remove();
            open.remove();
            if (shells.length) parked.set(key, { identity, mount, dispose });
        }
        function dispose() {
            for (const s of shells) { s.stop(); s.term.dispose(); }
            shells.length = 0;
        }
        return { mount };
    }

    window.WorkspaceTerminal = { attach, forget, hasShell, shellCount, loadXterm, colors };
})();
