"""Run the Changes panel on a disposable half-million-file team project."""
import json
import time
from large_project import MODULE, populate
from large_team import TeamRoom
from wingsdesk.server import workspaces


def exercise(room, root):
    room.call('Page.addScriptToEvaluateOnNewDocument', source="localStorage.setItem('help_seen','1')")
    room.open_page()
    room.wait("typeof historyLoading !== 'undefined' && !historyLoading", "history loaded", 600)
    made = room.js("""fetch('/api/workspaces?channel=general', {method:'POST',
        headers:{'X-Session-Token':SESSION_TOKEN,'Content-Type':'application/json'},
        body:JSON.stringify({name:'Firmware'})}).then(r=>r.json())""")
    workspaces.link(room.tmp / 'data', made['link_id'], root)
    space = json.dumps(dict(id=made['id'], channel='general', name='Firmware'))
    key = json.dumps(made['id'])
    (root / 'README.md').write_text('Edited from outside\n')
    (root / MODULE / 'src/main.c').write_text('int answer = 43;\n')
    start = time.monotonic()
    room.js(f"Changes.toggle(true); Changes.workspace({space})")
    module = f"""document.querySelector('.changes-file[data-path="{MODULE}"]')"""
    room.wait(f"!!{module}", "parent shows changed submodule", 400)
    print('Parent ready', round(time.monotonic()-start, 3))
    room.js(f"{module}.click()")
    room.wait(f"Changes._state.list?.repo_path === '{MODULE}'", 'submodule')
    room.js("document.querySelector('.changes-file').click()")
    room.wait("document.querySelector('.changes-diffbox').innerText.includes('43')", 'external edit')
    room.js("document.querySelectorAll('.changes-git summary')[1].click()")
    room.wait("document.querySelector('.changes-listbox').innerText.includes('temporary module')", 'module commits')
    room.js("document.querySelector('.changes-head button').click()")
    room.wait(f"!!{module}", 'back to main')
    room.js("document.querySelectorAll('.changes-git summary')[1].click()")
    room.wait("document.querySelector('.changes-listbox').innerText.includes('temporary project')", 'main commits')
    room.js("[...document.querySelectorAll('.changes-more')].find(b=>b.textContent==='Next files').click()")
    room.wait("Changes._state.list?.offset===1000", "second page")
    times = []
    for n in range(12):
        selected = MODULE + '/src/main.c' if n % 2 == 0 else 'README.md'
        expected = MODULE if n % 2 == 0 else ''
        start = time.monotonic()
        room.js(f"Changes.scope({key}, '{selected}')")
        room.wait(f"Changes._state.list?.repo_path === '{expected}'", 'selected repository')
        times.append(round(time.monotonic()-start, 3))
    print('Switches in seconds', times)
    room.js(f"Changes.scope({key}, '{MODULE}'); Changes.scope({key}, 'README.md')")
    room.wait("Changes._state.list?.repo_path === ''", 'rapid selection ends in main')
    assert room.js("document.querySelectorAll('.changes-file').length <= 200")


if __name__ == '__main__':
    with TeamRoom() as room:
        root = room.tmp / 'project'
        populate(root)
        exercise(room, root)
