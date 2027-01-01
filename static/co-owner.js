// What a co-owner, a person with Full system access to the host's computer, sees of a joined channel beyond its messages:
// its session, its scheduled messages and the agents to choose from. Kept in memory only, and gone with the access.
// The host decides about every action again; this file only says what to show.
(function () {
    'use strict';
    const looks = new Map();   // channel -> {version, look}
    const asking = new Map();  // channel -> the version being asked for

    const may = key => !!window.Shared?.coOwner?.(key);
    /** What the host's owner sees in this joined channel, or null for everybody else and until it has arrived. */
    const now = (key = window.activeChannel) => may(key) ? looks.get(key)?.look || null : null;

    function tell(key) {
        document.body.classList.toggle('co-owner', !!now());
        Hub.emit('co_owner', { channel: key });
    }

    async function read(key) {
        const version = Shared.ownVersion(key);
        if (asking.get(key) === version) return;
        asking.set(key, version);
        let look = null;
        try { look = await Shared.own(key, 'look', {}); } catch (_) { /* asked again below, or with the next state of the channel */ }
        if (asking.get(key) !== version) return;  // a newer question is on its way
        asking.delete(key);
        if (!may(key)) return;
        if (look && typeof look === 'object') looks.set(key, { version, look });
        else if (looks.get(key)?.version !== version) return void setTimeout(follow, 3000);
        tell(key);
    }

    /** After every new state of the joined channels, and after the open channel changed. */
    function follow() {
        const keys = (window.Shared?.keys() || []).filter(may);
        for (const key of [...looks.keys()]) if (!keys.includes(key)) { looks.delete(key); tell(key); }
        for (const key of keys) if (looks.get(key)?.version !== Shared.ownVersion(key)) read(key);
        document.body.classList.toggle('co-owner', !!now());
    }

    /** One action of the co-owner. Returns the host's answer or throws with the sentence to show. */
    async function run(key, action, data) {
        const done = await Shared.own(key, action, data);
        asking.delete(key);
        read(key);  // shown at once, not only when the host's news arrives
        return done;
    }

    /** The same for a form that expects the answer of fetch(). */
    const asAnswer = async work => {
        const answer = (body, status) => new Response(JSON.stringify(body ?? {}), { status });
        try { return answer(await work, 200); } catch (e) { return answer({ error: e.message }, e.status || 502); }  // 502: nobody knows, so a repeat keeps its id
    };

    /** The host's agents that are in this channel and running. */
    const agents = key => (now(key)?.agents || []).filter(a => a && a.added && a.running && typeof a.name === 'string').map(a => a.name);

    window.CoOwner = { now, follow, run, asAnswer, agents };
})();
