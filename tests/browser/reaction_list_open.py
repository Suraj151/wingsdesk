"""The "who reacted" list stays open while somebody else reacts, on every page with reactions (as in Slack).

Each page: open the list with a click on a count, then somebody else reacts through the page's real path, and the list
must still be open and name the new person. Private: a channel and a job (an agent reacts with the MCP tool
chat_react), and a file discussion (a new snapshot through its own update, as the live file sends it). Shared: a
channel and a job between two real installations, both ways (the other computer reacts with its own buttons).
Run: ../../.tools/desktop-qt/bin/python reaction_list_open.py
"""
import json
import time

from live_harness import LiveRoom
from panel_tools import Agent, Desk, check

OPEN = "document.querySelector('.reaction-people:popover-open')"


def names(desk):
    return desk.js(f"[...({OPEN}?.querySelectorAll('li') || [])].map(li => li.textContent)")


def stays_open(desk, what, row, who, before=None):
    """The list was open on `row`; once `who`'s reaction is drawn the list must be open still and name them."""
    desk.wait(f"JSON.stringify(document.querySelector({json.dumps(row)})?._reactions || {{}}).includes({json.dumps(who)})", what + ": the reaction arrives", 400)
    time.sleep(.3)  # a second copy of the same change (answer and broadcast) may follow
    got = names(desk)
    check(what + ": the list stays open and names " + who, any(who in n for n in got), got)
    check(what + ": no page errors", not desk.js("__errors"), desk.js("__errors"))
    desk.js(f"{OPEN}?.querySelector('button')?.click()")
    desk.wait(f"!{OPEN}", what + ": closed with ×")


def open_list(desk, row, what):
    desk.wait(f"!!document.querySelector({json.dumps(row + ' .reaction-counts button')})", what + ": a count to click", 400)
    desk.click(row + " .reaction-counts button")
    desk.wait(f"!!{OPEN}?.querySelector('li')", what + ": the list is open")


def private():
    with LiveRoom() as room:
        desk = Desk(room)
        desk.open()
        first, second = Agent(room, "claude"), Agent(room, "codex")
        desk.wait(f"!!agentConfig[{json.dumps(first.name)}] && !!agentConfig[{json.dumps(second.name)}]", "agents online", 400)

        # (a) a channel
        first.tool("chat_send", message="Ready for review", channel="general")
        desk.wait("!!document.querySelector('.message.other .msg-text')", "agent message")
        mid = desk.js("+document.querySelector('.message.other').dataset.id")
        row = f'.message[data-id="{mid}"]'
        first.tool("chat_react", message_id=mid, emoji="👍")
        open_list(desk, row, "private channel")
        second.tool("chat_react", message_id=mid, emoji="😂")
        stays_open(desk, "private channel", row, second.name)

        # (b) a job of this computer
        job = desk.api("jobs", "POST", {"title": "Check it", "body": "", "channel": "general", "created_by": "user"})["id"]
        desk.api(f"jobs/{job}/messages", "POST", {"sender": first.name, "text": "Done in the job"})
        desk.js(f"pageButton('jobs-panel'); openJobConversation({job})")
        jrow = "#jobs-conv-messages .job-msg.thread-reactable[data-msg-id]"
        desk.wait(f"[...document.querySelectorAll({json.dumps(jrow)})].some(r => r.textContent.includes('Done in the job'))", "the job message", 400)
        jid = desk.js(f"+[...document.querySelectorAll({json.dumps(jrow)})].find(r => r.textContent.includes('Done in the job')).dataset.msgId")
        jrow = f'#jobs-conv-messages .job-msg[data-msg-id="{jid}"]'
        first.tool("chat_react", message_id=jid, job_id=job, emoji="👍")
        open_list(desk, jrow, "private job")
        second.tool("chat_react", message_id=jid, job_id=job, emoji="😂")
        stays_open(desk, "private job", jrow, second.name)
        desk.js("pageButton('jobs-panel')")

        # (c) a file discussion: a new snapshot of its comments comes in through update(), as the live file sends it
        desk.js(r"""(async () => {
            await import('/static/live-people.js');
            await import('/static/file-feedback.js');
            window.side = document.createElement('div');
            side.style.cssText = 'position:fixed;inset:0 0 0 auto;width:360px;z-index:99999;background:var(--bg)';
            document.body.append(side);
            window.item = {id:1,who:'Ben',text:'Count the pieces too?',at:1700000000,reactions:{Ben:'👍'},
                answers:[{who:'Maya',text:'Yes, please.',at:1700000060,reactions:{Ben:'👍'}}]};
            window.api = FileFeedback.open(side,{path:'shop/cart.py',channel:activeChannel,items:[item],
                send:async p => ({ok:true})});
        })()""")
        for what, node, change in (
                ("file discussion, comment", "#ff-test-a", "{...item, reactions:{Ben:'👍', Lee:'😂'}}"),
                ("file discussion, answer", "#ff-test-b", "{...item, answers:[{...item.answers[0], reactions:{Ben:'👍', Sam:'😂'}}]}")):
            desk.wait("!!side.querySelector('.ff-message .reaction-counts button')", what + ": drawn")
            desk.js("""side.querySelectorAll('.ff-message.thread-reactable').forEach((m, i) => m.id = ['ff-test-a', 'ff-test-b'][i])""")
            open_list(desk, node, what)
            desk.js(f"api.update([{change}])")
            who = "Lee" if node.endswith("a") else "Sam"
            desk.js("""side.querySelectorAll('.ff-message.thread-reactable').forEach((m, i) => m.id = ['ff-test-a', 'ff-test-b'][i])""")
            stays_open(desk, what, node, who)
        desk.js("api.destroy(); side.remove()")


def shared():
    with LiveRoom() as host, LiveRoom() as member:
        maya, ben = Desk(host), Desk(member)
        for desk in (maya, ben):
            desk.open()
        Agent(host, "claude")
        maya.wait("!!agentConfig.claude", "agent online")
        maya.share("launch", "claude")
        ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
        for selector, value in (("#join-dialog input", maya.js("__copied")),):
            ben.js(f"(i => {{ i.value = {json.dumps(value)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})(document.querySelector({json.dumps(selector)}))")
        ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview", 400)
        ben.js("(i => { i.value = 'ben'; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('#join-dialog .shared-card ~ label input'))")
        ben.js("document.querySelector('#join-dialog .primary').click()")
        ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
        key = ben.js("activeChannel")

        # (d) a shared channel, both ways
        maya.js("(i => { i.value = 'shared-marker-91'; i.dispatchEvent(new Event('input')); void sendMessage(); })(document.querySelector('#input'))")
        rows = "[...document.querySelectorAll('#messages > .message')].filter(e => e.dataset.channel === activeChannel && e.dataset.rawText?.endsWith('shared-marker-91'))"
        for desk in (maya, ben):
            desk.wait(f"{rows}.length === 1 && !!{rows}[0].dataset.id", "the shared message", 400)
            desk.js(f"{rows}[0].id = 'shared-row'")

        def react(desk, emoji):
            desk.js(f"document.querySelector('#shared-row .reaction-options [data-emoji=\"{emoji}\"]').click()")

        react(ben, "👍")
        maya.wait("!!document.querySelector('#shared-row .reaction-counts button')", "ben's reaction at the host", 400)
        open_list(maya, "#shared-row", "shared channel, host")
        react(ben, "😂")
        maya.wait("document.querySelector('#shared-row .reaction-counts').textContent.includes('😂')", "the change at the host", 400)
        stays_open(maya, "shared channel, host", "#shared-row", "ben")
        open_list(ben, "#shared-row", "shared channel, member")
        react(maya, "❤️")
        ben.wait("document.querySelector('#shared-row .reaction-counts').textContent.includes('❤️')", "the change at the member", 400)
        stays_open(ben, "shared channel, member", "#shared-row", "maya")

        # (e) a shared job, both ways
        job = maya.api("channel-work/launch/jobs", "POST", {"title": "team-job", "status": "open"})["id"]
        maya.api(f"channel-work/launch/jobs/{job}/messages", "POST", {"text": "Done in the team job"})
        jrow = "#jobs-conv-messages .job-msg.thread-reactable[data-msg-id]"
        for desk in (maya, ben):
            desk.js(f"pageButton('jobs-panel')")
            desk.wait(f"board.jobs?.some(j => j.id === {job})", "the team job on the board", 400)
            desk.js(f"openJobConversation({job})")
            desk.wait(f"[...document.querySelectorAll({json.dumps(jrow)})].some(r => r.textContent.includes('Done in the team job'))", "the team job message", 400)
        jid = maya.js(f"+[...document.querySelectorAll({json.dumps(jrow)})].find(r => r.textContent.includes('Done in the team job')).dataset.msgId")
        jrow = f'#jobs-conv-messages .job-msg[data-msg-id="{jid}"]'
        ben.api(f"channel-work/{key}/jobs/{job}/messages/{jid}/react", "POST", {"emoji": "👍"})
        open_list(maya, jrow, "shared job, host")
        ben.api(f"channel-work/{key}/jobs/{job}/messages/{jid}/react", "POST", {"emoji": "😂"})
        maya.wait(f"document.querySelector({json.dumps(jrow + ' .reaction-counts')})?.textContent.includes('😂')", "the job change at the host", 400)
        stays_open(maya, "shared job, host", jrow, "ben")
        open_list(ben, jrow, "shared job, member")
        maya.api(f"channel-work/launch/jobs/{job}/messages/{jid}/react", "POST", {"emoji": "❤️"})
        ben.wait(f"document.querySelector({json.dumps(jrow + ' .reaction-counts')})?.textContent.includes('❤️')", "the job change at the member", 400)
        stays_open(ben, "shared job, member", jrow, "maya")


if __name__ == "__main__":
    "--shared-only" in __import__("sys").argv or private()
    shared()
    print("PASS the reaction list stays open on every page")
