/**
 * core.js -- EventHub for wingsdesk
 *
 * Tiny pub/sub hub. WebSocket events are emitted here so modules can
 * subscribe without touching the legacy switch statement in chat.js.
 *
 * Usage:
 *   Hub.on('session', (data) => { ... });
 *   Hub.emit('session', { action: 'create', data: session });
 *   Hub.off('session', handler);
 */

const Hub = (() => {
    const _listeners = {};

    function on(type, fn) {
        if (!_listeners[type]) _listeners[type] = [];
        _listeners[type].push(fn);
    }

    function off(type, fn) {
        const list = _listeners[type];
        if (!list) return;
        const idx = list.indexOf(fn);
        if (idx !== -1) list.splice(idx, 1);
    }

    function emit(type, data) {
        const list = _listeners[type];
        if (!list) return;
        for (const fn of list) {
            try {
                fn(data);
            } catch (e) {
                console.error(`[Hub] Error in listener for "${type}":`, e);
            }
        }
    }

    return { on, off, emit };
})();

/**
 * Once: one action of a person makes one thing, also when its answer is lost and the same is sent again.
 * Every action gets an id (`client_id`), and the same action tried again carries the same one: the server finds what it made
 * (wingsdesk/server/once.py). The id is given up when the final answer came (also a clear refusal), when something else is sent to the same address,
 * after 10 minutes, or by forget(): the box was emptied, so what is written now is new.
 */
const Once = (() => {
    const KEEP = 10 * 60 * 1000;
    /** The server said no, so the next try is a new request. After no answer, 429 or a failure nobody knows what was done. */
    const refused = status => [400, 404, 409, 413, 422].includes(status);
    const open = new Map();  // address -> its actions without a final answer: {same, id, body, at, busy}
    const fresh = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
    /**
     * `send(body)` gets the body with its id; it returns a Response, or anything else for success, or throws.
     * `same`: what makes it the same action for the person, if that is not the whole body. A repeat sends the first body.
     */
    async function run(address, body, send, same = body) {
        const words = JSON.stringify(same), now = Date.now();
        // One that is on its way stays: a second click with the same words is a wish of its own and gets its own id.
        const rows = (open.get(address) || []).filter(r => r.busy || r.same === words && now - r.at < KEEP);
        let mine = rows.find(r => !r.busy);
        if (!mine) rows.push(mine = { same: words, id: fresh(), body, at: now });
        open.set(address, rows);
        for (const [a, list] of open) if (list.every(r => !r.busy && now - r.at >= KEEP)) open.delete(a);
        const over = () => {
            const left = (open.get(address) || []).filter(r => r !== mine);
            if (left.length) open.set(address, left); else open.delete(address);
        };
        mine.busy = true;
        try {
            const answer = await send({ ...mine.body, client_id: mine.id });
            if (!(answer instanceof Response) || answer.ok || refused(answer.status)) over();
            return answer;
        } catch (error) {
            if (refused(error?.status)) over();
            throw error;
        } finally {
            mine.busy = false;
        }
    }
    const forget = address => {
        const left = (open.get(address) || []).filter(r => r.busy);
        if (left.length) open.set(address, left); else open.delete(address);
    };
    return { run, forget, refused };
})();

// Make Hub available globally during the transition period.
// Once all modules use ES imports, this can be removed.
window.Hub = Hub;

// Only explicit user actions show progress. Short requests never flash a notice.
window.beginActivity = function (text) {
    window.Waiting.asked();
    const notice = document.createElement('div');
    notice.className = 'toast toast--visible';
    notice.setAttribute('role', 'status');
    notice.setAttribute('aria-atomic', 'true');
    let announcement;
    const timer = setTimeout(() => {
        const ring = document.createElement('span');
        ring.className = 'loading-spinner';
        ring.setAttribute('aria-hidden', 'true');
        ring.style.cssText = 'display:inline-block;vertical-align:middle;margin-inline-end:8px';
        if (matchMedia('(prefers-reduced-motion: reduce)').matches) ring.style.animation = 'none';
        (window.toastStack?.() || document.querySelector('dialog:modal') || document.body).appendChild(notice);
        // A top-layer popover can be visible while its body ancestor is inert.
        const modal = [...document.querySelectorAll('dialog:modal')].find(d => d.contains(document.activeElement))
            || document.querySelector('dialog:modal');
        if (modal && !modal.contains(notice)) {
            announcement = document.createElement('span');
            announcement.setAttribute('role', 'status');
            announcement.style.cssText = 'position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden';
            modal.appendChild(announcement);
            announcement.textContent = text;
        }
        notice.append(ring, text);
    }, 200);
    return () => { clearTimeout(timer); notice.remove(); announcement?.remove(); };
};

/** A thing to click that is no <button> (it holds buttons of its own): the keyboard reaches and presses it too. */
window.pressable = function (el) {
    el.tabIndex = 0;
    el.setAttribute('role', 'button');
    el.addEventListener('keydown', e => {
        if (e.target !== el || e.key !== 'Enter' && e.key !== ' ') return;
        e.preventDefault();
        el.click();
    });
    return el;
};

/** A control that is replaced between press and release loses the click: the person pressed, and nothing happens. Whoever
    draws a list with controls again asks here first. `Press.wait(box, draw)`: true while the mouse, a finger or the space
    key is down on something in `box`; `draw` then runs right after the click, once. */
window.Press = (() => {
    let on = null;
    const later = new Map();
    const begin = e => { if (!e.button) on = e.target; };  // not the menu of the right button
    const end = () => {
        const mine = on;
        if (mine) setTimeout(() => {  // the click comes after the release
            if (on !== mine) return;  // pressed again already
            on = null;
            const draws = [...later.values()];
            later.clear();
            for (const draw of draws) try { draw(); } catch (error) { console.error(error); }
        });
    };
    document.addEventListener('pointerdown', begin, true);
    document.addEventListener('keydown', e => { if (e.key === ' ' && e.target.closest?.('button, summary, [role=button]')) begin(e); }, true);
    for (const kind of ['pointerup', 'pointercancel', 'dragend']) document.addEventListener(kind, end, true);
    document.addEventListener('keyup', e => { if (e.key === ' ') end(); }, true);
    window.addEventListener('blur', e => { if (e.target === window) end(); }, true);
    return {
        wait(box, draw) {
            if (!on || !box?.contains(on)) return false;
            later.set(box, draw);
            return true;
        },
    };
})();

/** Reading again after a failed read, for every list: soon, then more and more rarely (1, 2, 4, 8, 10 s, a little spread), or when
    the server says so (Retry-After). As soon as the connection is back, all that still waits is read at once; only what the
    server put off keeps its time. */
window.Again = (() => {
    const LONGEST = 10000, waits = new Map();  // name -> {run, tries, timer, until: put off by the server}
    let last = 0;
    function fire(name) {
        const w = waits.get(name);
        if (!w) return;
        clearTimeout(w.timer);
        w.timer = 0;
        w.run();
    }
    /** `error`: why the read failed. `run` reads once more; it calls later() again if that fails too, and done() if not. */
    function later(name, error, run) {
        const w = waits.get(name) || waits.set(name, { tries: 0 }).get(name), told = error?.retryAfter;
        clearTimeout(w.timer);
        const wait = (told ? told * 1000 : Math.min(1000 * 2 ** w.tries++, LONGEST)) + Math.random() * 300;
        Object.assign(w, { run, until: told ? Date.now() + wait : 0, timer: setTimeout(fire, wait, name) });
    }
    function done(name) {
        clearTimeout(waits.get(name)?.timer);
        waits.delete(name);
    }
    /** This read starts now anyway, for another reason: the waiting one is not needed. How often it failed is still known. */
    function begun(name) {
        const w = waits.get(name);
        if (w) { clearTimeout(w.timer); w.timer = 0; }
    }
    /** The connection is back. Not more than once a second: one that comes and goes must not become a storm. */
    function now() {
        if (Date.now() - last < 1000) return;
        last = Date.now();
        for (const [name, w] of [...waits]) if (w.timer && w.until <= Date.now()) { w.tries = 0; fire(name); }
    }
    window.addEventListener('online', now);
    /** The error of a refused answer, with what later() needs. */
    const failed = (response, text) => {
        const after = Number(response.headers?.get('Retry-After'));
        return Object.assign(new Error(text), { status: response.status, ...(after > 0 && { retryAfter: Math.min(after, 60) }) });
    };
    return { later, done, begun, now, failed };
})();

/** A list that is read again keeps its last answer in sight while the app can't give a new one (too many requests, busy, no
    connection): that says nothing about the list. A quiet line above it says so, and it is read again, more and more rarely.
    A clear no (no access, gone) empties it: nothing stays in sight that the person has just lost.
    `about`: what the list belongs to, such as its channel. An error of `get` carries the `status` of the answer, if there was
    one. `spot`: the id of the element with the list. `again`: reads and draws it once more. */
window.LastRead = (() => {
    const last = new Map(), wrong = new Map();
    const passing = e => !e?.status || e.status === 429 || e.status >= 500;
    /** The line above `spot`: there while any list in it could not be read. */
    function say(list, spot, on) {
        const lists = wrong.get(spot) || wrong.set(spot, new Set()).get(spot), box = document.getElementById(spot);
        if (on) lists.add(list); else lists.delete(list);
        let note = document.querySelector(`.list-stale[data-of="${spot}"]`);
        if (!lists.size || !box) return void note?.remove();
        if (note) return;
        note = document.createElement('p');
        note.className = 'list-stale';
        note.dataset.of = spot;
        note.setAttribute('role', 'status');
        note.textContent = 'Could not refresh. Trying again…';
        box.before(note);
    }
    function good(list, spot) {
        Again.done('list ' + list);
        say(list, spot, false);
    }
    function failed(list, spot, again, error) {
        say(list, spot, true);
        Again.later('list ' + list, error, again);
    }
    async function read(list, about, get, spot, again) {
        try {
            const got = await get();
            last.set(list, { about, got });
            good(list, spot);
            return got;
        } catch (e) {
            const had = last.get(list);
            if (!passing(e)) { last.delete(list); good(list, spot); throw e; }
            failed(list, spot, again, e);
            if (had?.about === about) return had.got;
            throw e;
        }
    }
    return Object.assign(read, { passing, say });
})();

/** A window that closes on a click beside it, as a modal in VS Code or Slack: only one single click that began and ended
    beside it. The second click of the double click that opened the window lands beside it too, and keeps it open; so does a
    press that began inside (selecting text, dragging) and was let go beside it. `beside(e)`: is this click beside the window. */
window.closeOnClickBeside = function (box, close, beside = e => e.target === box) {
    let began = false;
    box.addEventListener('pointerdown', e => { began = beside(e); });
    box.addEventListener('click', e => {
        if (e.detail < 2 && began && beside(e)) close(e);
        began = false;
    });
};

/** A list is drawn anew: afterwards the keyboard is on the same button of the same row again, or else at the start of that row.
    `row` is the attribute that names a row, `start` what is the start of a row. Returns what to call after drawing. */
window.keepPlace = function (list, row, start = 'button') {
    if (!list.dataset.kept) {  // a button that is busy is disabled, and the keyboard falls out before the list is drawn
        list.dataset.kept = '1';
        list.addEventListener('focusout', e => { list.left = e.relatedTarget ? null : e.target; });
        document.addEventListener('pointerdown', e => { if (!list.contains(e.target)) list.left = null; }, true);  // the person went elsewhere
    }
    const at = document.activeElement === document.body && list.left?.isConnected ? list.left : document.activeElement, id = list.contains(at) ? at.closest(`[${row}]`)?.getAttribute(row) : null, words = at?.textContent;
    return () => {
        const now = id && document.activeElement === document.body && [...list.querySelectorAll(`[${row}]`)].find(e => e.getAttribute(row) === id);
        if (!now) return;
        const seen = e => e.checkVisibility({ visibilityProperty: true });
        ([...now.querySelectorAll('button, [tabindex="0"]')].find(e => seen(e) && e.textContent === words)
            || [...now.querySelectorAll(start)].find(seen))?.focus({ preventScroll: true });
    };
};

/** Room for a long text. The browser's maxlength cuts a pasted text without a word, so these fields have none: they keep all of it,
 *  a line under the field says when it is too long, and the form asks refuse() before it sends (as GitHub does). */
window.FieldRoom = (() => {
    const rooms = new WeakMap(), number = n => n.toLocaleString('en-US');
    let notes = 0;
    /** Why the text does not fit, or ''. Counted as the server does: whole characters, without spaces at the ends. */
    function wrong(field) {
        const { most, say } = rooms.get(field), length = field.value.length > most ? [...field.value.trim()].length : 0;
        return length > most ? say(number(most), number(length)) : '';
    }
    /** `say(most, length)` is the sentence, the same as the server's. Call it when the field stands in its form and has its text. */
    function watch(field, most, say) {
        const note = document.createElement('p');
        note.className = 'field-wrong';
        note.setAttribute('role', 'status');
        note.id = 'field-wrong-' + ++notes;
        field.setAttribute('aria-describedby', note.id);
        rooms.set(field, { most, say });
        (field.closest('label') || field).after(note);
        const draw = () => {
            const why = wrong(field);
            if (note.textContent !== why) note.textContent = why;
            field.setAttribute('aria-invalid', String(!!why));
        };
        field.addEventListener('input', draw);
        draw();
    }
    /** true: the text is too long, nothing may be sent. The person is taken to the field; the reason stands under it. */
    function refuse(field) {
        if (!wrong(field)) return false;
        field.focus();
        return true;
    }
    return { watch, refuse };
})();

/** Waiting for the app, everywhere the person waits for it: every request goes through window.fetch, so this is where all
 *  pages meet. As VS Code's progress bar and Slack's busy button:
 *  1. A change the person started (any request but a read, sent while a pressed button is the person's last act) makes that
 *     button busy (aria-busy, and clicks on it do nothing) until the answer is there: a second click can't do it twice.
 *  2. A request the person waits for that takes longer than 300 ms shows a thin bar at the top of the window.
 *  3. After 10 s: "Still working. The other computer is slow." with Cancel, and Retry for a read.
 *  Requests the page makes by itself (polls, reads after a message from the server) stay quiet: the person didn't ask.
 *  A notice of beginActivity() says that the person waits, also long after the last click: 2 and 3 then hold for what is
 *  asked in the same step, before or after it. */
window.Waiting = (() => {
    const SLOW = 300, STILL = 10000;
    const QUIET = /\/api\/(overview|version_check|heartbeat|owner\/|workspace-use\/live\/pull)/;
    // Sent with POST, but no act of a button: lookups while a list is shown or a name is typed, and what an open file sends by
    // itself (its text while the person types, the cursor, news, closing). The button pressed last has nothing to do with them.
    const ITSELF = /\/api\/(find\/|shared\/(name|preview)|workspace-use\/(read|seen|summary|live\/(?!feedback|git|index)))/;
    let pressed = null, waits = 0, bar = null, slowTimer = 0;
    // A busy button takes no click (also Enter and Space on it, which click). Registered first, so it runs before the others.
    document.addEventListener('click', e => {
        const b = e.target.closest?.('[data-waiting]');
        if (b) { e.preventDefault(); e.stopImmediatePropagation(); return; }
        pressed = e.target.closest?.('button, [role=button], summary, a[href]') || null;
    }, true);
    document.addEventListener('keydown', e => { if (!['Enter', ' '].includes(e.key)) pressed = null; }, true);  // typing is another act
    document.addEventListener('input', e => { if (e.isTrusted) pressed = null; }, true);  // so is pasting with the mouse, dictating or dropping text
    function show(on) {
        if (!bar) {
            bar = document.createElement('div');
            bar.id = 'app-progress';
            bar.setAttribute('role', 'progressbar');
            bar.setAttribute('aria-label', 'Working…');
            bar.hidden = true;
            document.body.append(bar);
        }
        bar.hidden = !on;
    }
    function begin() {
        waits++;
        if (waits === 1) slowTimer = setTimeout(() => show(true), SLOW);
        return () => { if (--waits === 0) { clearTimeout(slowTimer); show(false); } };
    }
    function hold(button) {
        if (!button || button.dataset.waiting) return () => {};
        const before = button.getAttribute('aria-busy');
        button.dataset.waiting = '1';
        button.setAttribute('aria-busy', 'true');
        return () => {
            delete button.dataset.waiting;
            if (before === null) button.removeAttribute('aria-busy'); else button.setAttribute('aria-busy', before);
        };
    }
    function still(read, retry, cancel) {
        const notice = document.createElement('div');
        notice.className = 'toast toast--visible app-still';
        notice.setAttribute('role', 'status');
        const button = (label, act) => Object.assign(document.createElement('button'), { type: 'button', className: 'review-plain', textContent: label, onclick: act });
        notice.append('Still working. The other computer is slow. ', ...(read ? [button('Retry', retry)] : []), ' ', button('Cancel', cancel));
        (window.toastStack?.() || document.querySelector('dialog:modal') || document.body).appendChild(notice);
        return () => notice.remove();
    }
    let step = null;  // what is asked, and whether a notice stands for it, until the running function has ended
    function thisStep() {
        if (!step) { step = { noticed: false, quiet: [] }; queueMicrotask(() => { step = null; }); }
        return step;
    }
    function asked() {
        thisStep().noticed = true;
        step.quiet.splice(0).forEach(wait => wait());
    }
    const native = window.fetch;
    window.fetch = function (input, init = {}) {
        const url = String(input?.url ?? input), method = String(init?.method || input?.method || 'GET').toUpperCase();
        if (QUIET.test(url)) return native.call(this, input, init);
        const read = method === 'GET' || method === 'HEAD';
        const own = init?.signal, active = navigator.userActivation?.isActive;
        let waited = active || thisStep().noticed, over = false;
        const release = waited ? [begin()] : [];
        if (active) release.push(hold(!read && !ITSELF.test(url) && pressed?.isConnected ? pressed : null));
        let control, stillOff = () => {}, timer = 0;
        const patience = () => {
            clearTimeout(timer);
            if (waited) timer = setTimeout(() => {
                stillOff = still(read, () => { stillOff(); retried = true; control.abort(); }, () => { stillOff(); control.abort(new DOMException('Cancelled', 'AbortError')); });
            }, STILL);
        };
        if (!waited) thisStep().quiet.push(() => { if (!over) { waited = true; release.push(begin()); patience(); } });
        const attempt = () => {
            control = new AbortController();
            patience();
            const signal = own ? AbortSignal.any([own, control.signal]) : control.signal;  // a cancelled wait ends at once, whatever the layer below does with the signal
            let off;
            const stopped = new Promise((_, fail) => {
                const end = () => fail(signal.reason ?? new DOMException('Aborted', 'AbortError'));
                signal.addEventListener('abort', end, { once: true });
                off = () => signal.removeEventListener('abort', end);
            });
            return Promise.race([native.call(window, input, { ...init, signal }), stopped]).finally(off);
        };
        let retried = false;
        const run = async () => {
            for (;;) {
                retried = false;
                try { return await attempt(); } catch (error) { if (!retried) throw error; }
                finally { clearTimeout(timer); stillOff(); }
            }
        };
        return run().finally(() => { over = true; release.forEach(off => off()); });
    };
    /** For what is asked over the WebSocket: the same bar and the same busy button until the function it gives is called. */
    function act(button) {
        const release = [begin(), hold(button)];
        return () => release.splice(0).forEach(off => off());
    }
    return { busy: () => waits > 0, act, asked };
})();

// Keep the original button contents and accessible name, including icons and shortcuts.
window.Busy = (() => {
    const pending = new WeakSet(), running = new Set();
    // A button is what it says, in the line it stands in. Other words in that line are a new state: its button is a new one.
    const line = b => [...(b.parentElement?.childNodes || [])].filter(n => !n.matches?.('button')).map(n => n.textContent).join('|');
    const keyOf = b => [b.closest('section, dialog')?.getAttribute('aria-label') || '', line(b), b.getAttribute('aria-label') || '', b.textContent].join('\n');
    function lock(button, held) {
        const previous = button.getAttribute('aria-busy');
        pending.add(button);
        button.disabled = true;
        button.setAttribute('aria-busy', 'true');
        held.push(() => {
            pending.delete(button);
            button.disabled = false;
            if (previous === null) button.removeAttribute('aria-busy');
            else button.setAttribute('aria-busy', previous);
        });
    }
    /** `button` takes no click and shows that it works (style.css) until `work`, then `after` (reading the page anew), have ended. */
    async function run(button, label, work, after) {
        if (button && (pending.has(button) || button.disabled)) return;
        const done = window.beginActivity(label), held = [], own = button?.parentElement && { key: keyOf(button), held };
        if (own) running.add(own);
        if (button) lock(button, held);
        try {
            const got = await work();
            running.delete(own);  // what is drawn from here on knows the answer
            await after?.();
            return got;
        } finally {
            running.delete(own);
            done();
            held.forEach(free => free());
        }
    }
    /** A list was drawn again: the same button, in the same state, of an action not answered yet stays locked. */
    function redrawn(box) {
        if (!running.size) return;
        for (const b of box.querySelectorAll('button')) {
            if (b.disabled) continue;
            const key = keyOf(b);
            for (const one of running) if (one.key === key) { lock(b, one.held); break; }
        }
    }
    // Forms with several controls already manage their own disabled state.
    const wait = (label, result) => run(null, label, () => result);
    return { run, wait, redrawn, is: button => pending.has(button) };
})();

// A button that was used with the keyboard is often gone when its answer has come: the list was drawn again, or the row went away.
// The keyboard then goes on at the same button as it looks now, or at the row that took its place, instead of at the top of the page.
(() => {
    const CONTROL = 'button, a[href], input, select, textarea, summary, [tabindex]';
    const usable = e => e.matches(CONTROL) && e.tabIndex >= 0 && !e.disabled && !e.closest('[inert]') && e.checkVisibility({ visibilityProperty: true });
    const first = e => usable(e) ? e : [...e.querySelectorAll(CONTROL)].find(usable);
    const words = e => e.getAttribute('aria-label') || e.title || e.textContent.trim();
    const name = e => e.id || e.dataset.id || e.dataset.key || e.textContent.trim().slice(0, 40);
    let used = null, given = null, timer = 0;

    function stop() { clearInterval(timer); used = null; }
    function remember(at) {
        const around = [];
        for (let e = at; e.parentElement && e !== document.body; e = e.parentElement) {
            around.push({ row: e, name: name(e), box: e.parentElement, n: [...e.parentElement.children].indexOf(e) });
        }
        used = { words: words(at), tag: at.tagName, around, until: performance.now() + 30000 };
        timer = setInterval(look, 120);
    }
    function look() {
        const now = document.activeElement, at = used.around[0].row;
        if (performance.now() > used.until) return stop();
        if (at.isConnected && (now === at || at.disabled)) return;  // its answer has not come yet
        if (now && now !== document.body && now.checkVisibility({ visibilityProperty: true })) return stop();  // the keyboard is somewhere one sees: nothing to repair
        const step = used.around.find(s => s.box.isConnected && s.box.checkVisibility({ visibilityProperty: true }) && first(s.box));
        if (!step) return;
        if (step.box === document.body && usable(document.getElementById('input'))) {  // a window closed with everything in it
            stop();
            return document.getElementById('input').focus({ preventScroll: true });
        }
        const rows = [...step.box.children], same = rows.find(e => name(e) === step.name);
        const again = same && [...same.querySelectorAll(used.tag), same].find(e => usable(e) && words(e) === used.words);
        const near = [...rows.slice(step.n), ...rows.slice(0, step.n).reverse()];
        const next = again || same && first(same) || near.map(first).find(Boolean);
        stop();
        given = next;
        next?.focus({ preventScroll: true });
    }
    document.addEventListener('pointerdown', stop, true);
    document.addEventListener('keydown', e => {
        // A key that is held down presses a button once, also the one that took the place of the button before. Enter in a
        // form's text field sends the form (HTML implicit submission): held down, it sends it once too, also after the
        // page moved the keyboard into the field (a refusal that points at the field to fix).
        if (e.repeat && (e.target === given || (e.key === 'Enter' || e.key === ' ') && e.target.closest?.('button, a, summary, [role=button]')
            || e.key === 'Enter' && e.target.form && e.target.matches?.('input'))) { e.preventDefault(); return; }
        if (e.repeat) return;
        given = null;
        stop();
        if ((e.key === 'Enter' || e.key === ' ') && e.target.matches?.('button, a, summary, [role=button], input[type=checkbox], input[type=radio]')
            || e.key === 'Escape' && e.target.matches?.(CONTROL)) remember(e.target);
    }, true);
})();
