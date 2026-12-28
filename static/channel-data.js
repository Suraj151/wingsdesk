/** What one channel has of one kind (its jobs, its rules). Own channels share one object per kind, each shared channel has
 *  its own. The base class knows where the data lives and how to change it; jobs.js and rules-panel.js add the rest. */
class ChannelData {
    /** `kind`: the name in the server's addresses. `channel`: a shared channel, or null for this workspace. */
    constructor(kind, channel = null) {
        this.channel = channel;
        this.base = channel ? `/api/channel-work/${encodeURIComponent(channel)}/${kind}` : `/api/${kind}`;
        this.loaded = !channel;
    }
    get shared() { return this.channel !== null; }
    /** This person's name here. */
    get self() { return String(this.shared ? window.Shared.me(this.channel) ?? '' : window.username); }
    request(path, method = 'GET', body, signal) {
        return fetch(this.base + path, {
            method, signal, headers: { 'X-Session-Token': window.SESSION_TOKEN, ...(body ? { 'Content-Type': 'application/json' } : {}) },
            body: body && JSON.stringify(body),
        });
    }
    /** The object of a channel, made when it is first needed. */
    static of(channel) {
        if (!Object.hasOwn(this, 'all')) this.all = new Map();
        if (!this.all.has(channel)) this.all.set(channel, new this(channel));
        return this.all.get(channel);
    }
}
