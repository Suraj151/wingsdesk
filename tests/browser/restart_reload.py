"""A reload that loses some of the page's own files (WingsDesk stopped or started again meanwhile) repairs itself.

Before: the HTML came, chat.js did not, and "Loading messages..." stayed for ever (monkey_pages, seed 73763).
Now the page says "Reconnecting to WingsDesk…", loads itself again once WingsDesk answers, and after five failed tries
offers one Reload button instead of trying for ever. A file that is only slow never counts as lost.
Run: ../../.tools/desktop-qt/bin/python restart_reload.py
"""
import time

from live_harness import LiveRoom
from panel_tools import Desk, check

KEY = "wingsdesk-reload-tries"
SAYS = "document.querySelector('#loading-indicator span')?.textContent"
SHOWN = "(e => !!e && !e.classList.contains('hidden') && e.checkVisibility({visibilityProperty: true}))(document.getElementById('loading-indicator'))"
READY = ("typeof ws !== 'undefined' && ws?.readyState === 1 && typeof historyLoading !== 'undefined' && !historyLoading && !"
         + SHOWN)


def main():
    with LiveRoom() as room:
        d = Desk(room)
        d.open()
        check("a normal load leaves nothing behind", d.js(f"sessionStorage.getItem('{KEY}') === null"))
        mode = {"fail": 0, "seen": 0, "slow": 0, "held": []}

        def pump(seconds, until=None, never=None):
            """Answer the held chat.js requests: fail while `fail` > 0, hold `slow` seconds. True once `until` holds."""
            end = time.time() + seconds
            while time.time() < end:
                try:
                    if never:
                        assert not room.js(never), never
                    if until and room.js(until):
                        return True
                except AssertionError as e:
                    if never and str(e) == never:
                        raise
                    # otherwise the page is between two loads
                events, room.events[:] = list(room.events), []
                for e in events:
                    if e.get("method") == "Fetch.requestPaused":
                        p = e["params"]
                        mode["seen"] += 1
                        if mode["fail"] > 0:
                            mode["fail"] -= 1
                            room.call("Fetch.failRequest", requestId=p["requestId"], errorReason="InternetDisconnected")
                        else:
                            mode["held"].append((time.time() + mode["slow"], p["requestId"]))
                for due, rid in [h for h in mode["held"] if h[0] <= time.time()]:
                    mode["held"].remove((due, rid))
                    room.call("Fetch.continueRequest", requestId=rid)
                time.sleep(.05)
            return False

        room.call("Network.setCacheDisabled", cacheDisabled=True)  # every load asks for the files again
        room.call("Fetch.enable", patterns=[{"urlPattern": "*/static/chat.js*"}])
        # 0. Only slow, not lost: the page waits for it and never says it reconnects.
        mode.update(slow=4, seen=0)
        room.call("Page.reload")
        check("a slow file is waited for, never taken as lost", pump(40, READY, never=f"{SAYS} === 'Reconnecting to WingsDesk…'"))
        check("one load only", mode["seen"] == 1, mode["seen"])
        mode["slow"] = 0
        # 1. One lost file: it says so, then repairs itself, and stops looking once it is up.
        mode.update(fail=1, seen=0)
        room.call("Page.reload")
        check("it says it reconnects", pump(10, f"{SAYS} === 'Reconnecting to WingsDesk…' && " + SHOWN))
        check("then loads again by itself and works", pump(30, READY), room.js("location.href"))
        check("two loads: the lost one and the repair", mode["seen"] == 2, mode["seen"])
        check("the count of tries is cleared after a whole load", d.js(f"sessionStorage.getItem('{KEY}') === null"))
        room.js("window.__marker = 1")
        pump(5)
        check("no more reloads once it is up", room.js("window.__marker === 1") and mode["seen"] == 2, mode["seen"])
        # 2. Lost every time: five tries, then one Reload button, and no more reloads.
        mode.update(fail=99, seen=0)
        room.call("Page.reload")
        check("after five tries a Reload button", pump(90, "[...document.querySelectorAll('#loading-indicator button')].some(b => b.textContent === 'Reload')"))
        seen = mode["seen"]
        check("six loads in all (the first and five tries)", seen == 6, seen)
        pump(4)
        check("it stops trying", mode["seen"] == seen, mode["seen"])
        mode["fail"] = 0
        room.js("[...document.querySelectorAll('#loading-indicator button')].find(b => b.textContent === 'Reload').click()")
        check("Reload works once the files come", pump(30, READY))
        check("cleared again", d.js(f"sessionStorage.getItem('{KEY}') === null"))
        room.call("Fetch.disable")
        # 3. The real case: WingsDesk restarts while the page loads itself again over a slow connection.
        port = int(room.base.rsplit(":", 1)[1])
        room.call("Network.emulateNetworkConditions", offline=False, latency=1200, downloadThroughput=-1, uploadThroughput=-1)
        room.call("Page.reload")
        time.sleep(.15)
        room.call("Network.emulateNetworkConditions", offline=True, latency=0, downloadThroughput=-1, uploadThroughput=-1)
        room.server.terminate()
        room.server.wait(timeout=15)
        time.sleep(.2)
        key = room._start_server(port)
        room.call("Network.setExtraHTTPHeaders", headers={"x-wingsdesk-desktop": key})
        room.call("Network.emulateNetworkConditions", offline=False, latency=1200, downloadThroughput=-1, uploadThroughput=-1)
        check("a restart during a slow reload: connected again, no endless spinner", pump(60, READY))
        room.call("Network.emulateNetworkConditions", offline=False, latency=0, downloadThroughput=-1, uploadThroughput=-1)
        check("no browser errors", not d.js("__errors"), d.js("__errors"))
        print("Restart during reload passed (slow file, one lost file, always lost, real restart)")


if __name__ == "__main__":
    main()
