"""A long text in a team channel, with the real windows of a host and a member: the longest message arrives on the other side; a
longer one is not sent, stays off both chats and comes back into the box with its file and its reply; a member who was away
gets every message the host's page shows. A job form keeps a long text and says why it does not fit. Private channels have no limit.

Pattern: Slack's message box, which refuses a message that is too long and keeps it. Run: ../../.tools/desktop-qt/bin/python long_team_message.py
"""
import json
import time

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

MOST = 65536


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


def words(start, length):
    return (start + "Put the newest change first. " * 2500)[:length - 6] + "THEEND"


ROWS = "[...document.querySelectorAll('#messages .message')]"


def write(desk, text):
    fill(desk, "#input", text)
    desk.js("sendMessage()")


def shows(desk, start):
    return desk.js(f"{ROWS}.filter(m => (m.dataset.rawText || '').startsWith({json.dumps(start)})).map(m => m.dataset.rawText.length)")


def refused(desk, others, start, text, name):
    """Said, back in the box, and in nobody's chat."""
    desk.wait("[...document.querySelectorAll('.toast, #attachment-status')].some(e => e.checkVisibility() && e.textContent.includes('Not sent. This message cannot be sent. Shorten it or send it in parts.'))", f"{name}: said why")
    desk.wait(f"document.querySelector('#input').value === {json.dumps(text)}", f"{name}: back in the box")
    time.sleep(1)
    check(f"{name}: in nobody's chat", [shows(d, start) for d in others] == [[] for _ in others])


with LiveRoom() as host, LiveRoom() as member:
    maya, ben = Desk(host), Desk(member)
    for desk in (maya, ben):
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

    both = (maya, ben)
    for desk, other, name in ((maya, ben, "host"), (ben, maya, "member")):
        start = f"@all from the {name}: "
        whole = words(start, MOST)
        write(desk, whole)
        for reader in both:
            until(lambda: shows(reader, start) == [MOST], f"{name}: the longest is on both pages")
        print(f"ok: the {name}'s longest message is on both computers")

        # A job from it, written longer in the form: kept, said, not sent. Then as it was: made with all of its words.
        desk.js(f"startJobFromMessage({ROWS}.find(m => m.dataset.rawText === {json.dumps(whole)}).dataset.id)")
        desk.wait(f"document.querySelector('.job-create-body')?.value === {json.dumps(whole)}", f"{name}: the form has all of it")
        jobs = lambda d: [j["body"] for j in d.api(here[d]).get("jobs") or []]
        for length in (70000, MOST + 1):
            long, before = words(name + ": ", length), jobs(desk)
            fill(desk, ".job-create-body", long)
            desk.js("document.querySelector('.job-create-form .create-btn').click()")
            time.sleep(.5)
            check(f"{name}: a job text of {length:,} is kept, not sent, and says why", jobs(desk) == before and desk.js(
                "(e => [e.value, e.nextElementSibling.textContent])(document.querySelector('.job-create-body'))")
                == [long, f"A job description can have at most {MOST:,} characters. This one has {length:,}."])
        fill(desk, ".job-create-body", whole)
        desk.js("document.querySelector('.job-create-form .create-btn').click()")
        for reader in both:
            until(lambda: whole in jobs(reader), f"{name}: both have the whole job")
        desk.js("closePages?.()")

        # One too long, as an answer to a message and with a file.
        desk.js(f"""(() => {{ const row = {ROWS}.find(m => m.dataset.rawText === {json.dumps(whole)}); startReply(row.dataset.id); }})()""")
        desk.wait("!!replyingTo", f"{name}: an answer")
        desk.js("""uploadFiles([new File(['one line'], 'notes.txt', {type: 'text/plain'})])""")
        desk.wait("pendingAttachments.length === 1", f"{name}: uploaded")
        start = f"@all too long, from the {name}: "
        for length in (70000, MOST + 1):
            long = words(start, length)
            write(desk, long)
            refused(desk, both, start, long, f"{name}, {length:,}")
            check(f"{name}, {length:,}: the file and the answered message are back too", desk.js("[pendingAttachments.length, !!replyingTo]") == [1, True],
                  desk.js("[pendingAttachments.length, !!replyingTo]"))
            desk.js("document.querySelectorAll('.toast').forEach(t => t.remove())")
        short = f"@all shorter, from the {name}"
        write(desk, short)
        for reader in both:
            until(lambda: shows(reader, short) == [len(short)], f"{name}: the shorter one is on both pages")
            # A row is in the page a moment before it is drawn (content-visibility in desktop.css): wait for what a person sees.
            until(lambda: reader.js(f"(m => /notes\\.txt/.test(m.innerText) && !!m.querySelector('.reply-quote'))({ROWS}.find(m => m.dataset.rawText === {json.dumps(short)}))"),
                  f"{name}: within 2 seconds nobody sees it with its file and as an answer", 2)
            print(f"ok: {name}: with its file and as an answer")

    # The member's computer is off. What the host's page shows is what the member finds later.
    long = words("@all while away, too long: ", MOST + 1)
    def away():
        write(maya, words("@all while away: ", MOST))
        until(lambda: shows(maya, "@all while away: ") == [MOST], "the host's page has it")
        write(maya, long)
        refused(maya, (maya,), "@all while away, too long: ", long, "host, member away")
        fill(maya, "#input", "")
    member.restart_server(away, same_address=True)
    ben.open()
    ben.js(f"switchChannel({json.dumps(key)})")
    until(lambda: shows(ben, "@all while away: ") == [MOST], "the member gets what was sent while away", 60)
    check("and no trace of the refused one", shows(ben, "@all while away, too long: ") == [])

    maya.js("switchChannel('general')")
    long = words("@claude private: ", 70000)
    write(maya, long)
    until(lambda: shows(maya, "@claude private: ") == [70000], "a private channel takes 70,000 characters")
    for desk in both:
        check("no page errors", not desk.js("window.__errors || []"), desk.js("window.__errors"))
print("ALL OK")
