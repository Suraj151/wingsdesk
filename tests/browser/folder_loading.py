"""Lazy folder loading, pending clicks, permission loss and rebuild counts."""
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
        window.rows=Array.from({length:20},(_,i)=>({path:'dir'+i,folder:true}));
        window.setup=(key,load)=>{
            window.rights={read:true};
            window.tree=WorkspaceTree.mount(panel,{key,rights,first:{rows},load});
            window.list=panel.querySelector('.wt-scroll');
        };
        window.click=i=>panel.querySelector('[data-path="dir'+i+'"]').click();
        window.press=key=>list.dispatchEvent(new KeyboardEvent('keydown',{bubbles:true,key}));
        window.calls=0;
        window.pending=()=>{calls++;return new Promise(ok=>window.done=ok)};
        setup('rapid',pending);
    })()""")
    wait("!!panel.querySelector('[data-path=dir0]')","first folder")
    js("click(0);click(0)")
    assert js("calls===1 && !list.innerText.includes('Loading')")
    js("click(0)")
    assert js("calls===1 && list.innerText.includes('Loading')")
    js("rights.read=false;done({rows:[{path:'dir0/hidden.txt'}]})")
    wait("!list.innerText.includes('Loading')","settled")
    assert js("!tree.known().some(n=>n.path.includes('hidden'))")
    js("setup('fail',()=>{throw Error('unavailable')});press('Home');press('Enter');press('ArrowDown')")
    wait("list.innerText.includes('unavailable')","sync failure")
    assert not js("list.innerText.includes('Loading')")
    js("setup('rejected',()=>Promise.reject(Error('offline')));click(0)")
    wait("list.innerText.includes('offline')","async failure")
    js("panel.style.height='2000px';setup('many',async()=>({rows:[]}))")
    wait("!!panel.querySelector('[data-path=dir19]')","last folder")
    js("for(let i=0;i<20;i++)click(i)")
    wait("tree.watched().length===21","twenty open")
    room.call('Profiler.enable')
    room.call('Profiler.startPreciseCoverage',callCount=True,detailed=False)
    js("calls=0;setup('many',pending)")
    result=room.call('Profiler.takePreciseCoverage')
    room.call('Profiler.stopPreciseCoverage')
    counts=[f['ranges'][0]['count'] for s in result['result'] if 'workspace-tree.js' in s['url'] for f in s['functions'] if f['functionName']=='rebuild']
    print("20 folders",js("calls"),"rebuilds",counts)
    assert js("calls===20") and counts==[1]
