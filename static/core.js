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

// Make Hub available globally during the transition period.
// Once all modules use ES imports, this can be removed.
window.Hub = Hub;

// Only explicit user actions show progress. Short requests never flash a notice.
window.beginActivity = function (text) {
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

// Keep the original button contents and accessible name, including icons and shortcuts.
window.Busy = (() => {
    const pending = new WeakSet();
    async function run(button, label, work) {
        if (button && (pending.has(button) || button.disabled)) return;
        const previous = button?.getAttribute('aria-busy');
        const done = window.beginActivity(label);
        if (button) {
            pending.add(button);
            button.disabled = true;
            button.setAttribute('aria-busy', 'true');
        }
        try {
            return await work();
        } finally {
            done();
            if (button) {
                pending.delete(button);
                button.disabled = false;
                if (previous === null) button.removeAttribute('aria-busy');
                else button.setAttribute('aria-busy', previous);
            }
        }
    }
    // Forms with several controls already manage their own disabled state.
    const wait = (label, result) => run(null, label, () => result);
    return { run, wait, is: button => pending.has(button) };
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
        if (now && now !== document.body && now.checkVisibility()) return stop();
        const step = used.around.find(s => s.box.isConnected && s.box.checkVisibility() && first(s.box));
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
        // A key that is held down presses a button once, also the one that took the place of the button before.
        if (e.repeat && (e.target === given || (e.key === 'Enter' || e.key === ' ') && e.target.closest?.('button, a, summary, [role=button]'))) { e.preventDefault(); return; }
        if (e.repeat) return;
        given = null;
        stop();
        if ((e.key === 'Enter' || e.key === ' ') && e.target.matches?.('button, a, summary, [role=button], input[type=checkbox], input[type=radio]')
            || e.key === 'Escape' && e.target.matches?.(CONTROL)) remember(e.target);
    }, true);
})();
