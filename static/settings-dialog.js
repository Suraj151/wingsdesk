// Settings dialog: a categorised, searchable home for the settings that used to
// live in the top-bar strip (#settings-bar).
// - The existing controls are MOVED here (same ids, same listeners), so the save
//   logic in chat.js, desktop.js and channels.js keeps working unchanged.
// - Only real settings appear. Owner-only flows (approvals, pairing, launch
//   reviews) are linked, never duplicated.
// - If this file fails to load, toggleSettings() in chat.js falls back to the strip.
(function () {
    'use strict';

    var CATEGORIES = [
        ['general', 'General'],
        ['appearance', 'Appearance'],
        ['sounds', 'Notifications & sounds'],
        ['history', 'Chat & history'],
        ['agents', 'Agents'],
        ['rules', 'Rules'],
        ['shortcuts', 'Keyboard shortcuts'],
        ['desktop', 'Desktop app'],
        ['about', 'About'],
    ];

    var ROOM = 'This changes it for everyone in this WingsDesk.';

    // Existing controls, moved from the strip. `move` is the element that is
    // relocated (defaults to the control itself).
    var SETTINGS = [
        { cat: 'general', id: 'setting-username', label: 'Name',
          note: 'The name your messages are sent as.',
          help: 'Agents see this name and use it when they @mention you. Up to 20 letters, numbers, _ or -. Saved when you leave the field or press Enter.' },
        { cat: 'general', id: 'member-status', label: 'Your status',
          note: 'Shared with members of your channels. Automatic switches to Away after five minutes without activity in WingsDesk.',
          help: 'Choose a status to keep it until you select Automatic again. Appear offline changes your dot only. Messages and typing are still visible. Busy leaves notifications on.' },
        { cat: 'general', id: 'setting-picture', label: 'Your picture',
          note: 'Shown beside your name. Without one, people see the first letter of your name.',
          help: 'The middle square of the picture is used. People see it in the channels you share with them. The picture is kept by WingsDesk on this computer and by the computers that host channels you joined.' },
        { cat: 'general', id: 'setting-subtitle', label: 'This server', room: true,
          note: 'A short label shown next to the name WingsDesk.',
          help: 'Use it to tell several WingsDesk servers apart, for example in window and tab titles. Up to 40 characters. Leave it empty to show nothing.' },
        { cat: 'agents', id: 'setting-default-recipients', label: 'Messages without a name',
          note: 'Who answers when you do not tag or choose anyone.',
          help: 'Everyone asks all running agents in the channel. “Nobody, show Ask buttons” sends the message and lets you pick an agent under it. “The agent I asked last” carries on with the same one. A choice made in the “To” button beside Send comes first, and so does a typed @name. Saved on this device.' },
        { cat: 'agents', id: 'setting-hops', move: function () { return byId('setting-hops').closest('.sched-num-wrap'); },
          label: 'Agent replies in a row', room: true,
          note: 'How often agents may answer each other before they pause.',
          help: 'This stops agents from talking to each other without end. Any message from you lets them go on and starts the count again. Range 1 to 1,000. The default is 100.' },
        { cat: 'rules', id: 'setting-rules-refresh', label: 'Remind agents of the rules', room: true,
          note: 'How often agents get the rules again.',
          help: 'In long work agents can forget the rules. A reminder every few messages helps, and uses a little more of your agent plan. “Only when a rule changes” sends them once after each change.' },

        { cat: 'appearance', id: 'appearance-theme', label: 'Theme',
          note: 'Colour scheme for this device.',
          help: 'Saved in this browser or desktop app only, so each device can have its own look. “Follow system” switches between Default dark and Light with your operating system.' },
        { cat: 'appearance', id: 'appearance-accent', label: 'Accent',
          note: 'Highlight colour for buttons, links and your messages.',
          help: 'Changes the accent used across the interface. Agent colours are not affected. Saved on this device.' },
        { cat: 'appearance', id: 'setting-font', label: 'Font', room: true,
          note: 'The kind of letters used in the chat.',
          help: 'Sets the typeface of the chat, for everyone who opens this WingsDesk.' },
        { cat: 'appearance', id: 'appearance-size', label: 'Text size',
          note: 'Base text size for this device.',
          help: 'Scales the chat text. In the desktop app you can also zoom the whole window with Ctrl + and Ctrl −. Saved on this device.' },
        { cat: 'appearance', id: 'appearance-density', label: 'Spacing',
          note: 'Space between messages and buttons.',
          help: 'Compact fits more messages on screen, Spacious adds breathing room. Saved on this device.' },
        { cat: 'appearance', id: 'setting-contrast', label: 'Contrast', room: true,
          note: 'High contrast makes text and borders stronger.',
          help: 'Raises the contrast of text and borders for readability, for everyone who opens this WingsDesk.' },
        { cat: 'appearance', id: 'appearance-motion', label: 'Animations',
          note: 'Turn movement on the screen on or off.',
          help: '“Follow system” respects your operating system’s reduced-motion setting. “Reduced” turns transitions off. The desktop app never runs endless animations either way.' },
        { cat: 'appearance', id: 'setting-channel-sidebar', label: 'Channels',
          note: 'Show channels in the left panel or in a top bar.',
          help: 'The left panel suits many channels; the top bar saves width. Saved on this device.' },
        { cat: 'appearance', id: 'setting-fold-place', label: 'Fold panel button',
          note: 'Where the button that folds the left panel is.',
          help: 'Top puts it above Channels, Bottom under Settings. Ctrl+B folds and opens the panel in both cases. Saved on this device.' },
        { cat: 'appearance', id: 'appearance-reset', label: 'Reset appearance',
          note: 'Restore theme, accent, text size, spacing and animations.',
          help: 'Puts this device’s appearance settings back to their defaults. Font and Contrast, which are the same for everyone, are not changed.' },

        { cat: 'history', id: 'setting-history', label: 'History', room: true,
          note: 'Messages per channel loaded when WingsDesk opens.',
          help: 'Limits how many past messages are sent to the page when it connects. Lower values open faster when there are many messages. Nothing is deleted. “All” loads up to 10,000 messages per channel.' },
        { cat: 'history', id: 'import-history-btn', move: function () { return document.querySelector('.settings-history-btns'); },
          label: 'Export or import history',
          note: 'Save all messages as a .zip, or add those of another one.',
          help: 'Export downloads messages, jobs, rules and summaries as a zip archive. Import adds an exported archive to this WingsDesk. Duplicate messages are skipped.' },
    ];

    // Notes for the sound rows, which chat.js rebuilds whenever agents change.
    var SOUND_TEXT = {
        'default': ['Default sound', 'Played for new messages while this window is in the background.',
                    'Used for every agent that has no sound of its own. Choose None to silence message sounds. Saved on this device.'],
        'cross-channel': ['Background alerts', 'Played for new messages in another channel.',
                          'A softer cue while you are looking at a different channel, so you know something arrived elsewhere. Saved on this device.'],
    };

    var SHORTCUTS = [
        ['Chat', [
            ['Enter', 'Send the message'],
            ['Shift+Enter', 'New line in the message'],
            ['↑ / ↓', 'Move through the @mention or / command menu'],
            ['Tab or Enter', 'Pick the highlighted @mention or command'],
            ['Esc', 'Close a menu, cancel a reply or close a dialog'],
            ['1 – 9', 'Choose an answer on the latest question card (when not typing)'],
            ['← / →', 'Previous or next image in the image viewer'],
            ['Ctrl+,', 'Open Settings'],
        ]],
        ['Desktop app', [
            ['Ctrl+K', 'Quick actions'],
            ['Ctrl+,', 'Settings'],
            ['Ctrl++ or Ctrl+=', 'Zoom in'],
            ['Ctrl+-', 'Zoom out'],
            ['Ctrl+0', 'Actual size'],
            ['Ctrl+R or F5', 'Reload page'],
        ], true],
    ];

    function byId(id) { return document.getElementById(id); }
    function el(tag, cls, text) {
        var n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text != null) n.textContent = text;
        return n;
    }
    function isDesktop() { return document.documentElement.classList.contains('desktop'); }

    var dialog, show, nav, panels = {}, search, empty, built = false, uid = 0, current = 'general';

    // A setting row: label, one-line note, control, and an expandable "?" paragraph.
    function row(opts) {
        var n = ++uid;
        var wrap = el('div', 'sd-setting');
        var head = el('div', 'sd-head');
        var label = el(opts.forId ? 'label' : 'span', 'sd-label', opts.label);
        if (opts.forId) label.htmlFor = opts.forId;
        head.appendChild(label);
        if (opts.room) head.appendChild(el('span', 'sd-badge', 'Everyone'));
        var helpBtn = el('button', 'sd-help-btn', '?');
        helpBtn.type = 'button';
        helpBtn.setAttribute('aria-expanded', 'false');
        helpBtn.setAttribute('aria-controls', 'sd-help-' + n);
        helpBtn.setAttribute('aria-label', 'More about ' + opts.label);
        head.appendChild(helpBtn);
        var note = el('p', 'sd-note', opts.note);
        note.id = 'sd-note-' + n;
        var control = el('div', 'sd-control');
        var help = el('p', 'sd-help', opts.help + (opts.room ? ' ' + ROOM : ''));
        help.id = 'sd-help-' + n;
        help.hidden = true;
        helpBtn.addEventListener('click', function () {
            var open = helpBtn.getAttribute('aria-expanded') !== 'true';
            helpBtn.setAttribute('aria-expanded', String(open));
            help.hidden = !open;
        });
        wrap.append(head, note, control, help);
        wrap.dataset.search = (opts.label + ' ' + opts.note + ' ' + opts.help + ' ' + (opts.extra || '')).toLowerCase();
        return { wrap: wrap, control: control, noteId: note.id };
    }

    function describe(control, noteId) {
        if (!control) return;
        var ids = (control.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean);
        if (ids.indexOf(noteId) < 0) ids.push(noteId);
        control.setAttribute('aria-describedby', ids.join(' '));
    }

    function optionText(select) {
        return select && select.options ? Array.prototype.map.call(select.options, function (o) { return o.textContent; }).join(' ') : '';
    }

    function addMoved(s) {
        var control = byId(s.id);
        if (!control) return;
        var target = s.move ? s.move() : control;
        if (!target) return;
        var r = row({ label: s.label, note: s.note, help: s.help, room: s.room, extra: optionText(control),
                      forId: control.tagName === 'BUTTON' ? null : s.id });
        r.control.appendChild(target);
        describe(control, r.noteId);
        if (s.id === 'import-history-btn') {
            var exp = target.querySelector('button:not(#import-history-btn)');
            if (exp) describe(exp, r.noteId);
        }
        panels[s.cat].body.appendChild(r.wrap);
    }

    // Sound rows are rebuilt by chat.js (buildSoundSettings) whenever agents change.
    // Decorate each new row with a label, note and "?" without touching its select.
    function decorateSounds(container) {
        Array.prototype.forEach.call(container.querySelectorAll('.sound-row:not([data-sd])'), function (sr) {
            sr.dataset.sd = '1';
            var select = sr.querySelector('select');
            var name = select ? select.dataset.agent : '';
            var label = sr.querySelector('.sound-label');
            var text = SOUND_TEXT[name] || [label ? label.textContent : name,
                'Sound for new messages from this agent.',
                '“Use default” follows the Default sound. Choose None to silence this agent only. Saved on this device.'];
            if (select) select.id = 'sound-' + String(name).replace(/[^a-z0-9_-]/gi, '_');
            var r = row({ label: text[0], note: text[1], help: text[2], forId: select ? select.id : null,
                          extra: 'sound notification alert ' + optionText(select) });
            if (label) label.remove();
            r.wrap.classList.add('sd-sound');
            sr.appendChild(r.wrap);
            r.control.appendChild(select);
            describe(select, r.noteId);
            sr.dataset.search = r.wrap.dataset.search;
            delete r.wrap.dataset.search;
        });
        if (search && search.value) filter();
    }

    function linkRow(cat, opts) {
        var r = row(opts);
        var btn = el('button', 'sd-btn', opts.button);
        btn.type = 'button';
        btn.addEventListener('click', opts.action);
        r.control.appendChild(btn);
        describe(btn, r.noteId);
        panels[cat].body.appendChild(r.wrap);
        return r;
    }

    // Open an existing dialog by clicking its own button (logic stays in overview.js).
    function openVia(toggleId) {
        return function () {
            var t = byId(toggleId);
            if (!t || t.hidden || t.disabled) return;
            close();
            t.click();
        };
    }

    function buildRules() {
        linkRow('rules', {
            label: 'Rules of this channel', button: 'Open Rules…',
            note: 'Add, change or archive the rules agents follow here.',
            help: 'Rules belong to a channel. The Rules page lists them with drafts and archived ones. Settings only links to it.',
            action: openVia('rules-toggle') });
    }

    function buildAgents() {
        var ov = byId('overview-toggle');
        var ap = byId('approvals-toggle');
        var r1 = linkRow('agents', {
            label: 'Agent overview and next-launch settings', button: 'Open Agents…',
            note: 'Live status per agent, plus settings for its next launch.',
            help: 'The Agents dialog shows what each agent is doing and lets you request next-launch changes such as the permission mode. Launch changes go through the paired owner review there; Settings only links to it.',
            action: openVia('overview-toggle') });
        var r2 = linkRow('agents', {
            label: 'Approvals', button: 'Open Approvals…',
            note: 'Permission requests from agents.',
            help: 'Paired requests can be answered in the Approvals dialog. Tool prompts that moved to a terminal must be answered in that agent’s terminal. Pairing and approvals are not changed from Settings.',
            action: openVia('approvals-toggle') });
        var providers = el('div', 'sd-setting');
        panels.agents.body.appendChild(providers);
        function showProviders() {
            providers.replaceChildren();
            if (typeof workspaceProviders === 'undefined') return;
            Object.values(workspaceProviders).forEach(function (p) {
                providers.appendChild(el('p', 'sd-note', p.label + (p.installed ? ' · installed' : ' · not installed')));
            });
            providers.dataset.search = providers.textContent.toLowerCase();
            providers.hidden = !providers.childElementCount;
        }
        dialog.addEventListener('sd-open', showProviders);
        showProviders();
        // Mirror the header buttons: if a link target is hidden (e.g. in an embedded view), hide the link.
        function sync() {
            r1.wrap.hidden = !ov || ov.hidden;
            r2.wrap.hidden = !ap || ap.hidden;
        }
        sync();
        dialog.addEventListener('sd-open', sync);
    }

    function buildShortcuts() {
        var body = panels.shortcuts.body;
        body.appendChild(el('p', 'sd-intro', 'Read-only list of the shortcuts available in this window.'));
        SHORTCUTS.forEach(function (group) {
            if (group[2] && !isDesktop()) return;
            var sec = el('div', 'sd-setting sd-keys');
            sec.appendChild(el('h4', 'sd-label', group[0]));
            var dl = el('dl');
            var words = [group[0]];
            group[1].forEach(function (k) {
                var dt = el('dt'); dt.appendChild(el('kbd', null, k[0]));
                dl.append(dt, el('dd', null, k[1]));
                words.push(k[0], k[1]);
            });
            sec.appendChild(dl);
            sec.dataset.search = ('shortcut keyboard key ' + words.join(' ')).toLowerCase();
            body.appendChild(sec);
        });
    }

    function buildDesktop() {
        var body = panels.desktop.body;
        var r = row({ label: 'Approval notifications', forId: 'sd-desktop-notify',
            note: 'Desktop notification when an agent waits for approval.',
            help: 'Same switch as “Notifications” in the tray menu. It lasts until the app is restarted.' });
        var box = el('input');
        box.type = 'checkbox';
        box.id = 'sd-desktop-notify';
        r.control.appendChild(box);
        describe(box, r.noteId);
        r.wrap.hidden = true;
        body.appendChild(r.wrap);
        box.addEventListener('change', function () {
            var api = window.pywebview && window.pywebview.api;
            if (!api || !api.notifications) return;
            Busy.run(box, 'Saving notifications…', () => api.notifications(box.checked)).then(function (on) {
                if (typeof on === 'boolean') box.checked = on;
            }).catch(function () {});
        });
        dialog.addEventListener('sd-open', function () {
            var api = window.pywebview && window.pywebview.api;
            if (!api || !api.notifications) { r.wrap.hidden = true; return; }
            Promise.resolve(api.notifications()).then(function (on) {
                r.wrap.hidden = typeof on !== 'boolean';
                if (typeof on === 'boolean') box.checked = on;
            }).catch(function () { r.wrap.hidden = true; });
        });
        var z = row({ label: 'Zoom', note: 'Use the View menu, or Ctrl + / Ctrl − / Ctrl 0.',
            help: 'Zoom scales the whole window and is remembered. It is set from the View menu rather than here.' });
        z.control.appendChild(el('span', 'sd-value', 'View → Zoom in / Zoom out / Actual size'));
        body.appendChild(z.wrap);
        linkRow('desktop', { label: 'Reload page', button: 'Reload',
            note: 'Reload the chat page without restarting the app.',
            help: 'Picks up new chat styles and scripts. Your draft and scroll position are not kept. Same as View → Reload page (Ctrl+R).',
            action: function () { location.reload(); } });
    }

    function buildAbout() {
        var body = panels.about.body;
        var dl = el('dl', 'sd-about');
        function add(k, v) {
            var dd = el('dd', null, v);
            dl.append(el('dt', null, k), dd);
            return dd;
        }
        var version = add('Version', '…');
        var update = add('Updates', '…');
        add('Mode', isDesktop() ? 'Desktop app' : 'Browser');
        add('Server', location.host);
        add('Settings storage', 'Room settings are saved on the server. Appearance, sounds and channel layout are saved on this device.');
        var sec = el('div', 'sd-setting');
        sec.appendChild(dl);
        sec.dataset.search = 'about version update diagnostics mode server storage';
        body.appendChild(sec);
        var fetched = false;
        dialog.addEventListener('sd-open', function () {
            if (fetched || current !== 'about') return;
            fetched = true;
            (window.Held && window.Held.fetch || fetch)('/api/version_check', { headers: { 'X-Session-Token': window.__SESSION_TOKEN__ || '' } })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (d) {
                    if (!d) throw new Error('no data');
                    version.textContent = d.current || 'unknown';
                    update.textContent = { current: 'Up to date', update_available: 'Update available: ' + d.latest,
                        upstream_update: 'A newer version is available from the project: ' + d.latest }[d.state] || 'Unknown';
                })
                .catch(function () { version.textContent = 'unknown'; update.textContent = 'Unknown'; fetched = false; });
        });
    }

    function select(cat, focus) {
        current = cat;
        Array.prototype.forEach.call(nav.children, function (b) {
            var on = b.dataset.cat === cat;
            b.setAttribute('aria-selected', String(on));
            b.tabIndex = on ? 0 : -1;
            if (on && focus) b.focus();
        });
        filter();
        dialog.dispatchEvent(new Event('sd-open'));
    }

    // Empty query: show the chosen category. Otherwise show matches from every category.
    function filter() {
        var q = (search.value || '').trim().toLowerCase();
        var terms = q.split(/\s+/).filter(Boolean);
        var any = false;
        dialog.classList.toggle('sd-searching', !!terms.length);
        Object.keys(panels).forEach(function (cat) {
            var p = panels[cat];
            if (p.unavailable) { p.section.hidden = true; return; }
            var count = 0;
            p.body.querySelectorAll('[data-search]').forEach(function (n) {
                var match = terms.every(function (t) { return n.dataset.search.indexOf(t) >= 0; });
                n.classList.toggle('sd-nomatch', !match);
                if (match && !n.hidden) count++;
            });
            var visible = terms.length ? count > 0 : cat === current;
            p.section.hidden = !visible;
            if (visible) any = true;
            var tab = nav.querySelector('[data-cat="' + cat + '"]');
            if (tab) tab.classList.toggle('sd-dim', !!terms.length && !count);
        });
        empty.hidden = any;
    }

    function build() {
        if (built) return;
        var bar = byId('settings-bar');
        if (!bar || !byId('setting-username')) return;
        built = true;

        dialog = byId('settings-dialog');
        show = window.toolPage(dialog);
        search = el('input', 'sd-search');
        search.type = 'search';
        search.id = 'settings-search';
        search.placeholder = 'Search settings';
        search.setAttribute('aria-label', 'Search settings');
        search.autocomplete = 'off';
        var layout = el('div', 'sd-layout');
        nav = el('div', 'sd-nav');
        nav.setAttribute('role', 'tablist');
        nav.setAttribute('aria-orientation', 'vertical');
        nav.setAttribute('aria-label', 'Settings categories');
        var main = el('div', 'sd-main');
        empty = el('p', 'sd-empty', 'No settings match your search.');
        empty.hidden = true;
        empty.setAttribute('role', 'status');

        CATEGORIES.forEach(function (c) {
            var tab = el('button', 'sd-tab', c[1]);
            tab.type = 'button';
            tab.id = 'sd-tab-' + c[0];
            tab.dataset.cat = c[0];
            tab.setAttribute('role', 'tab');
            tab.setAttribute('aria-controls', 'sd-panel-' + c[0]);
            tab.addEventListener('click', function () {
                if (search.value) { search.value = ''; }
                select(c[0]);
            });
            nav.appendChild(tab);
            var section = el('section', 'sd-panel');
            section.id = 'sd-panel-' + c[0];
            section.setAttribute('role', 'tabpanel');
            section.setAttribute('aria-labelledby', tab.id);
            section.appendChild(el('h3', 'sd-panel-title', c[1]));
            var body = el('div', 'sd-panel-body');
            section.appendChild(body);
            main.appendChild(section);
            panels[c[0]] = { section: section, body: body, tab: tab };
        });
        main.appendChild(empty);
        layout.append(nav, main);
        var page = el('div', 'tool-body sd-body');
        page.append(search, layout);
        dialog.append(page);

        SETTINGS.forEach(addMoved);
        if (window.Shared?.nearby) {
            var nearby = row({label: 'Team invitations', note: 'On by default after you set your name. Anyone on this network can see your name and device nickname while this is on.',
                help: 'Allow direct invites from people on this network or this computer. Turn it off to stop being listed. Forget a device if it no longer belongs to that person.',
                extra: 'find me nearby visibility blocked unblock discover nickname'});
            panels.general.body.firstElementChild.after(nearby.wrap);
            window.Shared.nearby.setup(nearby);
        }
        var sounds = byId('sound-settings');
        if (sounds) {
            panels.sounds.body.appendChild(sounds);
            decorateSounds(sounds);
            new MutationObserver(function () { decorateSounds(sounds); }).observe(sounds, { childList: true });
        }
        buildAgents();
        buildRules();
        buildShortcuts();
        if (isDesktop()) buildDesktop();
        else { panels.desktop.unavailable = true; panels.desktop.tab.hidden = true; }
        buildAbout();
        // The strip is now empty; keep it hidden and inert (chat.js still references it).
        bar.classList.add('hidden');
        bar.hidden = true;

        nav.addEventListener('keydown', function (e) {
            var tabs = Array.prototype.filter.call(nav.children, function (t) { return !t.hidden; });
            var i = tabs.indexOf(document.activeElement);
            if (i < 0) return;
            var next = { ArrowDown: i + 1, ArrowRight: i + 1, ArrowUp: i - 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
            if (next === undefined) return;
            e.preventDefault();
            next = (next + tabs.length) % tabs.length;
            search.value = '';
            select(tabs[next].dataset.cat, true);
        });
        search.addEventListener('input', filter);
        dialog.addEventListener('close', function () {
            var t = byId('settings-toggle');
            if (t) { t.classList.remove('active'); t.setAttribute('aria-expanded', 'false'); }
        });
        var toggle = byId('settings-toggle');
        if (toggle) {
            toggle.setAttribute('aria-haspopup', 'dialog');
            toggle.setAttribute('aria-controls', 'settings-dialog');
            toggle.setAttribute('aria-expanded', 'false');
        }
        select('general');
    }

    function open(cat) {
        build();
        if (!dialog) return false;
        search.value = '';
        current = cat && panels[cat] && !panels[cat].unavailable ? cat : CATEGORIES[0][0];
        show();
        select(current);
        var t = byId('settings-toggle');
        if (t) { t.classList.add('active'); t.setAttribute('aria-expanded', 'true'); }
        search.focus();
        return true;
    }
    function close() {
        if (dialog && dialog.open) {
            // Blur first so text fields save (chat.js saves on blur).
            if (dialog.contains(document.activeElement)) document.activeElement.blur();
            dialog.close();
            var t = byId('settings-toggle');
            if (t && !document.querySelector('#app-main > .center-reader[open]')) t.focus();
        }
    }
    function toggle() {
        pageButton('settings-page');
        return true;
    }
    (window.PageStart = window.PageStart || {})['settings-page'] = {
        at: function () { return current === CATEGORIES[0][0] && !search.value; },
        show: function () { open(); }
    };

    // Keep custom room values when a select lacks that option (e.g. font "serif",
    // history_limit 300 or a hand-edited rules_refresh_interval). Without the option the select reads as
    // '' and saveSettings(), which sends every field, would reset it to its fallback.
    function keepOption(id, value) {
        var s = byId(id);
        if (!s || value === undefined || value === null || value === '') return;
        value = String(value);
        if (Array.prototype.some.call(s.options, function (o) { return o.value === value; })) return;
        var o = el('option', null, value + ' (current)');
        o.value = value;
        o.dataset.custom = '1';
        s.appendChild(o);
    }
    if (typeof window.applySettings === 'function') {
        var applySettings = window.applySettings;
        window.applySettings = function (data) {
            if (data) {
                keepOption('setting-font', data.font);
                keepOption('setting-history', data.history_limit);
                keepOption('setting-rules-refresh', data.rules_refresh_interval);
            }
            return applySettings.apply(this, arguments);
        };
    }

    // Ctrl+, (Cmd+, on macOS) opens Settings in the browser. The desktop app has a
    // matching WingsDesk menu item.
    document.addEventListener('keydown', function (e) {
        if (e.key !== ',' || !(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || e.isComposing) return;
        var other = document.querySelector('dialog:modal');
        if (other) return;
        e.preventDefault();
        open();
    });

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', build);
    else build();

    window.SettingsDialog = { open: open, close: close, toggle: toggle };
})();
