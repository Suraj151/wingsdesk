"""# tags and the Workspaces panel. /api/workspaces is answered by a fixture; messages go through the real server. tags.py [--shots FOLDER]"""
import base64
from pathlib import Path
import sys
import time

from live_harness import LiveRoom

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
MOCK = """(() => { const real = window.fetch; window.__asked = [];
  window.__spaces = [{id: 'w1', name: 'Simulator', linked: true, git: true, link_id: 'l1'}, {id: 'w2', name: 'general', linked: false, link_id: 'l2'}];
  window.fetch = (url, o) => { const u = new URL(String(url), location.origin), json = b => Promise.resolve(new Response(JSON.stringify(b), {headers: {'Content-Type': 'application/json'}}));
    if (u.pathname === '/api/workspaces/elsewhere') return Response.json({workspaces: []});
    if (u.pathname.startsWith('/api/workspaces')) { window.__asked.push((o?.method || 'GET') + ' ' + u.pathname + u.search);
      if (o?.method === 'POST') window.__spaces.push({id: 'w3', name: JSON.parse(o.body).name, linked: false, link_id: 'l3'});
      if (o?.method === 'PUT') { window.__native = u.pathname; window.__spaces[1].linked = window.__spaces[1].git = JSON.parse(o.body).folder === 'p1'; }
      if (o?.method === 'DELETE') window.__spaces[0].linked = window.__spaces[0].git = false;
      return json({workspaces: window.__spaces}); }
    if (u.pathname === '/api/changes' && u.searchParams.has('workspace')) return json({agent: 'w1', folder: 'ewsim', branch: 'dev', head: 'abc', files: [{path: 'a.py', status: 'modified', additions: 1, deletions: 0, binary: false}]});
    return real(url, o); }; })();"""


def main():
    with LiveRoom() as room:
        room.call("Page.addScriptToEvaluateOnNewDocument", source=MOCK)
        room.open_page()
        room.register("claude")
        js = room.js
        js("localStorage.setItem('help_seen','1'); window.closeHelp?.(); document.querySelectorAll('dialog[open]').forEach(d => d.close())")

        def check(what, ok, seen=""):
            assert ok, (what, seen)
            print("ok:", what, flush=True)

        def shot(name):
            if SHOTS:
                time.sleep(.3)
                (SHOTS / f"tags-{name}.png").write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))

        def write(text):
            js(f"(i => {{ i.focus(); i.value = {text!r}; i.setSelectionRange(i.value.length, i.value.length); i.dispatchEvent(new Event('input', {{bubbles: true}})); }})(document.querySelector('#input'))")

        def key(name, code):
            for kind in ("keyDown", "keyUp"):
                room.call("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode=code)

        shown = "!document.querySelector('#tag-menu').classList.contains('hidden')"
        rows = "[...document.querySelectorAll('#tag-menu .tag-item')].map(r => r.innerText.replace(/\\s+/g, ' ')).join('|')"
        value = "document.querySelector('#input').value"

        check("only the workspaces of the left panel are loaded before a #", js("__asked.length") <= 1, js("__asked.length"))
        write("#")
        room.wait(shown, "a # alone opens the list")
        for text in ("C#simulator", "#12", "# simulator", "a#sim", "#zzzz"):
            write(text)
            time.sleep(.15)
            check(f"no list for {text!r}", not js(shown))
        write("@claude show the changes in #gen")
        room.wait(rows + ".includes('Workspace')", "the list")
        check("the same name shows each kind", js(rows) == "Workspace general|Channel general", js(rows))
        shot("list")
        key("Escape", 27)
        check("Escape closes it", not js(shown))
        write("@claude show the changes in #gene")
        check("and it stays closed for that word", not js(shown))
        write("plain #simul")
        room.wait(shown, "a new list")
        key("Enter", 13)
        room.wait(value + " === ''", "Enter sends")
        room.wait("document.querySelector('#messages').innerText.includes('plain #simul')", "the message")
        check("typed text is no tag", js("!document.querySelector('#messages .msg-tag')"))
        write("@claude look at #sim")
        room.wait(shown, "the list again")
        key("ArrowDown", 40)
        key("Enter", 13)
        check("arrows and Enter pick", js(value) == "@claude look at #Simulator ", js(value))
        js("sendMessage()")
        time.sleep(.5)
        check("a tag the server doesn't know is only text", js("!document.querySelector('#messages .msg-tag')"))
        write("see #gen")
        room.wait(shown, "the channel")
        key("ArrowUp", 38)
        key("Enter", 13)
        js("sendMessage()")
        room.wait("!!document.querySelector('#messages .msg-tag')?.innerText", "a real channel is a tag, and it is drawn")
        check("the tag says its kind", js("document.querySelector('.msg-tag').innerText").replace("\n", " ") in ("Channel general", "Channelgeneral"), js("document.querySelector('.msg-tag').innerText"))
        shot("message")
        room.open_page()
        room.wait("!!document.querySelector('#messages .msg-tag')", "also after a reload")

        js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); window.pywebview = {api: {choose_workspace_folder: () => Promise.resolve({pick: 'p1', name: 'demo'})}}; document.querySelector('#changes-toggle').click()")
        room.wait("document.querySelectorAll('.workspace').length === 2", "the panel")
        js("[...document.querySelectorAll('.workspace button')].find(b => b.textContent === 'Choose folder…').click()")
        room.wait("window.__native === '/api/workspaces/w2/link' && document.querySelector('#workspace-list').textContent.split('View changes').length === 3", "the app's folder dialog, by link id")
        js("[...document.querySelectorAll('.workspace .workspace-row button')].find(b => b.textContent === 'View changes').click()")
        room.wait("document.querySelector('.changes-listbox')?.innerText.includes('a.py')", "its changes")
        js("[...document.querySelectorAll('#workspace-list button')].find(b => b.textContent === 'New workspace…').click()")
        room.wait("!!document.querySelector('#workspace-name')", "the form")
        js("(() => { const i = document.querySelector('#workspace-name'); i.value = 'website'; i.dispatchEvent(new Event('input')); [...i.form.querySelectorAll('button')].find(b => b.textContent === 'Choose folder…').click(); })()")
        room.wait("document.querySelector('.workspace-picked')?.textContent === 'demo'", "the chosen folder")
        js("document.querySelector('#workspace-name').form.requestSubmit()")
        room.wait("document.querySelectorAll('.workspace').length === 3", "a new workspace")
        check("the form is away", js("!document.querySelector('#workspace-name')"))
        shot("panel")
        js("[...document.querySelectorAll('.workspace button')].find(b => b.textContent === 'Unlink').click()")
        room.wait("__asked.some(a => a.startsWith('DELETE /api/workspaces/w1/link'))", "unlink")
        room.call("Emulation.setDeviceMetricsOverride", width=375, height=740, deviceScaleFactor=1, mobile=False)
        time.sleep(.3)
        check("fits a phone", js("document.documentElement.scrollWidth <= 375"))
        shot("phone")
        print("Tags passed", flush=True)


if __name__ == "__main__":
    main()
