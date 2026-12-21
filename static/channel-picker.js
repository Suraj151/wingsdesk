// channel-picker.js -- The one field for choosing channels: type a name and pick it, or tick all channels.
// Every place where a person chooses channels uses it (rules, skills, sessions, Send to…, the filter of the Rules page), so it works with three channels and with three hundred:
// only the chosen channels are shown, never the whole list as ticks or tags.
(function () {
    'use strict';

    function button(parent, label, run, name) {
        const b = document.createElement('button');
        b.type = 'button';
        b.textContent = label;
        if (name) b.setAttribute('aria-label', name);
        b.onclick = async e => {
            e.stopPropagation();
            b.disabled = true;
            try { await run(); } finally { b.disabled = false; }
        };
        parent.append(b);
        return b;
    }

    /** A channel with an × of its own: a click on the name removes nothing. */
    function tag(parent, label, remove, name) {
        const box = document.createElement('span');
        box.className = 'channel-tag';
        box.append(label);
        if (remove) button(box, '×', remove, name);
        parent.append(box);
        return box;
    }

    let count = 0;
    /** One field for channels.
     *  all, channels   what is chosen now
     *  label           the words of the tick for every channel; '' leaves the tick out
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
        one = false, open = false, find = 'Find a channel', hint: pale = 'Find a channel…' }) {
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
            const gone = selected.find(c => !names().includes(c));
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
            const places = box.selection().channels;
            hint.textContent = none ? 'No matching channels' : [
                every.checked ? everywhere : '',
                save && all && !every.checked && !before.length ? `Pick a channel to replace ${label}.` : '',
                !save && places.some(team) ? teamNote : '',
            ].filter(Boolean).join(' ');
        }
        function show() {
            lookup.hidden = every.checked || (one && selected.length > 0);
            chosen.replaceChildren();
            const places = box.selection().channels;
            if (!save) for (const c of places) {
                tag(chosen, write(c), () => change(selected.filter(n => n !== c)), 'Remove from ' + write(c));
            }
            advise();
        }
        async function change(next) {
            if (busy) return;
            if (save) {
                busy = box.used = true;
                every.disabled = input.readOnly = true;
                const ok = await save({all: every.checked, channels: every.checked ? next.filter(team) : next});
                busy = false;
                every.disabled = input.readOnly = false;
                if (ok) {  // it stays open for the next channel; the list is drawn again in a moment
                    selected = next;
                    all = every.checked;
                    input.value = '';
                    show();
                    box.quiet();
                    return;
                }
                every.checked = false;
                show();
                input.focus();
                search();
                return;
            }
            selected = next;
            input.value = '';
            show();
            box.dispatchEvent(new Event('change'));
            if (lookup.hidden && !every.checked) chosen.querySelector('button')?.focus();
            else if (!every.checked) { input.focus(); hide(); }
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
            if (e.key === 'Escape' && !options.hidden) {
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

    window.ChannelPicker = { make, button, tag };
})();
