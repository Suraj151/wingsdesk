// The page of wingsdesk/desktop/terminal.py: it draws one terminal and passes the keys on. Nothing else runs here.
new QWebChannel(qt.webChannelTransport, ({ objects: { host } }) => {
    const term = new Terminal({ fontFamily: 'monospace', fontSize: 14, cursorBlink: true, scrollback: 0, minimumContrastRatio: 4.5 });
    const fit = new FitAddon.FitAddon();
    term.loadAddon(fit);
    const box = document.querySelector('#screen');
    term.open(box);
    const look = c => {
        if (!c.length) return;
        const [back, text, cursor, mark] = c;
        document.body.style.background = back;
        term.options.theme = { background: back, foreground: text, cursor, cursorAccent: back, selectionBackground: mark };
    };
    const copy = () => { if (term.hasSelection()) host.copy(term.getSelection()); };
    host.look.connect(look);
    host.output.connect(text => {
        const bytes = Uint8Array.from(atob(text), c => c.charCodeAt(0));
        term.write(bytes, () => host.shown(bytes.length));
    });
    host.paste.connect(text => { term.paste(text); term.focus(); });
    host.focus.connect(() => term.focus());
    term.onData(host.input);
    term.onResize(({ cols, rows }) => host.resize(cols, rows));
    term.attachCustomKeyEventHandler(e => {
        const key = e.ctrlKey && e.shiftKey && !e.altKey && e.code;
        if (key !== 'KeyC' && key !== 'KeyV') return true;
        e.preventDefault();
        if (e.type === 'keydown') key === 'KeyC' ? copy() : host.ask_paste();
        return false;
    });
    addEventListener('contextmenu', e => { e.preventDefault(); host.menu(term.hasSelection() ? term.getSelection() : ''); });
    new ResizeObserver(() => fit.fit()).observe(box);
    fit.fit();
    host.ready(term.cols, term.rows);
    term.focus();
});
