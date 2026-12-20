// The Agents page: its tabs, "Add agent" (which agents this computer has, and a form for a local model), and the rows
// with Start, Stop and Remove of the models that were added. What is typed stays until it is added or emptied.
(function () {
    'use strict';
    const $ = id => document.getElementById(id);
    const dialog = $('agent-overview'), open = $('ov-add'), box = $('agent-add'), rows = $('ov-models');
    if (!dialog || !box || window.self !== window.top) return;
    const PLACES = [['Ollama', 'http://localhost:11434/v1'], ['LM Studio', 'http://localhost:1234/v1'], ['llama.cpp', 'http://localhost:8080/v1'], ['Other', '']];
    const KEEP = 'agent-add';
    let view = 'list', data = null, drawn = '', drawnAgents = '', seen = '', busy = {}, faults = {};

    function el(tag, cls, text) {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    }
    function button(text, cls, act) {
        const b = el('button', cls, text);
        b.type = 'button';
        b.onclick = act;
        return b;
    }
    /** The server's answer. What went wrong is always a sentence for the owner. */
    async function ask(path = '', body, method) {
        let r;
        try {
            r = await fetch('/api/local-models' + path, { method: method || (body ? 'POST' : 'GET'), cache: 'no-store',
                headers: { 'Content-Type': 'application/json', 'X-Session-Token': window.__SESSION_TOKEN__ || '' }, body: body && JSON.stringify(body) });
        } catch { return { error: 'WingsDesk doesn’t answer. Try again in a moment.' }; }
        const answer = await r.json().catch(() => ({}));
        return r.ok ? answer : { error: typeof answer.error === 'string' ? answer.error : 'That didn’t work. Nothing was changed.', field: answer.field };
    }

    // --- Tabs: Tools is there as soon as agent-tools.js is ---
    const tabs = { list: $('agent-tab-list'), tools: $('agent-tab-tools') };
    function show(to) {
        if (to === 'tools' && !window.AgentTools) to = 'list';
        const changed = to !== view;
        view = to;
        $('agent-tabs').hidden = !window.AgentTools;
        $('agent-list-view').hidden = view !== 'list';
        box.hidden = view !== 'add';
        $('agent-tools').hidden = view !== 'tools';
        open.hidden = view !== 'list';
        $('overview-note').hidden = view === 'tools';
        for (const [name, tab] of Object.entries(tabs)) {
            const on = (name === 'tools') === (view === 'tools');
            tab.setAttribute('aria-selected', String(on));
            tab.tabIndex = on ? 0 : -1;
        }
        if (view === 'tools' && dialog.open) window.AgentTools.open?.();
        if (changed) keep();
    }
    const back = () => { show('list'); open.focus(); };
    tabs.list.onclick = () => show(view === 'tools' && dirty() ? 'add' : 'list');
    tabs.tools.onclick = () => show('tools');
    $('agent-tabs').onkeydown = e => {
        if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
        e.preventDefault();
        (e.target === tabs.tools ? tabs.list : tabs.tools).click();
        (view === 'tools' ? tabs.tools : tabs.list).focus();
    };

    // --- The form ---
    const form = el('form', 'shared-dialog add-agent-form'), fields = {};
    form.noValidate = true;
    form.autocomplete = 'off';
    function field(key, label, hint, placeholder) {
        const l = el('label', 'shared-field'), input = el('input'), small = el('small', '', hint);
        input.name = key;
        input.placeholder = placeholder;
        input.spellcheck = false;
        input.autocapitalize = 'off';
        small.id = 'agent-add-' + key;
        input.setAttribute('aria-describedby', small.id);
        l.append(el('span', '', label), input);
        fields[key] = input;
        return [l, small];
    }
    const places = el('div', 'add-agent-places'), result = el('p', 'add-agent-result'), broken = el('p', 'shared-error');
    places.setAttribute('role', 'group');
    places.setAttribute('aria-label', 'What runs your model');
    result.setAttribute('role', 'status');
    for (const [name, address] of PLACES) {
        const b = button(name, 'review-plain', () => {
            if (address || PLACES.some(p => p[1] === fields.address.value)) fields.address.value = address;
            changed();
            (address ? fields.model : fields.address).focus();
        });
        b.dataset.address = address;
        places.append(b);
    }
    const choices = el('datalist');
    choices.id = 'agent-add-models';
    const more = el('details'), add = el('button', 'review-main', 'Add'), test = button('Test', 'review-plain', tryIt), foot = el('div', 'add-agent-buttons');
    add.type = 'submit';
    more.append(el('summary', '', 'It needs an access key'),
        ...field('key_env', 'Name of the variable that holds the key', 'Write only the name of the environment variable, never the key itself. The app reads the key from there and doesn’t store it.', 'MY_API_KEY'));
    foot.append(test, add);
    form.append(el('h3', '', 'Add a local model'), el('p', 'ov-help', 'A model that runs on this computer, or at an address you know. It can chat. It can’t open files or use tools.'), broken,
        ...field('name', 'Name', '', 'My model'), el('span', 'shared-field', 'What runs your model?'), places,
        ...field('address', 'Address', 'It often ends with /v1.', 'http://localhost:11434/v1'),
        ...field('model', 'Model', 'As the program calls it, for example llama3.2. Test shows the names it knows.', 'llama3.2'), choices, more, result, foot);
    fields.model.setAttribute('list', choices.id);
    fields.name.maxLength = 40;
    fields.address.maxLength = 300;

    const values = () => Object.fromEntries(Object.entries(fields).map(([k, i]) => [k, i.value.trim()]));
    const dirty = () => Object.values(values()).some(Boolean);
    /** Also after a new start of the page. The key's field is left out: somebody may have pasted the key itself. */
    function keep() {
        const { key_env, ...rest } = values();
        try {
            if (view !== 'add' && !dirty()) sessionStorage.removeItem(KEEP);
            else sessionStorage.setItem(KEEP, JSON.stringify({ ...rest, view }));
        } catch { /* no room: only a new start of the page loses it */ }
    }
    function tell(text, kind = '', at) {
        result.textContent = text;
        result.dataset.kind = kind;
        for (const [k, i] of Object.entries(fields)) k === at ? i.setAttribute('aria-invalid', 'true') : i.removeAttribute('aria-invalid');
        if (!at) return;
        if (at === 'key_env') more.open = true;
        fields[at]?.focus();
    }
    function changed() {
        const name = fields.name.value.trim().toLowerCase().replace(/[ ._-]+/g, '-').replace(/^-|-$/g, '');
        $('agent-add-name').textContent = 'In the chat you call it with @' + (/^[a-z0-9-]+$/.test(name) ? name : 'my-model') + '.';
        const address = fields.address.value.trim(), known = PLACES.some(p => p[1] && p[1] === address);
        for (const b of places.children) b.setAttribute('aria-pressed', String(b.dataset.address ? b.dataset.address === address : !!address && !known));
        tell('');
        keep();
    }
    form.addEventListener('input', changed);

    async function tryIt() {
        if (test.disabled) return;
        const asked = values(), key = JSON.stringify(asked);
        if (!asked.address) return tell('Write the address.', 'bad', 'address');
        tell('Testing… This can take half a minute while the model loads.');
        test.disabled = true;
        const answer = await ask('/test', asked);
        test.disabled = false;
        if (document.activeElement === document.body && view === 'add' && dialog.open) test.focus();
        if (key !== JSON.stringify(values())) return;  // the answer is about something else now
        choices.replaceChildren(...(answer.models || []).map(m => new Option(m, m)));
        const names = (answer.models || []).slice(0, 5).join(', ');
        const at = { address: 'address', unknown: 'address', model: 'model', choose: 'model', key: 'key_env', nokey: 'key_env' }[answer.result];
        tell(answer.error || answer.text + (['model', 'choose'].includes(answer.result) && names ? ' It has: ' + names + '.' : ''),
            answer.result === 'works' ? 'good' : answer.result === 'choose' ? '' : 'bad', answer.error ? answer.field : at);
    }
    form.onsubmit = async e => {
        e.preventDefault();
        if (add.disabled) return;
        add.disabled = true;
        const answer = await ask('', values());
        add.disabled = false;
        if (answer.error) {
            tell(answer.error, 'bad', answer.field);
            if (document.activeElement === document.body && dialog.open) add.focus();
            return;
        }
        form.reset();
        more.open = false;
        choices.replaceChildren();
        changed();
        show('list');
        await load();
        rows.querySelector(`[data-name="${answer.name}"] button`)?.focus();
        showToast(`${answer.label} is added. Start it, then write to @${answer.name}.`, 'success');
    };

    // --- The agents that this computer has ---
    const known = el('section', 'add-agent-known'), knownList = el('div', 'add-agent-rows');
    known.append(el('h3', '', 'Agents for the command line'), el('p', 'ov-help', 'These work on your project: they can read and change files there.'), knownList);
    const leave = button('← Back to agents', 'review-plain', back);
    box.append(leave, el('div', 'add-agent-columns'));
    box.lastChild.append(form, known);
    function drawAgents() {
        const native = window.pywebview?.api?.start_agent_menu, key = JSON.stringify([data.agents, !!native]);
        if (key === drawnAgents) return;
        drawnAgents = key;
        knownList.replaceChildren(...data.agents.map(a => {
            const row = el('div', 'add-agent-row'), words = el('div'), state = el('small', a.installed ? 'add-agent-on' : '', a.installed ? 'Installed' : 'Not installed');
            const head = el('div', 'add-agent-head');
            head.append(el('strong', '', a.label), state);
            words.append(head);
            const how = a.how || (a.menu && !native ? 'In WingsDesk’s own window: WingsDesk → Start agent.' : '');
            if (how) words.append(el('p', '', how));
            row.append(words);
            if (a.menu && native) {
                const start = button('Start…', 'review-plain', () => native());
                start.setAttribute('aria-label', `Start ${a.label}…`);
                start.title = 'Opens the menu “Start agent”';
                row.append(start);
            }
            return row;
        }));
    }

    // --- The models that were added ---
    async function act(model, kind) {
        if (busy[model.name]) return;
        busy[model.name] = kind;
        delete faults[model.name];
        drawModels();
        const answer = await ask('/' + encodeURIComponent(model.name) + (kind === 'remove' ? '' : '/' + kind), kind === 'remove' ? undefined : {}, kind === 'remove' ? 'DELETE' : 'POST');
        delete busy[model.name];
        if (answer.error) faults[model.name] = answer.error;
        await load();
        if (kind === 'remove' && !answer.error) {
            if (dialog.open && view === 'list') open.focus();
            showToast(`${model.label} is removed.`);
        }
        window.AgentsPanel?.refresh(true);
    }
    const remove = model => askOnce(`Remove ${model.label}?`, [`The chat no longer knows @${model.name}.` + (model.running.length ? ' It is stopped first.' : ''),
        'Its messages stay. The model itself stays on your computer.'], 'Remove', () => act(model, 'remove'));
    function drawModels() {
        const key = JSON.stringify([data.models, data.broken, busy, faults]);
        if (key === drawn) return;
        drawn = key;
        const at = rows.contains(document.activeElement) ? [document.activeElement.closest('[data-name]')?.dataset.name, document.activeElement.dataset.act] : null;
        rows.hidden = !data.models.length && !data.broken;
        const list = data.models.map(m => {
            const on = m.running.length > 0, now = busy[m.name], row = el('div', 'add-agent-row'), words = el('div'), head = el('div', 'add-agent-head'), acts = el('div', 'add-agent-buttons');
            row.dataset.name = m.name;
            head.append(el('strong', '', m.label), el('small', on ? 'add-agent-on' : '', { start: 'Starting…', stop: 'Stopping…', remove: 'Removing…' }[now] || (on ? 'Running' : 'Not running')));
            words.append(head, el('p', '', `@${m.running[0] || m.name} · ${m.model}`));
            if (faults[m.name]) { const p = el('p', 'shared-error', faults[m.name]); p.setAttribute('role', 'alert'); words.append(p); }
            for (const [kind, text, run] of [on ? ['stop', 'Stop', () => act(m, 'stop')] : ['start', 'Start', () => act(m, 'start')], ['remove', 'Remove…', () => remove(m)]]) {
                const b = button(text, 'review-plain', run);
                b.dataset.act = kind === 'remove' ? kind : 'run';
                b.setAttribute('aria-label', text.replace('…', '') + ' ' + m.label);
                b.setAttribute('aria-disabled', String(!!now));
                acts.append(b);
            }
            row.append(words, acts);
            return row;
        });
        rows.replaceChildren(el('h3', '', 'Your local models'), ...(data.broken ? [el('p', 'shared-error', data.broken)] : []), ...list);
        if (at) rows.querySelector(`[data-name="${at[0]}"] [data-act="${at[1]}"]`)?.focus();
    }
    let turn = 0;
    async function load() {
        const mine = ++turn, answer = await ask();
        if (mine !== turn || !answer.agents) return;
        data = answer;
        broken.textContent = data.broken;
        drawAgents();
        drawModels();
    }

    open.onclick = () => {
        show('add');
        load();
        fields.name.focus();
    };
    document.addEventListener('agents-overview', e => {
        const key = JSON.stringify(e.detail.map(a => [a.name, a.state === 'offline']));
        if (!dialog.open || key === seen) return;
        seen = key;
        load();
    });
    window.addEventListener('pywebviewready', () => { if (data) drawAgents(); });
    window.addEventListener('load', () => show(view));
    window.AddAgent = {
        /** The page opens: as it was left while something is typed or Tools was open. */
        opened() {
            show(view === 'add' && !dirty() ? 'list' : view);
            load();
        },
        list: () => show('list'),
    };
    try {
        const kept = JSON.parse(sessionStorage.getItem(KEEP) || 'null');
        for (const k of ['name', 'address', 'model']) if (typeof kept?.[k] === 'string') fields[k].value = kept[k];
        if (kept?.view === 'add') view = 'add';
    } catch { /* starts empty */ }
    changed();
    show(view);
})();
