// Colours code by file type, line by line. Small on purpose: comments, text, numbers, keywords, types and calls.
// The type comes from the file's name. Without a known ending it is found from the first lines (text, optional).
// Code.reader(path, text) -> a function(line) -> [[class, text], ...]; it remembers an open comment or text between lines.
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
        [/\.(c|cc|cpp|cxx|h|hpp|ino|pde|rs|java|kt|kts|swift|go|cs|dart|js|mjs|cjs|jsx|ts|tsx|php|scala|glsl|wgsl|v|sv|proto|m|mm|cu|cl|groovy|gradle|hlsl|vert|frag|zig|graphql|ld)$/i, { ...slash, words: C, directive: true }],
        [/\.(css|scss|less)$/i, { line: [], block: [['/*', '*/']], words: new Set(), css: true }],
        [/\.(json|jsonc|json5|ipynb)$/i, { ...slash, words: DATA }],
        [/\.(py|pyi|pyw)$/i, { line: ['#'], block: [], triple: true, words: PY }],
        [/(\.(sh|bash|zsh|fish|ps1|mk|cmake|rb|pl|pm|r|jl|nix|tf|ex|exs)|(^|\/)(Makefile|GNUmakefile|Dockerfile|Containerfile|CMakeLists\.txt|Gemfile|Rakefile|PKGBUILD|\.bashrc|\.profile|\.zshrc))$/i, { ...hash, words: SH }],
        [/\.(ya?ml|toml|ini|conf|cfg|env|properties|service|desktop|editorconfig|gitconfig|lock)$/i, { line: ['#', ';'], block: [], words: DATA, key: true }],
        [/\.(sql|vhdl?|lua)$/i, { line: ['--'], block: [['/*', '*/']], words: SQL, anyCase: true }],
        [/\.(html?|xml|svg|vue|qrc|ui|xhtml|plist|csproj|svelte|xsd|xsl)$/i, { line: [], block: [['<!--', '-->']], words: new Set(), tags: true }],
        [/\.(asm|s)$/i, { line: [';', '@'], block: [['/*', '*/']], words: new Set() }],
        [/\.(md|markdown)$/i, { markdown: true }],
    ];
    const plain = text => [['', text]];
    const TEXT = /\.(txt|log|csv|tsv|rst|adoc|tex|lst)$/i;  // known, and nothing to colour
    const like = name => kinds.find(([test]) => test.test(name))[1];

    /** For a file whose name says nothing: its first line, then what most of its lines look like. */
    function guess(text) {
        const first = /^\uFEFF?(.*)/.exec(text)[1];
        if (first.startsWith('#!')) return like(/python/.test(first) ? 'x.py' : /\b(node|deno|bun)\b/.test(first) ? 'x.js' : /php/.test(first) ? 'x.php' : /\blua/.test(first) ? 'x.lua' : 'x.sh');
        if (/^\s*(<\?xml|<!doctype|<html|<svg)/i.test(text)) return like('x.html');
        if (/^\s*<\?php/.test(text)) return like('x.php');
        if (/^\s*[[{]\s*("|[[{\]}]|$)/m.test(text.slice(0, 200)) && /^\s*[[{]/.test(text) && /"\s*:|^\s*\[/.test(text)) return like('x.json');
        const tries = [
            ['x.c', /^\s*(#\s*(include|define|ifdef|ifndef|pragma)\b|\/\/|(const|let|var|function|export|fn|pub|void|int|public|private|static|struct|package|using)\b.*[;{(]|\}\s*[;,)]?\s*$)/],
            ['x.py', /^\s*((def|class)\s+\w+.*:\s*$|(import|from)\s+[\w.]+(\s+import\b.*)?\s*$|(if|for|while|elif|else|try|except|with)\b.*:\s*$)/],
            ['x.sh', /^\s*(FROM|RUN|COPY|ENTRYPOINT|WORKDIR|echo|export|fi|done|esac|then|set -)\b/],
            ['x.yml', /^(\s*-\s+)?[\w.-]+\s*(:(\s|$)|=)|^\[[^\]]+\]\s*$/],
            ['x.md', /^(#{1,6}\s+\S|```|\s*[*-]\s+\S.*[a-z]\s[a-z])/]];
        const lines = text.split('\n').filter(l => l.trim()).slice(0, 60);
        const found = tries.map(([name, test]) => [lines.filter(l => test.test(l)).length, name]).sort((a, b) => b[0] - a[0])[0];
        return lines.length && found[0] >= Math.max(1, lines.length * .2) ? like(found[1]) : null;
    }

    function reader(path, sample = '', state = {}) {
        const kind = kinds.find(([test]) => test.test(path))?.[1] || (sample && !TEXT.test(path) ? guess(sample.slice(0, 8000)) : null);
        if (!kind) return plain;
        const rust = /\.rs$/i.test(path);
        // state.open holds the multiline delimiter and class, or a Markdown fence flag.
        if (kind.markdown) return text => {
            if (/^\s*```/.test(text)) { state.open = state.open ? null : true; return [['cc', text]]; }
            return state.open ? [['cs', text]] : /^#{1,6}\s/.test(text) ? [['ck', text]] : /^\s*>/.test(text) ? [['cc', text]] : plain(text);
        };
        return text => {
            // Too long to colour, but the end of an open comment or text still counts for the next lines.
            if (text.length > 20000) { if (state.open && text.includes(state.open[0])) state.open = null; return plain(text); }
            const out = [];
            let i = 0, rest = '';
            const put = (cls, s) => { if (rest) out.push(['', rest]); rest = ''; if (s) out.push([cls, s]); i += s.length; };
            const until = (from, [end, cls]) => {
                const at = text.indexOf(end, from);
                state.open = at < 0 ? [end, cls] : null;
                put(cls, text.slice(i, at < 0 ? undefined : at + end.length));
            };
            if (state.open) until(0, state.open);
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
    /** Colours the rows of a diff. Only the look changes: the text of a line stays exactly what it is. */
    function painter(path, diff) {
        const side = sign => diff.slice(0, 12000).split('\n').filter(l => l[0] === ' ' || l[0] === sign).map(l => l.slice(1)).join('\n');
        // The old and the new file each have their own open comments and texts.
        const now = side('+'), sample = now.trim() ? now : side('-');
        const oldState = {}, newState = {};
        const older = reader(path, sample, oldState), newer = reader(path, sample, newState);
        function tokens(cls, code) {
            if (cls === 'ctx') older(code);
            return cls === 'del' ? older(code) : newer(code);
        }
        const paint = row => {
            if (row.classList.contains('hunk') || row.classList.contains('meta')) return false;
            const cell = row.lastChild, line = cell.textContent, code = line.slice(1), sign = document.createElement('span');
            const colored = tokens(row.classList.contains('del') ? 'del' : row.classList.contains('ctx') ? 'ctx' : 'add', code);
            sign.className = 'review-sign';
            sign.textContent = line[0] || ' ';
            cell.replaceChildren(sign, ...colored.map(([cls, s]) => {
                if (!cls) return document.createTextNode(s);
                const part = document.createElement('span');
                part.className = cls;
                part.textContent = s;
                return part;
            }));
            return true;
        };
        // The delimiter pairs are replaced, never mutated. No tokens or DOM nodes are retained.
        paint.save = () => [oldState.open, newState.open];
        paint.restore = pair => { [oldState.open, newState.open] = pair; };
        paint.advance = item => tokens(item.cls, item.line.slice(1));
        return paint;
    }
    window.Code = { reader, painter };
})();
