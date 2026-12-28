// all-channels.js -- "All channels": every channel as a card in the middle, with search, sort, Open, Rename and Delete.
// Opened from the row under the channel list, from the Channels icon of the folded rail (left-rail.js),
// or from "All" in the top bar when the channels are there (always at phone width, 760 px or less).
// Thousands of channels stay fast: at most PAGE more cards are drawn each time the end of the list comes into view.
// Stable selectors for tests: .channel-card[data-channel], buttons [data-action="open|rename|delete|leave|forget"], .channel-card-members.
(function () {
    'use strict';
    const PAGE = 100;
    const $ = id => document.getElementById(id);
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const label = name => window.Shared?.label(name) ?? name;
    const team = name => !!window.Shared?.host(name);
    const own = name => name !== 'general' && !window.Shared?.is(name);  // the left panel's rule for Rename and Delete

    let page = null;  // { dialog, list, more, search, sort, shown, names, renaming }

    /** The last message of each channel among the loaded ones, in one pass: message ids grow with time. */
    function lastMessages() {
        const last = new Map(), day = new Map();
        for (const m of $('messages')?.children || []) {
            const ch = m.dataset.channel;
            if (!ch) continue;
            if (m.classList.contains('date-divider')) { day.set(ch, m.dataset.date); continue; }
            if (!m.dataset.id) continue;
            last.set(ch, { id: Number(m.dataset.id), when: [day.get(ch), m.querySelector('.msg-time')?.textContent].filter(Boolean).join(' ') });
        }
        return last;
    }

    /** Kept in one function so a shared search box can replace it later: plain text, any case. */
    function matches(name, text) {
        return !text || (label(name) + ' ' + name).toLowerCase().includes(text.toLowerCase());
    }

    function sorted() {
        const last = lastMessages(), text = page.search.value.trim();
        const names = window.channelNames().filter(n => matches(n, text));
        const byName = (a, b) => label(a).localeCompare(label(b));
        names.sort(page.sort.value === 'activity' ? (a, b) => (last.get(b)?.id || 0) - (last.get(a)?.id || 0) || byName(a, b) : byName);
        page.last = last;
        return names;
    }

    function action(text, kind, run, danger) {
        const b = el('button', 'channel-card-action' + (danger ? ' danger' : ''), text);
        b.type = 'button';
        b.dataset.action = kind;
        b.onclick = run;
        return b;
    }

    function renameBox(card, name) {
        const box = el('div', 'channel-card-rename'), input = el('input');
        input.value = name;
        input.maxLength = window.CHANNEL_NAME_MOST || 100;
        input.setAttribute('aria-label', `New name for #${name}`);
        const done = () => { page.renaming = null; draw(); };
        const save = () => { if (!input.readOnly && !window.Channels.rename(name, input.value, box, done, () => input.focus())) input.focus(); };
        input.oninput = () => window.Channels.cleanName(input);
        input.onkeydown = e => {
            if (e.key === 'Enter') { e.preventDefault(); save(); }
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); if (!input.readOnly) done(); }
        };
        box.append(el('span', 'channel-card-hash', '#'), input, action('Save', 'save', save), action('Cancel', 'cancel', done));
        card.querySelector('.channel-card-name').replaceWith(box);
        card.querySelector('.channel-card-actions').hidden = true;
        requestAnimationFrame(() => { input.focus(); input.select(); });
    }

    function card(name) {
        const c = el('div', 'channel-card' + (name === window.activeChannel ? ' active' : ''));
        c.dataset.channel = name;
        c.setAttribute('role', 'listitem');
        const unread = window.channelUnread?.[name] || 0, last = page.last.get(name);
        const top = el('div', 'channel-card-top');
        top.append(el('strong', 'channel-card-name', '# ' + label(name)));
        if (unread) {
            const u = el('span', 'channel-card-unread', unread > 99 ? '99+' : String(unread));
            u.title = u.ariaLabel = `${unread} unread`;
            top.append(u);
        }
        const ended = window.Shared?.ended(name);
        const kind = ended ? `Team channel of ${window.Shared.host(name)}, ${ended}` : team(name) ? (window.Shared.is(name) ? `Team channel, hosted by ${window.Shared.host(name)}` : 'Team channel, you host it') : 'Private';
        const facts = el('div', 'channel-card-facts');
        facts.append(el('span', 'channel-card-kind' + (team(name) ? ' team' : ''), kind));
        const people = team(name) && !ended ? window.Shared.memberCount?.(name) : null;
        if (people != null) facts.append(el('span', 'channel-card-members', people === 1 ? '1 member' : `${people} members`));
        facts.append(el('span', 'channel-card-when', last ? `Last message ${last.when || '#' + last.id}` : 'No messages loaded'));
        const acts = el('div', 'channel-card-actions');
        acts.append(action('Open', 'open', () => { page.dialog.close(); window.switchChannel(name); window.writeHere?.(); }));
        if (own(name)) {
            acts.append(action('Rename', 'rename', () => { page.renaming = name; renameBox(c, name); }),
                action('Delete', 'delete', () => window.deleteChannel(name), true));
        }
        if (ended) acts.append(action('Remove from my list', 'forget', () => window.Shared.offTheList(name)));
        else if (window.Shared?.is(name) && window.Shared.leave) acts.append(action('Leave', 'leave', () => window.Shared.leave(name), true));
        c.append(top, facts, acts);
        if (page.renaming === name) renameBox(c, name);
        return c;
    }

    /** Draws the first cards again; `keep`: the list stays where it was scrolled and as long as it was. */
    function draw(keep = true) {
        if (!page) return;
        const focused = document.activeElement, at = page.dialog.contains(focused) && focused.closest('.channel-card')?.dataset.channel;
        const action = focused?.dataset?.action, scroll = page.list.scrollTop;
        page.names = sorted();
        if (!keep) page.shown = PAGE;
        page.list.replaceChildren(...page.names.slice(0, page.shown).map(card));
        if (!page.names.length) page.list.append(el('p', 'channel-cards-none', page.search.value.trim() ? 'No channel matches.' : 'No channels.'));
        page.count.textContent = page.search.value.trim() ? `${page.names.length} of ${window.channelNames().length}` : String(page.names.length);
        page.list.append(page.more);
        page.more.hidden = page.shown >= page.names.length;
        page.list.scrollTop = keep ? scroll : 0;
        if (at) (page.list.querySelector(`.channel-card[data-channel="${CSS.escape(at)}"] [data-action="${action}"]`) || page.list.querySelector(`.channel-card[data-channel="${CSS.escape(at)}"] button`) || page.search).focus({ preventScroll: true });
        else if (page.dialog.contains(focused) && !focused.isConnected) page.search.focus({ preventScroll: true });
    }

    /** The next cards, when the end of the list comes into view. */
    function more() {
        if (!page || page.shown >= page.names.length) return;
        const next = page.names.slice(page.shown, page.shown + PAGE);
        page.shown += next.length;
        page.more.before(...next.map(card));
        page.more.hidden = page.shown >= page.names.length;
    }

    function open() {
        if (page?.dialog.open) { page.search.focus(); return; }
        const d = el('dialog', 'all-channels');
        d.id = 'all-channels-page';
        d.setAttribute('aria-labelledby', 'all-channels-title');
        const head = el('div', 'all-channels-head'), back = el('button', 'all-channels-back', '← Back to chat');
        back.type = 'button';
        back.onclick = () => d.close();
        const title = el('h2', '', 'All channels '), count = el('span', 'side-count');
        title.id = 'all-channels-title';
        title.append(count);
        const add = el('button', 'all-channels-add', '+ New channel');
        add.type = 'button';
        add.onclick = e => { d.close(); window.Shared?.addMenu ? window.Shared.addMenu(e) : window.showChannelCreateDialog?.(); };
        head.append(back, title, add);
        const tools = el('div', 'all-channels-tools'), search = el('input'), sort = el('select');
        search.type = 'search';
        search.placeholder = 'Find a channel';
        search.setAttribute('aria-label', 'Find a channel by name');
        sort.setAttribute('aria-label', 'Sort channels');
        sort.append(new Option('Name', 'name'), new Option('Last message', 'activity'));
        sort.value = localStorage.getItem('wingsdesk-all-channels-sort') || 'name';
        tools.append(search, sort);
        const list = el('div', 'channel-cards'), moreRow = el('p', 'channel-cards-more', 'More channels…');
        list.setAttribute('role', 'list');
        list.setAttribute('aria-label', 'Channels');
        d.append(head, tools, list);
        page = { dialog: d, list, more: moreRow, search, sort, count, shown: PAGE, names: [], last: new Map(), renaming: null };
        search.oninput = () => draw(false);
        sort.onchange = () => { localStorage.setItem('wingsdesk-all-channels-sort', sort.value); draw(false); };
        const watch = new IntersectionObserver(es => { if (es.some(e => e.isIntersecting)) more(); }, { root: list, rootMargin: '400px' });
        watch.observe(moreRow);
        d.addEventListener('close', () => { watch.disconnect(); if (page?.dialog !== d) return; page = null; document.getElementById('side-all-channels')?.setAttribute('aria-expanded', 'false'); });
        if (!window.openReader?.(d)) { page = null; return; }
        document.getElementById('side-all-channels')?.setAttribute('aria-expanded', 'true');
        draw(false);
        search.focus();
    }

    let waiting = 0;
    /** The channels or their counts changed: the page and the row's number follow, once per frame. */
    function changed() {
        waiting ||= requestAnimationFrame(() => {
            waiting = 0;
            const row = $('side-all-channels'), n = window.channelNames?.().length || 0;
            if (row) row.textContent = n > 1 ? `All channels (${n})` : 'All channels';
            if (page && !page.renaming) draw();
        });
    }

    /** With the channels in the top bar (a phone, or that layout chosen), the left panel's row is hidden: the bar gets its own. */
    function topEntry() {
        const plus = $('channel-add-btn');
        if (!plus || $('channel-all-btn')) return;
        const b = el('button', 'channel-add channel-all', 'All');
        b.type = 'button';
        b.id = 'channel-all-btn';
        b.title = 'All channels';
        b.setAttribute('aria-label', 'All channels');
        b.setAttribute('aria-haspopup', 'dialog');
        b.onclick = open;
        plus.after(b);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', topEntry); else topEntry();

    window.AllChannels = { open, changed, matches };
})();
