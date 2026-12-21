"""No text that a person has to read or type is smaller than the rest of the page, and a field in use has one frame, not two. On every page, and in the find bar of a file.

Parts from a library bring their own sizes: the find bar of the editor had fields at 70 % of the text around it.
Run: ../../.tools/desktop-qt/bin/python text_sizes.py [page,page] [--shots DIR]
"""
import base64
import sys
from pathlib import Path

from every_page import CLOSE, House

LEAST, FIELD = 11, 13  # pixels: any text, and what the person types
SMALL = r"""((least, field) => {
  const out = new Map(), say = (e, why, size) => {
    const key = [e.tagName.toLowerCase(), e.id, [...e.classList].slice(0, 2).join('.')].join('|');
    if (!out.has(key)) out.set(key, `${why} ${size}px ${key} "${(e.placeholder || e.value || e.textContent || '').trim().slice(0, 30)}"`);
  };
  const seen = e => e.checkVisibility({opacityProperty: true, visibilityProperty: true}) && e.getBoundingClientRect().width > 2;
  const size = e => { let s = parseFloat(getComputedStyle(e).fontSize); for (let p = e; p; p = p.parentElement) s *= parseFloat(getComputedStyle(p).zoom) || 1; return Math.round(s * 10) / 10; };
  for (const e of document.querySelectorAll('input:not([type=checkbox], [type=radio], [type=range], [type=color], [type=hidden], [type=file]), textarea, select'))
    if (seen(e) && size(e) < field) say(e, 'field', size(e));
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const e = walk.currentNode.parentElement;
    if (/[\p{L}\p{N}]/u.test(walk.currentNode.data) && !e.closest('script, style, svg, .sr-only, .visually-hidden, .person-avatar') && size(e) /* 0: a sign with its word for readers */ && seen(e) && size(e) < least) say(e, 'text', size(e));
  }
  return [...out.values()];
})(%d, %d)""" % (LEAST, FIELD)
FRAMES = r"""(async () => {  // the app's own window has a frame for everything in use; a field in a box that lights up must not show it too
  document.documentElement.classList.add('desktop');
  const still = document.head.appendChild(Object.assign(document.createElement('style'), {textContent: '* { transition: none !important; }'}));
  const out = new Set(), look = e => { const s = getComputedStyle(e); return s.borderTopWidth === '0px' ? '' : s.borderTopColor + s.boxShadow; };
  for (const e of document.querySelectorAll('input:not([type=checkbox], [type=radio], [type=range], [type=color], [type=hidden], [type=file]), textarea, select, [contenteditable=true]')) {
    if (!e.checkVisibility({visibilityProperty: true}) || e.disabled || e.getBoundingClientRect().width < 3) continue;
    const boxes = [];
    for (let p = e.parentElement; p && p !== document.body && boxes.length < 4; p = p.parentElement) boxes.push(p);
    document.activeElement?.blur();
    const own = look(e), before = boxes.map(look);
    e.focus({preventScroll: true});
    if (document.activeElement !== e) continue;
    const s = getComputedStyle(e), name = `${e.id || e.className || e.name} "${e.placeholder || e.getAttribute('aria-label') || ''}"`;
    const line = s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0, box = boxes.some((p, i) => look(p) !== before[i]);
    if (line && box) out.add('two frames: ' + name);
    if (!line && !box && look(e) === own) out.add('no frame: ' + name);
  }
  still.remove(); document.activeElement?.blur();
  return [...out];
})()"""
FIND = r"""(() => {
  const bar = document.querySelector('.cm-search'), box = bar.getBoundingClientRect(), size = e => parseFloat(getComputedStyle(e).fontSize);
  const parts = [...bar.querySelectorAll('input, button, label')], round = parts.map(e => e.getBoundingClientRect());
  return {small: parts.filter(e => !e.matches('[type=checkbox]') && size(e) < 13).map(e => e.name || e.textContent),
    low: parts.filter(e => e.matches('[type=text], .cm-textfield, .cm-button') && e.offsetHeight < 30).map(e => e.name),
    out: parts.filter((e, i) => round[i].left < box.left || round[i].right > box.right + 1 || round[i].bottom > box.top + bar.scrollHeight + 1).map(e => e.name || e.textContent),
    over: parts.filter((e, i) => parts.some((o, j) => i < j && !e.contains(o) && !o.contains(e) && round[i].left < round[j].right - 1 && round[j].left < round[i].right - 1 &&
      round[i].top < round[j].bottom - 1 && round[j].top < round[i].bottom - 1)).map(e => e.name || e.textContent),
    words: parts.filter(e => e.matches('button, label')).map(e => e.textContent.trim()), typed: bar.querySelector('[name=search]').value};
})()"""


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    shots = Path(args.pop()) if "--shots" in sys.argv else None
    bad, cases = [], 0
    with House(team=not args) as house:
        desk = house.desk
        house.room.call("Emulation.setFocusEmulationEnabled", enabled=True)  # frames show only in a window that is in use
        for name, (enter, ready) in house.pages.items():
            if args and name not in args[0].split(","):
                continue
            desk.js(CLOSE)
            desk.js(f"(() => {{ {enter} }})()")
            desk.wait(ready, name)
            cases += 1
            bad += [f"{name}: {line}" for line in desk.js(SMALL)]
            bad += [f"{name}: {line}" for line in desk.js(FRAMES)]
            if name != "files":
                continue
            desk.js("[...document.querySelectorAll('.workspace-window [aria-label=Files] [role=treeitem]')].find(e => e.dataset.path === 'README.md').dispatchEvent(new MouseEvent('click', {bubbles: true, detail: 2}))")
            desk.wait("!!document.querySelector('.wd-editor-bar button')", "the open file")
            desk.click(".wd-editor-bar button")
            desk.wait("!!document.querySelector('.cm-search input:focus')", "the find bar")
            desk.type("shop")
            for theme in ("dark", "light"):
                desk.js(f"document.documentElement.dataset.theme = '{theme}'")
                for width in (1280, 900, 420):
                    house.room.resize(width, 900)
                    desk.wait(f"innerWidth === {width}", "the width")
                    got = desk.js(FIND)
                    cases += 1
                    bad += [f"find bar {theme} {width}: {k} {got[k]}" for k in ("small", "low", "out", "over") if got[k]]
                    if got["typed"] != "shop" or {"Next", "Previous", "Match case", "Whole word", "Replace all"} - set(got["words"]):
                        bad.append(f"find bar {theme} {width}: words {got['words']} {got['typed']}")
                    if shots:
                        shots.mkdir(parents=True, exist_ok=True)
                        (shots / f"find-{theme}-{width}.png").write_bytes(base64.b64decode(house.room.call("Page.captureScreenshot", format="png")["data"]))
            house.room.resize(1280, 900)
            desk.js("document.documentElement.dataset.theme = 'dark'")
            bad += [f"file: {line}" for line in desk.js(SMALL)]
            desk.key("Escape")
    print(*sorted(set(bad)), sep="\n")
    print(f"text sizes: {cases} cases, {len(set(bad))} faults")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
