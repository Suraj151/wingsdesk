// Loaded on first use. The workspace owns permissions, saving and line-ending conversion.
import * as cm from './vendor/codemirror.js?v=3';

const formats = [
    ['PHP', ['php', 'phtml'], cm.php],
    ['Vue', ['vue'], cm.vue],
    ['JavaScript', ['js', 'mjs', 'cjs'], cm.javascript],
    ['JSX', ['jsx'], () => cm.javascript({jsx: true})],
    ['TypeScript', ['ts', 'mts', 'cts'], () => cm.javascript({typescript: true})],
    ['TSX', ['tsx'], () => cm.javascript({typescript: true, jsx: true})],
    ['CSS', ['css'], cm.css],
    ['HTML', ['html', 'htm'], cm.html],
    ['Python', ['py', 'pyi', 'pyw'], cm.python],
    ['C', ['c', 'h'], cm.cpp],
    ['C++', ['cpp', 'cc', 'cxx', 'hpp', 'hxx', 'hh', 'ino'], cm.cpp],
    ['Rust', ['rs'], cm.rust],
    ['JSON', ['json'], cm.json],
    ['Markdown', ['md', 'markdown'], cm.markdown],
    ['TOML', ['toml'], () => cm.StreamLanguage.define(cm.toml)],
    ['YAML', ['yaml', 'yml'], () => cm.StreamLanguage.define(cm.yaml)],
    ...[
        ['Verilog', ['v', 'vh', 'sv', 'svh'], cm.verilog], ['VHDL', ['vhd', 'vhdl'], cm.vhdl],
        ['Assembly', ['s', 'asm'], cm.gas], ['Dockerfile', ['dockerfile'], cm.dockerFile],
        ['CMake', ['cmake'], cm.cmake], ['Swift', ['swift'], cm.swift],
        ['PowerShell', ['ps1', 'psm1', 'psd1'], cm.powerShell],
        ['SCSS', ['scss'], cm.sCSS], ['Less', ['less'], cm.less], ['Perl', ['pl', 'pm'], cm.perl],
        ['R', ['r'], cm.r], ['JSON with comments', ['jsonc'], cm.jsonc],
        ['Java', ['java'], cm.java], ['C#', ['cs'], cm.csharp], ['Kotlin', ['kt', 'kts'], cm.kotlin],
        ['Scala', ['scala'], cm.scala], ['Dart', ['dart'], cm.dart], ['Go', ['go'], cm.go],
        ['SQL', ['sql'], cm.standardSQL], ['Ruby', ['rb'], cm.ruby], ['Lua', ['lua'], cm.lua],
        ['Diff', ['diff', 'patch'], cm.diff], ['XML', ['xml', 'svg'], cm.xml],
        ['Properties', ['ini', 'properties'], cm.properties],
    ].map(([name, extensions, mode]) => [name, extensions, () => cm.StreamLanguage.define(mode)]),
    ['Shell', ['sh', 'bash', 'zsh'], () => cm.StreamLanguage.define(cm.shell)],
];

const t = cm.tags;
const colors = cm.syntaxHighlighting(cm.HighlightStyle.define([
    {tag: [t.keyword, t.tagName, t.heading, t.meta], class: 'ck'},
    {tag: [t.deleted, t.string, t.regexp, t.link], class: 'cs'},
    {tag: [t.inserted, t.number, t.bool, t.null, t.color], class: 'cn'},
    {tag: [t.atom, t.typeName, t.className, t.propertyName, t.attributeName], class: 'ct'},
    {tag: [t.function(t.variableName), t.function(t.propertyName)], class: 'cf'},
    {tag: t.comment, class: 'cc'},
]));
const tint = pct => 'color-mix(in srgb, var(--accent-text) ' + pct + '%, transparent)';
// Keep CodeMirror's cursor layer, but mark the selected text itself. A newline
// takes a small cap at the end of its line, never the rest of the viewport.
const selected = cm.Decoration.mark({class: 'wd-selected'});
const newline = cm.Decoration.line({class: 'wd-newline'});
function indentation(doc, line) {
    const prefix = doc.sliceString(line.from, Math.min(line.to, line.from + 256));
    if (prefix.length < 256 && !prefix.trim()) return null;
    let width = 0;
    for (const c of prefix) {
        if (c === ' ') width++;
        else if (c === '\t') width += 4 - width % 4;
        else break;
    }
    return width;
}

function marks(view) {
    const ranges = [], {doc, selection} = view.state;
    let lastLine = -1, index = 0;
    for (const {from, to} of view.visibleRanges) {
        for (const r of selection.ranges) {
            if (r.from > to) break;
            const start = Math.max(from, r.from), end = Math.min(to, r.to);
            if (start < end) ranges.push(selected.range(start, end));
        }
        for (let pos = from; pos <= to;) {
            const line = doc.lineAt(pos);
            pos = line.to + 1;
            if (line.from === lastLine) continue;
            lastLine = line.from;
            while (index < selection.ranges.length && selection.ranges[index].to <= line.to) index++;
            if (selection.ranges[index]?.from <= line.to)
                ranges.push(newline.range(line.from));
            let columns = indentation(doc, line);
            if (columns == null) {
                // Bound the scan even for a file made entirely of blank lines.
                for (let n = 1; n <= 32 && columns == null; n++) {
                    const above = line.number > n ? indentation(doc, doc.line(line.number - n)) : null;
                    const below = line.number + n <= doc.lines ? indentation(doc, doc.line(line.number + n)) : null;
                    if (above != null || below != null) columns = Math.max(above || 0, below || 0);
                }
            }
            if (columns) {
                ranges.push(cm.Decoration.line({class: 'wd-indent', attributes: {style: '--indent-width:' + columns + 'ch'}}).range(line.from));
            }
        }
    }
    return cm.Decoration.set(ranges, true);
}
const paint = cm.ViewPlugin.fromClass(class {
    constructor(view) { this.decorations = marks(view); }
    update(u) {
        if (u.docChanged || u.viewportChanged || u.selectionSet) this.decorations = marks(u.view);
    }
}, {decorations: plugin => plugin.decorations});

const words = cm.EditorState.phrases.of({next: 'Next', previous: 'Previous', all: 'Select all', 'match case': 'Match case', regexp: 'Regular expression',
    'by word': 'Whole word', replace: 'Replace', 'replace all': 'Replace all'});

const theme = cm.EditorView.theme({
    '&': {height: '100%', background: 'var(--bg-editor, var(--bg-input))', color: 'var(--text-strong)',
        '--wd-selection': 'color-mix(in srgb, var(--accent-text) 32%, var(--bg-editor, var(--bg-input)))'},
    '&.cm-focused': {outline: '1px solid var(--accent-text)', outlineOffset: '-1px'},
    // contain: a key lays out the text here, not the whole page.
    '.cm-scroller': {font: 'inherit', overflow: 'auto', contain: 'strict', cursor: 'text', fontVariantLigatures: 'none'},
    '.cm-content, .cm-content *': {cursor: 'text'},
    '.cm-content': {caretColor: 'var(--text-strong)', padding: '8px 0'},
    '.cm-line': {position: 'relative', padding: '0 10px'},
    '.wd-indent::before': {content: '""', position: 'absolute', inset: '0 auto 0 10px', width: 'var(--indent-width)',
        background: 'repeating-linear-gradient(90deg, var(--border-strong) 0 1px, transparent 1px 4ch)', pointerEvents: 'none'},
    '.cm-gutters': {background: 'var(--bg-header)', color: 'var(--text-muted)', borderRight: '1px solid var(--border)'},
    '.cm-lineNumbers .cm-gutterElement': {padding: '0 6px 0 10px'},
    '.cm-foldGutter .cm-gutterElement': {padding: '0 4px', cursor: 'pointer'},
    '.cm-foldPlaceholder': {background: 'var(--bg-header)', color: 'var(--accent-text)', borderColor: 'var(--border)', cursor: 'pointer'},
    '& .cm-activeLine, & .cm-activeLineGutter': {background: tint(5)},
    '.cm-activeLineGutter': {color: 'var(--text-strong)'},
    '.cm-cursor': {borderLeft: '2px solid var(--text-strong)'},
    '.cm-selectionLayer': {display: 'none'},
    '& .cm-matchingBracket, & .cm-selectionMatch, & .cm-searchMatch': {background: tint(12), outline: '1px solid var(--accent-text)'},
    '& .cm-searchMatch.cm-searchMatch-selected': {background: tint(18)},
    '& .cm-content :is(.cm-searchMatch, .cm-selectionMatch, .cm-matchingBracket), & .cm-content :is(.cm-searchMatch, .cm-selectionMatch, .cm-matchingBracket) *': {color: 'var(--text-strong)'},
    '& .cm-content .wd-selected, & .cm-content .wd-selected *': {background: 'var(--wd-selection)', color: 'var(--text-strong)'},
    // Outside of the line's own layout, so that selecting never moves a row. In an empty line it stands before the line's
    // <br>: after it, it would make a second row.
    '.wd-newline:not(:has(> br:only-child))::after, .wd-newline:has(> br:only-child)::before': {content: '""', position: 'absolute', width: '0.55ch', height: '1.4em',
        background: 'var(--wd-selection)', pointerEvents: 'none'},
    '.cm-panels': {background: 'var(--bg-header)', color: 'var(--text)', borderColor: 'var(--border)', font: '12px/1.5 system-ui', whiteSpace: 'normal'},
    '.cm-panels-top': {maxHeight: '60%', overflow: 'auto', flexShrink: '0'},
    // The library makes these 70 and 80 % of the text around them. Here they are like the other fields and buttons of the page.
    '.cm-panel.cm-search': {padding: '6px 40px 6px 8px', whiteSpace: 'normal', fontSize: 'max(13px, calc(var(--app-font-size, 14px) - 1px))'},
    '.cm-panel.cm-search input.cm-textfield': {width: '240px', maxWidth: '100%', minHeight: '32px', boxSizing: 'border-box', margin: '2px 6px 2px 0', padding: '4px 10px',
        font: 'inherit', background: 'var(--bg-input)', color: 'var(--text-strong)', border: '1px solid var(--border-strong)', borderRadius: 'var(--radius-md)'},
    '.cm-panel.cm-search button.cm-button': {minHeight: '32px', margin: '2px 6px 2px 0', padding: '4px 12px', font: 'inherit', color: 'var(--text-strong)',
        background: 'var(--bg-input)', border: '1px solid var(--border-strong)', borderRadius: 'var(--radius-md)', cursor: 'pointer'},
    '.cm-panel.cm-search button.cm-button:hover': {borderColor: 'var(--accent-text)', background: 'var(--accent-hover)'},
    '.cm-panel.cm-search label': {display: 'inline-flex', alignItems: 'center', gap: '6px', minHeight: '26px', margin: '2px 12px 2px 4px', fontSize: 'inherit', cursor: 'pointer'},
    '.cm-panel.cm-search label input': {margin: '0'},
    '.cm-panel.cm-search button[name=close]': {top: '6px', right: '6px', width: '28px', height: '28px', font: '18px/1 system-ui', color: 'var(--text)', background: 'transparent', cursor: 'pointer'},
    '.wd-editor-bar': {display: 'flex', gap: '4px 14px', fontVariantNumeric: 'tabular-nums', flexWrap: 'wrap', alignItems: 'center', padding: '3px 8px', color: 'var(--text-muted)'},
    '.wd-editor-bar button': {marginLeft: 'auto', background: 'transparent', color: 'var(--accent-text)', border: 'none', cursor: 'pointer', font: 'inherit'},
});

function status(language) {
    return view => {
        const dom = document.createElement('div'), label = document.createElement('span');
        const find = document.createElement('button'), position = document.createElement('span');
        dom.className = 'wd-editor-bar';
        find.type = 'button';
        find.textContent = 'Find';
        find.onclick = () => cm.openSearchPanel(view);
        dom.append(label, position, find);
        const update = () => {
            const {doc, selection, readOnly} = view.state, head = selection.main.head, line = doc.lineAt(head);
            const info = language + (readOnly ? ' · Read only' : '');
            const where = selection.ranges.length > 1 ? selection.ranges.length + ' cursors'
                : 'Ln ' + line.number + ', Col ' + (head - line.from + 1);
            if (label.textContent !== info) label.textContent = info;
            if (position.textContent !== where) position.textContent = where;
        };
        update();
        return {dom, update};
    };
}

const access = locked => [
    cm.EditorState.readOnly.of(locked),
    cm.EditorView.editable.of(!locked),
    cm.EditorView.contentAttributes.of({'aria-readonly': String(locked), tabindex: '0'}),
    cm.EditorState.changeFilter.of(() => !locked),
];

// Store participant positions in server coordinates. Local edits are mapped
// only for display, never used as if they had already been acknowledged.
const repaint = cm.StateEffect.define();
class Faces extends cm.GutterMarker {
    constructor(people, channel) { super(); this.people = people; this.channel = channel; }
    toDOM() {
        const group = document.createElement('span');
        window.LivePeople?.show(group, this.people, this.channel, 2);
        return group;
    }
}
class Threads extends cm.GutterMarker {
    constructor(count) { super(); this.count = count; }
    toDOM() {
        const dot = document.createElement('span');
        dot.className = 'live-thread-dot';
        dot.title = this.count === 1 ? '1 open comment' : this.count + ' open comments';
        return dot;
    }
}

/** The smallest single change from one text to another, never through the middle of an emoji. */
function between(old, text) {
    const low = c => c >= 0xDC00 && c <= 0xDFFF;
    let from = 0, end = 0;
    while (from < old.length && from < text.length && old[from] === text[from]) from++;
    while (from && (low(old.charCodeAt(from)) || low(text.charCodeAt(from)))) from--;
    while (end < old.length - from && end < text.length - from && old[old.length - 1 - end] === text[text.length - 1 - end]) end++;
    while (end && (low(old.charCodeAt(old.length - end)) || low(text.charCodeAt(text.length - end)))) end--;
    return cm.ChangeSet.of({from, to: old.length - end, insert: text.slice(from, text.length - end)}, old.length);
}

function collaboration(live) {
    let view, stopped = false, generation = 0, timer, cursorTimer, running = false;
    let people = [], items = [], synced = null, saved = null, waits = null, lastCursor = '', lastTime = 0, retry = 350, pulling = false;
    let waiting = null;  // the first change of a push that was taken, until it comes back
    const ids = new WeakMap();
    const key = u => {
        if (!ids.has(u.origin)) ids.set(u.origin, crypto.randomUUID());
        return ids.get(u.origin);
    };
    const pending = () => cm.sendableUpdates(view.state);
    const version = () => cm.getSyncedVersion(view.state);
    const toLocal = position => {
        for (const update of pending()) position = update.changes.mapPos(position);
        return position;
    };
    function selection() {
        const {anchor, head} = view.state.selection.main;
        let a = anchor, h = head;
        const updates = pending();
        for (let i = updates.length - 1; i >= 0; i--) {
            const inverse = updates[i].changes.invertedDesc;
            a = inverse.mapPos(a); h = inverse.mapPos(h);
        }
        return {anchor: a, head: h, from: Math.min(a, h), to: Math.max(a, h), version: version()};
    }
    function cursor() {
        if (stopped || !live.cursor || cursorTimer) return;
        cursorTimer = setTimeout(() => {
            cursorTimer = null;
            const {anchor, head, version} = selection();
            const value = [anchor, head, version].join('/');
            if (value === lastCursor) return;
            lastCursor = value;
            lastTime = performance.now();
            Promise.resolve().then(() => !stopped && live.cursor(anchor, head, version))
                .catch(() => { lastCursor = ''; });
        }, Math.max(0, 150 - (performance.now() - lastTime)));
    }
    function schedule(ms = 45) {
        if (stopped || running || timer) return;
        timer = setTimeout(pump, ms);
    }
    async function pump() {
        timer = null;
        if (stopped || running) return;
        const epoch = generation;
        running = true;
        let delay = 45;
        try {
            if (pulling && live.pull) {
                const result = await live.pull(version());
                if (epoch !== generation) return;
                if (result.gone) { stop(); live.onGone?.(); return; }
                if (result.reset) {
                    pulling = false;
                    const r = result.reset;
                    live.onReset?.(r.text, r.version, r.why);
                    return;
                }
                pulling = false;
                if (!receive(result.updates || []) || result.version > version()) {
                    pulling = true;
                    delay = 350;
                    return;
                }
            }
            const updates = pending().slice(0, 32);
            if (!updates.length || view.state.readOnly || !live.push) return;
            const batch = updates.map(u => ({id: key(u), changes: u.changes.toJSON()}));
            const result = await live.push(batch, version());
            if (epoch !== generation) return;
            if (result?.gone) { stop(); live.onGone?.(); return; }
            // A successful POST isn't an acknowledgement. Pull if the echo was lost.
            if (pending().length && key(pending()[0]) === batch[0].id) {
                pulling = true;
                delay = result?.stale ? 100 : 1200;
                waiting = result?.stale ? null : batch[0].id;
            }
            retry = 350;
        } catch (err) {
            if (epoch !== generation) return;
            if ([403, 404, 410].includes(err?.status)) {
                stop();
                live.onGone?.();
                return;
            }
            if ([413, 422].includes(err?.status)) {  // sent again it would be refused again
                live.onRefused?.(err, {...kept(), changes: null});
                return;
            }
            pulling = true;
            delay = retry;
            retry = Math.min(8000, retry * 2);
            live.onError?.(err);
        } finally {
            if (epoch === generation) {
                running = false;
                if (pulling || (!view.state.readOnly && pending().length)) schedule(delay);
            }
        }
    }
    function receive(updates) {
        if (stopped) return false;
        const start = version(), local = pending(), incoming = [];
        let own = 0;
        for (const u of updates) {
            if (u.version <= start) continue;
            if (u.version !== start + incoming.length + 1 ||
                (u.client === live.client && (!local[own] || key(local[own++]) !== u.id))) {
                pulling = true;
                schedule(0);
                return false;
            }
            incoming.push({clientID: u.client, changes: cm.ChangeSet.fromJSON(u.changes)});
        }
        if (!incoming.length) return true;
        const transaction = cm.receiveUpdates(view.state, incoming);
        let at = start;
        for (const {changes} of incoming) {
            synced = changes.apply(synced);
            if (++at === waits) saved = synced;
            people = people.map(p => ({...p, head: changes.mapPos(p.head)}));
            items = items.map(i => ({...i, from: changes.mapPos(i.from)}));
        }
        // Lines added or removed above must not move what this person is reading.
        const box = view.scrollDOM, first = box.scrollTop > 0 && box.clientHeight ? view.lineBlockAtHeight(box.scrollTop).from : 0;
        let above = false;
        transaction.changes.iterChangedRanges(from => { above ||= from < first; });
        const place = above && view.scrollSnapshot();
        view.dispatch(transaction);
        if (place) view.dispatch({effects: place.map(transaction.changes)});
        if (people.length || items.length) view.dispatch({effects: repaint.of(null)});
        cursor();
        const next = pending()[0];
        if (!next || key(next) !== waiting) {  // nothing is missing any more: no need to ask, the next change can go
            pulling = false;
            if (!running) {
                clearTimeout(timer); timer = null;
                if (next) schedule();
            }
        }
        return true;
    }
    /** What was typed here, with the text it was typed into: `synced` is what the owner's app has, `saved` what the file has. */
    function kept() {
        const own = pending();
        return {text: view.state.doc.toString(), base: synced.toString(), saved: saved?.toString() ?? null, unsent: own.length > 0,
            unsaved: own.length > 0 || saved !== synced, changes: own.length ? own.map(u => u.changes).reduce((a, b) => a.compose(b)) : null};
    }
    /** The people and comment columns take space only when they have something to show: no empty gap when alone.
        Once someone was here, the people column stays until another file opens, so text never moves as people come and go. */
    function spaces() {
        if (people.length) view?.dom.classList.add('live-with-people');
        view?.dom.classList.toggle('live-with-comments', items.length > 0);
    }
    function markers(state, list, prop, make) {
        const lines = new Map();
        for (const obj of list) {
            const pos = toLocal(obj[prop]);
            if (pos < 0 || pos > state.doc.length) continue;
            const line = state.doc.lineAt(pos).from;
            if (!lines.has(line)) lines.set(line, []);
            lines.get(line).push(obj);
        }
        return cm.RangeSet.of([...lines].map(([at, group]) => make(group).range(at)), true);
    }
    const redraw = update => update.docChanged || update.transactions.some(tr => tr.effects.some(e => e.is(repaint)));
    const extensions = startVersion => [
        cm.collab({startVersion, clientID: live.client}),
        cm.gutter({class: 'live-lines', markers: v => markers(v.state, people, 'head', group => new Faces(group, live.channel)),
            lineMarkerChange: redraw}),
        cm.gutter({class: 'live-comments', markers: v => markers(v.state, items, 'from', group => new Threads(group.length)),
            lineMarkerChange: redraw, domEventHandlers: {click: (v, line) => {
                const item = items.find(i => v.state.doc.lineAt(toLocal(i.from)).from === line.from);
                if (item) live.onFeedback?.(item.id);
                return !!item;
            }}}),
        cm.EditorView.updateListener.of(u => {
            if (u.selectionSet || u.docChanged) cursor();
            if (u.docChanged && pending().length) schedule();
        }),
    ];
    function stop() {
        generation++;
        stopped = true;
        clearTimeout(timer); clearTimeout(cursorTimer);
        timer = cursorTimer = null;
        running = pulling = false;
        people = []; items = []; spaces(); view?.dom.classList.remove('live-with-people');
    }
    const valid = pos => Number.isInteger(pos) && pos >= 0 && pos <= (pending()[0]?.changes.length ?? view.state.doc.length);
    return {
        extensions, stop, schedule,
        attach(v) { view = v; synced = v.state.doc; saved = waits = null; stopped = false; lastCursor = ''; cursor(); },
        methods: {
            version, selection, receive, kept, unsent: () => pending().length > 0,
            savedAt(at) { waits = at; if (at === version()) saved = synced; },
            setPeople(list) {
                if (stopped) return;
                people = list.filter(p => p.client !== live.client && valid(p.head) && (p.version == null || p.version === version()));
                view.dispatch({effects: repaint.of(null)});
                spaces();
            },
            setFeedback(list) {
                if (stopped) return;
                items = list.filter(i => !i.done && valid(i.from));
                view.dispatch({effects: repaint.of(null)});
                spaces();
            },
            feedbackPosition: id => items.find(i => i.id === id)?.from,
            goTo(position) {
                if (stopped || !valid(position)) return;
                view.dispatch({selection: {anchor: toLocal(position)}, scrollIntoView: true});
                view.focus();
            },
        },
    };
}

const mounted = new WeakMap();
export function mount(container, {path, text, readOnly = true, onChange, live}) {
    mounted.get(container)?.destroy();
    const filename = path.split('/').pop().toLowerCase();
    const ext = filename === 'cmakelists.txt' ? 'cmake' : filename === 'dockerfile' ? 'dockerfile' : /\.([^.\/]+)$/.exec(path)?.[1].toLowerCase();
    const [language, , parser] = formats.find(([, extensions]) => extensions.includes(ext)) || ['Plain text'];
    const appearance = new cm.Compartment();
    const dark = () => document.documentElement.dataset.theme !== 'light';
    const rights = new cm.Compartment();
    const session = live && collaboration(live);
    const state = (doc, version, locked) => cm.EditorState.create({
        doc,
        extensions: [
            appearance.of(cm.EditorView.darkTheme.of(dark())), theme, colors, paint,
            cm.closeBrackets(), cm.highlightSelectionMatches(),
            cm.EditorState.allowMultipleSelections.of(true), parser ? parser() : [], cm.lineNumbers(), cm.foldGutter(), cm.highlightSpecialChars(),
            cm.highlightActiveLine(), cm.highlightActiveLineGutter(), cm.drawSelection(),
            cm.history(), cm.bracketMatching(), cm.indentOnInput(), cm.search({top: true}), words,
            cm.EditorState.tabSize.of(4), cm.indentUnit.of('    '),
            // Leave Tab available for keyboard navigation. Ctrl/Cmd + [ and ] change indentation.
            cm.keymap.of([...cm.closeBracketsKeymap, ...cm.foldKeymap, ...cm.searchKeymap, ...cm.historyKeymap, ...cm.defaultKeymap]),
            cm.EditorView.editorAttributes.of({class: 'review-colors'}),
            cm.EditorView.contentAttributes.of({'aria-label': path, spellcheck: 'false', autocapitalize: 'off'}),
            rights.of(access(locked)), session ? session.extensions(version) : [], cm.showPanel.of(status(language)),
            cm.EditorView.updateListener.of(update => {
                if (update.docChanged) onChange?.(live ? null : update.state.doc.toString());  // a large text is not copied for every key
            }),
        ],
    });
    const view = new cm.EditorView({parent: container, state: state(text, live?.version, readOnly)});
    session?.attach(view);
    const observer = new MutationObserver(() => {
        if (view.state.facet(cm.EditorView.darkTheme) !== dark())
            view.dispatch({effects: appearance.reconfigure(cm.EditorView.darkTheme.of(dark()))});
    });
    observer.observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});
    let disposed = false;
    const editor = {
        ...session?.methods,
        reset(text, version) {
            if (!session || disposed) return null;
            const draft = session.methods.unsent() ? session.methods.kept() : null;
            session.stop();
            view.setState(state(text, version, view.state.readOnly));
            session.attach(view);
            return draft;
        },
        getText: () => view.state.doc.toString(),
        focus: () => view.focus(),
        setText(text) {
            const changes = between(view.state.doc.toString(), text);
            if (!changes.empty) view.dispatch({changes});
        },
        /** Puts kept text in again. What others wrote meanwhile stays. */
        putIn({base, text, changes}) {
            view.dispatch({changes: (changes || between(base, text)).map(between(base, view.state.doc.toString()))});
        },
        isReadOnly: () => view.state.readOnly,
        setReadOnly(locked) {
            if (!disposed && locked !== view.state.readOnly) {
                view.dispatch({effects: rights.reconfigure(access(locked))});
                if (!locked) session?.schedule();
            }
        },
        destroy() {
            if (disposed) return;
            disposed = true;
            session?.stop();
            observer.disconnect();
            mounted.delete(container);
            view.destroy();
        },
    };
    mounted.set(container, editor);
    return editor;
}
