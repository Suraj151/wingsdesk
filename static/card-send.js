// "Send to…" on a card: choose a channel, and the card's content is put into the message box there as plain Markdown.
// The person tags somebody and sends it, or not. Nothing leaves a channel by itself.
(function () {
    'use strict';
    const MOST = 12000;  // A message in a shared channel has at most 16,384 characters.

    function open(kind, title, text) {
        document.getElementById('card-send')?.close();
        const d = document.createElement('dialog'), h = document.createElement('h2'), hint = document.createElement('p'), list = document.createElement('div'), foot = document.createElement('div'), cancel = document.createElement('button');
        d.id = 'card-send';
        d.className = 'review-share';
        h.id = 'card-send-title';
        h.textContent = `Send this ${kind.toLowerCase()} to…`;
        d.setAttribute('aria-labelledby', h.id);
        hint.className = 'review-dim';
        hint.textContent = 'It is put into the message box there. Tag a person or an agent, check it, then send it.';
        list.className = 'card-send-list';
        for (const name of [...(window.channelList || []), ...(window.Shared?.keys() || [])]) {
            const b = document.createElement('button'), shared = window.Shared?.is(name) || window.Shared?.host(name);
            b.type = 'button';
            b.className = 'review-plain';
            b.dataset.channel = name;
            b.textContent = '#' + (window.Shared?.label(name) ?? name) + (shared ? ' · shared, all members can read it' : '');
            b.onclick = () => { d.close(); write(name, kind, title, text); };
            list.append(b);
        }
        cancel.type = 'button';
        cancel.className = 'review-plain';
        cancel.textContent = 'Cancel';
        cancel.onclick = () => d.close();
        foot.className = 'review-share-row';
        foot.append(cancel);
        d.append(h, hint, list, foot);
        d.addEventListener('close', () => d.remove());
        document.body.append(d);
        d.showModal();
    }

    function write(channel, kind, title, text) {
        const from = window.Shared?.label(activeChannel) ?? activeChannel;
        if (channel !== activeChannel) switchChannel(channel);
        requestAnimationFrame(() => {
            const input = document.getElementById('input'), long = text.length > MOST;
            // A tag inside the card must not call an agent in another channel.
            const neutral = value => String(value ?? '').replace(/@(?=\w)/g, '@\u200b');
            const body = neutral(long ? text.slice(0, MOST) + '\n\n(shortened)' : text);
            const words = `\n\n**Copy of a ${kind.toLowerCase()}: ${neutral(title)}** (from #${neutral(from)})\n\n${body}`.trimEnd();
            input.value = (input.value.trimEnd() ? input.value.trimEnd() + ' ' : '') + words;
            input.focus();
            input.setSelectionRange(input.value.length - words.length, input.value.length - words.length);
            input.scrollTop = 0;
            input.dispatchEvent(new Event('input', { bubbles: true }));
        });
    }

    /** For cards drawn as HTML: the button finds its own message. */
    window.CardSend = {
        open,
        job: id => { const e = document.querySelector(`.message[data-id="${id}"]`); if (e) open('Job proposal', e.dataset.proposalTitle, e.dataset.proposalBody); },
        session: id => {
            const e = document.querySelector(`.message[data-id="${id}"]`), t = e?.dataset.draftTemplate && JSON.parse(e.dataset.draftTemplate);
            if (t) open('Session proposal', t.name || '', [t.description, ...(t.phases || []).map((p, i) => `${i + 1}. **${p.name}** (${(p.participants || []).join(', ')}): ${p.prompt || ''}`)].filter(Boolean).join('\n'));
        },
    };
})();
