"""After a reload the page still follows what the other member does: a reaction, a message, a job and a rule from the other
computer show up without loading the page again. Both ways: the host reloads, then the member does; the other one acts.

Two real installations with one shared channel, in disposable rooms.
"""
import json
import time

from live_harness import LiveRoom
from panel_tools import Agent, Desk


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def reloaded(desk, who):
    desk.reload()
    time.sleep(1)
    desk.wait("typeof historyLoading !== 'undefined' && !historyLoading && typeof ws !== 'undefined' && ws?.readyState === 1"
              " && (Shared.is(activeChannel) || Shared.host(activeChannel)) && !!document.querySelector('#shared-row, #messages > .message')",
              f"{who}'s page is back", 600)
    desk.wait("(() => { const r = [...document.querySelectorAll('#messages > .message')].find(e => e.dataset.rawText?.endsWith('shared-marker-91'));"
              " if (r) r.id = 'shared-row'; return !!r; })()", f"{who}'s page shows the channel again", 400)


def main():
    with LiveRoom() as host, LiveRoom() as member:
        maya, ben = Desk(host), Desk(member)
        for desk in (maya, ben):
            desk.open()
        Agent(host, "claude")
        maya.wait("!!agentConfig.claude", "agent online")
        maya.share("launch", "claude")
        ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
        ben.js(f"(i => {{ i.value = {json.dumps(maya.js('__copied'))}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})(document.querySelector('#join-dialog input'))")
        ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview", 400)
        ben.js("(i => { i.value = 'ben'; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('#join-dialog .shared-card ~ label input'))")
        ben.js("document.querySelector('#join-dialog .primary').click()")
        ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
        key = ben.js("activeChannel")
        where = {"maya": "launch", "ben": key}

        maya.js("(i => { i.value = 'shared-marker-91'; i.dispatchEvent(new Event('input')); void sendMessage(); })(document.querySelector('#input'))")
        rows = "[...document.querySelectorAll('#messages > .message')].filter(e => e.dataset.channel === activeChannel && e.dataset.rawText?.endsWith('shared-marker-91'))"
        for desk in (maya, ben):
            desk.wait(f"{rows}.length === 1 && !!{rows}[0].dataset.id", "the shared message", 400)
            desk.js(f"{rows}[0].id = 'shared-row'")

        emojis = iter(["👍", "😂"])
        for (page, who), (other, them) in (((maya, "maya"), (ben, "ben")), ((ben, "ben"), (maya, "maya"))):
            reloaded(page, who)
            n = who.upper()

            # A reaction of the other member.
            emoji = next(emojis)
            other.js(f"document.querySelector('#shared-row .reaction-options [data-emoji=\"{emoji}\"]').click()")
            page.wait(f"document.querySelector('#shared-row .reaction-counts')?.textContent.includes({json.dumps(emoji)})", f"{who} sees {them}'s reaction after a reload", 400)
            check(f"{who}, after a reload: {them}'s reaction", True)

            # A message of the other member.
            text = f"from {them} after {who}'s reload"
            other.js(f"(i => {{ i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input')); void sendMessage(); }})(document.querySelector('#input'))")
            page.wait(f"[...document.querySelectorAll('#messages > .message')].some(e => e.dataset.rawText?.endsWith({json.dumps(text)}))", f"{who} sees {them}'s message after a reload", 400)
            check(f"{who}, after a reload: {them}'s message", True)

            # A job of the other member: in the left panel, without opening anything.
            title = f"JOB-{them}-after-{n}"
            other.api(f"channel-work/{where[them]}/jobs", "POST", {"title": title, "status": "open"})
            page.wait(f"[...document.querySelectorAll('#side-job .side-name')].some(e => e.textContent.includes({json.dumps(title)}))", f"{who} sees {them}'s job after a reload", 600)
            check(f"{who}, after a reload: {them}'s job in the left panel", True)

            # A rule of the other member (the host adds one, a member proposes one): on the Rules page when it is opened.
            rule = f"RULE-{them}-after-{n}"
            other.api(f"channel-work/{where[them]}/rules", "POST", {"action": "add" if them == "maya" else "propose", "text": rule})
            page.js("if (document.getElementById('rules-panel').classList.contains('hidden')) toggleRulesPanel()")
            page.wait(f"document.querySelector('#rules-list')?.textContent.includes({json.dumps(rule)})", f"{who} sees {them}'s rule after a reload", 600)
            check(f"{who}, after a reload: {them}'s rule", True)
            page.js("if (!document.getElementById('rules-panel').classList.contains('hidden')) toggleRulesPanel()")
    print("PASS after a reload, the page follows the other member")


if __name__ == "__main__":
    main()
