// Sharing a change review: choose the files, see exactly what will be sent, confirm. It travels as a normal file of the
// channel (NAME.wdreview.json), and a message shows that file as a card. A shared review is another person's data:
// everything is checked here and shown as text only.
(function () {
    'use strict';
    const MAX = 5 * 1024 * 1024, SECRET = /(^|\/)\.env|\.(pem|key|p12|pfx|kdbx)$|secret|credential|passw|token|id_(rsa|ed25519)/i;
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    };
    const button = (text, act, cls = 'review-plain') => { const b = el('button', cls, text); b.type = 'button'; b.onclick = act; return b; };
    const place = () => '#' + (window.Shared?.is(activeChannel) ? Shared.label(activeChannel) : activeChannel).replace(/^#/, '');

    /** Who can read what is sent to the open channel, in plain words. */
    function readers() {
        const others = window.Shared?.people() || [];
        if (!window.Shared?.host(activeChannel)) return `${place()} is only on this computer. Its agents can read the review.`;
        const names = others.length > 4 ? `${others.slice(0, 4).join(', ')} and ${others.length - 4} more` : others.join(' and ');
        return `Everyone in ${place()} can read it${names ? `: ${names}` : ''}, and agents in the channel. It can’t be taken back once someone has read it.`;
    }

    // --- Step 1: which files ---

    function choose(data, over) {
        const d = el('dialog', 'review-share'), title = el('h2', '', 'Share this review'), list = el('div', 'review-share-files'), wrong = el('p', 'review-warn-text');
        title.id = 'review-share-title';
        d.setAttribute('aria-labelledby', title.id);
        wrong.setAttribute('role', 'status');
        const boxes = data.files.filter(f => !f.binary).map(f => {
            const row = el('label', 'review-share-file'), box = el('input'), words = el('span');
            box.type = 'checkbox';
            box.value = f.path;
            words.append(el('span', 'review-item-title', f.path), el('span', 'review-dim', SECRET.test(f.path) ? ' · may contain passwords or keys' : ''));
            row.append(box, words);
            list.append(row);
            return box;
        });
        const all = button('Select all', () => { const on = boxes.some(b => !b.checked); boxes.forEach(b => { b.checked = on; }); });
        const next = button('Preview…', async () => {
            next.disabled = true;
            wrong.textContent = '';
            try {
                const paths = boxes.filter(b => b.checked).map(b => b.value);
                const r = await Busy.wait('Preparing review…', fetch(`/api/reviews/${encodeURIComponent(data.id)}/export?` + new URLSearchParams(paths.map(p => ['path', p])), { headers: { 'X-Session-Token': SESSION_TOKEN }, cache: 'no-store' }));
                const text = await r.text();
                let why = '';
                try { why = JSON.parse(text).detail; } catch { /* no reason given */ }
                if (!r.ok) throw new Error(r.status === 409 ? why || 'The code changed after this review was written. Ask for the changes again.' : r.status === 413 ? 'This is too much to share at once. Select fewer files.' : 'The review could not be prepared. Try again.');
                const ready = clean(text);
                if (!ready) throw new Error('The review could not be prepared. Try again.');
                d.close();
                preview(ready, text);
            } catch (e) { wrong.textContent = e.message; } finally { next.disabled = false; }
        }, 'review-main');
        const row = el('div', 'review-share-row');
        if (boxes.length > 1) row.append(all);
        row.append(el('span', 'review-words'), button('Cancel', () => d.close()), next);
        d.append(title, el('p', '', 'The explanations, the tests and the names of all changed files are always included. Select the files you want to send with their full text, including the lines that did not change.'), list, wrong, row);
        d.addEventListener('close', () => d.remove());
        over.append(d);
        d.showModal();
    }

    // --- Step 2: the same window the others get, then send ---

    function preview(review, text) {
        let packed, file;  // the same file when it is tried again, and once it has arrived it is not sent again
        const channel = activeChannel, code = review.files.filter(f => f.diff != null).length;
        const send = async e => {
            const b = e.currentTarget;
            b.disabled = true;
            try {
                if (activeChannel !== channel) throw new Error('The channel changed. Open the review again.');
                const name = (review.title.replace(/[^\p{L}\p{N} _-]/gu, '').trim().slice(0, 60) || 'Change review') + '.wdreview.json';
                packed ||= new File([text], name, { type: 'application/json' });
                file ||= await Busy.wait('Uploading review…', uploadAttachment(packed, channel));
                await Busy.wait('Sending review…', post(channel, `Shared a change review: ${review.title}\n${review.fix}`, [file]));
                if (b.isConnected) b.closest('dialog').close();  // the card is in the chat now
                showToast(`Shared in ${place()}.`, 'success');
            } catch (error) {
                if (Once.refused(error.status)) file = null;  // it may be gone there
                showToast(error.message, 'error');
                b.disabled = false;
            }
        };
        Reviews.display(review, { file: files(review), action: [`Share in ${place()}`, send], main: true, shared: true,
            note: `Not sent yet. This is exactly what will be sent: ${code ? `the explanations and the full text of ${code} ${code === 1 ? 'file' : 'files'}` : 'the explanations, without code'}. ${readers()}` });
    }

    /** Sends a message with files to a channel and returns its number, if it is already known. */
    async function post(channel, text, attachments = []) {
        if (window.Shared?.is(channel)) return Shared.post(channel, text, attachments.map(f => f.file_id));
        if (typeof ws === 'undefined' || ws?.readyState !== WebSocket.OPEN) throw new Error('Not connected. Try again in a moment.');
        // A note: it is for reading, so no agent starts working because of it.
        ws.send(JSON.stringify({ type: 'message', text, sender: username, channel, attachments, ...(attachments.length && { note: true }) }));
        return null;
    }

    // --- A shared review in the chat ---

    const string = (v, max, need = true) => typeof v === 'string' && v.length <= max && (!need || v.trim()) ? v : null;
    const whole = v => Number.isSafeInteger(v) && v >= 0 ? v : null;
    /** The known fields of a shared review, or null when it isn't one. */
    function clean(text) {
        try {
            if (text.length > MAX) return null;
            const r = JSON.parse(text);
            if (r?.format !== 1 || !Array.isArray(r.files) || !Array.isArray(r.steps) || r.files.length > 2000 || r.steps.length > 100) return null;
            const names = list => (Array.isArray(list) ? list : []).slice(0, 50).map(v => string(v, 1000)).filter(Boolean);
            const files = r.files.map(f => ({
                path: string(f.path, 1024), status: ['added', 'modified', 'deleted', 'untracked', 'conflicted'].includes(f.status) ? f.status : 'modified',
                additions: whole(f.additions), deletions: whole(f.deletions), binary: f.binary === true, truncated: f.truncated === true,
                diff: string(f.diff, MAX, false),
                edits: (Array.isArray(f.edits) ? f.edits : []).slice(0, 1000).map(e => ({ row: whole(e.row), old: whole(e.old), new: whole(e.new), added: whole(e.added) || 0, removed: whole(e.removed) || 0, explained: e.explained === true })).filter(e => e.row),
            }));
            const steps = r.steps.map(s => ({
                title: string(s.title, 160), note: string(s.note, 1000), path: string(s.path, 1024), agent: string(s.agent, 64),
                state: ['matched', 'outdated', 'unmatched'].includes(s.state) ? s.state : 'unmatched',
                rows: (Array.isArray(s.rows) ? s.rows : []).slice(0, 1000).filter(whole),
            }));
            const review = { title: string(r.title, 160), problem: string(r.problem, 3000, false) || '', fix: string(r.fix, 3000, false) || '', agent: string(r.agent, 64),
                created: Number.isFinite(r.created) ? r.created : 0, tests: names(r.tests), questions: names(r.questions),
                workspace: string(r.workspace?.name, 160), branch: string(r.branch, 200), head: string(r.head, 64), outdated: false, truncated: r.truncated === true, files, steps };
            return review.title && review.agent && files.every(f => f.path) && steps.every(s => s.title && s.note && s.path && s.agent) ? review : null;
        } catch { return null; }
    }
    const files = review => async path => {
        const f = review.files.find(f => f.path === path);
        return f.diff == null ? { missing: !f.binary, binary: f.binary, diff: '', edits: [] } : { ...f, steps: review.steps };
    };

    /** The card in a message. The title is the file's name; the review itself is loaded only when it is opened. */
    function card(att) {
        const name = escapeHtml(att.name.slice(0, -'.wdreview.json'.length) || 'Change review').replace(/"/g, '&quot;');
        return `<button type="button" class="review-file-card" data-url="${escapeHtml(att.url)}" onclick="ReviewShare.open(this)">
            <span class="review-tag">Change review</span><strong>${name}</strong><span class="review-card-open">Open review</span></button>`;
    }
    async function open(card) {
        const channel = activeChannel;
        const row = card.closest('.message'), mine = !row || row.classList.contains('self');
        const from = row?.querySelector('.msg-sender')?.textContent.trim() || '', when = row?.querySelector('.msg-time')?.textContent.trim() || '';
        card.disabled = true;
        try {
            const r = await Busy.wait('Opening review…', fetch(card.dataset.url, { headers: { 'X-Session-Token': SESSION_TOKEN }, cache: 'no-store' }));
            if (!r.ok) throw new Error('This review can’t be loaded right now. Try again.');
            if (Number(r.headers.get('content-length')) > MAX) throw new Error('This file is too large for a review.');
            const review = clean(await r.text());
            if (!review) throw new Error('This file is not a valid change review.');
            const copy = [review.workspace && `workspace ${review.workspace}`, review.branch && `branch ${review.branch}`, review.head && review.head.slice(0, 9)].filter(Boolean).join(', ');
            if (channel !== activeChannel) return;
            const draftKey = JSON.stringify([channel, row?.dataset.id, card.dataset.url]);
            Reviews.display(review, { file: files(review), shared: true, draftKey, owner: mine ? '' : from,
                note: `Shared by ${from || 'you'}${when ? ` at ${when}` : ''}${copy ? `, from their copy: ${copy}` : ''}. It shows the code as it was then.`.replace('from their copy', mine ? 'from your copy' : 'from their copy') });
        } catch (e) { showToast(e.message, 'error'); } finally { card.disabled = false; }
    }

    window.ReviewShare = { choose, card, open, post, clean };
})();
