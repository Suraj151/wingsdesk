"""Real CodeMirror clients against a deterministic ordered stream with lost and delayed answers."""
import json
import time
from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    js, wait = desk.js, desk.wait
    js(r"""(async () => {
        await import('/static/live-people.js');
        await import('/static/file-feedback.js');
        const link = document.createElement('link');
        link.rel = 'stylesheet'; link.href = '/static/live.css'; document.head.append(link);
        window.mod = await import('/static/code-editor.js?v=6');
        window.cm = await import('/static/vendor/codemirror.js?v=3');
        const surface = document.createElement('div');
        surface.style.cssText='position:fixed;inset:0;z-index:99999;background:var(--bg);padding:10px;overflow:auto';
        document.body.append(surface);
        window.box = () => {
            const b = document.createElement('div');
            b.className = 'workspace-text code'; b.style.height = '150px';
            surface.append(b); return b;
        };
        window.initial = '🎲\nlet n = 1;\n';
        window.all = []; window.log = []; window.sent = []; window.cursors = [];
        window.doc = cm.EditorState.create({doc:initial}).doc;
        window.client = (id, opts={}, readOnly=false) => {
            const b = box();
            const e = mod.mount(b,{path:'demo.js', text:initial, readOnly, live:{
                client:id, version:0,
                cursor:(anchor,head,v)=>cursors.push([id,anchor,head,v,performance.now()]),
                pull:async since=>({updates:log.slice(since), version:log.length}),
                push:async (updates,version) => {
                    sent.push([id,updates,version]);
                    if (version !== log.length) return {stale:true};
                    for (const u of updates) {
                        doc = cm.ChangeSet.fromJSON(u.changes).apply(doc);
                        log.push({...u,version:log.length+1,client:id});
                    }
                    return {ok:true};
                }, ...opts}});
            e.box=b; all.push(e); return e;
        };
        window.a=client('a'); window.b=client('b'); window.c=client('c',{},true);
        window.typeAt = (e,n) => e.goTo(n);
    })()""")
    js("a.goTo(2)")
    desk.type("A")
    js("b.goTo(2)")
    desk.type("B")
    wait("log.length === 2", "concurrent insert rebased after stale push")
    js("all.forEach(e => e.receive(log))")
    assert js("all.every(e => !e.unsent() && e.version()===2 && e.getText()===doc.toString())")
    assert js("doc.toString().startsWith('🎲AB') || doc.toString().startsWith('🎲BA')")
    assert js("sent[1][1][0].id === sent[2][1][0].id")
    js("c.goTo(2)")
    desk.type("blocked")
    assert js("!c.unsent() && c.getText() === doc.toString()")
    js("a.setPeople([{client:'b',name:'Ben',member:'b',head:2,version:2,writing:true}]);a.setFeedback([{id:1,from:6}])")
    wait("a.box.querySelector('.live-face') && !!a.box.querySelector('.live-thread-dot')", "gutter markers")
    js("a.goTo(0)")
    desk.type("first")
    wait("log.length === 3", "lost echo")
    wait("a.version()===3 && !a.unsent()", "pull confirms lost echo", 100)
    assert js("log.length===3 && !a.receive([{version:5}])")
    js("b.receive(log); c.receive(log)")
    assert js("a.box.querySelector('.live-face').title.includes('Ben')")
    print("PASS concurrent emoji edits, duplicate delivery, stale retry IDs, read-only, lost echo and gutter mapping")
    # The echo comes after the answer: what is typed next goes at once, without asking for what was missed.
    js("""window.asked=0; window.quick=[]; window.g=client('g',{pull:async()=>{asked++;return {updates:[],version:0}},
        push:async(updates,version)=>{quick.push(performance.now());setTimeout(()=>g.receive(updates.map((u,i)=>({...u,client:'g',version:version+i+1}))),40);return {ok:true}}});
        (async()=>{for(let i=0;i<10;i++){g.setText(g.getText()+'x');await new Promise(r=>setTimeout(r,100));}})()""")
    wait("g.version()===10 && !g.unsent()", "all typed letters came back", 100)
    assert js("asked===0 && quick.at(-1)-quick[0] < 2500"), js("[asked, quick.length]")
    js("""window.d=client('d',{push:async()=>{throw Error('offline')}});
        d.setText(initial+'local draft')""")
    time.sleep(.09)
    assert js("d.unsent() && d.kept().text===initial+'local draft'")
    js("window.draft=d.reset('owner text'+initial, 14)")
    assert js("draft.unsent && draft.base===initial && draft.text===initial+'local draft' && !!draft.changes")
    assert js("!d.unsent() && d.version()===14 && d.getText()==='owner text'+initial")
    js("d.putIn(draft)")
    assert js("d.unsent() && d.getText()==='owner text'+initial+'local draft'")
    js("window.gone=0;window.e=client('e',{push:async()=>({gone:true}),onGone:()=>gone++});e.setText('draft')")
    wait("gone===1","owner restarted")
    assert js("e.getText()==='draft' && e.unsent()")
    js("window.f=client('f');f.setText('unsent');f.setReadOnly(true)")
    time.sleep(.2)
    assert js("f.unsent() && !sent.some(s=>s[0]==='f')")
    js("window.people=box();LivePeople.show(people,Array.from({length:9},(_,i)=>({member:String(i), name:'User '+i})))")
    assert js("people.querySelector('.live-extra').textContent==='+4'")
    js("""window.fb=box();window.requests=[];window.item={id:'i',text:'<img src=x>',who:'Alice',from:1,to:2,quote:'example'};
         window.panel=FileFeedback.open(fb,{items:[item],editor:a,send:async payload=>{requests.push(payload);return {ok:true}}})""")
    assert js("!fb.querySelector('img') && fb.innerText.includes('<img src=x>')")
    js("fb.querySelector('.ff-header button').click()")
    desk.type("kept")
    js("panel.update([{...item,answers:[{who:'Ben',text:'new'}]}])")
    assert js("document.activeElement.value==='kept' && fb.innerText.includes('new')")
    js("fb.querySelector('.ff-thread .ff-submit').click();fb.querySelector('.ff-header button:last-child').click()")
    assert js("requests[0].do==='reply' && requests[0].text==='kept' && requests[1].do==='done'")
    js("panel.destroy(); all.forEach(e=>e.destroy());window.count=cursors.length")
    time.sleep(.3)
    assert js("cursors.length === count && !document.querySelector('.cm-editor') && !fb.firstChild")
    assert not js("__errors.length"), js("__errors")
    print("PASS reset, revocation, restart, people, safe feedback, reply drafts and teardown")
