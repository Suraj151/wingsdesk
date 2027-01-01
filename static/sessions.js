/**
 * sessions.js -- Session orchestration UI module
 *
 * Extracted from chat.js (PR 2 of monolith breakup).
 * Depends on core.js (Hub) and store.js (Store) loaded first.
 *
 * Owns all session state, rendering, and interaction logic.
 * Subscribes to Hub for WS events and watches Store for channel changes.
 *
 * Reads from window: activeChannel, username, SESSION_TOKEN, ws,
 *                    agentConfig, escapeHtml, switchChannel
 */

// ---------------------------------------------------------------------------
// Session state (moved from chat.js globals)
// ---------------------------------------------------------------------------

let activeSession = null;
let sessionTemplates = [];
let activeSessionsByChannel = {};
const endedSessions = new Set();
let sessionNews = 0;  // an answer that was asked for before the newest event is old: ask again
let sessionIndicatorTargetChannel = null;

// ---------------------------------------------------------------------------
// Message Renderers
// ---------------------------------------------------------------------------
// Register session message renderers so appendMessage in chat.js can
// delegate to us via window._messageRenderers[msg.type](el, msg).

if (!window._messageRenderers) window._messageRenderers = {};

function _renderSessionDraftResolvedCard(label, detail = '') {
    return `
        <div class="proposal-card session-proposal-card proposal-resolved">
            <div class="proposal-header">
                <span class="proposal-pill">Session Proposal</span>
            </div>
            <div class="proposal-title">${window.escapeHtml(label)}</div>
            ${detail ? `<div class="proposal-body session-proposal-desc">${window.escapeHtml(detail)}</div>` : ''}
        </div>`;
}

window._messageRenderers['session_start'] = function (el, msg) {
    el.classList.add('system-msg', 'session-banner', 'session-banner-start');
    const goal = msg.metadata?.goal ? ` -- ${window.escapeHtml(msg.metadata.goal)}` : '';
    el.innerHTML = `<span class="session-banner-icon">&#9654;</span> <strong>${window.escapeHtml(msg.text)}</strong>${goal}`;
};

window._messageRenderers['session_end'] = function (el, msg) {
    el.classList.add('system-msg', 'session-banner', 'session-banner-end');
    const outputId = Number.isSafeInteger(msg.metadata?.output_message_id) && msg.metadata.output_message_id;
    const jumpLink = outputId ? ` <button type="button" class="session-output-link" data-card-action="scrollToSessionOutput" data-card-id="${Number(outputId)}">View result</button>` : '';
    const jobLink = outputId ? ` <button type="button" class="session-output-link" data-card-action="showConvertToJobModal" data-card-id="${Number(outputId)}">Make it a job</button>` : '';
    el.innerHTML = `<span class="session-banner-icon">&#9632;</span> <strong>${window.escapeHtml(msg.text)}</strong>${jumpLink}${jobLink}`;
};

window._messageRenderers['session_result'] = function (el, msg) {
    el.classList.add('system-msg', 'session-result-msg');
    const [title, ...text] = (msg.text || '').split('\n'), gone = !!msg.metadata?.deleted;
    el.innerHTML = `<div class="session-result-card${gone ? ' deleted' : ''}"><span class="proposal-pill">${gone ? 'Deleted session' : 'Session result'}</span><strong>${window.escapeHtml(title.replace(/:$/, ''))}</strong><div class="session-result">${renderMarkdown(text.join('\n').trim())}</div></div>`;
    if (gone) {
        el.firstChild.insertAdjacentHTML('beforeend', '<p class="session-result-gone">The channel of this session was deleted. Only this text is left.</p>');
        return;
    }
    const send = document.createElement('button');
    send.type = 'button';
    send.className = 'session-output-link';
    send.textContent = 'Send to…';
    send.onclick = () => CardSend.open('Session result', title.replace(/:$/, ''), text.join('\n').trim());
    el.firstChild.append(send);
};

window._messageRenderers['session_phase'] = function (el, msg) {
    el.classList.add('system-msg', 'session-banner', 'session-banner-phase');
    el.innerHTML = `<span class="session-banner-icon">&#9656;</span> ${window.escapeHtml(msg.text)}`;
};

window._messageRenderers['session_draft'] = function (el, msg) {
    el.classList.add('system-msg', 'session-draft-card');
    const meta = msg.metadata || {};
    const valid = meta.valid;
    const errors = meta.errors || [];
    const tmpl = meta.template || {};
    const draftId = meta.draft_id || '';
    const proposedBy = meta.proposed_by || '?';
    const revision = Number.isSafeInteger(meta.revision) ? meta.revision : 1;
    const proposedByColor = window.getColor ? window.getColor(proposedBy) : 'var(--text-dim)';

    // Check if superseded by a newer revision
    const newer = _newerDraft(draftId, revision);

    // Always store draft identity for supersession lookups
    el.dataset.draftId = draftId;
    el.dataset.draftRevision = revision;

    if (newer) {
        el.classList.add('session-draft-superseded');
        el.innerHTML = _renderSessionDraftResolvedCard('Superseded draft', `Replaced by revision ${newer}.`);
    } else if (!valid) {
        el.classList.add('session-draft-invalid');
        const errorList = errors.map(e => `<li>${window.escapeHtml(e)}</li>`).join('');
        el.innerHTML = `
            <div class="proposal-card session-proposal-card session-proposal-invalid">
                <div class="proposal-header">
                    <span class="proposal-pill">Session Proposal</span>
                    <span class="proposal-author" style="color: ${window.readableColor(proposedByColor)}">${window.escapeHtml(proposedBy)}</span>
                </div>
                <div class="proposal-title">Invalid session draft</div>
                <div class="proposal-body session-proposal-desc">This draft needs changes before it can be run or saved.</div>
                <ul class="session-draft-errors">${errorList}</ul>
                <div class="proposal-actions">
                    <button class="proposal-request-changes" data-request-draft>Request Changes</button>
                    <button class="proposal-dismiss" data-card-action="dismissDraft" data-card-id="${Number(msg.id)}">Dismiss</button>
                </div>
            </div>`;
    } else {
        const phases = tmpl.phases || [];
        const phasesDetailHtml = phases.map((p, i) => {
            const parts = (p.participants || [])
                .map(r => `<span class="session-draft-phase-participant-pill">${window.escapeHtml(r)}</span>`)
                .join('');
            const promptText = p.prompt ? window.escapeHtml(p.prompt) : '';
            return `<div class="session-draft-phase-detail">
                <span class="session-draft-phase-num">${i + 1}</span>
                <div class="session-draft-phase-copy">
                    <div class="session-draft-phase-top">
                        <span class="session-draft-phase-name">${window.escapeHtml(p.name)}</span>
                        ${parts ? `<span class="session-draft-phase-participants">${parts}</span>` : ''}
                    </div>
                    ${promptText ? `<div class="session-draft-phase-prompt">${promptText}</div>` : ''}
                </div>
            </div>`;
        }).join('');
        const metaLabel = revision > 1 ? `rev ${revision}` : '';
        el.dataset.draftTemplate = JSON.stringify(tmpl);
        el.dataset.draftMsgId = msg.id;
        el.innerHTML = `
            <div class="proposal-card session-proposal-card">
                <div class="proposal-header">
                    <span class="proposal-pill">Session Proposal</span>
                    <span class="proposal-author" style="color: ${window.readableColor(proposedByColor)}">${window.escapeHtml(proposedBy)}</span>
                    ${metaLabel ? `<span class="session-draft-meta">${metaLabel}</span>` : ''}
                </div>
                <div class="proposal-title">${window.escapeHtml(tmpl.name || '?')}</div>
                ${tmpl.description ? `<div class="proposal-body session-proposal-desc">${window.escapeHtml(tmpl.description)}</div>` : ''}
                <div class="session-draft-details">
                    ${phasesDetailHtml}
                </div>
                <div class="proposal-actions">
                    <button class="proposal-accept" data-card-action="runDraft" data-card-id="${Number(msg.id)}">Run</button>
                    <button class="proposal-request-changes session-draft-btn-save" data-card-action="saveDraft" data-card-id="${Number(msg.id)}">Save Template</button>
                    <button class="proposal-request-changes" data-request-draft>Request Changes</button>
                    <button class="proposal-request-changes" data-card-action="session" data-card-id="${Number(msg.id)}">Send to…</button>
                    <button class="proposal-dismiss" data-card-action="dismissDraft" data-card-id="${Number(msg.id)}">Dismiss</button>
                </div>
            </div>`;
        // Supersede older revisions of the same draft
        if (revision > 1) {
            setTimeout(() => _supersedePreviousDrafts(draftId, revision), 0);
        }
    }
    const request = el.querySelector('[data-request-draft]');
    if (request) request.onclick = () => requestDraftChanges(draftId, proposedBy, msg.id);
};

// ---------------------------------------------------------------------------
// Session API functions
// ---------------------------------------------------------------------------

async function fetchSessionTemplates() {
    try {
        const res = await fetch('/api/sessions/templates', { headers: { 'X-Session-Token': window.SESSION_TOKEN } });
        if (res.ok) sessionTemplates = await res.json();
    } catch (e) {
        console.warn('Failed to fetch session templates', e);
    }
}

async function fetchAllActiveSessions() {
    const news = sessionNews;
    try {
        const res = await fetch('/api/sessions/active-all', { headers: { 'X-Session-Token': window.SESSION_TOKEN } });
        if (res.ok) {
            const sessions = await res.json();
            if (news !== sessionNews) return fetchAllActiveSessions();
            activeSessionsByChannel = {};
            (sessions || []).forEach(session => {
                const channel = session?.channel || 'general';
                activeSessionsByChannel[channel] = session;
            });
            for (const key of window.Shared?.keys() || []) _farSession(key);
            activeSession = activeSessionsByChannel[window.activeChannel] || null;
            updateSessionBar();
        }
    } catch (e) {
        console.warn('Failed to fetch active sessions', e);
    }
}

/** The session of a joined channel comes from its host, and only for a co-owner. */
function _farSession(key) {
    const session = window.CoOwner?.now(key)?.session;
    if (session && typeof session === 'object') activeSessionsByChannel[key] = { ...session, channel: key };
    else delete activeSessionsByChannel[key];
}

async function fetchActiveSession(channelName) {
    if (channelName === undefined) channelName = window.activeChannel;
    if (window.Shared?.is(channelName)) return;  // 'co_owner' below
    const news = sessionNews;
    try {
        const res = await fetch(`/api/sessions/active?channel=${encodeURIComponent(channelName)}`, { headers: { 'X-Session-Token': window.SESSION_TOKEN } });
        if (res.ok) {
            const data = await res.json();
            if (news !== sessionNews) return fetchActiveSession(channelName);
            if (data) activeSessionsByChannel[channelName] = data;
            else delete activeSessionsByChannel[channelName];
            if (channelName !== window.activeChannel) return;
            activeSession = data;
            updateSessionBar();
        }
    } catch (e) {
        console.warn('Failed to fetch active session', e);
    }
}

// ---------------------------------------------------------------------------
// WebSocket event handler
// ---------------------------------------------------------------------------

function handleSessionEvent(action, session) {
    if (!session) return;
    if (action === 'results') { SessionSetup.loadPast(); return; }  // one was renamed or taken out of the list
    const channel = session.channel || 'general';
    sessionNews++;

    if (action === 'create' || action === 'update') {
        if (endedSessions.has(session.id)) return;  // sent just before its end, arrived after it
        activeSessionsByChannel[channel] = session;
        if (channel === window.activeChannel) {
            activeSession = session;
        }
    } else if (action === 'complete' || action === 'interrupt') {
        endedSessions.add(session.id);
        delete activeSessionsByChannel[channel];
        if (channel === window.activeChannel) {
            activeSession = null;
        }
        SessionSetup.loadPast();
        // Highlight the output message
        if (channel === window.activeChannel && action === 'complete' && session.output_message_id) {
            highlightSessionOutput(session.output_message_id);
        }
    }
    updateSessionBar();
}

// ---------------------------------------------------------------------------
// Session bar
// ---------------------------------------------------------------------------

function updateSessionBar() {
    window.Recipients?.render();  // a session changes who an untagged message is for
    redrawSessions();
    const bar = document.getElementById('session-bar');
    if (!bar) return;
    const templateEl = bar.querySelector('.session-template');
    const phaseEl = bar.querySelector('.session-phase');
    const waitingEl = bar.querySelector('.session-waiting');
    const endBtn = document.getElementById('session-end-btn');
    const jumpBtn = document.getElementById('session-jump-btn');

    if (!activeSession) {
        const otherSessions = Object.values(activeSessionsByChannel)
            .filter(session => session && (session.channel || 'general') !== window.activeChannel);

        if (!otherSessions.length) {
            clearEndSessionConfirm();
            sessionIndicatorTargetChannel = null;
            bar.classList.add('hidden');
            bar.classList.remove('session-elsewhere');
            return;
        }

        const target = otherSessions[0];
        const extraCount = otherSessions.length - 1;
        const targetChannel = target.channel || 'general';
        const targetName = target.template_name || target.template_id || 'Session';
        const shown = name => window.Shared?.label(name) || name;
        const channelListText = otherSessions.map(session => `#${shown(session.channel || 'general')}`).join(', ');

        sessionIndicatorTargetChannel = targetChannel;
        clearEndSessionConfirm();
        bar.classList.remove('hidden');
        bar.classList.add('session-elsewhere');
        templateEl.textContent = otherSessions.length === 1
            ? `Session active in #${shown(targetChannel)}`
            : `${otherSessions.length} sessions active elsewhere`;
        phaseEl.textContent = otherSessions.length === 1
            ? targetName
            : channelListText;
        waitingEl.style.display = 'none';
        bar.querySelector('.session-help').textContent = '';
        if (jumpBtn) {
            jumpBtn.textContent = extraCount > 0
                ? `Go to #${shown(targetChannel)} (+${extraCount})`
                : `Go to #${shown(targetChannel)}`;
            jumpBtn.classList.remove('hidden');
            jumpBtn.style.display = '';
        }
        if (endBtn) endBtn.style.display = 'none';
        bar.classList.remove('session-review');
        for (const b of bar.querySelectorAll('.session-control, #session-accept-btn, #session-discuss-btn, #session-done-btn')) b.style.display = 'none';
        return;
    }

    bar.classList.remove('hidden');
    bar.classList.remove('session-elsewhere');
    sessionIndicatorTargetChannel = null;
    const s = activeSession;
    const templateName = s.template_name || s.template_id || '?';
    const phaseName = (s.phase_name || `Step ${(s.current_phase || 0) + 1}`) + (s.talk ? ` · round ${s.round || 1} of at most ${s.limit}` : '');
    const totalPhases = s.total_phases || '?';
    const phaseNum = (s.current_phase || 0) + 1;

    templateEl.textContent = templateName;
    phaseEl.textContent = `Step ${phaseNum} of ${totalPhases}: ${phaseName}`;
    if (jumpBtn) {
        jumpBtn.classList.add('hidden');
        jumpBtn.style.display = 'none';
    }
    if (endBtn) endBtn.style.display = '';

    waitingEl.textContent = SessionSetup.state(s);
    waitingEl.style.display = waitingEl.textContent ? '' : 'none';
    const paused = s.state === 'paused', pause = document.getElementById('session-pause-btn');
    pause.textContent = paused ? 'Continue' : 'Pause';
    pause.onclick = () => SessionSetup.control(paused ? 'continue' : 'pause', pause);
    const review = s.state === 'review', mine = !review && !paused && SessionSetup.isMe(s, s.current_agent);
    bar.classList.toggle('session-review', review);
    bar.querySelector('.session-help').textContent = SessionSetup.help(s);
    for (const b of bar.querySelectorAll('.session-control')) b.style.display = review ? 'none' : '';
    for (const id of ['session-accept-btn', 'session-discuss-btn']) document.getElementById(id).style.display = review ? '' : 'none';
    const done = document.getElementById('session-done-btn');
    done.style.display = mine ? '' : 'none';
    done.disabled = s.own_words == null;
    // Asking again makes sense only for an agent that did not answer.
    document.getElementById('session-ask-btn').style.display = review || paused || mine ? 'none' : '';
}

function jumpToSessionChannel() {
    if (!sessionIndicatorTargetChannel || sessionIndicatorTargetChannel === window.activeChannel) return;
    window.switchChannel(sessionIndicatorTargetChannel);
}

// ---------------------------------------------------------------------------
// Cast helpers
// ---------------------------------------------------------------------------

function _getAvailableAgents() {
    return Object.entries(window.agentConfig || {})
        .filter(([name, cfg]) => cfg.state === 'active' && (!window.Shared || Shared.isIn(name)))
        .map(([name]) => name);
}

// ---------------------------------------------------------------------------
// End session
// ---------------------------------------------------------------------------

function clearEndSessionConfirm() {
    const btn = document.getElementById('session-end-btn');
    const confirm = document.getElementById('session-end-confirm');
    if (confirm) confirm.remove();
    if (btn) {
        btn.textContent = 'End Session';
        btn.classList.remove('confirming');
    }
}

function toggleEndSessionConfirm(event) {
    event.stopPropagation();
    const btn = event.currentTarget;
    const controls = document.getElementById('session-end-controls');
    const existing = document.getElementById('session-end-confirm');
    if (existing) {
        clearEndSessionConfirm();
        return;
    }

    btn.textContent = 'End Session?';
    btn.classList.add('confirming');

    const confirmWrap = document.createElement('span');
    confirmWrap.id = 'session-end-confirm';
    confirmWrap.className = 'session-inline-confirm';
    confirmWrap.innerHTML = `
        <button class="session-inline-confirm-yes ch-confirm-yes" title="Confirm end session">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M3 8.5l3.5 3.5 6.5-7" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>
        </button>
        <button class="session-inline-confirm-no ch-confirm-no" title="Cancel">
            <svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>
        </button>
    `;
    (controls || btn.parentElement || btn).appendChild(confirmWrap);

    confirmWrap.querySelector('.session-inline-confirm-yes').onclick = async (e) => {
        e.stopPropagation();
        e.currentTarget.disabled = true;
        await endActiveSession();
    };
    confirmWrap.querySelector('.session-inline-confirm-no').onclick = (e) => {
        e.stopPropagation();
        clearEndSessionConfirm();
        btn.focus();
    };
}

async function endActiveSession() {
    if (!activeSession) return;

    const done = window.beginActivity('Ending session…'), { id, channel } = activeSession;
    try {
        const res = await (window.Shared?.is(channel) ? CoOwner.asAnswer(CoOwner.run(channel, 'session-end', { id })) : fetch(`/api/sessions/${id}/end`, {
            method: 'POST',
            headers: { 'X-Session-Token': window.SESSION_TOKEN },
        }));
        if (!res.ok) {
            const data = await res.json().catch(() => ({}));
            alert(data.error || 'Failed to end session');
        }
    } catch (e) {
        alert('Error ending session: ' + e.message);
    } finally {
        done();
        clearEndSessionConfirm();
    }
}

// ---------------------------------------------------------------------------
// Session Drafts
// ---------------------------------------------------------------------------

/** The newest revision of this draft on the page, or 0 when there is none after `revision`. */
function _newerDraft(draftId, revision) {
    let newest = 0;
    if (!draftId) return newest;
    const allDrafts = everywhere('.session-draft-card');
    for (const card of allDrafts) {
        const other = parseInt(card.dataset.draftRevision || '0');
        if (card.dataset.draftId === draftId && other > revision) newest = Math.max(newest, other);
    }
    return newest;
}

function _supersedePreviousDrafts(draftId, currentRevision) {
    if (!draftId) return;
    const allDrafts = everywhere('.session-draft-card');
    for (const card of allDrafts) {
        if (card.dataset.draftId === draftId && parseInt(card.dataset.draftRevision || '0') < currentRevision) {
            if (!card.classList.contains('session-draft-superseded')) {
                card.classList.add('session-draft-superseded');
                card.innerHTML = _renderSessionDraftResolvedCard(
                    `Superseded (rev ${card.dataset.draftRevision})`,
                    'A newer revision is now the active draft.'
                );
            }
        }
    }
}

function runDraft(msgId) {
    const el = messageRow(msgId);
    if (!el || !el.dataset.draftTemplate) return;
    const tmpl = JSON.parse(el.dataset.draftTemplate);

    SessionSetup.show({ tmpl, id: msgId });
}

async function saveDraft(msgId, btn) {
    const done = window.beginActivity('Saving template…');
    try {
        const res = await fetch('/api/sessions/save-draft', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Session-Token': window.SESSION_TOKEN },
            body: JSON.stringify({ message_id: msgId }),
        });
        if (res.ok) {
            if (btn) {
                btn.textContent = 'Saved';
                btn.disabled = true;
                btn.classList.add('saved');
            }
            fetchSessionTemplates();
        } else {
            const data = await res.json().catch(() => ({}));
            alert(data.error || 'Failed to save template');
        }
    } catch (e) {
        alert('Error: ' + e.message);
    } finally { done(); }
}

function requestDraftChanges(draftId, proposedBy, msgId) {
    const el = messageRow(msgId);
    if (!el) return;
    const actions = el.querySelector('.proposal-actions') || el.querySelector('.session-draft-actions');
    if (!actions) return;

    // Only allow one inline editor per draft card.
    const existingInputs = el.querySelectorAll('.draft-changes-input');
    if (existingInputs.length) {
        existingInputs.forEach((row, idx) => {
            if (idx > 0) row.remove();
        });
        existingInputs[0].querySelector('textarea')?.focus();
        return;
    }

    const inputRow = document.createElement('div');
    inputRow.className = 'draft-changes-input';
    inputRow.innerHTML = `
        <textarea class="draft-changes-textarea" rows="2" placeholder="What changes do you want?"></textarea>
        <div class="draft-changes-btns">
            <button class="session-draft-btn run" data-submit-draft>Send</button>
            <button class="session-draft-btn dismiss" onclick="dismissDraftChanges(this)">Cancel</button>
        </div>
    `;
    inputRow.querySelector('[data-submit-draft]').onclick = () => submitDraftChanges(draftId, proposedBy, msgId);
    actions.after(inputRow);
    const ta = inputRow.querySelector('textarea');
    ta.focus();
    ta.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            submitDraftChanges(draftId, proposedBy, msgId);
        }
        if (e.key === 'Escape') inputRow.remove();
    });
}

function submitDraftChanges(draftId, proposedBy, msgId) {
    const el = messageRow(msgId);
    if (!el) return;
    const inputRow = el.querySelector('.draft-changes-input');
    const ta = inputRow?.querySelector('textarea');
    const feedback = ta?.value?.trim();
    if (!feedback) return;

    const tmplJson = el.dataset.draftTemplate || '';
    const text = `@${proposedBy} Please revise session draft [${draftId}]: ${feedback}\n\nCurrent draft:\n\`\`\`session\n${tmplJson}\n\`\`\``;
    if (window.ws && window.ws.readyState === WebSocket.OPEN) {
        window.ws.send(JSON.stringify({
            type: 'message',
            text: text,
            sender: window.username,
            channel: window.activeChannel,
        }));
    } else {
        alert('Connection lost. Reconnect and try again.');
        return;
    }
    if (inputRow) inputRow.remove();
}

/** Dismiss a session suggestion once: while the answer is awaited the button is busy, so a double click sends one request. */
async function dismissDraft(msgId, button) {
    try {
        await Busy.run(button, 'Dismissing suggestion…', async () => {
            const res = await fetch(`/api/messages/${msgId}/demote`, {
                method: 'POST',
                headers: { 'X-Session-Token': window.SESSION_TOKEN },
            });
            if (!res.ok) alert('Failed to dismiss session proposal (HTTP ' + res.status + ')');
        });
    } catch (e) {
        console.error('Failed to demote session draft:', e);
        alert('Failed to dismiss session proposal');
    }
}

function dismissDraftChanges(btn) {
    const row = btn.closest('.draft-changes-input');
    if (row) row.remove();
}

function highlightSessionOutput(messageId) {
    const el = messageRow(messageId);
    if (el) el.classList.add('session-output');
}

function scrollToSessionOutput(messageId) {
    const el = messageRow(messageId);
    if (el) {
        scrollToMessage(messageId);
        el.classList.add('session-output');
        el.classList.add('session-output-flash');
        setTimeout(() => el.classList.remove('session-output-flash'), 2000);
    }
}

// ---------------------------------------------------------------------------
// Hub subscription -- handle session WebSocket events
// ---------------------------------------------------------------------------

Hub.on('session', function (event) {
    handleSessionEvent(event.action, event.data);
});

Hub.on('co_owner', function ({ channel }) {
    _farSession(channel);
    if (channel === window.activeChannel) {
        activeSession = activeSessionsByChannel[channel] || null;
        SessionSetup.loadPast(channel);
    }
    updateSessionBar();
});

Hub.on('message_update', function ({ message }) {
    const el = message?.type === 'session_result' && drawnRow(message.id);
    if (el) window._messageRenderers['session_result'](el, message);
});

Hub.on('channel_renamed', function (event) {
    sessionNews++;
    // Migrate session cache key so Store watcher resolves the correct session
    if (activeSessionsByChannel[event.old_name]) {
        activeSessionsByChannel[event.new_name] = activeSessionsByChannel[event.old_name];
        delete activeSessionsByChannel[event.old_name];
        activeSessionsByChannel[event.new_name].channel = event.new_name;
        updateSessionBar();
    }
    SessionSetup.loadPast();  // its results name the channel they come from
});

// ---------------------------------------------------------------------------
// Store integration -- react to channel changes
// ---------------------------------------------------------------------------

Store.watch('activeChannel', function (newChannel) {
    activeSession = activeSessionsByChannel[newChannel] || null;
    updateSessionBar();
    SessionSetup.loadPast(newChannel);
    fetchActiveSession(newChannel);
});

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------

function _sessionsInit() {
    fetchSessionTemplates();
    fetchAllActiveSessions();
    activeSession = null;
    SessionSetup.folds();
    SessionSetup.loadPast();
    updateSessionBar();
    fetchActiveSession();
}

// ---------------------------------------------------------------------------
// Window exports (for inline onclick handlers in generated HTML)
// ---------------------------------------------------------------------------

window.runDraft = runDraft;
window.saveDraft = saveDraft;
window.dismissDraft = dismissDraft;
window.dismissDraftChanges = dismissDraftChanges;
window.requestDraftChanges = requestDraftChanges;
window.submitDraftChanges = submitDraftChanges;
window.toggleEndSessionConfirm = toggleEndSessionConfirm;
window.jumpToSessionChannel = jumpToSessionChannel;

window.scrollToSessionOutput = scrollToSessionOutput;

window.fetchSessionTemplates = fetchSessionTemplates;
window.redrawSessions = () => SessionSetup.dock(Object.values(activeSessionsByChannel).filter(Boolean));
window.sessionTypes = () => sessionTemplates;
window.agentsHere = _getAvailableAgents;
window.activeSessionNow = () => activeSession;

/** After a lost connection: what started or ended meanwhile. */
function _sessionsRefresh() {
    fetchAllActiveSessions();
    SessionSetup.loadPast();
}

window.Sessions = { init: _sessionsInit, refresh: _sessionsRefresh };
