// rules-panel.js -- Rules sidebar panel: render, CRUD, drag/drop, badges
// Extracted from chat.js PR 5.  Reads shared state via window.* bridges.

'use strict';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const RULE_MAX_CHARS = 160;
const RULE_REASON_MAX_CHARS = 240;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function autoGrowTextarea(el) {
    el.style.height = 'auto';
    el.style.height = el.scrollHeight + 'px';
}

function setupCharCounter(textareaId, counterId) {
    const ta = document.getElementById(textareaId);
    const counter = document.getElementById(counterId);
    if (!ta || !counter) return;

    function update() {
        autoGrowTextarea(ta);
        const len = ta.value.length;
        counter.textContent = `${len}/${RULE_MAX_CHARS}`;
        counter.classList.toggle('over', len >= RULE_MAX_CHARS);
    }
    ta.addEventListener('input', update);
    update();
}

// ---------------------------------------------------------------------------
// Setup
// ---------------------------------------------------------------------------

function setupRuleForm() {
    // Form is now inline via showCreateRule(), no persistent elements to set up
}

// ---------------------------------------------------------------------------
// State (local to rules-panel)
// ---------------------------------------------------------------------------

/** The rules of one place: this workspace, or one shared channel. The panel always works on `ruleBook`. */
class RuleBook extends ChannelData {
    constructor(channel = null) {
        super('rules', channel);
        this.mayApprove = !channel;
        this.own = channel ? [] : null;
    }
    // The workspace's own rules stay in window.rules, where the chat's proposal cards look them up.
    get rules() { return this.own ?? window.rules; }
    set rules(list) { if (this.own) this.own = list; else window.rules = list; }
    /** Those of the open channel: its own, and the ones for all channels. A shared channel has only its own. */
    here() { return this.own ?? this.rules.filter(r => !r.channel || r.channel === window.activeChannel); }
    async send(action, fields = {}) {
        const response = await this.request('', 'POST', { action, ...fields }).catch(() => null);
        if (response?.ok) return true;
        const data = await response?.json().catch(() => null);
        showToast(data?.error || (typeof data?.detail === 'string' && data.detail) || 'Could not change the rule. Please try again.', 'error');
        return false;
    }
}
const localRules = new RuleBook();
let ruleBook = localRules;
window.tagRules = () => localRules.here().filter(r => ['active', 'approved'].includes(r.status));

/** The whole list of a shared channel, read again after every change. */
function syncRules(channel, list, me, mayApprove) {
    const book = RuleBook.of(channel);
    book.me = me;
    book.mayApprove = mayApprove;
    book.rules = list.filter(r => Number.isSafeInteger(r?.id)).map(r => ({ ...r, text: String(r.text || ''), author: String(r.author || r.created_by || '') }));
    if (book !== ruleBook) return;
    renderRulesPanel();
    updateRulesBadge();
}
function showRules(channel, shared) {
    const next = shared ? RuleBook.of(channel) : localRules;
    document.getElementById('rules-title').textContent = `Rules in #${shared ? window.Shared.label(channel) : channel}`;
    if (next !== ruleBook) document.querySelectorAll('#rules-list :is(.job-create-form, .rule-edit-area)').forEach(e => e.remove());
    ruleBook = next;
    renderRulesPanel();
    updateRulesBadge();
}

let _rulesArchivedExpanded = false;
let _draggedRuleId = null;
const seenRules = () => ruleBook.seen ??= new Set();

// ---------------------------------------------------------------------------
// Core
// ---------------------------------------------------------------------------

function handleRuleEvent(action, rule) {
    const rules = window.rules;
    if (action === 'propose') {
        rules.push(rule);
    } else if (['activate', 'deactivate', 'edit', 'approve'].includes(action)) {
        const idx = rules.findIndex(r => r.id === rule.id);
        if (idx >= 0) rules[idx] = rule;
    } else if (action === 'delete') {
        window.rules = rules.filter(r => r.id !== rule.id);
        localRules.seen?.delete(rule.id);
    }
    if (ruleBook !== localRules) return;
    renderRulesPanel();
    updateRulesBadge();
}

function toggleRulesPanel() {
    window._preserveScroll(() => {
        const panel = document.getElementById('rules-panel');
        panel.classList.toggle('hidden');
        document.getElementById('rules-toggle').classList.toggle('active', !panel.classList.contains('hidden'));
        if (!panel.classList.contains('hidden')) {
            // Mark all current drafts as seen
            for (const r of ruleBook.here()) {
                if (['proposed', 'draft', 'pending'].includes(r.status)) seenRules().add(r.id);
            }
            updateRulesBadge();
            renderRulesPanel();
        }
    });
}

function updateRuleControls(activeCount) {
    const btn = document.querySelector('.rules-remind-btn');
    const guide = document.getElementById('rules-guide');
    if (!btn || !guide) return;
    btn.disabled = !activeCount || !!btn.dataset.busy;
    btn.hidden = !ruleBook.mayApprove;
    if (ruleBook.channel) {
        guide.textContent = `All agents in this channel follow its active rules. Each person’s own rules come first. ${ruleBook.mayApprove ? 'Any member can approve' : `${window.Shared.host(ruleBook.channel)} approves`} new rules.`;
        return;
    }
    const waiting = ruleBook.here().filter(r => r.status === 'pending').length;
    const drafts = ruleBook.here().some(r => ['draft', 'proposed'].includes(r.status));
    btn.hidden ||= !activeCount;
    guide.textContent = [
        activeCount ? 'Agents follow these rules when they work in this channel. Remind agents sends the rules to them again.'
            : drafts ? 'Agents don’t follow a draft yet. Click Activate to use it.' : '',
        waiting ? `${waiting === 1 ? 'One suggested rule waits' : `${waiting} suggested rules wait`} for your answer in the chat.` : '',
    ].filter(Boolean).join(' ');
    guide.hidden = !guide.textContent;
}

async function remindAgents() {
    const btn = document.querySelector('.rules-remind-btn');
    if (!btn || btn.disabled) return;
    btn.dataset.busy = '1';
    btn.disabled = true;
    try {
        if (!await ruleBook.send('remind')) return;
        showToast('Agents get the active rules the next time they work.');
    } finally {
        delete btn.dataset.busy;
        updateRuleControls(ruleBook.here().filter(r => ['active', 'approved'].includes(r.status)).length);
    }
}

// ---------------------------------------------------------------------------
// Render
// ---------------------------------------------------------------------------

function renderRulesPanel() {
    const rules = ruleBook.here();
    const list = document.getElementById('rules-list');
    if (!list) return;

    // Preserve in-progress create form across re-renders
    const activeForm = list.querySelector('.job-create-form');
    let savedForm = null, savedFocusSelector = null, savedSelStart = 0, savedSelEnd = 0;
    if (activeForm) {
        const focused = document.activeElement;
        if (focused && activeForm.contains(focused)) {
            savedFocusSelector = focused.tagName.toLowerCase() + (focused.className ? '.' + focused.className.split(' ')[0] : '');
            savedSelStart = focused.selectionStart || 0;
            savedSelEnd = focused.selectionEnd || 0;
        }
        savedForm = activeForm.parentNode.removeChild(activeForm);
    }
    // The same for rules being edited, until they are saved or somebody deletes them
    const focused = document.activeElement;
    const edits = [...list.querySelectorAll('.rule-edit-area')].map(area => [area.closest('.rule-card').dataset.id, area]);
    const keepEdits = () => {
        for (const [id, area] of edits) {
            const card = list.querySelector(`.rule-card[data-id="${id}"]`);
            if (!card) continue;
            card.classList.add('editing');
            card.appendChild(area);
            if (area.contains(focused)) focused.focus();
        }
    };
    list.innerHTML = '';

    const normalize = (s) => s === 'proposed' ? 'draft' : (s === 'approved' ? 'active' : (s || 'draft'));
    // In a shared channel suggestions wait here. The workspace's own ones are cards in the timeline.
    const mayApprove = ruleBook.mayApprove;
    const panelRules = rules.filter(r => ruleBook.channel || r.status !== 'pending');
    const activeCount = panelRules.filter(r => normalize(r.status) === 'active').length;

    updateRuleControls(activeCount);
    window.SideLists?.draw();
    // Update header counter
    const counter = document.getElementById('rules-counter');
    if (counter) counter.textContent = `${activeCount} active`;

    if (panelRules.length === 0) {
        const ghost = document.createElement('div');
        ghost.className = 'sb-ghost-card';
        ghost.innerHTML = `
            <div class="sb-ghost-title">Write your first rule</div>
            <div class="sb-ghost-meta">A rule is something your agents must follow in every task. For example: “Run the tests before you say it is done.”</div>
        `;
        ghost.onclick = () => showCreateRule();
        list.appendChild(ghost);
        if (savedForm) {
            list.prepend(savedForm);
            if (savedFocusSelector) {
                const el = savedForm.querySelector(savedFocusSelector);
                if (el) { el.focus(); try { el.setSelectionRange(savedSelStart, savedSelEnd); } catch {} }
            }
        }
        return;
    }

    // Group order: drafts, active, archive (mirrors jobs: to-do, active, closed)
    const groups = [
        ...(ruleBook.channel ? [{ key: 'pending', label: 'WAITING FOR APPROVAL', items: [] }] : []),
        { key: 'draft', label: 'DRAFTS', items: [] },
        { key: 'active', label: 'ACTIVE', items: [] },
        { key: 'archived', label: 'ARCHIVE', items: [] },
    ].filter(g => mayApprove || g.key === 'pending' || g.key === 'active');
    for (const r of panelRules) {
        const status = normalize(r.status);
        const g = groups.find(g => g.key === status);
        if (g) g.items.push(r);
        else if (mayApprove) groups.at(-1).items.push(r);
    }

    for (const group of groups) {
        group.items.sort((a, b) => b.id - a.id);

        const isCollapsible = group.key === 'archived';
        const isCollapsed = isCollapsible && !_rulesArchivedExpanded;

        const header = document.createElement('div');
        header.className = 'rules-group-header ' + group.key + (isCollapsed ? ' collapsed' : '');
        const isEmpty = group.items.length === 0;
        header.textContent = isEmpty ? group.label : `${group.label} (${group.items.length})`;
        if (isEmpty) header.classList.add('empty-group');
        if (isCollapsible) {
            header.onclick = () => {
                _rulesArchivedExpanded = !_rulesArchivedExpanded;
                header.classList.toggle('collapsed');
                const container = header.nextElementSibling;
                if (container) container.classList.toggle('collapsed');
            };
        }

        // Drop target: drag a rule card onto this header to change its status
        header.addEventListener('dragover', (e) => {
            if (!_draggedRuleId) return;
            e.preventDefault();
            header.classList.add('drop-target');
        });
        header.addEventListener('dragleave', () => {
            header.classList.remove('drop-target');
        });
        header.addEventListener('drop', (e) => {
            e.preventDefault();
            header.classList.remove('drop-target');
            if (!_draggedRuleId) return;
            const id = _draggedRuleId;
            const d = rules.find(r => r.id === id);
            if (!d) return;
            const currentStatus = normalize(d.status);
            if (currentStatus === group.key) return;
            if (group.key === 'active') {
                ruleBook.send('activate', { id });
            } else if (group.key === 'draft') {
                ruleBook.send('draft', { id });
            } else {
                ruleBook.send('deactivate', { id });
            }
        });

        list.appendChild(header);

        const itemsContainer = document.createElement('div');
        itemsContainer.className = 'rules-group-items' + (isCollapsed ? ' collapsed' : '');
        const itemsInner = document.createElement('div');
        itemsInner.className = 'rules-group-items-inner';

        for (const d of group.items) {
            const card = document.createElement('div');
            card.className = 'rule-card';
            card.dataset.id = d.id;
            card.draggable = mayApprove && !(ruleBook.channel && (d.change || d.status === 'archived'));
            if (card.draggable) card.onclick = () => editRule(d.id);

            card.addEventListener('dragstart', (e) => {
                _draggedRuleId = d.id;
                card.classList.add('dragging');
                e.dataTransfer.effectAllowed = 'move';
            });
            card.addEventListener('dragend', () => {
                _draggedRuleId = null;
                card.classList.remove('dragging');
            });

            const displayStatus = normalize(d.status);

            card.innerHTML = `
                <div class="rule-card-header">
                    <span class="rule-grip" title="Drag to a section heading" aria-hidden="true">⠿</span>
                    <span class="rule-status-dot ${displayStatus}"></span>
                    <div class="rule-text">${ruleBook.channel && d.change ? window.escapeHtml(String(d.reason)) + ' → ' : ''}${window.escapeHtml(d.text || d.decision || '')}${!ruleBook.channel && !d.channel ? '<small class="rule-all">All channels</small>' : ''}${ruleBook.channel && d.author ? `<small class="rule-by">by ${window.escapeHtml(d.author)}</small>` : ''}</div>
                </div>
            `;
            const actions = document.createElement('div');
            actions.className = 'rule-controls';
            function action(label, handler) {
                const button = document.createElement('button');
                button.type = 'button';
                button.textContent = label;
                button.onclick = e => {
                    e.stopPropagation();
                    handler();
                };
                actions.appendChild(button);
            }
            function move(label, type) {
                action(label, () => ruleBook.send(type, { id: d.id }));
            }
            if (mayApprove && ruleBook.channel && displayStatus === 'archived') {
                if (!d.applied) move('Undo', 'restore');
            } else if (mayApprove && ruleBook.channel && d.change) {
                move('Approve', 'activate');
                move('Decline', 'delete');
            } else if (mayApprove) {
                if (displayStatus !== 'active') move({ archived: 'Reactivate', pending: 'Approve' }[displayStatus] || 'Activate', 'activate');
                if (displayStatus === 'pending') action('Decline', () => ruleBook.send('delete', { id: d.id }));
                else if (displayStatus !== 'draft') move('Move to drafts', 'draft');
                if (!['archived', 'pending'].includes(displayStatus)) move(ruleBook.channel ? 'Remove' : 'Archive', 'deactivate');
                if (!ruleBook.channel && displayStatus !== 'archived') {
                    const all = !d.channel, here = window.activeChannel;
                    action(all ? `Only in #${here}` : 'Use in all channels', () => ruleBook.send('move', { id: d.id, channel: all ? here : '' }));
                }
                action('Edit', () => editRule(d.id));
            } else if (displayStatus === 'pending' && d.creator_id === ruleBook.me) {
                action('Take back', () => ruleBook.send('delete', { id: d.id }));
            }
            card.appendChild(actions);
            itemsInner.appendChild(card);
        }

        // Trash zone for archived rules — same style as Jobs
        if (!ruleBook.channel && group.key === 'archived' && group.items.length > 0) {
            const trashZone = document.createElement('div');
            trashZone.className = 'archive-trash-zone visible';
            trashZone.innerHTML = `<svg width="16" height="16" viewBox="0 0 16 16" fill="none"><path d="M3 4h10M6 4V3h4v1M5 4v8.5h6V4" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg><span class="archive-trash-hint">Drag here to delete</span>`;

            trashZone.addEventListener('dragover', (e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; trashZone.classList.add('hover'); });
            trashZone.addEventListener('dragleave', () => { trashZone.classList.remove('hover'); });
            trashZone.addEventListener('drop', async (e) => {
                e.preventDefault();
                trashZone.classList.remove('hover');
                if (!_draggedRuleId) return;
                const id = _draggedRuleId;
                const d = rules.find(r => r.id === id);
                if (!d) return;
                trashZone.classList.add('chomping');
                ruleBook.send('delete', { id });
                setTimeout(() => trashZone.classList.remove('chomping'), 500);
            });

            itemsInner.appendChild(trashZone);
        }

        itemsContainer.appendChild(itemsInner);
        list.appendChild(itemsContainer);
    }

    keepEdits();

    // Re-insert preserved create form at top
    if (savedForm) {
        list.prepend(savedForm);
        if (savedFocusSelector) {
            const el = savedForm.querySelector(savedFocusSelector);
            if (el) { el.focus(); try { el.setSelectionRange(savedSelStart, savedSelEnd); } catch {} }
        }
    }
}

// ---------------------------------------------------------------------------
// Badge
// ---------------------------------------------------------------------------

function updateRulesBadge() {
    const rules = ruleBook.here();
    const badge = document.getElementById('rules-badge');
    if (!badge) return;
    // Only count unseen proposals — not all drafts
    const panel = document.getElementById('rules-panel');
    const panelOpen = panel && !panel.classList.contains('hidden');
    if (panelOpen) {
        // Panel is open — everything is seen
        for (const r of rules) {
            if (['proposed', 'draft', 'pending'].includes(r.status)) seenRules().add(r.id);
        }
    }
    const count = rules.filter(r => (r.status === 'proposed' || r.status === 'draft' || (ruleBook.mayApprove && r.status === 'pending' && ruleBook.channel)) && !seenRules().has(r.id)).length;
    badge.textContent = count;
    badge.classList.toggle('hidden', count === 0);
    window.SideLists?.draw();
}

// ---------------------------------------------------------------------------
// CRUD
// ---------------------------------------------------------------------------

function showCreateRule() {
    const list = document.getElementById('rules-list');
    if (!list) return;
    const existing = list.querySelector('.job-create-form');
    if (existing) { existing.remove(); return; }

    const form = document.createElement('div');
    form.className = 'job-create-form';
    form.innerHTML = `
        <input type="text" placeholder="Write a short rule agents should follow" class="rule-create-text" maxlength="160" autofocus>
        ${ruleBook.channel ? '' : `<label class="rule-where">Applies in <select class="rule-create-where"><option value="${window.escapeHtml(window.activeChannel)}">#${window.escapeHtml(window.activeChannel)}</option><option value="">All channels</option></select></label>`}
        <div class="job-create-actions">
            <button class="cancel-btn" onclick="this.closest('.job-create-form').remove()">Cancel</button>
            <button class="create-btn" onclick="submitCreateRule(this)">${ruleBook.mayApprove ? (ruleBook.channel ? 'Add rule' : 'Save draft') : 'Suggest rule'}</button>
        </div>
    `;
    list.prepend(form);
    const textInput = form.querySelector('.rule-create-text');
    textInput.focus();
    textInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            submitCreateRule(form.querySelector('.create-btn'));
        } else if (e.key === 'Escape') {
            form.remove();
        }
    });
}

function submitCreateRule(btn) {
    const form = btn.closest('.job-create-form');
    const textInput = form.querySelector('.rule-create-text');
    const text = (textInput.value || '').trim();
    if (!text) { textInput.focus(); return; }
    if (btn.disabled) return;  // Enter pressed again while it is being saved
    btn.disabled = true;
    const sent = ruleBook.send(ruleBook.channel && ruleBook.mayApprove ? 'add' : 'propose', { text, ...(ruleBook.channel ? {} : { channel: form.querySelector('.rule-create-where').value }) });
    sent.then(ok => { if (ok) form.remove(); else btn.disabled = false; });
}

function toggleRuleStatus(id) {
    const rules = ruleBook.rules;
    const d = rules.find(r => r.id === id);
    if (!d) return;

    if (d.status === 'active' || d.status === 'approved') {
        ruleBook.send('deactivate', { id });
    } else {
        ruleBook.send('activate', { id });
    }
}

function editRule(id) {
    const rules = ruleBook.rules;
    const d = rules.find(r => r.id === id);
    if (!d) return;

    const card = document.querySelector(`.rule-card[data-id="${id}"]`);
    if (!card || card.classList.contains('editing')) return;
    card.classList.add('editing');

    const editArea = document.createElement('div');
    editArea.className = 'rule-edit-area';
    editArea.onclick = (e) => e.stopPropagation();
    editArea.innerHTML = `
        <textarea class="rule-edit-field" maxlength="${RULE_MAX_CHARS}" rows="1" data-limit="${RULE_MAX_CHARS}">${window.escapeHtml(d.text || '')}</textarea>
        <div class="char-counter">${(d.text || '').length}/${RULE_MAX_CHARS}</div>
        <div class="rule-edit-actions">
            <button class="save-btn" onclick="event.stopPropagation();saveRuleEdit(${id})">Save</button>
            <button class="cancel-btn" onclick="event.stopPropagation();cancelRuleEdit(${id})">Cancel</button>
            <span style="flex:1"></span>
            <button class="delete-inline-btn" onclick="event.stopPropagation();deleteRule(${id})">${ruleBook.channel ? "Remove" : "Delete"}</button>
        </div>
    `;
    card.appendChild(editArea);

    // Wire auto-grow + counters on edit fields
    editArea.querySelectorAll('.rule-edit-field').forEach(ta => {
        const counter = ta.nextElementSibling;
        const limit = parseInt(ta.dataset.limit) || RULE_MAX_CHARS;
        autoGrowTextarea(ta);
        ta.addEventListener('input', () => {
            autoGrowTextarea(ta);
            if (counter && counter.classList.contains('char-counter')) {
                counter.textContent = `${ta.value.length}/${limit}`;
                counter.classList.toggle('over', ta.value.length >= limit);
            }
        });
    });

    // Focus the textarea, cursor at end
    const firstField = editArea.querySelector('textarea');
    firstField.focus();
    firstField.selectionStart = firstField.selectionEnd = firstField.value.length;
}

function saveRuleEdit(id) {
    const card = document.querySelector(`.rule-card[data-id="${id}"]`);
    if (!card) return;

    const field = card.querySelector('.rule-edit-field');
    const newText = field?.value.trim();

    if (!newText) return;

    ruleBook.send('edit', { id, text: newText }).then(ok => {
        if (ok && field.isConnected && field.value.trim() === newText) cancelRuleEdit(id);
    });
}

function cancelRuleEdit(id) {
    const card = document.querySelector(`.rule-card[data-id="${id}"]`);
    if (!card) return;
    card.classList.remove('editing');
    const editArea = card.querySelector('.rule-edit-area');
    if (editArea) editArea.remove();
}

function startDeleteRule(id) {
    const card = document.querySelector(`.rule-card[data-id="${id}"]`);
    if (!card) return;
    const actions = card.querySelector('.rule-actions');
    if (!actions || actions.dataset.confirming) return;
    actions.dataset.confirming = '1';
    actions.style.opacity = '1';
    actions.innerHTML = `
        <span style="font-size:11px;color:var(--error-color);white-space:nowrap;margin-right:4px">Delete?</span>
        <button class="confirm-yes" style="background:var(--danger-fill);color:var(--text-on-accent);border:none;border-radius:4px;padding:2px 8px;font-size:11px;font-weight:600;cursor:pointer;font-family:inherit" onclick="deleteRule(${id})">Yes</button>
        <button class="confirm-no" style="background:transparent;color:var(--text-dim);border:1px solid var(--border);border-radius:4px;padding:2px 8px;font-size:11px;font-weight:600;cursor:pointer;font-family:inherit" onclick="cancelDeleteRule(${id})">No</button>
    `;
}

async function deleteRule(id) {
    const book = ruleBook;
    const d = book.rules.find(r => r.id === id);
    if (!await book.send('delete', { id })) return;
    if (book === ruleBook) cancelRuleEdit(id);  // in a shared channel it moves to the archive
    if (book.channel) return;
    // Prefill a rejection message to the proposer
    const author = d?.author || d?.owner;
    if (d && author && author.toLowerCase() !== window.username.toLowerCase()) {
        const input = document.getElementById('input');
        if (input.value.trim()) return;  // a message is being written
        const reasonBit = d.reason ? ` (reason: ${d.reason})` : '';
        input.value = `@${author} Rule rejected: "${d.text || d.decision || ''}"${reasonBit} — `;
        input.focus();
        input.selectionStart = input.selectionEnd = input.value.length;
        input.dispatchEvent(new Event('input'));
    }
}

function cancelDeleteRule(id) {
    renderRulesPanel();
}

// ---------------------------------------------------------------------------
// Proposal resolve / dismiss
// ---------------------------------------------------------------------------

async function resolveRuleProposal(msgId, action) {
    try {
        const response = await fetch(`/api/messages/${msgId}/resolve_rule_proposal`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Session-Token': window.SESSION_TOKEN },
            body: JSON.stringify({ action }),
        });
        if (!response.ok) {
            const payload = await response.json().catch(() => ({}));
            throw new Error(payload.error || 'Please try again.');
        }
    } catch (e) {
        showToast(`Could not update rule: ${e.message}`, 'error');
    }
}

async function dismissRuleProposal(msgId) {
    // Demote to regular chat message — same as job proposal dismiss
    try {
        const response = await fetch(`/api/messages/${msgId}/demote_rule_proposal`, {
            method: 'POST',
            headers: { 'X-Session-Token': window.SESSION_TOKEN },
        });
        if (!response.ok) {
            const payload = await response.json().catch(() => ({}));
            throw new Error(payload.error || 'Please try again.');
        }
    } catch (e) {
        showToast(`Could not dismiss rule: ${e.message}`, 'error');
    }
}

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------

function _rulesPanelInit() {
    setupRuleForm();
}

// ---------------------------------------------------------------------------
// Window exports (for inline onclick in index.html and chat.js callers)
// ---------------------------------------------------------------------------

window.handleRuleEvent = handleRuleEvent;
window.renderRulesPanel = renderRulesPanel;
window.updateRulesBadge = updateRulesBadge;
window.toggleRulesPanel = toggleRulesPanel;
window.remindAgents = remindAgents;
window.showCreateRule = showCreateRule;
window.submitCreateRule = submitCreateRule;
window.toggleRuleStatus = toggleRuleStatus;
window.editRule = editRule;
window.saveRuleEdit = saveRuleEdit;
window.cancelRuleEdit = cancelRuleEdit;
window.startDeleteRule = startDeleteRule;
window.deleteRule = deleteRule;
window.cancelDeleteRule = cancelDeleteRule;
window.resolveRuleProposal = resolveRuleProposal;
window.dismissRuleProposal = dismissRuleProposal;
window.showRules = showRules;
window.syncRules = syncRules;
window.RulesPanel = { init: _rulesPanelInit };

Hub.on('rule_error', event => showToast(event.error, 'error'));
