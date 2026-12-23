/**
 * Held.fetch: fetch for answers that may take long (another member's app, a version check, a decision).
 * The browser opens only 6 connections to WingsDesk; a request that waits on its connection for seconds takes one
 * from everything else, a search for example. This asks the server to answer at once with 202 and an address
 * when the answer is not ready within 0.1 s (RFC 7240 "Prefer: respond-async"), then asks that address again,
 * as soon as this page's websocket says it is ready (and shortly each time as the fallback) until the real answer
 * is there. The caller gets that answer as from fetch; its signal still
 * ends the whole wait. Server side: wingsdesk/server/respond_async.py.
 */
(function () {
    'use strict';
    const STEPS = [50, 100, 250, 500, 1000];  // ms between timed asks: the fallback when the page's websocket is away
    // This page's id: the websocket (chat.js) carries it, so the server tells this page alone when its answer is ready.
    const page = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
    const waiting = new Map();  // answer id -> wake the ask that waits for it
    const ready = new Set();    // told before its ask began to wait
    let listening = false;
    const listen = () => {
        if (listening || !window.Hub) return;
        listening = true;
        Hub.on('held_ready', event => {
            const wake = waiting.get(event.id);
            if (wake) return wake();
            ready.add(event.id);
            if (ready.size > 500) ready.delete(ready.values().next().value);
        });
    };
    const pause = (ms, signal, id) => new Promise((resolve, reject) => {
        if (signal?.aborted) return reject(signal.reason);
        if (ready.delete(id)) return resolve();
        const done = () => { clearTimeout(timer); waiting.delete(id); signal?.removeEventListener('abort', stop); };
        const timer = setTimeout(() => { done(); resolve(); }, ms);
        function stop() { done(); reject(signal.reason); }
        waiting.set(id, () => { done(); resolve(); });
        signal?.addEventListener('abort', stop, { once: true });
    });
    async function heldFetch(url, init = {}) {
        listen();
        const headers = new Headers(init.headers || {});
        headers.set('Prefer', 'respond-async, wait=0.1');
        headers.set('X-Held-Page', page);
        let response = await fetch(url, { ...init, headers });
        const token = headers.get('X-Session-Token') || window.__SESSION_TOKEN__ || window.SESSION_TOKEN || '';
        for (let n = 0; response.status === 202 && /respond-async/i.test(response.headers.get('Preference-Applied') || ''); n++) {
            const where = response.headers.get('Location');
            await pause(STEPS[Math.min(n, STEPS.length - 1)], init.signal, where.slice(where.lastIndexOf('/') + 1));
            response = await fetch(where, { method: 'GET', cache: 'no-store', headers: { 'X-Session-Token': token }, signal: init.signal });
        }
        return response;
    }
    window.Held = { fetch: heldFetch, page };
})();
