"""Isolated workspace sidebar. Run with --shots DIR to save theme samples."""
import base64
from pathlib import Path
import sys
from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    js("""(async () => {
        for (const name of ['workspace-tree','live']) {
            const style=document.createElement('link');
            style.rel='stylesheet'; style.href='/static/'+name+'.css'; document.head.append(style);
        }
        await import('/static/live-people.js');
        await import('/static/workspace-tree.js');
        window.panel=document.createElement('div');
        panel.style.cssText='position:fixed;inset:0 auto auto 0;z-index:99999;width:292px;height:530px';
        document.body.append(panel);
        window.opened=[];window.actions=[];
        window.mountTree=(key='one', rights={read:true,modify:true,delete:true,create:true})=>{
            window.tree=WorkspaceTree.mount(panel,{key,rights,
                onOpen:(...a)=>opened.push(a),onAction:(...a)=>actions.push(a)});
            window.list=panel.querySelector('.wt-scroll');
            window.split=panel.querySelector('.wt-split');
        };
        window.data={
            files:['src/main.cpp','src/sensors.h','src/utils/unit.js','README.md','asha/testfile.cpp','tests/temperature.py'].map(path=>({path,ignored:path==='src/sensors.h'})),
            changed:[{path:'src/main.cpp',status:'modified'},{path:'asha/testfile.cpp',status:'added'},{path:'old.cpp',status:'deleted'}]};
        window.press=(target,key)=>target.dispatchEvent(new KeyboardEvent('keydown',{bubbles:true,key,cancelable:true}));
        mountTree();tree.update(data);
    })()""")
    wait("split.offsetHeight===8","CSS ready")
    desk.click('[data-path="src"]')
    desk.click('.wt-scroll[aria-label="Files"] [data-path="src/main.cpp"]',times=2)
    assert js("opened.at(-1)[1].keep && opened.at(-2)[1].keep===false")
    desk.click('[data-path="old.cpp"]')
    assert js("opened.at(-1)[0]==='old.cpp' && opened.at(-1)[1].changed")
    js("""tree.select('src/main.cpp');tree.setUnsaved(['src/main.cpp']);
        tree.setPeople({'src/main.cpp':[{name:'Asha',member:'aa',writing:true},{name:'Ben',member:'bb'}]})""")
    assert js("panel.querySelectorAll('.wt-dirty').length===2 && panel.querySelectorAll('.live-face').length===4")
    assert js("""panel.querySelectorAll('[data-type="C++"]').length===4""")
    assert js("""panel.querySelectorAll('[data-type="C header"]').length===1""")
    assert js("""panel.querySelectorAll('[data-type="Markdown"]').length===1""")
    for theme in js("WingsDeskAppearance.options.theme.map(a=>a[0])"):
        js(f"document.documentElement.dataset.theme='{theme}'")
        normal, ignored, background = js("""(() => {
            const color = sel => getComputedStyle(panel.querySelector(sel)).color;
            return [color('.wt-scroll[aria-label="Files"] [data-path="README.md"] .wt-name'),
                    color('[data-ignored] .wt-name'), getComputedStyle(panel.querySelector('.wt-pane')).backgroundColor];
        })()""")
        def luminance(rgb):
            values = [float(x) / 255 for x in rgb[4:-1].split(',')]
            return sum(w * (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4)
                       for w, v in zip((.2126, .7152, .0722), values))
        def contrast(rgb):
            a, b = sorted((luminance(rgb), luminance(background)))
            return (b + .05) / (a + .05)
        assert 4.5 <= contrast(ignored) < contrast(normal), (theme, normal, ignored, background)
        print(theme, 'ignored contrast', round(contrast(ignored), 2), 'normal', round(contrast(normal), 2))
        for width in (170,292):
            js(f"panel.style.width='{width}px'")
            assert js("[...panel.querySelectorAll('.wt-section,.wt-scroll,.wt-head')].every(n=>n.scrollWidth<=n.clientWidth+1)"), (theme,width)
        if sys.argv[1:2]==["--shots"]:
            folder=Path(sys.argv[2]);folder.mkdir(parents=True,exist_ok=True)
            snap=room.call("Page.captureScreenshot",format="png",clip=dict(x=0,y=0,width=292,height=530,scale=1))
            (folder/(theme+".png")).write_bytes(base64.b64decode(snap["data"]))
    js("""window.kinds = ['app.PY','board.ino','test.SV','index.html','style.css','app.ts','data.json',
        'setup.sql','Dockerfile','CMakeLists.txt','README','foo.unknown','.gitignore','js','icon.svg'];
        tree.update({files:kinds.map(path=>({path}))})""")
    assert js("""kinds.map(p=>list.querySelector('[data-path="'+p+'"] svg').dataset.type || 'file')""") == [
        'Python','Arduino','SystemVerilog','HTML','CSS','TypeScript','JSON','Database','Docker','CMake',
        'file','file','Git','file','SVG']
    js('tree.update(data)')
    print('PASS preview, keep, deleted file, mirrored state and all themes')
    x,y=desk.spot('.wt-split')
    for kind, dy, buttons in [('mousePressed',0,1),('mouseMoved',65,1),('mouseReleased',65,0)]:
        room.call('Input.dispatchMouseEvent',type=kind,x=x,y=y+dy,button='left',buttons=buttons,clickCount=1)
    assert js("Number(split.ariaValueNow)>55")
    js("press(split,'ArrowDown'); window.saved=split.ariaValueNow; mountTree();tree.update(data)")
    assert js("split.ariaValueNow===saved && !!list.querySelector('[data-path=\"src/main.cpp\"]')")
    js("mountTree('two');tree.update(data)")
    assert js("split.ariaValueNow==='50' && list.querySelectorAll('[aria-expanded=true]').length===0")
    js("list.focus();press(list,'Home');press(list,'ArrowRight');press(list,'ArrowRight');press(list,'Enter')")
    assert js("opened.at(-1)[0]==='asha/testfile.cpp' && opened.at(-1)[1].keep")
    words = "[...panel.querySelectorAll('[role=menuitem]')].map(b=>b.textContent).join()"
    js("press(list,'ContextMenu')")
    assert js(words) == 'New file,Rename,Delete', js(words)
    js("[...panel.querySelectorAll('[role=menuitem]')][1].click()")
    assert js("JSON.stringify(actions.at(-1))===JSON.stringify(['rename','asha/testfile.cpp',false])"), js("JSON.stringify(actions.at(-1))")
    js("press(list,'ArrowLeft');press(list,'ContextMenu')")
    assert js(words) == 'New file', 'a folder offers only what works on a folder: ' + js(words)
    js("panel.querySelector('.wt-command').click()")
    assert js("JSON.stringify(actions.at(-1))===JSON.stringify(['new','asha',true])")
    for mode in ["{read:true}","{read:true,create:true,review:'before'}","{read:false}"]:
        js(f"mountTree('mode',{mode});tree.update(data);press(list,'ContextMenu')")
        if "before" in mode:
            assert js("panel.querySelector('.wt-menu').innerText==='Suggest new file'")
            js("list.focus()")
            assert js("!panel.querySelector('.wt-menu')")
        else:
            assert js("!panel.querySelector('.wt-menu,.wt-head [title=\"New file\"]')")
        if "false" in mode:
            assert js("!panel.querySelector('.wt-row')")
    print("PASS split, keyboard navigation, per-workspace state, read-only, suggest and full menus")
    js("""mountTree('many');window.big={files:Array.from({length:5000},(_,i)=>({path:'file'+i+'.py'}))};
        let start=performance.now();tree.update(big);window.renderMs=performance.now()-start;
        list.focus();press(list,'End');press(list,'Enter')""")
    assert js("opened.at(-1)[0]==='file4999.py' && list.querySelectorAll('.wt-row').length < 40")
    js("window.oldScroll=list.scrollTop; mountTree('many');tree.update(big)")
    assert js("list.scrollTop===oldScroll && oldScroll>100000")
    js("tree.focusFind()")
    desk.type("4999")
    assert js("list.querySelectorAll('.wt-row').length===1")
    desk.key("Enter")
    assert js("opened.at(-1)[0]==='file4999.py'")
    js("tree.update({files:[{path:'<img onerror=alert(1)>'},{path:'__proto__/constructor'}]});press(panel.querySelector('input'),'Escape')")
    assert js("!panel.querySelector('img') && panel.innerText.includes('<img')")
    print('PASS 5000 files, scroll restore, find, safe names. Initial render ms',js("renderMs"))
    js("tree.destroy();tree.destroy()")
    assert js("!panel.firstChild && !__errors.length"),js("__errors")
