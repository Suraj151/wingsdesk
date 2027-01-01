(() => {
    const dialog = document.querySelector('#agent-overview');
    const openAgents = toolPage(dialog);
    const list = document.querySelector('#overview-list');
    const note = document.querySelector('#overview-note');
    const toggle = document.querySelector('#overview-toggle');
    const approvals = document.querySelector('#approvals-dialog');
    const showApprovals = toolPage(approvals);
    const approvalsToggle = document.querySelector('#approvals-toggle');
    const terminalList = document.querySelector('#ov-terminal-list');
    if (window.self !== window.top) {
        toggle.hidden = true;
        approvalsToggle.hidden = true;
        return;
    }
    // Usage limit reached · Paused until …: one brief text for the status line, the composer note and Members.
    const paused = new Map();
    const PauseClock = '<svg class="paused-clock" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>';
    window.UsagePause = {
        /** An own agent by its name or as me/agent, another person's as owner/agent. */
        own(name) {
            const [owner, agent] = String(name).split('/');
            return agent && owner.toLowerCase() === window.Shared?.me()?.toLowerCase() ? agent : String(name);
        },
        get(name) {
            name = this.own(name);
            const p = paused.get(name);
            if (p) return p.until && p.until * 1000 <= Date.now() ? null : p;
            const theirs = name.includes('/') && window.Activity?.member(name);
            return theirs && theirs.activity === 'waiting:limited' ? theirs : null;
        },
        text(name) {
            const p = this.get(name);
            return p ? this.words(p) : '';
        },
        words(p) {
            if (!p.until) return 'Usage limit reached · Paused';
            const at = new Date(p.until * 1000);
            return 'Usage limit reached · Paused until ' + at.toLocaleDateString(undefined, {day: 'numeric', month: 'short'}) + ' ' +
                at.toLocaleTimeString(undefined, {hour: '2-digit', minute: '2-digit', hour12: false});
        },
        names() { return [...paused.keys()].filter(n => this.get(n)); },
        /** Under a text field: "codex · Usage limit reached · Paused until … — the message will be delivered then",
         *  with one button to ask another agent instead (Slack: the "Do not disturb" note above the message box). */
        note(box, names, input) {
            if (!box) return;
            const own = [...new Set(names.map(n => this.own(n)))].filter(n => this.get(n));
            const others = (window.Shared?.agentsIn() || Object.keys(typeof agentConfig !== 'undefined' ? agentConfig : {})).filter(n => !this.get(n));
            const key = JSON.stringify([own.map(n => [n, this.text(n)]), others[0]]);
            if (box._key === key) return;
            box._key = key;
            box.hidden = !own.length;
            box.replaceChildren();
            for (const name of own) {
                const row = el('div', null, 'paused-row');
                const icon = el('span', null, 'paused-icon');
                icon.innerHTML = PauseClock;
                row.append(icon, el('span', '@' + name + ' · ' + this.text(name) + ' — the message will be delivered then', 'paused-text'));
                if (others[0] && input) {
                    const other = others[0];
                    const swap = el('button', 'Ask ' + ((typeof agentConfig !== 'undefined' && agentConfig[other]?.label) || other) + ' instead', 'review-plain paused-swap');
                    swap.type = 'button';
                    swap.dataset.agent = other;
                    swap.onclick = () => {
                        const re = new RegExp('(^|[^\\w.-])@(?:[\\w-]+/)?' + name.replace(/[-]/g, '\\-') + '(?![\\w-])', 'gi');
                        const tag = '@' + (window.Shared?.agentTag(other) || other);
                        input.value = re.test(input.value) ? input.value.replace(re, (m, pre) => pre + tag) : tag + ' ' + input.value;
                        input.dispatchEvent(new Event('input', {bubbles: true}));
                        input.focus();
                    };
                    row.append(swap);
                }
                box.append(row);
            }
        },
        clock: PauseClock,
        set(agents) {
            const key = JSON.stringify(agents.filter(a => a.paused).map(a => [a.name, a.paused.until, a.paused.since]));
            if (key === this._key) return;
            this._key = key;
            paused.clear();
            for (const a of agents) if (a.paused) paused.set(a.name, a.paused);
            clearTimeout(this._timer);
            const next = Math.min(...[...paused.values()].map(p => p.until ? p.until * 1000 - Date.now() : Infinity));
            if (Number.isFinite(next)) this._timer = setTimeout(() => { this._key = ''; this.set(agents.map(a => this.get(a.name) ? a : {...a, paused: null})); }, Math.max(0, next) + 50);
            document.dispatchEvent(new CustomEvent('usage-pause'));
        },
    };
    const alerts = {limited: 'Usage limit reached', signin: 'Sign-in needed', billing: 'Billing problem',
        failed: 'Stopped with an error', context_full: 'Context full', question: 'Answer in terminal'};
    const states = { ...alerts, approval: 'Approval in terminal',  working: 'Working', tool: 'Using a tool', idle: 'Ready', unknown: 'No recent signal',
        offline: 'Offline', active: 'Working', waiting: 'Waiting for its background work', stopped: 'Stopped before it finished' };
    const labels = { 'auto-review':'Automatic review', 'workspace-write':'Workspace edits', default: 'Launcher defaults', 'read-only': 'Read only', plan: 'Plan mode', acceptEdits:'Accept edits', auto:'Auto', locked:'Read only · No escalation' };
    const headers = { 'X-Session-Token': window.__SESSION_TOKEN__ || '' };
    const busy = state => ['working', 'tool', 'active'].includes(state);
    // One worker list gives both numbers: unfinished = active + waiting; finished workers are not counted.
    function workerCounts(a) {
        const kids = a.children || [];
        const active = kids.filter(c => busy(c.state)).length;
        const waiting = kids.filter(c => c.state === 'waiting').length;
        return {active, waiting, unfinished: active + waiting};
    }
    function workerText({active, unfinished}) {
        if (!unfinished) return '';
        const total = unfinished + (unfinished === 1 ? ' worker' : ' workers');
        return active === unfinished ? total : total + ' (' + (active ? active + ' active' : 'none active') + ')';
    }
    function el(tag, text, cls) {
        const item = document.createElement(tag);
        if (cls) item.className = cls;
        if (text != null) item.textContent = text;
        return item;
    }
    // Both the agent card and Approvals can be rebuilt during a native dialog.
    const accountReviews = new Map();
    function syncReview(button) {
        const review = accountReviews.get(button.dataset.reviewAgent);
        button.disabled = !!review;
        button.nextElementSibling.textContent = review?.sent
            ? 'Choice sent. Check Claude for confirmation.' : review ? 'Review in progress…' : '';
    }
    function updateReviews(name, message = '') {
        for (const button of document.querySelectorAll('.ov-account-review')) {
            if (button.dataset.reviewAgent !== name) continue;
            syncReview(button);
            if (message) button.nextElementSibling.textContent = message;
        }
    }
    function addAccountReview(container, agent) {
        const api = window.pywebview?.api;
        if (!api?.review_account) {
            container.append(el('small', 'Open the Claude terminal to choose an account.'));
            return;
        }
        const button = el('button', 'Review account change', 'ov-account-review');
        button.type = 'button';
        const status = el('small');
        status.setAttribute('role', 'status');
        const name = agent.name;
        button.dataset.reviewAgent = name;
        container.append(button, status);
        syncReview(button);
        button.onclick = async () => {
            if (accountReviews.has(name)) return;
            const review = {sent: false, registered: agent.registered_at, prompt: agent.approval};
            accountReviews.set(name, review);
            updateReviews(name);
            let message = '';
            try {
                const result = await Busy.wait('Opening account review…', api.review_account(name));
                review.sent = result === 'sent';
                if (!review.sent) message = result === 'cancelled' ? 'Left in terminal.'
                    : 'Prompt changed or unavailable. Check the Claude terminal.';
            } catch (_) {
                message = 'Review this choice in the Claude terminal.';
            } finally {
                if (!review.sent) accountReviews.delete(name);
                updateReviews(name, message);
                if (review.sent) refresh(true);
            }
        };
    }
    function stateText(a) {
        if (a.account_choice) return 'Account choice needed';
        if (a.model_choice) return 'Choose model in terminal';
        if (window.UsagePause.get(a.name)) return window.UsagePause.text(a.name);
        if (a.state === 'limited' && a.limit_reset)
            return 'Usage limit reached · Resets ' + new Date(a.limit_reset * 1000).toLocaleString();
        return states[a.state] || 'Unknown';
    }
    /** What this agent's terminal needs from its owner, as one sentence without the name, or ''. */
    function needs(a) {
        const said = a.error ? ' It said: ' + a.error : '';
        if (a.asks) return a.asks;
        if (a.approval) return (a.account_choice || a.model_choice ? 'needs your choice: ' : 'asks for your permission: ') + a.approval;
        return a.state === 'question' ? 'needs your answer in the terminal.'
            : a.state === 'signin' ? 'needs you to sign in again. Sign in in its terminal, then send your message again.' + said
            : a.state === 'limited' ? 'reached its usage limit.' + said
            : a.state === 'billing' ? 'has a billing problem.' + said
            : a.error ? 'stopped with an error: ' + a.error : '';
    }
    /** The last lines of a terminal nobody could put into words. Always as text. */
    function lastLines(a, count) {
        const box = el('div', a.lines.split('\n').slice(-count).join('\n'), 'ov-lines');
        box.setAttribute('aria-label', 'Last lines of the terminal of ' + (a.label || a.name));
        return box;
    }
    /** "claude-opus-5-6" → "Opus 5.6"; other programs' own model names stay as they are; '' when not known. */
    function modelName(model) {
        const id = typeof model === 'string' ? model.trim() : '';
        if (/^(unknown|default|unavailable|inherit|—)$/i.test(id)) return '';
        const claude = /^(?:claude-)?(opus|sonnet|haiku|fable)(?:-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?)?$/i.exec(id);
        if (!claude) return id;
        return claude[1][0].toUpperCase() + claude[1].slice(1).toLowerCase() + (claude[2] ? ' ' + claude[2] + (claude[3] ? '.' + claude[3] : '') : '');
    }
    function age(t) {
        if (!t) return '';
        const s = Math.max(0, Math.floor(Date.now() / 1000 - t));
        return s < 60 ? s + 's ago' : s < 3600 ? Math.floor(s / 60) + 'm ago' : Math.floor(s / 3600) + 'h ago';
    }
    function metric(label, value, detail) {
        const box = el('div', null, 'ov-metric');
        const pct = Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : null;
        box.append(el('span', label), el('strong', pct === null ? '—' : Math.round(pct) + '%'));
        if (pct !== null) {
            const meter = el('progress');
            meter.setAttribute('aria-label', label);
            meter.max = 100;
            meter.value = pct;
            box.append(meter);
        }
        box.append(el('small', detail || 'Unavailable'));
        return box;
    }
    const strip = el('div', null, 'ov-strip');
    strip.setAttribute('aria-label', 'Current agent activity');
    const app = document.querySelector('#app-main');
    app?.append(strip);
    const names = document.querySelector('#ov-names');
    // Quick settings for many agents: a searchable list, and only the selected agent's card is rendered.
    const pick = document.querySelector('#ov-pick');
    const search = document.querySelector('#ov-search');
    const picklist = document.querySelector('#ov-picklist');
    const pendingPermissions = new Map();
    const liveLabels = {
        codex: {ask: 'Ask for approval', auto: 'Approve for me', full: 'Full Access', read: 'Read Only'},
        claude: {manual: 'Ask before edits', acceptEdits: 'Accept edits', plan: 'Plan mode', auto: 'Auto'}
    };
    // What the CLI reports, in the words of the list "Default permissions for new sessions". Only exact matches.
    const reported = {
        codex: {'workspace-write · on-request · Automatic review': 'Automatic review', 'danger-full-access · never': 'Full Access',
            'workspace-write · on-request': 'Workspace edits · ask to escalate',
            'read-only · on-request': 'Read only · ask to escalate', 'read-only · never': 'Read only · block escalation'},
        claude: {default: 'Ask before edits', manual: 'Ask before edits', acceptEdits: 'Accept file edits',
            plan: 'Plan only', auto: 'Automatic review', bypassPermissions: 'Full access without questions'}
    };
    const codexPermissions = {
        ask: 'workspace-write · on-request', auto: 'workspace-write · on-request · Automatic review',
        full: 'danger-full-access · never', read: 'read-only · on-request'
    };
    function matchesTurn(a, pending) {
        return a.permission_turn && a.permissions && a.permissions === codexPermissions[pending.mode];
    }
    function permissionText(a) {
        const pending = pendingPermissions.get(a.name);
        if (!pending) {
            if (a.permissions) return reported[a.provider]?.[a.permissions] || a.permissions;
            const started = policies[a.launch_permission]?.[0];
            return started ? started + ' (started with this, confirmed with the next answer)' : '—';
        }
        const mode = liveLabels[a.provider]?.[pending.mode] || 'Change';
        if (pending.status === 'confirm') return mode + ' · Check terminal confirmation';
        if (a.provider === 'codex') {
            // Only a recorded turn can confirm the choice. Never infer it from a launch preset.
            if (matchesTurn(a, pending))
                return reported.codex[a.permissions];
            return mode + ' · Checking on next message';
        }
        if (pending.status === 'unconfirmed') return mode + ' · Unconfirmed';
        return mode;
    }
    let selected = null, requested = null;  // a cached list may predate the explicit choice
    let query = '';
    const needsYou = a => !!(a.approval || a.model_choice || alerts[a.state]);
    function matches(a) {
        if (!query) return true;
        const hay = [a.name, a.label, a.provider, a.model, stateText(a)].filter(Boolean).join(' ').toLowerCase();
        return query.split(/\s+/).every(w => hay.includes(w));
    }
    let follow = null;  // a renamed agent: stay on it once the list has its new name
    function chooseFrom(agents) {
        const shown = agents.filter(matches);
        if (requested && shown.some(a => a.name === requested)) selected = requested;
        if (follow && shown.some(a => a.name === follow)) { selected = follow; follow = null; }
        if (!shown.some(a => a.name === selected))
            selected = (shown.find(needsYou) || shown[0] || {}).name || null;
        return shown;
    }
    function renderPicker(agents, shown) {
        pick.hidden = agents.length < 2;
        const items = shown.map(a => {
            const item = el('button', null, 'ov-pickitem');
            item.type = 'button';
            item.id = 'ov-pick-' + a.name;
            item.setAttribute('role', 'option');
            item.setAttribute('aria-selected', String(a.name === selected));
            item.dataset.agent = a.name;
            item.dataset.state = needsYou(a) ? 'attention' : busy(a.state) ? 'working' : a.state;
            item.tabIndex = -1;
            item.title = (a.label || a.name) + ' · ' + stateText(a);
            item.append(el('span', null, 'ov-pickdot'), el('strong', a.label || a.name),
                el('span', [a.provider, stateText(a)].filter(Boolean).join(' · ')));
            item.onclick = () => { follow = null; requested = selected = a.name; rendered = ''; renderCards(); };
            return item;
        });
        if (!items.length && agents.length) items.push(el('p', 'No agents match "' + search.value.trim() + '"', 'ov-empty'));
        picklist.replaceChildren(...items);
        if (selected) search.setAttribute('aria-activedescendant', 'ov-pick-' + selected);
        else search.removeAttribute('aria-activedescendant');
    }
    search.addEventListener('input', () => { query = search.value.trim().toLowerCase(); rendered = ''; renderCards(); });
    search.addEventListener('keydown', event => {
        if (!latest || !['ArrowDown', 'ArrowUp', 'Enter'].includes(event.key)) return;
        const shown = latest.filter(matches);
        if (!shown.length) return;
        event.preventDefault();
        if (event.key === 'Enter') {
            list.querySelector('.ov-agent button, .ov-agent select, .ov-agent summary')?.focus();
            return;
        }
        const i = shown.findIndex(a => a.name === selected);
        const next = event.key === 'ArrowDown' ? Math.min(shown.length - 1, i + 1) : Math.max(0, i - 1);
        follow = null;
        requested = selected = shown[next].name;
        rendered = '';
        renderCards();
        picklist.querySelector('[aria-selected="true"]')?.scrollIntoView({block: 'nearest'});
    });
    function focusAgent(name) {
        follow = null;
        requested = selected = name;
        query = search.value = '';
        rendered = '';
        window.AddAgent?.list();
        reveal();
    }
    function terminalRoute(agent) {
        const a = typeof agent === 'string' ? latest?.find(row => row.name === agent) || {name: agent} : agent;
        const provider = a.provider || latest?.find(row => row.name === a.name)?.provider || agentConfig[a.name]?.base || a.name.split('-')[0];
        if (!['codex', 'claude'].includes(provider) || /Win/.test(navigator.platform))
            return 'Switch to the window where you started @' + a.name + '. If it closed, restart the agent there.';
        if (window.pywebview?.api?.open_terminal) return '';
        return 'Open WingsDesk on the agent’s computer, then WingsDesk → Terminals.';
    }

    function terminalControl(agent) {
        const route = terminalRoute(agent);
        if (route) return el('small', route, 'ov-terminal-path');
        const open = el('button', 'Open terminal', 'review-plain');
        open.type = 'button';
        open.setAttribute('aria-label', 'Open the terminal of ' + (agent.label || agent.name));
        open.onclick = () => answer(agent.name);
        return open;
    }

    async function answer(name) {
        if (!window.pywebview?.api?.open_terminal) return focusAgent(name);
        try {
            if (await window.pywebview.api.open_terminal(name) !== false) return;
        } catch { /* A disconnected desktop bridge also needs a way back. */ }
        showToast('Could not open @' + name + ' here. In the owner’s WingsDesk window, select WingsDesk → Terminals.', 'error');
    }
    window.AgentsPanel = { word: state => states[state === 'background' ? 'waiting' : state], focus: focusAgent, refresh, answer, terminalControl, terminalRoute, needs, lastLines };
    const statusPills = document.getElementById('agent-status');
    let activity = new Map();
    // Preserve the normal pill menu on the agent name. Only the answer
    // badge and keyboard activation while waiting open the terminal.
    statusPills?.addEventListener('click', event => {
        const pill = event.target.closest('.status-pill');
        if (!pill || (!event.target.closest('.ov-answer') && event.detail !== 0)) return;
        const name = pill.id.slice('status-'.length);
        const agent = activity.get(name);
        if (agent?.state !== 'question') return;
        event.stopPropagation();
        if (terminalRoute(agent)) focusAgent(name);
        else answer(name);
    }, true);
    function syncStatusPills() {
        for (const pill of statusPills?.querySelectorAll('.status-pill') || []) {
            if (pill.classList.contains('pending')) continue;
            const agent = activity.get(pill.id.slice('status-'.length));
            const state = agent?.state;
            const question = state === 'question';
            const badge = pill.querySelector('.ov-answer');
            if (question && !badge) pill.append(el('span', 'Needs your answer', 'ov-answer'));
            if (!question && badge) badge.remove();
            const waiting = question || !!agent?.approval || state === 'approval';
            pill.classList.toggle('ov-terminal', waiting);
            pill.classList.toggle('ov-problem', !!alerts[state]);
            syncAgentDots();
            if (agent) {
                pill.dataset.activity = waiting ? 'available' : busy(state) ? 'working' :
                    state === 'offline' ? 'offline' : 'available';
                pill.dataset.activityLabel = question ? 'Needs your answer' : agent.model_choice ? 'Model choice needed' : waiting ? 'Approval needed' :
                    state === 'unknown' ? 'No signal' : states[state] || 'Unknown';
            } else {
                delete pill.dataset.activity;
                delete pill.dataset.activityLabel;
            }
            renderStatusPill(pill);
        }
    }
    if (statusPills) new MutationObserver(syncStatusPills).observe(statusPills, {childList:true});
    function updateStrip(agents) {
        const lines = [], pills = [];
        for (const a of agents) {
            const counts = workerCounts(a);
            const workers = workerText(counts);
            const work = a.state === 'tool' && a.tool ? 'Running ' + a.tool : stateText(a);
            const left = a.context_left ?? (a.capacity && Number.isFinite(a.tokens) ? 100 * (1 - a.tokens / a.capacity) : null);
            const pct = Number.isFinite(left) ? 100 - left : null;
            const parts = [work];
            if (workers) parts.push(workers);
            if (Number.isFinite(pct)) parts.push(Math.min(100, Math.max(0, Math.round(pct))) + '% context');
            if (Number.isFinite(a.session_left)) parts.push(Math.round(100 - a.session_left) + '% 5h');
            if (Number.isFinite(a.weekly_left)) parts.push(Math.round(100 - a.weekly_left) + '% week');
            const line = el('button', '', 'ov-row');
            line.type = 'button';
            line.dataset.agent = a.name;
            line.dataset.state = a.state;
            const name = a.label || a.name;
            const model = typeof a.model === 'string' ? a.model.trim() : '';
            const current = modelName(model);
            const tag = el('strong', current ? name + ' (' + current + ')' : name);
            line.append(tag, el('span', parts.join(' · ')));
            line.title = [tag.textContent, ...parts].join(' · ').replace(/% (context|5h|week)/g, '% $1 used') +
                (workers ? '\nWorkers: ' + counts.active + ' active, ' + counts.waiting + ' waiting for their background work' : '');
            line.onclick = () => focusAgent(a.name);
            lines.push(line);
            const pill = el('button', a.label || a.name, 'ov-name');
            pill.type = 'button';
            pill.dataset.agent = a.name;
            pill.dataset.state = a.state;
            pill.title = work;
            pill.onclick = line.onclick;
            pills.push(pill);
        }
        updateButtons(strip, lines);
        if (names) updateButtons(names, pills);
    }
    function updateButtons(parent, buttons) {
        const focused = document.activeElement;
        const index = Array.from(parent.children).indexOf(focused);
        if (index < 0 || !buttons[index] || focused.dataset.agent !== buttons[index].dataset.agent) {
            parent.replaceChildren(...buttons);
            return;
        }
        const next = buttons[index];
        focused.title = next.title;
        focused.dataset.state = next.dataset.state;
        focused.replaceChildren(...next.childNodes);
        for (const child of Array.from(parent.children)) if (child !== focused) child.remove();
        focused.before(...buttons.slice(0, index));
        focused.after(...buttons.slice(index + 1));
    }
    const policies = {
        default: ['Use launcher settings', 'Keep the permissions configured in the launcher and CLI.'],
        'auto-review': ['Automatic review', 'Codex can run commands and edit or delete files in writable folders. It automatically reviews requests in the initial conversation and may approve or deny them. Requires --approve-for-me support.'],
        'workspace-write': ['Workspace edits · ask to escalate', 'Codex can run commands and edit or delete files in writable folders without asking. You review requests for additional access. Add a project folder when starting Codex.'],
        'read-only': ['Read only · ask to escalate', 'Codex can read files and request approval for writes or restricted commands.'],
        locked: ['Read only · block escalation', 'Codex stays read only. Commands needing more access fail without asking.'],
        ask: ['Ask before tools', 'Gemini uses its default tool approval mode. Review prompts in the terminal.'],
        auto_edit: ['Allow file edits', 'Gemini can edit files automatically. Review other tool requests in the terminal.'],
        plan: ['Plan only', 'Claude can inspect and plan. Approve a plan before implementation.'],
        acceptEdits: ['Accept file edits', 'Claude can edit files without asking. Other actions may need approval.'],
        auto: ['Automatic review', 'Claude evaluates actions automatically. Some actions run without asking you.']
    };
    const drafts = new Map();
    const switches = new Map();
    let modelPending = [], checkingModels = false;
    async function refreshPendingModels() {
        if (checkingModels || !window.pywebview?.api?.request_model || !window.pywebview.api.status) return;
        checkingModels = true;
        try {
            const names = (await window.pywebview.api.status())?.modelPending || [];
            if (JSON.stringify(names) !== JSON.stringify(modelPending)) {
                modelPending = names;
                rendered = '';
                if (dialog.open) renderCards();
            }
        } catch { /* native API checks duplicate requests independently */ }
        finally { checkingModels = false; }
    }
    function sessionModel(a, box) {
        if (a.state === 'offline') return;
        if (a.provider !== 'claude' || !window.pywebview?.api?.request_model) {
            box.append(el('small', 'Model changes for this agent apply at next launch.'));
            return;
        }
        const row = el('label', 'Session model', 'ov-line');
        const select = el('select');
        select.name = 'sessionModel';
        select.setAttribute('aria-label', a.name + ' session model');
        select.add(new Option(a.model || 'Choose model…', ''));
        for (const m of a.models || []) {
            if (m !== 'default' && m !== a.model) select.add(new Option(m, m));
        }
        const item = switches.get(a.name);
        const current = item?.registered === a.registered_at ? item : null;
        const note = el('small', current?.message || 'Switch when idle and use this model at next launch.');
        note.setAttribute('role', 'status');
        if (current?.sent && a.model && (a.model === current.model || a.model === current.reported)) note.textContent = 'Active model: ' + a.model;
        select.disabled = !!current?.busy || modelPending.includes(a.name);
        if (!current?.busy && select.disabled) note.textContent = 'A model change is pending.';
        select.onchange = async event => {
            const model = select.value;
            select.value = '';
            if (!event.isTrusted || !model || select.disabled) return;
            const pending = {model, registered:a.registered_at, busy:true,
                message:'Confirm in WingsDesk. Waiting for the agent to finish…'};
            switches.set(a.name, pending);
            select.disabled = true;
            note.textContent = pending.message;
            let status;
            try { status = await window.pywebview.api.request_model(a.name, model); }
            catch { status = 'unavailable'; }
            pending.busy = false;
            select.disabled = false;
            pending.sent = ['sent','active'].includes(status);
            if (pending.sent) {
                const ids = a.models.filter(m => m.startsWith('claude-' + model + '-'));
                pending.reported = ids.length === 1 ? ids[0] : model;
            }
            pending.message = status === 'active' ? 'Active model: ' + model : pending.sent ? 'Requested ' + model + '. Waiting for the reported model.' :
                ({legacy:'Restart the agent to enable live changes.', cancelled:'Change cancelled.',
                  busy:'Check for a prompt or clear the agent’s input line first.', expired:'Request expired. Choose again.',
                  pending:'A change is already pending.', unconfirmed:'The agent did not confirm the switch. Check the terminal.'})[status]
                  || 'Session change unavailable. Check the terminal.';
            if (status !== 'pending') modelPending = modelPending.filter(n => n !== a.name);
            note.textContent = pending.message;
            rendered = '';
            renderCards();
        };
        row.append(select);
        box.append(row, note);
    }
    const savedNotice = new Map();
    function updateSave(button) {
        if (button.dataset.saving === 'true') return;
        const labels = {paired:'Review changes', checking:'Checking pairing…',
            waiting:'Waiting for Ubuntu…', offline:'View pairing setup', reconnecting:'Check connection'};
        button.textContent = labels[pairState] || 'Pair to review changes';
        button.disabled = button.dataset.dirty !== 'true' || ['waiting','checking','request','prompt','cooldown'].includes(pairState);
    }
    function controls(a) {
        const box = el('div', null, 'ov-settings');
        const draft = drafts.get(a.name) || { model:a.nextModel || 'default', preset:a.preset };
        const description = el('small', '', 'ov-policy');
        function explain() {
            description.textContent = (policies[draft.preset]?.[1] || draft.preset) +
                ' Applies at the next launch. Existing chat permissions stay in effect.';
        }
        explain();
        function menu(label, options, field) {
            const row = el('label', label, 'ov-line');
            const select = el('select');
            select.name = field;
            select.setAttribute('aria-label', a.name + ' ' + label);
            for (const opt of options) select.add(new Option(field === 'preset' ? (policies[opt]?.[0] || opt) : (labels[opt] || opt), opt));
            select.value = draft[field];
            select.disabled = !!draft.saving;
            select.onchange = () => {
                draft[field] = select.value;
                explain();
                savedNotice.delete(a.name);
                const changed = draft.model !== a.nextModel || draft.preset !== a.preset;
                draft.message = changed ? 'Unsaved changes. Review to save.' : 'No changes.';
                if (!changed) {
                    drafts.delete(a.name);
                    info.textContent = draft.message;
                    submit.dataset.dirty = 'false';
                    updateSave(submit);
                    return;
                }
                drafts.set(a.name, draft);
                info.textContent = draft.message;
                submit.dataset.dirty = 'true';
                updateSave(submit);
            };
            row.append(select);
            return row;
        }
        const info = el('small', draft.message || savedNotice.get(a.name) || 'Current session stays active.');
        const submit = el('button', draft.saving ? 'Awaiting owner' : 'Review changes', 'ov-save');
        submit.type = 'button';
        submit.dataset.dirty = String(drafts.has(a.name));
        submit.dataset.saving = String(!!draft.saving);
        submit.disabled = !!draft.saving;
        updateSave(submit);
        submit.onclick = async event => {
            if (pairState !== 'paired') {
                startPair(event);
                return;
            }
            submit.dataset.saving = 'true';
            draft.saving = true;
            draft.message = 'Confirm in the Approvals window.';
            openApprovals();
            info.textContent = draft.message;
            box.querySelectorAll('button,select').forEach(x => x.disabled = true);
            try {
                const response = await Busy.wait('Saving preset…', fetch('/api/overview/preset', {method:'POST',
                    headers:{...headers,'Content-Type':'application/json'},
                    body:JSON.stringify({name:a.name,model:draft.model,preset:draft.preset})}));
                const result = (await response.json()).result;
                if (response.ok && result === 'saved') {
                    drafts.delete(a.name);
                    draft.message = 'Saved. Relaunch this agent to apply.';
                    savedNotice.set(a.name, draft.message);
                } else {
                    draft.message = ({denied:'Declined. Settings unchanged.',pending:'Another change is pending.',
                        unpaired:'No confirmation received. Settings unchanged. Review again to retry.'})[result] || 'Settings unchanged.';
                }
            } catch { draft.message = 'Could not verify the save. Check the selected values.'; }
            finally {
                rendered = '';
                draft.saving = false;
                info.textContent = draft.message;
                refresh();
            }
        };
        if (a.provider === 'codex' && !a.choices.includes('auto-review')) {
            box.append(el('p', 'Automatic review is missing from the running server. Save drafts, then use WingsDesk → Server → Restart Server or restart the external room server.', 'ov-help'));
        }
        if (a.provider === 'gemini')
            box.append(el('small', 'Gemini folder trust and tool requests stay in its terminal. Model availability depends on your CLI and account.'));
        sessionModel(a, box);
        box.append(el('strong','Next launch'), menu('Model', a.models || ['default'], 'model'),
                   menu('Default permissions for new sessions', a.choices, 'preset'), description, info, submit);
        return box;
    }
    // Name and colour: moved here from the old top-bar pill menu. Same calls (rename_agent, local colour).
    const lookNotes = new Map();  // agent → last rename result, kept across redraws
    function look(a) {
        const box = el('div', null, 'ov-look');
        const L = window.AgentLook;
        if (!L) return box;
        const nameId = 'ov-look-name-' + a.name;
        const label = el('label', 'Name');
        label.htmlFor = nameId;
        const row = el('div', null, 'ov-look-row');
        const input = document.createElement('input');
        Object.assign(input, {type: 'text', id: nameId, maxLength: 24, spellcheck: false, value: a.label || a.name});
        input.className = 'ov-look-name';
        input.dataset.look = 'name';
        const rename = el('button', 'Rename', 'review-plain ov-look-rename');
        rename.type = 'button';
        rename.dataset.look = 'rename';
        const done = el('small', lookNotes.get(a.name) || '', 'ov-look-note');
        done.setAttribute('role', 'status');
        const send = () => {
            const value = input.value.trim();
            if (!value || value === (a.label || a.name)) { done.textContent = value ? 'Name unchanged.' : 'Type a name first.'; return; }
            rename.disabled = true;
            done.textContent = 'Renaming…';
            L.rename(a.name, value).then(r => {
                rename.disabled = false;
                // Saved: let the card show the new name (redraws wait while the name field has the focus).
                if (r.ok && document.activeElement === input) rename.focus({preventScroll: true});
                const text = !r.ok ? (r.why === 'offline' ? 'Not connected. Try again in a moment.' : 'Not renamed. The name may be taken; try another.')
                    : r.kept ? 'Shown as ' + value + '. Its @name stays @' + r.name + ': that name is taken.'
                    : 'Renamed to ' + value + ' (@' + r.name + ').';
                lookNotes.clear();
                lookNotes.set(r.name || a.name, text);
                if (r.ok && r.name !== a.name && selected === a.name) requested = selected = follow = r.name;
                // The card may have been drawn again meanwhile: write into the one on the screen.
                const note = list.querySelector(`.ov-agent[data-agent="${CSS.escape(r.name || a.name)}"] .ov-look-note`) || done;
                note.textContent = text;
                rendered = '';
                refresh();
                if (!r.ok) showToast(text, 'error');
            });
        };
        rename.onclick = send;
        input.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); send(); } });
        row.append(input, rename);
        const colours = el('div', null, 'ov-look-colours');
        colours.setAttribute('role', 'group');
        colours.setAttribute('aria-label', 'Colour of ' + (a.label || a.name));
        const current = () => L.colorOf(a.name).toLowerCase();
        const custom = document.createElement('input');
        custom.type = 'color';
        custom.className = 'ov-look-custom';
        custom.dataset.look = 'custom';
        custom.title = custom.ariaLabel = 'Pick any colour';
        const reset = el('button', 'Reset', 'review-plain ov-look-reset');
        reset.type = 'button';
        reset.dataset.look = 'reset';
        reset.title = 'Back to the default colour';
        const mark = () => {
            const now = current();
            for (const b of colours.querySelectorAll('.color-swatch')) {
                const on = b.dataset.color.toLowerCase() === now;
                b.classList.toggle('active', on);
                b.setAttribute('aria-pressed', on ? 'true' : 'false');
            }
            if (/^#[0-9a-f]{6}$/.test(now)) custom.value = now;
            reset.disabled = !L.custom(a.name);
            box.style.setProperty('--agent-color', now);
        };
        for (const c of L.swatches) {
            const b = el('button', null, 'color-swatch');
            b.type = 'button';
            b.dataset.color = c;
            b.dataset.look = 'swatch-' + c;
            b.style.background = c;
            b.title = b.ariaLabel = 'Colour ' + c;
            b.onclick = () => { L.setColor(a.name, c); mark(); };
            colours.append(b);
        }
        custom.addEventListener('input', () => { L.setColor(a.name, custom.value); mark(); });
        reset.onclick = () => { L.setColor(a.name, null); mark(); };
        colours.append(custom, reset);
        mark();
        box.append(label, row, done, el('strong', 'Colour'), colours);
        return box;
    }
    const cardLine = a => ['@' + a.name, a.model, age(a.updated)].filter(Boolean).join(' · ');
    function card(a, expanded) {
        const box = el('section', null, 'ov-agent');
        box.dataset.agent = a.name;
        const head = el('div', null, 'ov-line');
        head.append(el('h3', a.label || a.name), el('b', stateText(a), a.approval ? 'ov-terminal' : busy(a.state) ? 'ov-live' : ''));
        box.append(head, el('small', cardLine(a), 'ov-card-line'), look(a));
        if (alerts[a.state]) {
            const warning = el('div', stateText(a), 'ov-alert');
            const what = needs(a);
            warning.append(el('p', what ? (a.label || a.name) + ' ' + what : 'Check the terminal for details before retrying.'));
            if (a.lines) warning.append(lastLines(a, 8));
            box.append(warning);
        }
        if (a.approval) {
            const callout = el('div', a.approval, 'ov-alert');
            if (a.account_choice) addAccountReview(callout, a);
            else if (!a.model_choice) callout.append(el('p', 'Review the exact request in the ' + a.provider + ' terminal. This prompt needs a terminal response. For future requests, review the room’s PermissionRequest hook in /hooks.'));
            box.append(callout);
        }
        const metrics = el('div', null, 'ov-metrics');
        const context = Number.isFinite(a.context_left) ? a.context_left : a.capacity && Number.isFinite(a.tokens) ? 100 * (1 - a.tokens / a.capacity) : null;
        const used = v => Number.isFinite(v) ? 100 - v : null;
        metrics.append(metric('Context used', used(context), Number.isFinite(a.tokens) ? a.tokens.toLocaleString() + ' tokens used' : ''),
            metric('Week used', used(a.weekly_left), a.reset ? 'Resets ' + new Date(1000 * a.reset).toLocaleString() : Number.isFinite(a.weekly_left) ? 'Reset unavailable' : ''));
        if (Number.isFinite(a.session_left))
            metrics.append(metric('5h used', used(a.session_left), a.session_reset ? 'Resets ' + new Date(1000 * a.session_reset).toLocaleString() : ''));
        box.append(metrics);
        if (a.provider === 'claude' && !Number.isFinite(a.weekly_left))
            box.append(el('small', 'Weekly data appears when Claude Code reports it through the status line.'));
        const line = el('div', 'Current permissions', 'ov-line');
        line.append(el('strong', permissionText(a), 'ov-permission-value'));
        box.append(line);
        const actions = el('div', null, 'ov-actions');
        box.append(actions);
        if (['claude', 'codex'].includes(a.provider) || a.approval || alerts[a.state])
            actions.append(terminalControl(a));
        if (['codex', 'claude'].includes(a.provider) && a.state !== 'offline' && window.pywebview?.api?.request_permissions) {
            const change = el('button', 'Change permissions…', 'ov-permissions');
            change.type = 'button';
            const feedback = el('p', '', 'ov-live-result');
            feedback.setAttribute('role', 'status');
            function renderHint(row, node) {
                const pending = pendingPermissions.get(row.name);
                const show = row.provider === 'codex' && pending?.status === 'unconfirmed' && !matchesTurn(row, pending);
                node.textContent = show ? 'Check the terminal before retrying.' : '';
                node.hidden = !show;
            }
            renderHint(a, feedback);
            change.title = 'Change permissions for this running agent only. Leave the terminal input empty.';
            change.onclick = async event => {
                if (!event.isTrusted || change.disabled) return;
                change.disabled = true;
                try {
                    const reply = await Busy.wait('Requesting permissions…', window.pywebview.api.request_permissions(a.name));
                    const result = reply?.status || reply;
                    if (result === 'cancelled') return;
                    if (['sent', 'confirm', 'unconfirmed'].includes(result)) {
                        const current = latest?.find(row => row.name === a.name);
                        if (current && current.registered_at === a.registered_at &&
                            current.permissions === a.permissions && current.permission_turn === a.permission_turn) {
                            pendingPermissions.set(a.name, {status: result, mode: reply?.mode,
                                previous: a.permissions, turn: a.permission_turn, registered: a.registered_at});
                            const target = list.querySelector('.ov-permission-value');
                            if (target && selected === a.name) target.textContent = permissionText(current);
                        }
                        refresh();
                        if (a.provider === 'codex' && result !== 'confirm') {
                            const hint = list.querySelector('.ov-live-result');
                            if (hint && current && selected === a.name) renderHint(current, hint);
                            return;
                        }
                    }
                    const messages = {
                        sent: 'Permission selection sent. Check the terminal for the active mode.',
                        confirm: 'Confirm or cancel the permission warning in the agent terminal.',
                        busy: 'Wait for the agent to be idle and clear its terminal input.',
                        legacy: 'This agent predates live controls. Use its terminal or relaunch it once after saving work.',
                        unavailable: 'This mode is unavailable. Check the terminal and use a supported desktop launch on Linux or macOS.',
                        unconfirmed: 'Selection unconfirmed. Check the terminal before retrying.'
                    };
                    feedback.textContent = messages[result] || messages.unavailable;
                    feedback.hidden = false;
                    if (!feedback.isConnected) showToast(feedback.textContent);
                } catch {
                    showToast('Could not open live permissions. Check the agent terminal.', 'error');
                } finally { change.disabled = false; }
            };
            actions.append(change);
            box.append(feedback);
        }
        if (['codex', 'claude'].includes(a.provider) && a.state !== 'offline' && window.pywebview?.api?.request_switch) {
            const change = el('button', 'Switch session…', 'ov-switch');
            change.type = 'button';
            change.onclick = async event => {
                if (!event.isTrusted) return;
                try {
                    if (await window.pywebview.api.request_switch(a.name)) return;
                } catch { /* unavailable native bridge */ }
                showToast('Session unavailable. Check the agent terminal.', 'error');
            };
            actions.append(change);
        }
        if (a.state !== 'offline' && window.AgentCommands) {
            for (const kind of ['compact', 'stop']) {
                if (!window.pywebview?.api?.['request_' + kind]) continue;
                if (kind === 'compact' && !['claude', 'codex'].includes(a.provider)) continue;
                const button = el('button', kind === 'compact' ? 'Compact…' : 'Stop…', 'ov-switch');
                button.type = 'button';
                button.onclick = event => {
                    if (!event.isTrusted) return;
                    button.closest('dialog')?.close();
                    window.AgentCommands.act(kind, a.name);
                };
                actions.append(button);
            }
        }
        if (a.choices?.length) box.append(controls(a));
        const tree = workersSection(a, expanded);
        // A list that is already in the page is not moved into the new card: renderCards keeps it where it is.
        const place = tree.isConnected ? el('div') : tree;
        if (place !== tree) place.keep = tree;
        box.append(place);
        const profile = profileSection(a, expanded);
        if (profile) box.append(profile);
        return box;
    }
    // Background workers, like VS Code's list of running tasks: one row per worker, its details beside the list.
    // One list for every agent program (server: agents/workers.py reads each program's own files).
    const openWorker = new Map();  // agent → the worker whose details are open
    const workerTexts = new Map();  // agent + worker → {stamp, data, failed}: task and last report, read when opened
    const workerKey = child => child.id || child.name;
    const shortId = id => !id ? '' : id.includes('-') ? id.slice(-7) : id.slice(0, 7);  // Codex IDs start with the time
    function lasted(child) {
        const live = busy(child.state) || child.state === 'waiting';
        const s = Math.floor((live ? Date.now() / 1000 : child.updated) - child.started);
        if (!child.started || !(s >= 0)) return '';
        return (live ? 'running for ' : 'ran for ') + (s < 60 ? s + 's' : s < 3600 ? Math.floor(s / 60) + 'm'
            : Math.floor(s / 3600) + 'h ' + Math.floor(s % 3600 / 60) + 'm');
    }
    /** What the worker does now, in the words of the channel's activity note; else the last thing it said. */
    function workerNow(child) {
        if (child.activity) return window.Activity.label(child.activity) + (child.doing ? ' · ' + child.doing : '');
        return child.said ? (child.reported ? 'Reported: ' : 'Last message: ') + child.said : '';
    }
    const count = (n, one, many) => n.toLocaleString() + ' ' + (n === 1 ? one : many);
    const thousands = n => n < 1000 ? String(n) : Math.round(n / 1000).toLocaleString() + 'k';
    /** Puts `nodes` into `parent` in this order. A node already in its place is not touched: focus, scrolling and selected text stay. */
    function arrange(parent, nodes) {
        for (const node of [...parent.childNodes]) if (!nodes.includes(node)) node.remove();
        let at = parent.firstChild;
        for (const node of nodes) {
            if (node === at) at = at.nextSibling;
            else parent.insertBefore(node, at);
        }
    }
    function setText(node, text, title) {
        if (node.textContent !== text) node.textContent = text;
        node.hidden = !text;
        if (title !== undefined && node.title !== title) node.title = title;
    }
    function workersSection(a, expanded) {
        const old = [...list.querySelectorAll('.ov-workers')].find(node => node.dataset.agent === a.name);
        const tree = old || el('details', null, 'ov-workers');
        if (!old) {
            tree.dataset.agent = a.name;
            tree.open = expanded.has(a.name);
            tree.append(el('summary'), el('div', null, 'ov-workers-box'));
            tree.lastChild.append(el('p', '', 'ov-help'), el('ul', null, 'ov-worker-list'));
        }
        const kids = a.children, program = a.label || a.name;
        setText(tree.querySelector('summary'), 'Background agents · ' + (kids ? kids.filter(k => busy(k.state)).length +
            ' active / ' + kids.length + ' seen' : a.workers_unread ? 'not reported' : 'unavailable'));
        setText(tree.querySelector('.ov-help'), kids ? kids.length ? '' : program + ' has no background agents in this session.'
            : a.workers_unread ? 'WingsDesk cannot see background agents of ' + program + '. It can read those of Claude Code and Codex.'
            : a.state === 'offline' ? program + ' is not running.' : 'No session of ' + program + ' could be read.');
        drawWorkers(a, tree);
        return tree;
    }
    function drawWorkers(a, tree) {
        const ul = tree.querySelector('.ov-worker-list');
        // A steady order: unfinished first, then the newest start. The time of the last sign of life would shuffle the rows under the mouse.
        const done = k => ['idle', 'stopped'].includes(k.state);
        const kids = [...(a.children || [])].sort((x, y) => done(x) - done(y) || (y.started || 0) - (x.started || 0) ||
            (workerKey(x) < workerKey(y) ? -1 : 1));
        const rows = new Map([...ul.querySelectorAll('.ov-worker')].map(row => [row.dataset.worker, row.parentElement]));
        const chosen = kids.find(k => workerKey(k) === openWorker.get(a.name));
        if (!chosen) openWorker.delete(a.name);
        const old = ul.querySelector('.ov-worker-details');
        const nodes = [];
        for (const child of kids) {
            const key = workerKey(child);
            const li = rows.get(key) || workerRow(a.name, key, tree);
            if (nodes.includes(li)) continue;
            fillRow(li.firstChild, child, child === chosen);
            nodes.push(li);
            if (child === chosen) {
                const details = old?.dataset.worker === key ? old : workerDetails(a.name, key, tree);
                fillDetails(details, a, child);
                nodes.push(details);
            }
        }
        ul.hidden = !nodes.length;
        ul.classList.toggle('with-details', !!chosen);
        ul.style.setProperty('--rows', nodes.length);
        const focused = ul.contains(document.activeElement) && document.activeElement;
        const top = old?.scrollTop, texts = [...(old?.querySelectorAll('.ov-worker-text') || [])].map(n => [n, n.scrollTop]);
        arrange(ul, nodes);
        if (focused?.isConnected && document.activeElement !== focused) focused.focus({preventScroll: true});
        if (old?.isConnected && old.scrollTop !== top) old.scrollTop = top;
        for (const [node, y] of texts) if (node.scrollTop !== y) node.scrollTop = y;
    }
    function chooseWorker(name, key, tree) {
        if (key) openWorker.set(name, key); else openWorker.delete(name);
        if (workerTexts.get(name + '\n' + key)?.failed) workerTexts.delete(name + '\n' + key);  // opened again: try again
        const agent = latest?.find(row => row.name === name);
        if (agent) drawWorkers(agent, tree);
    }
    function workerRow(name, key, tree) {
        const li = el('li'), row = el('button', null, 'ov-worker');
        row.type = 'button';
        row.dataset.worker = key;
        for (const part of ['title', 'state', 'now', 'facts']) row.append(el('span', '', 'ov-worker-' + part));
        row.onclick = () => {
            const opened = openWorker.get(name) !== key;
            chooseWorker(name, opened ? key : '', tree);
            // One column: the details stand under their row; bring their beginning into view.
            const details = opened && tree.querySelector('.ov-worker-details');
            if (details && details.getBoundingClientRect().top > row.getBoundingClientRect().top + 10) row.scrollIntoView({block: 'nearest'});
        };
        li.append(row);
        return li;
    }
    function fillRow(row, child, chosen) {
        const [title, state, now, facts] = row.children;
        const name = child.title || child.name;
        setText(title, name, name);
        setText(state, [states[child.state] || 'Unknown', age(child.updated)].filter(Boolean).join(' · '));
        const doing = workerNow(child);
        setText(now, doing, doing);
        setText(facts, [modelName(child.model) || 'model not reported', lasted(child),
            Number.isFinite(child.tools) && count(child.tools, 'tool use', 'tool uses'),
            Number.isFinite(child.tokens) && thousands(child.tokens) + ' tokens in context', shortId(child.id)].filter(Boolean).join(' · '));
        row.dataset.state = child.state;
        row.setAttribute('aria-expanded', String(chosen));
    }
    function workerDetails(name, key, tree) {
        const box = el('li', null, 'ov-worker-details');
        box.dataset.worker = key;
        const head = el('div', null, 'ov-worker-head'), close = el('button', '×', 'ov-worker-close');
        close.type = 'button';
        close.title = 'Close';
        close.setAttribute('aria-label', 'Close the details');
        close.onclick = () => {
            chooseWorker(name, '', tree);
            [...tree.querySelectorAll('.ov-worker')].find(row => row.dataset.worker === key)?.focus({preventScroll: true});
        };
        head.append(el('strong'), close);
        box.append(head, el('dl', null, 'ov-profile-fields'));
        return box;
    }
    function fillDetails(box, a, child) {
        const name = child.title || child.name;
        setText(box.querySelector('strong'), name);
        const dl = box.querySelector('dl');
        const fields = new Map([...dl.children].map(node => [node.dataset.field, node]));
        const nodes = [];
        const add = (label, value, long) => {
            let field = fields.get(label);
            if (!field) {
                field = el('div', null, 'ov-field' + (long ? ' ov-worker-long' : ''));
                field.dataset.field = label;
                field.append(el('dt', label), el('dd', '', long ? 'ov-worker-text' : ''));
            }
            setText(field.lastChild, value);
            nodes.push(field);
        };
        add('State', [states[child.state] || 'Unknown', age(child.updated)].filter(Boolean).join(' · '));
        add('Model', modelName(child.model) || 'Not reported');
        add('Started', child.started ? new Date(1000 * child.started).toLocaleString() : 'Not reported');
        const time = lasted(child);
        add('Run time', time ? time[0].toUpperCase() + time.slice(1) : 'Not reported');
        add('Tool uses', Number.isFinite(child.tools) ? child.tools.toLocaleString() : 'Not reported');
        add('Tokens in context', Number.isFinite(child.tokens) ? child.tokens.toLocaleString() : 'Not reported');
        if (child.kind) add('Kind', child.kind);
        if (child.id) add('ID', child.id);
        if (child.activity) add('Doing now', workerNow(child), true);
        const key = a.name + '\n' + workerKey(child), read = workerTexts.get(key);
        const {data, failed} = read || {};
        const cut = '\n\n… The rest is not shown.';
        const none = !child.id || failed ? 'Could not be read.' : 'Reading…';
        add('Last report', data ? data.said ? (data.reported ? '' : 'No report yet. Its last message:\n\n') + data.said + (data.said_cut ? cut : '')
            : 'Nothing said yet.' : none, true);
        add('Task', data ? data.task ? data.task + (data.task_cut ? cut : '')
            : data.task_hidden ? 'Codex keeps the task encrypted, so it cannot be shown.' : 'The task was not recorded.' : none, true);
        arrange(dl, nodes);
        readWorker(a, child, key);
    }
    /** Task and last report, read again only when the worker has moved on. */
    async function readWorker(a, child, key) {
        const stamp = child.updated + ' ' + child.state, known = workerTexts.get(key);
        if (!child.id || known?.stamp === stamp || known?.busy) return;
        const entry = {stamp, data: known?.data, busy: true};
        workerTexts.set(key, entry);
        try {
            const res = await fetch('/api/overview/worker?' + new URLSearchParams({agent: a.name, worker: child.id}),
                {headers, cache: 'no-store', signal: AbortSignal.timeout(8000)});
            if (!res.ok) throw Error();
            entry.data = await res.json();
        } catch {
            entry.failed = !entry.data;
        }
        entry.busy = false;
        for (const other of workerTexts.keys()) if (workerTexts.size > 20 && other !== key) workerTexts.delete(other);
        const agent = latest?.find(row => row.name === a.name);
        const tree = [...list.querySelectorAll('.ov-workers')].find(node => node.dataset.agent === a.name);
        if (agent && tree && openWorker.get(a.name) === workerKey(child)) drawWorkers(agent, tree);
    }
    // What the app learned about the agent (server: agent_profile.measures). Read-only, Slack's profile panel:
    // one frame per field, the label above its value. A measure without data is not shown at all.
    function profileSection(a, expanded) {
        const p = a.profile;
        if (!p) return null;
        const pct = v => Math.round(100 * v) + '%';
        const n = v => Number.isInteger(v) ? String(v) : v.toFixed(1);
        const rate = r => r && [pct(r.mean), '90%: ' + pct(r.low) + '–' + pct(r.high), 'n ' + n(r.n)];
        const span = s => s < 90 ? Math.round(s) + ' s' : s < 5400 ? Math.round(s / 60) + ' min' : (s / 3600).toFixed(1) + ' h';
        const when = t => new Date(1000 * t).toLocaleString();
        const fields = [];
        const add = (label, value, detail) => { if (value) fields.push([label, value, detail || '']); };
        add('Kind and model', [p.kind, p.model].filter(Boolean).join(' · '));
        add('Context window', p.capacity && Math.round(p.capacity / 1000) + 'k tokens');
        add('Known since', p.first_seen && when(p.first_seen));
        add('Channels', p.channels?.length && p.channels.map(c => '#' + c).join(', '));
        add('Active', p.active_share && pct(p.active_share.mean), p.active_share && 'of ' + span(p.active_share.seconds) + ' watched');
        for (const [label, key] of [['Answers a mention within 5 min', 'reply5'], ['Answers a mention within 30 min', 'reply30'],
                                    ['Answers at once (2 min)', 'at_once'], ['Takes points down when asked', 'noting'],
                                    ['Reports the points it took', 'reported_share'], ['Delivered reports rejected', 'rejections']]) {
            const r = rate(p[key]);
            if (r) add(label, r[0], r.slice(1).join(' · '));
        }
        add('Typical answer time', Number.isFinite(p.latency) && span(p.latency),
            Number.isFinite(p.reply_chars) ? 'replies about ' + Math.round(p.reply_chars) + ' characters' : '');
        add('Slips most on', p.slips?.length && p.slips.map(([what, count]) => what.replace(/^decision:(\d+)$/, 'decision [$1]')
            .replace(/^rule:(\d+)$/, 'rule $1').replace(/^tool:/, 'tool error: ') + ' (' + n(count) + '×)').join('; '));
        for (const [kind, r] of Object.entries(p.kinds || {})) {
            const label = r.high < .6 ? ' · needs care' : r.low >= .8 ? ' · strong' : '';
            add('Done well: ' + kind + ' work', pct(r.mean) + label, '90%: ' + pct(r.low) + '–' + pct(r.high) + ' · n ' + n(r.n));
        }
        add('Tool errors', p.errors_per_100 && n(p.errors_per_100.mean) + ' per 100 calls', p.errors_per_100 && 'n ' + n(p.errors_per_100.n) + ' calls');
        add('Retries after an error', p.retries && n(p.retries));
        add('Restarts', p.restarts_per_day && n(p.restarts_per_day) + ' a day');
        add('Compactions', p.compactions && String(p.compactions), p.compaction_every ? 'about every ' + span(p.compaction_every) : '');
        add('Usage-limit pauses', p.pauses && n(p.pauses), p.limit_until ? 'paused until ' + when(p.limit_until) : '');
        add('Failed pastes', p.pastes_failed && n(p.pastes_failed));
        add('Corrections by a person', p.corrections && n(p.corrections));
        if (!fields.length) return null;
        const section = el('details', null, 'ov-profile');
        section.dataset.agent = 'profile:' + a.name;
        section.open = expanded.has(section.dataset.agent);
        section.append(el('summary', 'Profile · ' + fields.length + ' measures'));
        const grid = el('dl', null, 'ov-profile-fields');
        for (const [label, value, detail] of fields) {
            const field = el('div', null, 'ov-field');
            field.append(el('dt', label), el('dd', value));
            if (detail) field.append(el('small', detail));
            grid.append(field);
        }
        section.append(grid, el('small', 'Counted from what happens in the app; older events count half after 3 days. Used for this agent’s own context, never shown to others.', 'ov-profile-note'));
        return section;
    }
    let terminalCount = 0;
    let browserCount = 0;
    function updateBadge() {
        const count = terminalCount + browserCount;
        const label = count ? 'Approvals (' + count + ')' : 'Approvals';
        if (approvalsToggle.textContent !== label) approvalsToggle.textContent = label;
        approvalsToggle.classList.toggle('ov-pending', count > 0);
        approvalsToggle.title = 'Approvals: ' + (count ? browserCount + ' here · ' + terminalCount + ' in a terminal' : 'no pending requests');
        toggle.classList.remove('ov-pending');
        waitsAbove();
    }
    // A large window covers the Approvals button: the same button then stands inside that window.
    const waits = el('button', '', 'waits-above');
    waits.type = 'button';
    waits.onclick = () => openApprovals();
    function waitsAbove() {
        const count = terminalCount + browserCount, open = [...document.querySelectorAll(approvalsToggle.checkVisibility({ visibilityProperty: true }) ? 'dialog:modal, .review-dialog[open]' : 'dialog[open]')].filter(d => !d.closest('[inert]')).at(-1);
        if (!count || !open || open === approvals) return waits.remove();
        const who = [...activity.values()].filter(a => a.approval).map(a => a.label || a.name);
        const text = !browserCount && who.length === 1 ? who[0] + ' waits for your approval' : count === 1 ? '1 approval waiting' : count + ' approvals waiting';
        if (waits.textContent !== text) waits.textContent = text;
        waits.title = 'Opens Approvals. This window comes back as it is when you close it.';
        const head = open.querySelector('.review-head'), x = head?.querySelector('.review-x');
        waits.classList.toggle('floating', !x);
        if (x) { if (x.previousSibling !== waits) x.before(waits); } else if (waits.parentElement !== open) open.append(waits);
    }
    document.addEventListener('focusin', () => { if (terminalCount + browserCount || waits.isConnected) waitsAbove(); });
    function setBrowserCount(count) {
        if (browserCount === count) return;
        browserCount = count;
        document.querySelector('#ov-count').textContent = count ? '(' + count + ' pending)' : '';
        updateBadge();
    }
    // Share the latest status response with the dialog. Never persist a
    // snapshot or use it to authorize an action.
    let latest = null;
    let received;
    let rendered = '';
    // A redraw between the press and the release of the mouse would take the button away under it.
    let pressing = false;
    dialog.addEventListener('pointerdown', () => { pressing = true; }, true);
    for (const type of ['pointerup', 'pointercancel', 'blur']) addEventListener(type, e => {
        if (!pressing || type === 'blur' && e.target !== window) return;
        pressing = false;
        setTimeout(() => { if (dialog.open) renderCards(); });
    }, true);
    /** Times move on with every reading. They are written into their place; only what else is shown draws a card anew. */
    const withoutTimes = a => ({ ...a, updated: 0, profile: a.profile && { ...a.profile, last_seen: 0, active_share: a.profile.active_share && { ...a.profile.active_share, seconds: 0 } }, children: a.children?.map(c => ({ ...c, updated: 0 })) });
    let stripKey = '';
    const foot = document.getElementById('ov-foot'), footText = foot.textContent;
    /** Until the first fresh reading, what acts on an agent is locked: a previous reading can paint the page, but cannot
        authorize actions. Locked is all that is not named here; what only shows, a colour and a name are free at once. */
    let previous = false;
    const FREE = '.ov-line:not(:has(button, select, input)), .ov-card-line, .ov-look, .ov-metrics, .ov-workers, .ov-profile';
    function lock() {
        for (const part of list.querySelectorAll(':scope > .ov-agent > *')) part.inert = previous && !part.matches(FREE);
    }
    function renderCards() {
        if (!latest) return;
        const agents = latest;
        const shown = chooseFrom(agents);
        const key = JSON.stringify([!!window.pywebview?.api?.open_terminal, agents.map(withoutTimes), [...drafts], [...savedNotice], selected, query]);
        note.textContent = agents.length ? (window.overviewPreview ? 'Live chat · Updated ' : 'Local sessions · Updated ') + received.toLocaleTimeString() : 'No agent is running';
        foot.textContent = agents.length ? footText : 'No agent is running yet. To start Claude, Codex or Gemini, open the menu at the top: WingsDesk → Start agent. Add agent shows which others work here and how to start them.';
        if (pressing) return;
        if (rendered === key) {
            const a = agents.find(x => x.name === selected), old = a && [...list.children].find(node => node.dataset.agent === selected);
            if (!old) return;
            lock();
            setText(old.querySelector('.ov-card-line'), cardLine(a));
            if (old.querySelector('.ov-workers')) workersSection(a, new Set());
            const fields = '.ov-profile > dl', watched = profileSection(a, new Set())?.querySelector('dl');
            if (watched && old.querySelector(fields)?.textContent !== watched.textContent) old.querySelector(fields)?.replaceWith(watched);
            return;
        }
        // Typing a new name or using the colour picker: wait, so nothing typed is lost.
        if (document.activeElement?.matches?.('.ov-look input') && list.contains(document.activeElement)) return;
        const lookFocus = list.contains(document.activeElement) ? document.activeElement.closest('[data-look]')?.dataset.look : '';
        renderPicker(agents, shown);
        const expanded = new Set(Array.from(list.querySelectorAll('details[open]'), d => d.dataset.agent));
        const cards = shown.filter(a => a.name === selected).map(a => card(a, expanded));
        // The card and its list of workers stay in the page (focus, scrolling, selected text); the rest is drawn again.
        // An open dropdown under Next launch stays too while all live readings change.
        const editing = document.activeElement.closest('.ov-settings select')?.closest('.ov-agent');
        arrange(list, cards.map(card => {
            const old = [...list.children].find(node => node.dataset.agent === card.dataset.agent);
            if (!old) return card;
            const settings = editing === old && card.querySelector('.ov-settings') && old.querySelector('.ov-settings');
            arrange(old, [...card.childNodes].map(node => node.keep || node.classList?.contains('ov-settings') && settings || node));
            return old;
        }));
        rendered = editing ? '' : key;
        lock();
        if (lookFocus) list.querySelector(`.ov-agent[data-agent="${CSS.escape(selected || '')}"] [data-look="${CSS.escape(lookFocus)}"]`)?.focus({preventScroll: true});
    }
    function reveal() {
        previous = true;
        lock();
        if (latest && !window.sessionEnded) {
            renderCards();
            note.textContent = 'Refreshing · Last updated ' + received.toLocaleTimeString();
        } else {
            list.replaceChildren();
            picklist.replaceChildren();
            note.textContent = 'Loading agent activity…';
        }
        refresh(true);
        openAgents();
        list.closest('.tool-body').scrollTop = 0;
    }
    // Approvals live in their own window, separate from the agent overview.
    const progress = el('p', '', 'ov-help');
    progress.id = 'approval-progress';
    progress.setAttribute('role', 'status');
    progress.hidden = true;
    terminalList.before(progress);
    let slowTimer, timeoutTimer, preparedAt = 0;
    function finishCheck() {
        clearTimeout(slowTimer);
        clearTimeout(timeoutTimer);
        progress.hidden = true;
        approvalsToggle.removeAttribute('aria-busy');
    }
    function prepareApprovals() {
        if (!panelRoom || !frame.src || frame.hidden) return;
        preparedAt = performance.now();
        finishCheck();
        progress.textContent = 'Checking for approval requests…';
        progress.hidden = false;
        approvalsToggle.setAttribute('aria-busy', 'true');
        slowTimer = setTimeout(() => {
            progress.textContent = 'Still checking the private panel… You can close this window while it loads.';
        }, 900);
        timeoutTimer = setTimeout(() => {
            finishCheck();
            if (!approvals.open) return;
            progress.hidden = false;
            progress.textContent = 'No response yet. Reopen Approvals to retry or open Agents and select the agent.';
        }, 7000);
        frame.contentWindow?.postMessage({type:'refresh'}, origin);
    }
    // Start the read on press. Only a click opens the dialog, never a hover or a background update.
    approvalsToggle.addEventListener('pointerdown', e => {
        if (e.button === 0 && e.isPrimary) prepareApprovals();
    });
    approvals.addEventListener('close', () => {
        preparedAt = 0;
        finishCheck();
    });
    function openApprovals() {
        if (!preparedAt || performance.now() - preparedAt > 600) prepareApprovals();
        preparedAt = 0;
        showApprovals();
        if (panelRoom && (!frame.src || frame.hidden || Date.now() - lastSeen > 5000)) connectOwner();
    }
    function renderTerminalWaits(agents) {
        const rows = agents.filter(a => a.approval).map(a => {
            const row = el('div', null, 'ov-term-item');
            if (a.account_choice) {
                row.append(el('strong', (a.label || a.name) + ' · Account choice needed'), el('p', a.approval));
                addAccountReview(row, a);
                row.append(terminalControl(a));
                return row;
            }
            row.append(el('strong', (a.label || a.name) + ' · Terminal response required'), el('p', a.approval),
                       terminalControl(a));
            return row;
        });
        terminalList.replaceChildren(...rows);
    }
    function announce(agents) {
        for (const a of agents) {
            if (!(needs(a) && window.pywebview?.api?.open_terminal)
                    && alerts[a.state] && activity.get(a.name)?.state !== a.state && typeof showToast === 'function')
                showToast((a.label || a.name) + ' · ' + stateText(a) + '. Open Agents for details.', 'error');
            if (a.account_choice && !activity.get(a.name)?.account_choice && typeof showToast === 'function')
                showToast((a.label || a.name) + ' needs an account choice. Open Agents to review.');
            if (a.model_choice && !activity.get(a.name)?.model_choice && typeof showToast === 'function')
                showToast((a.label || a.name) + ' needs a model choice. Open Approvals to review it.');
        }
        activity = new Map(agents.map(a => [a.name, a]));
        terminalCount = agents.filter(a => a.approval).length;
        renderTerminalWaits(agents);
        syncStatusPills();
        updateBadge();
    }
    const frame = document.querySelector('#ov-panel');
    const origin = 'http://127.0.0.1:8312';
    // Owner decisions run on a separate origin. Send only appearance names.
    function sendAppearance() {
        if (!frame.src) return;
        const {theme, accent} = document.documentElement.dataset;
        frame.contentWindow?.postMessage({type:'appearance', theme, accent}, origin);
    }
    frame.addEventListener('load', sendAppearance);
    new MutationObserver(sendAppearance).observe(document.documentElement,
        {attributeFilter:['data-theme', 'data-accent']});
    // Pairing is offered only on the Approvals page. Nothing asks for it at the start, over the chat or in the top bar.
    const about = document.querySelector('#pair-about');
    const pairedHelp = document.querySelector('#paired-help');
    let pairState = '';
    function showPair(state) {
        if (pairState === state || !['checking', 'offline', 'code', 'desktop', 'waiting', 'request', 'prompt',
            'cooldown', 'retry', 'reconnecting', 'paired'].includes(state)) return;
        pairState = state;
        const unpaired = ['desktop', 'retry', 'code'].includes(state);
        approvalsToggle.classList.toggle('ov-unpaired', unpaired);
        approvalsToggle.title = unpaired ? 'Approvals: not paired, click to read more' : 'Approvals: agent permission requests';
        about.hidden = !unpaired && !['waiting', 'request', 'prompt', 'cooldown'].includes(state);
        pairedHelp.hidden = state !== 'paired';
        list.querySelectorAll('.ov-save').forEach(updateSave);
    }
    showPair('checking');
    function startPair(event) {
        if (!event.isTrusted) return;
        if (['desktop','retry'].includes(pairState) && frame.src && !frame.hidden) {
            showPair('waiting');
            frame.contentWindow.postMessage({type:'start-pair'}, origin);
        } else {
            openApprovals();
        }
    }
    const hint = el('p', 'Checking the private approval panel…', 'ov-help');
    hint.setAttribute('role', 'status');
    frame.before(hint);
    let checking = false;
    let lastSeen = 0;
    // The owner panel only accepts framing from the default chat ports, so a
    // room on any other port (a preview or second room) uses terminal approvals.
    const panelRoom = ['8300', '8311'].includes(location.port) || origin === location.origin;  // the latter: test fixture
    async function connectOwner() {
        if (!panelRoom) {
            frame.hidden = true;
            frame.removeAttribute('src');
            showPair('offline');
            hint.hidden = false;
            hint.textContent = 'Your agents ask in their own terminals here, not on this page. To answer one, open Agents, select the agent and open its terminal.';
            setBrowserCount(0);
            return;
        }
        if (checking || !['127.0.0.1','localhost'].includes(location.hostname)) return;
        checking = true;
        try {
            await fetch(origin + '/ready', {mode:'no-cors', cache:'no-store', signal:AbortSignal.timeout(1800)});
            if (!frame.src || Date.now() - lastSeen > 12000) {
                setBrowserCount(0);
                showPair('checking');
                frame.hidden = true;
                lastSeen = Date.now();
                hint.hidden = false;
                hint.textContent = 'Connecting to the private owner panel…';
                frame.src = origin + '/';
            }
        } catch {
            finishCheck();
            frame.hidden = true;
            showPair('offline');
            frame.removeAttribute('src');
            hint.hidden = false;
            hint.textContent = 'Panel offline. On Ubuntu, run sh macos-linux/install.sh from the checkout and restart WingsDesk. Retrying automatically.';
            setBrowserCount(0);
        } finally { checking = false; }
    }
    window.addEventListener('message', e => {
        if (e.origin !== origin || e.source !== frame.contentWindow) return;
        if (e.data?.type === 'close-approvals') {
            if (approvals.open && document.activeElement === frame) approvals.close();
            return;
        }
        if (e.data?.type === 'owner-ready') {
            lastSeen = Date.now();
            if (['code', 'waiting', 'retry', 'reconnecting'].includes(e.data.state)) finishCheck();
            showPair(e.data.state);
            frame.hidden = false;
            hint.hidden = true;
            return;
        }
        if (e.data?.type !== 'approval-count') return;
        const n = e.data.count;
        if (!Number.isInteger(n) || n < 0 || n > 8) return;
        finishCheck();
        // Update the badge without interrupting a draft or reopening a dismissed request.
        setBrowserCount(n);
    });
    if (['127.0.0.1','localhost'].includes(location.hostname)) {
        connectOwner();
        if (panelRoom) setInterval(connectOwner, 5000);
    } else showPair('offline');
    let loading = null, failed = 0;
    async function refresh(force = false) {
        if (loading && !force) return;
        loading?.abort();
        const request = loading = new AbortController();
        const timeout = setTimeout(() => request.abort(), 6000);
        try {
            const read = () => (window.Held?.fetch || fetch)('/api/overview', { headers: {...headers, 'X-WingsDesk-Reports': 'skip'}, cache: 'no-store', signal: request.signal });
            let res = await read();
            if (request !== loading) return;
            if (window.overviewPreview && res.status === 403) {
                // A dashboard restart rotates its read token. Renew it without
                // reloading chat or touching the separate owner pairing.
                const root = await fetch('/', {cache:'no-store', signal:request.signal, mode:'same-origin', redirect:'error'});
                const token = (await root.text()).match(/window\.__SESSION_TOKEN__="([a-f0-9]{64})"/);
                if (request !== loading) return;
                if (token) {
                    headers['X-Session-Token'] = token[1];
                    res = await read();
                }
            }
            if (res.status === 404 && !window.overviewPreview && location.hostname === '127.0.0.1') {
                toggle.onclick = () => location.assign('http://127.0.0.1:8311/');
                throw Error();
            }
            // Refused: this page's key is no longer valid (the app was started again). Only a reload helps, so stop asking.
            if (res.status === 403 && !window.overviewPreview) window.sessionEnded = true;
            if (!res.ok) throw Object.assign(Error(), {status: res.status});
            const { agents } = await res.json();
            if (request !== loading) return;
            for (const [name, pending] of pendingPermissions) {
                const row = agents.find(a => a.name === name);
                if (!row || row.state === 'offline' || row.registered_at !== pending.registered ||
                    (row.permissions && row.permissions !== pending.previous) ||
                    (row.permission_turn && row.permission_turn !== pending.turn)) {
                    pendingPermissions.delete(name);
                }
            }
            for (const [name, review] of accountReviews) {
                if (!review.sent) continue;
                const row = agents.find(a => a.name === name);
                if (!row?.account_choice || row.registered_at !== review.registered || row.approval !== review.prompt) {
                    accountReviews.delete(name);
                    updateReviews(name);
                }
            }
            failed = 0;
            previous = false;  // the next drawing unlocks, with controls made from this reading
            for (const [name, entry] of switches) {
                if (!agents.some(a => a.name === name && a.registered_at === entry.registered && a.state !== 'offline'))
                    switches.delete(name);
            }
            latest = agents;
            if (!agents.some(a => a.name === requested)) requested = null;
            window.UsagePause.set(agents);
            document.dispatchEvent(new CustomEvent('agents-overview', {detail: agents}));
            received = new Date();
            // Ignore log timestamps, model lists and other details not shown in the strip.
            const key = JSON.stringify(agents.map(a => [
                terminalRoute(a), a.name, a.label, a.provider, a.state, a.approval, a.asks, a.error, a.lines, a.account_choice, a.model_choice, a.limit_reset, a.paused?.until, a.tool, a.model,
                a.context_left, a.capacity, a.tokens, a.session_left, a.weekly_left,
                workerText(workerCounts(a))
            ]));
            if (key !== stripKey) {
                updateStrip(agents);
                announce(agents);
                stripKey = key;
            }
            if (!dialog.open) return;
            refreshPendingModels();
            renderCards();
        } catch (error) {
            if (request !== loading) return;
            if (latest && !window.sessionEnded && LastRead.passing(error)) {  // says nothing about the agents: they stay, locked
                previous = true;
                lock();
                note.textContent = 'Could not refresh. Trying again… Last updated ' + received.toLocaleTimeString();
                if (++failed > 3) {  // the line under the chat must not go on saying that somebody works
                    stripKey = '';
                    strip.replaceChildren(el('span', 'Reconnecting to agent activity…'));
                }
                return;
            }
            latest = null;
            picklist.replaceChildren();
            stripKey = rendered = '';
            announce([]);
            list.replaceChildren();
            strip.replaceChildren(el('span', window.sessionEnded ? 'Reload the page to see agent activity.' : 'Reconnecting to agent activity…'));
            note.textContent = window.sessionEnded ? 'WingsDesk was started again. Reload the page.' : 'Reconnecting. Check the CLI for pending requests.';
        }
        finally { clearTimeout(timeout); if (request === loading) loading = null; }
    }

    (window.PageStart ||= {})['agents-page'] = {
        at: () => !query && (window.AddAgent?.atList() ?? true),
        /** Whoever needs the user first, not the agent or the tab of the last visit. */
        show() {
            requested = selected = follow = null;
            query = search.value = '';
            rendered = '';
            reveal();
            window.AddAgent?.opened();
        },
    };
    toggle.onclick = () => pageButton('agents-page');
    // Hidden window: skip the poll; visibilitychange below refreshes as soon as it is shown.
    window.addEventListener('pywebviewready', () => refresh(true));
    setInterval(() => { if (!document.hidden && !window.sessionEnded) refresh(); }, 3000);  // a rejected page waits for its reload
    refresh();
    approvalsToggle.onclick = () => {
        if (approvals.open && !approvals.closest('[inert]')) return approvals.close();  // inert: open, but below a file or a review
        openApprovals();
        // Give the dialog its first paint before updating unrelated agent cards.
        requestAnimationFrame(() => setTimeout(() => { if (approvals.open) refresh(); }, 0));
    };
    document.addEventListener('visibilitychange', () => {
        refresh();
        if (document.hidden || !document.documentElement.classList.contains('desktop')) return;
        if (frame.src) frame.contentWindow?.postMessage({type:'refresh'}, origin);
    });
})();
