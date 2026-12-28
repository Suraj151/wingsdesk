"""Two installations as host and member of one team channel: each creates a job, changes the status and the title of the
other's job and writes in it; both see the same jobs. A third installation without the test group, on the same network,
sees neither of them (WINGSDESK_NEARBY_GROUP)."""
import json
import os
import time
from unittest.mock import patch

from live_harness import LiveRoom
from panel_tools import Agent, Desk


class Ungrouped(LiveRoom):
    """A WingsDesk as a user runs it: no test group."""
    def _start_server(self):
        env = {k: v for k, v in os.environ.items() if k != "WINGSDESK_NEARBY_GROUP"}
        with patch.dict(os.environ, env, clear=True):
            return super()._start_server()


def fill(desk, selector, value):
    desk.js(f"""(() => {{ const input = document.querySelector({json.dumps(selector)});
        input.value = {json.dumps(value)}; input.dispatchEvent(new Event('input', {{bubbles:true}})); }})()""")


def until(read, what, seconds=30):
    end, last = time.time() + seconds, None
    while time.time() < end:
        last = read()
        if last:
            return last
        time.sleep(.2)
    raise AssertionError(f"{what}: {last!r}")


def ok(r, what):
    assert isinstance(r, dict) and not r.get("detail") and not r.get("error"), (what, r)
    return r


with LiveRoom() as host, LiveRoom() as member, Ungrouped() as outside:
    maya, ben, other = Desk(host), Desk(member), Desk(outside)
    for desk in (maya, ben, other):
        desk.open()
    Agent(host, "claude")
    maya.wait("!!agentConfig.claude", "agent online")
    maya.share("launch", "claude")
    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
    fill(ben, "#join-dialog input", maya.js("__copied"))
    ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview")
    fill(ben, "#join-dialog .shared-card ~ label input", "ben")
    ben.js("document.querySelector('#join-dialog .primary').click()")
    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
    key = ben.js("activeChannel")
    here = {maya: "channel-work/launch", ben: f"channel-work/{key}"}

    made = {}
    for desk, name in ((maya, "host"), (ben, "member")):
        made[name] = ok(desk.api(here[desk] + "/jobs", "POST", {"title": f"{name} job", "status": "open"}), f"{name} creates")["id"]
    for desk, name, theirs in ((maya, "host", "member"), (ben, "member", "host")):
        jid = made[theirs]
        ok(desk.api(f"{here[desk]}/jobs/{jid}", "PATCH", {"status": "done"}), f"{name} sets the status of the {theirs} job")
        ok(desk.api(f"{here[desk]}/jobs/{jid}", "PATCH", {"title": f"{theirs} job, renamed by {name}"}), f"{name} renames")
        ok(desk.api(f"{here[desk]}/jobs/{jid}/messages", "POST", {"text": f"{name} was here"}), f"{name} writes")

    def board(desk):
        jobs = desk.api(here[desk]).get("jobs") or []
        return {j["id"]: (j["title"], j["status"], [m.get("text") for m in j.get("messages", [])]) for j in jobs if j["id"] in made.values()}
    want = {made["host"]: ("host job, renamed by member", "done", ["member was here"]),
            made["member"]: ("member job, renamed by host", "done", ["host was here"])}
    for desk, name in ((maya, "host"), (ben, "member")):
        until(lambda: board(desk) == want, f"{name} sees both jobs as changed")
        print(f"ok: the {name} sees", board(desk))

    # A long message made into a job: all of its words, on both computers.
    long = "Fix the cart. " + "Every total is wrong by one cent. " * 150 + "END"
    for desk, name in ((maya, "host"), (ben, "member")):
        words = f"@all {name}: {long}"  # a team message without a name goes to all
        desk.js(f"""(() => {{ const i = document.querySelector('#input'); i.value = {json.dumps(words)}; i.dispatchEvent(new Event('input')); sendMessage(); }})()""")
        row = f"[...document.querySelectorAll('#messages .message')].find(m => m.dataset.rawText === {json.dumps(words)} && !m.classList.contains('pending'))"
        desk.wait(f"!!{row}", f"the {name}'s message is there")
        desk.js(f"startJobFromMessage({row}.dataset.id)")
        desk.wait(f"document.querySelector('.job-create-body')?.value === {json.dumps(words)}", f"the {name}'s form has the whole message")
        desk.js("submitCreateJob(document.querySelector('.job-create-form .create-btn'))")
        for reader in (maya, ben):
            until(lambda: any(j["body"] == words for j in reader.api(here[reader]).get("jobs") or []), "both have the whole text")
        print(f"ok: the {name}'s message is a whole job")

    # Nearby: the two test installations find each other, the one without the group finds neither.
    for desk, name in ((maya, "wrg-maya"), (ben, "wrg-ben"), (other, "wrg-outside")):
        desk.js(f"ws.send(JSON.stringify({{type: 'update_settings', data: {{username: {json.dumps(name)}}}}}))")
    time.sleep(1.5)
    for desk in (maya, ben):
        assert desk.api("nearby/settings", "POST", {"visible": True}).get("visible") is True
    assert other.api("nearby/settings", "POST", {"visible": False}).get("visible") is False
    names = lambda d: sorted(p.get("name") for p in d.api("nearby/people").get("people", []))
    until(lambda: "wrg-ben" in names(maya), "the host finds the member nearby", 40)
    seen = set()
    for _ in range(15):
        seen |= set(names(other))
        time.sleep(1)
    assert not seen & {"wrg-maya", "wrg-ben"}, seen
    print("ok: nearby, the host sees", names(maya), "and the installation without the group sees", sorted(seen))
    print("two installations ok")
