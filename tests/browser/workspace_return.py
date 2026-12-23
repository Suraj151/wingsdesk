"""Leave the workspace window for another channel and come back, then reload: the open files and the search are as they were.

As in VS Code: the search words, Aa ab .*, and whether search was open come back; a closed search stays closed.
Run: ../../.tools/desktop-qt/bin/python workspace_return.py
"""
import json
import sys
import time
from live_harness import LiveRoom, WINDOW, ROOT, files_ready, open_file
from panel_tools import check
sys.path.insert(0, str(ROOT)); from wingsdesk.server import workspaces
def state(room):
    return room.js(f"""(() => {{ const w = {WINDOW}; if (!w) return null;
      return {{tabs: [...w.querySelectorAll('.workspace-tab-name')].map(b => b.textContent), search: w.querySelector('.workspace-find')?.value, searchOpen: !!w.querySelector('.workspace-find')?.checkVisibility({{visibilityProperty: true}}),
              filter: w.querySelector('.wt-find')?.value, expanded: [...w.querySelectorAll('[role=treeitem][aria-expanded=true]')].map(e => e.dataset.path)}}; }})()""")
def main():
  with LiveRoom(1400, 860) as room:
      room.open_page()
      room.wait("typeof SESSION_TOKEN !== 'undefined' && typeof Workspaces !== 'undefined'", "page")
      room.js("ws.send(JSON.stringify({type:'channel_create', name:'other'}))")
      made = room.js("""fetch('/api/workspaces?channel=general', {method:'POST', headers:{'Content-Type':'application/json','X-Session-Token':SESSION_TOKEN}, body: JSON.stringify({name:'shop'})}).then(r => r.json())""")
      shop = room.tmp / "shop"; (shop / "src").mkdir(parents=True); (shop / "README.md").write_text("Shop\n"); (shop / "src/a.py").write_text("x = 1\n"); (shop / "notes.txt").write_text("n\n")
      workspaces.link(room.tmp / "data", made["link_id"], shop)
      room.js("WorkspaceUse.load()")
      def enter():
          room.js(f"Workspaces.open({json.dumps(made['id'])})")
          room.wait("[...document.querySelectorAll('#workspace-list button')].some(b => b.textContent === 'Open files' && b.checkVisibility({visibilityProperty: true}))", "open files", 400)
          room.js("[...document.querySelectorAll('#workspace-list button')].find(b => b.textContent === 'Open files' && b.checkVisibility({visibilityProperty: true})).click()")
          files_ready(room, 2)
      enter()
      open_file(room, "README.md"); open_file(room, "notes.txt")
      room.js(f"(() => {{ const t = {WINDOW}.querySelector('.workspace-search-toggle'); t.click(); const i = {WINDOW}.querySelector('.workspace-find'); i.value = 'Shop'; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")
      time.sleep(.8)
      before = state(room); print("before", json.dumps(before))
      check("set up: two files and an open search", before["tabs"] == ["README.md", "notes.txt"] and before["search"] == "Shop" and before["searchOpen"])
      room.js("document.querySelector('#channel-sidebar-list [data-channel=\"other\"] .channel-sidebar-row')?.click() || switchChannel('other')")
      time.sleep(1)
      check("another channel closes the window", not room.js(f"!!{WINDOW}?.open"))
      room.js("switchChannel('general')"); time.sleep(1)
      enter(); time.sleep(1)
      got = state(room)
      check("back again: the same files and the same open search", got == before, got)
      # closed search stays closed; a reload keeps it too
      room.js(f"{WINDOW}.querySelector('.workspace-search-toggle').click()"); time.sleep(.3)
      room.js("switchChannel('other')"); time.sleep(1); room.js("switchChannel('general')"); time.sleep(.5); enter(); time.sleep(1)
      got = state(room)
      check("a closed search stays closed, its words kept", not got["searchOpen"] and got["search"] == "Shop" and got["tabs"] == before["tabs"], got)
      room.js(f"(() => {{ const t = {WINDOW}.querySelector('.workspace-search-toggle'); t.click(); const i = {WINDOW}.querySelector('.workspace-find'); i.value = 'x = 1'; i.dispatchEvent(new Event('input', {{bubbles: true}})); {WINDOW}.querySelector('.fb-switch.fb-case').click(); }})()"); time.sleep(.6)
      room.js("location.reload()"); time.sleep(3)
      room.wait("typeof SESSION_TOKEN !== 'undefined' && typeof Workspaces !== 'undefined'", "page again")
      room.js("WorkspaceUse.load()"); time.sleep(1); enter(); time.sleep(1.5)
      got, extra = state(room), room.js(f"[{WINDOW}.querySelector('.fb-switch.fb-case').getAttribute('aria-pressed'), {WINDOW}.querySelector('.workspace-hits').innerText, document.activeElement?.classList.contains('workspace-find')]")
      check("after a reload: words, Aa and the results are back, the keyboard in the search", got["searchOpen"] and got["search"] == "x = 1" and extra[0] == "true" and "src/a.py" in extra[1] and extra[2], (got, extra))
      print("workspace return: all passed")


if __name__ == "__main__":
    main()
