// One question before something is lost: what goes, what stays, and a way back.
(function () {
    'use strict';
    /** `lines`: what happens, one sentence each. `act` runs after the click. `instead`: [label, act] that loses nothing; it is then the main button. */
    window.askOnce = function (title, lines, yes, act, instead) {
        document.getElementById('ask-once')?.close();
        const d = document.createElement('dialog'), h = document.createElement('h2'), row = document.createElement('div');
        const button = (text, cls, run) => {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = cls;
            b.textContent = text;
            b.onclick = () => { d.close(); run?.(); };
            row.append(b);
            return b;
        };
        d.id = 'ask-once';
        d.className = 'review-share';
        h.id = 'ask-once-title';
        h.textContent = title;
        d.setAttribute('aria-labelledby', h.id);
        row.className = 'review-share-row';
        const keep = button('Cancel', 'review-plain');
        button(yes, instead ? 'review-plain' : 'review-main', act);
        if (instead) button(instead[0], 'review-main', instead[1]);
        d.append(h, ...lines.filter(Boolean).map(text => Object.assign(document.createElement('p'), { textContent: text })), row);
        d.onclose = () => d.remove();
        document.body.append(d);
        d.showModal();
        keep.focus();
    };
})();
