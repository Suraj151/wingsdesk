// Things to ask, beside the message box on a wide window: three at a time, the rest slide past.
// A click writes the sentence into the message box with its real # tag. Nothing is sent.
(function () {
    'use strict';
    const $ = id => document.getElementById(id);
    const WIDE = 1180, EVERY = 6000, SHOWN = 3;
    let items = [], at = 0, track = null, box = null, held = false, drawn = '';
    let resting = 0;

    function el(tag, className, text) {
        const e = document.createElement(tag);
        e.className = className;
        if (text) e.textContent = text;
        return e;
    }

    // A part in [brackets] is an example. It is selected after the click, so typing replaces it.
    function ideas(jobs, spaces) {
        const about = (kind, before, target, after) => ({ kind, before, target, after });
        const say = (kind, text) => ({ kind, before: text, target: null, after: '' });
        const rules = window.tagRules?.().length || 0;
        const lists = [
            jobs.flatMap(j => j.ready ? [about('Job', 'Show me what you did in ', j, '')] : [about('Job', 'What’s left on ', j, '?')]),
            spaces.flatMap(w => [about('Workspace', 'Show me the changes in ', w, ''), about('Workspace', 'How do I run ', w, '?'),
                about('Workspace', 'Explain the most important file in ', w, '')]),
            [say('Rule', 'Make a rule: [run the tests before you say it is done]'),
                ...(rules ? [say('Rule', 'Which rules do you follow in this channel?')] : [])],
            [...(spaces[0] ? [about('Session', 'Start a Code Review of ', spaces[0], '')] : []),
                say('Session', 'Start a Brainstorm about [how new users can start faster]'),
                ...(spaces[0] ? [about('Session', 'Start a Bug Hunt on ', spaces[0], '')] : [])],
            [say('Job', 'Make a job for [the next thing to build]'),
                ...($('empty-chat')?.hidden === false ? [] : [say('Chat', 'What did we decide in this channel?')])],
        ];
        const mixed = [];  // one of each kind in turn, so that no kind hides the others
        for (let i = 0; lists.some(l => l[i]); i++) for (const l of lists) if (l[i]) mixed.push(l[i]);
        return mixed;
    }

    const sentence = s => (s.before + (s.target ? '#' + s.target.label : '') + s.after).replace(/[[\]]/g, '');

    function use(s) {
        const input = $('input'), draft = input.value.trimEnd(), start = draft ? draft.length + 1 : 0;
        if (window.activeSessionNow?.()) return;
        if (!draft) window.Tags.clear();
        if (s.target) window.Tags.add(s.target);
        input.value = (draft ? draft + ' ' : '') + sentence(s);
        input.focus();
        const from = s.before.indexOf('['), to = s.before.indexOf(']') - 1;
        if (from >= 0) input.setSelectionRange(start + from, start + to);
        else input.setSelectionRange(input.value.length, input.value.length);
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }

    function row(s, copy) {
        const b = el('button', 'suggestion');
        b.type = 'button';
        b.append(el('span', 'suggestion-kind', s.kind), el('span', 'suggestion-text', sentence(s)));
        b.title = 'Write into the message box: ' + sentence(s);
        if (copy) { b.tabIndex = -1; b.setAttribute('aria-hidden', 'true'); }
        b.onclick = () => use(s);
        return b;
    }

    function place(smooth) {
        track.classList.toggle('sliding', smooth);
        track.style.transform = `translateY(calc(${-at} * var(--suggestion-step)))`;
        // Only the three in view can be reached. The others are hidden when the slide is over.
        const shown = i => i >= at && i < at + SHOWN, rest = () => [...track.children].forEach((b, i) => { b.style.visibility = shown(i) ? '' : 'hidden'; });
        [...track.children].forEach((b, i) => { b.tabIndex = shown(i) ? 0 : -1; if (shown(i)) b.style.visibility = ''; });
        clearTimeout(resting);
        if (smooth) resting = setTimeout(rest, 310); else rest();
    }

    function move(by) {
        if (items.length <= SHOWN) return;
        if (by < 0 && at === 0) { at = items.length; place(false); track.getBoundingClientRect(); }
        at += by;
        place(true);
        if (at >= items.length) {  // the first three stand once more at the end: go back to them unseen
            at = 0;
            setTimeout(() => { if (at === 0) place(false); }, 320);
        }
    }

    function build() {
        box = el('section', 'suggestions');
        box.id = 'suggestions';
        box.setAttribute('aria-label', 'Things you can ask');
        const head = el('div', 'suggestions-head'), view = el('div', 'suggestions-view');
        const arrow = (text, name, by) => {
            const b = el('button', 'suggestions-arrow', text);
            b.type = 'button';
            b.title = name;
            b.setAttribute('aria-label', name);
            b.onclick = () => move(by);
            return b;
        };
        head.append(el('span', '', 'You can ask'), arrow('↑', 'Previous', -1), arrow('↓', 'Next', 1));
        track = el('div', 'suggestions-track');
        view.append(track);
        box.append(head, view);
        box.onmouseenter = () => { held = true; };
        box.onmouseleave = () => { held = false; };
        document.querySelector('footer').append(box);
        setInterval(() => {
            if (held || document.hidden || box.hidden || $('input').value || box.contains(document.activeElement)
                || !document.body.classList.contains('wide-composer') || matchMedia('(prefers-reduced-motion: reduce)').matches
                || document.documentElement.dataset.motion === 'reduce') return;
            move(1);
        }, EVERY);
    }

    // jobs and spaces: [{type, id, name, label}] of this channel. null: nothing to suggest here.
    function show(jobs, spaces) {
        if (!box) build();
        box.hidden = !jobs;
        fit();
        if (!jobs) return;
        const found = ideas(jobs, spaces), key = JSON.stringify(found);
        if (key === drawn) return;
        drawn = key;
        items = found;
        at = 0;
        track.replaceChildren(...items.map(s => row(s)), ...(items.length > SHOWN ? items.slice(0, SHOWN).map(s => row(s, true)) : []));
        place(false);
    }

    function fit() {
        const footer = document.querySelector('footer'), wide = !!box && !box.hidden && footer.clientWidth >= WIDE;
        document.body.classList.toggle('wide-composer', wide);
        if (wide) footer.style.setProperty('--strip-height', (document.querySelector('.ov-strip')?.offsetHeight || 0) + 'px');
    }

    const watch = new ResizeObserver(() => requestAnimationFrame(fit));
    watch.observe(document.querySelector('footer'));
    document.addEventListener('DOMContentLoaded', () => { const strip = document.querySelector('.ov-strip'); if (strip) watch.observe(strip); });

    window.Suggestions = { show, fit };
})();
