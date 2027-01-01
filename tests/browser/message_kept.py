"""A message the app has not confirmed is not lost and not doubled: the app hangs for a while, or the window ends right after Send.
Run: ../../.tools/desktop-qt/bin/python message_kept.py"""
import signal

from live_harness import LiveRoom

STATUS = "document.querySelector('#attachment-status').textContent"
BOX = "document.querySelector('#input').value"
STORED = "sessionStorage.getItem('wingsdesk-unseen')"
ROWS = "[...document.querySelectorAll('#messages .message')].filter(m => m.innerText.includes(%r)).length"


def main():
    with LiveRoom() as room:
        room.call("Page.addScriptToEvaluateOnNewDocument", source="localStorage.setItem('help_seen', '1')")
        room.open_page()
        ready = "ws?.readyState === 1 && !historyLoading"
        room.wait(ready, "connected")

        def send(text):
            room.js(f"(i => {{ i.value = {text!r}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})(document.querySelector('#input'))")
            return room.js("(sendMessage(), sessionStorage.getItem('wingsdesk-unseen'))")

        send("an ordinary message")
        room.wait(ROWS % "an ordinary message" + " === 1", "it is in the chat")
        assert not room.js(STORED), "nothing waits for an answer"

        room.server.send_signal(signal.SIGSTOP)
        try:
            send("while the app hangs")
            room.wait(STATUS + ".includes('has not confirmed')", "the page says that it is not confirmed", 240)
            assert "while the app hangs" in room.js(STORED)
        finally:
            room.server.send_signal(signal.SIGCONT)
        room.wait(ROWS % "while the app hangs" + " === 1", "it arrives when the app goes on")
        room.wait(f"!{STATUS}.includes('confirmed') && !{STORED}", "the words go by themselves")
        assert room.js(BOX) == ""

        room.js("ws.send = () => {}; 1")  # what was sent gets lost on its way, and then the window ends
        send("lost on its way")
        assert "lost on its way" in room.js(STORED)
        room.open_page()
        room.wait(ready, "connected")
        room.wait(BOX + " === 'lost on its way'", "it is back in the box")
        assert room.js(ROWS % "lost on its way") == 0
        room.js("sendMessage(); 1")
        room.wait(ROWS % "lost on its way" + " === 1", "it can be sent")
        assert not room.js(STORED)

        kept = send("sent, and the window ends before the answer")  # it is in the chat, so it does not come back
        room.wait(ROWS % "before the answer" + " === 1", "it is in the chat")
        room.js(f"sessionStorage.setItem('wingsdesk-unseen', {kept!r}); 1")
        room.open_page()
        room.wait(ready + " && " + ROWS % "before the answer" + " === 1", "once")
        assert room.js(BOX) == "", room.js(BOX)
    print("message_kept: all passed")


if __name__ == "__main__":
    main()
