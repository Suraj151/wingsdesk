// The workspace owns navigation and checks access for each file it opens.
window.MarkdownPreview = (() => {
    function relative(path, href) {
        let name;
        try { name = decodeURIComponent(href.split(/[?#]/, 1)[0]); }
        catch { return null; }
        if (!name || name.startsWith('/') || /[:\\\x00-\x1f]/.test(name)) return null;
        const parts = path.split('/').slice(0, -1);
        for (const part of name.split('/')) {
            if (!part || part === '.') continue;
            if (part === '..') {
                if (!parts.length) return null;
                parts.pop();
            } else parts.push(part);
        }
        return parts.join('/');
    }

    function show(box, text, {path, open}) {
        const top = box.scrollTop, left = box.scrollLeft;
        const article = document.createElement('article');
        article.className = 'msg-text markdown-preview';
        const renderer = new marked.Renderer();
        // HTML in the file is never used. Its tags are left out, as they would only disturb, and the words between them stay.
        renderer.html = token => escapeHtml(token.text.replace(/<!--[\s\S]*?-->|<\/?[a-z][^>]*>/gi, ''));
        const fragment = sanitizedMarkdown(marked.parse(text, {renderer, breaks:false, gfm:true})).content;
        // The template stays inert until every image has been replaced.
        for (const image of fragment.querySelectorAll('img')) {
            const caption = document.createElement('em');
            caption.textContent = image.alt || 'Image';
            image.replaceWith(caption);
        }
        const headings = new Map();
        for (const h of fragment.querySelectorAll('h1,h2,h3,h4,h5,h6')) {
            const base = h.textContent.trim().toLowerCase().replace(/[^\p{L}\p{N}\p{M}\s_-]/gu, '').replace(/\s+/g, '-');
            let slug = base, n = 1;
            while (headings.has(slug)) slug = base + '-' + n++;
            headings.set(slug, h);
        }
        for (const link of fragment.querySelectorAll('a')) {
            const href = (link.getAttribute('href') || '').trim();
            if (/^(https?:\/\/|mailto:)/i.test(href)) {
                link.rel = 'noopener noreferrer';
                continue;
            }
            link.removeAttribute('href');
            link.removeAttribute('target');
            const file = relative(path, href);
            let heading;
            if (href.startsWith('#')) {
                try { heading = headings.get(decodeURIComponent(href.slice(1)).toLowerCase()); }
                catch { /* malformed fragment stays plain text */ }
            }
            if (!heading && !(file && open)) {
                link.replaceWith(...link.childNodes);
                continue;
            }
            link.setAttribute('role', 'link');
            link.tabIndex = 0;
            link.style.cursor = 'pointer';
            link.onclick = () => heading ? heading.scrollIntoView({block:'start'}) : open(file);
            link.onkeydown = e => {
                if (e.key === 'Enter') { e.preventDefault(); link.click(); }
            };
        }
        article.append(fragment);
        if (!text.trim()) article.textContent = 'This file is empty.';
        box.replaceChildren(article);
        box.scrollTop = top;
        box.scrollLeft = left;
    }
    return {show};
})();
