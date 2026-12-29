"""Check local desktop URLs and the refusal page without leaving loopback."""
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from live_harness import LiveRoom


with LiveRoom() as room:
    base = room.base
    for host in ("127.0.0.1", "localhost"):
        room.base = base.replace("127.0.0.1", host)
        room.open_page()
        room.wait(f"location.hostname === '{host}' && typeof ws !== 'undefined' && ws?.readyState === 1",
                  "connected through " + host)
        print(host, "connected")
    # Test the server with a network Host header while keeping the desktop key on loopback.
    port = base.rsplit(":", 1)[1]
    key = (room.home / ".local/state/wingsdesk" / f"desktop-{port}.key").read_text().strip()
    req = Request(base + "/", headers={"Host": "192.0.2.1:" + port, "x-wingsdesk-desktop": key})
    try:
        urlopen(req, timeout=5).close()
        raise AssertionError("network address admitted")
    except HTTPError as error:
        assert error.code == 403
        html = error.read().decode()
        assert "__SESSION_TOKEN__" not in html and "<script" not in html
    room.call("Page.navigate", url="about:blank")
    room.wait("location.href === 'about:blank'", "blank test document")
    frame = room.call("Page.getFrameTree")["frameTree"]["frame"]["id"]
    room.call("Page.setDocumentContent", frameId=frame, html=html)
    time.sleep(2.5)
    assert room.js("document.body.innerText.includes('Open the WingsDesk desktop app')")
    print("network Host refused, notice visible without scripts")
