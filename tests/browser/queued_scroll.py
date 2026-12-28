"""A pending scroll to the bottom must yield to a newer navigation request."""
import time

from live_harness import LiveRoom
from panel_tools import Desk


with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    js = desk.js
    js("""for (let n = 0; n < 48; n++) ws.send(JSON.stringify({
        type:'message', sender:username, text:'marker' + n + 'end', channel:'general'
    }))""")
    desk.wait("!!document.querySelector('[data-raw-text=\"marker47end\"]')", "history")
    js("""window.dest = Number(document.querySelector('[data-raw-text="marker34end"]').dataset.id);
        ws.send(JSON.stringify({type:'todo_add',id:dest}));
        ws.send(JSON.stringify({type:'message',sender:username,text:'reply',reply_to:dest,channel:'general'}))""")
    desk.wait("todos[dest] && !!document.querySelector('.reply-quote')", "pin and reply")
    # Dispatch both scroll positions before the next frame, then jump in the same turn.
    queue = """const t = document.querySelector('#timeline');
        t.scrollTo({top: 300, behavior: 'instant'});
        t.dispatchEvent(new Event('scroll'));
        handAt = -Infinity;
        autoScroll = false;
        t.scrollTo({top: t.scrollHeight, behavior: 'instant'});
        t.dispatchEvent(new Event('scroll'));
        if (!autoScroll) throw Error('not at the bottom');
    """
    faults = []
    for label, action in [
        ("quote", "document.querySelector('.reply-quote').click()"),
        ("session link", "scrollToSessionOutput(dest)"),
        ("pin", "document.querySelector('.todo-item .msg-text').click()"),
        ("first unread", "unreadTarget = {channel:activeChannel,id:dest}; showFirstUnread(activeChannel)"),
        ("search", "document.querySelector('.fb-row').click()"),
    ]:
        if label == "pin":
            js("document.querySelector('#pins-toggle').click()")
            desk.wait("!!document.querySelector('.todo-item .msg-text')", "pin")
        if label == "search":
            desk.click("#local-search-toggle")
            desk.fill(".fb-text", "marker34end")
            desk.wait("document.querySelector('.fb-row')?.innerText.includes('marker34end')", "search hit")
        js("(() => {" + queue + action + "})()")
        time.sleep(1)
        visible = js("""(() => {
            const box = document.querySelector('#timeline').getBoundingClientRect();
            const row = messageRow(dest).getBoundingClientRect();
            return row.top >= box.top - 1 && row.bottom <= box.bottom + 1;
        })()""")
        print(label, visible)
        if not visible:
            faults.append(label)
        js("closePages(); scrollToBottom(true)")
        time.sleep(.3)
    assert not faults, faults
