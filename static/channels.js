// channels.js -- Channel tabs, switching, filtering, CRUD
// Extracted from chat.js PR 4.  Reads shared state via window.* bridges.

'use strict';

// ---------------------------------------------------------------------------
// State (local to channels)
// ---------------------------------------------------------------------------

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
    const needs = name === window.activeChannel ? [] : [...window.jobsWaiting?.(name) || [], ...window.SessionSetup?.waits(name) ? ['Its session needs you'] : []];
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
    const unread = name === window.activeChannel ? 0 : window.channelUnread[name] || 0;
    _showNeeds(row, name);
    let dot = row.querySelector('.' + cls);
    if (!unread) { dot?.remove(); return; }
    if (!dot) {
        dot = document.createElement('span');
        dot.className = cls;
        row.insertBefore(dot, row.querySelector('.channel-tab-actions, .channel-sidebar-row-actions'));
    }
    dot.textContent = unread > 99 ? '99+' : unread;
}

/** A message arrived in another channel: only its count changes. Building every tab again cost more than the message. */
function updateUnread(name) {
    for (const [list, cls] of [['channel-tabs', 'channel-unread-dot'], ['channel-sidebar-list', 'channel-sidebar-row-unread']]) {
        const row = [...document.getElementById(list)?.children || []].find(e => e.dataset.channel === name);
        if (row) _showUnread(row, cls);
    }
}

function renderChannelTabs() {
    const container = document.getElementById('channel-tabs');
    if (!container) return;

    // Preserve inline create input if it exists
    const existingCreate = container.querySelector('.channel-inline-create');
    const typing = existingCreate?.contains(document.activeElement);
    const scrollLeft = container.scrollLeft;
    container.innerHTML = '';

    for (const name of [...window.channelList, ...(window.Shared?.keys() || [])]) {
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
            }
        };

        container.appendChild(tab);
    }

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

function renderChannelSidebar() {
    const list = document.getElementById('channel-sidebar-list');
    if (!list) return;

    // Preserve inline create/rename if present
    const existingCreate = list.querySelector('.channel-inline-create');
    const typing = existingCreate?.contains(document.activeElement);
    list.innerHTML = '';

    for (const name of [...window.channelList, ...(window.Shared?.keys() || [])]) {
        const row = document.createElement('button');
        row.className = 'channel-sidebar-row' + (name === window.activeChannel ? ' active' : '');
        row.dataset.channel = name;
        row.title = '#' + name;

        const label = document.createElement('span');
        label.className = 'channel-sidebar-row-label';
        label.textContent = '# ' + (window.Shared?.label(name) ?? name);
        row.appendChild(label);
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
            delBtn.onclick = (e) => { e.stopPropagation(); _sidebarConfirmDelete(name, row, label); };
            actions.appendChild(delBtn);

            row.appendChild(actions);
        }

        row.onclick = (e) => {
            if (e.target.closest('.channel-sidebar-row-actions')) return;
            switchChannel(name);  // also the open one: from a job or workspace it leads back to the chat
        };

        list.appendChild(row);
    }

    _keepNameBox(list, existingCreate, typing);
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
    input.maxLength = 20;
    input.value = oldName;
    wrapper.appendChild(input);

    wrapper.dataset.renames = oldName;
    const cleanup = () => {
        wrapper.remove();
        const row = list.querySelector(`.channel-sidebar-row[data-channel="${oldName}"]`);  // drawn again since, maybe
        if (row) row.style.display = '';
    };
    wrapper.leave = cleanup;  // another box opens instead

    const confirm = document.createElement('button');
    confirm.className = 'confirm-btn';
    confirm.innerHTML = '&#10003;';
    confirm.title = 'Rename';
    confirm.onclick = () => {
        const newName = input.value.trim().toLowerCase();
        if (newName !== oldName && !_channelNameOk(newName)) { input.focus(); return; }
        if (newName !== oldName) {
            if (!_askServer({ type: 'channel_rename', old_name: oldName, new_name: newName })) { input.focus(); return; }
            if (window.activeChannel === oldName) {
                window.Shared?.renamed(oldName, newName);
                window._setActiveChannel(newName);
                localStorage.setItem('wingsdesk-channel', newName);
                Store.set('activeChannel', newName);
            }
        }
        cleanup();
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
        if (e.key === 'Escape') cleanup();
    });
    input.addEventListener('input', () => {
        input.value = input.value.toLowerCase().replace(/[^a-z0-9\-]/g, '');
    });

    if (targetRow) {
        targetRow.style.display = 'none';
        targetRow.insertAdjacentElement('afterend', wrapper);
    } else {
        list.appendChild(wrapper);
    }
    input.select();
}

function _sidebarConfirmDelete(name, row, label) {
    if (name === 'general' || row.classList.contains('confirm-delete')) return;
    const actions = row.querySelector('.channel-sidebar-row-actions');
    const originalText = label.textContent;
    const originalOnclick = row.onclick;

    row.classList.add('confirm-delete');
    label.textContent = _deleteQuestion(name);
    if (actions) actions.style.display = 'none';

    const confirmBar = document.createElement('span');
    confirmBar.className = 'channel-sidebar-row-actions';
    confirmBar.style.display = 'flex';

    const tickBtn = document.createElement('button');
    tickBtn.title = 'Confirm delete';
    tickBtn.setAttribute('aria-label', 'Delete the channel and all its messages');
    tickBtn.innerHTML = '<svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M3 8.5l3.5 3.5 6.5-7" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';

    const crossBtn = document.createElement('button');
    crossBtn.title = 'Cancel';
    crossBtn.innerHTML = '<svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';

    confirmBar.appendChild(tickBtn);
    confirmBar.appendChild(crossBtn);
    row.appendChild(confirmBar);

    const revert = () => {
        row.classList.remove('confirm-delete');
        label.textContent = originalText;
        if (actions) actions.style.display = '';
        confirmBar.remove();
        row.onclick = originalOnclick;
        document.removeEventListener('click', outsideClick);
    };

    tickBtn.onclick = (e) => {
        e.stopPropagation();
        revert();
        if (_askServer({ type: 'channel_delete', name }) && window.activeChannel === name) switchChannel('general');
    };
    crossBtn.onclick = (e) => { e.stopPropagation(); revert(); };
    row.onclick = (e) => { e.stopPropagation(); };

    const outsideClick = (e) => { if (!row.contains(e.target)) revert(); };
    setTimeout(() => document.addEventListener('click', outsideClick), 0);
}

// ---------------------------------------------------------------------------
// Switch / filter
// ---------------------------------------------------------------------------

function switchChannel(name) {
    window.HostVoice?.cancel();
    if (typeof isListening !== 'undefined' && isListening) stopVoice();
    window.showChat?.();
    if (name === window.activeChannel) return;
    window.Activity?.render();
    window.Reviews?.channel();
    window.Workspaces?.channel();
    // Save top-visible message ID for current channel
    // (only while reading history: someone at the bottom comes back to the newest message)
    const topId = autoScroll ? null : _getTopVisibleMsgId();
    if (topId) _channelScrollMsg[window.activeChannel] = topId;
    else delete _channelScrollMsg[window.activeChannel];
    window._setActiveChannel(name);
    window.channelUnread[name] = 0;
    localStorage.setItem('wingsdesk-channel', name);
    filterMessagesByChannel();
    window.fillVisibleHistory?.();
    renderChannelTabs();
    Store.set('activeChannel', name);
    document.querySelector('#channel-tabs .channel-tab.active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    // Restore: scroll to saved message, or bottom if none saved
    const savedId = _channelScrollMsg[name];
    if (savedId) {
        const el = messageRow(savedId);
        if (el) {
            window.revealMessage?.(el);
            autoScroll = false;
            el.scrollIntoView({ block: 'start', behavior: 'instant' });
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
    input.maxLength = 20;
    input.placeholder = 'channel-name';
    wrapper.appendChild(input);

    const cleanup = () => { wrapper.remove(); if (addBtn) addBtn.style.display = ''; };
    wrapper.leave = cleanup;

    const confirm = document.createElement('button');
    confirm.className = 'confirm-btn';
    confirm.innerHTML = '&#10003;';
    confirm.title = 'Create';
    const submit = () => { _submitInlineCreate(input, wrapper); if (addBtn && !wrapper.isConnected) addBtn.style.display = ''; };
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
        if (e.key === 'Escape') cleanup();
    });
    input.addEventListener('input', () => {
        input.value = input.value.toLowerCase().replace(/[^a-z0-9\-]/g, '');
    });

    tabs.appendChild(wrapper);
    input.focus();
}

/** Ask the server to change the channels. Without a connection nothing would happen and nobody would say so. */
function _askServer(request) {
    const open = window.ws?.readyState === WebSocket.OPEN;
    if (open) window.ws.send(JSON.stringify(request));
    else showToast('Reconnecting. Try again in a moment.', 'error');
    return open;
}

/** Say why a name is refused; the box used to do nothing at all. */
function _channelNameOk(name) {
    const problem = !/^[a-z0-9][a-z0-9\-]{0,19}$/.test(name) ? 'Start the channel name with a letter or number.'
        : name.startsWith('shared-') ? 'Names that start with “shared-” are kept for shared channels.'
        : window.channelList.includes(name) ? 'There is already a channel called #' + name + '.' : '';
    if (problem) showToast(problem, 'error');
    return !problem;
}

function _submitInlineCreate(input, wrapper) {
    const name = input.value.trim().toLowerCase();
    if (!_channelNameOk(name)) { input.focus(); return; }
    if (!_askServer({ type: 'channel_create', name })) { input.focus(); return; }
    window._setPendingChannelSwitch(name);
    wrapper.remove();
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
    input.maxLength = 20;
    input.value = oldName;
    wrapper.appendChild(input);

    wrapper.dataset.renames = oldName;
    const cleanup = () => {
        wrapper.remove();
        const tab = tabs.querySelector(`.channel-tab[data-channel="${oldName}"]`);  // drawn again since, maybe
        if (tab) tab.style.display = '';
    };
    wrapper.leave = cleanup;

    const confirm = document.createElement('button');
    confirm.className = 'confirm-btn';
    confirm.innerHTML = '&#10003;';
    confirm.title = 'Rename';
    confirm.onclick = () => {
        const newName = input.value.trim().toLowerCase();
        if (newName !== oldName && !_channelNameOk(newName)) { input.focus(); return; }
        if (newName !== oldName) {
            if (!_askServer({ type: 'channel_rename', old_name: oldName, new_name: newName })) { input.focus(); return; }
            if (window.activeChannel === oldName) {
                window.Shared?.renamed(oldName, newName);
                window._setActiveChannel(newName);
                localStorage.setItem('wingsdesk-channel', newName);
                Store.set('activeChannel', newName);
            }
        }
        cleanup();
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
        if (e.key === 'Escape') cleanup();
    });
    input.addEventListener('input', () => {
        input.value = input.value.toLowerCase().replace(/[^a-z0-9\-]/g, '');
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

/** A running session ends with its channel, and the discussion is gone: that has to be said before the click. */
function _deleteQuestion(name) {
    return typeof activeSessionsByChannel === 'object' && activeSessionsByChannel[name] ? 'End session, delete all?' : `delete #${name}?`;
}

function deleteChannel(name) {
    if (name === 'general') return;
    const tab = document.querySelector(`.channel-tab[data-channel="${name}"]`);
    if (!tab || tab.classList.contains('confirm-delete')) return;

    const label = tab.querySelector('.channel-tab-label');
    const actions = tab.querySelector('.channel-tab-actions');
    const originalText = label.textContent;
    const originalOnclick = tab.onclick;

    tab.classList.add('confirm-delete');
    tab.classList.remove('editing');
    label.textContent = _deleteQuestion(name);
    if (actions) actions.style.display = 'none';

    const confirmBar = document.createElement('span');
    confirmBar.className = 'channel-delete-confirm';

    const tickBtn = document.createElement('button');
    tickBtn.className = 'ch-confirm-yes';
    tickBtn.title = 'Confirm delete';
    tickBtn.setAttribute('aria-label', 'Delete the channel and all its messages');
    tickBtn.innerHTML = '<svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M3 8.5l3.5 3.5 6.5-7" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';

    const crossBtn = document.createElement('button');
    crossBtn.className = 'ch-confirm-no';
    crossBtn.title = 'Cancel';
    crossBtn.innerHTML = '<svg width="12" height="12" viewBox="0 0 16 16" fill="none"><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';

    confirmBar.appendChild(tickBtn);
    confirmBar.appendChild(crossBtn);
    tab.appendChild(confirmBar);

    const revert = () => {
        tab.classList.remove('confirm-delete');
        label.textContent = originalText;
        if (actions) actions.style.display = '';
        confirmBar.remove();
        tab.onclick = originalOnclick;
        document.removeEventListener('click', outsideClick);
    };

    tickBtn.onclick = (e) => {
        e.stopPropagation();
        revert();
        if (_askServer({ type: 'channel_delete', name }) && window.activeChannel === name) switchChannel('general');
    };

    crossBtn.onclick = (e) => {
        e.stopPropagation();
        revert();
    };

    tab.onclick = (e) => { e.stopPropagation(); };

    const outsideClick = (e) => {
        if (!tab.contains(e.target)) revert();
    };
    setTimeout(() => document.addEventListener('click', outsideClick), 0);
}

// ---------------------------------------------------------------------------
// Sidebar mode toggle + resize grip
// ---------------------------------------------------------------------------

const SIDEBAR_MODE_KEY = 'wingsdesk-channel-sidebar-mode';
const SIDEBAR_WIDTH_KEY = 'wingsdesk-channel-sidebar-w';

function setChannelSidebarMode(mode, persist = true) {
    const sidebar = document.getElementById('channel-sidebar');
    if (!sidebar) return;

    const on = mode === 'sidebar';
    document.body.classList.toggle('channels-in-sidebar', on);
    sidebar.classList.toggle('hidden', !on);

    if (persist) localStorage.setItem(SIDEBAR_MODE_KEY, mode);
    const setting = document.getElementById('setting-channel-sidebar');
    if (setting && setting.value !== mode) setting.value = mode;

    if (on) renderChannelSidebar();
}

/** Approvals, Agents and Settings stand at the bottom of the left panel. While that panel is not on the screen
    (channels in the top bar, or a narrow window with a side panel open) they go to the top bar, so they can always be reached. */
function placeAppTools() {
    const tools = document.getElementById('app-tools'), side = document.getElementById('channel-sidebar');
    const place = side.checkVisibility() ? document.getElementById('side-foot') : document.querySelector('.header-right');
    if (tools.parentElement === place) return;
    const focused = tools.contains(document.activeElement) ? document.activeElement : null;
    place.prepend(tools);
    focused?.focus();
}

function setupChannelSidebarGrip() {
    const grip = document.getElementById('channel-sidebar-grip');
    const panel = document.getElementById('channel-sidebar');
    if (!grip || !panel) return;

    let dragging = false;
    let startX = 0;
    let startWidth = 0;

    grip.addEventListener('mousedown', (e) => {
        e.preventDefault();
        dragging = true;
        startX = e.clientX;
        startWidth = panel.offsetWidth;
        grip.classList.add('dragging');
        panel.style.transition = 'none';
        document.body.style.cursor = 'col-resize';
        document.body.style.userSelect = 'none';
    });

    document.addEventListener('mousemove', (e) => {
        if (!dragging) return;
        // Sidebar is on the left, so dragging right grows it (positive delta).
        const delta = e.clientX - startX;
        const newWidth = Math.min(Math.max(startWidth + delta, 140), 400);
        panel.style.setProperty('--channel-sidebar-w', newWidth + 'px');
        panel.style.width = newWidth + 'px';
    });

    document.addEventListener('mouseup', () => {
        if (!dragging) return;
        dragging = false;
        grip.classList.remove('dragging');
        panel.style.transition = '';
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
        localStorage.setItem(SIDEBAR_WIDTH_KEY, panel.offsetWidth);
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

// Keep Clear Chat the same pixel width as the send-group so its left edge
// aligns with the Send button's left edge. Pure CSS can't match another
// element's measured width, so we sync via JS on load + resize.
function _syncClearChatWidth() {
    const clearBtn = document.getElementById('clear-chat-btn');
    const sendGroup = document.querySelector('#input-row .send-group');
    if (!clearBtn || !sendGroup) return;
    const w = sendGroup.offsetWidth;
    if (w > 0) clearBtn.style.width = w + 'px';
}

function _channelsInit() {
    setupChannelSidebarGrip();
    _restoreSidebarState();
    placeAppTools();
    new ResizeObserver(placeAppTools).observe(document.getElementById('channel-sidebar'));  // also when it is hidden

    const setting = document.getElementById('setting-channel-sidebar');
    if (setting) {
        setting.addEventListener('change', () => setChannelSidebarMode(setting.value));
    }

    requestAnimationFrame(_syncClearChatWidth);
    window.addEventListener('resize', _syncClearChatWidth);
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
window.Channels = { init: _channelsInit };
