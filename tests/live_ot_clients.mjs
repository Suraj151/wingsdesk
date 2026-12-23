// Editors for tests/test_live_text_ot.py: the real @codemirror/state and @codemirror/collab of static/vendor/codemirror.js,
// driven over standard input (one JSON command per line, one JSON answer per line). Each client works like
// static/code-editor.js collaboration(): ids per local update, sendableUpdates, receiveUpdates.
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';

globalThis.window = globalThis;
// Node 21+ has its own read-only navigator getter on globalThis: replace the property, do not assign to it.
Object.defineProperty(globalThis, 'navigator', {value: {userAgent: 'node', platform: '', vendor: ''}, configurable: true, writable: true});
globalThis.document = {documentElement: {style: {}}, createElement: () => ({style: {}}), createRange: () => ({})};
const cm = await import(pathToFileURL(process.argv[2]).href);

let clients = [];
let counter = 0;
const ids = new WeakMap();
const key = u => {
    if (!ids.has(u.origin)) ids.set(u.origin, `u${(++counter).toString(16).padStart(8, '0')}`);
    return ids.get(u.origin);
};
const low = (doc, at) => {  // never between the two halves of an emoji, as the editor never puts the cursor there
    const c = at > 0 && at < doc.length ? doc.sliceString(at - 1, at + 1) : '';
    return c.length === 2 && c.charCodeAt(0) >= 0xd800 && c.charCodeAt(0) < 0xdc00 ? at - 1 : at;
};

function handle(c) {
    switch (c.op) {
    case 'map': {  // ChangeSet.map, for comparing the server's port of it
        return c.pairs.map(([a, b]) => {
            const x = cm.ChangeSet.fromJSON(a), y = cm.ChangeSet.fromJSON(b);
            return [x.map(y).toJSON(), x.map(y, true).toJSON()];
        });
    }
    case 'init':
        clients = c.ids.map(id => cm.EditorState.create({doc: c.text, extensions: [cm.collab({startVersion: c.version || 0, clientID: id})]}));
        return true;
    case 'edit': {
        let s = clients[c.i];
        const len = s.doc.length;
        let from = low(s.doc, Math.floor(c.from * (len + 1))), to = low(s.doc, Math.min(len, from + Math.floor(c.del * 6)));
        if (to < from) to = from;
        s = s.update({changes: {from, to, insert: c.insert}}).state;
        clients[c.i] = s;
        return {from, to};
    }
    case 'pending': {
        const s = clients[c.i];
        return {version: cm.getSyncedVersion(s), updates: cm.sendableUpdates(s).slice(0, c.most || 32).map(u => ({id: key(u), changes: u.changes.toJSON()}))};
    }
    case 'receive': {
        let s = clients[c.i];
        const start = cm.getSyncedVersion(s), local = cm.sendableUpdates(s), incoming = [];
        let own = 0;
        for (const u of c.updates) {
            if (u.version <= start) continue;
            if (u.version !== start + incoming.length + 1) return {error: 'gap'};
            if (u.client === c.me && (!local[own] || key(local[own++]) !== u.id)) return {error: 'own out of order'};
            incoming.push({clientID: u.client, changes: cm.ChangeSet.fromJSON(u.changes)});
        }
        if (incoming.length) clients[c.i] = cm.receiveUpdates(s, incoming).state;
        return {version: cm.getSyncedVersion(clients[c.i])};
    }
    case 'reset':
        clients[c.i] = cm.EditorState.create({doc: c.text, extensions: [cm.collab({startVersion: c.version, clientID: c.me})]});
        return true;
    case 'doc':
        return {text: clients[c.i].doc.toString(), version: cm.getSyncedVersion(clients[c.i]), pending: cm.sendableUpdates(clients[c.i]).length};
    }
    return {error: 'unknown'};
}

const rl = createInterface({input: process.stdin});
for await (const line of rl) {
    let out;
    try { out = handle(JSON.parse(line)); } catch (e) { out = {error: String(e && e.stack || e)}; }
    process.stdout.write(JSON.stringify(out) + '\n');
}
