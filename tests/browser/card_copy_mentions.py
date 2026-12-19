from live_harness import LiveRoom
from panel_tools import Desk
with LiveRoom() as room:
    desk=Desk(room)
    desk.open()
    desk.fill('#input','Draft here')
    desk.js("CardSend.open('Session result','Ask @codex','Check @claude')")
    desk.click('#card-send button[data-channel="general"]')
    desk.wait("document.querySelector('#input').value.includes('Check')", "staged")
    text=desk.js("document.querySelector('#input').value")
    print(repr(text))
    assert text.startswith('Draft here') and '@codex' not in text and '@claude' not in text
