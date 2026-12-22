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
        await import('/static/live-people.js?v=3');
        await import('/static/file-feedback.js');
        const link = document.createElement('link');
        link.rel = 'stylesheet'; link.href = '/static/live.css'; document.head.append(link);
        window.mod = await import('/static/code-editor.js?v=10');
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
    # Alone and without comments: no empty columns between the line numbers and the text.
    widths = "[...a.box.querySelectorAll('.cm-gutter.live-lines, .cm-gutter.live-comments')].map(g => g.getBoundingClientRect().width)"
    left = "a.box.querySelector('.cm-line').getBoundingClientRect().left"
    alone = js(left)
    assert js(widths) == [0, 0], js(widths)
    js("a.setFeedback([{id:1,from:6}])")
    assert js(widths) == [0, 15], js(widths)
    js("a.setFeedback([])")   # the last comment is done: its column goes again
    assert js(widths) == [0, 0] and js(left) == alone, js(widths)
    js("a.setPeople([{client:'b',name:'Ben',member:'b',head:2,version:2,writing:true}]);a.setFeedback([{id:1,from:6}])")
    wait("a.box.querySelector('.live-face') && !!a.box.querySelector('.live-thread-dot')", "gutter markers")
    # Repeated presence events, stale cursors and grouping on a shared line must not shift text.
    motion = js("""(() => {
        const position = () => a.box.querySelector('.cm-line').getBoundingClientRect().left;
        const offsets = [position()];
        for (let i = 0; i < 48; i++) {
            a.setPeople(Array.from({length:i % 6}, (_, n) => ({
                client:'peer'+n, member:'peer'+n, name:'Peer'+n, writing:true,
                version:i % 7 ? 2 : 1, head:i % 2 ? 2 : (n % 2 ? 2 : 6)
            })));
            offsets.push(position());
        }
        a.setPeople([{client:'b', name:'Ben', member:'b', head:2, version:2, writing:true}]);
        return [...new Set(offsets)];
    })()""")
    assert len(motion) == 1, motion
    assert js(widths) == [45, 15], js(widths)
    # Markers far below the visible part still keep both columns; nobody here any more keeps the people column.
    js("a.setPeople([{client:'b',name:'Ben',member:'b',head:a.getText().length,version:2,writing:true}])")
    js("a.setPeople([])")
    assert js(widths) == [45, 15], js(widths)
    js("a.setPeople([{client:'b',name:'Ben',member:'b',head:2,version:2,writing:true}])")
    # 12, 100 and 1000 people on one line, with a comment there too: two faces and the count fit, nothing overlaps.
    for count in (12, 100, 1000):
        js(f"a.setPeople(Array.from({{length:{count}}}, (_, n) => ({{client:'m'+n, member:'m'+n, name:'Member '+n, head:2, version:2, writing:true}})));"
           "a.setFeedback([{id:1,from:2}])")
        fit = js("""(() => {
            const r = e => e.getBoundingClientRect();
            const lines = r(a.box.querySelector('.cm-gutter.live-lines')), extra = a.box.querySelector('.cm-gutter.live-lines .live-extra');
            const dot = r(a.box.querySelector('.live-thread-dot')), code = r(a.box.querySelector('.cm-content'));
            const faces = [...a.box.querySelectorAll('.cm-gutter.live-lines .live-face')].map(r);
            const inside = faces.every(f => f.left >= lines.left - .5 && f.right <= lines.right + .5);
            const textFits = extra.scrollWidth <= extra.clientWidth + 1;
            return [extra.textContent, faces.length, inside, textFits, Math.max(...faces.map(f => f.right)) <= dot.left + .5,
                    dot.right <= code.left + .5, extra.title.split(', ').length];
        })()""")
        assert fit == ["99+" if count > 100 else f"+{count - 1}", 2, True, True, True, True, count - 1], (count, fit)
    js("a.setPeople([{client:'b',name:'Ben',member:'b',head:2,version:2,writing:true}]);a.setFeedback([{id:1,from:6}])")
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
    js("""window.reader = client('reader', {}, true);
        reader.reset(Array.from({length:400}, (_,i) => 'row '+i).join('\\n'), 0);
        reader.goTo(reader.getText().indexOf('row 200'))""")
    wait("[...reader.box.querySelectorAll('.cm-line')].some(l=>l.textContent==='row 200')", "reader in the middle")
    positions = js("""(async () => {
        const frame = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        await frame();
        const top = () => [...reader.box.querySelectorAll('.cm-line')].find(l => l.textContent === 'row 200')?.getBoundingClientRect().top;
        const ys = [top()];
        for (let i=1; i<=24; i++) {
            const changes = cm.ChangeSet.of({from:0, to:i<=12 ? 0 : 6, insert:i<=12 ? 'added\\n' : ''}, reader.getText().length);
            reader.receive([{version:i,client:'other',changes:changes.toJSON()}]);
            await frame();
            ys.push(top());
        }
        return ys;
    })()""")
    assert js("reader.version() === 24 && reader.getText().startsWith('row 0')")
    print("Distinct reader positions", set(positions))
    assert None not in positions and max(positions)-min(positions) < 1, positions
    js("panel.destroy(); all.forEach(e=>e.destroy());window.count=cursors.length")
    time.sleep(.3)
    assert js("cursors.length === count && !document.querySelector('.cm-editor') && !fb.firstChild")
    assert not js("__errors.length"), js("__errors")
    print("PASS reset, revocation, restart, people, safe feedback, reply drafts and teardown")
