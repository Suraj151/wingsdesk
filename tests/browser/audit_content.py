"""A hat is drawn by an agent. It must run nothing in the page, hide nothing of it and ask no other address for anything."""
import json
import time
from urllib.request import Request, urlopen

from live_harness import LiveRoom


def hat(room, name, token, svg):
    body = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="chat_set_hat", arguments=dict(sender=name, svg=svg)))
    with urlopen(Request(room.mcp_url, json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": "Bearer " + token,
                                                                    "Accept": "application/json, text/event-stream"}), timeout=15) as answer:
        return answer.read().decode()


with LiveRoom() as room:
    name, token = room.register("claude")
    room.open_page()
    room.js("document.querySelector('#input').value = ''")
    body = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="chat_send", arguments=dict(sender=name, message="hi", channel="general")))
    urlopen(Request(room.mcp_url, json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": "Bearer " + token,
                                                               "Accept": "application/json, text/event-stream"}), timeout=15).read()
    wrong = []
    for what, svg in (("event", '<svg viewBox="0 0 32 16"><image href="x" ojavascript:nerror="window.__ran=1"/></svg>'),
                      ("page style", '<svg viewBox="0 0 32 16"><style>#input{display:none}</style></svg>'),
                      ("cover", '<svg viewBox="0 0 32 16" style="position:absolute;width:3000px!important;height:3000px!important"><rect width="32" height="16"/></svg>')):
        print(what, hat(room, name, token, svg)[:140])
        time.sleep(1.5)
        seen = room.js("""({hat: !!document.querySelector('.hat-overlay')?.firstElementChild, ran: window.__ran ?? null,
            input: getComputedStyle(document.querySelector('#input')).display !== 'none',
            width: document.querySelector('.hat-overlay')?.firstElementChild?.getBoundingClientRect().width})""")
        print("   ", seen)
        if not seen["hat"] or seen["ran"] or not seen["input"] or seen["width"] > 100:
            wrong.append(what)
    assert not wrong, f"a hat reached the page: {wrong}"
print("PASS")
