"""The server stops for good just after Send, or while something is being written elsewhere on the page, and is started again.
Run: ../../.tools/desktop-qt/bin/python restart_keeps_text.py"""
import signal
import time

import live_harness
from live_harness import LiveRoom


def again(room):
    """Like the app's own window: the same address, the same page still open."""
    port = int(room.base.rsplit(":", 1)[1])
    ports, usual = iter([port]), live_harness.free_port
    live_harness.free_port = lambda: next(ports, None) or usual()
    try:
        key = room._start_server()
    finally:
        live_harness.free_port = usual
    room.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": key})


def kill(room):
    room.server.send_signal(signal.SIGKILL)
    room.server.wait()


def ready(room):
    for _ in range(200):  # the page may be loading again
        try:
            if room.js("typeof ws !== 'undefined' && ws?.readyState === 1 && !historyLoading"):
                return
        except (AssertionError, RuntimeError):
            pass
        time.sleep(.1)
    raise AssertionError("the page did not come back")


def send(room, text):
    room.js(f"(i => {{ i.value = {text!r}; i.dispatchEvent(new Event('input', {{bubbles: true}})); sendMessage(); }})(document.querySelector('#input')); 1")


def main():
    with LiveRoom() as room:
        room.open_page()
        room.js("localStorage.setItem('help_seen','1'); window.closeHelp?.(); 1")
        ready(room)

        send(room, "this one arrived")
        room.wait("document.querySelector('#messages').innerText.includes('this one arrived')", "shown")
        room.server.send_signal(signal.SIGSTOP)  # busy, and then it dies: the message never reached it
        send(room, "the long answer I typed")
        assert room.js("document.querySelector('#input').value") == ""
        kill(room)
        again(room)
        time.sleep(1)
        ready(room)
        room.wait("document.querySelector('#input').value.includes('the long answer I typed')", "the text is back in the box", 100)
        assert "arrived" not in room.js("document.querySelector('#input').value"), "only what is missing comes back"
        said = room.js("document.querySelector('#attachment-status').textContent")
        assert "not sent" in said, said
        room.js("sendMessage(); 1")
        room.wait("document.querySelector('#messages').innerText.includes('the long answer I typed')", "sent now")

        # Two in a row, and somebody else says the same words: each is known by its own number, and the order stays.
        send(room, "same words")
        room.wait("[...document.querySelectorAll('#messages .message')].some(e => e.dataset.rawText?.endsWith('same words'))", "the first is there")
        room.server.send_signal(signal.SIGSTOP)
        send(room, "same words"), send(room, "and the second")
        room.js("document.querySelector('#input').value = 'new text'; handleServerEvent({type: 'message', data: {id: 9999, uid: 'x', sender: 'somebody', text: 'same words', channel: 'general', timestamp: Date.now() / 1000, time: '12:00:00', type: 'chat', attachments: []}}); 1")
        kill(room)
        again(room)
        time.sleep(1)
        ready(room)
        room.wait("document.querySelector('#input').value.includes('and the second')", "both are back", 100)
        box = room.js("document.querySelector('#input').value")
        order = [box.find(t) for t in ("same words", "and the second")]
        assert order[0] >= 0 and order == sorted(order) and box.count("same words") == 1, box
        room.js("document.querySelector('#input').value = ''; document.querySelector('#input').dispatchEvent(new Event('input')); 1")
        # Refused one after the other: the same order.
        box = room.js("""(() => { for (const [uid, text] of [['a', 'one'], ['b', 'two'], ['c', 'three']]) expectBack({uid, text, channel: activeChannel, attachments: []});
            for (const uid of ['a', 'b', 'c']) handleServerEvent({type: 'error', text: 'no', unsent: uid}); return document.querySelector('#input').value; })()""")
        assert box == "one\n\ntwo\n\nthree", box
        room.js("document.querySelector('#input').value = ''; document.querySelector('#input').dispatchEvent(new Event('input')); 1")

        room.js("localStorage.setItem('help_seen','1'); JobsPanel?.toggle?.(); 1") if room.js("!!window.JobsPanel?.toggle") else room.js("document.querySelector('#jobs-toggle').click(); 1")
        room.wait("!!document.querySelector('#jobs-panel:not(.hidden)')", "Jobs is open")
        room.js("showCreateJob(); 1")
        room.js("document.querySelector('.job-create-body').value = 'half an hour of words'; 1")
        kill(room)
        room.wait("document.querySelector('#connection-notice').checkVisibility({visibilityProperty: true}) && document.querySelector('#connection-notice').innerText.includes('Connection lost')", "the page in front does not hide that the connection is lost", 100)
        again(room)
        time.sleep(8)
        assert room.js("document.querySelector('.job-create-body')?.value") == "half an hour of words", "what is being written is still there"
        said = room.js("document.querySelector('#connection-notice').innerText")
        assert "Copy" in said and room.js("!!document.querySelector('#connection-notice button')"), said
        room.js("document.querySelector('#connection-notice button').click(); 1")
        time.sleep(1)
        ready(room)
        assert room.js("document.querySelector('#connection-notice').hidden")

        # A rule being written is not saved over a reload: even with the keyboard elsewhere, the page must not load again by itself.
        room.js("document.querySelector('#rules-panel').classList.contains('hidden') && toggleRulesPanel(); showCreateRule(); document.querySelector('.rule-create-text').value = 'always run the tests'; document.activeElement.blur(); 1")
        kill(room)
        room.wait("document.querySelector('#connection-notice').innerText.includes('Connection lost')", "lost again", 100)
        again(room)
        time.sleep(8)
        assert room.js("document.querySelector('.rule-create-text')?.value") == "always run the tests", "the rule being written is still there"
    print("restart_keeps_text: all passed")


if __name__ == "__main__":
    main()
