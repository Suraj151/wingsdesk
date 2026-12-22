// One local Unicode picker shared by channel, job and discussion composers.
window.EmojiPicker = (() => {
    const groups = {
        'Smileys': '😀 grin|😃 happy|😄 smile|😁 beam|😆 laugh|😅 sweat|😂 tears of joy|🤣 rolling laugh|😊 blush|🙂 slight smile|🙃 upside down|😉 wink|😍 heart eyes|🥰 love|😘 kiss|🤗 hug|😎 cool|🤩 star struck|🥳 party|😇 angel|😋 yum|😜 tongue|🤭 giggle|🤔 thinking|🧐 curious|🤨 skeptical|😐 neutral|😏 smirk|😬 awkward|🙄 eye roll|😮 surprise|😱 scream|🥺 pleading|😢 sad|😭 crying|😞 disappointed|😤 frustrated|😡 angry|🤯 mind blown|😴 sleepy|😌 relieved|😔 sorry|😟 worried|😳 embarrassed|🤫 quiet|🤐 silent|😷 sick|🤓 nerd',
        'Gestures': '👍 thumbs up yes|👎 thumbs down no|👏 clap|🙌 hooray|🙏 thanks please|🤝 handshake|👋 wave hello|💪 strong|👌 ok|✌️ peace|🤞 fingers crossed|🫶 heart hands|🤟 love you|✋ stop|👊 fist|👀 eyes|👆 up|👇 down|👉 right|👈 left|🤷 shrug|🤦 facepalm|💅 nails|🫡 salute',
        'Hearts': '❤️ red heart|🧡 orange heart|💛 yellow heart|💚 green heart|💙 blue heart|💜 purple heart|🖤 black heart|🤍 white heart|💕 two hearts|💖 sparkling heart|💔 broken heart|❤️‍🔥 heart on fire|💯 hundred|💋 kiss mark|💌 love letter|🌹 rose',
        'Celebrations & symbols': '🎉 party popper|🎊 confetti|🎂 birthday|🎁 gift|🏆 trophy|🥇 medal|🔥 fire|✨ sparkles|⭐ star|🚀 rocket launch|💡 idea|🎯 target|✅ done check|❌ cross|⚠️ warning|❓ question|🐛 bug|🛠️ tools|💻 laptop|📌 pin|⏳ waiting|🔍 search|📣 announcement|💬 chat',
        'Nature & food': '☀️ sun|🌙 moon|🌈 rainbow|⚡ lightning|🌻 flower|🌱 seedling|🌍 earth|🍀 luck|🐶 dog|🐱 cat|🦋 butterfly|🐼 panda|☕ coffee|🍵 tea|🍕 pizza|🍫 chocolate'
    };
    const names = new Map();
    for (const [group, items] of Object.entries(groups)) {
        groups[group] = items.split('|').map(item => {
            const [icon, ...words] = item.split(' ');
            names.set(icon, words.join(' '));
            return icon;
        });
    }
    const key = 'wingsdesk-recent-emoji';
    let recent = [];
    try { recent = JSON.parse(localStorage.getItem(key) || '[]').filter(x => names.has(x)).slice(0, 8); } catch {}
    let closeCurrent;
    function button(field) {
        const btn = document.createElement('button');
        btn.className = 'emoji-toggle';
        btn.type = 'button';
        btn.title = btn.ariaLabel = 'Add emoji';
        btn.setAttribute('aria-haspopup', 'dialog');
        btn.setAttribute('aria-expanded', 'false');
        btn.innerHTML = '<svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M8 14q4 5 8 0M9 9v.5M15 9v.5"/></svg>';
        btn.onmousedown = e => e.preventDefault();
        btn.onclick = () => {
            if (btn.matches('[aria-expanded=true]')) return closeCurrent(true);
            closeCurrent?.();
            if (!field.disabled && !field.readOnly) open(btn, field);
        };
        return btn;
    }
    function open(btn, field) {
        const pop = document.createElement('div');
        pop.className = 'emoji-picker';
        pop.setAttribute('role', 'dialog');
        pop.ariaLabel = 'Choose emoji';
        pop.innerHTML = '<input type="search" aria-label="Search emoji" placeholder="Search emoji" autocomplete="off"><div class="emoji-results"></div>';
        const [search, results] = pop.children;
        const listeners = new AbortController();
        const {signal} = listeners;
        const original = field.value;
        const start = field.selectionStart, end = field.selectionEnd;
        function close(focus = false) {
            listeners.abort();
            observer.disconnect();
            pop.remove();
            btn.setAttribute('aria-expanded', 'false');
            btn.title = btn.ariaLabel = 'Add emoji';
            closeCurrent = null;
            if (focus) field.focus();
        }
        function insert(icon) {
            if (field.disabled || field.readOnly || field.value !== original || !field.getClientRects().length) return close();
            if (field.maxLength >= 0 && original.length - end + start + icon.length > field.maxLength) {
                results.textContent = 'Message too long. Remove some text first.';
                return;
            }
            close(true);
            field.setSelectionRange(start, end);
            if (!document.execCommand('insertText', false, icon)) {
                field.setRangeText(icon, start, end, 'end');
                field.dispatchEvent(new Event('input', {bubbles:true}));
            }
            recent = [icon, ...recent.filter(x => x !== icon)].slice(0, 8);
            try { localStorage.setItem(key, JSON.stringify(recent)); } catch {}
        }
        function draw() {
            results.replaceChildren();
            const q = search.value.trim().toLowerCase();
            for (const [title, icons] of Object.entries({Recent: q ? [] : recent, ...groups})) {
                const matches = icons.filter(x => (x + ' ' + names.get(x) + ' ' + title.toLowerCase()).includes(q));
                if (!matches.length) continue;
                const heading = document.createElement('strong');
                heading.textContent = title;
                const grid = document.createElement('div');
                for (const icon of matches) {
                    const b = document.createElement('button');
                    b.type = 'button';
                    b.title = b.ariaLabel = names.get(icon);
                    b.textContent = icon;
                    b.onclick = () => insert(icon);
                    grid.append(b);
                }
                results.append(heading, grid);
            }
            if (!results.childElementCount) results.textContent = 'No emoji found';
            results.scrollTop = 0;
        }
        search.oninput = draw;
        pop.onkeydown = e => {
            e.stopPropagation();
            if (e.isComposing) return;
            const items = [...results.querySelectorAll('button')];
            const i = items.indexOf(e.target);
            if (e.key === 'Escape') { e.preventDefault(); close(true); }
            else if (i < 0 && e.key === 'Enter') { e.preventDefault(); items[0]?.click(); }
            else if (e.key.startsWith('Arrow') && (i >= 0 || e.key === 'ArrowDown')) {
                e.preventDefault();
                const next = i < 0 ? 0 : i + {ArrowDown:8, ArrowUp:-8, ArrowRight:1, ArrowLeft:-1}[e.key];
                if (next < 0) search.focus(); else items[Math.min(next, items.length - 1)]?.focus();
            }
        };
        function outside(e) {
            if (!pop.contains(e.target) && !btn.contains(e.target)) close();
        }
        const observer = new ResizeObserver(() => { if (!btn.getClientRects().length) close(); });
        observer.observe(btn);
        closeCurrent = close;
        btn.setAttribute('aria-expanded', 'true');
        btn.title = btn.ariaLabel = 'Close emoji picker';
        draw();
        pop.popover = 'manual';
        (btn.closest('dialog[open]') || document.body).append(pop);
        pop.showPopover?.();
        search.focus({preventScroll:true});
        const r = btn.getBoundingClientRect();
        pop.style.left = Math.max(6, Math.min(r.left - 36, innerWidth - pop.offsetWidth - 6)) + 'px';
        const edge = Math.min(r.top, field.getBoundingClientRect().top) - 10;
        if (edge >= 145) pop.style.maxHeight = (edge - 6) + 'px';
        pop.style.top = Math.max(6, edge - pop.offsetHeight) + 'px';
        document.addEventListener('pointerdown', outside, {signal, capture:true});
        document.addEventListener('focusin', outside, {signal});
        window.addEventListener('resize', () => close(), {signal});
    }
    for (const [attach, field] of [['attach-btn','input'], ['job-attach-btn','jobs-conv-input-text']]) {
        document.getElementById(attach).after(button(document.getElementById(field)));
    }
    return {button};
})();
