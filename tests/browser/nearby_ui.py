"""Network invitation screens with deterministic peers. No network advertisements."""
import base64
import os
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Desk

FIXTURE = """
const realNearbyFetch = fetch;
window.people = [{id:'a',name:'asha',device:'office',known:true,unsure:null},
                 {id:'b',name:'asha',device:'laptop',changed:true,unsure:'changed'},
                 {id:'c',name:'ravi',device:'desk',unsure:'similar'},
                 {id:'d',name:'Ravi',device:'lab',unsure:'similar'},
                 {id:'e',name:'nila',device:'tablet',unsure:null}];
window.near = {name:'user',visible:true,device:'',known:[],blocked:[],incoming:[],outgoing:[]};
window.posts = [];
window.fetch = async (url, opts) => {
    if (!String(url).startsWith('/api/nearby')) return realNearbyFetch(url, opts);
    const path = url.slice('/api/nearby'.length), body = JSON.parse(opts.body || '{}');
    if (opts.method === 'POST') posts.push([path,body]);
    near.name = username;
    near.problem = username === 'user' && near.visible ? 'Choose your username first. Then teammates can find you.' : '';
    if (path === '/settings' && body.visible && username === 'user')
        return Response.json({reason:'name',error:'Set your name first.'},{status:409});
    if (path === '/settings') Object.assign(near,body);
    if (path === '/invite' && body.person === 'd') await new Promise(resolve => window.finishInvite = resolve);
    if (path === '/invite') near.outgoing = [{id:'t',channel:body.channel,person:people.find(p=>p.id===body.person),state:'sent'}];
    if (path === '/outgoing/t/cancel') near.outgoing = [];
    if (path === '/incoming/x/block') { near.incoming = []; near.blocked = [people[1]]; }
    if (path === '/unblock') near.blocked = [];
    if (path === '/incoming/slow/name' && body.name === 'maya') {
        await new Promise(resolve => window.finishName = resolve);
    }
    if (path.endsWith('/name')) return Response.json({available: body.name !== 'maya', suggestion:'maya2'});
    if (path.endsWith('/join')) return Response.json({error:'Invite expired.'},{status:409});
    return Response.json(path.startsWith('/people?channel=launch') ? {people} : near);
};
"""

with LiveRoom() as room:
    desk = Desk(room)
    room.call("Page.addScriptToEvaluateOnNewDocument", source=FIXTURE)
    desk.open()
    js, wait = desk.js, desk.wait
    wait('Shared.canJoin()', 'join menu')
    desk.click('#channel-sidebar-add')
    desk.click('#channel-add-menu button:nth-child(2)')
    wait("document.querySelector('#join-visible')?.checked", 'on by default')
    assert 'Choose your username first' in desk.text('#join-dialog')
    desk.click('#join-visible')
    wait("!near.visible && !document.querySelector('#join-visible').disabled", 'off before choosing name')
    desk.click('#join-visible')
    desk.fill('#join-dialog .nearby-card input:not([type=checkbox])', 'maya')
    desk.click(('#join-dialog button', 'Save name and turn on'))
    wait("near.visible && username === 'maya'", 'enabled from Join')
    desk.key('Escape')
    desk.click('#settings-toggle')
    wait("!!document.querySelector('#nearby-visible')?.checkVisibility({visibilityProperty: true})", "network setting")
    assert js("document.querySelector('#nearby-visible').checked")
    desk.click('#nearby-visible')
    wait("!near.visible && !document.querySelector('#nearby-visible').disabled", "disabled")
    desk.fill('#nearby-device', 'home')
    desk.click('#nearby-visible')
    wait("near.visible && near.device === 'home'", 'visibility')
    desk.key('Escape')
    wait("Shared.canHost()", "host")
    desk.click('#channel-sidebar-add')
    desk.click('#channel-add-menu button:nth-child(3)')
    desk.fill('#new-shared-dialog input', 'launch')
    desk.click('#new-shared-dialog .primary')
    wait("document.querySelectorAll('.nearby-results .member-row').length === 5", "everybody is listed")
    assert js('username') == 'maya'
    rows = js("[...document.querySelectorAll('.nearby-results .member-row')].map(r=>[r.innerText, !!r.querySelector('button')])")
    assert all(r[1] for r in rows), rows
    assert 'Invited before' in rows[0][0]
    note = desk.text('.nearby-unsure')
    assert 'Similar names: ravi, Ravi.' in note and 'another device than before: asha.' in note.replace('On','on') and 'wrong person' in note, note
    assert 'nila' not in note
    desk.fill('.nearby-search input', 'nila')
    wait("!document.querySelector('.nearby-unsure').checkVisibility({visibilityProperty: true})", 'no note without similar names')
    desk.fill('.nearby-search input', 'lab')
    wait("document.querySelector('.nearby-unsure')?.innerText.includes('Ravi')", 'a search does not hide that there are two')
    desk.click('.nearby-results button')
    wait("!!window.finishInvite && [...document.querySelectorAll('.toast')].some(t=>t.textContent==='Sending invitation…' && t.querySelector('.loading-spinner'))", 'slow invitation')
    js("finishInvite()")
    wait("!document.querySelector('.toast .loading-spinner')", 'invitation answered')
    wait("document.querySelector('.nearby-card')?.innerText.includes('Waiting')", 'who is sure can still invite')
    assert js("posts.filter(p=>p[0]==='/invite').map(p=>p[1].person).join()") == 'd'
    desk.click(('.nearby-card button', 'Cancel'))
    desk.fill('.nearby-search input', '')
    wait("document.querySelectorAll('.nearby-results .member-row').length === 5", 'everybody again')
    assert desk.sees('#invite-dialog .primary'), 'the code is offered right there'
    for size in ((1280, 800), (375, 720)):
        room.resize(*size)
        js("document.querySelector('.nearby-unsure').scrollIntoView({block:'center'})")
        assert desk.sees('.nearby-unsure'), 'the note is in sight, also below a long list'
        assert js("(d => d.scrollWidth <= d.clientWidth)(document.querySelector('#invite-dialog'))"), size
        if os.environ.get('NEAR_SHOTS'): Path(os.environ['NEAR_SHOTS'], f'near-{size[0]}.png').write_bytes(base64.b64decode(room.call('Page.captureScreenshot')['data']))
        assert js("[...document.querySelectorAll('.nearby-results .member-row *')].every(e => e.scrollWidth <= e.clientWidth + 1 || getComputedStyle(e).display === 'inline')"), size
    room.resize(1280, 800)
    # The second ravi goes offline while the list is open: now it is clear who is meant.
    js("people.splice(3,1); people[2].unsure=null")
    js("people[1].unsure=null")
    wait("!document.querySelector('.nearby-unsure').checkVisibility({visibilityProperty: true})", 'clear again')
    desk.fill('.nearby-search input', 'tab')
    wait("document.querySelectorAll('.nearby-results .member-row').length === 1", 'search')
    desk.click('.nearby-results button')
    wait("document.querySelector('.nearby-card')?.innerText.includes('Waiting')", 'sent with one click')
    assert js("posts.filter(p=>p[0]==='/invite').map(p=>p[1].person).join()") == 'd,e'
    assert not js("/number/i.test(document.querySelector('#invite-dialog').innerText)")
    desk.click(('.nearby-card button', 'Cancel'))
    wait("!document.querySelector('.nearby-card')", 'cancelled')
    desk.fill('.nearby-search input', '')
    # An old invitation that ended, and a newer one that was accepted: one line, and nothing to invite.
    js("near.outgoing=['expired','joined'].map((state,i)=>({id:'o'+i,channel:'launch',person:people.at(-1),state})); people.at(-1).standing='member'; Hub.emit('nearby')")
    row = "[...document.querySelectorAll('.nearby-results .member-row')].find(r=>r.innerText.includes('nila'))"
    wait(f"{row}?.innerText.includes('In this channel')", 'a member is said to be in')
    assert not js(f"!!{row}.querySelector('button')") and not desk.sees('.nearby-card')
    if os.environ.get('NEAR_SHOTS'): Path(os.environ['NEAR_SHOTS'], 'near-member.png').write_bytes(base64.b64decode(room.call('Page.captureScreenshot')['data']))
    js("people.at(-1).standing='name'; near.outgoing=[near.outgoing[0]]; Hub.emit('nearby')")
    wait(f"{row}?.innerText.includes('A member has this name') && !!{row}.querySelector('button')", 'somebody else with the name of a member')
    assert js("document.querySelectorAll('.nearby-card').length") == 1
    js("people.at(-1).standing=null; near.outgoing=[]; Hub.emit('nearby')")
    wait(f"!!{row}?.querySelector('button') && !document.querySelector('.nearby-card')", 'removed: can be invited again')
    desk.key('Escape')
    js("near.incoming=[{...people[1],id:'x',state:'ready',channel:'test'}]; Hub.emit('nearby')")
    wait("document.querySelector('#nearby-inbox').innerText.includes('invited you to #test')", 'the invitation is shown')
    desk.click('#nearby-inbox button')
    wait("document.querySelector('#nearby-dialog')?.innerText.includes('another device than before')", 'the note for the invited person')
    wait("document.querySelector('#nearby-dialog input')?.value === 'maya2'", 'automatic suggestion')
    assert 'unavailable' in desk.text('#nearby-dialog')
    desk.fill('#nearby-dialog input', 'maya')
    wait("document.querySelector('#nearby-dialog').innerText.includes('Use maya2')", 'manual name preserved')
    assert js("document.querySelector('#nearby-dialog input').value") == 'maya'
    desk.click(('#nearby-dialog button', 'Use maya2'))
    room.resize(375, 720)
    desk.click('#nearby-dialog .primary')
    wait("document.querySelector('#nearby-dialog').innerText.includes('expired')", 'join error')
    assert js("posts.find(p=>p[0].endsWith('/join'))[1].name === 'maya2' && username === 'maya'")
    assert js("(d => d.scrollWidth <= d.clientWidth)(document.querySelector('#nearby-dialog'))")
    desk.click(('#nearby-dialog button', 'Block device'))
    wait("document.querySelector('#nearby-inbox').hidden", 'blocked')
    room.resize(1280, 800)
    desk.click('#settings-toggle')
    desk.click(('.nearby-settings button', 'Unblock'))
    wait("!near.blocked.length", 'unblocked')
    desk.key('Escape')
    js("near.incoming=[{...people[0],id:'slow',state:'ready',channel:'second'}]; Hub.emit('nearby')")
    desk.click('#nearby-inbox button')
    wait("!!window.finishName", "initial name check in flight")
    desk.fill('#nearby-dialog input', 'myalias')
    js("finishName()")
    wait("posts.some(p => p[0].endsWith('/name') && p[1].name === 'myalias')", 'edited name checked')
    assert js("document.querySelector('#nearby-dialog input').value === 'myalias' && username === 'maya'")
    assert not js('__errors'), js('__errors')
    print('Nearby UI passed')
