// Feedback is rendered from the owner's snapshots. Keep the composers mounted
// while new replies arrive, so neither focus nor unsent words are lost.
window.FileFeedback = (() => {
    const mounted = new WeakMap();
    function el(tag, cls, text) {
        const node = document.createElement(tag);
        node.className = cls;
        if (text != null) node.textContent = text;
        return node;
    }
    function button(label, action) {
        const node = el('button', 'ff-button', label);
        node.type = 'button';
        node.onclick = action;
        return node;
    }
    function message(item, channel, toChat) {
        const node = el('div', 'ff-message');
        const by = el('strong', 'ff-author', item.agent ? item.who + '/' + item.agent : item.who);
        const avatar = el('span', 'ff-avatar');
        window.LivePeople?.show(avatar, [{member:item.member, name:item.who, comment:true}], channel);
        node.append(avatar, by);
        if (item.at) {
            const date = new Date(typeof item.at === 'number' && item.at < 1e12 ? item.at * 1000 : item.at);
            if (Number.isFinite(date.getTime())) {
                const time = el('time', 'ff-time', date.toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}));
                time.dateTime = date.toISOString();
                time.title = date.toLocaleString();
                node.append(time);
            }
        }
        const body = el('p', 'ff-text', item.text);
        window.Tags?.decorate(body, item.refs);
        node.append(body);
        if (item.call != null) {  // written in the chat, not here
            node.classList.add('ff-from-chat');
            const note = el('div', 'ff-note'), go = button('Show in chat', () => toChat(item, go));
            note.append(el('span', '', 'Answered in the chat'), go);
            node.append(note);
        }
        return node;
    }
    function open(element, {items = [], send, editor, selection, goTo, path, channel, mentions = () => [], replies = () => [], toChat, onDraft = () => {}, mayClose = () => true}) {
        mounted.get(element)?.destroy();
        const panel = el('section', 'file-feedback'), list = el('div', 'ff-list');
        panel.setAttribute('aria-label', 'Discussion about this file');
        const threads = new Map(), read = () => selection?.() || editor?.selection?.();
        let disposed = false, detach = false, locked = false;
        const drafts = new Set();
        const chip = button('', () => { detach = true; refresh(); });
        chip.classList.add('ff-chip');
        chip.title = 'Discuss the whole file instead';
        function line(at) {
            return 1 + (editor?.getText?.().slice(0, at).match(/\n/g)?.length || 0);
        }
        function refresh() {
            const pos = read();
            if (!pos || pos.from === pos.to) detach = false;
            chip.hidden = detach || !pos || pos.from === pos.to;
            if (!chip.hidden) chip.textContent = 'Line ' + line(pos.from) + ' ×';
            return pos;
        }
        function changed() {
            if (panel.offsetHeight && document.activeElement?.closest('.cm-content')) {
                detach = false;
                refresh();
            }
        }
        document.addEventListener('selectionchange', changed);
        function composer(id) {
            const form = el('form', 'ff-form'), input = el('textarea', 'ff-input');
            const add = id == null;
            input.maxLength = 2000;
            input.rows = add ? 2 : 1;
            input.placeholder = add ? 'Write a message…' : 'Reply…';
            input.setAttribute('aria-label', input.placeholder);
            const submit = el('button', 'ff-button ff-submit', add ? 'Send' : 'Send reply');
            submit.title = submit.textContent;
            submit.setAttribute('aria-label', submit.title);
            const icon = document.querySelector('#send svg');
            if (icon) submit.replaceChildren(icon.cloneNode(true));
            const error = el('span', 'ff-error');
            error.setAttribute('role', 'alert');
            submit.type = 'submit';
            submit.disabled = true;
            input.oninput = () => {
                submit.disabled = locked || !input.value.trim();
                const hadDraft = drafts.size > 0;
                if (input.value) drafts.add(input); else drafts.delete(input);
                if (!disposed && hadDraft !== (drafts.size > 0)) onDraft();
            };
            const menu = el('div', 'ff-menu');
            menu.hidden = true;
            let release, refs = [], index = 0;
            function giveBack() {
                if (!release) return;
                refs = Tags.refs(input.value);
                release();
                release = null;
            }
            input.onfocus = () => {
                if (add) refresh();
                if (window.Tags && channel && channel === window.activeChannel && !release)
                    release = Tags.borrow(input, refs);
            };
            input.onblur = () => { giveBack(); menu.hidden = true; };
            input.addEventListener('input', () => {
                menu.replaceChildren();
                const end = input.selectionStart;
                const match = /(?:^|[\s(])@([^\s@]*)$/.exec(input.value.slice(0, end));
                if (match && end === input.selectionEnd && (!channel || channel === window.activeChannel)) {
                    const prefix = match[1].toLowerCase();
                    for (const m of mentions().filter(m => m.name.toLowerCase().startsWith(prefix)).slice(0, 8)) {
                        const option = button('@' + m.name + (m.label && m.label !== m.name ? ' · ' + m.label : ''), () => {
                            input.setRangeText('@' + m.name + ' ', end - match[1].length - 1, end, 'end');
                            input.dispatchEvent(new Event('input', {bubbles:true}));
                        });
                        option.onmousedown = e => e.preventDefault();
                        menu.append(option);
                    }
                }
                index = 0;
                menu.hidden = !menu.firstChild;
                menu.firstChild?.classList.add('selected');
            });
            form.onkeydown = e => {
                if (e.target !== input || e.isComposing || e.defaultPrevented) return;
                if (!menu.hidden && ['ArrowDown','ArrowUp','Enter','Tab','Escape'].includes(e.key) && !e.shiftKey) {
                    e.preventDefault();
                    e.stopPropagation();
                    if (e.key === 'Escape') { menu.hidden = true; return; }
                    const rows = menu.children;
                    if (e.key === 'Enter' || e.key === 'Tab') { rows[index].click(); return; }
                    rows[index].classList.remove('selected');
                    index = (index + (e.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length;
                    rows[index].classList.add('selected');
                    rows[index].scrollIntoView({block:'nearest'});
                } else if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    if (!e.repeat) form.requestSubmit();
                }
            };
            if (add) form.append(chip);
            form.append(input, EmojiPicker.button(input), submit, error, menu);
            form.release = () => { drafts.delete(input); giveBack(); };
            form.onsubmit = async event => {
                event.preventDefault();
                if (!input.value.trim() || submit.disabled || disposed) return;
                if (window.Tags?.ready?.(input) === false || window.Tags?.waits?.(input, () => form.requestSubmit())) return;
                const text = input.value.trim();
                const pos = add && refresh();
                if (add && !chip.hidden && editor?.unsent?.()) {
                    error.textContent = 'Wait for your edits to sync, then send this comment.';
                    return;
                }
                if (release) refs = Tags.refs(input.value);
                const payload = add ? {do:'add', text, from:chip.hidden ? null : pos.from,
                    to:chip.hidden ? null : pos.to, version:pos?.version, refs} : {do:'reply', text, id, refs};
                submit.disabled = input.readOnly = true;
                error.textContent = '';
                try {
                    const result = await send(payload);
                    if (result?.stale) throw Error('The file changed. Check the line and try again.');
                    if (result?.ok === false) throw Error('Could not send. Try again.');
                    input.value = '';
                    refs = [];
                    if (release) Tags.clear();
                    if (add) { detach = true; refresh(); list.scrollTop = list.scrollHeight; }
                    else { form.hidden = true; giveBack(); }
                } catch (e) { error.textContent = e.message || 'Could not send. Try again.'; }
                finally { input.readOnly = locked; input.oninput(); }
            };
            return form;
        }
        function thread(item) {
            const root = el('article', 'ff-thread'), content = el('div', 'ff-content');
            const header = el('div', 'ff-header'), error = el('span', 'ff-error');
            error.setAttribute('role', 'alert');
            const jump = button('', () => {
                const position = editor?.feedbackPosition?.(item.id) ?? item.from;
                (goTo || editor?.goTo)?.(position);
            });
            const toggle = button('', async () => {
                if (disposed || toggle.disabled) return;
                toggle.disabled = true;
                error.textContent = '';
                try {
                    const result = await send({do:item.done ? 'open' : 'done', id:item.id});
                    if (result?.ok === false) throw Error('Could not save it.');
                } catch (e) { error.textContent = e.message || 'Try again.'; }
                finally { toggle.disabled = locked; }
            });
            const draft = composer(item.id), field = draft.querySelector('textarea');
            draft.hidden = true;
            const reply = button('Reply to thread', () => { draft.hidden = false; field.focus(); });
            const fold = button('', () => { expanded = !expanded; display(); });
            let expanded = false, signature;
            function display() {
                fold.hidden = !item.done;
                fold.setAttribute('aria-expanded', String(expanded));
                content.hidden = item.done && !expanded;
                reply.hidden = !!item.done;
                toggle.hidden = !mayClose(item);
                if (!item.done) expanded = false;
                if (item.done && !field.value && document.activeElement !== field) draft.hidden = true;
            }
            header.append(reply, toggle);
            root.append(fold, content, header, error, draft);
            return {root, release:draft.release, update(next) {
                item = next;
                const key = JSON.stringify(item);
                if (signature === key) { display(); return; }
                signature = key;
                root.classList.toggle('ff-done', !!item.done);
                fold.textContent = (item.by ? 'Done by ' + item.by : 'Done') + ' · ' + item.who + ': ' + item.text;
                toggle.textContent = item.done ? 'Reopen' : 'Mark done';
                const first = message(item, channel);
                if (Number.isInteger(item.from)) {
                    jump.textContent = 'Line ' + line(editor?.feedbackPosition?.(item.id) ?? item.from) + ' · ' + item.quote;
                    jump.title = 'Go to this comment in the file';
                    first.lastChild.before(jump);
                }
                function attach(node, source, answer) {
                    node.dataset.channel = channel;
                    node.dataset.item = String(item.id);
                    node.dataset.answer = String(answer);
                    window.MessageReactions.attach(node, source.reactions, async emoji => {
                        if (disposed || locked) return;
                        error.textContent = '';
                        try {
                            const result = await send({do:'react', id:item.id, emoji, answer});
                            if (result?.ok === false) throw Error('Could not save this reaction.');
                            return content.querySelector(`[data-answer="${answer}"]`);
                        } catch (e) { error.textContent = e.message || 'Try again.'; }
                    });
                    return node;
                }
                attach(first, item);
                const answers = item.answers || [];
                const later = [...answers, ...item.replies].sort((a, b) => a.at - b.at);
                content.replaceChildren(first, ...later.map(a => {
                    const node = message(a, channel, toChat);
                    return a.call != null ? node : attach(node, a, answers.indexOf(a));
                }));
                display();
            }};
        }
        const empty = el('p', 'ff-empty', 'Discuss this file or select text to comment on specific lines.');
        const title = el('strong', 'ff-title', path ? 'Discussion · ' + path.split('/').pop() : 'Discussion');
        title.title = path || '';
        const main = composer(null), loose = el('article', 'ff-thread');  // answers of which nobody knows the message here
        let looseKey = '';
        list.append(empty, loose);
        panel.append(title, list, main);
        refresh();
        element.replaceChildren(panel);
        function update(next) {
            if (disposed) return;
            if (panel.offsetHeight) refresh();
            const bottom = list.scrollHeight - list.clientHeight - list.scrollTop < 8;
            const keep = new Set(next.map(i => i.id));
            for (const [id, t] of threads) if (!keep.has(id)) { t.release(); t.root.remove(); threads.delete(id); }
            const said = replies(), rest = said.filter(r => !keep.has(r.thread)), restKey = JSON.stringify(rest);
            for (const item of next) {
                if (!threads.has(item.id)) {
                    const t = thread(item);
                    threads.set(item.id, t);
                    loose.before(t.root);
                }
                threads.get(item.id).update({...item, replies: said.filter(r => r.thread === item.id)});
            }
            if (looseKey !== restKey) loose.replaceChildren(...rest.map(r => message(r, channel, toChat)));
            looseKey = restKey;
            loose.hidden = !rest.length;
            empty.hidden = !!next.length || !!rest.length;
            if (bottom && !list.contains(document.activeElement)) list.scrollTop = list.scrollHeight;
        }
        const api = {update,
            hasDraft: () => drafts.size > 0,
            lock() {
                locked = true;
                for (const input of panel.querySelectorAll('.ff-input')) input.readOnly = true;
                for (const button of panel.querySelectorAll('button')) button.disabled = true;
            },
            unlock() {
                if (!locked || disposed) return;
                locked = false;
                for (const button of panel.querySelectorAll('button')) button.disabled = false;
                for (const input of panel.querySelectorAll('.ff-input')) {
                    input.readOnly = false;
                    input.oninput();
                }
            },
            useEditor(next) { editor = next; refresh(); },
            focus(id) { threads.get(id)?.root.scrollIntoView({block: 'nearest'}); },
            destroy() { if (!disposed) { disposed = true;
                document.removeEventListener('selectionchange', changed);
                main.release();
                threads.forEach(t => t.release());
                panel.remove(); threads.clear(); mounted.delete(element); } }};
        mounted.set(element, api);
        update(items);
        return api;
    }
    return {open};
})();
