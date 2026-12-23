"""Double clicks a person makes on buttons that act once: Make skill (also with a slow server) and the Help button.

Make skill: a double click on the button makes one skill and opens it, with no error. Help (a menu button,
as in VS Code): a double click opens and closes the menu and the next click opens it; Guide and About double clicked in
the menu open once and stay open, because the second click lands beside the new window and must not close it.
"""
from live_harness import LiveRoom
from panel_tools import Desk, check
import time

VIEW = "document.querySelector('#skills-page[open]')?.dataset.view"
COUNT = "fetch('/api/skills', {headers: {'X-Session-Token': SESSION_TOKEN}, cache: 'no-store'}).then(r => r.json()).then(j => (j.skills || j).length)"
ERRORS = "(window.__errs || []).join(' | ')"
CLOSE_ALL = "document.querySelectorAll('dialog[open]').forEach(d => d.close()); document.querySelector('#help-menu') && (document.querySelector('#help-menu').hidden = true)"

with LiveRoom(1280, 800) as room:
    room.call("Page.addScriptToEvaluateOnNewDocument", source="window.__errs = []; addEventListener('error', e => __errs.push(e.message)); addEventListener('unhandledrejection', e => __errs.push(String(e.reason)));")
    d = Desk(room)
    d.open()
    js, wait = d.js, d.wait
    for n, slow in enumerate((0, 1500)):
        name = f"double-{n}"
        if slow:  # the answer to the save comes late, so the second click lands while it is under way
            js(f"""window.__fetch = window.__fetch || fetch; window.fetch = (u, o) => (o?.method === 'POST' && String(u).includes('/api/skills'))
                   ? new Promise(r => setTimeout(r, {slow})).then(() => __fetch(u, o)) : __fetch(u, o)""")
        d.click("#side-head-skill .channel-sidebar-header-add")
        wait(f"{VIEW} === 'edit'", "new skill form")
        d.fill("#skills-page input[name=name]", name)
        d.fill("#skills-page input[name=description]", "One line")
        d.fill("#skills-page textarea[name=body]", "Do it")
        d.click("#skills-page [data-action=save]", times=2)
        wait(f"{VIEW} === 'view'", "saved: its view")
        check(f"double click on Make skill makes one skill (slow server {slow} ms)", js(COUNT) == n + 1, js(COUNT))
        check(f"its view shows #{name}", d.text("#skills-title") == "#" + name, d.text("#skills-title"))
        check("no error", not js(ERRORS), js(ERRORS))
        js("window.fetch = window.__fetch || fetch")
        js("document.querySelector('#skills-page[open]')?.close()")

    # Help is a menu button (as VS Code's Help menu): a double click opens and closes it, the next click opens it.
    menu = "document.querySelector('#help-btn').getAttribute('aria-expanded') === 'true' && !document.querySelector('#help-menu').hidden"
    d.click("#help-btn", times=2)
    time.sleep(.3)
    state = js(menu)
    d.click("#help-btn")
    time.sleep(.3)
    check("Help: after a double click the next click turns the menu to its other state", js(menu) != state, (state, js(menu)))
    if not js(menu):
        d.click("#help-btn")
        wait(menu, "Help menu open")
    # Guide in the menu, double clicked: the guide opens once and stays usable; Escape closes it.
    guide = "document.querySelector('#help-menu .help-item')"
    check("Guide is the first item", js(guide + ".textContent.trim()").startswith("Guide"))
    d.click("#help-menu .help-item", times=2)
    time.sleep(.4)
    check("Guide double clicked: one guide open", js("document.querySelectorAll('#help-guide').length === 1 && _helpOpen"), js("[document.querySelectorAll('#help-guide').length, _helpOpen]"))
    check("the menu is closed", js("document.querySelector('#help-menu').hidden"))
    d.key("Escape")
    time.sleep(.3)
    check("Escape closes the guide", js("!document.querySelector('#help-guide') && !_helpOpen"))
    # About in the same menu: its window opens from a double click and stays.
    d.click("#help-btn")
    wait(menu, "Help menu open again")
    room.js("[...document.querySelectorAll('#help-menu .help-item')].find(b => b.textContent.includes('About')).id = 'about-item'")
    d.click("#about-item", times=2)
    time.sleep(.4)
    check("About double clicked: its window stays open", js("!!document.querySelector('#about-dialog[open]')"))
    d.key("Escape")
    time.sleep(.3)
    check("Escape closes it", not js("!!document.querySelector('#about-dialog[open]')"))
    check("no error", not js(ERRORS), js(ERRORS))

    # Every window that closes on a click beside it (one helper, window.closeOnClickBeside in core.js), checked the same way:
    # the second click of a double click lands beside it and keeps it; a press inside let go beside keeps it (text being
    # selected); one single click beside closes it.
    def press(x, y, n=1, up=None):
        d.mouse("mousePressed", x, y, button="left", buttons=1, clickCount=n)
        d.mouse("mouseReleased", *(up or (x, y)), button="left", clickCount=n)
        time.sleep(.25)

    def centre(selector):
        return js(f"(() => {{ const r = document.querySelector({selector!r}).getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")

    js("ws.send(JSON.stringify({type: 'message', text: 'a line for a job', channel: 'general'}))")
    wait("[...document.querySelectorAll('#messages .message')].some(m => m.dataset.rawText === 'a line for a job')", "message drawn")
    msg = js("[...document.querySelectorAll('#messages .message')].find(m => m.dataset.rawText === 'a line for a job').dataset.id")
    windows = [
        ("Guide", "closeHelp(); toggleHelp()", "!!document.querySelector('#help-guide')", "#help-guide .hg-module-title", "closeHelp()"),
        ("About", "HelpMenu.openAbout()", "!!document.querySelector('#about-dialog[open]')", "#about-dialog .help-body", "document.querySelector('#about-dialog')?.close()"),
        ("Convert to job", f"startJobFromMessage('{msg}')", "!document.querySelector('#convert-job-modal').classList.contains('hidden')", "#convert-job-modal .convert-job-actions", "closeConvertJobModal()"),
        ("Join a team channel (shared.js dialogs)", "document.querySelector('#channel-sidebar-add').click(); [...document.querySelectorAll('#channel-add-menu button')].find(b => b.textContent.includes('Join')).click()",
         "!!document.querySelector('#join-dialog[open]')", "#join-dialog .help-body", "document.querySelector('#join-dialog')?.close()"),
        ("Picture", "openImageModal('/static/favicon.ico')", "!document.querySelector('#image-modal').classList.contains('hidden')", "#image-modal img", "closeImageModal()"),
    ]
    for name, opener, is_open, inside, shut in windows:
        js(CLOSE_ALL)
        js(opener)
        wait(is_open, name + " open")
        time.sleep(.3)
        press(4, 4, n=2)
        check(f"{name}: the second click of a double click beside it keeps it open", js(is_open))
        press(*centre(inside), up=(4, 4))
        check(f"{name}: a press inside let go beside keeps it open", js(is_open))
        press(4, 4)
        check(f"{name}: one click beside closes it", not js(is_open))
        js(shut)
    check("no error", not js(ERRORS), js(ERRORS))
print("double_click_paths: all passed")
