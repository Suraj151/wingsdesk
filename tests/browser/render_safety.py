"""Chat text must never run code or load active content in the page, and normal formatting must survive.

Every payload goes through the page's real renderMarkdown and styleHashtags, then into a live element.
Usage:  ../../.tools/desktop-qt/bin/python render_safety.py
"""
import json
import sys
import time

from fuzz_inputs import XSS
from live_harness import LiveRoom

SET = "window.__xss=1"
MORE = [
    f"[x](data:text/html;base64,PHNjcmlwdD5wYXJlbnQuX194c3M9MTwvc2NyaXB0Pg==)",
    f"[x](vbscript:{SET})", f"[x](java\tscript:{SET})", f"[x](java&#115;cript:{SET})", f"[x](&#106;avascript:{SET})",
    f"![x](data:image/svg+xml,<svg onload={SET}>)",
    # Text inside an attribute that the link, mention, path and hashtag passes must not break out of.
    f"![x https://a.b/onerror={SET}//](http://127.0.0.1:9/x)",
    f"![x @claude/onerror={SET}//](http://127.0.0.1:9/x)",
    f"![x /home/a/onerror={SET}//](http://127.0.0.1:9/x)",
    f"![x> #tag onerror={SET}//](http://127.0.0.1:9/x)",
    f'[y](http://127.0.0.1:9/ "t https://a.b/onmouseover={SET}//")',
    # Code fences that are not code to the markdown parser.
    f"a ```<img src=x onerror={SET}>``` b", f"`` `<img src=x onerror={SET}> ", f"\\`<img src=x onerror={SET}>`",
    f"```\n```<iframe srcdoc='<script>parent.__xss=1</script>'></iframe>```\n```",
    f"C:\\a\\`<img src=x onerror={SET}>`",
]
CHECK = """(() => {
  const bad = [], ok = new Set('A BLOCKQUOTE BR CODE DEL EM H1 H2 H3 H4 H5 H6 HR IMG INPUT LI OL P PRE SPAN STRONG TABLE TBODY TD TH THEAD TR UL'.split(' '));
  for (const el of document.querySelectorAll('#safe *')) {
    if (!ok.has(el.tagName)) bad.push(el.outerHTML.slice(0, 120));
    for (const a of el.attributes) if (/^on/i.test(a.name)) bad.push(el.outerHTML.slice(0, 120));
    for (const u of ['href', 'src']) if (el.hasAttribute(u) && !['http:', 'https:', 'mailto:'].includes(new URL(el[u]).protocol)) bad.push(el.outerHTML.slice(0, 120));
    if (el.tagName === 'A') el.dispatchEvent(new MouseEvent('mouseover', {bubbles: true}));
  }
  return {bad, ran: !!window.__xss};
})()"""
# text, selector, and the text content expected there
KEEP = [
    ("**bold** and *it* and ~~no~~", "strong", "bold"), ("*it*", "em", "it"), ("`a < b > c`", "code", "a < b > c"),
    ("```html\n<b>x</b>\n```", "pre code.language-html", "<b>x</b>\n"), ("1 < 2 > 0 <b>x</b>", "", "1 < 2 > 0 <b>x</b>"),
    ("| a | b |\n|---|---|\n| 1 | 2 |", "td", "1"), ("- [x] done", "input[type=checkbox]:checked:disabled", ""),
    ("3. three", "ol[start='3'] li", "three"), ("[site](https://a.invalid/x?a=1&b=2)", "a[href='https://a.invalid/x?a=1&b=2'][target=_blank]", "site"),
    ("see https://a.invalid/q?x=1&y=2 now", "a[href='https://a.invalid/q?x=1&y=2']", "https://a.invalid/q?x=1&y=2"),
    ("hi @claude", "span.mention", "@claude"), ("a #topic b", "span.msg-hashtag", "#topic"),
    ("in /home/me/a-b.txt", "a.file-link[data-path='/home/me/a-b.txt']", "/home/me/a-b.txt"),
    ("in `/home/me/a.txt`", "code a.file-link", "/home/me/a.txt"),
    ("![pic](/uploads/a.png)", "img[src='/uploads/a.png'][alt=pic]", ""),
]


def main():
    failures = 0
    with LiveRoom() as room:
        room.open_page()
        time.sleep(.5)  # the platform answer arrives after the page is ready
        room.js("(() => { serverPlatform = 'linux'; const d = document.createElement('div'); d.id = 'safe'; document.body.append(d); })()")
        show = "(() => { document.querySelector('#safe').innerHTML = styleHashtags(renderMarkdown(%s)); })()"
        payloads = list(dict.fromkeys([*XSS, *MORE, *(f"`{x}`" for x in XSS), *("a ```" + x + "``` b" for x in XSS)]))
        for text in payloads:
            room.js("window.__xss = 0")
            room.js(show % json.dumps(text))
            time.sleep(.03)
            got = room.js(CHECK)
            if got["bad"] or got["ran"]:
                failures += 1
                print("  FAIL", "RAN CODE" if got["ran"] else "unsafe markup", json.dumps(text)[:110], got["bad"][:1])
        for text, selector, want in KEEP:
            room.js(show % json.dumps(text))
            got = room.js("(() => { const r = document.querySelector('#safe'), e = %s ? r.querySelector(%s) : r; return e && e.textContent; })()"
                          % (json.dumps(selector), json.dumps(selector)))
            if got is None or got.strip() != want.strip():
                failures += 1
                print("  FAIL formatting", json.dumps(text), "->", json.dumps(got))
        # A path link asks the server to open exactly that path, through one page-wide handler.
        room.js("window.__opened = []; openPath = p => __opened.push(p)")
        room.js(show % json.dumps("in /home/me/x.txt"))
        room.js("document.querySelector('#safe a.file-link').click()")
        if room.js("__opened") != ["/home/me/x.txt"]:
            failures += 1
            print("  FAIL path link click", room.js("__opened"))
        ms = room.js("(() => { const t = '**a** `b` https://a.invalid/x @claude\\n'.repeat(20), s = performance.now(); for (let i = 0; i < 200; i++) renderMarkdown(t); return (performance.now() - s) / 200; })()")
    print(f"render_safety: {len(payloads)} payloads, {len(KEEP)} formats, {failures} failures, {ms:.2f} ms per 20-line message")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
