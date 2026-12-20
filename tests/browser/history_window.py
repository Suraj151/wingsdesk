"""Run with the desktop Python and Chrome. Only synthetic messages are used.

Older history waits in a box outside the page (parkedMessages) so only recent rows are rendered.
Checks: rows stay in the document, scrolling up brings older rows back without moving
the view, jumping to a parked message works, replies quote parents from the same batch,
channel switch, rename and per-channel clear reach parked rows."""
import json
import time
import overview


def exercise(ws, url):
    seq = 0
    def call(method, **params):
        nonlocal seq
        seq += 1
        ws.send(json.dumps(dict(id=seq, method=method, params=params)))
        while True:
            r = json.loads(ws.recv(timeout=15))
            if r.get('id') == seq:
                return r['result']

    def js(expr):
        r = call('Runtime.evaluate', expression=expr, returnByValue=True)
        assert 'exceptionDetails' not in r, r
        return r['result'].get('value')

    def wait(expr):
        for _ in range(200):
            if js(expr):
                return
            time.sleep(.05)
        raise AssertionError((expr, js("window.testErrors")))

    call("Page.enable")
    call('Page.addScriptToEvaluateOnNewDocument', source="""
        window.testErrors = []; window.addEventListener("error",e=>testErrors.push(e.message));
        window.WebSocket = class {
            static OPEN = 1;
            constructor() { window.testWS = this; }
            send() {}
        };
        window.deliver = e => testWS.onmessage({data:JSON.stringify(e)});
    """)
    call('Page.navigate', url=url + '/?desktop=1')
    wait("!!window.testWS?.onmessage")
    js("""
        deliver({type:'settings',data:{channels:['general','side'],username:'user',title:'t'}});
        // 1000 general rows; 'side' only has rows among the oldest; every row after
        // the first replies to the one before it (same history batch, mostly).
        window.message = (id, channel='general') => ({id, channel, type:'chat', sender:'test',
            timestamp:1700000000 + id * 600, time:'12:00', text:'row ' + id + ' ' + 'word '.repeat(10 + id % 40),
            reply_to: id > 1 ? id - 1 : null});
        const rows = [];
        for (let i = 1; i <= 1000; i++) rows.push(message(i, i <= 300 && i % 10 === 0 ? 'side' : 'general'));
        deliver({type:'history', messages: rows});
        deliver({type:'history_complete'});
    """)
    wait("!historyLoading && parkedMessages.childElementCount > 0")
    time.sleep(.3)
    assert not js("window.testErrors.length"), js("window.testErrors")
    parked = js("parkedMessages.querySelectorAll('.message').length")
    shown = js("[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='general').length")
    assert parked > 700 and 140 <= shown <= 160, (parked, shown)
    # Every row is still in the document; lookups by id work for parked rows.
    assert js("!!messageRow(3) && everywhere('.message[data-id]').length") == 1000
    # Replies in history quote their parent, including parents built in the same batch.
    assert js("messageRow(52)?.querySelector('.reply-quote')?.textContent.includes('row 51')"), js("messageRow(52)?.innerHTML.slice(0,300)")
    assert js("document.querySelector('#message-1000 .reply-quote')?.textContent.includes('row 999')")
    assert js("(()=>{const t=document.querySelector('#timeline'); return t.scrollHeight - t.clientHeight - t.scrollTop})()") <= 2
    print('PASS parked older rows, visible tail and reply quotes', flush=True)

    # Scroll to the top: older rows come back and the row in view does not move.
    js("""window.firstShown = document.querySelector('#messages').firstElementChild;
          while (!firstShown.classList.contains('message')) firstShown = firstShown.nextElementSibling;
          const t = document.querySelector('#timeline');
          t.dispatchEvent(new WheelEvent('wheel', {deltaY: -100}));
          t.scrollTo({top: 0, behavior: 'instant'});
          window.before = firstShown.getBoundingClientRect().top - t.getBoundingClientRect().top;""")
    time.sleep(.2)
    wait("parkedMessages.querySelectorAll('.message').length < %d" % parked)
    time.sleep(.2)
    top = js("firstShown.getBoundingClientRect().top - document.querySelector('#timeline').getBoundingClientRect().top - before")
    assert abs(top) < 4, top
    assert js("[...document.querySelectorAll('#messages > *')].map(e=>+e.dataset.id).filter(Boolean).every((v,i,a)=>!i||a[i-1]<v)"), 'rows out of order'
    print('PASS scrolling up reveals older rows in order, view kept', flush=True)

    # Jump to a parked message (reply quote click).
    assert js("!!parkedMessages.querySelector('#message-151')")
    assert js("!messageRow(151).querySelector('.msg-actions, .bubble-copy, .convert-job-pill')")
    js("todos[151] = 'todo'; updateTodoState(151, 'todo'); scrollToMessage(151)")
    time.sleep(.6)
    assert js("!parkedMessages.querySelector('#message-151') && document.querySelector('#message-151').offsetHeight > 0")
    assert js("(()=>{const r=document.querySelector('#message-151').getBoundingClientRect(), t=document.querySelector('#timeline').getBoundingClientRect(); return r.bottom > t.top && r.top < t.bottom})()")
    assert js("[...document.querySelectorAll('#messages > *')].map(e=>+e.dataset.id).filter(Boolean).every((v,i,a)=>!i||a[i-1]<v)"), 'rows out of order'
    assert js("messageRow(151).querySelector('.todo-hint').title") == "Mark done"
    assert js("['.bubble-copy', '.convert-job-pill', '.reply-btn', '.delete-btn'].every(s=>messageRow(151).querySelectorAll(s).length===1)")
    print('PASS jump to parked message', flush=True)

    # Fresh page: channel switch to a channel whose rows are all parked.
    call('Page.reload', ignoreCache=True)
    wait("!!window.testWS?.onmessage && typeof deliver === 'function'")
    js("""
        deliver({type:'settings',data:{channels:['general','side'],username:'user',title:'t'}});
        window.message = (id, channel='general') => ({id, channel, type:'chat', sender:'test',
            timestamp:1700000000 + id * 600, time:'12:00', text:'row ' + id});
        const rows = [];
        for (let i = 1; i <= 1000; i++) rows.push(message(i, i <= 300 && i % 10 === 0 ? 'side' : 'general'));
        deliver({type:'history', messages: rows});
        deliver({type:'history_complete'});
    """)
    wait("!historyLoading && parkedMessages.childElementCount > 0")
    assert js("parkedMessages.querySelectorAll('.message[data-channel=side]').length") == 30
    js("switchChannel('side')")
    time.sleep(.3)
    assert js("[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='side' && e.offsetHeight>0).length") == 30
    assert js("[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='general' && e.offsetHeight>0).length") == 0
    js("switchChannel('general')")
    time.sleep(.3)
    assert js("[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='side' && e.offsetHeight>0).length") == 0
    # Back on general, older rows are parked again: only the newest are rendered.
    assert 140 <= js("[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='general').length") <= 160
    assert js("everywhere('.message[data-id]').length") == 1000
    print('PASS channel switch fills from parked rows', flush=True)

    # A jump from the pin list goes to its message. The list closes.
    for target, channel in [(151, "general"), (10, "side"), (811, "general")]:
        js(f"todos = {{{target}: 'todo'}}; " + "togglePinsPanel()")
        if target == 151:
            time.sleep(.45)
        js("document.querySelector('#pins-list .todo-item .msg-text').click()")
        time.sleep(.8)
        seen = js(f"""(() => {{
            const r=document.getElementById('message-{target}').getBoundingClientRect(),
                  t=document.getElementById('timeline').getBoundingClientRect();
            return [activeChannel, r.bottom > t.top && r.top < t.bottom, autoScroll,
                    document.getElementById('pins-panel').classList.contains('hidden')];
        }})()""")
        assert seen == [channel, True, False, True], (target, seen)
    print('PASS distant and cross-channel Pins jumps stay on target', flush=True)

    # Re-park state for rename and clear: reload once more.
    call('Page.reload', ignoreCache=True)
    wait("!!window.testWS?.onmessage && typeof deliver === 'function'")
    js("""
        deliver({type:'settings',data:{channels:['general','side'],username:'user',title:'t'}});
        const rows = [];
        for (let i = 1; i <= 1000; i++) rows.push({id:i, channel: i <= 300 && i % 10 === 0 ? 'side' : 'general',
            type:'chat', sender:'test', timestamp:1700000000 + i * 600, time:'12:00', text:'row ' + i});
        deliver({type:'history', messages: rows});
        deliver({type:'history_complete'});
    """)
    wait("!historyLoading && parkedMessages.childElementCount > 0")
    js("deliver({type:'channel_renamed', old_name:'side', new_name:'side2'})")
    assert js("everywhere('.message[data-channel=side]').length") == 0
    assert js("parkedMessages.querySelectorAll('.message[data-channel=side2]').length") == 30
    js("deliver({type:'clear', channel:'side2'})")
    assert js("everywhere('.message[data-channel=side2]').length") == 0
    assert js("everywhere('.message[data-id]').length") == 970
    assert not js("window.testErrors.length"), js("window.testErrors")
    print('PASS rename and per-channel clear reach parked rows', flush=True)

    # A long day in one channel: live messages park older rows, and the view keeps following the newest.
    shown = "[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='general').length"
    gap = "(()=>{const t=document.querySelector('#timeline'); return t.scrollHeight - t.clientHeight - t.scrollTop})()"
    js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    live = "for (let i = %d; i < %d; i++) deliver({type:'message', data:{id:i, channel:'general', type:'chat', sender:'test', timestamp:1700600000 + i * 600, time:'12:00', text:'live ' + i + ' word'.repeat(i %% 90)}})"
    for n in range(1001, 1401, 20):
        js(live % (n, n + 20))
        time.sleep(.03)
    time.sleep(.3)
    assert 150 <= js(shown) <= 200, (js(shown), js("[autoScroll, liveRows, historyLoading, deleteMode, document.activeElement.outerHTML.slice(0,80), getSelection().isCollapsed]"))
    assert js("everywhere('.message[data-id]').length") == 1370
    assert js("parkedMessages.contains(messageRow(1001)) && !messageRow(1001).querySelector('.msg-actions, .bubble-copy, .convert-job-pill')")
    assert js(gap) <= 2 and js("autoScroll"), js(gap)
    # Not while older messages are being read, and not rows with selected text or keyboard focus.
    js("{ const t = document.querySelector('#timeline'); t.dispatchEvent(new WheelEvent('wheel', {deltaY: -100})); t.scrollBy({top: -3000, behavior: 'instant'}); }")
    time.sleep(.2)
    js("window.top1 = [...document.querySelectorAll('#messages > .message')].find(e => e.getBoundingClientRect().bottom > 200); window.was = top1.getBoundingClientRect().top")
    before = js(shown)
    js(live % (1401, 1501))
    time.sleep(.2)
    assert js(shown) == before + 100 and abs(js("top1.getBoundingClientRect().top - was")) < 2
    for hold, drop in (("getSelection().selectAllChildren(held.querySelector('.msg-text'))", "getSelection().removeAllRanges()"),
                       ("held.querySelector('.bubble-copy').focus({preventScroll: true})", "document.activeElement.blur()")):
        js("scrollToBottom(true); autoScroll = true; window.held = document.querySelector('#messages > .message[data-channel=general]'); " + hold)
        first = js("held.id")
        assert js("!getSelection().isCollapsed || held.contains(document.activeElement)"), hold
        n = js("Math.max(...everywhere('.message[data-id]').map(e => +e.dataset.id)) + 1")
        js(live % (n, n + 60))
        assert js("document.querySelector('#messages > .message[data-channel=general]').id") == first, hold
        js(drop)
        js(live % (n + 60, n + 120))
        time.sleep(.2)
        assert js(shown) <= 200 and js("parkedMessages.contains(held)")
    assert not js("window.testErrors.length"), js("window.testErrors")
    print('PASS live messages park older rows; reading, selection and focus are left alone', flush=True)

    # Agents joining, being renamed or recoloured draw only some rows again: the result must equal drawing all of them.
    js("""window.agents = data => deliver({type:'agents', data});
        ['claude','codex','claude-1','someone'].forEach((sender, i) => deliver({type:'message', data:{id:90000 + i, channel:'general', type:'chat',
            sender, timestamp:1800000000, time:'12:00', text:'hello @claude @codex @claude-1 @someone `code`'}}));
        window.look = () => [0,1,2,3].map(i => messageRow(90000 + i).outerHTML).join();""")
    for step in ("agents({claude:{color:'#da7756',label:'C'}})",
                 "deliver({type:'agent_renamed', old_name:'claude', new_name:'claude-1'}); agents({'claude-1':{color:'#da7756'},'claude-2':{color:'#aa0000'}})",
                 "deliver({type:'agent_renamed', old_name:'codex', new_name:'helper'}); agents({helper:{color:'#00aa00'},'claude-1':{color:'#da7756'}})",
                 "deliver({type:'agent_renamed', old_name:'claude-1', new_name:'claude'}); agents({claude:{color:'#da7756'}})",
                 "colorOverrides.claude = '#123456'; recolorMessages()", "delete colorOverrides.claude; agents({})"):
        js(step)
        assert js("(() => { const some = look(); everywhere('.message').forEach(e => { e._drawnWith = ''; }); recolorMessages(); return some === look(); })()"), step
    assert not js("window.testErrors.length"), js("window.testErrors")
    print('PASS redrawing only the recoloured rows looks the same as redrawing all', flush=True)


if __name__ == '__main__':
    overview.exercise = exercise
    overview.main()
