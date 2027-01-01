// A scheduled message: change its words or its time, or delete it after one question.
(function () {
    'use strict';
    const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
    const button = (text, act, cls = 'review-plain') => { const b = el('button', cls, text); b.type = 'button'; b.onclick = act; return b; };
    const PEN = '<svg width="13" height="13" viewBox="0 0 16 16" fill="none"><path d="M3 13l.6-2.8L10.5 3.3a1 1 0 011.4 0l.8.8a1 1 0 010 1.4L5.8 12.4 3 13z" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>';

    function dialog(title) {
        const d = el('dialog', 'review-share schedule-dialog'), h = el('h2', '', title);
        h.id = 'schedule-dialog-title';
        d.setAttribute('aria-labelledby', h.id);
        d.append(h);
        d.onclose = () => d.remove();
        document.body.append(d);
        return d;
    }
    async function ask(s, method, body) {
        const id = s.id;
        if (window.Shared?.is(s.channel)) return void await CoOwner.run(s.channel, method === 'DELETE' ? 'schedule-delete' : 'schedule-edit', { id, ...body });
        const r = await fetch('/api/schedules/' + encodeURIComponent(id), { method, body: body && JSON.stringify(body),
            headers: { 'X-Session-Token': SESSION_TOKEN, ...(body && { 'Content-Type': 'application/json' }) } }).catch(() => null);
        if (r?.ok) return;
        const got = await r?.json().catch(() => ({}));
        throw new Error(got?.error || 'WingsDesk can’t be reached. Nothing was changed.');
    }
    /** The buttons of a dialog, with the problem beside them when saving failed. The dialog then stays open. `waits`: true while the words are not ready yet. */
    function foot(d, text, act, waits) {
        const row = el('div', 'review-share-row'), wrong = el('span', 'review-warn-text'), go = button(text, async () => {
            if (waits?.(() => go.click())) return;
            go.disabled = true;
            try { await Busy.wait('Updating schedule…', act()); d.close(); } catch (e) { wrong.textContent = e.message; go.disabled = false; }
        }, 'review-main');
        wrong.setAttribute('role', 'status');
        row.append(wrong, button('Cancel', () => d.close()), go);
        d.append(row);
        return go;
    }

    function open(s) {
        const d = dialog('Edit scheduled message'), words = el('textarea'), kind = el('select'), time = el('div', 'schedule-when');
        let giveBack = null;
        words.value = s.prompt;
        words.rows = 3;
        words.setAttribute('aria-label', 'Message');
        for (const [value, text] of [['every', 'Repeat every'], ['daily', 'Every day at'], ['once', 'Once at']]) kind.append(new Option(text, value));
        kind.setAttribute('aria-label', 'When');
        const was = s.one_shot ? 'once' : s.daily_at ? 'daily' : 'every';
        const sec = s.interval_seconds || 3600, unit = sec % 3600 ? 60 : sec % 86400 ? 3600 : 86400;
        const count = el('input'), units = el('select'), at = el('input'), date = el('input');
        count.type = 'number'; count.min = 1; count.max = 999; count.value = Math.max(1, Math.round(sec / unit));
        for (const [value, text] of [[60, 'minutes'], [3600, 'hours'], [86400, 'days']]) units.append(new Option(text, value));
        units.value = unit;
        at.type = 'time'; at.value = s.daily_at || '09:00';
        const local = new Date((s.next_run || Date.now() / 1000) * 1000);
        date.type = 'datetime-local';
        date.value = new Date(local - local.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
        [[count, 'Number'], [units, 'Unit'], [at, 'Time'], [date, 'Day and time']].forEach(([e, name]) => e.setAttribute('aria-label', name));
        const read = () => kind.value === 'every' ? `every ${parseInt(count.value)}${{ 60: 'm', 3600: 'h', 86400: 'd' }[units.value]}` : kind.value === 'daily' ? 'daily at ' + at.value : date.value;
        const draw = () => { time.replaceChildren(kind, ...{ every: [count, units], daily: [at], once: [date] }[kind.value]); };
        kind.value = was;
        kind.onchange = draw;
        draw();
        const before = read();
        d.append(el('p', 'review-dim', `For ${(s.targets || []).map(t => '@' + t).join(', ')} in #${window.Shared?.label(s.channel) || s.channel}` + (s.active === false ? '. It is paused and stays paused.' : '')), ...(window.Shared?.is(s.channel) ? [el('p', 'review-dim', 'When you save it, it becomes your message and is deleted when your Full system access ends.')] : []), words, time);
        FieldRoom.watch(words, 10000, (most, length) => `A scheduled message can have at most ${most} characters. This one has ${length}.`);
        const save = foot(d, 'Save', () => {
            if (FieldRoom.refuse(words)) throw new Error('');  // stays open; the reason stands under the field
            const body = { prompt: words.value, ...(giveBack && { refs: Tags.refs(words.value) }) };
            if (kind.value === 'every' && !(parseInt(count.value) >= 1)) throw new Error('Choose a number from 1.');
            if (kind.value !== was || read() !== before) {  // the same time keeps its next run
                if (kind.value === 'once') body.send_at = new Date(date.value).getTime() / 1000;
                else body.spec = read();
            }
            return ask(s, 'PATCH', body);
        }, again => giveBack && Tags.waits(words, again, 'click Save again to save it'));
        words.addEventListener('input', () => { save.disabled = !words.value.trim(); });
        d.showModal();
        if (s.channel === activeChannel) giveBack = window.Tags?.borrow(words, s.refs);  // the list knows the things of the open channel
        d.addEventListener('close', () => giveBack?.());
        words.focus();
    }

    function remove(s) {
        const d = dialog('Delete this scheduled message?');
        d.append(el('p', '', `“${s.prompt}”`), el('p', 'review-dim', s.one_shot ? 'It will not be sent.' : 'It will not be sent again. To stop it for a while only, use Pause.'));
        foot(d, 'Delete', () => ask(s, 'DELETE'));
        d.showModal();
    }
    window.ScheduleEdit = { open, remove, PEN };
})();
