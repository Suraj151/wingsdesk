// Colours code by file type, line by line. Small on purpose: comments, text, numbers, keywords, types and calls.
// Code.reader(path) -> a function(line) -> [[class, text], ...]; it remembers an open comment or text between lines.
(function () {
    'use strict';
    const words = s => new Set(s.split(' '));
    const C = words('abstract as async await bool boolean break byte case catch char class const constexpr continue crate debugger default delete do double else enum export extends extern false final finally float fn for from func function go goto if impl implements import in inline instanceof int interface internal let long loop match mod move mut namespace new nil null nullptr of operator override package private protected pub public readonly ref register return self short signed sizeof static struct super switch template this throw throws trait true try type typedef typeof uint8_t uint16_t uint32_t undefined union unsafe unsigned use using var virtual void volatile where while with yield setup loop HIGH LOW INPUT OUTPUT');
    const PY = words('and as assert async await break case class continue def del elif else except False finally for from global if import in is lambda match None nonlocal not or pass raise return self True try while with yield');
    const SH = words('alias break case cd continue do done echo elif else esac exit export false fi for function if in local return set shift source then true unset until while');
    const SQL = words('select from where insert into values update set delete create table drop alter add primary key foreign references on join left right inner outer group by order having limit as and or not null is in exists unique index begin end if then else case when architecture entity port signal process library use downto to std_logic local function return');
    const DATA = words('true false null yes no on off');
    const slash = { line: ['//'], block: [['/*', '*/']] }, hash = { line: ['#'], block: [] };
    const kinds = [
        [/\.(c|cc|cpp|cxx|h|hpp|ino|pde|rs|java|kt|kts|swift|go|cs|dart|js|mjs|cjs|jsx|ts|tsx|php|scala|glsl|wgsl|v|sv|proto)$/i, { ...slash, words: C, directive: true }],
        [/\.(css|scss|less)$/i, { line: [], block: [['/*', '*/']], words: new Set(), css: true }],
        [/\.(json|jsonc|json5|ipynb)$/i, { ...slash, words: DATA }],
        [/\.(py|pyi|pyw)$/i, { line: ['#'], block: [], triple: true, words: PY }],
        [/(\.(sh|bash|zsh|fish|ps1|mk|cmake|rb|pl)|(^|\/)(Makefile|Dockerfile|CMakeLists\.txt))$/i, { ...hash, words: SH }],
        [/\.(ya?ml|toml|ini|conf|cfg|env|properties)$/i, { line: ['#', ';'], block: [], words: DATA, key: true }],
        [/\.(sql|vhdl?|lua)$/i, { line: ['--'], block: [['/*', '*/']], words: SQL, anyCase: true }],
        [/\.(html?|xml|svg|vue|qrc|ui)$/i, { line: [], block: [['<!--', '-->']], words: new Set(), tags: true }],
        [/\.(asm|s)$/i, { line: [';', '@'], block: [['/*', '*/']], words: new Set() }],
        [/\.(md|markdown)$/i, { markdown: true }],
    ];
    const plain = text => [['', text]];

    function reader(path) {
        const kind = kinds.find(([test]) => test.test(path))?.[1];
        if (!kind) return plain;
        const rust = /\.rs$/i.test(path);
        let open = null;  // [its end, its class]
        if (kind.markdown) return text => {
            if (/^\s*```/.test(text)) { open = open ? null : true; return [['cc', text]]; }
            return open ? [['cs', text]] : /^#{1,6}\s/.test(text) ? [['ck', text]] : /^\s*>/.test(text) ? [['cc', text]] : plain(text);
        };
        return text => {
            // Too long to colour, but the end of an open comment or text still counts for the next lines.
            if (text.length > 20000) { if (open && text.includes(open[0])) open = null; return plain(text); }
            const out = [];
            let i = 0, rest = '';
            const put = (cls, s) => { if (rest) out.push(['', rest]); rest = ''; if (s) out.push([cls, s]); i += s.length; };
            const until = (from, [end, cls]) => {
                const at = text.indexOf(end, from);
                open = at < 0 ? [end, cls] : null;
                put(cls, text.slice(i, at < 0 ? undefined : at + end.length));
            };
            if (open) until(0, open);
            while (i < text.length) {
                const left = text.slice(i), first = left[0];
                if (kind.line.some(m => left.startsWith(m)) && !(first === '#' && !kind.triple && i && !/\s/.test(text[i - 1]))) { put('cc', left); break; }
                const block = kind.block.find(b => left.startsWith(b[0]));
                if (block) { until(i + block[0].length, [block[1], 'cc']); continue; }
                const triple = kind.triple && /^("""|''')/.exec(left)?.[1];
                if (triple) { until(i + 3, [triple, 'cs']); continue; }
                let m;
                // Rust: 'a is a lifetime, 'x' a character
                if (rust && first === "'" && !/^'(?:\\.[^']*|[^'\\])'/.test(left)) { rest += first; i++; continue; }
                if ((m = /^"(?:\\.|[^"\\])*"?/.exec(left)) || (m = /^'(?:\\.|[^'\\])*'/.exec(left)) || (m = /^`(?:\\.|[^`\\])*`/.exec(left))) { put('cs', m[0]); continue; }
                if (first === '`' && kind.words === C) { until(i + 1, ['`', 'cs']); continue; }
                if (kind.directive && (m = /^#\s*\w+/.exec(left)) && !text.slice(0, i).trim()) { put('ck', m[0]); continue; }
                if (kind.tags && (m = /^<\/?[\w:-]+|^\/?>/.exec(left))) { put('ck', m[0]); continue; }
                if (kind.css && (m = /^#[0-9a-f]{3,8}\b|^\d*\.?\d+[a-z%]*/i.exec(left))) { put('cn', m[0]); continue; }
                if (kind.css && (m = /^--?[\w-]+|^[a-z-]+(?=\s*:)/i.exec(left))) { put('ct', m[0]); continue; }
                if ((m = /^(?:0x[\da-f_]+|0b[01_]+|\d[\d_]*\.?\d*(?:e[+-]?\d+)?)\w*/i.exec(left))) { put('cn', m[0]); continue; }
                if ((m = /^[A-Za-z_$][\w$]*/.exec(left))) {
                    const w = m[0], next = left.slice(w.length);
                    const cls = kind.words.has(kind.anyCase ? w.toLowerCase() : w) ? 'ck' : kind.key && /^\s*[:=]/.test(next) ? 'ct'
                        : /^\s*\(/.test(next) ? 'cf' : /^[A-Z]\w*[a-z]/.test(w) ? 'ct' : '';
                    if (cls) put(cls, w); else { rest += w; i += w.length; }
                    continue;
                }
                rest += first;
                i++;
            }
            put('', '');
            return out;
        };
    }
    window.Code = { reader };
})();
