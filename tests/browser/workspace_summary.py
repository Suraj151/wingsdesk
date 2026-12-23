"""Simulate background access notifications and a slow summary transport."""
from live_harness import LiveRoom
from panel_tools import Desk, check

with LiveRoom(1280, 800) as room:
    d = Desk(room)
    d.open()
    d.js("""(() => {
        const fetchReal = window.fetch, host = Shared.host;
        Shared.host = name => name?.startsWith('room') || host(name);
        window.calls = [];
        window.sendBatch = (n=2000) => {
            const channels = Array.from({length:n}, (_,i) => 'room'+i);
            Hub.emit('workspace_access', {channel:channels[0],channels});
        };
        window.fetch = async (url, opts) => {
            if (url !== '/api/workspace-use/summary') return fetchReal(url, opts);
            const body = JSON.parse(opts.body);
            calls.push(body);
            if (window.pauseSummary) await new Promise(resolve => window.resumeSummary=resolve);
            const channels = Object.fromEntries(body.channels.map(c => [c,
                body.known[c] ? {same:true,etag:'v1'} : {etag:'v1',workspaces:c==='room0' ?
                [{name:'shop',id:1,asks:[{member:'ben',name:'Ben',at:1}],requests:[]}] : []}]));
            return Response.json({v:1,channels,missing:window.missingSummary ? ['room0'] : []});
        };
        sendBatch(); sendBatch(); sendBatch();
    })()""")
    d.wait("WorkspaceUse.waits('room0').length===1", "pending request arrived")
    check('one fetch for 6000 notifications',d.js("calls.length===1 && calls[0].channels.length===2000"))
    d.js("window.pauseSummary=true; sendBatch()")
    d.wait("typeof window.resumeSummary==='function'",'slow response')
    check('version sent',d.js("calls[1].known.room0==='v1'"))
    d.js("Hub.emit('workspace_access',{channel:'room0',removed:true})")
    check('removed immediately',d.js("WorkspaceUse.waits('room0').length===0"))
    d.js("window.missingSummary=true; window.pauseSummary=false; resumeSummary()")
    d.wait("calls.length===3", "one follow up")
    check('no stale grant state',d.js("!calls[2].known.room0 && !WorkspaceUse.waits('room0').length"))
    d.js("sendBatch(4100)")
    d.wait("calls.length===5", "oversize account split")
    check('bounded batches',d.js("calls[3].channels.length===4096 && calls[4].channels.length===4"))
    d.js("""window.foreground = 0;
        const load = Tags.load;
        Tags.load = c => {if (c===activeChannel) foreground++; return load(c)};
        const changed = Array.from({length:120}, (_,i) => 'room'+i);
        Hub.emit('workspaces',{channel:changed[0], channels:[...changed, activeChannel]})""")
    d.wait("calls.length===6 && foreground>0", "foreground last, one background summary")
    check("all 120 background channels", d.js("calls[5].channels.length===120 && !calls[5].channels.includes(activeChannel)"))
    check('no errors',not d.js('__errors'),d.js('__errors'))
