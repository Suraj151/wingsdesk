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
    const alerts = {limited: 'Usage limit reached', signin: 'Sign-in needed', billing: 'Billing problem',
        failed: 'Stopped with an error', context_full: 'Context full', question: 'Answer in terminal'};
    const states = { ...alerts, approval: 'Approval in terminal',  working: 'Working', tool: 'Using a tool', idle: 'Ready', unknown: 'No recent signal',
        offline: 'Offline', active: 'Working' };
    const labels = { 'auto-review':'Automatic review', 'workspace-write':'Workspace edits', default: 'Launcher defaults', 'read-only': 'Read only', plan: 'Plan mode', acceptEdits:'Accept edits', auto:'Auto', locked:'Read only · No escalation' };
    const headers = { 'X-Session-Token': window.__SESSION_TOKEN__ || '' };
    const busy = state => ['working', 'tool', 'active'].includes(state);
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
    let selected = null;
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
            item.onclick = () => { selected = a.name; rendered = ''; renderCards(); };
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
        selected = shown[next].name;
        rendered = '';
        renderCards();
        picklist.querySelector('[aria-selected="true"]')?.scrollIntoView({block: 'nearest'});
    });
    function focusAgent(name) {
        selected = name;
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
    window.AgentsPanel = { focus: focusAgent, refresh, answer, terminalControl, terminalRoute, needs, lastLines };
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
            const count = (a.children || []).filter(c => busy(c.state)).length;
            const work = a.state === 'tool' && a.tool ? 'Running ' + a.tool : stateText(a);
            const left = a.context_left ?? (a.capacity && Number.isFinite(a.tokens) ? 100 * (1 - a.tokens / a.capacity) : null);
            const pct = Number.isFinite(left) ? 100 - left : null;
            const parts = [work];
            if (count) parts.push(count + (count === 1 ? ' worker' : ' workers'));
            if (Number.isFinite(pct)) parts.push(Math.min(100, Math.max(0, Math.round(pct))) + '% context');
            if (Number.isFinite(a.session_left)) parts.push(Math.round(100 - a.session_left) + '% 5h');
            if (Number.isFinite(a.weekly_left)) parts.push(Math.round(100 - a.weekly_left) + '% week');
            const line = el('button', '', 'ov-row');
            line.type = 'button';
            line.dataset.agent = a.name;
            line.dataset.state = a.state;
            const name = a.label || a.name;
            const model = typeof a.model === 'string' ? a.model.trim() : '';
            const claude = /^claude-(opus|sonnet|haiku)-(\d+)-(\d+)(?:-\d{8})?$/i.exec(model);
            const current = claude ? claude[1][0].toUpperCase() + claude[1].slice(1) + ' ' + claude[2] + '.' + claude[3] : model;
            const known = current && !/^(unknown|default|unavailable|—)$/i.test(current);
            const tag = el('strong', known ? name + ' (' + current + ')' : name);
            line.append(tag, el('span', parts.join(' · ')));
            line.title = [tag.textContent, ...parts].join(' · ').replace(/% (context|5h|week)/g, '% $1 used');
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
                if (r.ok && r.name !== a.name && selected === a.name) selected = follow = r.name;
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
    function card(a, expanded) {
        const box = el('section', null, 'ov-agent');
        box.dataset.agent = a.name;
        const head = el('div', null, 'ov-line');
        head.append(el('h3', a.label || a.name), el('b', stateText(a), a.approval ? 'ov-terminal' : busy(a.state) ? 'ov-live' : ''));
        box.append(head, el('small', ['@' + a.name, a.model, age(a.updated)].filter(Boolean).join(' · ')), look(a));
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
        const kids = a.children;
        const tree = el('details');
        tree.dataset.agent = a.name;
        tree.open = expanded.has(a.name);
        tree.append(el('summary', 'Background agents · ' + (kids ? kids.filter(k => busy(k.state)).length +
            ' active / ' + kids.length + ' seen' : 'unavailable')));
        for (const child of kids || []) {
            const item = el('div', child.name, 'ov-line');
            item.append(el('span', [states[child.state] || 'Unknown', age(child.updated)].filter(Boolean).join(' · ')));
            tree.append(item);
        }
        box.append(tree);
        return box;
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
    waits.onclick = () => openApprovals(true);
    function waitsAbove() {
        const count = terminalCount + browserCount, open = [...document.querySelectorAll(approvalsToggle.checkVisibility() ? 'dialog:modal, .review-dialog[open]' : 'dialog[open]')].at(-1);
        if (!count || !open || open === approvals) return waits.remove();
        const who = [...activity.values()].filter(a => a.approval).map(a => a.label || a.name);
        const text = !browserCount && who.length === 1 ? who[0] + ' waits for your approval' : count === 1 ? '1 approval waiting' : count + ' approvals waiting';
        if (waits.textContent !== text) waits.textContent = text;
        waits.title = 'Opens above this window. Nothing here is lost.';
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
    let stripKey = '';
    const foot = document.getElementById('ov-foot'), footText = foot.textContent;
    function renderCards() {
        if (!latest) return;
        const agents = latest;
        const shown = chooseFrom(agents);
        const key = JSON.stringify([!!window.pywebview?.api?.open_terminal, agents, agents.map(a => [age(a.updated),
            (a.children || []).map(c => age(c.updated))]), [...drafts], [...savedNotice], selected, query]);
        note.textContent = agents.length ? (window.overviewPreview ? 'Live chat · Updated ' : 'Local sessions · Updated ') + received.toLocaleTimeString() : 'No agent is running';
        foot.textContent = agents.length ? footText : 'No agent is running yet. To start Claude, Codex or Gemini, open the menu at the top: WingsDesk → Start agent. Add agent shows which others work here and how to start them.';
        if (rendered === key) return;
        // Typing a new name or using the colour picker: wait, so nothing typed is lost.
        if (document.activeElement?.matches?.('.ov-look input') && list.contains(document.activeElement)) return;
        const lookFocus = list.contains(document.activeElement) ? document.activeElement.closest('[data-look]')?.dataset.look : '';
        renderPicker(agents, shown);
        const expanded = new Set(Array.from(list.querySelectorAll('details[open]'), d => d.dataset.agent));
        const cards = shown.filter(a => a.name === selected).map(a => card(a, expanded));
        const editing = document.activeElement.closest('.ov-settings select')?.closest('.ov-agent');
        const i = editing ? cards.findIndex(c => c.dataset.agent === editing.dataset.agent) : -1;
        if (i < 0 || !cards[i].querySelector('.ov-settings')) {
            list.replaceChildren(...cards);
        } else {
            // Keep the native dropdown open while all live readings change.
            const settings = editing.querySelector('.ov-settings');
            const next = cards[i].querySelector('.ov-settings');
            for (const child of Array.from(editing.children)) if (child !== settings) child.remove();
            while (next.previousSibling) settings.before(cards[i].firstChild);
            while (next.nextSibling) settings.after(cards[i].lastChild);
            for (const child of Array.from(list.children)) if (child !== editing) child.remove();
            editing.before(...cards.slice(0, i));
            editing.after(...cards.slice(i + 1));
        }
        rendered = editing ? '' : key;
        if (lookFocus) list.querySelector(`.ov-agent[data-agent="${CSS.escape(selected || '')}"] [data-look="${CSS.escape(lookFocus)}"]`)?.focus({preventScroll: true});
    }
    function reveal() {
        latest = null;
        list.replaceChildren();
        picklist.replaceChildren();
        rendered = '';
        note.textContent = 'Loading agent activity…';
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
    function openApprovals(above = false) {
        if (!preparedAt || performance.now() - preparedAt > 600) prepareApprovals();
        preparedAt = 0;
        showApprovals(above === true);  // a page in the middle, or above a window that is in use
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
    let loading = null;
    async function refresh(force = false) {
        if (loading && !force) return;
        loading?.abort();
        const request = loading = new AbortController();
        const timeout = setTimeout(() => request.abort(), 6000);
        try {
            const read = () => fetch('/api/overview', { headers: {...headers, 'X-WingsDesk-Reports': 'skip'}, cache: 'no-store', signal: request.signal });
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
                return;
            }
            if (!res.ok) throw Error();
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
            latest = agents;
            document.dispatchEvent(new CustomEvent('agents-overview', {detail: agents}));
            received = new Date();
            // Ignore log timestamps, model lists and other details not shown in the strip.
            const key = JSON.stringify(agents.map(a => [
                terminalRoute(a), a.name, a.label, a.provider, a.state, a.approval, a.asks, a.error, a.lines, a.account_choice, a.model_choice, a.limit_reset, a.tool, a.model,
                a.context_left, a.capacity, a.tokens, a.session_left, a.weekly_left,
                (a.children || []).filter(c => busy(c.state)).length
            ]));
            if (key !== stripKey) {
                updateStrip(agents);
                announce(agents);
                stripKey = key;
            }
            if (!dialog.open) return;
            renderCards();
        } catch {
            if (request !== loading) return;
            latest = null;
            stripKey = rendered = '';
            announce([]);
            list.replaceChildren();
            strip.replaceChildren(el('span','Reconnecting to agent activity…'));
            note.textContent = 'Reconnecting. Check the CLI for pending requests.';
        }
        finally { clearTimeout(timeout); if (request === loading) loading = null; }
    }

    (window.PageStart ||= {})['agents-page'] = {
        at: () => !query && (window.AddAgent?.atList() ?? true),
        /** Whoever needs the user first, not the agent or the tab of the last visit. */
        show() {
            selected = null;
            query = search.value = '';
            rendered = '';
            reveal();
            window.AddAgent?.opened();
        },
    };
    toggle.onclick = () => pageButton('agents-page');
    // Hidden window: skip the poll; visibilitychange below refreshes as soon as it is shown.
    window.addEventListener('pywebviewready', () => refresh(true));
    setInterval(() => { if (!document.hidden) refresh(); }, 3000);
    refresh();
    approvalsToggle.onclick = () => {
        if (approvals.open) return approvals.close();
        openApprovals(!!document.querySelector('.center-reader[open]'));
        // Give the dialog its first paint before updating unrelated agent cards.
        requestAnimationFrame(() => setTimeout(() => { if (approvals.open) refresh(); }, 0));
    };
    document.addEventListener('visibilitychange', () => {
        refresh();
        if (document.hidden || !document.documentElement.classList.contains('desktop')) return;
        if (frame.src) frame.contentWindow?.postMessage({type:'refresh'}, origin);
    });
})();
