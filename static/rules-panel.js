// Rules across channels, with a separate view of what applies in the open chat.

'use strict';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const RULE_MAX_CHARS = 1000;
const NEW_RULE = ['add', 'propose', 'suggest_edit', 'suggest_remove'];  // the others can come twice without harm
const ruleTooLong = (most, length) => `A rule can have at most ${most} characters. This one has ${length}.`;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function autoGrowTextarea(el) {
    el.style.height = 'auto';
    el.style.height = el.scrollHeight + 'px';
}

/** Live rules for the current chat. The combined page reads all channels through /book. */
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
    here() { return this.own ?? this.rules.filter(r => appliesEverywhere(r) || privatePlaces(r).includes(window.activeChannel)); }
    async send(action, fields = {}) {
        const response = await Busy.wait('Updating rules…', (NEW_RULE.includes(action)
            ? Once.run(this.base, { action, ...fields }, sent => this.request('', 'POST', sent))
            : this.request('', 'POST', { action, ...fields })).catch(() => null));
        if (response?.ok) return true;
        const data = await response?.json().catch(() => null);
        showToast(data?.error || (typeof data?.detail === 'string' && data.detail) || 'Could not change the rule. Please try again.', 'error');
        return false;
    }
}
const localRules = new RuleBook();
let ruleBook = localRules;
window.tagRules = () => localRules.here().filter(r => ['active', 'approved'].includes(r.status));
window.channelRules = () => !ruleBook.own ? window.tagRules() : ruleBook.channel === window.activeChannel ? ruleBook.own.filter(r => ['active', 'approved'].includes(r.status)) : [];

// Local IDs and team IDs can overlap. Keep the owning channel with every team action.
const ruleName = c => '#' + (window.Shared?.label(c) || c);
const ruleChannels = () => [...new Set([...window.channelList, ...(window.Shared?.keys() || [])])];
const ruleKey = r => r.team ? encodeURIComponent(r.team) + ':' + r.id : String(r.id);
const appliesEverywhere = r => r.all ?? (r.channels === null || (r.channels === undefined && !r.channel));
const privatePlaces = r => r.channels ?? (r.channel ? [r.channel] : []);
const rulePlaces = r => r.team ? [r.team] : [...privatePlaces(r), ...(r.teams || []).map(t => t.channel)];
const matchesPlace = (r, c) => !c || (!r.team && appliesEverywhere(r)) || rulePlaces(r).includes(c);
const pageOpen = () => !document.getElementById('rules-panel').classList.contains('hidden');
let ruleRows = [], readingBook = false, readAgain = false;
const editingScopes = new Map(), ruleEdits = new Map();
let drawnBook = '', rulePlace = null;  // rulePlace: the channel field of the filter

/** Read the book and draw it. The promise ends when what was asked for is on the page (also when a newer read took over). */
let bookWaits = [];
function refreshBook() {
    if (!pageOpen()) return Promise.resolve();
    const drawn = new Promise(resolve => bookWaits.push(resolve));
    if (readingBook) { readAgain = true; return drawn; }
    readBook();
    return drawn;
}
async function readBook() {
    readingBook = true;
    const warning = document.getElementById('rule-warning'), list = document.getElementById('rules-list');
    // Nothing drawn yet: say that it is coming, as VS Code's lists do, instead of an empty page.
    if (!drawnBook && list && !list.querySelector('.rules-loading')) {
        const note = document.createElement('p');
        note.className = 'rules-loading jobs-empty';
        note.setAttribute('role', 'status');
        note.append(Object.assign(document.createElement('span'), { className: 'loading-spinner', ariaHidden: 'true' }), ' Loading rules…');
        list.replaceChildren(note);
    }
    try {
        const response = await localRules.request('/book');
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (readAgain || !pageOpen()) return;
        ruleRows = [...data.rules, ...data.team_rules.map(r => ({ ...r, team: r.channel }))];
        // Drop forms when the rule is gone or access has been revoked, but keep them across filters.
        const keys = new Map(ruleRows.filter(r => !r.team || r.may_approve).map(r => [ruleKey(r), r]));
        for (const [id, area] of ruleEdits) {
            const row = keys.get(id);
            if (row?.team && row.status !== 'archived' && area.dataset.removed) {
                delete area.dataset.removed;
                area.querySelector('.save-btn').hidden = false;
                area.querySelector('.delete-inline-btn').hidden = false;
            }
            if (row?.team && row.status === 'archived' && !area.dataset.removed) {
                area.dataset.removed = 'true';
                area.querySelector('.save-btn').hidden = true;
                area.querySelector('.delete-inline-btn').hidden = true;
                _rulesArchivedExpanded = true;
                showToast('This rule was removed. Copy your draft from the archive before closing.', 'error');
            }
            if (!keys.has(id)) ruleEdits.delete(id);
        }
        for (const id of editingScopes.keys()) if (!keys.has(String(id))) editingScopes.delete(id);
        warning.textContent = data.offline?.length ? 'Could not load team rules for ' + data.offline.map(ruleName).join(', ') + '.' : '';
        warning.hidden = !warning.textContent;
        // An unchanged book often arrives twice, by action response and by broadcast.
        // Do not replace a focused control or rebuild hundreds of rows for the same data.
        const signature = JSON.stringify([window.activeChannel, ruleRows, ruleChannels().map(c => [c, ruleName(c)])]);
        if (signature !== drawnBook || document.getElementById('rule-filter').value || document.getElementById('rule-search').value) {
            drawRuleRows();
        } else {
            updateRuleControls(ruleBook.here().filter(r => ['active', 'approved'].includes(r.status)).length);
        }
        drawnBook = signature;
        updateRulesBadge();
    } catch (error) {
        warning.hidden = false;
        warning.textContent = 'Could not refresh rules. Reopen Rules to try again.';
        console.warn('Loading rules', error);
    } finally {
        readingBook = false;
        document.querySelector('#rules-list .rules-loading')?.remove();
        if (readAgain && pageOpen()) { readAgain = false; readBook(); }
        else { readAgain = false; for (const done of bookWaits.splice(0)) done(); }
    }
}

async function writeRule(path, fields) {
    const res = await Busy.wait('Updating rules…', (path ? localRules.request('/book' + path, 'POST', fields)
        : Once.run('rule book', fields, sent => localRules.request('/book', 'POST', sent))).catch(() => null));
    const data = await res?.json().catch(() => null);
    if (!res?.ok || !data) {
        showToast(data?.error || (typeof data?.detail === 'string' && data.detail) || 'Could not change the rule. Please try again.', 'error');
        return false;
    }
    for (const p of data.problems || []) showToast(ruleName(p.channel) + ' · ' + p.error, 'error');
    refreshBook();
    if (fields.forever && !data.deleted) {
        showToast('The rule is archived. Retry Delete when every team is reachable.', 'error');
        return false;
    }
    return true;
}

function affectedTeams(r) {
    const names = r.teams?.filter(t => t.rule && !['archived', 'missing'].includes(t.status)).map(t => ruleName(t.channel));
    return names?.length ? 'This also removes the rule from ' + names.join(', ') + ' for everyone there.' : '';
}

async function archiveRule(r) {
    if (await writeRule('/' + r.id + '/remove', {forever: false})) cancelRuleEdit(r.id);
}

function moveRule(r, action) {
    if (r.team) return changeRule(r.team, action, r.id);
    if (action === 'deactivate') {
        const impact = affectedTeams(r);
        if (!impact) return archiveRule(r);
        return askOnce('Archive this rule?', [r.text, impact], 'Archive', () => archiveRule(r));
    }
    if (action === 'activate' && r.status === 'archived' && r.teams.length) {
        return changeRule(null, action, r.id).then(ok => ok && writeRule('/' + r.id + '/channels', {
            all: r.all, channels: rulePlaces(r),
        }));
    }
    return changeRule(null, action, r.id);
}

async function changeRule(team, action, id, fields = {}) {
    const owner = team ? RuleBook.of(team) : localRules;
    const ok = await owner.send(action, { id, ...fields });
    if (ok) await refreshBook();  // the button stays busy until the rule has moved: a second click can't approve again
    return ok;
}

const ruleButton = ChannelPicker.button, ruleTag = ChannelPicker.tag;
/** The channel field of a rule: the own channels and the teams. `before`: see channel-picker.js. */
const rulePicker = (all, channels, save, close, linkedTeams = [], before = []) => ChannelPicker.make({
    all, channels, save, close, before,
    label: 'All my channels', names: ruleChannels, show: ruleName,
    team: c => linkedTeams.includes(c) || !!window.Shared?.host(c),
    everywhere: 'Your agents follow active rules in every channel.',
    teamNote: 'Selected teams receive a suggestion for approval.',
});

function ruleTags(card, r) {
    const tags = document.createElement('div');
    tags.className = 'rule-tags';
    card.append(tags);
    const selected = rulePlaces(r);
    const all = !r.team && appliesEverywhere(r);
    const save = (places) => writeRule('/' + r.id + '/channels', places);
    const ruleKey = 'rule:' + (ruleBook === localRules ? '' : window.activeChannel) + ':' + r.id;
    if (all) tags.append('All my channels');
    if (!all && !selected.length) tags.append('No channels');
    for (const c of selected) {
        const team = r.teams?.find(t => t.channel === c);
        const label = ruleName(c) + (team ? ' · ' + ({changing: 'Change pending', missing: 'Not sent'}[team.status] || team.status) : '');
        let tag;
        if (r.team || ['pending', 'archived'].includes(r.status)) {
            tag = ruleTag(tags, label);
        } else {
            tag = ruleTag(tags, label, () => save({all, channels: selected.filter(n => n !== c)}), 'Remove from ' + ruleName(c), ruleKey + '|' + c);
        }
        if (c === window.activeChannel) tag.classList.add('current');
        if (team?.status === 'changing') tags.append('In use: ' + team.text + ' → ' + (team.waiting_text || r.text));
        if (team?.waits && team.may_approve) {
            for (const [label, action] of [['Approve', 'activate'], ['Decline', 'delete']]) {
                ruleButton(tags, label, () => changeRule(c, action, team.waits), label + ' in ' + ruleName(c), ruleKey + '|' + action + ':' + c);
            }
        }
    }
    if (r.team || ['pending', 'archived'].includes(r.status)) return;
    const open = (before = []) => {
        const close = () => {
            const back = box.contains(document.activeElement);
            box.remove();
            editingScopes.delete(r.id);
            if (back) edit.focus();
        };
        const box = rulePicker(all, selected, save, close, r.teams.map(t => t.channel), before);
        box.before = before;
        box.dismiss = close;
        box.scope = JSON.stringify([all, selected]);
        editingScopes.set(r.id, box);
        tags.after(box);
        ruleButton(box, 'Done', close);
        return box;
    };
    const edit = ruleButton(tags, 'Edit channels', () => editingScopes.has(r.id) ? editingScopes.get(r.id).dismiss() : open().focusPicker(), 'Edit channels');
    const picker = editingScopes.get(r.id);
    if (picker?.scope === JSON.stringify([all, selected])) tags.after(picker);
    else if (picker) {  // drawn again with what was just saved
        open(picker.before).again = picker.used;
    }
}

/** The whole list of a shared channel, read again after every change. */
function syncRules(channel, list, me, mayApprove) {
    const book = RuleBook.of(channel);
    book.loaded = true;
    book.me = me;
    book.mayApprove = mayApprove;
    book.rules = list.filter(r => Number.isSafeInteger(r?.id)).map(r => ({ ...r, text: String(r.text || ''), author: String(r.author || r.created_by || '') }));
    renderRulesPanel();
    updateRulesBadge();
}
function showRules(channel, shared) {
    const next = shared ? RuleBook.of(channel) : localRules;
    ruleBook = next;
    renderRulesPanel();
    updateRulesBadge();
}

let _rulesArchivedExpanded = false;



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

    renderRulesPanel();
    updateRulesBadge();
}

function toggleRulesPanel() {
    window._preserveScroll(() => {
        const panel = document.getElementById('rules-panel');
        showPage(panel);
        document.getElementById('rules-toggle').classList.toggle('active', !panel.classList.contains('hidden'));
        if (!panel.classList.contains('hidden')) {
            allRules();
            renderRulesPanel();
        }
    });
}

/** Without the filter and the search of the last visit. */
function allRules() {
    const filter = document.getElementById('rule-filter'), search = document.getElementById('rule-search');
    if (filter.value || search.value) drawnBook = '';
    filter.value = search.value = '';
    document.getElementById('rule-find').__findList?.reset();
    for (const box of [...editingScopes.values()]) box.dismiss();  // what it changed is saved already
}

function updateRuleControls(activeCount) {
    const btn = document.querySelector('.rules-remind-btn');
    const guide = document.getElementById('rules-guide');
    if (!btn || !guide) return;
    guide.hidden = false;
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
        activeCount ? 'Remind agents sends the active rules for #' + window.activeChannel + ' again.'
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
    refreshBook();
}

/** The shared search bar over the list (find-lists.js). Rules of team channels are kept by their hosts, not here:
 *  while the list has any, or a team channel is chosen in the filter, its own search box stays. */
function findRules(channel) {
    const search = document.getElementById('rule-search');
    window.FindLists?.attach(document.getElementById('rule-find'), {
        collection: 'rules', key: 'rules-page', label: 'Search rules', placeholder: 'Search rules',
        listLabel: 'Rules found', noun: ['rule', 'rules'], hide: [search],
        small: () => ruleRows.some(r => r.team) || !!search.value || !!channel && !!(window.Shared?.is(channel) || window.Shared?.host(channel)),
        context: () => channel ? {channel} : {},
        render(hit, row, {paint}) {
            const text = document.createElement('span');
            text.className = 'fb-excerpt';
            paint(text, hit.excerpt ?? hit.text ?? '', hit.highlights);
            const where = (hit.channels || []).map(c => c === '*' ? 'All channels' : ruleName(c)).join(', ');
            const meta = document.createElement('small');
            meta.className = 'fb-meta';
            meta.textContent = [hit.status === 'approved' ? 'active' : hit.status, where, hit.author].filter(Boolean).join(' · ');
            row.append(text, meta);
        },
        onOpen: hit => showRuleCard(String(hit.id)),
    });
}

/** A rule found by the search: its card in the list, opened if it is in the folded archive. */
function showRuleCard(key) {
    const card = document.querySelector(`#rules-list .rule-card[data-key="${CSS.escape(key)}"]`);
    if (!card) return;
    const items = card.closest('.rules-group-items');
    if (items?.classList.contains('collapsed')) items.previousElementSibling?.click();
    card.scrollIntoView({block: 'center'});
    card.classList.add('fl-flash');
    setTimeout(() => card.classList.remove('fl-flash'), 1500);
    const button = card.querySelector('.rule-controls button');
    (button || card).focus({preventScroll: true});
}

function drawRuleRows() {
    const filter = document.getElementById('rule-filter');
    if (filter.value && !ruleChannels().includes(filter.value)) filter.value = '';  // that channel is gone
    const only = filter.value ? [filter.value] : [], shown = JSON.stringify(only.map(c => [c, ruleName(c)]));
    if (shown !== filter.dataset.shown) { filter.dataset.shown = shown; rulePlace.set(only); }
    findRules(filter.value);
    const search = document.getElementById('rule-search').value.trim().toLowerCase();
    const panelRules = ruleRows.filter(r => matchesPlace(r, filter.value) && r.text.toLowerCase().includes(search));
    const list = document.getElementById('rules-list');
    if (!list) return;

    // Preserve in-progress create form across re-renders
    const activeForm = list.querySelector('.job-create-form');
    const focused = document.activeElement;
    const restoreForm = () => {
        if (activeForm) list.prepend(activeForm);
        if (focused !== document.activeElement && list.contains(focused)) focused.focus({preventScroll: true});
    };
    const keepEdits = () => {
        for (const [id, area] of ruleEdits) {
            const card = list.querySelector(`.rule-card[data-key="${id}"]`);
            if (!card) continue;
            card.classList.add('editing');
            card.appendChild(area);
        }
    };
    const place = keepPlace(list, 'data-key', '.rule-controls button');
    list.innerHTML = '';

    const normalize = (s) => s === 'proposed' ? 'draft' : (s === 'approved' ? 'active' : (s || 'draft'));
    // A rule only offered to teams has no private activation step.
    const statusOf = r => {
        if (r.team || !r.teams?.length || r.all || r.channels.length || r.status === 'archived') return normalize(r.status);
        if (r.teams.some(t => ['active', 'changing'].includes(t.status))) return 'active';
        if (r.teams.some(t => t.waits)) return 'pending';
        return normalize(r.status);
    };
    const activeCount = panelRules.filter(r => statusOf(r) === 'active').length;
    updateRuleControls(ruleBook.here().filter(r => normalize(r.status) === 'active').length);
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
        if (search || filter.value) ghost.textContent = 'No rules match this filter.';
        else pressable(ghost).onclick = () => showCreateRule();
        list.appendChild(ghost);
        restoreForm();
        return;
    }

    // Group order: drafts, active, archive (mirrors jobs: to-do, active, closed)
    const groups = [
        { key: 'pending', label: 'WAITING FOR APPROVAL', items: [] },
        { key: 'draft', label: 'DRAFTS', items: [] },
        { key: 'active', label: 'ACTIVE', items: [] },
        { key: 'archived', label: 'ARCHIVE', items: [] },
    ];
    for (const r of panelRules) {
        const status = statusOf(r);
        const g = groups.find(g => g.key === status);
        if (g) g.items.push(r);
        else groups.at(-1).items.push(r);
    }

    for (const group of groups) {
        if (!group.items.length) continue;
        group.items.sort((a, b) => b.id - a.id);

        const isCollapsible = group.key === 'archived';
        const isCollapsed = isCollapsible && !_rulesArchivedExpanded;

        const header = document.createElement('div');
        header.className = 'rules-group-header ' + group.key + (isCollapsed ? ' collapsed' : '');
        header.textContent = `${group.label} (${group.items.length})`;
        if (isCollapsible) {
            pressable(header).ariaExpanded = !isCollapsed;
            header.onclick = () => {
                _rulesArchivedExpanded = !_rulesArchivedExpanded;
                header.ariaExpanded = _rulesArchivedExpanded;
                header.classList.toggle('collapsed');
                const container = header.nextElementSibling;
                if (container) container.classList.toggle('collapsed');
            };
        }

        list.appendChild(header);

        const itemsContainer = document.createElement('div');
        itemsContainer.className = 'rules-group-items' + (isCollapsed ? ' collapsed' : '');
        const itemsInner = document.createElement('div');
        itemsInner.className = 'rules-group-items-inner';

        for (const d of group.items) {
            const card = document.createElement('div');
            card.className = 'rule-card';
            card.dataset.id = d.id;
            card.dataset.key = ruleKey(d);
            const mayApprove = !d.team || d.may_approve;
            const teamOnly = !d.team && !d.all && !d.channels.length && d.teams.length > 0;
            const displayStatus = statusOf(d);

            card.innerHTML = `
                <div class="rule-card-header">
                    <span class="rule-status-dot ${displayStatus}"></span>
                    <div class="rule-text">${d.team && d.change ? window.escapeHtml(String(d.reason)) + ' → ' : ''}${window.escapeHtml(d.text || d.decision || '')}${d.team && d.author ? `<small class="rule-by">by ${window.escapeHtml(d.author)}</small>` : ''}</div>
                </div>
            `;
            ruleTags(card, d);
            const actions = document.createElement('div');
            actions.className = 'rule-controls';
            const action = (label, run) => ruleButton(actions, label, run);
            const move = (label, type) => action(label, () => moveRule(d, type));
            if (teamOnly && d.status !== 'archived') {
                move('Archive', 'deactivate');
                action('Edit', () => editRule(ruleKey(d)));
            } else if (!d.team && displayStatus === 'pending') {
                action('View in chat', () => {
                    closePages();
                    const channel = privatePlaces(d)[0];
                    if (channel && channel !== activeChannel) switchChannel(channel);
                    const msg = messageParts('.message[data-rule="' + d.id + '"]').at(-1)?.dataset
                        || [...undrawnMessages.values()].flat().findLast(m => m.type === 'rule_proposal' && m.metadata?.rule_id === d.id);
                    if (msg) scrollToMessage(msg.id);
                });
            } else if (mayApprove && d.team && displayStatus === 'archived') {
                if (!d.applied) move('Undo', 'restore');
            } else if (mayApprove && displayStatus === 'pending') {
                move('Approve', 'activate');
                move('Decline', 'delete');
            } else if (mayApprove) {
                if (displayStatus !== 'active') move(displayStatus === 'archived' ? 'Reactivate' : 'Activate', 'activate');
                if (displayStatus !== 'draft' && !teamOnly) move(d.teams?.length ? 'Move my rule to drafts' : 'Move to drafts', 'draft');
                if (displayStatus !== 'archived') move(d.team ? 'Remove' : 'Archive', 'deactivate');
                action('Edit', () => editRule(ruleKey(d)));
                if (!d.team && displayStatus === 'archived') action('Delete…', () => askDeleteRule(d.id));
            } else if (displayStatus === 'pending' && d.me && d.creator_id === d.me) {
                move('Take back', 'delete');
            }
            card.appendChild(actions);
            itemsInner.appendChild(card);
        }

        itemsContainer.appendChild(itemsInner);
        list.appendChild(itemsContainer);
    }

    keepEdits();

    restoreForm();
    // What was used is drawn anew after saving: the keyboard goes on there, unless it went somewhere else meanwhile.
    for (const box of editingScopes.values()) if (box.again) {
        box.again = false;
        if (box.isConnected && document.activeElement === document.body) box.quiet();
    }
    place();
    goToNewRule();
}

// ---------------------------------------------------------------------------
// Badge
// ---------------------------------------------------------------------------

/** Which suggestions were seen already: remembered, else all of them counted as new after every start. */
const SEEN_DRAFTS = 'wingsdesk-rules-seen';
function seenDrafts() {
    try { return new Set(JSON.parse(localStorage.getItem(SEEN_DRAFTS)) || []); } catch (_) { return new Set(); }
}
function keepSeenDrafts(seen) {
    const now = JSON.stringify([...seen]);
    if (now !== keepSeenDrafts.was) try { localStorage.setItem(SEEN_DRAFTS, keepSeenDrafts.was = now); } catch (_) { /* only for now */ }
}
function updateRulesBadge() {
    const badge = document.getElementById('rules-badge');
    if (!badge) return;
    const drafts = localRules.rules.filter(r => ['draft', 'proposed'].includes(r.status));
    const seen = localRules.seen ??= seenDrafts();
    const draftIds = new Set(drafts.map(r => r.id));
    const come = localRules.rules.length > 0;  // before the server has sent them, nothing is known
    if (come) for (const id of seen) if (!draftIds.has(id)) seen.delete(id);
    if (pageOpen()) for (const id of draftIds) seen.add(id);
    if (come) keepSeenDrafts(seen);
    const waiting = new Set();
    // Prefer a channel's live copy to a snapshot from the last time the page was open.
    const live = c => RuleBook.all?.get(c)?.loaded;
    const valid = new Set(ruleChannels());
    for (const r of localRules.rules) if (r.status === 'pending') waiting.add(String(r.id));
    for (const r of ruleRows) {
        if (r.team && valid.has(r.team) && !live(r.team) && r.may_approve && r.status === 'pending') waiting.add(ruleKey(r));
        for (const t of r.teams || []) if (valid.has(t.channel) && !live(t.channel) && t.waits && t.may_approve) waiting.add(ruleKey({team: t.channel, id: t.waits}));
    }
    for (const [team, book] of RuleBook.all || []) {
        if (valid.has(team) && book.mayApprove) for (const r of book.rules) if (r.status === 'pending') waiting.add(ruleKey({team, id: r.id}));
    }
    const count = waiting.size + drafts.filter(r => !seen.has(r.id)).length;
    badge.textContent = count;
    badge.classList.toggle('hidden', count === 0);
    window.SideLists?.draw();
}

// ---------------------------------------------------------------------------
// CRUD
// ---------------------------------------------------------------------------

/** After saving the keyboard goes on at the new rule, where the next step is. */
let newRule = null;
function goToNewRule() {
    const row = newRule && ruleRows.filter(r => r.text === newRule).sort((a, b) => b.id - a.id)[0];
    const button = row && document.querySelector(`.rule-card[data-key="${ruleKey(row)}"] .rule-controls button`);
    if (!button) return;
    newRule = null;
    if (document.activeElement === document.body) button.focus({ preventScroll: true });
}

let unsentRule = '';  // typed, then the form was closed with + New rule (Cancel and Escape throw it away)
function showCreateRule() {
    const list = document.getElementById('rules-list');
    if (!list) return;
    const existing = list.querySelector('.job-create-form');
    if (existing) { existing.leave(); return; }

    const form = document.createElement('div');
    form.className = 'job-create-form';
    form.innerHTML = `
        <input type="text" placeholder="Write a short rule agents should follow" class="rule-create-text" autofocus>
        <div class="job-create-actions">
            <button class="cancel-btn" onclick="this.closest('.job-create-form').remove()">Cancel</button>
            <button class="create-btn" onclick="submitCreateRule(this)">Save draft</button>
        </div>
    `;
    const picker = rulePicker(false, [window.activeChannel]);
    const actions = form.querySelector('.job-create-actions');
    actions.before(picker);
    const update = () => {
        const places = picker.selection();
        const team = places.channels.some(c => window.Shared?.host(c));
        actions.querySelector('.create-btn').textContent = !team ? 'Save draft' : places.all || places.channels.some(c => !window.Shared?.host(c)) ? 'Save and suggest' : 'Suggest rule';
    };
    picker.addEventListener('change', update);
    update();
    list.prepend(form);
    const textInput = form.querySelector('.rule-create-text');
    textInput.value = unsentRule;
    unsentRule = '';
    FieldRoom.watch(textInput, RULE_MAX_CHARS, ruleTooLong);
    form.leave = () => { unsentRule = textInput.value; form.remove(); };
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
    if (!text) { showToast('Write the rule first.', 'error'); textInput.focus(); return; }
    if (FieldRoom.refuse(textInput)) return;
    if (btn.disabled) return;  // Enter pressed again while it is being saved
    btn.disabled = true;
    const picker = form.querySelector('.channel-picker'), places = picker.selection();
    const wrong = picker.problem() || (!places.all && !places.channels.length ? 'Select at least one channel.' : '');
    if (wrong) {
        btn.disabled = false;
        showToast(wrong, 'error');
        return;
    }
    const sent = writeRule('', { text, ...places });
    sent.then(ok => {
        if (!ok) { btn.disabled = false; return; }
        form.remove();
        newRule = text;
        goToNewRule();
    });
}

function editRule(id) {
    const d = ruleRows.find(r => ruleKey(r) === String(id));
    if (!d || (d.team && !d.may_approve)) return;
    const card = document.querySelector(`.rule-card[data-key="${id}"]`);
    if (!card || card.classList.contains('editing')) return;
    card.classList.add('editing');

    const editArea = document.createElement('div');
    editArea.className = 'rule-edit-area';
    if (d.team) editArea.dataset.originalText = d.text;
    editArea.onclick = (e) => e.stopPropagation();
    editArea.innerHTML = `
        <textarea class="rule-edit-field" rows="1" data-limit="${RULE_MAX_CHARS}">${window.escapeHtml(d.text || '')}</textarea>
        <div class="char-counter">${(d.text || '').length}/${RULE_MAX_CHARS}</div>
        <div class="rule-edit-actions">
            <button class="save-btn">Save</button>
            <button class="cancel-btn">Cancel</button>
            <span style="flex:1"></span>
            <button class="delete-inline-btn">${d.team ? "Remove" : "Delete…"}</button>
        </div>
    `;
    editArea.querySelector('.save-btn').onclick = () => saveRuleEdit(id);
    editArea.querySelector('.cancel-btn').onclick = () => cancelRuleEdit(id);
    editArea.querySelector('.delete-inline-btn').onclick = () => d.team
        ? changeRule(d.team, 'delete', d.id).then(ok => { if (ok) cancelRuleEdit(id); })
        : askDeleteRule(d.id);
    ruleEdits.set(String(id), editArea);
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
        FieldRoom.watch(ta, limit, ruleTooLong);
    });

    // Focus the textarea, cursor at end
    const firstField = editArea.querySelector('textarea');
    firstField.focus();
    firstField.selectionStart = firstField.selectionEnd = firstField.value.length;
}

function saveRuleEdit(id) {
    const card = document.querySelector(`.rule-card[data-key="${id}"]`);
    if (!card) return;

    const field = card.querySelector('.rule-edit-field');
    const newText = field?.value.trim();

    if (!newText || FieldRoom.refuse(field)) return;

    const d = ruleRows.find(r => ruleKey(r) === String(id));
    const save = card.querySelector('.save-btn');
    if (!d || save.disabled) return;
    save.disabled = true;
    const fields = d.team ? {text: newText, expected_text: field.closest('.rule-edit-area').dataset.originalText}
        : {text: newText, reason: d.reason || ''};
    const sent = d.team ? changeRule(d.team, 'edit', d.id, fields) : writeRule('/' + d.id + '/text', fields);
    sent.then(ok => {
        save.disabled = false;
        // Opened again meanwhile: a late answer must not close what is being written now.
        if (ok && field.value.trim() === newText && ruleEdits.get(String(id))?.contains(field)) cancelRuleEdit(id);
    });
}

function cancelRuleEdit(id) {
    ruleEdits.delete(String(id));
    const card = document.querySelector(`.rule-card[data-key="${id}"]`);
    if (!card) return;
    card.classList.remove('editing');
    const editArea = card.querySelector('.rule-edit-area');
    if (editArea) editArea.remove();
}

/** Archiving can be taken back, so it comes first. A rule in the archive, or one that waits for an answer, can only be deleted. */
function askDeleteRule(id) {
    const d = ruleRows.find(r => !r.team && r.id === id);
    if (!d) return;
    const archive = !['archived', 'pending'].includes(d.status);
    askOnce('Delete this rule?', [`“${d.text || d.decision || ''}”`,
        affectedTeams(d),
        archive ? 'In the archive, agents no longer follow it and you can use it again. A deleted rule can’t be brought back.' : 'A deleted rule can’t be brought back.'],
        'Delete', () => deleteRule(id), archive && ['Archive instead', () => archiveRule(d)]);
}

async function deleteRule(id) {
    const d = localRules.rules.find(r => r.id === id);
    const channel = window.activeChannel;
    const inChat = !ruleBook.channel && localRules.here().some(r => r.id === id);
    if (!await writeRule('/' + id + '/remove', {forever: true})) return;
    cancelRuleEdit(id);
    // Prefill a rejection message to the proposer
    const author = d?.author || d?.owner;
    if (d && inChat && channel === window.activeChannel && author && author.toLowerCase() !== window.username.toLowerCase()) {
        const input = document.getElementById('input');
        if (input.value.trim()) return;  // a message is being written
        const reasonBit = d.reason ? ` (reason: ${d.reason})` : '';
        input.value = `@${author} Rule rejected: "${d.text || d.decision || ''}"${reasonBit} — `;
        input.focus();
        input.selectionStart = input.selectionEnd = input.value.length;
        input.dispatchEvent(new Event('input'));
    }
}

// ---------------------------------------------------------------------------
// Proposal resolve / dismiss
// ---------------------------------------------------------------------------

/** The card's buttons act once: while one answer is awaited, every button of that card is busy. */
async function ruleProposalRequest(msgId, button, path, body, failed) {
    const row = button?.closest('.message');
    if (row?.dataset.busy) return;
    if (row) row.dataset.busy = '1';
    try {
        await Busy.run(button, 'Updating rules…', async () => {
            const response = await fetch(`/api/messages/${msgId}/${path}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-Session-Token': window.SESSION_TOKEN },
                body: JSON.stringify(body),
            });
            if (!response.ok) {
                const payload = await response.json().catch(() => ({}));
                throw new Error(payload.error || 'Please try again.');
            }
        });
    } catch (e) {
        showToast(`${failed}: ${e.message}`, 'error');
    } finally {
        if (row) delete row.dataset.busy;
    }
}

function resolveRuleProposal(msgId, action, button) {
    return ruleProposalRequest(msgId, button, 'resolve_rule_proposal', { action }, 'Could not update rule');
}

function dismissRuleProposal(msgId, button) {
    // Demote to regular chat message — same as job proposal dismiss
    return ruleProposalRequest(msgId, button, 'demote_rule_proposal', {}, 'Could not dismiss rule');
}

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------

function _rulesPanelInit() {
    document.getElementById('rule-search').oninput = drawRuleRows;
    const filter = document.getElementById('rule-filter');
    filter.onchange = drawRuleRows;
    rulePlace = ChannelPicker.make({ all: false, channels: [], label: '', one: true, names: ruleChannels, show: ruleName,
        find: 'Filter rules by channel', hint: 'All channels' });
    rulePlace.addEventListener('change', () => {
        filter.value = rulePlace.selection().channels[0] || '';
        filter.dataset.shown = JSON.stringify(filter.value ? [[filter.value, ruleName(filter.value)]] : []);
        drawRuleRows();
    });
    filter.after(rulePlace);
    // Opened channels already refresh through syncRules. Also cover teams never visited.
    Hub.on('channel_work', event => {
        if (!RuleBook.all?.get(event.channel)?.loaded) refreshBook();
    });
    for (const name of ['channel_deleted', 'channel_renamed', 'shared_channels', 'sharing_changed']) {
        Hub.on(name, () => queueMicrotask(refreshBook));
    }
}

// ---------------------------------------------------------------------------
// Window exports (for inline onclick in index.html and chat.js callers)
// ---------------------------------------------------------------------------

window.handleRuleEvent = handleRuleEvent;
window.renderRulesPanel = renderRulesPanel;
window.updateRulesBadge = updateRulesBadge;
window.toggleRulesPanel = toggleRulesPanel;
(window.PageStart ||= {})['rules-panel'] = {
    at: () => !document.getElementById('rule-filter').value && !document.getElementById('rule-search').value
        && !document.querySelector('#rule-find:not([hidden]) .fb-text')?.value,
    show() {
        if (document.getElementById('rules-panel').classList.contains('hidden')) toggleRulesPanel();
        else { allRules(); renderRulesPanel(); }
        document.getElementById('rules-list').scrollTop = 0;
    },
};
window.remindAgents = remindAgents;
window.showCreateRule = showCreateRule;
window.submitCreateRule = submitCreateRule;
window.editRule = editRule;
window.saveRuleEdit = saveRuleEdit;
window.cancelRuleEdit = cancelRuleEdit;
window.askDeleteRule = askDeleteRule;
window.deleteRule = deleteRule;
window.resolveRuleProposal = resolveRuleProposal;
window.dismissRuleProposal = dismissRuleProposal;
window.showRules = showRules;
window.syncRules = syncRules;
window.RulesPanel = { init: _rulesPanelInit };

Hub.on('rule_error', event => showToast(event.error, 'error'));
