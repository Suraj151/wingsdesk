"""File discussion in Chromium with deterministic incoming snapshots."""
import base64
import os
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Desk

with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    room.resize(850, 470)
    js = desk.js
    js(r"""(async () => {
        await import('/static/live-people.js');
        await import('/static/file-feedback.js');
        const link = document.createElement('link');
        link.rel = 'stylesheet'; link.href = '/static/live.css'; document.head.append(link);
        const mod = await import('/static/code-editor.js?v=8');
        const surface = document.createElement('div');
        surface.style.cssText='position:fixed;inset:0;z-index:99999;background:var(--bg);display:grid;grid-template-columns:1fr 350px';
        document.body.append(surface);
        const code = document.createElement('div');
        code.className = 'workspace-text code';
        window.side = document.createElement('div');
        side.style.cssText='min-height:0;border-left:1px solid var(--border)';
        surface.append(code, side);
        const text = 'def total(items):\n    return sum(i.price for i in items)\n';
        window.ed = mod.mount(code,{path:'cart.py',text,readOnly:false,live:{client:'b',version:3}});
        window.pos = {from:0,to:0,version:3};
        window.sent = [];
        window.item = {id:1,who:'Ben',text:'@Maya Count the pieces too?',at:1700000000,
            from:22,to:40,quote:'return sum(i.price for i in items)',
            answers:[{who:'Maya',text:'Yes, please.',at:1700000060}]};
        window.second = {id:2,who:'Maya',at:1700000100,text:'Could you also check #cart?',
            refs:[{type:'workspace',id:'7',label:'cart',name:'cart'}]};
        ed.setFeedback?.([item]);
        window.home = document.querySelector('#tag-menu').parentNode;
        window.api = FileFeedback.open(side,{path:'shop/cart.py',channel:activeChannel,
            items:[item,second], editor:ed, selection:()=>pos,mentions:()=>[{name:'Maya'},{name:'Max'}],
            send:async p=>{sent.push(p);return {ok:!window.fail}}});
        window.q = s=>side.querySelector(s);
        window.field=q('.file-feedback > form textarea');
        window.press=(key,opts={})=>field.dispatchEvent(new KeyboardEvent('keydown',{key,bubbles:true,cancelable:true,...opts}));
        field.focus();
    })()""")
    desk.wait("!!q('.msg-tag')", "reference rendered")
    js("""q('.ff-message .reaction-options button').click();
        q('.ff-message + .ff-message .reaction-options button').click()""")
    assert js("JSON.stringify(sent)") == '[{"do":"react","id":1,"emoji":"👍"},{"do":"react","id":1,"emoji":"👍","answer":0}]'
    js("sent.length=0;api.update([{...item,reactions:{Ben:'👍',Maya:'👍'}},second])")
    assert js("q('.ff-message .reaction-counts button').textContent") == "👍 2"
    js("q('.ff-message .reaction-counts button').click()")
    assert js("document.querySelectorAll('.reaction-people li').length") == 2
    js("q('.reaction-people button').click()")
    assert js("sent.length") == 0
    js("api.update([item,second]);field.focus()")
    if os.getenv("DISCUSSION_SHOT"):
        Path(os.environ["DISCUSSION_SHOT"]).write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))
    desk.click(".file-feedback > form .emoji-toggle")
    desk.click('.emoji-results button[title="grin"]')
    assert js("field.value==='😀' && !sent.length && document.activeElement===field")
    js("field.select()")
    desk.type("@Ma")
    assert js("q('.file-feedback > form .ff-menu').children.length===2")
    js("press('ArrowDown');press('Enter')")
    assert js("field.value==='@Max ' && !sent.length")
    js("press('Enter',{shiftKey:true});press('Enter',{isComposing:true})")
    assert js("!sent.length")
    js("press('Enter')")
    assert js("sent[0].from===null && sent[0].to===null && field.value===''")
    js("pos={from:22,to:40,version:3};field.blur();field.focus();window.fail=true")
    desk.type("retry")
    js("press('Enter')")
    assert js("field.value==='retry' && sent[1].from===22 && sent[1].to===40")
    js("window.fail=false;q('.ff-chip').click();press('Enter')")
    assert js("sent[2].from===null")
    js("""for(let i=0;i<100;i++){field.focus();field.blur()}
        field.focus();Tags.add(second.refs[0]);field.value='#cart ';field.dispatchEvent(new Event('input'));
        q('.ff-header button').click();q('.ff-thread textarea').focus()""")
    assert js("!Tags.refs('#cart').length")
    js("field.focus();press('Enter')")
    assert js("sent[3].refs[0].id==='7' && sent.length===4")
    js("api.update([{...item,done:true},second]);side.style.width='220px'")
    assert js("q('.ff-content').hidden && side.scrollWidth<=side.clientWidth")
    js("q('.ff-thread > button').click()")
    assert js("!q('.ff-content').hidden")
    js("api.update([{...item,done:true,by:'Maya'},second])")
    assert js("q('.ff-thread > button').textContent") == "Done by Maya · Ben: @Maya Count the pieces too?"
    js("""api.destroy(); window.mine=false; window.api=FileFeedback.open(side,{path:'shop/cart.py',channel:activeChannel,
        items:[item],editor:ed,send:async()=>({ok:true}),mayClose:()=>mine})""")
    shown = "[...side.querySelectorAll('.ff-header button')].filter(b=>b.checkVisibility({visibilityProperty: true})).map(b=>b.textContent).join()"
    assert js(shown) == "Reply to thread"
    js("mine=true;api.update([item])")  # the rights came later than the discussion
    assert js(shown) == "Reply to thread,Mark done"
    js("api.destroy();ed.destroy()")
    assert js("document.querySelector('#tag-menu').parentNode===home && !__errors.length"), js("__errors")
    print("PASS file and line discussion, retries, mentions, tag isolation, keyboard, folding and narrow width")
