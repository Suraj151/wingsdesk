"""What belongs to a channel on the page: scheduled messages, reviews, an open job. And after a rename or delete."""
import json
import time

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from live_harness import LiveRoom  # noqa: E402
from panel_tools import Desk, check  # noqa: E402
from wingsdesk.server import reviews  # noqa: E402


def main():
    with LiveRoom(1440, 900) as room:
        room.register("claude")
        desk = Desk(room)
        desk.open()
        js, wait = desk.js, desk.wait
        ws = lambda **event: js(f"ws.send({json.dumps(json.dumps(event))})")  # noqa: E731
        for name in ("shop", "side"):
            ws(type="channel_create", name=name)
            wait(f"channelList.includes('{name}')", name)

        # --- scheduled messages ---
        for channel, words in (("general", "lunch"), ("shop", "orders"), ("shop", "stock")):
            desk.api("schedules", "POST", dict(prompt=words, targets=["claude"], spec="every 2h", channel=channel))
        wait("schedulesList.length === 3", "schedules")
        bar = "document.querySelector('#schedules-bar').checkVisibility({visibilityProperty: true}) ? document.querySelector('#schedules-count').textContent : null"
        check("only the open channel's scheduled message", js(bar) == '@claude "lunch"', js(bar))
        desk.go("shop")
        check("two in the other", js(bar) == "2 active", js(bar))
        check("and in its list", js("[...document.querySelectorAll('.schedule-prompt')].map(e => e.textContent)") == ["orders", "stock"])
        desk.go("side")
        check("no bar where there is none", js(bar) is None)

        # A slow answer to Schedule, and the person is already in another channel.
        desk.go("shop")
        js("""document.querySelector('#input').value = '@claude count the shoes'; toggleSchedulePopover({stopPropagation() {}, preventDefault() {}});
              document.querySelector('#sched-recurring').checked = true;
              __net.rule = (m, p) => m === 'POST' && p === '/api/schedules' ? new Promise(r => { window.__go = r; }) : null; submitSchedulePopover(); 0""")
        wait("!!window.__go", "asked")
        desk.go("side")
        js("document.querySelector('#input').value = 'words for side'; __go(); __net.rule = null; 0")
        wait("schedulesList.length === 4", "scheduled")
        time.sleep(.3)
        check("the words of the other channel stay", js("document.querySelector('#input').value") == "words for side")
        check("it went to the channel it was written in", [s["channel"] for s in desk.api("schedules")].count("shop") == 3)
        desk.go("shop")
        check("and is no draft there any more", js("document.querySelector('#input').value") == "")
        desk.go("side")
        js("document.querySelector('#input').value = ''")

        # --- reviews ---
        config = {"server": {"data_dir": str(room.tmp / "data")}}
        for n, channel in enumerate(("general", "shop")):
            with reviews.closing(reviews._database(config)) as db, db:
                reviews.keep(db, dict(id=str(n) * 32, channel=channel, agent="claude", created=int(time.time()), title=channel + " review"))
        card = "document.querySelector('#review-card').hidden ? null : document.querySelector('#review-card strong')?.textContent"
        dot = "[...document.querySelectorAll('#channel-sidebar-list [data-channel=shop] .channel-needs')].map(e => e.title).join()"
        js("handleServerEvent({type: 'reviews_changed', channel: 'shop'})")
        check("a review of another channel marks its row", js(dot) == "A review is ready" and js(card) is None, js(dot))
        for channel in ("shop", "general", "shop"):
            desk.go(channel)
            wait(f"({card}) === '{channel} review'", f"the review of #{channel}")
        check("the mark is gone after looking", js(dot) == "")
        desk.go("side")
        time.sleep(.3)
        check("and no card where there is no review", js(card) is None)

        # --- an open job closes with its channel, its draft stays with it ---
        desk.go("shop")
        job = desk.api("jobs", "POST", dict(title="Add a cart", channel="shop"))["id"]
        wait("[...document.querySelectorAll('#side-job .side-name span')].map(e => e.textContent).join() === 'Add a cart'", "job")
        js("toggleJobsPanel()")
        js(f"openJobConversation({job})")
        wait("!document.querySelector('#jobs-conversation-view').classList.contains('hidden')", "open")
        js("document.querySelector('#jobs-conv-input-text').value = 'half a sentence'")
        js("switchChannel('general')")
        wait("document.querySelector('#jobs-conversation-view').classList.contains('hidden') && board.openId === null", "the job of #shop is closed in #general")
        check("its draft is kept", js(f"board.drafts[{job}]") == "half a sentence")
        # From the list of all channels, asking goes to the job's own channel.
        desk.go("general")
        desk.click("#side-job .side-more")
        desk.click(f".job-other[data-job-id='{job}']")
        wait(f"activeChannel === 'shop' && board.openId === {job}", "a job of another channel opens in its own channel")
        desk.click(".jobs-back-btn")
        wait(f"!!document.querySelector('.job-card[data-id=\"{job}\"] .job-ask')", "all jobs again")
        js("document.querySelector('.job-card[data-id=\"%d\"] .job-ask').click()" % job)
        check("asking about a job goes to its channel", js("[activeChannel, document.querySelector('#input').value.includes('#Add-a-cart')]") == ["shop", True])
        js("document.querySelector('#input').value = ''")

        # --- another name: nothing is lost ---
        made = desk.api("workspaces?channel=shop", "POST", dict(name="online-shop"))
        ws(type="message", text="we sell shoes", sender="user", channel="shop")
        wait("[...document.querySelectorAll('.message')].some(m => m.textContent.includes('we sell shoes'))", "message")
        ws(type="channel_rename", old_name="shop", new_name="store")
        wait("activeChannel === 'store'", "renamed")
        wait("document.querySelector('#side-workspace .side-name span')?.textContent === 'online-shop'", "its workspace is still there")
        wait(f"({card}) === 'shop review'", "its review too")
        check("its scheduled messages too", js(bar) == "3 active", js(bar))
        check("the same workspace", desk.api("workspaces?channel=store")["workspaces"][0]["id"] == made["id"])
        ws(type="message", text="to the old name", sender="user", channel="shop")
        wait("[...document.querySelectorAll('.message')].some(m => m.checkVisibility({visibilityProperty: true}) && m.textContent.includes('to the old name'))", "a message on its way arrives")

        # --- deleted: a new channel of that name starts empty ---
        ws(type="channel_delete", name="store")
        wait("activeChannel === 'general' && !channelList.includes('store')", "deleted")
        wait("schedulesList.filter(s => s.channel === 'general' && s.active === false).length === 3", "paused and kept in #general")
        check("its job moved and is kept", js(f"(j => j.channel)(localBoard.jobs.find(j => j.id === {job}))") == "general")
        ws(type="channel_create", name="store")
        wait("channelList.includes('store')", "made again")
        desk.go("store")
        time.sleep(.4)
        check("the new one is empty", js(f"[document.querySelectorAll('#side-job .side-name').length, {bar}, {card}, tagWorkspaces().length, messageRows().filter(e => e.dataset.channel === 'store').length]") == [0, None, None, 0, 0])
        ws(type="message", text="lost", sender="user", channel="nowhere")
        desk.told("#nowhere was deleted. Your message was not sent.")
        check("no page errors", js("__errors") == [], js("__errors"))


if __name__ == "__main__":
    main()
