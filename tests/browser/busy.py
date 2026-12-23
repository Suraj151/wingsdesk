"""Exercise overlapping, failed and repeated button actions in the live desktop page."""
from live_harness import LiveRoom
from panel_tools import Desk, check

with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    room.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])
    room.js("""(() => {
        const d = document.createElement('dialog');
        document.body.append(d);
        d.innerHTML = '<button aria-busy="false"><strong>Suggest</strong></button><button>Decline</button>';
        d.showModal();
        window.controls = [...d.children];
        window.pendingNotices = () => [...document.querySelectorAll('.toast[role=status] .loading-spinner')];
        window.finish = [];
        window.attempts = 0;
        controls.forEach((b,i) => b.onclick = () => Busy.run(b, ['Sending…','Declining…'][i], () => {
            attempts++;
            return new Promise((resolve,reject) => finish[i] = i ? reject : resolve);
        }).catch(e => window.failure = e.message));
        controls[0].click(); controls[0].click(); controls[0].onclick();
        controls[1].click();
    })()""")
    check("immediate lock and no flash", room.js("attempts===2 && controls.every(b=>Busy.is(b)&&b.disabled&&b.ariaBusy==='true') && !pendingNotices().length"))
    room.wait("pendingNotices().length === 2", "both slow actions")
    check("readable in dialog with reduced motion", room.js("""pendingNotices().every(e=>e.checkVisibility({visibilityProperty: true}) &&
        getComputedStyle(e).animationName==='none' && [...document.querySelectorAll('dialog:modal [role=status]')].some(s=>s.textContent===e.parentElement.textContent))"""))
    room.js("finish[1](Error('offline'))")
    room.wait("window.failure==='offline' && pendingNotices().length===1 && !controls[1].disabled && !controls[1].hasAttribute('aria-busy')", "error releases only its button")
    room.js("controls[0].remove(); finish[0]()")
    room.wait("!pendingNotices().length && !document.querySelector('dialog:modal [role=status]') && controls[0].ariaBusy==='false' && !!controls[0].querySelector('strong')", "detached cleanup")
    room.js("controls[1].closest('dialog').close()")
    check("throw, retry, fast actions and disabled guard", room.js("""(async () => {
        const b = controls[1]; b.disabled=true;
        await Busy.run(b,'Skip',()=>attempts++);
        if (!b.disabled || attempts!==2) return false;
        b.disabled=false;
        try { await Busy.run(b,'Fail',()=>{throw Error('sync')}); } catch(e) { if(e.message!=='sync') return false; }
        for(let i=0;i<1000;i++) if(await Busy.run(b,'Fast',()=>i)!==i) return false;
        await new Promise(r=>setTimeout(r,300));
        return !b.disabled && !Busy.is(b) && !pendingNotices().length && !__errors.length;
    })()"""))
