"""Run with the desktop Python and Chrome. Only synthetic messages are used.

Older history stays plain data (undrawnMessages) until it is needed, and drawn rows that are out of reach wait
in a box outside the page (parkedMessages), so only recent rows are rendered. Checks: scrolling up brings older rows back without moving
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
        window.deliver = e => { for (const m of e.type === 'history' ? e.messages : e.type === 'message' ? [e.data] : []) saved.set(m.id, m);
            testWS.onmessage({data:JSON.stringify(e)}); };
        // The server's answer for a page of messages the chat had let go (GET /api/messages/window).
        window.saved = new Map(); window.asked = [];
        const real = window.fetch;
        window.fetch = (url, init) => {
            if (url === '/api/messages/pinned') return Promise.resolve(new Response(JSON.stringify({messages: Object.keys(todos).map(id => saved.get(+id)).filter(Boolean)})));
            if (!String(url).startsWith('/api/messages/window')) return real(url, init);
            const q = new URL(url, location.href).searchParams, all = [...saved.values()].filter(m => (m.channel || 'general') === q.get('channel')).sort((a, b) => a.id - b.id);
            asked.push(url);
            const from = q.has('after') ? all.findIndex(m => m.id > +q.get('after')) : q.has('around') ? Math.max(0, all.findIndex(m => m.id === +q.get('around')) - 50) : Math.max(0, all.length - 100);
            const messages = from < 0 ? [] : all.slice(from, from + 100);
            return Promise.resolve(new Response(JSON.stringify({messages, more: from >= 0 && from + 100 < all.length, cursor: from > 0 && !q.has('after') ? [messages[0].id, null] : null, quotes: []})));
        };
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
    wait("!historyLoading && undrawnMessages.size > 0")
    time.sleep(.3)
    assert not js("window.testErrors.length"), js("window.testErrors")
    waiting = "[...undrawnMessages.values()].flat().length"
    parked = js(waiting)
    shown = js("[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='general').length")
    assert parked > 700 and 70 <= shown <= 90, (parked, shown)
    # No message is missing, and none is drawn before it is needed. Looking one up for reading draws nothing else.
    total = "everywhere('.message[data-id]').length + " + waiting
    assert js(total) == 1000 and js("hasMessage(3) && !drawnRow(3) && !hasMessage(5000)")
    assert js("peekRow(52).querySelector('.reply-quote')") is None and js("peekRow(52).dataset.rawText").startswith("row 52 ")
    assert js(waiting) == parked and js("!drawnRow(52)")
    # A reply quotes its parent, also one that is not drawn: the first row on the page.
    first = js("+[...document.querySelectorAll('#messages > .message')].find(e => e.dataset.channel === 'general').dataset.id")
    assert js(f"!drawnRow({first - 1}) && messageRow({first}).querySelector('.reply-quote')?.textContent.includes('row {first - 1}')"), first
    assert js("document.querySelector('#message-1000 .reply-quote')?.textContent.includes('row 999')")
    assert js("(()=>{const t=document.querySelector('#timeline'); return t.scrollHeight - t.clientHeight - t.scrollTop})()") <= 2
    print('PASS parked older rows, visible tail and reply quotes', flush=True)

    # Scroll to the top: older rows come back and the row in view does not move.
    # A busy headless Chrome sometimes puts a scripted jump back by itself a moment later: then jump again.
    for _ in range(10):
        js("""{ window.firstShown = document.querySelector('#messages').firstElementChild;
              while (!firstShown.classList.contains('message')) firstShown = firstShown.nextElementSibling;
              const t = document.querySelector('#timeline');
              t.dispatchEvent(new WheelEvent('wheel', {deltaY: -100}));
              t.scrollTo({top: 0, behavior: 'instant'});
              window.before = firstShown.getBoundingClientRect().top - t.getBoundingClientRect().top; }""")
        time.sleep(.2)
        if js("document.querySelector('#timeline').scrollTop < document.querySelector('#timeline').scrollHeight / 2 || " + waiting + " < %d" % parked):
            break
    wait(waiting + " < %d" % parked)
    time.sleep(.2)
    top = js("firstShown.getBoundingClientRect().top - document.querySelector('#timeline').getBoundingClientRect().top - before")
    assert abs(top) < 4, top
    assert js("[...document.querySelectorAll('#messages > *')].map(e=>+e.dataset.id).filter(Boolean).every((v,i,a)=>!i||a[i-1]<v)"), 'rows out of order'
    print('PASS scrolling up reveals older rows in order, view kept', flush=True)

    # Jump to a parked message (reply quote click).
    assert js("hasMessage(151) && !drawnRow(151)")
    js("todos[151] = 'todo'; updateTodoState(151, 'todo'); scrollToMessage(151)")
    time.sleep(.6)
    assert js("!parkedMessages.querySelector('#message-151') && document.querySelector('#message-151').offsetHeight > 0")
    assert js("(()=>{const r=document.querySelector('#message-151').getBoundingClientRect(), t=document.querySelector('#timeline').getBoundingClientRect(); return r.bottom > t.top && r.top < t.bottom})()")
    assert js("[...document.querySelectorAll('#messages > *')].map(e=>+e.dataset.id).filter(Boolean).every((v,i,a)=>!i||a[i-1]<v)"), 'rows out of order'
    assert js("messageRow(151).querySelector('.todo-hint').title") == "Mark done"
    assert js("['.bubble-copy', '.convert-job-pill', '.reply-btn', '.delete-btn'].every(s=>messageRow(151).querySelectorAll(s).length===1)")
    assert js("messageRow(152).querySelector('.reply-quote').textContent.includes('row 151')")
    # What is far below the message is let go; what stays is in one piece.
    wait("newerPages.has('general')")
    kept = js("everywhere('.message[data-channel=general]').map(e => +e.dataset.id)")
    general = [i for i in range(1, 1001) if not (i <= 300 and i % 10 == 0)]
    assert kept == general[general.index(kept[0]):general.index(kept[-1]) + 1] and kept[-1] < 500, (kept[0], kept[-1], len(kept))
    # An edit of a message that was let go draws nothing, and the message shows it when it comes back.
    js("window.count0 = messageRows().length; saved.set(990, {...saved.get(990), text: 'changed while away'}); testWS.onmessage({data: JSON.stringify({type:'edit', message: saved.get(990)})})")
    assert js("!hasMessage(990) && messageRows().length === count0")
    # The arrow brings the newest page at once, and what is above it comes back on scrolling (asked for over the connection).
    js("document.getElementById('scroll-anchor').click()")
    wait("!newerPages.has('general') && autoScroll && !!document.querySelector('#messages > #message-1000')")
    assert js("asked.length") == 1 and js("olderPages.get('general')[0]") == 901, js("[asked, olderPages.get('general')]")
    assert js("messageRow(990).dataset.rawText") == 'changed while away'
    print('PASS jump to a message that was not drawn, and back to the newest', flush=True)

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
    wait("!historyLoading && undrawnMessages.size > 0")
    assert js("undrawnMessages.get('side').length") == 30
    js("switchChannel('side')")
    time.sleep(.3)
    assert js("[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='side' && e.offsetHeight>0).length") == 30
    assert js("[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='general' && e.offsetHeight>0).length") == 0
    js("switchChannel('general')")
    time.sleep(.3)
    assert js("[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='side' && e.offsetHeight>0).length") == 0
    # Back on general, older rows are parked again: only the newest are rendered.
    assert 70 <= js("[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='general').length") <= 90
    assert js(total) == 1000
    print('PASS channel switch fills from parked rows', flush=True)

    # A jump from the pin list goes to its message. The list closes.
    for target, channel in [(151, "general"), (10, "side"), (811, "general")]:
        js(f"todos = {{{target}: 'todo'}}; " + "togglePinsPanel()")
        if target == 151:
            time.sleep(.45)
        wait("!!document.querySelector('#pins-list .todo-item .msg-text')")  # 811 was let go by the jump to 151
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
    wait("!historyLoading && undrawnMessages.size > 0")
    # What happens to a message that is not drawn shows when it is drawn.
    js("""deliver({type:'edit', message:{...undrawnMessages.get('general').find(m => m.id === 101), text:'changed later'}});
        deliver({type:'delete', ids:[102]});
        deliver({type:'agent_renamed', old_name:'test', new_name:'tester'});
        deliver({type:'message', data:undrawnMessages.get('general').find(m => m.id === 103)});""")
    assert js("!drawnRow(101) && !hasMessage(102)")
    assert js("[...document.querySelectorAll('#messages > .message')].filter(e => e.dataset.id === '103').length") == 0
    js("enterDeleteMode(); messageRow(101)")
    assert js("[messageRow(101).dataset.rawText, messageRow(101).querySelector('.msg-sender').textContent, messageRow(101).querySelectorAll('.delete-radio').length]") == ["changed later", "tester", 1]
    js("exitDeleteMode()")
    # The picture viewer knows the pictures of messages that are not drawn, and nothing else.
    js("""const at = (id, attachments) => { undrawnMessages.get('general').find(m => m.id === id).attachments = attachments; };
        at(51, [{url:'/uploads/old.png', name:'old.png'}]);
        at(52, [{url:'/uploads/paper.pdf', name:'paper.pdf'}, {url:'http://[broken', name:'x.png'}, {url:'https://example.com/far.png', name:'far.png'}, {name:'none.png'}]);
        at(53, [{url:'/api/shared/shared-0123456789abcdef/files/abc', kind:'image', name:'shared.png'}]);
        deliver({type:'message', data:{id:1000.5, channel:'general', type:'chat', sender:'test', timestamp:1700600300, time:'12:00', text:'new', attachments:[{url:'/uploads/new.png', name:'new.png'}]}});""")
    assert js("getAllChatImages().map(u => new URL(u).pathname).join()") == "/uploads/old.png,/uploads/new.png", js("getAllChatImages()")
    js("deliver({type:'delete', ids:[1000.5]})")
    js("deliver({type:'channel_renamed', old_name:'side', new_name:'side2'})")
    assert js("undrawnMessages.has('side') || everywhere('.message[data-channel=side]').length") in (False, 0)
    assert js("undrawnMessages.get('side2').length") == 30
    js("deliver({type:'clear', channel:'side2'})")
    assert js("!undrawnMessages.has('side2') && everywhere('.message[data-channel=side2]').length") == 0
    assert js(total) == 969
    assert not js("window.testErrors.length"), js("window.testErrors")
    print('PASS edit, delete, renames and clear reach messages that are not drawn', flush=True)

    # A long day in one channel: live messages park older rows, and the view keeps following the newest.
    shown = "[...document.querySelectorAll('#messages > .message')].filter(e=>e.dataset.channel==='general').length"
    gap = "(()=>{const t=document.querySelector('#timeline'); return t.scrollHeight - t.clientHeight - t.scrollTop})()"
    js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
    live = "for (let i = %d; i < %d; i++) deliver({type:'message', data:{id:i, channel:'general', type:'chat', sender:'test', timestamp:1700600000 + i * 600, time:'12:00', text:'live ' + i + ' word'.repeat(i %% 90)}})"
    for n in range(1001, 1401, 20):
        js(live % (n, n + 20))
        time.sleep(.03)
    time.sleep(.3)
    assert 80 <= js(shown) <= 130, (js(shown), js("[autoScroll, liveRows, historyLoading, deleteMode, document.activeElement.outerHTML.slice(0,80), getSelection().isCollapsed]"))
    # At most 600 parked rows per channel stay in memory; older ones come back from the server page by page.
    kept = js("everywhere('.message[data-id]').length + [...undrawnMessages.values()].flat().length")
    parked_rows = js("parkedMessages.querySelectorAll(':scope > .message[data-channel=general]').length")
    assert kept == 1369 or (kept < 1369 and parked_rows == 600), (kept, parked_rows)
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
        assert js(shown) <= 130 and js("parkedMessages.contains(held)")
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

    # The parts of a message keep their order however its row came to be: drawn new, parked and shown again, edited or
    # reacted to while parked. A fresh row: its text, the reaction counts, its tools, then the lines added under it.
    parts = "(id => [...messageRow(id).querySelector('.chat-bubble').children].map(c => c.classList[0]).filter(c => c !== 'reaction-people').join(' '))"
    js("""window.mine = (id, text, reactions) => ({id, channel:'general', type:'chat', sender:'user', timestamp:1900000000 + id, time:'12:00',
            text, metadata:{asked:[]}, reactions});
        scrollToBottom(true); autoScroll = true;
        deliver({type:'message', data: mine(95000, 'first')}); deliver({type:'reaction', id: 95000, reactions: {test: '👍'}});
        deliver({type:'message', data: mine(95001, 'second')}); deliver({type:'reaction', id: 95001, reactions: {test: '👍'}});""")
    fresh = js(f"{parts}(95000)")
    assert fresh.endswith("msg-text reaction-counts convert-job-pill bubble-copy ask-line"), fresh
    assert js(f"{parts}(95001)") == fresh, js(f"{parts}(95001)")
    js(live.replace("1700600000", "1900100000") % (95010, 95210))
    time.sleep(.2)
    assert js("parkedMessages.contains(messageRow(95000)) && parkedMessages.contains(messageRow(95001))")
    js("""deliver({type:'reaction', id: 95000, reactions: {test: '😂', claude: '👍'}});
        deliver({type:'edit', message: mine(95001, 'second, changed', {test: '👍'})});""")
    for row in (95000, 95001):
        js(f"scrollToMessage({row})")
        wait(f"!parkedMessages.contains(messageRow({row}))")
        assert js(f"{parts}({row})") == fresh, (row, js(f"{parts}({row})"), fresh)
    js("deliver({type:'message', data: mine(95300, 'third', {test: '👍'})})")
    assert js(f"{parts}(95300)") == fresh, js(f"{parts}(95300)")
    assert not js("window.testErrors.length"), js("window.testErrors")
    print('PASS a parked, edited or reacted-to row shows its parts in the same order as a fresh one', flush=True)


if __name__ == '__main__':
    overview.exercise = exercise
    overview.main()
