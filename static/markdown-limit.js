/** Keeps the page free while any text is turned into Markdown: a message, a job, a skill, a file preview.

    marked looks for emphasis, code and addresses again from every sign, so a long word before an "@" or thousands of "*"
    in one paragraph hold the page for seconds, for everybody who opens the channel. Here the work of a paragraph is
    estimated before it starts. One that is too dear is shown as plain text, complete and with its line breaks; every
    other paragraph keeps its form. Counted, not timed: the same text looks alike on every computer. */
(() => {
    const SMALL = 2e3, ONE = 3e5, ALL = 3e5, EACH = 5, DEEP = 12, AHEAD = 15e6;  // chosen by measuring: 65,536 characters of any kind stay under about 150 ms
    const {Lexer} = marked, {lex, blockTokens, inlineTokens} = Lexer.prototype;
    function work(text) {
        // Dear is a sign without an end: marked looks for it to the end of the paragraph. Closed code, bold and links and
        // an underscore inside a name are read once.
        const open = text.replace(/`[^`\n]+`|\*\*[^*\n]+\*\*|\[[^[\]\n]*\]\([^()\s]*\)|(?<=[^\W_])_+(?=[^\W_])/g, '');
        const count = (where, signs) => { let n = 0; for (const _ of where.matchAll(signs)) n++; return n; };
        // A long word that ends in "@" is tried as a mail address from each of its letters, and the marks (or &lt;) at the end
        // of a web address are taken off one by one. Each run is read once here, also when no "@" follows it.
        let words = 0;
        if (text.includes('@')) for (const [word] of text.matchAll(/[^\s@]{64,}@?/g)) if (word.endsWith('@')) words += word.length ** 2;
        if (/:\/\/|www\./i.test(text)) for (const [marks] of text.matchAll(/(?:&\w{1,31};|[?!.,:;*_'"~()&]){64,}/g)) words += marks.length ** 2;
        for (const [spaces] of text.matchAll(/ {64,}/g)) words += spaces.length ** 2;  // two at the end of a line are a break
        return (count(open, /[*_~`]/g) + count(text, /[*_~`[\]!<\\]/g) / 50) * text.length + words / 20;
    }
    const plain = text => text.replace(/[<>"']|&(?!(#\d{1,7}|#[Xx][a-fA-F0-9]{1,6}|\w+);)/g,
        c => ({'<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;', '&': '&amp;'})[c]);
    Lexer.prototype.lex = function(text) {
        this.spent = this.deep = this.ahead = 0;
        this.most = Math.max(ALL, EACH * text.length);  // a long file may cost more than a message, in step with its length
        return lex.call(this, text);
    };
    // A list or quote inside another reads its text again at every level: from the twelfth on it stays as written.
    Lexer.prototype.blockTokens = function(text, tokens = [], ...rest) {
        // Inside a list item marked looks ahead from every line to the end of its paragraph.
        let ahead = 0;
        if (!this.state.top) for (const part of text.split(/\n[^\S\n]*\n/)) ahead += part.length * (part.split('\n').length - 1);
        if (this.deep >= DEEP || (this.ahead += ahead) > AHEAD) {
            this.ahead -= ahead;
            tokens.push({type: 'text', raw: text, text, tokens: this.inline(text)});
            return tokens;
        }
        this.deep++;
        try { return blockTokens.call(this, text, tokens, ...rest); }
        finally { this.deep--; }
    };
    Lexer.prototype.inlineTokens = function(text, tokens = []) {
        const cost = work(text);
        this.spent += cost;
        if (cost <= SMALL || (cost <= ONE && this.spent <= this.most)) return inlineTokens.call(this, text, tokens);
        this.spent -= cost;
        text.split('\n').forEach((line, i) => {
            if (i) tokens.push(this.options.breaks ? {type: 'br', raw: '\n'} : {type: 'text', raw: '\n', text: '\n'});
            if (line) tokens.push({type: 'text', raw: line, text: plain(line)});
        });
        return tokens;
    };
})();
