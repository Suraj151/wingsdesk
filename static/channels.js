// channels.js -- Channel tabs, switching, filtering, CRUD
// Extracted from chat.js PR 4.  Reads shared state via window.* bridges.

'use strict';

// ---------------------------------------------------------------------------
// State (local to channels)
// ---------------------------------------------------------------------------

// The same rule as wingsdesk/channel_name.py.
const CHANNEL_NAME_MOST = 100;
window.CHANNEL_NAME_MOST = CHANNEL_NAME_MOST;
window.channelNameFits = name => name.length <= CHANNEL_NAME_MOST && /^[a-z0-9][a-z0-9-]*$/.test(name);

const _channelScrollMsg = {};  // channel name -> message ID at top of viewport

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function _getTopVisibleMsgId() {
    const scroll = document.getElementById('timeline');
    const container = document.getElementById('messages');
    if (!scroll || !container) return null;
    const rect = scroll.getBoundingClientRect();
    for (const el of container.children) {
        if (el.style.display === 'none' || !el.dataset.id) continue;
        const elRect = el.getBoundingClientRect();
        if (elRect.bottom > rect.top) return el.dataset.id;
    }
    return null;
}

// ---------------------------------------------------------------------------
// Render
// ---------------------------------------------------------------------------

/** Puts the box for a name back after the list was drawn again: a rename in the place of its channel, and whoever was
 *  typing goes on typing. `typing`: whether the box had the focus before. */
function _keepNameBox(list, box, typing) {
    if (!box) return;
    const row = box.dataset.renames && list.querySelector(`[data-channel="${box.dataset.renames}"]`);
    if (row) { row.style.display = 'none'; row.after(box); }
    else if (box.dataset.renames) return;  // deleted or renamed elsewhere
    else list.appendChild(box);
    if (typing) box.querySelector('input').focus({ preventScroll: true });
}

/** A dot on a channel that isn't open when something in it waits: its jobs and sessions are listed only while it is open. */
function _showNeeds(row, name) {
    const needs = name === window.activeChannel ? [] : [...window.jobsWaiting?.(name) || [], ...window.SessionSetup?.waits(name) ? ['Its session needs you'] : [], ...window.Reviews?.waits(name) || [], ...window.WorkspaceUse?.waits(name) || [], ...window.TerminalPair?.waits(name) || []];
    let dot = row.querySelector('.channel-needs');
    if (!needs.length) { dot?.remove(); return; }
    if (!dot) {
        dot = document.createElement('span');
        dot.className = 'channel-needs';
        dot.setAttribute('role', 'img');
        row.insertBefore(dot, row.querySelector('.channel-tab-actions, .channel-sidebar-row-actions'));
    }
    dot.title = needs.join('\n');
    dot.setAttribute('aria-label', needs.join('. '));
}
function updateNeeds() {
    for (const id of ['channel-tabs', 'channel-sidebar-list']) {
        for (const row of document.getElementById(id)?.children || []) if (row.dataset.channel) _showNeeds(row, row.dataset.channel);
    }
}

/** The unread count of one tab or sidebar row, in front of its Rename and Delete buttons. */
function _showUnread(row, cls) {
    const name = row.dataset.channel;
    // The open channel counts too while a page covers its chat.
    const unread = name === window.activeChannel ? window.coveredNews || 0 : window.channelUnread[name] || 0;
    _showNeeds(row, name);
    let dot = row.querySelector('.' + cls);
    // The left panel's rows name the channel when pointed at (folded, only initials show); a top-bar tab keeps its own title.
    const titled = cls !== 'channel-unread-dot';
    if (!unread) { dot?.remove(); if (titled) row.title = '#' + (window.Shared?.label(name) ?? name); return; }
    if (!dot) {
        dot = document.createElement('span');
        dot.className = cls;
        row.insertBefore(dot, row.querySelector('.channel-tab-actions, .channel-sidebar-row-actions'));
    }
    dot.textContent = unread > 99 ? '99+' : unread;
    if (titled) row.title = `#${window.Shared?.label(name) ?? name}: ${unread} unread`;
}

/** A message arrived in another channel: only its count changes. Building every tab again cost more than the message. */
function updateUnread(name) {
    for (const [list, cls] of [['channel-tabs', 'channel-unread-dot'], ['channel-sidebar-list', 'channel-sidebar-row-unread']]) {
        const row = [...document.getElementById(list)?.children || []].find(e => e.dataset.channel === name);
        if (row) _showUnread(row, cls);
    }
    window.AllChannels?.changed();
}

/** Every channel in the order of the lists: the own ones, then those of other people. */
const _channelNames = () => [...window.channelList, ...(window.Shared?.keys() || [])];

/** One tab, as it has to look now. */
function _channelTab(name) {
    const tab = document.createElement('button');
    tab.className = 'channel-tab' + (name === window.activeChannel ? ' active' : '');
    tab.dataset.channel = name;
    tab.title = '#' + name;

    const label = document.createElement('span');
    label.className = 'channel-tab-label';
    label.textContent = '# ' + (window.Shared?.label(name) ?? name);
    tab.appendChild(label);
    window.Shared?.mark(tab, name);

    _showUnread(tab, 'channel-unread-dot');

    // Edit + delete icons for non-general tabs (visible on hover via CSS)
    if (name !== 'general' && !window.Shared?.is(name)) {
        const actions = document.createElement('span');
        actions.className = 'channel-tab-actions';

        const editBtn = document.createElement('button');
        editBtn.className = 'ch-edit-btn';
        editBtn.title = 'Rename';
        editBtn.innerHTML = '<svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M11.5 2.5l2 2L5 13H3v-2L11.5 2.5z" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>';
        editBtn.onclick = (e) => { e.stopPropagation(); showChannelRenameDialog(name); };
        actions.appendChild(editBtn);

        const delBtn = document.createElement('button');
        delBtn.className = 'ch-delete-btn';
        delBtn.title = 'Delete';
        delBtn.innerHTML = '<svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M3 4h10M6 4V3h4v1M5 4v8.5h6V4" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg>';
        delBtn.onclick = (e) => { e.stopPropagation(); deleteChannel(name); };
        actions.appendChild(delBtn);

        tab.appendChild(actions);
    }

    tab.onclick = (e) => {
        if (e.target.closest('.channel-tab-actions')) return;
        if (name === window.activeChannel) {
            // Second click on active tab -- toggle edit controls
            tab.classList.toggle('editing');
        } else {
            // Clear any editing state, switch channel
            document.querySelectorAll('.channel-tab.editing').forEach(t => t.classList.remove('editing'));
            switchChannel(name);
            if (name === window.activeChannel) writeHere();
        }
    };
    return tab;
}

/** Another channel was opened, or its draft changed: only these rows look different. Drawing every row again took longer
 *  than the switch itself with hundreds of channels. If the lists are not up to date, they are drawn as a whole. */
function redrawChannelRows(...changed) {
    const names = _channelNames(), lists = [['channel-tabs', _channelTab], ['channel-sidebar-list', _sidebarRow]].map(([id, draw]) =>
        [[...document.getElementById(id)?.children || []].filter(e => e.dataset.channel), draw]);
    if (lists.some(([rows]) => rows.length !== names.length || rows.some((row, i) => row.dataset.channel !== names[i]))) return renderChannelTabs();
    for (const [rows, draw] of lists) {
        for (const name of new Set(changed)) {
            const old = rows[names.indexOf(name)];
            if (!old) continue;
            const row = draw(name);
            row.style.display = old.style.display;  // its name is being changed in a box
            // Keep keyboard focus on an unchanged action while updating the badges before it.
            const actions = old.lastElementChild;
            if (actions?.matches('.channel-sidebar-row-actions, .channel-tab-actions') &&
                actions.contains(document.activeElement) && actions.isEqualNode(row.lastElementChild)) {
                old.className = row.className;
                old.title = row.title;
                if (row.dataset.initial !== undefined) old.dataset.initial = row.dataset.initial;
                while (old.firstChild !== actions) old.firstChild.remove();
                row.lastElementChild.remove();
                old.prepend(...row.childNodes);
            } else {
                old.replaceWith(row);
            }
        }
    }
    document.querySelectorAll('.channel-tab.editing').forEach(t => t.classList.remove('editing'));
    document.getElementById('channel-tabs').dataset.shown = window.activeChannel;
}

function renderChannelTabs() {
    window.Workspaces?.channels(_channelNames());
    const container = document.getElementById('channel-tabs');
    if (!container) return;

    // Preserve inline create input if it exists
    const existingCreate = container.querySelector('.channel-inline-create');
    const typing = existingCreate?.contains(document.activeElement);
    const scrollLeft = container.scrollLeft;
    container.innerHTML = '';

    for (const name of _channelNames()) container.appendChild(_channelTab(name));

    // The box for a name stays open
    _keepNameBox(container, existingCreate, typing);

    container.scrollLeft = scrollLeft;
    // The open channel may sit past the edge (after a reload, or when it was just created): bring it into view once.
    if (container.dataset.shown !== window.activeChannel) {
        container.dataset.shown = window.activeChannel;
        container.querySelector('.channel-tab.active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
    if (!container._wheel) {
        // The row has no visible scrollbar; a normal mouse wheel moves it.
        container._wheel = true;
        container.addEventListener('wheel', (e) => {
            if (e.deltaX || !e.deltaY || container.scrollWidth <= container.clientWidth) return;
            e.preventDefault();
            container.scrollLeft += e.deltaY;
        }, { passive: false });
    }
    renderChannelSidebar();
}

// ---------------------------------------------------------------------------
// Sidebar (Discord/Slack-style vertical list)
// ---------------------------------------------------------------------------

/** The first letter of a name, for the round buttons of the folded left panel. */
function initialOf(name) {
    return ([...String(name || '')].find(c => /[\p{L}\p{N}]/u.test(c)) || '').toUpperCase();
}
window.initialOf = initialOf;

/** One row of the sidebar, as it has to look now. */
function _sidebarRow(name) {
    const row = document.createElement('button');
    row.className = 'channel-sidebar-row' + (name === window.activeChannel ? ' active' : '');
    row.dataset.channel = name;
    row.title = '#' + name;

    const label = document.createElement('span');
    label.className = 'channel-sidebar-row-label';
    label.textContent = '# ' + (window.Shared?.label(name) ?? name);
    row.appendChild(label);
    // Shown instead of the name while the left panel is folded to icons (left-rail.js).
    row.dataset.initial = initialOf(window.Shared?.label(name) ?? name);
    window.Shared?.mark(row, name);

    _showUnread(row, 'channel-sidebar-row-unread');

    if (name !== 'general' && !window.Shared?.is(name)) {
        const actions = document.createElement('span');
        actions.className = 'channel-sidebar-row-actions';

        const editBtn = document.createElement('button');
        editBtn.title = 'Rename';
        editBtn.innerHTML = '<svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M11.5 2.5l2 2L5 13H3v-2L11.5 2.5z" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>';
        editBtn.onclick = (e) => { e.stopPropagation(); _showSidebarRenameDialog(name); };
        actions.appendChild(editBtn);

        const delBtn = document.createElement('button');
        delBtn.title = 'Delete';
        delBtn.innerHTML = '<svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M3 4h10M6 4V3h4v1M5 4v8.5h6V4" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg>';
        delBtn.onclick = (e) => { e.stopPropagation(); deleteChannel(name); };
        actions.appendChild(delBtn);

        row.appendChild(actions);
    }

    row.onclick = (e) => {
        if (e.target.closest('.channel-sidebar-row-actions')) return;
        switchChannel(name);  // also the open one: from a job or workspace it leads back to the chat
        if (name === window.activeChannel) writeHere();
    };
    return row;
}

function renderChannelSidebar() {
    const list = document.getElementById('channel-sidebar-list');
    if (!list) return;

    // Preserve inline create/rename if present
    const existingCreate = list.querySelector('.channel-inline-create');
    const typing = existingCreate?.contains(document.activeElement);
    list.innerHTML = '';

    for (const name of _channelNames()) list.appendChild(_sidebarRow(name));

    _keepNameBox(list, existingCreate, typing);
    window.AllChannels?.changed();
}

function _showSidebarRenameDialog(oldName) {
    const list = document.getElementById('channel-sidebar-list');
    if (!list) return;
    list.querySelector('.channel-inline-create')?.leave();

    const targetRow = list.querySelector(`.channel-sidebar-row[data-channel="${oldName}"]`);

    const wrapper = document.createElement('div');
    wrapper.className = 'channel-inline-create';

    const prefix = document.createElement('span');
    prefix.className = 'channel-input-prefix';
    prefix.textContent = '#';
    wrapper.appendChild(prefix);

    const input = document.createElement('input');
    input.type = 'text';
    input.maxLength = CHANNEL_NAME_MOST;
    input.value = oldName;
    wrapper.appendChild(input);

    wrapper.dataset.renames = oldName;
    const cleanup = () => {
        wrapper.remove();
        const row = list.querySelector(`.channel-sidebar-row[data-channel="${oldName}"]`);  // drawn again since, maybe
        if (row) row.style.display = '';
        if (document.activeElement === document.body) writeHere();  // the box had the keyboard
    };
    wrapper.leave = cleanup;  // another box opens instead

    const confirm = document.createElement('button');
    confirm.className = 'confirm-btn';
    confirm.innerHTML = '&#10003;';
    confirm.title = 'Rename';
    confirm.onclick = () => {
        const newName = input.value.trim().toLowerCase();
        if (newName !== oldName && !_channelNameOk(newName)) { input.focus(); return; }
        if (newName === oldName) return cleanup();
        if (!_askName({ type: 'channel_rename', old_name: oldName, new_name: newName }, wrapper, cleanup, () => input.focus())) input.focus();
    };
    wrapper.appendChild(confirm);

    const cancel = document.createElement('button');
    cancel.className = 'cancel-btn';
    cancel.innerHTML = '&#10005;';
    cancel.title = 'Cancel';
    cancel.onclick = cleanup;
    wrapper.appendChild(cancel);

    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); confirm.click(); }
        if (e.key === 'Escape' && !input.readOnly) cleanup();
    });
    input.addEventListener('input', () => {
        _cleanName(input);
    });

    if (targetRow) {
        targetRow.style.display = 'none';
        targetRow.insertAdjacentElement('afterend', wrapper);
    } else {
        list.appendChild(wrapper);
    }
    input.select();
}

// ---------------------------------------------------------------------------
// Switch / filter
// ---------------------------------------------------------------------------

// A team channel may have a badge before its first page has arrived.
let unreadTarget = null;
function showFirstUnread(channel) {
    const target = unreadTarget;
    if (!target || target.channel !== channel || channel !== window.activeChannel) return false;
    const row = messageRow(target.id);
    if (!row) return false;
    unreadTarget = null;
    cancelScrollRestore?.();
    autoScroll = false;
    toEnd = false;
    window.revealMessage?.(row);
    row.closest('.job-group:not(.expanded)')?.querySelector('.job-group-summary')?.click();
    row.scrollIntoView({ block: 'start', behavior: 'instant' });
    updateScrollAnchor();
    dayFloatRefresh();
    return true;
}

function switchChannel(name) {
    if (!closeReader()) return;
    window.HostVoice?.cancel();
    if (typeof isListening !== 'undefined' && isListening) stopVoice();
    const covered = window.coveredNews || 0;
    window.showChat?.();
    if (name === window.activeChannel) return;
    if (covered) window.channelUnread[window.activeChannel] = covered;  // came while a page covered the chat: still not seen
    // Save top-visible message ID for current channel
    // (only while reading history: someone at the bottom comes back to the newest message)
    const topId = autoScroll ? null : _getTopVisibleMsgId();
    if (topId) _channelScrollMsg[window.activeChannel] = topId;
    else delete _channelScrollMsg[window.activeChannel];
    const before = window.activeChannel;
    const firstUnread = window.ReadMarks.first(name);
    unreadTarget = firstUnread ? { channel: name, id: firstUnread } : null;
    window._setActiveChannel(name);
    window.channelUnread[name] = 0;
    window.ReadMarks.read(name);
    localStorage.setItem('wingsdesk-channel', name);
    filterMessagesByChannel();
    window.fillVisibleHistory?.();
    redrawChannelRows(before, name);
    window.Expect?.schedule();
    Store.set('activeChannel', name);
    document.querySelector('#channel-tabs .channel-tab.active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    const older = window.fetchBack?.(name, unreadTarget?.id || _channelScrollMsg[name]);
    if (!older) return placeChannel(name);
    autoScroll = false;
    const at = performance.now();
    older.then(() => { if (window.activeChannel === name && handAt < at) placeChannel(name); });  // unless moved meanwhile
}

/** Shows the opened channel where it belongs: its first unread message, the place it was left at, or its newest. */
function placeChannel(name) {
    if (unreadTarget) {
        autoScroll = false;
        if (showFirstUnread(name) || historyLoading || window.Shared?.is(name)) return;
        unreadTarget = null;
    }
    // Restore: scroll to saved message, or bottom if none saved
    const savedId = _channelScrollMsg[name];
    if (savedId) {
        const el = messageRow(savedId);
        if (el) {
            window.revealMessage?.(el);
            autoScroll = false;
            el.scrollIntoView({ block: 'start', behavior: 'instant' });
            // Rows not yet drawn have estimated heights: once they are real, the row is put there again.
            const at = performance.now();
            requestAnimationFrame(() => requestAnimationFrame(() => {
                if (window.activeChannel === name && handAt < at) el.scrollIntoView({ block: 'start', behavior: 'instant' });
            }));
            if (typeof dayFloatRefresh === 'function') dayFloatRefresh();
            return;
        }
    }
    autoScroll = true;
    window.scrollToBottom(true);
    if (typeof dayFloatRefresh === 'function') dayFloatRefresh();
}

function filterMessagesByChannel() {
    const container = document.getElementById('messages');
    if (!container) return;

    for (const el of container.children) {
        const ch = el.dataset.channel || 'general';
        el.style.display = ch === window.activeChannel ? '' : 'none';
    }
}

// ---------------------------------------------------------------------------
// Create
// ---------------------------------------------------------------------------

function showChannelCreateDialog() {
    // Route the inline create into the sidebar list when sidebar mode is on,
    // otherwise into the top-bar tabs — keeps the input visible either way.
    const inSidebar = document.body.classList.contains('channels-in-sidebar');
    const tabs = inSidebar
        ? document.getElementById('channel-sidebar-list')
        : document.getElementById('channel-tabs');
    // Remove existing inline create if any
    tabs.querySelector('.channel-inline-create')?.leave();

    // Hide the + button while creating
    const addBtn = inSidebar
        ? document.getElementById('channel-sidebar-add')
        : document.getElementById('channel-add-btn');
    if (addBtn) addBtn.style.display = 'none';

    const wrapper = document.createElement('div');
    wrapper.className = 'channel-inline-create';

    const prefix = document.createElement('span');
    prefix.className = 'channel-input-prefix';
    prefix.textContent = '#';
    wrapper.appendChild(prefix);

    const input = document.createElement('input');
    input.type = 'text';
    input.maxLength = CHANNEL_NAME_MOST;
    input.placeholder = 'channel-name';
    wrapper.appendChild(input);

    const cleanup = () => { wrapper.remove(); if (addBtn) addBtn.style.display = ''; };
    wrapper.leave = cleanup;

    const confirm = document.createElement('button');
    confirm.className = 'confirm-btn';
    confirm.innerHTML = '&#10003;';
    confirm.title = 'Create';
    const submit = () => _submitInlineCreate(input, wrapper);
    confirm.onclick = submit;
    wrapper.appendChild(confirm);

    const cancel = document.createElement('button');
    cancel.className = 'cancel-btn';
    cancel.innerHTML = '&#10005;';
    cancel.title = 'Cancel';
    cancel.onclick = cleanup;
    wrapper.appendChild(cancel);

    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); submit(); }
        if (e.key === 'Escape' && !input.readOnly) cleanup();
    });
    input.addEventListener('input', () => {
        _cleanName(input);
    });

    tabs.appendChild(wrapper);
    input.focus();
}

/** Ask the server to change the channels. Without a connection nothing would happen and nobody would say so. */
function _askServer(request, words = 'Reconnecting. Try again in a moment.') {
    const open = window.ws?.readyState === WebSocket.OPEN;
    if (open) window.ws.send(JSON.stringify(request));
    else showToast(words, 'error');
    return open;
}

let _naming = null;  // the channel name that was asked for, until the server has answered

/** Ask for a new channel or another name. The form stays, busy, until the channel is there: `there()`. When the server
 *  refuses, it says why and the form can be used again: `refused()`. A name just deleted can take a moment. */
function _askName(request, form, there, refused) {
    if (_naming || !_askServer(request)) return false;
    const name = request.new_name || request.name, buttons = [...form?.querySelectorAll('button') || []], input = form?.querySelector('input');
    const off = window.Waiting.act(buttons[0]);
    const quiet = on => { if (input) input.readOnly = on; buttons.slice(1).forEach(b => { b.disabled = on; }); };
    quiet(true);
    _naming = { name, note: null, end(ok) {
        _naming.note?.remove();
        _naming = null;
        off();
        quiet(false);
        (ok ? there : refused)?.();
    } };
    return true;
}

function _answered() { if (_naming && window.channelList.includes(_naming.name)) _naming.end(true); }

/** No name: the connection is gone, and with it the answer. */
function _refused(name) { if (_naming && (!name || name === _naming.name)) _naming.end(false); }

/** The server says why it takes longer. It stands where the other "Still working" notes stand. */
function _waits(name, words) {
    if (_naming?.name !== name || _naming.note) return;
    _naming.note = document.createElement('div');
    _naming.note.className = 'toast toast--visible app-still';
    _naming.note.setAttribute('role', 'status');
    _naming.note.textContent = words;
    (window.toastStack?.() || document.body).append(_naming.note);
}

/** What may stand in a channel name, while it is typed: “Web site” becomes web-site. */
function _cleanName(input) {
    const at = input.selectionStart, clean = text => text.toLowerCase().replace(/[\s_]/g, '-').replace(/[^a-z0-9\-]/g, '');
    const value = clean(input.value);
    if (value === input.value) return;
    const caret = clean(input.value.slice(0, at)).length;
    input.value = value;
    input.setSelectionRange(caret, caret);
}

/** Who opens a chat wants to write in it. Not on a touch screen, where the keyboard would cover the messages. */
function writeHere() {
    if (!matchMedia('(pointer: coarse)').matches) document.getElementById('input').focus({ preventScroll: true });
}

/** Say why a name is refused; the box used to do nothing at all. */
function _channelNameOk(name) {
    const problem = !window.channelNameFits(name) ? 'Use the letters a to z, numbers and hyphens. Start with a letter or number.'
        : name.startsWith('shared-') ? 'Names that start with “shared-” are kept for team channels.'
        : window.channelList.includes(name) ? 'There is already a channel called #' + name + '.' : '';
    if (problem) showToast(problem, 'error');
    return !problem;
}

function _submitInlineCreate(input, wrapper) {
    if (input.readOnly) return;
    const name = input.value.trim().toLowerCase().replace(/-+$/, '');
    if (!_channelNameOk(name)) { input.focus(); return; }
    const refused = () => { window._setPendingChannelSwitch(null); if (wrapper.isConnected) input.focus(); };
    if (!_askName({ type: 'channel_create', name }, wrapper, wrapper.leave, refused)) { input.focus(); return; }
    window._setPendingChannelSwitch(name);
}

// ---------------------------------------------------------------------------
// Rename
// ---------------------------------------------------------------------------

function showChannelRenameDialog(oldName) {
    const tabs = document.getElementById('channel-tabs');
    tabs.querySelector('.channel-inline-create')?.leave();

    // Find the tab being renamed so we can insert the input in its place
    const targetTab = tabs.querySelector(`.channel-tab[data-channel="${oldName}"]`);

    const wrapper = document.createElement('div');
    wrapper.className = 'channel-inline-create';

    const prefix = document.createElement('span');
    prefix.className = 'channel-input-prefix';
    prefix.textContent = '#';
    wrapper.appendChild(prefix);

    const input = document.createElement('input');
    input.type = 'text';
    input.maxLength = CHANNEL_NAME_MOST;
    input.value = oldName;
    wrapper.appendChild(input);

    wrapper.dataset.renames = oldName;
    const cleanup = () => {
        wrapper.remove();
        const tab = tabs.querySelector(`.channel-tab[data-channel="${oldName}"]`);  // drawn again since, maybe
        if (tab) tab.style.display = '';
        if (document.activeElement === document.body) writeHere();  // the box had the keyboard
    };
    wrapper.leave = cleanup;

    const confirm = document.createElement('button');
    confirm.className = 'confirm-btn';
    confirm.innerHTML = '&#10003;';
    confirm.title = 'Rename';
    confirm.onclick = () => {
        const newName = input.value.trim().toLowerCase();
        if (newName !== oldName && !_channelNameOk(newName)) { input.focus(); return; }
        if (newName === oldName) return cleanup();
        if (!_askName({ type: 'channel_rename', old_name: oldName, new_name: newName }, wrapper, cleanup, () => input.focus())) input.focus();
    };
    wrapper.appendChild(confirm);

    const cancel = document.createElement('button');
    cancel.className = 'cancel-btn';
    cancel.innerHTML = '&#10005;';
    cancel.title = 'Cancel';
    cancel.onclick = cleanup;
    wrapper.appendChild(cancel);

    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); confirm.click(); }
        if (e.key === 'Escape' && !input.readOnly) cleanup();
    });
    input.addEventListener('input', () => {
        _cleanName(input);
    });

    // Insert inline next to the tab, hide the original tab
    if (targetTab) {
        targetTab.style.display = 'none';
        targetTab.insertAdjacentElement('afterend', wrapper);
    } else {
        tabs.appendChild(wrapper);
    }
    input.select();
}

// ---------------------------------------------------------------------------
// Delete
// ---------------------------------------------------------------------------

/** What goes with a channel and what stays, as the server does it (channel_delete in routes/ws.py). */
function _deleteLines(name) {
    const count = (n, one, many) => n === 1 ? `Its ${one}` : `Its ${n} ${many}`, shared = !!window.Shared?.host(name);
    const jobs = localBoard.jobs.filter(j => (j.channel || 'general') === name).length;
    const rules = localRules.rules.filter(r => (r.channels ? !r.all && r.channels.length === 1 && r.channels[0] === name : r.channel === name) && r.status !== 'pending').length;
    const later = schedulesList.filter(s => (s.channel || 'general') === name).length;
    return [
        shared ? 'All its messages, jobs and rules are deleted, for every member. This can’t be undone.' : 'All its messages are deleted, with the session results in them. This can’t be undone.',
        shared && _whoHearsLater(name),
        activeSessionsByChannel[name] && 'Its running session ends without a result.',
        jobs && `${count(jobs, 'job moves', 'jobs move')} to #general.`,
        rules && `${count(rules, 'rule goes', 'rules go')} to the archive under Rules.`,
        later && `${count(later, 'scheduled message is', 'scheduled messages are')} paused and kept in #general.`,
        'Your project folders stay as they are.',
    ];
}

function _whoHearsLater(name) {
    const people = window.Shared.absent(name), more = people.length - 3;
    if (!people.length) return '';
    const who = more > 0 ? `${people.slice(0, 3).join(', ')} and ${more === 1 ? '1 other' : more + ' others'}` : people.join(', ').replace(/, ([^,]*)$/, ' and $1');
    return `Offline now: ${who}. The channel stays in their list until your computer and theirs are on the same network again, with WingsDesk open.`;
}

function deleteChannel(name) {
    if (name === 'general') return;
    askOnce(`Delete #${name}?`, _deleteLines(name), 'Delete channel', () => {
        if (_askServer({ type: 'channel_delete', name }) && window.activeChannel === name) switchChannel('general');
    });
}

// ---------------------------------------------------------------------------
// Sidebar mode toggle + resize grip
// ---------------------------------------------------------------------------

const SIDEBAR_MODE_KEY = 'wingsdesk-channel-sidebar-mode';
const SIDEBAR_WIDTH_KEY = 'wingsdesk-channel-sidebar-w';

function setChannelSidebarMode(mode, persist = true) {
    const sidebar = document.getElementById('channel-sidebar');
    if (!sidebar) return;

    const on = mode === 'sidebar', moved = on !== document.body.classList.contains('channels-in-sidebar');
    const box = moved && document.querySelector('.channel-inline-create'), name = box && box.querySelector('input').value;
    box && box.leave();
    document.body.classList.toggle('channels-in-sidebar', on);
    sidebar.classList.toggle('hidden', !on);
    if (box) queueMicrotask(() => {  // a channel name that is being typed goes along
        showChannelCreateDialog();
        document.querySelector('.channel-inline-create input').value = name;
    });

    if (persist) localStorage.setItem(SIDEBAR_MODE_KEY, mode);
    const setting = document.getElementById('setting-channel-sidebar');
    if (setting && setting.value !== mode) setting.value = mode;

    if (!on) return;
    renderChannelSidebar();
    window.SideLists?.draw();  // it isn't drawn while the panel is hidden
}

/** Approvals, Agents and Settings stand at the bottom of the left panel. While that panel is not on the screen
    (channels in the top bar, or a narrow window with a side panel open) they go to the top bar, so they can always be reached. */
function placeAppTools() {
    const tools = document.getElementById('app-tools'), side = document.getElementById('channel-sidebar');
    const place = side.checkVisibility({ visibilityProperty: true }) ? document.getElementById('side-foot') : document.querySelector('.header-right');
    if (tools.parentElement === place) return;
    const focused = tools.contains(document.activeElement) ? document.activeElement : null;
    place.prepend(tools);
    focused?.focus();
}

function setupChannelSidebarGrip() {
    const grip = document.getElementById('channel-sidebar-grip');
    const panel = document.getElementById('channel-sidebar');
    if (!grip || !panel) return;

    const show = width => {
        panel.style.setProperty('--channel-sidebar-w', width + 'px');
        panel.style.width = width + 'px';
    };
    window.DragLine.on(grip, start => {
        const rail = window.LeftRail, folded = !!rail?.folded(), width = panel.offsetWidth, style = panel.style.width, own = panel.style.getPropertyValue('--channel-sidebar-w');
        const most = Math.min(400, parseFloat(getComputedStyle(panel).maxWidth) || 400);  // less in a narrow window
        return {
            at(e) {
                const wish = width + e.clientX - start.clientX;
                // Narrower than the threshold folds the panel to icons; dragging the icons wider opens it again (left-rail.js).
                if (rail && wish < rail.SNAP) return 'rail';
                return Math.round(Math.min(Math.max(wish, 140), most));
            },
            apply(size) {
                if (size === 'rail') { if (!rail.folded()) rail.fold(true, false); return; }
                if (rail?.folded()) rail.fold(false, false);
                show(size);
            },
            done() {
                if (rail?.folded()) { rail.fold(true); return; }  // remembered folded; the width stays as it was
                rail?.fold(false);
                localStorage.setItem(SIDEBAR_WIDTH_KEY, panel.offsetWidth);
            },
            undo() {
                panel.style.width = style;
                if (own) panel.style.setProperty('--channel-sidebar-w', own); else panel.style.removeProperty('--channel-sidebar-w');
                if (rail && rail.folded() !== folded) rail.fold(folded, false);
            },
        };
    });
}

function _restoreSidebarState() {
    const savedWidth = parseInt(localStorage.getItem(SIDEBAR_WIDTH_KEY) || '', 10);
    if (savedWidth && savedWidth >= 140 && savedWidth <= 400) {
        const panel = document.getElementById('channel-sidebar');
        if (panel) {
            panel.style.setProperty('--channel-sidebar-w', savedWidth + 'px');
            panel.style.width = savedWidth + 'px';
        }
    }
    // The chosen layout, or the left panel. A window too narrow for both columns has the channels in the top bar for now.
    const narrow = matchMedia('(max-width: 760px)');
    const follow = () => setChannelSidebarMode(narrow.matches ? 'top' : localStorage.getItem(SIDEBAR_MODE_KEY) || 'sidebar', false);
    narrow.addEventListener('change', follow);
    follow();
}

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------

function _channelsInit() {
    // Also when the open channel was renamed or deleted, here or in another window.
    Store.watch('activeChannel', () => {
        _clearClearChatConfirm();
        window.Activity?.render();
        window.Reviews?.channel();
        window.Workspaces?.channel();
    });
    setupChannelSidebarGrip();
    _restoreSidebarState();
    placeAppTools();
    new ResizeObserver(() => requestAnimationFrame(placeAppTools)).observe(document.getElementById('channel-sidebar'));  // also when it is hidden
    const tabs = document.getElementById('channel-tabs');  // in a narrower window the open channel stays in sight
    new ResizeObserver(() => requestAnimationFrame(() => tabs.querySelector('.channel-tab.active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' }))).observe(tabs);

    const setting = document.getElementById('setting-channel-sidebar');
    if (setting) {
        setting.addEventListener('change', () => setChannelSidebarMode(setting.value));
    }

}

// ---------------------------------------------------------------------------
// Window exports (for inline onclick in index.html and chat.js callers)
// ---------------------------------------------------------------------------

window.showChannelCreateDialog = showChannelCreateDialog;
window.switchChannel = switchChannel;
window.filterMessagesByChannel = filterMessagesByChannel;
window.renderChannelTabs = renderChannelTabs;
window.deleteChannel = deleteChannel;
window.showChannelRenameDialog = showChannelRenameDialog;
window.renderChannelSidebar = renderChannelSidebar;
window.setChannelSidebarMode = setChannelSidebarMode;
/** Every channel, own ones first; and a rename from outside the left panel (All channels), with the same checks. */
window.channelNames = _channelNames;
function renameChannel(oldName, newName, form, done, refused) {
    newName = newName.trim().toLowerCase();
    if (newName === oldName) { done(); return true; }
    return _channelNameOk(newName) && _askName({ type: 'channel_rename', old_name: oldName, new_name: newName }, form, done, refused);
}
/** A new channel for a dialog of its own. Rejects when it could not be made; the server has said why. */
const createChannel = (name, agents) => new Promise((made, failed) => {
    if (!_askName({ type: 'channel_create', name, agents }, null, made, () => failed(new Error('The channel was not made.')))) failed(new Error('Try again in a moment.'));
});
window.Channels = { init: _channelsInit, rename: renameChannel, create: createChannel, answered: _answered, refused: _refused, waits: _waits, cleanName: _cleanName };
