/* Loads the jobs and rules of a shared channel and hands them to the panels (jobs.js, rules-panel.js), which are the
 * same for every channel: each shared channel has its own JobBoard and RuleBook, all own channels share one of each.
 * They live on the host's computer; this page keeps them in memory only.
 */
(function () {
    'use strict';

    const version = new Map();   // channel -> version shown
    const loading = new Map();   // channel -> whether to read once more after the request on its way
    const problem = new Map();   // channel -> why its jobs and rules can't be shown
    let shown = null;

    const isShared = channel => !!window.Shared?.host(channel);

    async function load(channel) {
        if (loading.has(channel)) return void loading.set(channel, true);
        loading.set(channel, false);
        try {
            const response = await fetch(`/api/channel-work/${encodeURIComponent(channel)}`, { headers: { 'X-Session-Token': window.SESSION_TOKEN }, cache: 'no-store' });
            if (!response.ok) throw response.status;
            const data = await response.json();
            problem.delete(channel);
            // Answers can overtake each other: an older one never replaces a newer.
            if (!(data.version < version.get(channel))) {
                version.set(channel, data.version);
                if (activeChannel === channel) window.warnDamagedBoard?.(data.damaged, channel);
                syncBoard(channel, data.jobs);
                syncRules(channel, data.rules, data.me, data.can_approve === true);
            }
        } catch (status) {
            const host = window.Shared.host(channel);
            problem.set(channel, status === 404 || status === 405 ? `${host}’s WingsDesk doesn’t have shared jobs and rules yet. They appear after ${host} updates.`
                : `The jobs and rules of this channel can’t be read right now. They are kept on ${host}’s computer.`);
        }
        const again = loading.get(channel);
        loading.delete(channel);
        tell();
        if (again) load(channel);
    }
    function tell() {
        const text = isShared(activeChannel) && problem.get(activeChannel) || '';
        for (const note of document.querySelectorAll('.work-problem')) { note.textContent = text; note.hidden = !text; }
    }

    /** Another channel was opened, or this one became shared or stopped being shared. */
    function follow() {
        const shared = isShared(activeChannel), now = `${activeChannel}|${shared}`;
        if (now === shown) return;
        shown = now;
        showBoard(activeChannel, shared);
        showRules(activeChannel, shared);
        tell();
        if (shared) load(activeChannel);
    }

    Hub.on('channel_work', e => {
        // Channels never opened are read when they are opened.
        if (isShared(e.channel) && version.has(e.channel) && !(version.get(e.channel) >= e.version)) load(e.channel);
    });

    window.ChannelWork = { follow, reload: () => { if (isShared(activeChannel)) load(activeChannel); } };
})();
