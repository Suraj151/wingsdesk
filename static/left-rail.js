// left-rail.js -- The left panel folds to a narrow rail of icons, so a page in the middle gets the width.
// Folded, the panel keeps its own elements: the same counts and dots stay up to date (side-lists.js, channels.js),
// only the words are hidden by CSS (left-rail.css). Fold with its button (above Channels, or at the bottom: a setting), Ctrl+B, or by dragging its edge
// narrower than SNAP (channels.js, setupChannelSidebarGrip). Remembered in localStorage.
(function () {
    'use strict';
    const KEY = 'wingsdesk-channel-sidebar-folded', PLACE = 'wingsdesk-fold-button', SNAP = 120;
    const $ = id => document.getElementById(id);
    const folded = () => document.body.classList.contains('side-folded');
    const typing = t => t?.closest?.('input, textarea, select, [contenteditable=""], [contenteditable="true"], .xterm, .cm-editor');

    /** `persist`: false while a drag is still going on. */
    function fold(on, persist = true) {
        document.body.classList.toggle('side-folded', on);
        const b = $('side-rail-toggle');
        if (b) {
            b.setAttribute('aria-expanded', String(!on));
            b.title = b.ariaLabel = on ? 'Open the left panel (Ctrl+B)' : 'Fold the left panel to icons (Ctrl+B)';
        }
        if (!on) flyout(false);
        if (persist) localStorage.setItem(KEY, on ? '1' : '0');
        if (!on) window.SideLists?.draw();
    }

    /** The button itself moves, so the Tab key reaches it where it is seen. */
    function place(where) {
        const side = $('channel-sidebar'), b = $('side-rail-toggle'), low = where === 'bottom';
        b.classList.toggle('at-bottom', low);
        if (low) $('side-foot').after(b); else side.prepend(b);
    }

    /** Sessions have no page of their own: folded, their list opens beside the rail. */
    function flyout(on) {
        const list = $('session-dock-list');
        if (!list) return;
        list.classList.toggle('rail-flyout', on);
        $('session-dock')?.querySelector('.side-fold')?.setAttribute('data-flyout', on ? 'open' : '');
        if (on) list.querySelector('button, a')?.focus();
    }

    // Folded, a heading is an icon that opens its place in the middle; the rail stays folded.
    const OPEN = {
        'channel-sidebar-list': () => window.AllChannels?.open(),
        'session-dock-list': () => flyout(!$('session-dock-list').classList.contains('rail-flyout')),
        'side-skill': () => window.Skills?.open(),
        'side-job': () => window.showAllJobs?.(),
        'side-workspace': () => window.pageButton?.('changes-panel', true),
    };

    /** The name with its number, on pointing and for the keyboard. */
    function name(button) {
        const said = button.textContent.replace(/\s+/g, ' ').trim();
        button.title = said;
    }

    function init() {
        const side = $('channel-sidebar'), toggle = $('side-rail-toggle');
        if (!side || !toggle) return;
        toggle.onclick = () => fold(!folded());
        const setting = $('setting-fold-place');
        const kept = localStorage.getItem(PLACE) === 'bottom' ? 'bottom' : 'top';
        place(kept);
        if (setting) {
            setting.value = kept;
            setting.addEventListener('change', () => { localStorage.setItem(PLACE, setting.value); place(setting.value); });
        }
        side.addEventListener('click', e => {
            if (!folded()) return;
            const head = e.target.closest('.side-fold');
            if (head) {
                const go = OPEN[head.getAttribute('aria-controls')];
                if (!go) return;
                e.preventDefault();
                e.stopImmediatePropagation();
                if (head.getAttribute('aria-controls') !== 'session-dock-list') flyout(false);
                go();
                return;
            }
            if (!e.target.closest('#session-dock-list')) flyout(false);
        }, true);
        side.addEventListener('pointerover', e => { const h = folded() && e.target.closest('.side-fold'); if (h) name(h); });
        side.addEventListener('focusin', e => { const h = folded() && e.target.closest('.side-fold'); if (h) name(h); });
        document.addEventListener('click', e => { if (!e.target.closest?.('#channel-sidebar')) flyout(false); });
        document.addEventListener('keydown', e => {
            if (e.key === 'Escape' && $('session-dock-list')?.classList.contains('rail-flyout')) {
                e.preventDefault();
                flyout(false);
                $('session-dock')?.querySelector('.side-fold')?.focus();
                return;
            }
            // Ctrl+B as in VS Code. In a text field Ctrl+B makes text bold (composer.js), so it stays there.
            if (e.defaultPrevented || e.isComposing || e.repeat || e.altKey || e.shiftKey || !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'b') return;
            if (typing(e.target) || side.classList.contains('hidden') || document.querySelector('dialog:modal')) return;
            e.preventDefault();
            fold(!folded());
            if (!side.contains(document.activeElement)) return;
            toggle.focus();
        });
        fold(localStorage.getItem(KEY) === '1', false);
    }

    window.LeftRail = { SNAP, fold, folded, init };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
