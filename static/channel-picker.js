// channel-picker.js -- The one field for choosing channels: type a name and pick it, or tick all channels.
// Every place where a person chooses channels uses it (rules, skills, sessions, Send to…, the filter of the Rules page), so it works with three channels and with three hundred:
// only the chosen channels are shown, never the whole list as ticks or tags.
(function () {
    'use strict';

    // Every channel change that waits for the server goes through here (the × of a tag, a row of the list, Approve, Save),
    // so the waiting looks the same everywhere, the way Slack and GitHub labels do it: the control turns into a small
    // spinning ring, the tag around it is dimmed with aria-busy="true", and a second click sends nothing.
    // `key` names the change as 'group|item' (for example 'rule::4|ops'): while one change of a group waits, the other
    // controls of that group send nothing (a second × would send the list without the first change), a list drawn again
    // meanwhile draws the same control waiting, and the answer clears every control of that key that is on the page then.
    const waiting = new Set();
    const group = key => key.split('|')[0];
    function mark(control, on) {
        control.disabled = on;
        control.classList.toggle('is-pending', on);
        for (const e of [control, control.closest('.channel-tag')]) {
            if (!e) continue;
            if (on) e.setAttribute('aria-busy', 'true'); else e.removeAttribute('aria-busy');
        }
    }
    function pending(control, on, key) {
        if (!key) return mark(control, on);
        for (const k of new Set([key, group(key)])) waiting[on ? 'add' : 'delete'](k);
        if (on) return mark(control, true);
        mark(control, false);
        for (const other of document.querySelectorAll('button.is-pending[data-pending-key]')) {
            if (other.dataset.pendingKey === key) mark(other, false);
        }
    }
    function button(parent, label, run, name, key) {
        const b = document.createElement('button');
        b.type = 'button';
        b.textContent = label;
        if (name) b.setAttribute('aria-label', name);
        if (key) b.dataset.pendingKey = key;
        b.onclick = async e => {
            e.stopPropagation();
            if (b.disabled || (key && waiting.has(group(key)))) return;
            pending(b, true, key);
            try { await run(); } finally { pending(b, false, key); }
        };
        parent.append(b);
        if (key && waiting.has(key)) mark(b, true);
        return b;
    }

    /** A channel with an × of its own: a click on the name removes nothing. */
    function tag(parent, label, remove, name, key) {
        const box = document.createElement('span');
        box.className = 'channel-tag';
        box.append(label);
        parent.append(box);
        if (remove) button(box, '×', remove, name, key);
        return box;
    }

    let count = 0;
    /** One field for channels.
     *  all, channels   what is chosen now
     *  label           the words of the tick for every channel; '' leaves the tick out
     *  virtual       window large selections inside the bounded workspace field
     *  one             true: a single channel. The field gives way to it; × brings the field back
     *  open            true: the list stays in sight, for a window that does nothing else
     *  find            the name of the text field for a screen reader; hint: the pale words in it
     *  names()         the channels that can be chosen, read at every search: a new or renamed channel is there at once
     *  show(c)         how a channel is written; team(c): is it a team channel
     *  save(places)    optional: every change is saved at once and the chosen channels are shown elsewhere. Without it the form reads
     *                  `box.selection()`, after `box.problem()` has nothing to say
     *  close()         optional: Escape closes the field
     *  before          with `save`: the own channels chosen when the tick was turned on. Turned off again, it goes back to them
     *  everywhere, teamNote   optional hints */
    function make({ all, channels, label = 'All channels', names, show: write = c => '#' + c, team = () => false, save, close, before = [], everywhere = '', teamNote = '',
        virtual = false, one = false, open = false, find = 'Find a channel', hint: pale = 'Find a channel…' }) {
        const box = document.createElement('div');
        box.className = 'channel-picker';
        box.onclick = e => e.stopPropagation();
        box.innerHTML = `
            <label><input type="checkbox"> <span></span></label>
            <div class="channel-picker-chosen"></div>
            <div class="channel-picker-lookup">
                <input type="text" role="combobox" aria-label="Find a channel" aria-autocomplete="list"
                       aria-expanded="false" autocomplete="off" placeholder="Find a channel…">
                <div class="channel-picker-options" role="listbox" hidden></div>
            </div>
            <span class="channel-picker-hint" role="status"></span>`;
        const every = box.querySelector('input'), chosen = box.querySelector('.channel-picker-chosen');
        const lookup = box.querySelector('.channel-picker-lookup'), input = lookup.querySelector('input');
        const options = lookup.querySelector('.channel-picker-options'), hint = box.querySelector('.channel-picker-hint');
        options.id = 'channel-picker-options-' + ++count;
        box.querySelector('label span').textContent = label;
        if (!label) box.querySelector('label').remove();
        box.classList.toggle('open', open);
        input.setAttribute('aria-label', find);
        input.placeholder = pale;
        input.setAttribute('aria-controls', options.id);
        options.setAttribute('aria-label', 'Channels');
        every.checked = all;
        let selected = channels.slice(), index = 0, busy = false;
        /** Why a form can't be sent yet: a name typed but not chosen, or a chosen channel that is gone. */
        box.problem = () => {
            if (every.checked) return '';
            if (input.value.trim()) return `Choose “${input.value.trim()}” from the list of channels, or empty that field.`;
            const available = new Set(names());
            const gone = selected.find(c => !available.has(c));
            return gone ? `${write(gone)} no longer exists. Remove it, then choose another channel.` : '';
        };
        box.selection = () => ({all: every.checked, channels: every.checked ? selected.filter(team) : selected.slice()});
        /** From outside: other channels, without telling anybody. */
        box.set = next => { selected = next.slice(); input.value = ''; show(); hide(); };
        function hide() {
            if (open) return;
            if (!options.hidden) advise();
            options.hidden = true;
            input.setAttribute('aria-expanded', 'false');
            input.removeAttribute('aria-activedescendant');
        }
        function highlight(i) {
            const rows = options.children;
            index = (i + rows.length) % rows.length;
            for (const row of rows) row.setAttribute('aria-selected', String(row === rows[index]));
            input.setAttribute('aria-activedescendant', rows[index].id);
            rows[index].scrollIntoView({block: 'nearest'});
        }
        function search() {
            const query = input.value.trim().replace(/^#/, '').toLowerCase();
            const used = new Set(selected);
            options.replaceChildren();
            // The name itself comes first, then names that begin with it: Enter takes the first, so #ops never becomes #devops.
            const rank = c => { const at = [write(c).replace(/^#/, ''), c].map(n => n.toLowerCase()); return at.includes(query) ? 0 : at.some(n => n.startsWith(query)) ? 1 : at.some(n => n.includes(query)) ? 2 : 3; };
            const found = names().filter(c => !used.has(c)).map(c => [rank(c), c]).filter(([r]) => r < 3);
            if (query) found.sort((a, b) => a[0] - b[0]);
            for (const [, c] of found) {
                const row = button(options, write(c) + (team(c) ? ' · Team' : ''), () => names().includes(c) ? change([...selected, c]) : search());  // gone or renamed meanwhile
                row.id = options.id + '-' + options.childElementCount;
                row.dataset.channel = c;
                row.setAttribute('role', 'option');
                row.tabIndex = -1;
                row.onmousedown = e => e.preventDefault();
                if (options.childElementCount === 200) break;  // it scrolls; more can only be found by typing
            }
            options.hidden = false;
            input.setAttribute('aria-expanded', 'true');
            advise(!options.childElementCount);
            if (options.childElementCount) highlight(0);
            else {
                input.removeAttribute('aria-activedescendant');
                options.textContent = 'No matching channels';
            }
        }
        /** The line under the field. `none`: the search found nothing. */
        function advise(none = false) {
            const text = none ? 'No matching channels' : [
                every.checked ? everywhere : '',
                save && all && !every.checked && !before.length ? `Pick a channel to replace ${label}.` : '',
                !save && teamNote && selected.some(team) ? teamNote : '',
            ].filter(Boolean).join(' ');
            if (hint.textContent !== text) hint.textContent = text;
        }
        // The selection remains authoritative even when only a few rows are mounted.
        const rowHeight = 34;
        let canvas;
        function paint() {
            const first = Math.max(0, Math.floor(chosen.scrollTop / rowHeight) - 4);
            const end = Math.min(selected.length, first + 16); // viewport capped at 180px
            for (const row of Array.from(canvas.children)) {
                const i = +row.dataset.index;
                if ((i < first || i >= end) && !row.contains(document.activeElement)) row.remove();
            }
            for (let i = first; i < end; i++) {
                if (canvas.querySelector('[data-index="' + i + '"]')) continue;
                const c = selected[i], text = write(c);
                const row = tag(canvas, text, () => change(selected.filter(n => n !== c)), 'Remove from ' + text);
                const title = document.createElement('span');
                title.textContent = text;
                row.firstChild.replaceWith(title);
                row.dataset.index = i;
                const after = Array.from(canvas.children).find(other => +other.dataset.index > i);
                if (after) canvas.insertBefore(row, after);
                row.style.top = i * rowHeight + 'px';
                row.title = text;
                row.setAttribute('role', 'listitem');
                row.setAttribute('aria-posinset', i + 1);
                row.setAttribute('aria-setsize', selected.length);
                row.querySelector('button').onkeydown = e => {
                    const target = {Home:0, End:selected.length-1, ArrowDown:i+1, ArrowUp:i-1}[e.key];
                    if (!Number.isInteger(target)) return;
                    e.preventDefault();
                    if (target < 0 || target >= selected.length) return;
                    chosen.scrollTop = target * rowHeight;
                    paint();
                    canvas.querySelector('[data-index="' + target + '"] button').focus();
                };
            }
        }
        // A local choice appends or removes one channel. External changes may reorder or rename any of them.
        function show(previous) {
            lookup.hidden = every.checked || (one && selected.length > 0);
            if (!save) {
                if (virtual && selected.length > 200 && !every.checked) {
                    if (!canvas) {
                        canvas = document.createElement('div');
                        canvas.className = 'channel-picker-virtual';
                        canvas.setAttribute('role', 'list');
                        chosen.replaceChildren(canvas);
                        chosen.onscroll = paint;
                    }
                    canvas.style.height = selected.length * rowHeight + 'px';
                    canvas.replaceChildren();
                    paint();
                    advise();
                    return;
                }
                if (canvas) {
                    chosen.onscroll = null;
                    canvas = previous = null;
                }
                let start = 0;
                if (previous && !every.checked) {
                    const removed = previous.findIndex((c, i) => c !== selected[i]);
                    if (removed >= 0) chosen.children[removed].remove();
                    start = chosen.childElementCount;
                } else chosen.replaceChildren();
                for (const c of box.selection().channels.slice(start)) {
                    const text = write(c);
                    tag(chosen, text, () => change(selected.filter(n => n !== c)), 'Remove from ' + text);
                }
            }
            advise();
        }
        async function change(next) {
            if (busy) return;
            if (save) {
                busy = box.used = true;
                every.disabled = input.readOnly = true;
                const added = next.filter(c => !selected.includes(c)), dropped = selected.filter(c => !next.includes(c));
                hide();  // the list would lie over the line that says what is being saved
                box.setAttribute('aria-busy', 'true');
                box.classList.add('saving');
                hint.classList.add('is-pending');
                hint.textContent = added.length === 1 && !dropped.length ? `Adding ${write(added[0])}…`
                    : dropped.length === 1 && !added.length ? `Removing ${write(dropped[0])}…` : 'Saving…';
                let ok = false;
                try { ok = await save({all: every.checked, channels: every.checked ? next.filter(team) : next}); } finally {
                    busy = false;
                    every.disabled = input.readOnly = false;
                    box.removeAttribute('aria-busy');
                    box.classList.remove('saving');
                    hint.classList.remove('is-pending');
                    hint.textContent = '';
                }
                if (ok) {  // it stays open for the next channel; the list is drawn again in a moment
                    selected = next;
                    all = every.checked;
                    input.value = '';
                    show();
                    box.quiet();
                    return;
                }
                every.checked = all;  // the field shows again what the server has: the tick and the channels as they were
                show();
                if (every.checked) every.focus();
                else { input.focus(); search(); }
                hint.textContent = 'Not saved. Try again.';
                return;
            }
            const previous = selected;
            selected = next;
            input.value = '';
            show(previous);
            box.dispatchEvent(new Event('change'));
            if (lookup.hidden && !every.checked) chosen.querySelector('button')?.focus();
            else if (!every.checked) { input.focus(); if (open) search(); else hide(); }  // an open list drops what was chosen
        }
        every.onchange = () => {
            hide();
            show();
            if (every.checked && save && !all) {
                before.splice(0, before.length, ...selected.filter(c => !team(c)));
                change(selected);
            } else if (save && all && !every.checked && before.length) change([...selected.filter(team), ...before]);
            else if (!every.checked) input.focus();
        };
        input.oninput = input.onfocus = search;
        input.onclick = () => { if (options.hidden) search(); };
        input.onblur = hide;
        input.onkeydown = e => {
            if (e.isComposing || busy || (e.key === 'Enter' && (e.ctrlKey || e.metaKey))) return;  // Ctrl+Enter sends the form
            if (e.key === 'Escape' && !options.hidden && !open) {  // an open list stays: Escape goes on to close the field
                e.preventDefault();
                e.stopPropagation();
                hide();
            } else if (e.key === 'Backspace' && !save && !input.value && selected.length && !e.repeat) {
                e.preventDefault();
                change(selected.slice(0, -1));
            } else if (['ArrowUp', 'ArrowDown'].includes(e.key)) {
                e.preventDefault();
                if (options.hidden) search();
                else if (options.childElementCount) highlight(index + (e.key === 'ArrowUp' ? -1 : 1));
            } else if (e.key === 'Enter') {
                e.preventDefault();
                if (!options.hidden) options.children[index]?.click();
            }
        };
        box.onkeydown = e => {
            if (e.key !== 'Escape' || e.defaultPrevented || !close) return;
            e.preventDefault();
            e.stopPropagation();
            close();
        };
        box.quiet = () => { box.focusPicker(); hide(); };
        box.focusPicker = () => (every.checked ? every : input).focus();
        show();
        if (open) search();
        return box;
    }

    window.ChannelPicker = { make, button, tag, pending };
})();
