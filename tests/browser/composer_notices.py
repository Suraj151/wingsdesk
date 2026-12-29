"""Check the actual notice handlers above short and scrolling chats."""
from live_harness import LiveRoom


def main():
    with LiveRoom() as room:
        room.open_page()
        room.wait("ws?.readyState === 1 && !historyLoading", "room ready")
        room.js("""Hub.emit('jobs', {task_warning: true, data: []});""")
        for width, height in [(1280, 800), (375, 500)]:
            room.resize(width, height)
            for long in (False, True):
                room.js("document.getElementById('messages').style.minHeight = '%dpx'" % (4000 if long else 0))
                if long:
                    room.wait("""(() => {const t = document.getElementById('timeline');
                        return t.scrollTop > 1000 && t.scrollHeight - t.clientHeight - t.scrollTop < 2})()""",
                              "chat follows new messages")
                before, positions = room.js("""(async () => {
                    const chat = document.getElementById('timeline');
                    const notices = document.getElementById('composer-notices');
                    const input = document.getElementById('input');
                    const seen = [];
                    // Let the startup scroll and the resize observer finish before scrolling back.
                    await new Promise(resolve => setTimeout(resolve, 1100));
                    // Supply fresh status after the room's periodic update clears synthetic agents.
                    const before = [...notices.children].map(e => e.offsetHeight);
                    document.dispatchEvent(new CustomEvent('agents-overview',
                        {detail: [{name: 'helper', state: 'question'}]}));
                    updateUnreadNotice({reader: {unread: {[activeChannel]: {seconds: 20, id: 2}}}});
                    await new Promise(requestAnimationFrame);
                    for (const top of [0, 1000, 4000]) {
                        chat.scrollTo({top, behavior: 'instant'});
                        await new Promise(requestAnimationFrame);
                        const b = notices.getBoundingClientRect(), i = input.getBoundingClientRect();
                        seen.push([chat.scrollTop, b.top, b.bottom <= i.top && i.bottom <= innerHeight,
                            [...notices.children].every(e => e.offsetHeight > 0), b.height <= innerHeight/4]);
                    }
                    notices.scrollTop = notices.scrollHeight;
                    const last = notices.lastElementChild.getBoundingClientRect();
                    const frame = notices.getBoundingClientRect();
                    if (last.bottom > frame.bottom + 1 || last.bottom > input.getBoundingClientRect().top)
                        throw new Error("Last notice is unreachable");
                    if (innerWidth === 375 && notices.scrollTop === 0) throw new Error("Expected notice scrolling");
                    notices.scrollTop = 0;
                    return [before, seen];
                })()""")
                assert all(all(row[2:]) for row in positions), positions
                assert len({row[1] for row in positions}) == 1, positions
                if long:
                    assert positions[-1][0] > positions[0][0], positions
                print(width, long, before, positions)
        room.js("document.querySelector('#task-record-warning button').click()")
        room.wait("document.getElementById('task-record-warning').hidden", "warning dismissed")


if __name__ == "__main__":
    main()
