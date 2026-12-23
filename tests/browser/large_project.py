"""Disposable monorepo fixture. No network, no access to the user's repositories."""
import json
import subprocess
import time
from pathlib import Path

DEEP = 'apps/board/src/lib/drivers/sensors'
TARGET = DEEP + '/thermometer_π.py'
MODULE = 'apps/firmware'


def populate(root, count=500000):
    root = Path(root).resolve()
    root.mkdir(exist_ok=False)
    def git(folder, *args):
        subprocess.run(['git', '-C', str(folder), '-c', 'user.name=Fixture', '-c', 'user.email=test@example.org',
                        '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', *args], check=True)
    def write(path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    lib = root.parent / 'fixture-library'
    lib.mkdir()
    git(lib, 'init', '-q')
    write(lib / 'src/main.c', 'int answer = 42;\n')
    write(lib / '.gitignore', 'private-build/\n')
    git(lib, 'add', '.')
    git(lib, 'commit', '-qm', 'temporary module')
    git(root, 'init', '-q')
    write(root / '.gitignore', 'node_modules/\n')
    write(root / TARGET, 'value = 37\n')
    write(root / DEEP / 'remove.txt', 'remove me\n')
    write(root / 'README.md', 'Fixture\n\U0001F600 naïve café\n')
    write(root / 'samples/big.py', 'x = 123\n' * 524288)
    write(root / 'samples/big.txt', 'notes 12345\n' * 524288)
    git(root, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(lib), MODULE)
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'temporary project')
    assert (root / MODULE / '.git').is_file()
    write(root / MODULE / 'private-build/thermometer_hidden.c', 'ignored\n')
    write(root / 'node_modules/thermometer_ignored.js', 'ignored\n')
    write(root / '.env', 'TEST_ONLY=1\n')
    (root / 'linked').symlink_to(lib, target_is_directory=True)
    started = time.monotonic()
    for start in range(0, count, 1000):
        folder = root / ('node_modules' if start < count // 5 else 'packages') / f'pkg{start // 1000:04}'
        folder.mkdir(parents=True)
        for n in range(start, min(count, start + 1000)):
            (folder / f'source{n:06}.js').touch()
    print(f'Built {count} files in {time.monotonic() - started:.1f}s', flush=True)


def exercise(h, root, maya, ben):
    pages = (maya, ben)

    def row(path, section=0):
        return f"""document.querySelectorAll('.wt-section')[{section}]?.querySelector('.wt-row[data-path="{path}"]')"""

    def expand(page, path):
        page.wait(f"!!{row(path)}", path, 400)
        page.js(f"{row(path)}.dispatchEvent(new MouseEvent('click', {{bubbles:true, detail:1}}))")

    def action(page, path, label):
        page.wait(f"!!{row(path)}", path)
        page.js(f"{row(path)}.dispatchEvent(new MouseEvent('contextmenu', {{bubbles:true}}))")
        h.click(page, label, "document.querySelector('.wt-menu')")

    start = time.monotonic()
    for page in pages:
        h.click(page, "Open files", "document.querySelector('#workspace-list')")
    for page in pages:
        page.wait(f"!!{row('apps')} && !!{row('packages')}", "root folders", 300)
        for hidden in ('.git', '.env', 'linked', 'node_modules'):
            assert not page.js(f"!!{row(hidden)}"), hidden
    print(f'Both roots ready in {time.monotonic()-start:.2f}s')
    for path in ('apps', MODULE, MODULE + '/src'):
        for page in pages:
            expand(page, path)
    for page in pages:
        page.wait(f"!!{row(MODULE + '/src/main.c')}", "submodule contents")
        assert not page.js(f"!!{row(MODULE + '/private-build')}")
    for path in reversed([Path(DEEP), *Path(DEEP).parents]):
        if str(path) not in ('.', 'apps'):
            for page in pages:
                expand(page, str(path))
    for page in pages:
        page.wait(f"!!{row(TARGET)}", "nested file")
        page.js(f"{row(TARGET)}.dispatchEvent(new MouseEvent('click', {{bubbles:true, detail:2}}))")
    h.until(lambda: h.same(*pages, has=('value = 37',)), 'both opened nested file')
    for page, name in zip(pages, ('maya', 'ben')):
        h.cursor(page, 0)
        page.call('Input.insertText', text=f'# {name}\n')
    h.until(lambda: h.same(*pages, has=('# maya', '# ben', 'value = 37')) and
            (root / TARGET).read_text() == h.text(maya), 'shared edits converged on disk')
    for page in pages:
        page.wait(f"!!{row(TARGET, 1)}", "Changed files shows edited path", 400)
    old, new = DEEP + '/remove.txt', DEEP + '/renamed.txt'
    action(maya, old, 'Rename')
    maya.js(f"""(() => {{const i=document.querySelector('dialog[open] .workspace-extra input');
        i.value='{new}'; i.form.requestSubmit()}})()""")
    h.until(lambda: not (root / old).exists() and (root / new).read_text() == 'remove me\n'
            if (root / new).exists() else False, 'owner renamed file')
    ben.wait(f"!!{row(new)} && !{row(old)}", "member sees rename", 600)
    ben.js("window.confirm = question => question.includes('renamed.txt')")
    action(ben, new, 'Delete')
    h.until(lambda: not (root / new).exists(), 'member deleted file')
    maya.wait(f"!!{row(TARGET)} && !{row(new)}", "owner sees deletion", 600)
    for page in pages:
        h.open_file(page, 'packages/pkg0499/source499999.js')
    print('Both windows opened a file by search')
    # Added 21 December 2026: the changed files follow the submodule the person is in, staged and not staged apart.
    module = root / MODULE
    title, back = f"{h.WINDOW}.querySelector('.wt-heading-name').textContent", f"{h.WINDOW}.querySelector('.wt-back')"
    groups = f"""JSON.stringify([...{h.WINDOW}.querySelectorAll('[role=tree]')[1].querySelectorAll('.wt-row')].map(r =>
        r.classList.contains('wt-heading') ? r.querySelector('.wt-name').textContent : [r.dataset.group, r.dataset.path, r.dataset.status].join(' ')))"""
    (module / 'src/main.c').write_text('int answer = 42; // staged\n')
    subprocess.run(['git', '-C', str(module), 'add', '.'], check=True)
    (module / 'src/main.c').write_text('int answer = 42; // staged, and more\n')
    (module / 'src/extra.c').write_text('int more;\n')
    main_c = MODULE + '/src/main.c'
    wanted = ['Staged (1)', f'staged {main_c} modified', 'Unstaged (2)', f'unstaged {MODULE}/src/extra.c added', f'unstaged {main_c} modified']
    for page in pages:
        page.js(f"{h.WINDOW}.querySelector('.wt-find').value = ''; {h.WINDOW}.querySelector('.wt-find').dispatchEvent(new Event('input', {{bubbles: true}}))")
        page.wait(f"!!{row(main_c)}", "the submodule is still open in the tree", 300)
        assert page.js(title) == 'Changed files' and page.js(f"{back}.hidden"), 'outside a submodule: the whole workspace'
        page.js(f"{row(main_c)}.click()")
        page.wait(f"{groups} === {json.dumps(json.dumps(wanted, separators=(',', ':')))}", "the submodule's own changes, staged and not staged", 600)
        assert page.js(title) == 'Changes in firmware' and not page.js(f"{back}.hidden")
        page.js(f"{back}.click()")
        page.wait(f"{title} === 'Changed files' && !!{row(MODULE, 1)} && !!{row(TARGET, 1)}", "back to the whole workspace", 600)
        page.js(f"{row(MODULE, 1)}.click()")
        page.wait(f"{title} === 'Changes in firmware' && {groups}.includes('Staged (1)')", "a click on a changed submodule lists what changed in it", 600)
    subprocess.run(['git', '-C', str(module), 'add', '.'], check=True)
    for page in pages:
        page.wait(f"{groups}.includes('Staged (2)') && !{groups}.includes('Unstaged')", "staged in a terminal: seen without a click", 1500)
        page.js(f"{row(TARGET)}.click()")
        page.wait(f"{title} === 'Changed files' && !!{row(TARGET, 1)}", "a file outside: the whole workspace again", 600)
    print('Changed files follow the submodule')
    # Added with the folder-by-folder tree: the submodule's own icon, a dot on a folder with changes, and text search.
    for page in pages:
        page.js(f"{h.WINDOW}.querySelector('.wt-find').value = ''; {h.WINDOW}.querySelector('.wt-find').dispatchEvent(new Event('input', {{bubbles: true}}))")
        page.wait(f"{row(MODULE)}?.dataset.repo === 'submodule' && {row(MODULE)}.title.startsWith('Submodule: firmware')", "submodule icon", 300)
        page.wait(f"!!{row('apps')}?.querySelector('.wt-dot')", "a folder with a changed file shows a dot", 400)
        if page is maya:
            page.js(f"{row('apps')}.scrollIntoView()")
            h.shot(page, "large")  # docs/images/workspace-large.png
        page.js(f"{h.WINDOW}.querySelector('.workspace-search-toggle').click()")
        page.js(f"(() => {{ const i = {h.WINDOW}.querySelector('.workspace-search input'); i.value = 'answer = 42'; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
        page.wait(f"[...{h.WINDOW}.querySelectorAll('.workspace-hit strong')].some(s => s.textContent === '{MODULE}/src/main.c')", "text search finds a line in the submodule", 400)
        assert not page.js(f"[...{h.WINDOW}.querySelectorAll('.workspace-hit strong')].some(s => /node_modules|private-build|linked/.test(s.textContent))")
        box = f"{h.WINDOW}.querySelector('.workspace-search')"
        def search(words=None, include=None, exclude=None):
            sets = ''.join(f"{box}.querySelector('{sel}').value = {value!r}; " for sel, value in
                           (('.workspace-find', words), ('.workspace-find-extra label:nth-child(1) input', include), ('.workspace-find-extra label:nth-child(2) input', exclude)) if value is not None)
            page.js(f"(() => {{ {sets}{box}.querySelector('.workspace-find').dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
        found = f"[...{h.WINDOW}.querySelectorAll('.workspace-hit strong')].some(s => s.textContent === '{MODULE}/src/main.c')"
        said = f"{box}.querySelector('p[role=status]').textContent"
        pressed = lambda name: page.js(f"{box}.querySelector('[data-switch={name}]').getAttribute('aria-pressed')")
        assert page.js(f"[...{box}.querySelectorAll('.fb-box .fb-switch')].map(b => b.textContent).join(' ')") == 'Aa ab .*'
        search(r'answer\s*=\s*\d+')
        page.wait(f"{said}.startsWith('Nothing found')", "without .* a regex is plain text", 400)
        page.js(f"{box}.querySelector('[data-switch=regex]').click()")
        assert pressed('regex') == 'true'
        page.wait(found, "the regex finds the line", 400)
        page.js(f"{box}.querySelector('.workspace-find').focus(); {box}.querySelector('.workspace-find').dispatchEvent(new KeyboardEvent('keydown', {{code: 'KeyC', key: 'c', altKey: true, bubbles: true}}))")
        assert pressed('case') == 'true', "Alt+C turns on match case"
        search(r'ANSWER\s*=')
        page.wait(f"{said}.startsWith('Nothing found')", "match case: ANSWER is not answer", 400)
        page.js(f"{box}.querySelector('.workspace-find').dispatchEvent(new KeyboardEvent('keydown', {{code: 'KeyC', key: 'c', altKey: true, bubbles: true}}))")
        page.wait(found, "Alt+C again: case ignored", 400)
        search('(answer')
        page.wait(f"{said}.startsWith('Invalid regex') && {box}.querySelector('.fb-box').classList.contains('fb-invalid')", "a bad regex is a clear message", 400)
        page.js(f"{box}.querySelector('.workspace-find').dispatchEvent(new KeyboardEvent('keydown', {{code: 'KeyR', key: 'r', altKey: true, bubbles: true}}))")
        assert pressed('regex') == 'false', "Alt+R turns .* off"
        page.wait(f"{said}.startsWith('Nothing found') && !{box}.querySelector('.fb-box').classList.contains('fb-invalid')", "without .* the same text is plain", 400)
        page.js(f"{box}.querySelector('.workspace-find').dispatchEvent(new KeyboardEvent('keydown', {{code: 'KeyW', key: 'w', altKey: true, bubbles: true}}))")
        assert pressed('word') == 'true', "Alt+W turns on whole word"
        search('answe')
        page.wait(f"{said}.startsWith('Nothing found')", "whole word: answe is not a word", 400)
        search('answer')
        page.wait(found, "whole word finds answer", 400)
        assert page.js(f"{box}.querySelector('.workspace-find-extra').hidden")
        page.js(f"{box}.querySelector('.workspace-find-more').click()")
        assert not page.js(f"{box}.querySelector('.workspace-find-extra').hidden") and page.js(f"{box}.querySelector('.workspace-find-more').getAttribute('aria-expanded')") == 'true'
        search(exclude=f'{MODULE}/**')
        page.wait(f"{said}.startsWith('Nothing found')", "files to exclude", 400)
        search(include='apps/**, *.c', exclude='')
        page.wait(found, "files to include with **", 400)
        search(include='apps/**', exclude='*.c')
        page.wait(f"{said}.startsWith('Nothing found')", "exclude wins over include", 400)
        page.js(f"{h.WINDOW}.querySelector('.workspace-search-toggle').click()")
        page.js(f"{h.WINDOW}.querySelector('.workspace-search-toggle').click()")
        assert pressed('word') == 'true' and page.js(f"{box}.querySelector('.workspace-find-extra label:nth-child(2) input').value") == '*.c', "kept while the window is open"
        page.js(f"{box}.querySelector('[data-switch=word]').click()")
        search('answer = 42', include='', exclude='')
        page.wait(found, "back to a plain search", 400)
        # The regex reads like ripgrep's (VS Code): \w and \b take ï, an empty match is skipped, every match is marked, \n crosses lines.
        mark = f"[...{h.WINDOW}.querySelectorAll('.workspace-hit-line mark')].map(m => m.textContent)"
        page.js(f"{box}.querySelector('[data-switch=regex]').click()")
        search(r'na\w+e\s')
        page.wait(f"{mark}.includes('naïve ')", "\\w and \\s are Unicode, the mark covers the match after an emoji", 400)
        search('ï*')
        page.wait(f"{mark}.includes('ï')", "an empty match does not hide the real one", 400)
        line_marks = lambda words: (f"[...{h.WINDOW}.querySelectorAll('.workspace-hit-line')].some(b => b.textContent.includes({words!r}) && "
                                    f"JSON.stringify([...b.querySelectorAll('mark')].map(m => m.textContent)) === ")
        search(r'na\w+e|caf\w')
        page.wait(line_marks('naïve') + '\'["naïve","café"]\')', "every match of a line is marked, as in VS Code", 400)
        search(r'\bcaf\w\b')
        page.wait(line_marks('café') + '\'["café"]\')', "\\b knows that é is a letter", 400)
        search(r'\bna\b')
        page.wait(f"{said}.startsWith('Nothing found')", "\\b: na is not a word in naïve", 400)
        search(r'Fixture\n\S+')
        page.wait(line_marks('Fixture') + '\'["Fixture"]\')', "\\n searches across lines and marks the first line", 400)
        search(r'na(?:ï\b|ïve)')
        page.wait(line_marks('naïve') + '\'["naïve"]\')', "a failed \\b tries the other alternative, as ripgrep", 400)
        search(r'Fixture\n\S+ na')
        page.wait(f"{said}.startsWith('1 line')", "one match across two lines", 400)
        search(r'\n\S+ na')
        page.wait(line_marks('naïve') + '\'["😀 na"]\')', "a match that starts with a line break is marked from the next line, as VS Code", 400)
        page.js(f"{box}.querySelector('[data-switch=regex]').click()")
        search(r'na\w+e')
        page.wait(f"{said}.startsWith('Nothing found')", "without .* the same text is plain", 400)
        print('Workspace search: Aa, ab, .*, Alt+C/W/R, bad regex, files to include and exclude work')
        page.js(f"{h.WINDOW}.querySelector('.workspace-search-toggle').click()")
    bad = [m for p in pages for m in getattr(p, "errors", [])]
    assert not bad, bad
    print('Submodule icon, folder dot and text search work for both')
