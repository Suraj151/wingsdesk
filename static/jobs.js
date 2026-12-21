/**
 * jobs.js -- Jobs panel UI module
 *
 * Extracted from chat.js (PR 3 of monolith breakup).
 * Depends on core.js (Hub) and store.js (Store) loaded first.
 *
 * Owns all job state, rendering, and interaction logic.
 * Subscribes to Hub for WS events.
 *
 * Reads from window: activeChannel, username, SESSION_TOKEN, ws,
 *                    agentConfig, escapeHtml, getColor, renderMarkdown,
 *                    getMentionCandidates, openImageModal,
 *                    _lastMentionedAgent, _preserveScroll, startReply,
 *                    soundEnabled, playNotificationSound
 */

// ---------------------------------------------------------------------------
// Job state (moved from chat.js globals)
// ---------------------------------------------------------------------------

/** The jobs of one place: this workspace, or one shared channel. The panel below always works on `board`, so every
 *  change to it counts for all of them. Job numbers start at 1 in each. */
class JobBoard extends ChannelData {
    constructor(channel = null) {
        super('jobs', channel);
        this.jobs = [];
        this.openId = null;      // the job shown in the conversation view
        this.unread = {};        // { job_id: unread_message_count }
        this.replyTargets = {};  // { job_id: default agent recipient }
        this.newJobs = new Map(); // unsent new-job forms by channel (kept over a reload: keepJobTexts)
        this.drafts = {};        // { job_id: text not sent yet }, the same
    }
}
const localBoard = new JobBoard();
// The Jobs page's All channels option never expands the picker or session setup.
window.tagJobs = () => board.channel ? [] : localBoard.jobs.filter(j =>
    j.status !== 'archived' && (j.channel || 'general') === window.activeChannel);
/** The same for the # list and the tags in messages: a shared channel has its own jobs. */
const channelJobs = window.channelJobs = () => board.channel ? (board.channel === window.activeChannel ? board.jobs.filter(j => j.status !== 'archived') : []) : window.tagJobs();
/** What waits in the jobs of another channel of this computer, in words. */
window.jobsWaiting = name => localBoard.jobs.filter(j => j.status !== 'archived' && (j.channel || 'general') === name).flatMap(j =>
    j.ready ? [`Job ready to check: ${j.title}`] : localBoard.unread[j.id] ? [`New in the job: ${j.title}`] : []);
let board = localBoard;
let allJobs = false;

/** The host sent this: numbers must be numbers, because they are used in the page's markup. */
function cleanJobMessage(m, channel) {
    if (!Number.isSafeInteger(m?.id)) return null;
    const sender = String(m.sender || ''), owner = m.kind === 'agent' && m.owner ? String(m.owner) : '';
    return { ...m, sender: owner && !sender.includes('/') ? `${owner}/${sender}` : sender, text: String(m.text || ''), time: /^[\d:]{4,8}$/.test(m.time) ? m.time : '',
        attachments: (Array.isArray(m.attachments) ? m.attachments : []).map(f => window.Shared.file(channel, f)) };
}
function cleanJob(job, channel) {
    const id = Number(job?.id);
    if (!Number.isSafeInteger(id) || !['open', 'done', 'archived'].includes(job.status)) return null;
    const messages = (Array.isArray(job.messages) ? job.messages : []).map(m => cleanJobMessage(m, channel)).filter(Boolean);
    return { ...job, id, title: String(job.title), body: String(job.body || ''), created_by: String(job.created_by || ''), assignee: String(job.assignee || ''), messages };
}

/** News about a shared channel arrives as its whole list. What changed goes the same way as news about own jobs. */
function syncBoard(channel, list) {
    const b = JobBoard.of(channel), next = list.map(j => cleanJob(j, channel)).filter(Boolean), old = new Map(b.jobs.map(j => [j.id, j]));
    if (!b.loaded) {
        b.loaded = true;
        b.jobs = next;
        if (b === board) {
            syncJobUnreadCache(); updateJobsBadge(); renderJobsList();
            if (b.newWanted && !document.getElementById('jobs-panel').classList.contains('hidden')) showCreateJob();
        }
        b.newWanted = false;
        return;
    }
    for (const job of next) {
        const before = old.get(job.id);
        old.delete(job.id);
        if (!before) { handleJobEvent('create', job, b); continue; }
        const { messages, ...rest } = job, known = new Map((before.messages || []).map(m => [m.id, m]));
        handleJobEvent('update', { ...rest, messages: before.messages || [] }, b);
        for (const m of messages) {
            if (!known.has(m.id)) { if (!m.deleted) handleJobEvent('message', { job_id: job.id, message: m }, b); }
            else if (m.deleted && !known.get(m.id).deleted) handleJobEvent('message_delete', { job_id: job.id, message_id: m.id }, b);
            else if (JSON.stringify(m) !== JSON.stringify(known.get(m.id))) {
                Object.assign(known.get(m.id), m);
                if (b === board && b.openId === job.id) loadJobMessages(job.id);
            }
        }
        for (const id of known.keys()) if (!messages.some(m => m.id === id)) handleJobEvent('message_delete', { job_id: job.id, message_id: id }, b);
    }
    for (const id of old.keys()) handleJobEvent('delete', { id }, b);
}

/** Opens the jobs of a channel: a shared one has its own, all others belong to this workspace. */
function showBoard(channel, shared) {
    const next = shared ? JobBoard.of(channel) : localBoard, input = document.getElementById('jobs-conv-input-text');
    const removed = window.Shared?.status(channel) === 'removed';
    document.getElementById('jobs-access-note').hidden = !removed;
    document.querySelector('.jobs-create-btn').hidden = removed;
    document.querySelector('#side-head-job .channel-sidebar-header-add').hidden = removed;
    allJobs = false;
    saveNewJob();
    if (next !== board) {
        keepJobDraft();
        clearJobAttachments();
        input.value = '';
        board.openId = null;
        board = next;
        document.getElementById('jobs-conversation-view').classList.add('hidden');
        document.getElementById('jobs-list-view').classList.remove('hidden');
    }
    const opened = board.openId && !shared && board.jobs.find(j => j.id === board.openId);
    if (opened && (opened.channel || 'general') !== channel) showJobsListView();  // its draft stays with it
    updateJobsBadge();
    renderJobsList();
}
/** The open job is left: what was typed stays with it, so it never ends up in another job. */
function keepJobDraft() {
    const input = document.getElementById('jobs-conv-input-text');
    if (!board.openId) return;
    board.drafts[board.openId] = input.value;
    input.value = '';
    input.style.height = 'auto';
}
/** Texts that were not sent yet survive a reload of this window, as those of the chat do (shared.js, keepDrafts).
 *  They wait where they were written: the open form behind +, the answer in its job. */
const JOB_TEXTS = 'wingsdesk-job-texts';
function keepJobTexts() {
    const form = document.querySelector('#jobs-list .job-create-form'), answer = document.getElementById('jobs-conv-input-text');
    const kept = [];
    for (const b of [localBoard, ...(JobBoard.all?.values() || [])]) {
        const forms = new Map(b.newJobs), answers = { ...b.drafts };
        if (b === board) {
            if (form) forms.set(form.dataset.channel, { title: form.querySelector('.job-create-title').value, body: form.querySelector('.job-create-body').value });
            if (b.openId) answers[b.openId] = answer.value;
        }
        const newJobs = [...forms].filter(([, d]) => d.title.trim() || d.body.trim());
        const drafts = Object.entries(answers).filter(([, text]) => text?.trim());
        if (newJobs.length || drafts.length) kept.push({ channel: b.channel, newJobs, drafts });
    }
    try {
        if (kept.length) sessionStorage.setItem(JOB_TEXTS, JSON.stringify(kept)); else sessionStorage.removeItem(JOB_TEXTS);
    } catch (_) { /* no storage: as before */ }
}
function restoreJobTexts() {
    let kept;
    try {
        kept = JSON.parse(sessionStorage.getItem(JOB_TEXTS)) || [];
        sessionStorage.removeItem(JOB_TEXTS);
    } catch (_) { return; }
    for (const { channel, newJobs, drafts } of kept) {
        const b = channel ? JobBoard.of(channel) : localBoard;
        for (const [name, draft] of newJobs) if (!b.newJobs.has(name)) b.newJobs.set(name, draft);
        for (const [id, text] of drafts) b.drafts[id] ??= text;
    }
}
/** Whether loading the page again keeps this field: files that were added to an answer would be lost. */
window.jobTextKept = field => {
    if (!field.closest('#jobs-list .job-create-form') && (field.id !== 'jobs-conv-input-text' || jobPendingAttachments.length || jobUploads)) return false;
    // In front of the person it stays where it is: after a reload it would seem gone, although it waits behind + or in its job.
    const r = field.getBoundingClientRect(), top = document.elementFromPoint(r.left + r.width / 2, r.top + Math.min(r.height / 2, 12));
    return field !== document.activeElement && !field.contains(top);
};
let archiveDeleteBatchIds = null; // Set<number> while client-side archive delete animation is active
let jobReorderMute = null; // { ids:Set<number>, channel, status, until:number, suppressed:boolean }
let jobReorderMuteTimer = null;
let _jobViewSwitching = false;
let jobPendingAttachments = [];
let jobUploads = 0;
let jobMentionVisible = false;
let jobMentionIndex = 0;
let jobMentionStart = -1;
let _draggedJobId = null;
let _draggedJobStatus = null;
let _pendingJobReflowTops = null;
let _pendingJobReflowTimer = null;
const _expandedGroups = new Set(['open']); // track which collapsible groups are open across re-renders

// ---------------------------------------------------------------------------
// Message Renderers
// ---------------------------------------------------------------------------
// Register job message renderers so appendMessage in chat.js can
// delegate to us via window._messageRenderers[msg.type](el, msg).

if (!window._messageRenderers) window._messageRenderers = {};

window._messageRenderers['job_created'] = function (el, msg) {
    const actId = msg.metadata?.job_id, ready = msg.metadata?.ready === true;
    if (actId && ready && msg.metadata.report) return drawResult(el, msg);
    el.classList.add('system-msg', ready ? 'job-ready-line' : 'job-breadcrumb');
    if (actId && !ready && !localBoard.jobs.some(a => a.id === actId)) {
        el.dataset.hiddenReason = 'no-job-data';
    }
    if (actId) {
        el.innerHTML = `<span class="job-breadcrumb-link" onclick="openJobFromBreadcrumb(${actId})" title="Open job">
            <svg width="14" height="14" viewBox="0 0 16 16" fill="currentColor" style="vertical-align:-2px;margin-right:4px;opacity:0.6"><rect x="2" y="1" width="5" height="7" rx="1" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="9" y="8" width="5" height="7" rx="1" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>
            ${ready ? 'Ready to check' : 'New job'}: <em>${window.escapeHtml(msg.text.replace(/^(Job created|Ready to check): /, ''))}</em></span>`;
    } else {
        el.innerHTML = `<span class="msg-text">${window.escapeHtml(msg.text)}</span>`;
    }
};

/** The result of a job, in the channel: what the agent did, and the person's decision. */
function drawResult(el, msg) {
    const { job_id: id, by, report } = msg.metadata, esc = window.escapeHtml;
    el.classList.add('proposal-msg', 'job-outcome');
    el.dataset.job = id;
    el.dataset.at = msg.metadata.at || 0;
    el.innerHTML = `<div class="proposal-card">
        <div class="proposal-header"><span class="proposal-pill"></span><span class="proposal-author" style="color: ${window.getColor(by)}">${esc(window.agentConfig[by]?.label || by)}</span></div>
        <div class="proposal-title">${esc(msg.text.replace(/^Ready to check: /, ''))}</div>
        <div class="proposal-body msg-text">${window.renderMarkdown(report)}</div>
        <div class="proposal-actions"></div></div>`;
    showResult(el);
}

/** Only the newest report of an open job can be answered. An older card says what became of it. */
function showResult(el) {
    const id = Number(el.dataset.job), job = localBoard.jobs.find(j => j.id === id), row = el.querySelector('.proposal-actions');
    const open = job?.status === 'done' && job.ready && Math.abs(job.ready - el.dataset.at) < .001;
    const state = open ? 'Ready to check' : !job ? 'Job deleted' : job.status === 'archived' ? 'Closed' : 'Continued';
    el.querySelector('.proposal-pill').textContent = state;
    el.querySelector('.proposal-card').classList.toggle('job-outcome-old', !open);
    if (row.dataset.state === state) return;  // what is being typed here stays
    row.dataset.state = state;
    const look = jobButton('Open job', () => openJobFromBreadcrumb(id), 'proposal-dismiss');
    if (!open) return row.replaceChildren(...(job ? [look] : []));
    const buttons = () => row.replaceChildren(
        jobButton('Close job', async () => { await setJobState(id, 'archived'); }, 'proposal-accept'),
        jobButton('Not finished…', missing, 'proposal-request-changes'), look);
    const missing = () => {
        const live = window.Recipients?.running() || [], to = (job.finished || []).findLast(n => live.includes(n)) || live[0];
        if (!to) return showToast('No agent is running. Start one first.', 'error');
        const box = document.createElement('textarea');
        box.rows = 2;
        box.placeholder = 'What is missing?';
        box.setAttribute('aria-label', 'What is missing?');
        const send = jobButton(`Send to ${window.agentConfig[to]?.label || to}`, async () => {
            const text = box.value.trim();
            if (!text) return box.focus();
            send.disabled = true;
            try {
                const r = await Busy.wait('Sending message…', localBoard.request(`/${id}/messages`, 'POST', { text: `@${to} ${text}`, sender: localBoard.self, ask: true }));
                if (!r.ok) throw r;
            } catch (e) {
                send.disabled = false;
                jobFailed(e, 'The message was not sent. Please try again.');
            }
        }, 'proposal-accept');
        box.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send.click(); } else if (e.key === 'Escape') buttons(); };
        row.replaceChildren(box, send, jobButton('Cancel', buttons, 'proposal-dismiss'));
        box.focus();
    };
    buttons();
}
async function setJobState(id, status) {
    try {
        const r = await Busy.wait('Updating job…', localBoard.request(`/${id}`, 'PATCH', { status }));
        if (!r.ok) throw r;
    } catch (e) { jobFailed(e, 'The job was not changed. Please try again.'); }
}

/** The word that stands in a job's tag in a message. */
function jobState(job) {
    if (!job) return 'deleted';
    if (job.status === 'archived') return 'closed';
    if (job.ready) return 'ready to check';
    return job.asked?.length ? 'being worked on' : job.status === 'open' ? 'to do' : 'active';
}
window.jobState = jobState;
window.showJobState = el => { const from = el.closest('[data-channel]')?.dataset.channel, b = from && window.Shared?.host(from) ? JobBoard.of(from) : localBoard; el.textContent = jobState(b.jobs.find(j => String(j.id) === el.dataset.job)); };
function refreshJobMessages() {
    everywhere('.msg-tag-state').forEach(window.showJobState);
    messageParts('.job-outcome').forEach(showResult);
    window.SideLists?.draw();
}

// ---------------------------------------------------------------------------
// Job breadcrumb helpers
// ---------------------------------------------------------------------------

function _unhideResolvedBreadcrumbs() {
    // After board.jobs is populated (e.g. from WS 'jobs' event), unhide any
    // breadcrumbs that were hidden during history replay because board.jobs
    // was still empty when the job_created message was rendered.
    // Only targets elements with data-hidden-reason="no-job-data" to avoid
    // unhiding off-channel breadcrumbs hidden by the channel filter.
    const validIds = new Set(localBoard.jobs.map(a => a.id));
    everywhere('.job-breadcrumb[data-hidden-reason="no-job-data"]').forEach(el => {
        const link = el.querySelector('.job-breadcrumb-link');
        if (!link) return;
        const onclick = link.getAttribute('onclick') || '';
        const m = onclick.match(/openJobFromBreadcrumb\((\d+)\)/);
        if (m && validIds.has(Number(m[1]))) delete el.dataset.hiddenReason;
    });
    everywhere('.job-group').forEach(_countJobGroup);
    refreshJobMessages();
}

/** Says how many of the jobs in a group still exist. */
function _countJobGroup(group) {
    const count = group.querySelectorAll('.job-breadcrumb:not([data-hidden-reason])').length;
    const summary = group.querySelector('.job-group-summary');
    summary.innerHTML = summary.innerHTML.replace(/\d+ jobs? (was|were) added/, count === 1 ? '1 job was added' : `${count} jobs were added`);
    group.hidden = count === 0;
}

function _collapseJobBreadcrumbs(container, newEl) {
    if (!newEl.classList.contains('job-breadcrumb')) return;
    // Collect consecutive job-breadcrumb elements ending with newEl
    const crumbs = [newEl];
    const channel = newEl.dataset.channel;
    // Rows of other channels lie in between, hidden: they don't end the line.
    const before = el => { do el = el.previousElementSibling; while (el && el.dataset.channel !== channel); return el; };
    let prev = before(newEl);
    let existingGroup = null;
    while (prev) {
        if (prev.classList.contains('job-breadcrumb')) {
            crumbs.unshift(prev);
            prev = before(prev);
        } else if (prev.classList.contains('job-group')) {
            // Already a collapsed group — absorb its children
            existingGroup = prev;
            const inner = [...prev.querySelectorAll('.job-breadcrumb')];
            crumbs.unshift(...inner);
            prev = before(prev);
            existingGroup.remove();
            break;
        } else {
            break;
        }
    }

    if (crumbs.length < 2) return; // nothing to collapse

    // Remember insertion point (the element after the last crumb = newEl)
    const insertBefore = newEl.nextSibling;

    // Build the group wrapper
    const group = document.createElement('div');
    group.className = 'job-group';
    group.dataset.channel = channel;
    if (channel !== window.activeChannel) group.style.display = 'none';
    const summary = document.createElement('div');
    summary.className = 'job-group-summary';
    summary.innerHTML = `<svg width="14" height="14" viewBox="0 0 16 16" fill="currentColor" style="vertical-align:-2px;margin-right:4px;opacity:0.6"><rect x="2" y="1" width="5" height="7" rx="1" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="9" y="8" width="5" height="7" rx="1" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>${crumbs.length} jobs were added`;
    pressable(summary).ariaExpanded = false;
    summary.onclick = () => {
        summary.ariaExpanded = group.classList.toggle('expanded');
    };
    group.appendChild(summary);

    const list = document.createElement('div');
    list.className = 'job-group-list';
    for (const c of crumbs) {
        c.style.display = '';  // the group is what a channel switch hides
        list.appendChild(c); // moves from container into list
    }
    group.appendChild(list);
    _countJobGroup(group);

    // Insert group at the position where the crumbs were
    container.insertBefore(group, insertBefore);
}

function _repairJobGroup(group) {
    if (!group || !group.classList.contains('job-group')) return;
    const listEl = group.querySelector('.job-group-list');
    const remaining = listEl ? listEl.querySelectorAll('.job-breadcrumb') : [];
    if (remaining.length === 0) {
        group.remove();
    } else if (remaining.length === 1) {
        // Unwrap single breadcrumb out of the group
        remaining[0].dataset.channel = group.dataset.channel;
        remaining[0].style.display = group.style.display;
        group.replaceWith(remaining[0]);
    } else {
        _countJobGroup(group);
    }
}

/** After messages were deleted: counts that changed, and jobs that now follow each other become one line. */
function _joinJobLines(container) {
    container.querySelectorAll('.job-group').forEach(_repairJobGroup);
    const last = new Map();  // channel -> the row before
    for (const row of [...container.children]) {
        const channel = row.dataset.channel, before = last.get(channel), jobs = e => !!e?.matches('.job-breadcrumb, .job-group');
        last.set(channel, row);
        if (!jobs(row) || !jobs(before)) continue;
        const crumbs = row.matches('.job-group') ? [...row.querySelectorAll('.job-breadcrumb')] : [row];
        for (const c of crumbs) c.dataset.channel = channel;
        if (crumbs[0] !== row) row.replaceWith(...crumbs);
        _collapseJobBreadcrumbs(container, crumbs.at(-1));
        last.set(channel, crumbs.at(-1).closest('.job-group'));
    }
}

// ---------------------------------------------------------------------------
// Jobs panel grip (resize)
// ---------------------------------------------------------------------------

function setupJobsGrip() {
}

/** Pulling the left edge of a side panel sets its width, at most a part of the window. */
// ---------------------------------------------------------------------------
// Jobs input setup
// ---------------------------------------------------------------------------

function setupJobsInput() {
    const input = document.getElementById('jobs-conv-input-text');
    if (!input) return;
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !jobMentionVisible) {
            e.preventDefault();
            sendJobMessage();
            return;
        }
    });
    // Auto-grow
    input.addEventListener('input', () => {
        updateJobReplyTargetUI();  // a typed @name comes first, and the list says so before Send
        input.style.height = 'auto';
        input.style.height = Math.min(input.scrollHeight, 120) + 'px';
    });
}

// ---------------------------------------------------------------------------
// Job reply target helpers
// ---------------------------------------------------------------------------

function getJobRecipientOptions() {
    const opts = [];
    if (board.channel) {
        return window.Shared.usable(board.channel).map(a => {
            const name = window.Shared.agentTag(a, board.channel);
            return { name, label: name, color: window.getColor(a.split('/').pop()) };
        });
    }
    const channel = board.jobs.find(j => j.id === board.openId)?.channel || window.activeChannel;
    for (const [name, cfg] of Object.entries(window.agentConfig)) {
        if (cfg.state === 'pending' || (window.Shared && !Shared.isIn(name, channel))) continue;
        opts.push({
            name,
            label: cfg.label || name,
            color: cfg.color || 'var(--accent)',
        });
    }
    return opts;
}

function _normalizeJobRecipient(name, options = null) {
    if (!name) return '';
    const opts = options || getJobRecipientOptions();
    const wanted = String(name).toLowerCase();
    const hit = opts.find(o => o.name.toLowerCase() === wanted);
    return hit ? hit.name : '';
}

function _extractJobMentionTargets(text) {
    if (!text) return [];
    const opts = getJobRecipientOptions();
    if (opts.length === 0) return [];
    const byLower = {};
    for (const o of opts) byLower[o.name.toLowerCase()] = o.name;
    const hits = [];
    const re = /@([a-zA-Z0-9][\w-]*(?:\/[a-zA-Z0-9][\w-]*)?)/g;
    let m;
    while ((m = re.exec(text)) !== null) {
        const key = m[1].toLowerCase();
        const canonical = byLower[key];
        if (canonical && !hits.includes(canonical)) hits.push(canonical);
    }
    return hits;
}

function resolveJobDefaultRecipient(job, messages = []) {
    const opts = getJobRecipientOptions();
    if (opts.length === 0) return '';
    const hasStored = job && Object.prototype.hasOwnProperty.call(board.replyTargets, job.id);
    if (hasStored) {
        const stored = board.replyTargets[job.id];
        if (stored === null) return '';
        const normalized = _normalizeJobRecipient(stored, opts);
        if (normalized) return normalized;
    }

    // New/empty jobs should start un-targeted.
    if (!messages || messages.length === 0) return '';

    // For active threads with history, infer from last non-self agent sender.
    for (let i = messages.length - 1; i >= 0; i--) {
        const sender = String(messages[i]?.sender || '');
        if (!sender || sender.toLowerCase() === board.self.toLowerCase()) continue;
        const normalized = _normalizeJobRecipient(sender, opts);
        if (normalized) return normalized;
    }

    // Fallback to assignee if present and valid.
    const assignee = _normalizeJobRecipient(job?.assignee || '', opts);
    if (assignee) return assignee;
    return '';
}

/** The list "Who answers" of the open job: every agent by name, or nobody. Names typed in the message come first. */
function updateJobReplyTargetUI() {
    const row = document.getElementById('job-reply-target-row'), list = document.getElementById('job-reply-target');
    if (!row || !list) return;
    const opts = board.openId ? getJobRecipientOptions() : [];
    row.classList.toggle('hidden', !opts.length);
    if (!opts.length) return;
    const chosen = _normalizeJobRecipient(board.replyTargets[board.openId], opts);
    if (!chosen && board.replyTargets[board.openId]) board.replyTargets[board.openId] = null;
    const text = document.getElementById('jobs-conv-input-text')?.value || '';
    const typed = /@(?:all|both)\b/i.test(text) ? ['Everyone'] : _extractJobMentionTargets(text).map(n => opts.find(o => o.name === n).label || n);
    const all = [...opts.map(o => [o.name, o.label || o.name]), ['', 'Nobody, only a note'], ...(typed.length ? [['typed', `${typed.join(', ')} (named in your message)`]] : [])];
    const key = JSON.stringify(all);
    if (list.dataset.key !== key) {
        list.dataset.key = key;
        list.replaceChildren(...all.map(([value, text]) => new Option(text, value)));
    }
    list.value = typed.length ? 'typed' : chosen;
    list.disabled = !!typed.length;
    const job = board.jobs.find(a => a.id === board.openId);
    if (job) hintInJob(job);
}

function chooseJobReplyTarget(name) {
    if (!board.openId) return;
    board.replyTargets[board.openId] = name || null;
    const job = board.jobs.find(a => a.id === board.openId);
    if (job) showNextStep(job.status);
    document.getElementById('jobs-conv-input-text')?.focus();
}

// ---------------------------------------------------------------------------
// Jobs panel toggle and view switching
// ---------------------------------------------------------------------------

function toggleJobsPanel() {
    window._preserveScroll(() => {
        const panel = document.getElementById('jobs-panel');
        showPage(panel);
        document.getElementById('jobs-toggle').classList.toggle('active', !panel.classList.contains('hidden'));
        if (!panel.classList.contains('hidden')) {
            // Return to list view if we were in conversation view
            showJobsListView();
            renderJobsList();
        }
    });
}

function _animateJobViewSwitch(exitView, enterView, direction, onDone) {
    // No animation — instant swap
    if (exitView) exitView.classList.add('hidden');
    if (enterView) enterView.classList.remove('hidden');
    if (onDone) onDone();
}

function showJobsListView(onDone) {
    const listView = document.getElementById('jobs-list-view');
    const convView = document.getElementById('jobs-conversation-view');
    keepJobDraft();
    jobAt = board.openId || jobAt;
    board.openId = null;
    updateJobReplyTargetUI();
    if (!convView.classList.contains('hidden')) {
        _animateJobViewSwitch(convView, listView, 'back', onDone);
    } else {
        listView.classList.remove('hidden');
        convView.classList.add('hidden');
        _jobViewSwitching = false;
        if (onDone) onDone();
    }
}

// ---------------------------------------------------------------------------
// Job sorting and ordering helpers
// ---------------------------------------------------------------------------

function _jobSortValue(a) {
    const raw = Number(a?.sort_order);
    return Number.isFinite(raw) ? raw : 0;
}

function _compareJobsForList(a, b) {
    const byOrder = _jobSortValue(b) - _jobSortValue(a);
    if (byOrder !== 0) return byOrder;
    return (b.updated_at || 0) - (a.updated_at || 0);
}

function _clearJobReorderTargets(container) {
    if (!container) return;
    container.querySelectorAll('.reorder-target-before, .reorder-target-after').forEach((el) => {
        el.classList.remove('reorder-target-before', 'reorder-target-after');
    });
}

function _orderedIdsForJobGroup(status) {
    return board.jobs
        .filter(a => a.status === status)
        .sort(_compareJobsForList)
        .map(a => Number(a.id));
}

function _applyLocalJobOrder(status, orderedIds) {
    const n = orderedIds.length;
    const byId = new Map();
    orderedIds.forEach((id, idx) => byId.set(Number(id), n - idx));
    for (const a of board.jobs) {
        if (a.status !== status) continue;
        const nextOrder = byId.get(Number(a.id));
        if (nextOrder != null) a.sort_order = nextOrder;
    }
}

function _isJobsListVisible() {
    const panel = document.getElementById('jobs-panel');
    return Boolean(panel && !panel.classList.contains('hidden') && !board.openId);
}

function _beginJobReorderMute({ ids = [], channel = window.activeChannel, status = null, durationMs = 650 } = {}) {
    const muteIds = new Set(
        (ids || []).map(id => Number(id)).filter(id => Number.isFinite(id))
    );
    if (muteIds.size === 0) return;
    const ttl = Math.max(180, Number(durationMs) || 0);
    if (jobReorderMuteTimer) clearTimeout(jobReorderMuteTimer);
    jobReorderMute = {
        ids: muteIds,
        channel,
        status,
        until: Date.now() + ttl,
        suppressed: false,
    };
    jobReorderMuteTimer = setTimeout(() => {
        const muted = jobReorderMute;
        jobReorderMute = null;
        jobReorderMuteTimer = null;
        if (muted && muted.suppressed && _isJobsListVisible()) {
            renderJobsList();
        }
    }, ttl);
}

function _shouldSuppressJobUpdateRender(data) {
    if (!jobReorderMute || !data) return false;
    if (Date.now() > jobReorderMute.until) {
        if (jobReorderMuteTimer) {
            clearTimeout(jobReorderMuteTimer);
            jobReorderMuteTimer = null;
        }
        jobReorderMute = null;
        return false;
    }
    const id = Number(data.id);
    if (!Number.isFinite(id) || !jobReorderMute.ids.has(id)) return false;
    if (jobReorderMute.status && data.status !== jobReorderMute.status) return false;
    jobReorderMute.suppressed = true;
    return true;
}

async function _persistJobOrder(status, orderedIds) {
    const resp = await Busy.wait('Updating job…', board.request('/reorder', 'POST', { status, ordered_ids: orderedIds }));
    if (!resp.ok) {
        throw new Error(`Failed to persist order: ${resp.status}`);
    }
}

async function reorderJobWithinGroup(status, draggedId, targetId, insertAfter) {
    // Those of other channels keep their places: the server gets the whole group.
    const ordered = _orderedIdsForJobGroup(status);
    const from = ordered.indexOf(Number(draggedId));
    const to = ordered.indexOf(Number(targetId));
    if (from < 0 || to < 0 || from === to) return;

    const [moved] = ordered.splice(from, 1);
    let insertAt = to + (insertAfter ? 1 : 0);
    if (from < insertAt) insertAt -= 1;
    ordered.splice(insertAt, 0, moved);

    const b = board;
    _beginJobReorderMute({ ids: ordered, status });
    _applyLocalJobOrder(status, ordered);
    _flipRenderJobs();
    try {
        await _persistJobOrder(status, ordered);
    } catch (err) {
        showToast('Could not save the order. Please try again.', 'error');
        // Reload canonical state from server on failure.
        try {
            const resp = await b.request('');
            if (resp.ok) {
                const list = await resp.json();
                b.jobs = b.channel ? list.map(j => cleanJob(j, b.channel)).filter(Boolean) : list;
                if (board !== b) return;
                syncJobUnreadCache();
                renderJobsList();
            }
        } catch (reloadErr) {
            console.error('Failed to reload jobs after reorder failure:', reloadErr);
        }
    }
}

// ---------------------------------------------------------------------------
// FLIP animation helpers
// ---------------------------------------------------------------------------

function _flushPendingJobReflow() {
    if (!_pendingJobReflowTops) return;
    const tops = _pendingJobReflowTops;
    _pendingJobReflowTops = null;
    animateJobListReflow(tops);
}

function _flipRenderJobs() {
    const prevTops = captureJobCardTops();
    const scrollContainer = document.getElementById('jobs-list-view');
    const scrollY = scrollContainer ? scrollContainer.scrollTop : 0;

    renderJobsList();

    if (scrollContainer) scrollContainer.scrollTop = scrollY;

    // During HTML5 drag lifecycle, some browsers suppress paint/transition work.
    // Queue reflow animation until dragend for reliable visual playback.
    if (_draggedJobId) {
        if (!_pendingJobReflowTops) _pendingJobReflowTops = prevTops;
        if (_pendingJobReflowTimer) clearTimeout(_pendingJobReflowTimer);
        // Fallback in case dragend does not fire (e.g. source node replaced).
        _pendingJobReflowTimer = setTimeout(() => {
            _pendingJobReflowTimer = null;
            _flushPendingJobReflow();
        }, 120);
        return;
    }
    animateJobListReflow(prevTops);
}

// ---------------------------------------------------------------------------
// Render jobs list
// ---------------------------------------------------------------------------

// Buttons and header drops use the same persisted transition.
const pendingMoves = new Set();
async function moveJob(id, status) {
    const b = board, key = `${b.channel || ''}|${id}`;
    if (pendingMoves.has(key)) return;
    pendingMoves.add(key);
    try {
        const response = await Busy.wait('Updating job…', board.request(`/${id}`, 'PATCH', { status }));
        if (!response.ok) throw new Error('Job update rejected');
        const saved = await response.json();
        if (status === 'restore' && ['done', 'open'].includes(saved.status)) status = saved.status;
        if (Number(saved.id) !== Number(id) || saved.status !== status) throw new Error('Unexpected job response');
        const job = b.jobs.find(item => Number(item.id) === Number(id));
        if (!job || job.updated_at > saved.updated_at) return;
        job.status = saved.status;
        job.updated_at = saved.updated_at;
        job.sort_order = saved.sort_order;
        _expandedGroups.add(status);
        if (board === b) _flipRenderJobs();
    } catch {
        showToast('Could not move the job. Please try again.', 'error');
    } finally {
        pendingMoves.delete(key);
    }
}

// Keep each job paired with its owning board. In particular, job 1 can exist on every team.
function jobChannels() {
    return [...new Set([window.activeChannel, ...window.channelList, ...Shared.keys()])]
        .filter(c => Shared.status(c) !== 'removed');
}
// Re-check membership on changes to the channel list, including a removal while
// another channel is open. Fetch a board only when it first becomes visible.
let listedTeams = new Set(), listedChannels = [];
window.followJobChannels = (refresh = false) => {
    if (!allJobs || !_isJobsListVisible()) return;
    const channels = jobChannels();
    const next = new Set(channels.filter(c => Shared.host(c)));
    if (!refresh && channels.length === listedChannels.length && channels.every((c, i) =>
        c === listedChannels[i] && listedTeams.has(c) === next.has(c))) return;
    listedChannels = channels;
    for (const channel of next) {
        if (channel !== window.activeChannel && (refresh || !listedTeams.has(channel))) ChannelWork.ensure(channel);
    }
    listedTeams = next;
    if (!refresh) window.refreshAllJobs();
};

function jobRows() {
    const channels = new Set(allJobs ? jobChannels() : [window.activeChannel]);
    const rows = [];
    for (const job of localBoard.jobs) {
        const channel = job.channel || 'general';
        if (channels.has(channel) && !Shared.host(channel)) rows.push({ job, channel, owner: localBoard });
    }
    for (const channel of channels) {
        if (!Shared.host(channel) || Shared.status(channel) === 'removed') continue;
        const owner = JobBoard.of(channel);
        for (const job of owner.jobs) rows.push({ job, channel, owner });
    }
    return rows;
}

let jobsFrame = 0;
window.refreshAllJobs = () => {
    if (!allJobs || jobsFrame || !_isJobsListVisible()) return;
    jobsFrame = requestAnimationFrame(() => {
        jobsFrame = 0;
        if (allJobs && _isJobsListVisible()) renderJobsList();
    });
};

function channelBadge(channel) {
    const tag = document.createElement('span');
    tag.className = 'workspace-channel';
    tag.textContent = '#' + Shared.label(channel);
    return tag;
}

// Only the open channel gets editing, drag and delete controls.
function otherJob({ owner, job, channel }) {
    const card = jobButton('', () => {
        if (!jobChannels().includes(channel) || !owner.jobs.some(j => j.id === job.id)) return;
        window.switchChannel(channel);
        if (window.activeChannel !== channel || board !== owner) return;
        if (document.getElementById('jobs-panel').classList.contains('hidden')) toggleJobsPanel();
        openJobConversation(job.id);
    }, 'job-card job-other');
    card.dataset.channel = channel;
    card.dataset.jobId = job.id;
    const title = document.createElement('span');
    title.className = 'job-title';
    title.textContent = job.title;
    card.append(title, channelBadge(channel));
    if (job.ready) {
        const ready = document.createElement('span');
        ready.className = 'job-ready';
        ready.textContent = 'Ready to check';
        card.append(ready);
    }
    return card;
}

const JOB_PAGE_SIZE = 100;
let jobPageScope = null;
const jobPages = new Map();

function renderJobsList() {
    const list = document.getElementById('jobs-list');
    if (!list) return;
    // Preserve in-progress create form across re-renders (save focus state)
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
    const place = keepPlace(list, 'data-id', '.job-title');
    list.innerHTML = '';

    const pageScope = JSON.stringify([window.activeChannel, allJobs]);
    if (jobPageScope !== pageScope) {
        jobPageScope = pageScope;
        jobPages.clear();
    }
    const channelJobs = jobRows();
    document.getElementById('jobs-title').textContent = allJobs ? 'All jobs'
        : board.channel ? `Jobs in #${Shared.label(board.channel)}` : 'Jobs';
    document.querySelector('#jobs-all input').checked = allJobs;
    document.getElementById('jobs-all').hidden = !!board.channel && !allJobs;
    if (allJobs) {
        const missing = jobChannels().filter(c => c !== window.activeChannel && Shared.host(c) && window.ChannelWork?.problem(c));
        if (missing.length) {
            const note = document.createElement('p');
            note.className = 'review-dim';
            note.textContent = 'Could not refresh jobs in ' + missing.map(c => '#' + Shared.label(c)).join(', ') + '.';
            list.append(note);
        }
    }

    // Group by status: open first, then done, then archived
    const groups = [
        { key: 'open', label: 'TO DO', items: [] },
        { key: 'done', label: 'ACTIVE', items: [] },
        { key: 'archived', label: 'CLOSED', items: [] },
    ];
    for (const row of channelJobs) {
        const g = groups.find(g => g.key === row.job.status);
        if (g) g.items.push(row);
    }

    // Ghost card only when there are zero jobs total
    if (channelJobs.length === 0 && window.Shared?.status(activeChannel) !== 'removed') {
        const ghost = document.createElement('div');
        ghost.className = 'sb-ghost-card';
        ghost.innerHTML = `
            <div class="sb-ghost-title">Create your first job</div>
            <div class="sb-ghost-meta">A job is one piece of work. Write what should be done and choose an agent. The agent answers inside the job and marks it Ready to check when it is finished.</div>
        `;
        ghost.onclick = () => {
            const btn = document.querySelector('.jobs-create-btn');
            if (btn) btn.click();
        };
        pressable(ghost);
        list.appendChild(ghost);
    }

    document.getElementById('jobs-guide').hidden = !channelJobs.length;
    for (const group of channelJobs.length ? groups : []) {
        // Sort by explicit manual order first; fallback to recency.
        group.items.sort((a, b) => (b.channel === window.activeChannel) - (a.channel === window.activeChannel)
            || !!b.job.ready - !!a.job.ready || _compareJobsForList(a.job, b.job));  // what waits for you comes first

        const isCollapsible = group.key === 'open' || group.key === 'archived';
        const isExpanded = _expandedGroups.has(group.key);
        const isCollapsed = isCollapsible && !isExpanded;
        const header = document.createElement('div');
        header.className = 'jobs-group-header ' + group.key + (isCollapsible ? ' collapsible' : '') + (isCollapsed ? ' collapsed' : '');
        header.dataset.status = group.key;
        const isEmpty = group.items.length === 0;
        header.textContent = isEmpty ? group.label : `${group.label} (${group.items.length})`;
        if (isEmpty) header.classList.add('empty-group');
        if (isCollapsible) {
            pressable(header).ariaExpanded = !isCollapsed;
            header.onclick = () => {
                header.classList.toggle('collapsed');
                const container = header.nextElementSibling;
                if (container) container.classList.toggle('collapsed');
                header.ariaExpanded = !header.classList.contains('collapsed');
                if (header.classList.contains('collapsed')) {
                    _expandedGroups.delete(group.key);
                } else {
                    _expandedGroups.add(group.key);
                }
            };
        }

        // Drop target: drag a card from another group onto this header to change its status
        header.addEventListener('dragover', (e) => {
            if (!_draggedJobId || _draggedJobStatus === group.key) return;
            e.preventDefault();
            header.classList.add('drop-target');
        });
        header.addEventListener('dragleave', () => {
            header.classList.remove('drop-target');
        });
        header.addEventListener('drop', async (e) => {
            e.preventDefault();
            e.stopPropagation();
            header.classList.remove('drop-target');
            const draggedId = _draggedJobId;
            if (!draggedId || _draggedJobStatus === group.key) return;
            await moveJob(draggedId, group.key);
        });

        list.appendChild(header);

        // Wrap group items in a container for collapsing (CSS grid animation)
        const itemsContainer = document.createElement('div');
        itemsContainer.className = 'jobs-group-items' + (isCollapsed ? ' collapsed' : '');
        const itemsInner = document.createElement('div');
        itemsInner.className = 'jobs-group-items-inner';

        const total = group.items.length;
        const lastPage = Math.max(0, Math.ceil(total / JOB_PAGE_SIZE) - 1);
        const target = jobAt && group.items.findIndex(r => r.channel === window.activeChannel && String(r.job.id) === String(jobAt));
        const page = jobAt && target >= 0 ? Math.floor(target / JOB_PAGE_SIZE) : Math.min(jobPages.get(group.key) || 0, lastPage);
        jobPages.set(group.key, page);
        const start = page * JOB_PAGE_SIZE;
        if (lastPage) {
            const nav = document.createElement('nav');
            nav.className = 'jobs-pages';
            nav.dataset.group = group.key;
            nav.setAttribute('aria-label', group.label + ' jobs');
            const move = (label, step) => {
                const b = document.createElement('button');
                b.type = 'button';
                b.className = 'review-plain';
                b.textContent = label;
                b.disabled = page + step < 0 || page + step > lastPage;
                b.onclick = () => {
                    jobPages.set(group.key, page + step);
                    jobAt = null;
                    renderJobsList();
                    const next = list.querySelector('.jobs-pages[data-group="' + group.key + '"]');
                    next?.scrollIntoView({block:'nearest'});
                    next?.querySelector('button:not(:disabled)')?.focus({preventScroll:true});
                };
                return b;
            };
            const position = document.createElement('span');
            position.setAttribute('role', 'status');
            position.textContent = (start + 1) + '–' + Math.min(start + JOB_PAGE_SIZE, total) + ' of ' + total;
            nav.append(move('Previous', -1), position, move('Next', 1));
            itemsInner.appendChild(nav);
        }
        for (const row of group.items.slice(start, start + JOB_PAGE_SIZE)) {
            const { job: a, channel } = row;
            if (channel !== window.activeChannel) {
                itemsInner.append(otherJob(row));
                continue;
            }
            const card = document.createElement('div');
            card.className = 'job-card';
            card.dataset.id = a.id;
            card.dataset.channel = channel;
            card.onclick = () => openJobConversation(a.id);
            card.addEventListener('selectstart', (e) => e.preventDefault());

            const msgCount = (a.messages || []).filter(m => !m?.deleted).length;
            const unread = board.unread[a.id] || 0;

            const unreadHtml = unread > 0
                ? `<span class="job-unread-dot" title="Unread messages">${unread > 99 ? '99+' : unread}</span>`
                : '';

            card.innerHTML = `
                <div class="job-card-header">
                    <span class="job-grip" title="Drag to reorder or change status" aria-hidden="true">⠿</span>
                    <span class="job-status-dot ${a.status}"></span>
                    <span class="job-title">${window.escapeHtml(a.title)}</span>
                    ${a.ready ? '<span class="job-ready">Ready to check</span>' : ''}
                    <span class="job-msg-count">${msgCount > 0 ? msgCount : ''}</span>
                    ${unreadHtml}
                </div>
            `;


            pressable(card.querySelector('.job-title')).after(channelBadge(channel));
            const controls = document.createElement('div');
            controls.className = 'job-controls';
            // Asking happens in the channel: a click writes the message there, the person sends it.
            if (group.key !== 'archived' && !a.ready) {
                const worked = agentMessages(a).at(-1)?.sender, begun = a.asked?.length || worked, to = a.asked?.[0] || worked || null;
                controls.appendChild(jobButton(begun ? 'Ask for the status' : 'Ask to start', () => {
                    if (board.channel) return askInTeamJob(a, begun);
                    if ((a.channel || 'general') !== window.activeChannel) window.switchChannel(a.channel || 'general');  // it belongs there
                    if (begun) window.Tags.compose('what is the status of {w}?', { id: a.id, name: a.title }, 'job', false, to);
                    else window.Tags.compose('please start {w}', { id: a.id, name: a.title }, 'job', true);
                }, 'job-ask'));
            }
            for (const kind of ['pointerdown', 'click']) controls.addEventListener(kind, e => { if (e.target.closest('button')) e.stopPropagation(); });  // beside the buttons the card opens
            for (const [status, label] of [['done', 'Make active'], ['open', 'Move to To do'], ['archived', 'Close job']]) {
                if (status === group.key || a.ready && status === 'open') continue;  // a finished job is closed or goes on
                const button = document.createElement('button');
                button.type = 'button';
                button.textContent = board.channel && status === 'archived' ? 'Remove' : label;
                button.dataset.status = status;
                button.onclick = () => moveJob(a.id, status);
                controls.appendChild(button);
            }
            if (!board.channel && group.key === 'archived') controls.appendChild(jobButton('Delete…', () => askDeleteJobs([a.id], () => deleteJob(a.id)), 'job-delete'));
            if (board.channel && group.key === 'archived') {
                const undo = document.createElement('button');
                undo.textContent = 'Undo';
                undo.onclick = () => moveJob(a.id, 'restore');
                controls.appendChild(undo);
            }
            card.appendChild(controls);
            card.draggable = true;
            card.addEventListener('dragstart', (e) => {
                let ids = [card.dataset.id];
                if (group.key === 'archived') {
                    const selected = [...itemsContainer.querySelectorAll('.archive-selected')].map(c => c.dataset.id);
                    // If dragging one of the selected cards, drag the whole selection.
                    if (selected.length > 0 && selected.includes(card.dataset.id)) {
                        ids = selected;
                    }
                }

                _draggedJobId = card.dataset.id;
                _draggedJobStatus = group.key;

                e.dataTransfer.setData('application/x-job-id', String(card.dataset.id));
                e.dataTransfer.setData('application/x-job-status', group.key);
                e.dataTransfer.setData('application/x-job-multi', ids.length > 1 ? '1' : '0');
                e.dataTransfer.setData('application/x-archive-ids', JSON.stringify(ids));
                e.dataTransfer.effectAllowed = 'move';

                card.classList.add('reorder-dragging');
                if (group.key === 'archived') {
                    card.classList.remove('archive-holding');
                    document.body.classList.add('archive-no-select');
                    ids.forEach(id => {
                        const el = itemsContainer.querySelector(`.job-card[data-id="${id}"]`);
                        if (el) el.classList.add('archive-dragging');
                    });
                    itemsContainer.classList.add('archive-drag-active');

                    const trash = itemsContainer.querySelector('.archive-trash-zone');
                    if (trash) {
                        trash.classList.add('drop-ready');
                        const hint = trash.querySelector('.archive-trash-hint');
                        if (hint) hint.textContent = ids.length > 1 ? `Drop to delete ${ids.length} jobs` : 'Drop to delete job';
                    }
                } else {
                    itemsContainer.classList.add('job-reorder-active');
                }
            });
            card.addEventListener('dragover', (e) => {
                if (_draggedJobStatus !== group.key || !_draggedJobId || _draggedJobId === card.dataset.id) return;
                e.preventDefault();
                // Clear all other indicators first, then set this one
                _clearJobReorderTargets(itemsContainer);
                const rect = card.getBoundingClientRect();
                const before = e.clientY < rect.top + rect.height / 2;
                card.classList.toggle('reorder-target-before', before);
                card.classList.toggle('reorder-target-after', !before);
            });
            card.addEventListener('drop', async (e) => {
                const draggedId = _draggedJobId;
                const draggedStatus = _draggedJobStatus;
                _clearJobReorderTargets(itemsContainer);
                if (!draggedStatus || draggedStatus !== group.key || !draggedId) return;
                if (draggedId === card.dataset.id) return;
                e.preventDefault();
                e.stopPropagation();
                const rect = card.getBoundingClientRect();
                const insertAfter = e.clientY >= rect.top + rect.height / 2;
                await reorderJobWithinGroup(group.key, draggedId, card.dataset.id, insertAfter);
            });
            card.addEventListener('dragend', () => {
                _draggedJobId = null;
                _draggedJobStatus = null;
                document.body.classList.remove('archive-no-select');
                card.classList.remove('reorder-dragging');
                itemsContainer.classList.remove('job-reorder-active', 'archive-drag-active');
                itemsContainer.querySelectorAll('.archive-dragging').forEach(c => c.classList.remove('archive-dragging'));
                _clearJobReorderTargets(itemsContainer);
                const trash = itemsContainer.querySelector('.archive-trash-zone');
                if (trash) {
                    trash.classList.remove('drop-ready', 'hover');
                    updateArchiveTrashHint(itemsContainer);
                }
                if (_pendingJobReflowTimer) {
                    clearTimeout(_pendingJobReflowTimer);
                    _pendingJobReflowTimer = null;
                }
                _flushPendingJobReflow();
            });

            // Archived cards: shift+click for multi-select
            if (group.key === 'archived') {
                card.classList.add('archive-selectable');
                const clearHoldState = () => card.classList.remove('archive-holding');
                card.addEventListener('pointerdown', (e) => {
                    if (e.button !== 0) return;
                    card.classList.add('archive-holding');
                });
                card.addEventListener('pointerup', clearHoldState);
                card.addEventListener('pointercancel', clearHoldState);
                card.addEventListener('mouseleave', clearHoldState);
                const origOnclick = card.onclick;
                card.onclick = (e) => {
                    if (e.shiftKey) {
                        e.stopPropagation();
                        card.classList.toggle('archive-selected');
                        updateArchiveTrashHint(itemsContainer);
                        return;
                    }
                    origOnclick(e);
                };
            }

            itemsInner.appendChild(card);
        }

        itemsContainer.addEventListener('dragover', (e) => {
            if (_draggedJobStatus !== group.key || !_draggedJobId) return;
            e.preventDefault();
        });
        itemsContainer.addEventListener('drop', async (e) => {
            if (e.target.closest('.job-card') || e.target.closest('.archive-trash-zone')) return;
            const draggedStatus = _draggedJobStatus;
            const draggedId = _draggedJobId;
            _clearJobReorderTargets(itemsContainer);
            if (!draggedStatus || draggedStatus !== group.key || !draggedId) return;
            e.preventDefault();
            const cards = [...itemsContainer.querySelectorAll('.job-card[data-id]')];
            const lastCard = cards[cards.length - 1];
            if (!lastCard) return;
            if (String(lastCard.dataset.id) === String(draggedId)) return;
            await reorderJobWithinGroup(group.key, draggedId, lastCard.dataset.id, true);
        });

        // Add trash zone at the bottom of archived group — always visible
        if (!board.channel && group.key === 'archived' && group.items.some(row => row.channel === window.activeChannel)) {
            const trashZone = document.createElement('div');
            trashZone.className = 'archive-trash-zone visible';
            trashZone.innerHTML = `<svg width="16" height="16" viewBox="0 0 16 16" fill="none"><path d="M3 4h10M6 4V3h4v1M5 4v8.5h6V4" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg><span class="archive-trash-hint">Drag here to delete</span>`;

            // Click to delete selected items
            trashZone.addEventListener('click', () => {
                const selected = [...itemsContainer.querySelectorAll('.archive-selected')];
                if (selected.length === 0) return;
                const ids = selected.map(c => c.dataset.id);
                askDeleteJobs(ids, () => deleteArchiveIds(ids, trashZone));
            });

            // Drag-and-drop support
            trashZone.addEventListener('dragover', (e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; trashZone.classList.add('hover'); _clearJobReorderTargets(itemsInner); });
            trashZone.addEventListener('dragleave', () => { trashZone.classList.remove('hover'); });
            trashZone.addEventListener('drop', async (e) => {
                e.preventDefault();
                trashZone.classList.remove('hover');
                itemsContainer.classList.remove('archive-drag-active');
                document.body.classList.remove('archive-no-select');
                let ids;
                try { ids = JSON.parse(e.dataTransfer.getData('application/x-archive-ids')); } catch { return; }
                if (!ids || ids.length === 0) return;
                askDeleteJobs(ids, () => deleteArchiveIds(ids, trashZone));
            });

            itemsInner.appendChild(trashZone);
        }

        itemsContainer.appendChild(itemsInner);
        list.appendChild(itemsContainer);
    }

    // Re-insert preserved create form at top and restore focus
    if (savedForm) {
        list.prepend(savedForm);
        if (savedFocusSelector) {
            const el = savedForm.querySelector(savedFocusSelector);
            if (el) {
                el.focus();
                try { el.setSelectionRange(savedSelStart, savedSelEnd); } catch {}
            }
        }
    }
    place();
    goToJob();
}

/** The keyboard goes on at this job: the one just created, or the one just left. */
let jobAt = null;
function goToJob() {
    const title = jobAt && document.querySelector(`#jobs-list .job-card[data-id="${jobAt}"] .job-title`);
    if (!title) return;
    jobAt = null;
    const at = document.activeElement;
    if ((at === document.body || !at.checkVisibility()) && title.checkVisibility({ visibilityProperty: true })) title.focus({ preventScroll: true });
}

// ---------------------------------------------------------------------------
// Job conversation view
// ---------------------------------------------------------------------------

async function openJobConversation(jobId) {
    const b = board;
    if (board.openId !== jobId) clearJobAttachments();
    const job = board.jobs.find(a => a.id === jobId);
    if (!job) return;
    if (board.openId !== jobId) keepJobDraft();
    board.openId = jobId;
    if (board.drafts[jobId]) {  // before the messages have come: leaving meanwhile must not lose it
        document.getElementById('jobs-conv-input-text').value = board.drafts[jobId];
        delete board.drafts[jobId];
    }
    markJobRead(jobId);

    const listView = document.getElementById('jobs-list-view');
    const convView = document.getElementById('jobs-conversation-view');

    // Prepare content while conv view is still hidden
    // Set header — click to edit title inline
    document.getElementById('jobs-conv-title').textContent = job.title;
    showOpenJob(job);

    // Render unified brief card header
    let briefEl = convView.querySelector('.job-brief-card');
    if (briefEl) briefEl.remove();
    let legacyBody = convView.querySelector('.job-body-brief');
    if (legacyBody) legacyBody.remove();
    let legacyPinned = convView.querySelector('.job-pinned-msg');
    if (legacyPinned) legacyPinned.remove();

    if (job.body) {
        briefEl = document.createElement('div');
        briefEl.className = 'job-brief-card';
        briefEl.innerHTML = `<div class="job-brief-text">${jobText(job.body)}</div>`;
        const messagesContainer = document.getElementById('jobs-conv-messages');
        messagesContainer.parentNode.insertBefore(briefEl, messagesContainer);
    }

    // Load messages before showing the view
    const done = window.beginActivity('Loading job messages…');
    const messages = await loadJobMessages(jobId).finally(done);
    if (board !== b || board.openId !== jobId) return;
    const target = resolveJobDefaultRecipient(job, messages);
    if (target) board.replyTargets[jobId] = target;
    updateJobReplyTargetUI();

    // Switch views — instant swap (animation deferred to future Motion Guard impl)
    listView.classList.add('hidden');
    convView.classList.remove('hidden');
    const thread = document.getElementById('jobs-conv-messages');
    thread.scrollTop = thread.scrollHeight;  // the newest message, such as the report, is what you came for

    const jobInput = document.getElementById('jobs-conv-input-text');
    jobInput.focus();
}

async function loadJobMessages(jobId) {
    const b = board, left = () => board !== b || board.openId !== jobId;
    const container = document.getElementById('jobs-conv-messages');
    container.innerHTML = '';

    try {
        const resp = await board.request(`/${jobId}/messages`);
        if (!resp.ok) throw new Error('Job messages unavailable');
        const msgs = (await resp.json()).map(m => b.channel ? cleanJobMessage(m, b.channel) : m).filter(Boolean);
        if (left()) return [];
        const visibleMsgs = msgs.filter(msg => !msg?.deleted);
        // A second click or a live message may have filled the view while this was on its way.
        const late = [...container.querySelectorAll('.job-msg')].filter(row => !msgs.some(m => String(m.id) === row.dataset.msgId));
        container.innerHTML = '';

        if (visibleMsgs.length === 0 && late.length === 0) {
            // Only show empty state if there's no brief card either
            const convView = document.getElementById('jobs-conversation-view');
            const hasBrief = !!convView.querySelector('.job-brief-card');
            if (!hasBrief) {
                container.innerHTML = '<div class="jobs-empty" style="font-size:12px; padding:16px">No messages yet. Start the conversation!</div>';
            }
            return msgs;
        }

        // Render all messages in the scrollable area
        for (const msg of visibleMsgs) {
            appendJobMessage(msg);
        }
        container.append(...late);

        container.scrollTop = container.scrollHeight;
        return msgs;
    } catch (e) {
        if (!left()) container.innerHTML = '<div class="jobs-empty">Failed to load messages.</div>';
        return [];
    }
}

// ---------------------------------------------------------------------------
// Job message delete
// ---------------------------------------------------------------------------

const _jobMsgDeleteTimers = new Map();
function _clearJobMsgDeleteTimer(jobId, msgId) {
    const key = `${jobId}:${msgId}`;
    const timer = _jobMsgDeleteTimers.get(key);
    if (timer) clearTimeout(timer);
    _jobMsgDeleteTimers.delete(key);
}

function _animateRemoveJobMessage(msgEl) {
    if (!msgEl || msgEl.dataset.removing === '1') {
        if (msgEl) msgEl?.remove?.();
        return;
    }
    msgEl.dataset.removing = '1';
    const h = msgEl.offsetHeight || 0;
    msgEl.style.maxHeight = `${h}px`;
    msgEl.style.overflow = 'hidden';
    msgEl.style.willChange = 'max-height, opacity, transform, margin, padding';
    requestAnimationFrame(() => {
        msgEl.classList.add('job-msg-removing');
        msgEl.style.maxHeight = '0px';
    });
    const cleanup = () => {
        msgEl.removeEventListener('transitionend', cleanup);
        msgEl.remove();
    };
    msgEl.addEventListener('transitionend', cleanup);
    setTimeout(cleanup, 240);
}

function _renderJobMsgDeleteDefault(actions, jobId, msgId) {
    if (!actions) return;
    actions.classList.remove('confirming');
    actions.innerHTML = `<button class="job-msg-del-btn" onclick="startDeleteJobMessage(${jobId}, ${msgId})">DEL</button>`;
}

function startDeleteJobMessage(jobId, msgId, event) {
    event?.preventDefault?.();
    event?.stopPropagation?.();
    const selector = `.job-msg[data-msg-id="${msgId}"]`;
    const msgEl = document.querySelector(selector);
    const actions = msgEl?.querySelector('.job-msg-actions');
    if (!actions) return;

    document.querySelectorAll('.job-msg-actions.confirming').forEach((el) => {
        const parent = el.closest('.job-msg');
        const priorId = Number(parent?.dataset.msgId || NaN);
        if (Number.isFinite(priorId) && priorId !== Number(msgId)) {
            _clearJobMsgDeleteTimer(jobId, priorId);
            _renderJobMsgDeleteDefault(el, jobId, priorId);
        }
    });

    actions.classList.add('confirming');
    actions.innerHTML = `
        <span class="job-msg-delete-label">Delete?</span>
        <button class="job-msg-confirm-yes" onclick="confirmDeleteJobMessage(${jobId}, ${msgId})">Yes</button>
        <button class="job-msg-confirm-no" onclick="cancelDeleteJobMessage(${jobId}, ${msgId})">No</button>
    `;
    _clearJobMsgDeleteTimer(jobId, msgId);
    const key = `${jobId}:${msgId}`;
    _jobMsgDeleteTimers.set(key, setTimeout(() => {
        cancelDeleteJobMessage(jobId, msgId);
    }, 4000));
}

async function confirmDeleteJobMessage(jobId, msgId, event) {
    event?.preventDefault?.();
    event?.stopPropagation?.();
    _clearJobMsgDeleteTimer(jobId, msgId);
    try {
        const resp = await Busy.wait('Deleting message…', board.request(`/${jobId}/messages/${msgId}`, 'DELETE'));
        if (!resp.ok) throw resp;
        const msgEl = document.querySelector(`.job-msg[data-msg-id="${msgId}"]`);
        _animateRemoveJobMessage(msgEl);
    } catch (err) {
        cancelDeleteJobMessage(jobId, msgId);
        jobFailed(err, 'The message was not deleted. Please try again.');
    }
}

function cancelDeleteJobMessage(jobId, msgId, event) {
    event?.preventDefault?.();
    event?.stopPropagation?.();
    _clearJobMsgDeleteTimer(jobId, msgId);
    const msgEl = document.querySelector(`.job-msg[data-msg-id="${msgId}"]`);
    const actions = msgEl?.querySelector('.job-msg-actions');
    _renderJobMsgDeleteDefault(actions, jobId, msgId);
}

// ---------------------------------------------------------------------------
// Append job message to conversation
// ---------------------------------------------------------------------------

const jobText = text => board.channel ? window.Shared.safeText(window.renderMarkdown(text)) : window.renderMarkdown(text);

function appendJobMessage(msg) {
    const container = document.getElementById('jobs-conv-messages');
    if (!container || msg?.deleted) return;
    container.querySelector('.jobs-empty')?.remove();  // “No messages yet”

    const div = document.createElement('div');
    div.className = 'job-msg' + (msg.type === 'suggestion' ? ' job-suggestion' : msg.type === 'result' ? ' job-result' : '');
    div.dataset.msgId = String(msg.id ?? '');
    const senderColor = window.getColor(msg.sender.split('/').pop());
    const msgId = Number(msg.id);
    const canDelete = Number.isFinite(msgId);
    const deleteActionHtml = canDelete
        ? `<div class="job-msg-actions"><button class="job-msg-del-btn" onclick="startDeleteJobMessage(${board.openId}, ${msgId})">DEL</button></div>`
        : '';

    if (msg.type === 'suggestion') {
        const resolved = msg.resolved;
        div.innerHTML = `
            <div class="job-msg-header">
                <span class="suggestion-pill">Suggestion</span>
                <span class="job-msg-sender" style="color: ${window.readableColor(senderColor)}">${window.escapeHtml(msg.sender)}</span>
                <span class="job-msg-time">${msg.time || ''}</span>
                ${deleteActionHtml}
            </div>
            <div class="job-msg-text">${jobText(msg.text)}</div>
            <div class="suggestion-actions">${resolved
                ? `<span class="suggestion-resolved">${window.escapeHtml(resolved)}</span>`
                : `<button class="suggestion-accept" onclick="acceptSuggestion(${board.openId}, ${msg.id})">Accept</button><button class="suggestion-dismiss" onclick="dismissSuggestion(${board.openId}, ${msg.id})">Dismiss</button>`
            }</div>
        `;
    } else {
        let attHtml = '';
        if (msg.attachments && msg.attachments.length > 0) {
            attHtml = '<div class="job-msg-attachments">';
            for (const att of msg.attachments) {
                attHtml += attachmentMarkup(att);
            }
            attHtml += '</div>';
        }
        div.innerHTML = `
            <div class="job-msg-header">
                <span class="job-msg-sender" style="color: ${window.readableColor(senderColor)}">${window.escapeHtml(msg.sender)}</span>
                <span class="job-msg-time">${msg.time || ''}</span>
                ${deleteActionHtml}
            </div>
            ${msg.text ? `<div class="job-msg-text">${jobText(msg.text)}</div>` : ''}
            ${attHtml}
        `;
    }
    container.appendChild(div);
}

// ---------------------------------------------------------------------------
// Job attachments
// ---------------------------------------------------------------------------

let jobSending = false;
async function sendJobMessage() {
    if (!board.openId || jobSending) return;
    const input = document.getElementById('jobs-conv-input-text');
    const text = input.value.trim();
    if (jobUploads > 0 || (!text && jobPendingAttachments.length === 0)) return;
    const explicitTargets = _extractJobMentionTargets(text);
    const hasBroadcastMention = /@(?:all|both)\b/i.test(text);
    let outboundText = text;
    if (explicitTargets.length > 0) {
        board.replyTargets[board.openId] = explicitTargets[0];
    } else if (!hasBroadcastMention) {
        const target = _normalizeJobRecipient(board.replyTargets[board.openId]);
        if (target) {
            outboundText = text ? `@${target} ${text}` : `@${target}`;
        }
    }

    jobSending = true;
    try {
        const b = board, jobId = b.openId, written = input.value;
        const sent = new Set(jobPendingAttachments);
        const resp = await Busy.wait('Sending message…', b.request(`/${jobId}/messages`, 'POST', {
            text: outboundText,
            ...(b.shared ? { file_ids: jobPendingAttachments.map(a => a.file_id), ask: b.missing === jobId } : { sender: b.self, attachments: jobPendingAttachments, ask: b.missing === jobId }),
        }));
        if (!resp.ok) throw resp;
        if (b.missing === jobId) b.missing = null;
        if (board === b && b.openId === jobId) {
            input.value = input.value.startsWith(written) ? input.value.slice(written.length) : input.value;
            input.style.height = 'auto';
            jobPendingAttachments = jobPendingAttachments.filter(item => !sent.has(item));
            renderJobAttachments();
            updateJobReplyTargetUI();
            const open = b.jobs.find(a => a.id === jobId);
            if (open) updateJobToggles(open.status);
        } else if (b.drafts[jobId] === written) delete b.drafts[jobId];
    } catch (e) {
        jobFailed(e, 'The message was not sent. Please try again.');
    } finally {
        jobSending = false;
    }
}

async function uploadJobImage(file, jobId = board.openId) {
    if (!board.openId) return;
    const b = board;
    if (jobId !== board.openId) return `${file.name}: job changed. Please attach the file again.`;
    const status = document.getElementById('job-attachment-status');
    jobUploads++;
    document.getElementById('job-send').disabled = true;
    status.textContent = `Uploading ${file.name}…`;
    try {
        const data = await Busy.wait('Uploading file…', uploadAttachment(file, board.channel));
        if (board !== b || jobId !== board.openId) throw new Error('Job changed. Please attach the file again.');
        jobPendingAttachments.push(data);
        renderJobAttachments();
        status.textContent = '';
    } catch (error) {
        status.textContent = `${file.name}: ${error.message}`;
        return status.textContent;
    } finally {
        jobUploads--;
        document.getElementById('job-send').disabled = jobUploads > 0;
    }
}

function renderJobAttachments() {
    const container = document.getElementById('job-attachments');
    if (!container) return;
    container.innerHTML = '';
    jobPendingAttachments.forEach((att, i) => {
        container.appendChild(createAttachmentPreview(att, () => removeJobAttachment(i)));
    });
}

function removeJobAttachment(index) {
    jobPendingAttachments.splice(index, 1);
    renderJobAttachments();
}

function clearJobAttachments() {
    jobPendingAttachments = [];
    const container = document.getElementById('job-attachments');
    if (container) container.innerHTML = '';
}

// ---------------------------------------------------------------------------
// Job title editing and status toggles
// ---------------------------------------------------------------------------

/** The title and state of the open job, also when somebody else changes them. */
function showOpenJob(job) {
    const titleEl = document.getElementById('jobs-conv-title');
    if (!titleEl.querySelector('input')) titleEl.textContent = job.title;
    titleEl.onclick = () => startEditJobTitle(job, titleEl);
    titleEl.title = 'Click to rename';
    updateJobToggles(job.status);
}

function startEditJobTitle(job, titleEl) {
    if (titleEl.querySelector('input')) return; // already editing
    const b = board;
    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'job-title-input';
    const originalTitle = job.title;
    input.value = originalTitle;
    input.maxLength = 120;
    titleEl.textContent = '';
    titleEl.appendChild(input);
    input.focus();
    input.select();

    const commit = async () => {
        const newTitle = input.value.trim();
        if (newTitle && newTitle !== originalTitle) {
            try {
                const resp = await Busy.wait('Updating job…', b.request(`/${job.id}`, 'PATCH', { title: newTitle, ...(b.shared ? { expected_title: originalTitle } : {}) }));
                if (!resp.ok) throw resp;
                job.title = newTitle;
            } catch (e) {
                jobFailed(e, 'The title was not changed. Please try again.');
                if (e.status === 412 && titleEl.contains(input)) {
                    input.readOnly = true;
                    input.addEventListener('blur', () => {
                        if (titleEl.contains(input)) titleEl.textContent = b.jobs.find(j => j.id === job.id)?.title ?? originalTitle;
                    }, { once: true });
                    input.focus();
                    input.select();
                    return;
                }
            }
        }
        if (!titleEl.contains(input)) return;  // another job is open now
        input.remove();
        showOpenJob(b.jobs.find(j => j.id === job.id) || job);
    };

    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); input.blur(); }
        if (e.key === 'Escape') { input.value = originalTitle; input.blur(); }
    });
    input.addEventListener('blur', commit, { once: true });
}

const jobsMoving = new WeakSet();  // jobs whose status change is on its way
async function toggleJobStatus(status) {
    if (!board.openId) return;
    const job = board.jobs.find(a => a.id === board.openId);
    if (!job || jobsMoving.has(job)) return;  // a second click while the first is on its way changes nothing
    jobsMoving.add(job);
    try {
        const resp = await Busy.wait('Updating job…', board.request(`/${board.openId}`, 'PATCH', { status }));
        if (!resp.ok) throw resp;
        job.status = status;
        if (status === 'archived' && board.channel) jobsBack();  // a removed job of a shared channel is gone from the board
        else updateJobToggles(status);
        renderJobsList();
    } catch (e) {
        jobFailed(e, 'Could not move the job. Please try again.');
    } finally {
        jobsMoving.delete(job);
    }
}

/** Where the open job stands, as text, and beside it what a click does. The two never look alike. */
function updateJobToggles(status) {
    const row = document.getElementById('job-state-row');
    if (!row) return;
    queueMicrotask(() => window.JobCopy?.follow());
    const ready = !!board.jobs.find(a => a.id === board.openId)?.ready && status === 'done';
    showNextStep(status);
    const key = `${status}|${ready}|${board.channel || ''}`;
    if (row.dataset.key === key) return;
    row.dataset.key = key;
    row.dataset.status = status;
    const state = document.createElement('span');
    state.className = 'job-state ' + (ready ? 'ready' : status);
    state.textContent = ready ? 'Ready to check' : { open: 'To do', done: 'Active', archived: 'Closed' }[status] || '';
    const close = board.channel ? 'Remove job' : 'Close job';
    const moves = ready ? [['archived', close]] : { open: [['done', 'Make active'], ['archived', close]], done: [['open', 'Move to To do'], ['archived', close]], archived: [['done', 'Open again']] }[status] || [];
    const now = () => board.jobs.find(a => a.id === board.openId), own = [], held = row.contains(document.activeElement);
    if (!board.channel || status !== 'archived') own.push(jobButton('Rename…', () => startEditJobTitle(now(), document.getElementById('jobs-conv-title'))));
    if (!board.channel && status !== 'archived') own.push(Object.assign(jobButton('Work in a separate copy…', () => window.JobCopy?.start()), { id: 'job-copy-start', hidden: true }));
    if (!board.channel && status === 'archived') own.push(jobButton('Delete…', () => { const id = board.openId; askDeleteJobs([id], () => deleteJob(id)); }));
    row.replaceChildren(state, ...moves.map(([to, text]) => jobButton(text, () => toggleJobStatus(to), 'job-move-to ' + (ready ? 'review-main' : 'review-plain'))), ...own);
    if (held) row.querySelector('button')?.focus({ preventScroll: true });
}

function jobButton(text, act, cls = 'review-plain') {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = cls;
    button.textContent = text;
    button.onclick = act;
    return button;
}

/** What agents wrote in a job: then somebody has begun. */
const agentMessages = job => (job.messages || []).filter(m => !m.deleted && (board.channel ? m.kind === 'agent' : getSenderClass(String(m.sender)) === 'agent'));

/** One line in an own job that says what happens next, with the one button that does it. */
function showNextStep(status) {
    const box = document.getElementById('job-next'), job = board.jobs.find(a => a.id === board.openId);
    if (!box) return;
    const label = n => window.agentConfig[n]?.label || n, team = board.channel, names = list => list.map(label).join(' and ');
    let text = '', act = null;
    if (job && status !== 'archived') {
        const finished = job.finished || [], asked = job.asked || [], working = asked.filter(n => !finished.includes(n));
        const live = team ? teamAgents() : window.Recipients?.running() || [], target = live.includes(board.replyTargets[job.id]) ? board.replyTargets[job.id] : live[0];
        if (board.missing === job.id) {
            text = 'Write below what is missing, then press Send.';
            act = jobButton('Cancel', () => { board.missing = null; showNextStep(status); });
        } else if (job.ready) {
            text = `${names(finished)} ${finished.length > 1 ? 'say' : 'says'} this is finished. Please check it.`;
            act = jobButton('Not finished…', () => {
                board.missing = job.id;
                const to = finished.findLast(n => live.includes(n));
                if (to) board.replyTargets[job.id] = to;
                updateJobReplyTargetUI();
                showNextStep(status);
                document.getElementById('jobs-conv-input-text').focus();
            });
        } else if (finished.length) text = `${names(finished)} finished. ${names(working)} still ${working.length > 1 ? 'work' : 'works'} on it.`;
        else if (asked.length) text = `${names(asked)} ${asked.length > 1 ? 'were' : 'was'} asked to work on this. You can write here at any time.`;
        else if (agentMessages(job).length) text = 'Read the latest message. Then write what you need, or close the job.';
        else if (!live.length) text = team ? 'No agent can be asked here. Open Members to add one or to ask for permission.' : 'No agent is running. Start one from the WingsDesk menu at the top.';
        else {
            text = 'Nobody has started yet.';
            act = jobButton(`Ask ${label(target)} to start`, () => askToStart(job.id, target), 'review-main');
        }
    }
    if (job) hintInJob(job);
    const key = JSON.stringify([text, act?.textContent, job?.id]);
    if (box.dataset.key === key) return;
    box.dataset.key = key;
    box.hidden = !text;
    const words = document.createElement('span');
    words.textContent = text;
    box.replaceChildren(words, ...(act ? [act] : []));
}

/** The empty message box says what to write, and who reads it. */
function hintInJob(job) {
    const chosen = board.replyTargets[job.id], input = document.getElementById('jobs-conv-input-text');
    const begun = (job.messages || []).some(m => !m.deleted);
    input.placeholder = board.missing === job.id ? 'What is missing?' : !chosen ? 'Write a note…' : begun ? 'Is this job finished?' : 'What should be done?';
}

/** The agents this person can ask in the open team channel, as owner/agent. */
const teamAgents = () => window.Shared.usable(board.channel).map(a => window.Shared.agentName(a, board.channel));
/** From the list of a team's jobs: the job opens, where everybody reads the question and the answer. */
async function askInTeamJob(job, begun) {
    await openJobConversation(job.id);
    if (board.openId !== job.id) return;
    const live = teamAgents(), to = (job.asked || []).find(n => live.includes(n)) || live[0];
    if (!to) return showToast('No agent can be asked here. Open Members to add one or to ask for permission.', 'error');
    if (!begun) return live.length === 1 ? askToStart(job.id, to) : undefined;  // with several, the job names one and lets you choose
    board.replyTargets[job.id] = to;
    updateJobReplyTargetUI();
    const input = document.getElementById('jobs-conv-input-text');
    if (!input.value) input.value = 'What is the status?';
    input.focus();
}

async function askToStart(id, agent) {
    const b = board;
    if (jobSending) return;
    jobSending = true;
    b.replyTargets[id] = agent;
    updateJobReplyTargetUI();
    try {
        const resp = await Busy.wait('Sending message…', b.request(`/${id}/messages`, 'POST', { text: `@${agent} Please start this job.`, sender: b.self, ask: true }));
        if (!resp.ok) throw resp;
    } catch (e) {
        jobFailed(e, 'The agent was not asked. Please try again.');
    } finally {
        jobSending = false;
    }
}

// ---------------------------------------------------------------------------
// Create job
// ---------------------------------------------------------------------------

function saveNewJob() {
    const form = document.querySelector('#jobs-list .job-create-form');
    if (!form) return;
    const title = form.querySelector('.job-create-title').value;
    const body = form.querySelector('.job-create-body').value;
    if (title.trim() || body.trim()) board.newJobs.set(form.dataset.channel, { title, body });
    form.remove();
}

function showCreateJob() {
    if (window.Shared?.status(activeChannel) === 'removed') {
        showToast('You no longer have access to this channel.', 'error');
        return;
    }
    const list = document.getElementById('jobs-list');
    if (!list) return;
    // Right after a start the jobs of a shared channel are still on their way: the form opens when they are here (syncBoard).
    board.newWanted = !!board.channel && !board.loaded;
    if (board.newWanted) return;
    // Remove existing form if any
    const existing = list.querySelector('.job-create-form');
    if (existing) { saveNewJob(); return; }

    const form = document.createElement('div');
    form.className = 'job-create-form';
    form.dataset.channel = window.activeChannel;
    form.innerHTML = `
        <input type="text" placeholder="Job title" class="job-create-title" maxlength="120" autofocus>
        <textarea placeholder="Description (optional)" class="job-create-body" maxlength="1000" rows="2"></textarea>
        <div class="job-create-actions">
            <button class="cancel-btn" onclick="this.closest('.job-create-form').remove()">Cancel</button>
            <button class="create-btn" onclick="submitCreateJob(this)">Create</button>
        </div>
    `;
    list.prepend(form);
    const titleInput = form.querySelector('.job-create-title');
    const draft = board.newJobs.get(form.dataset.channel);
    if (draft) {
        board.newJobs.delete(form.dataset.channel);
        titleInput.value = draft.title;
        form.querySelector('.job-create-body').value = draft.body;
    }
    titleInput.focus();
    // Enter in the title leads to the description. Enter there creates the job while it is empty, Ctrl+Enter always.
    // Cancel and Escape throw away what was typed. Closed in another way (+ again, another page), it is there again next time.
    titleInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            if (e.ctrlKey || e.metaKey) submitCreateJob(form.querySelector('.create-btn'));
            else form.querySelector('.job-create-body').focus();
        } else if (e.key === 'Escape') {
            form.remove();
        }
    });
    const bodyTA = form.querySelector('.job-create-body');
    bodyTA.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') form.remove();
        if (e.key === 'Enter' && !e.isComposing && (e.ctrlKey || e.metaKey || !bodyTA.value && !e.shiftKey)) {
            e.preventDefault();
            submitCreateJob(form.querySelector('.create-btn'));
        }
    });
    bodyTA.addEventListener('input', () => {
        bodyTA.style.height = 'auto';
        bodyTA.style.height = bodyTA.scrollHeight + 'px';
    });
}

async function submitCreateJob(btn) {
    const form = btn.closest('.job-create-form'), owner = board;
    if (form.dataset.channel !== window.activeChannel) return;
    const titleInput = form.querySelector('.job-create-title');
    const title = titleInput.value.trim();
    if (!title && !btn.disabled) showToast('Give the job a title first.', 'error');
    if (!title || btn.disabled) { titleInput.focus(); return; }
    const bodyInput = form.querySelector('.job-create-body');
    const jobBody = bodyInput ? bodyInput.value.trim() : '';

    btn.disabled = true;
    try {
        const resp = await Busy.wait('Updating job…', board.request('', 'POST', {
                title,
                body: jobBody,
                type: 'job',
                channel: window.activeChannel,
                created_by: window.username,
                assignee: window._lastMentionedAgent || '',
            }));
        if (!resp.ok) throw resp;
        owner.newJobs.delete(form.dataset.channel);
        jobAt = (await resp.json().catch(() => null))?.id;
        form.remove();
        goToJob();
    } catch (e) {
        btn.disabled = false;
        jobFailed(e, 'The job was not created. Please try again.');
    }
}

// ---------------------------------------------------------------------------
// Navigation
// ---------------------------------------------------------------------------

function jobsBack() {
    showJobsListView(renderJobsList);
}

// ---------------------------------------------------------------------------
// Job WS event handler
// ---------------------------------------------------------------------------

function handleJobEvent(action, data, b = localBoard) {
    const here = b === board;
    let suppressListRender = false;
    if (action === 'create') {
        if (!b.jobs.some(a => a.id === data.id)) b.jobs.push(data);
        if (!Object.prototype.hasOwnProperty.call(b.unread, data.id)) {
            b.unread[data.id] = 0;
        }
    } else if (action === 'update') {
        const idx = b.jobs.findIndex(a => a.id === data.id);
        if (idx >= 0) b.jobs[idx] = data;
        if (idx >= 0 && here && b.openId === data.id) showOpenJob(data);
        if (!Object.prototype.hasOwnProperty.call(b.unread, data.id)) {
            b.unread[data.id] = 0;
        }
        suppressListRender = _shouldSuppressJobUpdateRender(data);
    } else if (action === 'message') {
        // data = { job_id, message }
        const job = b.jobs.find(a => a.id === data.job_id);
        if (job) {
            if (!job.messages) job.messages = [];
            if (!job.messages.some(m => m.id === data.message.id)) job.messages.push(data.message);  // an update just before may hold it already
        }
        const panel = document.getElementById('jobs-panel');
        const convView = document.getElementById('jobs-conversation-view');
        const isViewingThis = here && Boolean(
            panel &&
            !panel.classList.contains('hidden') &&
            convView &&
            !convView.classList.contains('hidden') &&
            b.openId === data.job_id
        );
        const sender = (data.message && data.message.sender) ? String(data.message.sender) : '';
        const isSelfMessage = (data.message.kind || 'person') !== 'agent' && sender.toLowerCase() === b.self.toLowerCase();
        const msgType = data.message.type || 'chat';
        if (!isSelfMessage) {
            const normalized = _normalizeJobRecipient(sender);
            // Who wrote last answers next, as when the job is opened again. Not if the person chose somebody else or is writing.
            const chosen = b.replyTargets[data.job_id], writing = isViewingThis && document.getElementById('jobs-conv-input-text')?.value;
            if (normalized && (chosen || chosen === undefined && !writing)) {
                b.replyTargets[data.job_id] = normalized;
                if (isViewingThis) updateJobReplyTargetUI();
            }
        }

        // Play notification sound for new job messages from others (matching channel behavior)
        if (window.soundEnabled && !document.hasFocus() && msgType === 'chat' && !isSelfMessage && sender) {
            window.playNotificationSound(sender);
        }

        // If we're viewing this job, append the message. Otherwise count unread.
        if (isViewingThis) {
            appendJobMessage(data.message);
            if (job) showNextStep(job.status);
            const container = document.getElementById('jobs-conv-messages');
            if (container) container.scrollTop = container.scrollHeight;
            markJobRead(data.job_id);
        } else if (!isSelfMessage) {
            b.unread[data.job_id] = (b.unread[data.job_id] || 0) + 1;
            // Play soft pluck for chat messages in other job threads
            if (window.soundEnabled && document.hasFocus() && msgType === 'chat' && window.playCrossChannelSound) {
                window.playCrossChannelSound();
            }
        }
    } else if (action === 'message_delete') {
        // data = { job_id, message_id }
        const job = b.jobs.find(a => a.id === data.job_id);
        if (job && Array.isArray(job.messages)) {
            const hit = job.messages.find(m => Number(m.id) === Number(data.message_id));
            if (hit) {
                hit.deleted = true;
                hit.text = '';
                hit.attachments = [];
            }
        }
        const panel = document.getElementById('jobs-panel');
        const convView = document.getElementById('jobs-conversation-view');
        const isViewingThis = here && Boolean(
            panel &&
            !panel.classList.contains('hidden') &&
            convView &&
            !convView.classList.contains('hidden') &&
            b.openId === data.job_id
        );
        if (isViewingThis) {
            const msgEl = document.querySelector(`.job-msg[data-msg-id="${data.message_id}"]`);
            _animateRemoveJobMessage(msgEl);
            markJobRead(data.job_id);
        }
    } else if (action === 'delete') {
        b.jobs = b.jobs.filter(a => a.id !== data.id);
        delete b.unread[data.id];
        // Remove breadcrumb from timeline and fix stale group wrappers
        if (!b.channel) everywhere('.job-breadcrumb').forEach(el => {
            const link = el.querySelector('.job-breadcrumb-link');
            if (link) {
                const onclick = link.getAttribute('onclick') || '';
                if (onclick.includes(`openJobFromBreadcrumb(${data.id})`)) {
                    const group = el.closest('.job-group');
                    el.remove();
                    if (group) _repairJobGroup(group);
                }
            }
        });
        if (here && b.openId === data.id) {
            showJobsListView();
        }
        delete b.drafts[data.id];
    }
    if (b === localBoard && action !== 'message') refreshJobMessages();
    if (here) window.SideLists?.draw();
    if (!here) {
        if (b === localBoard) window.refreshAllJobs();
        return;
    }
    updateJobsBadge();
    // Re-render list if visible
    const panel = document.getElementById('jobs-panel');
    if (panel && !panel.classList.contains('hidden') && !b.openId) {
        if (_jobViewSwitching) return;
        if (action === 'delete' && archiveDeleteBatchIds && archiveDeleteBatchIds.has(Number(data.id))) {
            return;
        }
        if (suppressListRender) return;
        renderJobsList();
    }
}

// ---------------------------------------------------------------------------
// Convert-to-Job Lightbox
// ---------------------------------------------------------------------------

function showConvertToJobModal(msgId) {
    const msgEl = messageRow(msgId);
    if (!msgEl) return;
    const rawText = msgEl.dataset.rawText || '';
    const msgSender = msgEl.querySelector('.msg-sender')?.textContent || window.username;
    if (board.channel) {  // a team's job is written by a person: the form opens with the message in it
        const first = rawText.trim().split('\n')[0].replace(/[#*`>_]/g, '').trim();
        const draft = { title: first.slice(0, 120), body: rawText.trim().slice(0, 1000) };
        if (document.getElementById('jobs-panel').classList.contains('hidden')) toggleJobsPanel();
        if (board.openId) showJobsListView();
        document.querySelector('#jobs-list .job-create-form')?.remove();
        board.newJobs.set(window.activeChannel, draft);
        return showCreateJob();
    }

    let modal = document.getElementById('convert-job-modal');
    if (!modal) {
        modal = document.createElement('div');
        modal.id = 'convert-job-modal';
        modal.className = 'convert-job-modal hidden';
        modal.innerHTML = `
            <div class="convert-job-dialog">
                <h3 class="convert-job-title">Convert to Job</h3>
                <p class="convert-job-subtitle">An agent will write a job proposal for you to accept</p>
                <div class="convert-job-preview"></div>
                <label class="convert-job-label">Ask agent to write proposal</label>
                <select class="convert-job-agent"></select>
                <div class="convert-job-actions">
                    <button class="convert-job-cancel">Cancel</button>
                    <button class="convert-job-confirm">Convert</button>
                </div>
            </div>`;
        modal.addEventListener('click', (e) => {
            if (e.target === modal) closeConvertJobModal();
        });
        document.body.appendChild(modal);
    }

    // Store raw text on modal for the confirm handler
    modal.dataset.rawText = rawText;
    modal.dataset.sourceMsgId = String(msgId);

    // Populate message preview
    const previewEl = modal.querySelector('.convert-job-preview');
    previewEl.innerHTML = window.renderMarkdown(rawText.substring(0, 500));

    // Populate agent picker — only agents, not humans
    const selectEl = modal.querySelector('.convert-job-agent');
    selectEl.innerHTML = '';
    const agents = window.Shared?.agentsIn() || Object.keys(window.agentConfig);
    const defaultAgent = agents.includes(msgSender) ? msgSender : agents[0];
    for (const name of agents) {
        const opt = document.createElement('option');
        opt.value = name;
        const cfg = window.agentConfig[name];
        opt.textContent = cfg?.label || name;
        if (name === defaultAgent) opt.selected = true;
        selectEl.appendChild(opt);
    }

    // Wire buttons (clone to remove old listeners)
    const cancelBtn = modal.querySelector('.convert-job-cancel');
    const confirmBtn = modal.querySelector('.convert-job-confirm');
    const newCancel = cancelBtn.cloneNode(true);
    cancelBtn.parentNode.replaceChild(newCancel, cancelBtn);
    const newConfirm = confirmBtn.cloneNode(true);
    confirmBtn.parentNode.replaceChild(newConfirm, confirmBtn);

    newCancel.addEventListener('click', closeConvertJobModal);
    newConfirm.addEventListener('click', _doConvertToJob);

    modal.classList.remove('hidden');
    requestAnimationFrame(() => selectEl.focus());
}

async function _doConvertToJob() {
    const modal = document.getElementById('convert-job-modal');
    if (!modal) return;
    const agent = modal.querySelector('.convert-job-agent').value;
    const rawText = modal.dataset.rawText || '';
    const sourceMsgId = parseInt(modal.dataset.sourceMsgId || '0', 10) || 0;
    if (!agent) return;

    closeConvertJobModal();

    const channel = window.activeChannel;
    const instruction = `${window.username}: Please read the following message and use chat_propose_job to propose it as a job. Write a concise title (max 80 chars) and a clear body (max 500 chars) summarizing the task:\n\n---\n${rawText.substring(0, 800)}\n---`;
    try {
        const r = await Busy.wait('Contacting agent…', fetch('/api/trigger-agent', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Session-Token': window.SESSION_TOKEN },
            body: JSON.stringify({
                agent,
                message: instruction,
                channel,
                source_msg_id: sourceMsgId,
            }),
        }));
        if (!r.ok) throw r;
    } catch (e) {
        return jobFailed(e, 'The agent was not asked. Please try again.');
    }

    // Show status message while agent drafts the job card
    const statusMsg = {
        id: Date.now(),
        sender: 'system',
        type: 'system',
        text: `Asking @${agent} to create a job card\u2026`,
        channel,
        time: new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
    };
    if (window.appendMessage) window.appendMessage(statusMsg);
}

function closeConvertJobModal() {
    const modal = document.getElementById('convert-job-modal');
    if (modal) modal.classList.add('hidden');
}

function startJobFromMessage(msgId) {
    showConvertToJobModal(msgId);
}

// ---------------------------------------------------------------------------
// Proposal accept/dismiss/request-changes
// ---------------------------------------------------------------------------

async function acceptProposal(msgId) {
    const msgEl = messageRow(msgId);
    if (!msgEl) return;
    const title = msgEl.dataset.proposalTitle;
    const body = msgEl.dataset.proposalBody;
    const proposalSender = msgEl.dataset.proposalSender;
    if (!title || msgEl.dataset.busy) return;

    msgEl.dataset.busy = '1';
    try {
        const resp = await Busy.wait('Updating job…', board.request('', 'POST', {
                title,
                body: body || '',
                type: 'job',
                channel: window.activeChannel,
                created_by: proposalSender,
                anchor_msg_id: msgId,
            }));
        if (!resp.ok) throw resp;
        const job = await resp.json();
        if (job && job.id) {
            // Update the proposal card to show "Accepted"
            const card = msgEl.querySelector('.proposal-card');
            if (card) {
                card.classList.add('proposal-resolved');
                const actions = card.querySelector('.proposal-actions');
                if (actions) actions.innerHTML = '<div class="proposal-status-resolved">Accepted</div>';
            }
            // Open the job (don't push to board.jobs — WS 'create' event handles that)
            const panel = document.getElementById('jobs-panel');
            if (panel.classList.contains('hidden')) toggleJobsPanel();
            // Small delay to let WS event populate board.jobs
            setTimeout(() => {
                openJobConversation(job.id);
                // Set reply target to the proposing agent
                if (proposalSender) {
                    board.replyTargets[job.id] = proposalSender;
                    updateJobReplyTargetUI();
                }
            }, 200);
        }
    } catch (e) {
        delete msgEl.dataset.busy;
        jobFailed(e, 'Could not accept the proposal. Please try again.');
    }
}

/** Turns a proposal into an ordinary chat message. */
async function dismissProposal(msgId) {
    const msgEl = messageRow(msgId);
    if (!msgEl || msgEl.dataset.busy) return false;
    msgEl.dataset.busy = '1';
    try {
        const resp = await Busy.wait('Updating job…', fetch(`/api/messages/${msgId}/demote`, {
            method: 'POST',
            headers: { 'X-Session-Token': window.SESSION_TOKEN },
        }));
        if (!resp.ok) throw resp;
        return true;
    } catch (e) {
        delete msgEl.dataset.busy;
        jobFailed(e, 'Could not change the proposal. Please try again.');
        return false;
    }
}

async function requestChangesProposal(msgId) {
    // Wait briefly for WS edit event to re-render the message as chat, then open a reply to it
    if (await dismissProposal(msgId)) setTimeout(() => window.startReply(msgId), 200);
}

// ---------------------------------------------------------------------------
// Breadcrumb navigation
// ---------------------------------------------------------------------------

async function openJobFromBreadcrumb(jobId) {
    const job = board.jobs.find(a => a.id === jobId);
    if (!job) return;
    const panel = document.getElementById('jobs-panel');
    if (panel.classList.contains('hidden')) {
        // Force browser to compute the hidden state BEFORE removing class
        void panel.offsetHeight;
        // Remove hidden class — transition should animate from -360 to 0
        showPage(panel, true);
        document.getElementById('jobs-toggle').classList.add('active');
        // Force reflow AFTER class change to commit the transition start
        // before openJobConversation modifies child DOM
        void panel.offsetHeight;
    }
    // Switch to conversation view for this job
    await openJobConversation(jobId);
}

// ---------------------------------------------------------------------------
// Suggestion accept/dismiss in jobs
// ---------------------------------------------------------------------------

const acceptSuggestion = (jobId, msgIndex) => resolveSuggestion(jobId, msgIndex, 'accepted');
const dismissSuggestion = (jobId, msgIndex) => resolveSuggestion(jobId, msgIndex, 'dismissed');

async function resolveSuggestion(jobId, msgIndex, resolution) {
    for (const button of document.querySelectorAll(`.job-msg[data-msg-id="${msgIndex}"] .suggestion-actions button`)) button.disabled = true;
    try {
        const resp = await Busy.wait('Updating job…', board.request(`/${jobId}/messages/${msgIndex}/resolve`, 'POST', { resolution }));
        if (!resp.ok) throw resp;
    } catch (e) {
        jobFailed(e, 'Could not answer the suggestion. Please try again.');
    }
    // Shows what the server has now, also when somebody else was first.
    if (board.openId === jobId) await loadJobMessages(jobId);
}

// ---------------------------------------------------------------------------
// Permanent delete for archived jobs
// ---------------------------------------------------------------------------

/** Asked once for one job or for several, from a button or from the bin. */
function askDeleteJobs(ids, act) {
    const jobs = board.jobs.filter(j => ids.some(id => Number(id) === j.id));
    if (!jobs.length) return;
    const one = jobs.length === 1;
    askOnce(one ? 'Delete this job?' : `Delete ${jobs.length} jobs?`, [jobs.slice(0, 5).map(j => `“${j.title}”`).join(', ') + (jobs.length > 5 ? ' and more' : ''),
        `${one ? 'The job and all messages in it are' : 'The jobs and all messages in them are'} deleted. This can’t be undone.`], 'Delete', act);
}

/** The server's own words if it gave any, such as who may delete a job. */
async function jobFailed(problem, text) {
    const data = problem instanceof Response ? await problem.json().catch(() => null) : null;
    showToast(data?.error || (typeof data?.detail === 'string' && data.detail) || text, 'error');
}

async function deleteJob(jobId) {
    const origin = board;
    try {
        const resp = await Busy.wait('Updating job…', origin.request(`/${jobId}?permanent=true`, 'DELETE'));
        if (!resp.ok) throw resp;
        origin.jobs = origin.jobs.filter(a => a.id !== jobId);
        if (board !== origin) return;
        if (origin.openId === jobId) showJobsListView();
        renderJobsList();
    } catch (e) {
        jobFailed(e, 'The job was not deleted. Please try again.');
    }
}

// ---------------------------------------------------------------------------
// Archive trash helpers
// ---------------------------------------------------------------------------

function captureJobCardTops() {
    const tops = new Map();
    document.querySelectorAll('#jobs-list .job-card').forEach((card) => {
        const id = Number(card.dataset.id);
        if (!Number.isFinite(id)) return;
        tops.set(id, card.getBoundingClientRect().top);
    });
    return tops;
}

function animateJobListReflow(prevTops) {
    if (!prevTops || prevTops.size === 0) return;
    const moved = [];
    document.querySelectorAll('#jobs-list .job-card').forEach((card) => {
        const id = Number(card.dataset.id);
        if (!prevTops.has(id)) return;
        const previous = prevTops.get(id);
        const next = card.getBoundingClientRect().top;
        const dy = previous - next;
        if (Math.abs(dy) < 1) return;
        moved.push({ card, dy });
    });
    if (moved.length === 0) return;

    // FLIP: set initial offset (no transition)
    for (const { card, dy } of moved) {
        card.style.transition = 'none';
        card.style.transform = `translateY(${dy}px)`;
    }

    // Force the browser to commit the offset before starting the transition
    void document.body.offsetHeight;

    // Use setTimeout to escape any browser D&D paint suppression logic
    setTimeout(() => {
        for (const { card } of moved) {
            card.style.transition = 'transform 260ms cubic-bezier(0.22, 1, 0.36, 1)';
            card.style.transform = 'translateY(0)';
            const cleanup = () => {
                card.style.transition = '';
                card.style.transform = '';
                card.removeEventListener('transitionend', cleanup);
            };
            card.addEventListener('transitionend', cleanup);
            // Fallback cleanup in case transitionend doesn't fire
            setTimeout(cleanup, 300);
        }
    }, 20);
}

async function deleteArchiveIds(ids, trashZone) {
    const origin = board;
    const normalizedIds = [...new Set(
        (ids || []).map(id => Number(id)).filter(id => Number.isFinite(id))
    )];
    if (normalizedIds.length === 0) return;
    const prevTops = captureJobCardTops();
    archiveDeleteBatchIds = new Set(normalizedIds);
    const itemsContainer = trashZone.closest('.jobs-group-items');
    if (itemsContainer) {
        for (const id of normalizedIds) {
            const el = itemsContainer.querySelector(`.job-card[data-id="${id}"]`);
            if (el) el.classList.add('archive-removing');
        }
    }
    trashZone.classList.add('chomping');
    const deletedIds = [];
    let problem = null;
    for (const id of normalizedIds) {
        try {
            const resp = await Busy.wait('Updating job…', origin.request(`/${id}?permanent=true`, 'DELETE'));
            if (!resp.ok) throw resp;
            deletedIds.push(id);
        } catch (err) { problem = err; }
    }
    if (problem) {
        for (const el of itemsContainer?.querySelectorAll('.archive-removing') || []) el.classList.remove('archive-removing');
        jobFailed(problem, normalizedIds.length > 1 ? 'Some jobs were not deleted. Please try again.' : 'The job was not deleted. Please try again.');
    }
    if (deletedIds.length > 0) {
        const deletedSet = new Set(deletedIds);
        origin.jobs = origin.jobs.filter(a => !deletedSet.has(Number(a.id)));
        for (const id of deletedIds) delete origin.unread[id];
        if (board === origin) {
            renderJobsList();
            animateJobListReflow(prevTops);
            updateJobsBadge();
        }
    }
    setTimeout(() => { trashZone.classList.remove('chomping'); }, 500);
    setTimeout(() => { archiveDeleteBatchIds = null; }, 1200);
}

function updateArchiveTrashHint(container) {
    const trash = container.querySelector('.archive-trash-zone');
    if (!trash) return;
    const count = container.querySelectorAll('.archive-selected').length;
    const hint = trash.querySelector('.archive-trash-hint');
    if (count > 0) {
        trash.classList.add('has-selection');
        hint.textContent = `Delete ${count} selected`;
    } else {
        trash.classList.remove('has-selection');
        hint.textContent = 'Drag here to delete';
    }
}

// ---------------------------------------------------------------------------
// Unread badge helpers
// ---------------------------------------------------------------------------

function syncJobUnreadCache() {
    const validIds = new Set((board.jobs || []).map(a => Number(a.id)));
    for (const id of validIds) {
        if (!Object.prototype.hasOwnProperty.call(board.unread, id)) {
            board.unread[id] = 0;
        }
    }
    for (const key of Object.keys(board.unread)) {
        const id = Number(key);
        if (!validIds.has(id)) {
            delete board.unread[key];
        }
    }
}

function updateJobsBadge() {
    window.SideLists?.draw();
    const badge = document.getElementById('jobs-badge');
    if (!badge) return;
    let total = 0;
    for (const count of Object.values(board.unread)) {
        total += Number(count || 0);
    }
    for (const job of board.jobs) if (job.ready && !board.unread[job.id]) total++;  // read, but still waiting for you
    badge.textContent = total > 99 ? '99+' : String(total);
    badge.classList.toggle('hidden', total === 0);
}

function markJobRead(jobId) {
    if (jobId == null) return;
    board.unread[jobId] = 0;
    updateJobsBadge();
}

// ---------------------------------------------------------------------------
// Job @mention autocomplete
// ---------------------------------------------------------------------------

function setupJobMentions() {
    const input = document.getElementById('jobs-conv-input-text');
    if (!input) return;

    input.addEventListener('input', updateJobMentionMenu);
    input.addEventListener('keydown', (e) => {
        if (jobMentionVisible) {
            const menu = document.getElementById('job-mention-menu');
            const items = menu.querySelectorAll('.mention-item');
            if (e.key === 'ArrowUp') {
                e.preventDefault();
                jobMentionIndex = (jobMentionIndex - 1 + items.length) % items.length;
                items.forEach((el, i) => el.classList.toggle('active', i === jobMentionIndex));
                return;
            }
            if (e.key === 'ArrowDown') {
                e.preventDefault();
                jobMentionIndex = (jobMentionIndex + 1) % items.length;
                items.forEach((el, i) => el.classList.toggle('active', i === jobMentionIndex));
                return;
            }
            if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
                e.preventDefault();
                const active = items[jobMentionIndex];
                if (active) selectJobMention(active.dataset.name);
                return;
            }
            if (e.key === 'Escape') {
                menu.classList.add('hidden');
                jobMentionVisible = false;
                return;
            }
        }
        // Note: Enter-to-send is handled by setupJobsInput() — don't duplicate here
    });
}

function updateJobMentionMenu() {
    const menu = document.getElementById('job-mention-menu');
    const input = document.getElementById('jobs-conv-input-text');
    const text = input.value;
    const cursor = input.selectionStart;

    let atPos = -1;
    for (let i = cursor - 1; i >= 0; i--) {
        if (text[i] === '@') { atPos = i; break; }
        if (!/[\w\-\s]/.test(text[i])) break;
        if (cursor - i > 30) break;
    }

    if (atPos < 0 || (atPos > 0 && /\w/.test(text[atPos - 1]))) {
        menu.classList.add('hidden');
        jobMentionVisible = false;
        return;
    }

    const query = text.slice(atPos + 1, cursor).toLowerCase();
    jobMentionStart = atPos;

    const candidates = window.getMentionCandidates();
    const matches = candidates.filter(c =>
        c.name.toLowerCase().includes(query) || c.label.toLowerCase().includes(query)
    );

    if (matches.length === 0) {
        menu.classList.add('hidden');
        jobMentionVisible = false;
        return;
    }

    menu.innerHTML = '';
    jobMentionIndex = jobMentionVisible ? Math.min(jobMentionIndex, matches.length - 1) : 0;

    matches.forEach((item, i) => {
        const row = document.createElement('div');
        row.className = 'mention-item' + (i === jobMentionIndex ? ' active' : '');
        row.dataset.name = item.name;
        row.innerHTML = `<span class="mention-dot" style="background: ${item.color}"></span><span class="mention-name">${window.escapeHtml(item.label)}</span>`;
        row.addEventListener('mousedown', (e) => {
            e.preventDefault();
            selectJobMention(item.name);
        });
        row.addEventListener('mouseenter', () => {
            jobMentionIndex = i;
            menu.querySelectorAll('.mention-item').forEach((el, j) => el.classList.toggle('active', j === i));
        });
        menu.appendChild(row);
    });

    menu.classList.remove('hidden');
    jobMentionVisible = true;
}

function selectJobMention(name) {
    const input = document.getElementById('jobs-conv-input-text');
    window._lastMentionedAgent = name; // track for future job creation
    const text = input.value;
    const cursor = input.selectionStart;
    const before = text.slice(0, jobMentionStart);
    const after = text.slice(cursor);
    const mention = `@${name} `;
    input.value = before + mention + after;
    const newPos = jobMentionStart + mention.length;
    input.setSelectionRange(newPos, newPos);
    input.focus();
    document.getElementById('job-mention-menu').classList.add('hidden');
    jobMentionVisible = false;
}

// ---------------------------------------------------------------------------
// Hub subscriptions -- handle job WebSocket events
// ---------------------------------------------------------------------------

const boardWarnings = new Set();
window.warnDamagedBoard = function (damaged, channel = '') {
    if (!Array.isArray(damaged)) return;
    const names = ['jobs', 'rules'].filter(name => damaged.includes(name) && !boardWarnings.has(channel + '/' + name));
    if (!names.length) return;
    names.forEach(name => boardWarnings.add(channel + '/' + name));
    const where = channel ? 'The host saved a backup.' : 'A copy of the damaged file is kept. To get the old ones back: Help → Repair WingsDesk… → Go back.';
    showToast('Could not load ' + names.join(' or ') + '. ' + where, 'error');
};

Hub.on('jobs', function (event) {
    window.warnDamagedBoard(event.damaged);
    if (event.set_aside?.length && !boardWarnings.has('files')) {
        boardWarnings.add('files');
        showToast(`Could not read: ${event.set_aside.join(', ')}. WingsDesk started without it and kept the damaged file. To get it back: Help → Repair WingsDesk… → Go back.`, 'error');
    }
    localBoard.jobs = event.data || [];
    if (board !== localBoard) window.refreshAllJobs();
    if (board === localBoard) {
        syncJobUnreadCache();
        updateJobsBadge();
        renderJobsList();
    }
    // Unhide breadcrumbs that were hidden because board.jobs was empty during replay
    _unhideResolvedBreadcrumbs();
});

Hub.on('settings', () => queueMicrotask(() => {
    for (const c of localBoard.newJobs.keys()) if (!window.channelList.includes(c)) localBoard.newJobs.delete(c);
    window.followJobChannels();
}));

Hub.on('channel_renamed', function (event) {
    if (localBoard.newJobs.has(event.old_name)) {
        localBoard.newJobs.set(event.new_name, localBoard.newJobs.get(event.old_name));
        localBoard.newJobs.delete(event.old_name);
    }
    for (const job of localBoard.jobs) if ((job.channel || 'general') === event.old_name) job.channel = event.new_name;
    if (board === localBoard) queueMicrotask(renderJobsList);  // after the open channel has its new name too
});

Hub.on('job', function (event) {
    handleJobEvent(event.action, event.data);
});

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------

function _jobsInit() {
    setupJobsGrip();
    setupJobsInput();
    setupJobMentions();
    restoreJobTexts();
    addEventListener('pagehide', keepJobTexts);
}

// ---------------------------------------------------------------------------
// Window exports (for inline onclick handlers in generated HTML)
// ---------------------------------------------------------------------------

window.toggleJobsPanel = toggleJobsPanel;
(window.PageStart ||= {})['jobs-panel'] = {
    at: () => !board.openId,
    show() {
        if (document.getElementById('jobs-panel').classList.contains('hidden')) toggleJobsPanel();
        else showJobsListView(renderJobsList);
        document.getElementById('jobs-list').scrollTop = 0;
    },
};
window.showCreateJob = showCreateJob;
window.jobsBack = jobsBack;
window.toggleJobStatus = toggleJobStatus;
window.openJobConversation = openJobConversation;
window.openJobFromBreadcrumb = openJobFromBreadcrumb;
window.sendJobMessage = sendJobMessage;
window.chooseJobReplyTarget = chooseJobReplyTarget;
window.startDeleteJobMessage = startDeleteJobMessage;
window.confirmDeleteJobMessage = confirmDeleteJobMessage;
window.cancelDeleteJobMessage = cancelDeleteJobMessage;
window.startJobFromMessage = startJobFromMessage;
window.acceptProposal = acceptProposal;
window.dismissProposal = dismissProposal;
window.requestChangesProposal = requestChangesProposal;
window.acceptSuggestion = acceptSuggestion;
window.dismissSuggestion = dismissSuggestion;
window.submitCreateJob = submitCreateJob;
window.uploadJobImage = uploadJobImage;
window.removeJobAttachment = removeJobAttachment;
window.reorderJobWithinGroup = reorderJobWithinGroup;
window._collapseJobBreadcrumbs = _collapseJobBreadcrumbs;
window._joinJobLines = _joinJobLines;
window.syncJobUnreadCache = syncJobUnreadCache;
window.updateJobsBadge = updateJobsBadge;
window.renderJobsList = renderJobsList;
window.markJobRead = markJobRead;
window.handleJobEvent = handleJobEvent;
window.showBoard = showBoard;
window.syncBoard = syncBoard;
window.setAllJobs = on => {
    allJobs = on;
    if (on) window.followJobChannels(true);
    renderJobsList();
};
window.showAllJobs = () => {
    saveNewJob();
    pageButton('jobs-panel', true);
    window.setAllJobs(true);
    document.getElementById('jobs-list').scrollTop = 0;
};

window.Jobs = { init: _jobsInit };
