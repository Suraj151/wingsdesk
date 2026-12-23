// How far each channel was read, on this computer. Kept in the browser's storage, so a reload, a restart or an absence
// leaves the unread counts as they were, and a second window of the same WingsDesk follows at once.
// Ids of private messages grow over all channels; a team channel has numbers of its own ("shared-<key>-<number>").
(function () {
    'use strict';
    const KEY = 'wingsdesk.read', PAGE_ONLY = 1e12;  // a line that only this page has carries the time as its number
    const waiting = new Map();  // channel -> numbers that nobody has seen
    const newest = new Map();   // channel -> the highest number known
    const changed = new Map();  // channel -> its new mark (undefined: gone), not in the storage yet
    const lowered = new Set();  // channels whose mark goes down on purpose: the numbers started again
    let closed = false;
    const number = id => Number(String(id).split('-').pop());
    const team = channel => !!window.Shared?.is(channel);

    function stored() {
        try {
            const s = JSON.parse(localStorage.getItem(KEY));
            if (s && Number.isFinite(s.top) && s.at && typeof s.at === 'object') return s;
        } catch { /* none, damaged or not allowed */ }
        return null;
    }
    // `top`: the highest private number of the last time. A channel without a mark of its own is unread from there on.
    let kept = stored(), top = kept?.top ?? null, at = { ...kept?.at }, timer = 0;

    function save() {
        clearTimeout(timer);
        timer = 0;
        if (closed) return;
        const now = stored() || { top: 0, at: {} };  // another window may have written meanwhile
        for (const [channel, mark] of changed) {
            if (mark === undefined) delete now.at[channel];
            // Another window may have read further since this mark was set: what was read stays read.
            else now.at[channel] = lowered.has(channel) ? mark : Math.max(mark, now.at[channel] ?? -Infinity);
        }
        changed.clear();
        lowered.clear();
        now.top = Math.max(top ?? 0, ...[...newest].filter(([channel]) => !team(channel)).map(([, n]) => n));
        try { localStorage.setItem(KEY, JSON.stringify(now)); } catch { /* the counts then live as long as the page */ }
    }
    function put(channel, mark) {
        if (at[channel] === mark) return;
        if (mark === undefined) delete at[channel]; else at[channel] = mark;
        changed.set(channel, mark);
        timer ||= setTimeout(save, 1000);  // at most one write a second, and none for messages of channels that aren't open
    }
    addEventListener('pagehide', () => { if (timer) save(); });

    /** The open channel, in a window that is in sight, with no page over its chat. */
    const inSight = channel => channel === window.activeChannel && !document.hidden && !window.chatCovered?.();

    function show(channel) {
        // A mark from another window can come while this page is still loading, before chat.js has its counts.
        if (!window.channelUnread || !window.updateUnread) return;
        const count = waiting.get(channel)?.size || 0;
        if (channel === window.activeChannel || (window.channelUnread[channel] || 0) === count) return;
        window.channelUnread[channel] = count;
        window.updateUnread(channel);
    }
    // Use the same IDs as the badge. Deleted messages and gaps between channels
    // make subtracting the badge count from the last message unreliable.
    function first(channel) {
        const ids = waiting.get(channel);
        if (!ids?.size) return null;
        let start = Infinity;
        for (const id of ids) if (id < start) start = id;
        return team(channel) ? channel + '-' + start : String(start);
    }
    function read(channel) {
        waiting.delete(channel);
        if (newest.has(channel)) put(channel, Math.max(at[channel] ?? 0, newest.get(channel)));
        show(channel);
    }

    /** Messages of a channel: `counted` are the ids that can be unread, `all` every id. `whole`: nothing between them is missing. */
    function came(channel, counted, all = counted, whole = false) {
        const ids = all.map(number).filter(n => n < PAGE_ONLY);
        if (!ids.length) {
            if (whole && team(channel) && !(channel in at)) put(channel, 0);  // nothing was said there yet: the first message is news
            return;
        }
        const last = ids.reduce((a, b) => Math.max(a, b)), first = ids.reduce((a, b) => Math.min(a, b));
        newest.set(channel, Math.max(newest.get(channel) ?? 0, last));
        // The first time: what is there counts as read. A single message that comes in is news.
        if (!(channel in at)) put(channel, !team(channel) ? top ?? last : whole ? last : first - 1);
        const set = waiting.get(channel) || new Set(), there = whole && new Set(ids);
        if (whole) for (const n of set) if (n >= first && n <= last && !there.has(n)) set.delete(n);
        for (const id of counted) if (number(id) > at[channel] && number(id) < PAGE_ONLY) set.add(number(id));
        waiting.set(channel, set);
        if (inSight(channel)) read(channel); else show(channel);
    }

    /** The whole history of the private channels, at the start and after a lost connection. */
    function history(messages) {
        const channels = new Map();
        let last = -1;
        for (const m of messages) {
            const channel = m.channel || 'general';
            if (!channels.has(channel)) channels.set(channel, { all: [], counted: [] });
            channels.get(channel).all.push(m.id);
            if (m.type !== 'join' && m.type !== 'leave') channels.get(channel).counted.push(m.id);
            last = Math.max(last, m.id);
        }
        // After everything was cleared the numbers start again: higher marks would hide what is new.
        if (top !== null && last < top) for (const channel in at) if (!team(channel) && at[channel] > last) { lowered.add(channel); put(channel, last); }
        top = top === null ? last : Math.min(top, last);
        for (const [channel, { all, counted }] of channels) came(channel, counted, all, true);
        const there = new Set(window.channelList);
        for (const channel in at) if (!team(channel) && !there.has(channel)) put(channel, undefined);
        timer ||= setTimeout(save, 1000);
    }

    /** Deleted messages are no news. `channel` only for a team channel. */
    function gone(ids, channel) {
        for (const [name, set] of waiting) {
            if (channel ? name !== channel : team(name)) continue;
            let some = false;
            for (const id of ids) some = set.delete(number(id)) || some;
            if (some) show(name);
        }
    }
    function forget(channel) {
        waiting.delete(channel);
        newest.delete(channel);
        put(channel, undefined);
        if (window.channelUnread) delete window.channelUnread[channel];
    }
    function renamed(old, name) {
        for (const map of [waiting, newest]) if (map.has(old)) { map.set(name, map.get(old)); map.delete(old); }
        if (!(old in at)) return;
        put(name, at[old]);
        put(old, undefined);
    }

    /** An imported history has old messages with new numbers: at the next start all of them count as read. Team channels stay as they are. */
    function imported() {
        const now = stored() || { at: {} };
        closed = true;
        try { localStorage.setItem(KEY, JSON.stringify({ top: Number.MAX_SAFE_INTEGER, at: Object.fromEntries(Object.entries(now.at).filter(([channel]) => team(channel))) })); } catch { /* as above */ }
    }

    const look = () => { if (inSight(window.activeChannel)) read(window.activeChannel); };
    document.addEventListener('visibilitychange', look);
    addEventListener('storage', e => {
        if (e.key !== KEY) return;
        for (const [channel, mark] of Object.entries(stored()?.at || {})) {
            if (!(mark > (at[channel] ?? Infinity))) continue;  // read further in the other window
            at[channel] = mark;
            if (changed.has(channel)) changed.set(channel, mark);  // not the older mark of this window, written later
            const set = waiting.get(channel);
            for (const n of set || []) if (n <= mark) set.delete(n);
            show(channel);
        }
    });

    window.ReadMarks = { came, first, read, history, gone, forget, renamed, imported, look: () => setTimeout(look) };
})();
