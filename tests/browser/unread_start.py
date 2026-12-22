"""Return to the oldest surviving unread reply and stay there on new traffic."""
import base64
import os
import time

from live_harness import LiveRoom
from page_tools import settled

with LiveRoom(1280, 800) as page:
    page.open_page()
    settled(page)
    _, token = page.register()
    page.js("ws.send(JSON.stringify({type:'channel_create', name:'plans'}))")
    page.wait("channelList.includes('plans')", "plans")
    page.js("switchChannel('general')")

    def post(text):
        page.post('/api/send', dict(text=text, channel='plans'), token)

    post("Last week’s agenda")
    page.wait("channelUnread.plans === 1", "prior message")
    page.js("switchChannel('plans');switchChannel('general')")
    post("Old agenda")
    post("Here’s the revised launch plan. Can we confirm the dates before Friday?")
    for topic in ("Design review", "Accessibility", "Translations", "Documentation",
                  "Release notes", "Support", "Browser coverage", "Final review"):
        post(topic + "\n• Check the remaining feedback\n• Assign a reviewer\n• Confirm the schedule")
    page.wait("channelUnread.plans === 10", "ten replies")
    page.js("ws.send(JSON.stringify({type:'delete',ids:[ReadMarks.first('plans')].map(Number)}))")
    page.wait("channelUnread.plans === 9", "deleted first reply")
    page.js("window.expectedStart=ReadMarks.first('plans');switchChannel('plans')")
    offset = "messageRow(expectedStart).getBoundingClientRect().top-document.querySelector('#timeline').getBoundingClientRect().top"

    def check_position():
        time.sleep(.5)
        delta = page.js(offset)
        assert abs(delta) < 45, delta
        assert page.js("!channelUnread.plans")

    check_position()
    if os.getenv("WINGSDESK_SHOTS"):
        with open(os.environ["WINGSDESK_SHOTS"], "wb") as out:
            out.write(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))
    post("Next meeting on Monday")
    page.wait("messageRows().some(r=>r.dataset.rawText==='Next meeting on Monday')", "new reply")
    check_position()
    page.js("switchChannel('general');switchChannel('plans')")
    check_position()
