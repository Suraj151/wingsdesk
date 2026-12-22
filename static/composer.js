/** Where somebody was in a text field: the selection and how far it was scrolled. A field forgets both when its text is set. */
window.textPlace = field => ({ length: field.value.length, start: field.selectionStart, end: field.selectionEnd, way: field.selectionDirection, top: field.scrollTop });
/** Goes back there. Without a place, or with another text by now, to the end, where writing goes on. */
window.putTextPlace = (field, place, scroll = true) => {
    const same = place?.length === field.value.length;
    if (same) field.setSelectionRange(place.start, place.end, place.way); else field.setSelectionRange(field.value.length, field.value.length);
    if (scroll) field.scrollTop = same ? place.top : field.scrollHeight;
};

// Keep the native editor, undo stack and existing input/draft listeners.
(() => {
    const editor = document.getElementById('input');
    const toggle = document.getElementById('format-toggle');
    const tools = document.getElementById('format-tools');
    const formats = [
        ['bold', 'B', 'Bold (Ctrl/⌘ B)', '**'],
        ['italic', 'I', 'Italic (Ctrl/⌘ I)', '*'],
        ['strike', 'S', 'Strikethrough', '~~'],
        ['highlight', 'H', 'Highlight', '=='],
        ['inline', '<>', 'Inline code', '`'],
        ['block', '{ }', 'Code block', '```\n', '\n```'],
        ['link', '↗', 'Link', '[', '](https://)'],
        ['list', '• ≡', 'Bulleted list', '- ', ''],
        ['number', '1.', 'Numbered list', '1. ', ''],
        ['task', '☑', 'Checklist', '- [ ] ', ''],
        ['heading', 'T', 'Heading', '## ', ''],
    ];
    function format([id, , , left, right = left]) {
        if (editor.disabled || editor.readOnly) return;
        editor.focus();
        let start = editor.selectionStart, end = editor.selectionEnd;
        const value = editor.value;
        let body = value.slice(start, end);
        const line = !right || id === 'block';
        if (!right) {
            body = body.split('\n').map((s, i) => i === 0 ? s :
                (id === 'number' ? (i + 1) + '. ' : left) + s).join('\n');
        }
        if (line && start && value[start - 1] !== '\n') left = '\n' + left;
        if (line && end < value.length && value[end] !== '\n') right += '\n';
        if (id === 'link' && !body) body = 'label';
        if (!line && id !== 'link' && start >= left.length &&
            value.slice(start - left.length, start) === left && value.startsWith(right, end)) {
            start -= left.length;
            editor.setSelectionRange(start, end + right.length);
            left = right = '';
        }
        const insert = left + body + right;
        if (!document.execCommand('insertText', false, insert)) {
            editor.setRangeText(insert);
            editor.dispatchEvent(new Event('input', {bubbles: true}));
        }
        const pos = start + left.length;
        if (id === 'link' && start !== end) {
            const url = pos + body.length + 2;
            editor.setSelectionRange(url, url + 8);
        } else editor.setSelectionRange(pos, pos + body.length);
    }
    const icons = {
        link: 'M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2 M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2',
        list: 'M8 5h13M8 12h13M8 19h13M3 5h.5M3 12h.5M3 19h.5',
        task: 'M3 3h18v18H3z M7 12l3 3 7-7',
        inline: 'M7 6l-6 6 6 6m10-12 6 6-6 6M14 3l-4 18',
        highlight: 'M3 21h18M4 16l3-3-1-2 10-10 6 6-10 10-2-1-2 2zM6 11l6 6',
    };
    for (const item of formats) {
        const [id, label, title] = item;
        const button = document.createElement('button');
        button.type = 'button';
        button.dataset.format = id;
        if (icons[id]) {
            button.innerHTML = `<svg width="17" height="17" viewBox="0 0 24 24" fill="none"
                stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"
                aria-hidden="true"><path d="${icons[id]}"/></svg>`;
        } else button.textContent = label;
        button.title = title;
        button.setAttribute('aria-label', title);
        button.addEventListener('mousedown', e => e.preventDefault());
        button.addEventListener('click', () => format(item));
        tools.append(button);
    }
    // Aa opens the tools and the choice is kept. Selected words open them too, until the selection is gone.
    const KEY = 'wingsdesk-format-open';
    let kept = localStorage.getItem(KEY) === '1';
    const open = on => { if (toggle.getAttribute('aria-expanded') !== String(on)) toggle.setAttribute('aria-expanded', String(on)); };
    open(kept);
    toggle.addEventListener('mousedown', e => e.preventDefault());
    toggle.addEventListener('click', () => {
        kept = toggle.getAttribute('aria-expanded') !== 'true';
        localStorage.setItem(KEY, kept ? '1' : '0');
        open(kept);
    });
    document.addEventListener('selectionchange', () => {
        if (document.activeElement === editor) open(kept || editor.selectionStart !== editor.selectionEnd);
    });
    editor.addEventListener('keydown', e => {
        if (e.isComposing || e.altKey || e.shiftKey || !(e.metaKey || e.ctrlKey)) return;
        const id = {b: 'bold', i: 'italic'}[e.key.toLowerCase()];
        if (!id) return;
        e.preventDefault();
        e.stopPropagation();
        format(formats.find(item => item[0] === id));
    });
})();
