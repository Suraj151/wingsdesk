/* How a person looks: their picture, or the first letter of their username on a colour of their own.
 * Pictures need the page's key to be read, so they are fetched and kept in memory for as long as the page is open.
 * The picture setting of this computer's own user is here as well.
 */
(function () {
    'use strict';
    const all = s => window.everywhere ? everywhere(s) : document.querySelectorAll(s);  // this file is loaded before chat.js

    const OWN = '/api/profile/avatar', SIDE = 128;
    // White on each of these is 4.5:1 or better.
    const COLORS = ['#b91c5c', '#7e22ce', '#1d4ed8', '#0f766e', '#15803d', '#a8480a', '#be123c', '#4338ca'];
    const pictures = new Map();  // address -> {rev, src}

    function color(id) {
        let sum = 0;
        for (const c of String(id)) sum = (sum * 31 + c.codePointAt(0)) >>> 0;
        return COLORS[sum % COLORS.length];
    }

    const labels = new Map([['active','Active'], ['away','Away'], ['busy','Busy'], ['offline','Offline']]);
    const preference = 'wingsdesk.member-status';
    const idleDelay = 5 * 60 * 1000;
    const states = new Map();
    let lastInput = Date.now(), announced = null, timer;
    function selected() {
        const value = $('member-status')?.value;
        return labels.has(value) ? value : Date.now() - lastInput >= idleDelay ? 'away' : 'active';
    }
    function decorate(box) {
        const state = box.dataset.picture === OWN ? selected() : states.get(box.dataset.picture) || 'offline';
        const title = box.dataset.person + ' · ' + labels.get(state);
        const wrapper = box.parentElement;
        if (wrapper?.dataset.avatarLabel) {
            wrapper.title = wrapper.dataset.avatarLabel + ' · ' + labels.get(state);
            wrapper.setAttribute('aria-label', wrapper.title);
        }
        box.dataset.presence = state;
        box.title = title;
        box.setAttribute('aria-label', title);
        box.setAttribute('role', 'img');
    }
    function announce(force = false) {
        const status = selected();
        if (status === announced && !force) return;
        announced = status;
        all('.person-avatar[data-picture="' + OWN + '"]').forEach(decorate);
        if (typeof ws !== 'undefined' && ws?.readyState === WebSocket.OPEN)
            ws.send(JSON.stringify({type: 'member_presence', status}));
    }
    function input() {
        lastInput = Date.now();
        if (announced === 'away') announce();
        if (!timer) timer = setTimeout(checkIdle, idleDelay);
    }
    function checkIdle() {
        const left = idleDelay - (Date.now() - lastInput);
        timer = left > 0 ? setTimeout(checkIdle, left) : null;
        if (!timer) announce();
    }
    function setupPresence() {
        const picker = $('member-status');
        if (!picker) return;
        function restore() {
            let saved;
            try { saved = localStorage.getItem(preference); } catch {}
            picker.value = labels.has(saved) ? saved : 'auto';
            announce(true);
        }
        picker.onchange = () => {
            try { localStorage.setItem(preference, picker.value); } catch {}
            announce();
        };
        window.addEventListener('storage', e => { if (e.key === preference) restore(); });
        for (const event of ['pointerdown','keydown','wheel','pointermove','focus'])
            window.addEventListener(event, input, {passive:true});
        input();
        restore();
    }
    function presence({channel, presence}) {
        if (!channel || !presence || typeof presence !== 'object') return;
        const kind = channel.startsWith('shared-') ? 'shared' : 'sharing';
        const prefix = '/api/' + kind + '/' + encodeURIComponent(channel) + '/avatars/';
        const changed = new Set();
        for (const address of states.keys()) if (address.startsWith(prefix)) changed.add(address);
        for (const [id, state] of Object.entries(presence)) {
            if (!labels.has(state) || !/^[a-zA-Z0-9_-]{1,128}$/.test(id)) continue;
            const address = prefix + id;
            if (states.get(address) === state) changed.delete(address);
            else changed.add(address);
            states.set(address, state);
        }
        for (const address of changed) {
            if (!labels.has(presence[address.slice(prefix.length)])) states.delete(address);
        }
        if (changed.size) for (const box of all('.person-avatar')) {
            if (changed.has(box.dataset.picture)) decorate(box);
        }
    }
    /** Whether a member of a channel that this person shares is seen as offline here. */
    const away = (channel, id) => (states.get('/api/sharing/' + encodeURIComponent(channel) + '/avatars/' + id) || 'offline') === 'offline';
    function disconnected() {
        states.clear();
        all('.person-avatar').forEach(decorate);
    }

    function fill(box) {
        const src = pictures.get(box.dataset.picture)?.src;
        if (!src) { box.textContent = box.dataset.letter; return; }
        const img = new Image();
        img.alt = '';
        img.src = src;
        box.replaceChildren(img);
    }

    /** The inside of a person's avatar, as HTML. `picture` is the address their picture would have. */
    function avatar({ name, picture }, wrapper) {
        const box = document.createElement('span');
        box.className = 'person-avatar';
        box.dataset.letter = ([...String(name).trim()][0] || '?').toUpperCase();
        box.dataset.picture = picture || '';
        box.dataset.person = name;
        if (wrapper) {
            wrapper.append(box);
            box.setAttribute('aria-hidden', 'true');
        }
        decorate(box);
        fill(box);
        if (wrapper) return;
        return box.outerHTML;
    }

    /** Says which version of a picture is current (none: the letter) and shows it wherever that person is on the page. */
    async function setPicture(address, rev) {
        const old = pictures.get(address);
        if ((old?.rev ?? null) === (rev ?? null)) return;
        const now = { rev: rev ?? null, src: '' };
        pictures.set(address, now);
        if (now.rev !== null) {
            try {
                const response = await fetch(address, { headers: { 'X-Session-Token': window.SESSION_TOKEN }, cache: 'no-store' });
                const data = response.ok && await response.blob();
                if (data?.type === 'image/png') now.src = URL.createObjectURL(data);
                else if (!response.ok && response.status !== 404) now.rev = null;  // asked again with the next news
            } catch (_) { now.rev = null; }
        }
        if (pictures.get(address) !== now) { if (now.src) URL.revokeObjectURL(now.src); return; }
        for (const box of all('.person-avatar')) if (box.dataset.picture === address) fill(box);
        if (old?.src) URL.revokeObjectURL(old.src);
        showOwn();
    }

    // --- Settings > General > Your picture ---

    const $ = id => document.getElementById(id);
    function showOwn() {
        if (!$('picture-preview')) return;
        $('picture-preview').style.backgroundColor = color('owner');
        $('picture-preview').innerHTML = avatar({ name: username, picture: OWN });
        $('picture-remove').hidden = !pictures.get(OWN)?.src;
    }

    /** The middle square of any picture the browser can open, drawn anew: 128 x 128, no transparency, no metadata. */
    async function small(file) {
        const source = await createImageBitmap(file), side = Math.min(source.width, source.height);
        const canvas = document.createElement('canvas');
        canvas.width = canvas.height = SIDE;
        const pen = canvas.getContext('2d', { alpha: false });
        pen.fillStyle = '#fff';
        pen.fillRect(0, 0, SIDE, SIDE);
        pen.imageSmoothingQuality = 'high';
        pen.drawImage(source, (source.width - side) / 2, (source.height - side) / 2, side, side, 0, 0, SIDE, SIDE);
        source.close();
        return new Promise(done => canvas.toBlob(done, 'image/png'));
    }

    async function change(method, body) {
        const response = await fetch(OWN, {
            method, body, headers: { 'X-Session-Token': window.SESSION_TOKEN, ...(body ? { 'Content-Type': 'image/png' } : {}) },
        });
        if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || 'The picture could not be saved. Try again.');
        await setPicture(OWN, body ? Date.now() : null);
    }

    async function choose(file) {
        const status = $('picture-status');
        status.textContent = '';
        let picture;
        try { picture = await small(file); } catch (_) {
            status.textContent = 'This file can’t be used. Choose a PNG, JPEG, GIF or WebP picture.';
            return;
        }
        try { await change('PUT', picture); } catch (error) { status.textContent = error.message; }
    }

    function init() {
        setupPresence();
        const pick = $('picture-file');
        $('picture-choose').onclick = () => pick.click();
        pick.onchange = async () => { const file = pick.files[0]; pick.value = ''; if (file) await choose(file); };
        $('picture-remove').onclick = async () => {
            $('picture-status').textContent = '';
            try { await change('DELETE'); $('picture-choose').focus(); } catch (error) { $('picture-status').textContent = error.message; }
        };
        Hub.on('settings', () => queueMicrotask(showOwn));
        showOwn();
        setPicture(OWN, 'start');
    }

    window.People = { presence, away, disconnected, reconnect: () => announce(true), color, avatar, setPicture, choose, init, OWN };
})();
