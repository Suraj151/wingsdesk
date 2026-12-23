// Connections belong to the owner's installation. Only explicit tests contact a server here.
(() => {
    'use strict';
    const provider = {claude: 'Claude', codex: 'Codex'};
    let root, data, generation = 0;
    function el(tag, text = '', cls = '') {
        const node = document.createElement(tag);
        node.textContent = text;
        node.className = cls;
        return node;
    }
    function button(label, action, cls) {
        const b = el('button', label, cls);
        b.type = 'button';
        b.onclick = action;
        return b;
    }
    async function request(path, values) {
        const r = await (window.Held?.fetch || fetch)('/api/agent-tools' + path, {
            method: values ? 'POST' : 'GET', cache: 'no-store',
            headers: {'X-Session-Token': window.SESSION_TOKEN, 'Content-Type': 'application/json'},
            body: values && JSON.stringify(values)
        }).catch(() => { throw Error('WingsDesk is unavailable. Reconnect and try again.'); });
        if (r.status === 403) throw Error('Open Tools in the owner’s desktop window.');
        const result = await r.json().catch(() => { throw Error('The server did not respond as expected. Reopen Tools.'); });
        if (!r.ok && typeof result.detail?.damaged === 'string') {
            throw Object.assign(Error('The MCP server list is damaged. Reopen Tools to repair it.'), {damaged: result.detail.damaged});
        }
        if (!r.ok) throw Error(typeof result.detail === 'string' ? result.detail : 'Check the fields and try again.');
        return result;
    }
    function report(node, message, error = false) {
        node.setAttribute('role', error ? 'alert' : 'status');
        node.textContent = message;
    }
    function tester(getURL, status) {
        return button('Test connection', async e => {
            const b = e.currentTarget, url = getURL();
            b.disabled = true;
            report(status, 'Checking the server…');
            try {
                const r = await Busy.wait('Testing connection…', request('/test', {url}));
                if (url === getURL()) report(status, 'Connected · ' + r.count + (r.more ? '+' : '') + (r.count === 1 ? ' tool' : ' tools') + ' listed.');
            } catch (err) {
                if (url === getURL()) report(status, err.message, true);
            } finally { b.disabled = false; }
        });
    }
    async function save(values, status, removed) {
        const previous = data.servers.find(s => s.id === values.id);
        const turn = ++generation;
        const buttons = [...root.querySelectorAll('button,input')].filter(b => !b.disabled);
        buttons.forEach(b => b.disabled = true);
        try {
            const next = await Busy.wait('Saving tools…', request('', {...values, revision: data.revision}));
            if (generation !== turn) return;
            data = next;
            list(removed ? 'Server removed.' : 'Saved. Restart the affected agents to apply this change.', removed, '', values.id && !removed ? previous : null);
            root.querySelector('button')?.focus();
        } catch (err) {
            if (generation !== turn) return;
            buttons.forEach(b => b.disabled = false);
            report(status, err.message, true);
            if (err.message.includes('Reopen Tools')) {
                status.append(' ', button('Discard draft and reload', () => {
                    root.replaceChildren();
                    open();
                }));
            }
        }
    }
    function list(message = '', removed = null, focusId = '', previous = null) {
        const heading = el('div', '', 'at-row');
        const add = button('Add server', () => edit(), 'at-primary');
        heading.append(el('h3', 'MCP servers'), add);
        const note = el('p', message);
        note.setAttribute('role', 'status');
        root.replaceChildren(heading, el('p', 'Connect tools to Claude and Codex on this computer. After restart, agents with added tools can only work in private channels. To use them in team channels, remove their connections and restart.'), note);
        if (previous) note.append(' ', button('Undo', () => save(previous, note)));
        if (removed) {
            const {id, ...values} = removed;
            note.append(' ', button('Undo', () => save(values, note)));
        }
        if (!data.servers.length) root.append(el('p', 'No servers added here yet. Add a trusted server to make its tools available.', 'at-card'));
        for (const row of data.servers) {
            const card = el('section', '', 'at-card'), actions = el('div', '', 'at-row'), status = el('p');
            const change = button('Edit', () => edit(row));
            const remove = button('Remove', () => {
                const cancel = button('Cancel', () => list('', null, row.id));
                actions.replaceChildren(el('span', 'Remove ' + row.name + ' on the next agent start?'), cancel,
                    button('Confirm removal', () => save({id: row.id, remove: true}, status, row)));
                cancel.focus();
            });
            actions.append(change, tester(() => row.url, status), remove);
            card.append(el('h4', row.name), el('p', row.url), el('p', row.providers.map(p => provider[p]).join(' · ')), actions, status);
            root.append(card);
            if (focusId === row.id) change.focus();
        }
        if (focusId === 'add') add.focus();
    }
    function edit(row = {}) {
        const form = el('form', '', 'at-card'), status = el('p'), actions = el('div', '', 'at-row');
        form.append(el('h3', row.id ? 'Edit server' : 'Add server'));
        function field(id, text, hint, max) {
            const label = el('label', text), input = el('input');
            input.id = 'at-' + id;
            input.value = row[id] || '';
            input.placeholder = hint;
            input.maxLength = max;
            input.required = true;
            input.autocomplete = 'off';
            input.spellcheck = false;
            label.append(input);
            form.append(label);
            return input;
        }
        const name = field('name', 'Name', 'Project docs', 48);
        const url = field('url', 'Server URL', 'http://localhost:8000/mcp', 512);
        url.type = 'url';
        form.append(el('p', 'Streamable HTTP without sign-in. Use HTTPS or local HTTP. Never enter keys or secrets.'));
        const choices = el('fieldset');
        choices.append(el('legend', 'Available to all new sessions of'));
        for (const [id, text] of Object.entries(provider)) {
            const label = el('label'), input = el('input');
            input.type = 'checkbox';
            input.id = 'at-' + id;
            input.value = id;
            input.checked = !!row.providers?.includes(id);
            label.append(input, ' ' + text);
            choices.append(label);
        }
        const submit = el('button', 'Save', 'at-primary');
        submit.type = 'submit';
        actions.append(submit, tester(() => url.value.trim(), status), button('Cancel', () => list('', null, row.id || 'add')));
        form.append(choices, el('p', 'Only add servers you trust. Testing lists tools without running them. Agents may send data to these servers. Choosing a provider makes its new sessions private only.'), actions, status);
        form.oninput = () => status.textContent = '';
        form.onsubmit = e => {
            e.preventDefault();
            const providers = [...choices.querySelectorAll(':checked')].map(c => c.value);
            if (!providers.length) return report(status, 'Choose Claude or Codex, or both.', true);
            save({id: row.id, name: name.value.trim(), url: url.value.trim(), providers}, status);
        };
        root.replaceChildren(form);
        name.focus();
    }
    function recovery(revision) {
        const actions = el('div', '', 'at-row'), status = el('p');
        const offer = button('Start over…', () => {
            report(status, 'This backs up agent-tools.json and starts with no MCP servers. You will need to add them again.');
            const cancel = button('Cancel', () => {
                recovery(revision);
                root.querySelector('button')?.focus();
            });
            const confirm = button('Back up and start over', async () => {
                cancel.disabled = confirm.disabled = true;
                const turn = ++generation;
                try {
                    const saved = await Busy.wait('Saving tools…', request('/recover', {confirm: true, revision}));
                    if (turn !== generation) return;
                    data = saved.settings;
                    list('The original file is in the data folder as ' + saved.backup + '. Restart affected agents to apply changes.');
                } catch (err) {
                    if (turn !== generation) return;
                    report(status, err.message, true);
                    actions.replaceChildren(button('Reload Tools', open));
                }
                root.querySelector('button')?.focus();
            });
            actions.replaceChildren(cancel, confirm);
            cancel.focus();
        });
        actions.append(button('Retry', open), offer);
        root.replaceChildren(el('h3', 'MCP server list damaged'),
            el('p', 'New agents start without added servers. Restore agent-tools.json from a trusted backup and retry, or back up the damaged file and start over.'),
            status, actions);
    }
    async function open() {
        root = document.getElementById('agent-tools');
        // The page stays mounted when another tab or channel is opened.
        if (!root || root.querySelector('form')) return;
        const turn = ++generation;
        root.textContent = 'Loading tools…';
        try {
            const next = await request('');
            if (turn !== generation) return;
            data = next;
            list();
        } catch (err) {
            if (turn !== generation) return;
            if (err.damaged) return recovery(err.damaged);
            root.replaceChildren(el('p', err.message), button('Retry', open));
        }
    }
    window.AgentTools = {open};
})();
