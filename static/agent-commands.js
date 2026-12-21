/* Agent commands from the chat: /status, /usage, /compact, /stop (alias /exit), /switch — each with @agent or @all.
 *
 * Results are private cards in this window only: nothing is sent to the agents or saved in the chat. Status and
 * Usage cards read the shared overview refresh (overview.js emits 'agents-overview'), so any number of open cards
 * adds no polling. Compact, Stop and Switch call the same native actions as the agent card; the desktop app asks
 * for confirmation itself, and these cards only report what the app returned (never assumed completion).
 */
(function () {
    'use strict';
    const COMMANDS = {
        '/status': 'status', '/usage': 'usage', '/compact': 'compact',
        '/stop': 'stop', '/exit': 'stop', '/switch': 'switch',
    };
    const live = new Set();   // open Status/Usage cards: {el, kind, names}
    let agents = [];

    function el(tag, cls, text) {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    }
    const pct = v => Number.isFinite(v) ? Math.round(Math.min(100, Math.max(0, v))) + '%' : '—';
    const used = v => Number.isFinite(v) ? 100 - v : null;
    const when = t => t ? new Date(t * 1000).toLocaleString() : '';
    function contextUsed(a) {
        const left = Number.isFinite(a.context_left) ? a.context_left
            : a.capacity && Number.isFinite(a.tokens) ? 100 * (1 - a.tokens / a.capacity) : null;
        return used(left);
    }
    function stateText(a) {
        const s = { working: 'Working', active: 'Working', tool: 'Using a tool', idle: 'Ready', offline: 'Offline',
            unknown: 'No recent signal', approval: 'Approval in terminal', limited: 'Usage limit reached',
            signin: 'Sign-in needed', billing: 'Billing problem', failed: 'Stopped with an error', context_full: 'Context full',
            question: 'Answer in terminal' }[a.state] || 'Unknown';
        return a.model_choice ? 'Choose model in terminal' : s;
    }

    function card(title, kind) {
        const box = el('div', 'local-card');
        box.dataset.kind = kind;
        box.setAttribute('role', 'status');
        const head = el('div', 'local-card-head');
        head.append(el('strong', null, title), el('span', 'local-card-tag', 'Only you see this'));
        const close = el('button', 'local-card-close', '×');
        close.type = 'button';
        close.setAttribute('aria-label', 'Close');
        close.onclick = () => { box.remove(); for (const c of live) if (c.el === box) live.delete(c); };
        head.append(close);
        const body = el('div', 'local-card-body');
        box.append(head, body);
        const list = document.getElementById('messages');
        list?.append(box);
        if (typeof scrollToBottom === 'function') scrollToBottom();
        return { box, body };
    }

    function values(kind, a) {
        return kind === 'status'
            ? [a.label || a.name, stateText(a), a.model || '—', a.permissions || '—', pct(contextUsed(a)),
               a.updated ? Math.max(0, Math.round(Date.now() / 1000 - a.updated)) + 's ago' : '—']
            : [a.label || a.name, pct(contextUsed(a)), pct(used(a.session_left)), when(a.session_reset) || '—',
               pct(used(a.weekly_left)), when(a.reset) || '—'];
    }

    function table(kind, rows) {
        const t = el('table', 'local-table');
        const head = kind === 'status'
            ? ['Agent', 'State', 'Model', 'Permissions', 'Context used', 'Updated']
            : ['Agent', 'Context used', '5h used', '5h resets', 'Week used', 'Week resets'];
        const tr = el('tr');
        for (const h of head) tr.append(el('th', null, h));
        t.append(tr);
        for (const cells of rows) {
            const r = el('tr');
            cells.forEach((c, i) => r.append(el(i ? 'td' : 'th', null, String(c))));
            t.append(r);
        }
        return t;
    }

    function pick(names) {
        if (names.includes('all')) return agents;
        return agents.filter(a => names.includes(a.name));
    }
    function fill(c) {
        const rows = pick(c.names);
        const missing = c.names.filter(n => n !== 'all' && !agents.some(a => a.name === n));
        // Avoid rebuilding and re-announcing an unchanged live region on each poll.
        const cells = rows.map(a => values(c.kind, a));
        const waiting = c.kind === 'status' && window.AgentsPanel ? rows.filter(a => a.approval || a.model_choice ||
            ['question', 'approval', 'failed', 'signin'].includes(a.state)) : [];
        const display = JSON.stringify([!agents.length, cells, missing, waiting.map(a => window.AgentsPanel.terminalRoute(a))]);
        if (display === c.display) return;
        c.display = display;
        const kids = [];
        if (!agents.length) kids.push(el('p', 'local-muted', 'Waiting for agent activity…'));
        else if (rows.length) kids.push(table(c.kind, cells));
        for (const agent of waiting) {
            const line = el('p', 'local-muted', '@' + agent.name + ' · ');
            line.append(window.AgentsPanel.terminalControl(agent));
            kids.push(line);
        }
        if (missing.length) kids.push(el('p', 'local-muted', 'Not registered: @' + missing.join(', @')));
        kids.push(el('p', 'local-muted', 'Live · updates with the agent overview'));
        c.body.replaceChildren(...kids);
    }

    async function native(method, name) {
        const api = window.pywebview?.api;
        if (!api?.[method]) return 'unavailable';
        try { return await api[method](name); } catch (_) { return 'unavailable'; }
    }
    const COMPACT = {
        sent: n => '@' + n + ' is summarizing its older messages. Its terminal shows when it is done.',
        cancelled: () => 'Nothing was changed.',
        busy: n => '@' + n + ' is busy. Try again when it is idle.',
        unconfirmed: n => '@' + n + ' did not confirm it. Look at its terminal.',
        unavailable: n => '@' + n + ' can’t do this here. It works for Claude and Codex when you started them in this app.',
    };
    async function act(kind, name) {
        const c = card({ compact: 'Compact', stop: 'Stop agent', switch: 'Switch session' }[kind] + ' · @' + name, kind);
        c.body.replaceChildren(el('p', 'local-muted', 'Waiting for confirmation in the desktop app…'));
        let text, terminal;
        if (kind === 'compact') {
            const r = await Busy.wait('Contacting agent…', native('request_compact', name));
            if (['sent', 'unconfirmed'].includes(r) && window.AgentsPanel)
                terminal = window.AgentsPanel.terminalControl(agents.find(a => a.name === name) || {name});
            text = (COMPACT[r] || COMPACT.unavailable)(name);
        } else {
            const ok = await Busy.wait('Contacting agent…', native(kind === 'stop' ? 'request_stop' : 'request_switch', name));
            text = ok === true
                ? (kind === 'stop' ? 'Stop review opened for @' + name + '. Confirm there to stop it.'
                                   : 'Switch requested for @' + name + '. Follow the instructions in the desktop window.')
                : (kind === 'stop' ? 'Stop is unavailable for @' + name + '. Use WingsDesk → Stop agent.'
                                   : 'Session switching is unavailable for @' + name + '.');
        }
        c.body.replaceChildren(el('p', null, text));
        if (terminal) c.body.append(terminal);
    }

    function hint(text) {
        if (typeof showSlashHint === 'function') showSlashHint(text);
        else window.showToast?.(text);
    }

    // Returns true when the text was a local agent command (the caller then clears the composer).
    function handle(text) {
        const m = /^\/([a-z]+)\b(.*)$/i.exec(String(text || '').trim());
        if (!m) return false;
        const kind = COMMANDS['/' + m[1].toLowerCase()];
        if (!kind) return false;
        const names = [...m[2].matchAll(/@([A-Za-z0-9_.-]+)/g)].map(x => x[1]);
        if (!names.length || !/^(?:\s+@[A-Za-z0-9_.-]+)+$/.test(m[2])) {
            hint('Tag an agent: /' + m[1].toLowerCase() + ' @claude' + (['status', 'usage'].includes(kind) ? '  (or @all)' : ''));
            return 'hint';
        }
        if (kind === 'status' || kind === 'usage') {
            const title = (kind === 'status' ? 'Status' : 'Usage') + ' · ' + names.map(n => '@' + n).join(' ');
            const c = { ...card(title, kind), kind, names };
            c.el = c.box;
            live.add(c);
            fill(c);
            window.AgentsPanel?.refresh?.();
            return true;
        }
        if (names.length !== 1 || names.includes('all')) { hint('/' + m[1].toLowerCase() + ' works on one agent at a time.'); return 'hint'; }
        for (const n of names) act(kind, n);
        return true;
    }

    document.addEventListener('agents-overview', e => {
        agents = Array.isArray(e.detail) ? e.detail : [];
        for (const c of live) {
            if (!c.el.isConnected) { live.delete(c); continue; }
            fill(c);
        }
    });

    window.AgentCommands = { handle, act, _live: live };
})();
