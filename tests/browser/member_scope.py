"""Two local installations, one shared channel and two distinct private channels."""
import json
import time
from live_harness import LiveRoom
from panel_tools import Agent, Desk


def fill(desk, selector, value):
    desk.js(f"""(() => {{ const input = document.querySelector({json.dumps(selector)});
        input.value = {json.dumps(value)};
        input.dispatchEvent(new Event('input', {{bubbles:true}})); }})()""")


def main():
    with LiveRoom() as host, LiveRoom() as member:
        maya, ben = Desk(host), Desk(member)
        for desk, name in ((maya, 'maya'), (ben, 'ben')):
            desk.open()
            desk.api('jobs', 'POST', dict(channel='general', title=name+'-job'))
            rule = desk.api('rules', 'POST', dict(action='propose', channel='general', text=name+'-rule'))
            desk.api('rules', 'POST', dict(action='activate', id=rule['id']))
            desk.api('workspaces?channel=general', 'POST', dict(name=name+'-ws'))
        agent = Agent(host, 'claude')
        maya.wait("!!agentConfig.claude", "agent online")
        maya.share('launch', 'claude')
        ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true})).click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
        fill(ben, '#join-dialog input', maya.js('__copied'))
        ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview")
        fill(ben, '#join-dialog .shared-card ~ label input', 'ben')
        ben.js("document.querySelector('#join-dialog .primary').click()")
        ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
        key = ben.js("activeChannel")
        maya.api('channel-work/launch/jobs','POST',dict(title='team-job',status='open'))
        maya.api('channel-work/launch/rules','POST',dict(action='add',text='team-rule'))
        maya.api('workspaces?channel=launch','POST',dict(name='team-ws'))
        for desk, name, channel in ((maya,'maya','launch'),(ben,'ben',key)):
            for here, prefix in (('general',name),(channel,'team'),('general',name),(channel,'team')):
                desk.go(here)
                for kind, suffix in [('job','job'),('rule','rule'),('workspace','ws')]:
                    expr = f"[...document.querySelectorAll('#side-{kind} .side-name span')].map(e=>e.textContent)"
                    if kind == "rule":
                        expr = "ruleBook.here().filter(r => r.status === 'active').map(r => r.text)"
                    desk.wait(expr + ".length > 0 && " + expr + ".includes(" + json.dumps(prefix+'-'+suffix) + ")", kind, 300)
                    assert desk.js(expr) == [prefix+'-'+suffix], (name, kind, desk.js(expr))
                print('passed',name,prefix)
        # Each computer has its private job and the team's job. Neither can see the other private job.
        for desk, name in ((maya, "maya"), (ben, "ben")):
            desk.go("general")
            desk.click("#side-job .side-more")
            # The team's job comes over the network for the guest: wait for the list itself, up to 30 s, and never
            # accept the other computer's private job on the way.
            want, other, seen, end = sorted([name + "-job", "team-job"]), ("ben" if name == "maya" else "maya") + "-job", [], time.time() + 30
            while (got := sorted(desk.texts("#jobs-list .job-title"))) != want and time.time() < end:
                seen.append(got)
                time.sleep(.1)
            assert not any(other in g for g in seen + [got]), (name, "saw the other private job", seen[-5:], got)
            assert got == want, (name, "only accessible jobs", got, seen[-3:])
            desk.click((".job-title", "team-job"))
            desk.wait("board.channel === activeChannel && document.querySelector('#jobs-conv-title').textContent === 'team-job'", "right team board")
        ben.go("general")
        ben.click("#side-job .side-more")
        ben.wait("!!document.querySelector('#jobs-list .job-other')", "guest sees the team from general")
        maya.js("closePages()")
        maya.click("#members-btn")
        maya.click('#members-dialog [aria-label="Remove ben"]')
        maya.click('#ask-once .review-main')
        ben.wait("!document.querySelector('#jobs-list .job-other')", "removed guest loses the card in general", 500)
        assert ben.texts("#jobs-list .job-title") == ["ben-job"]
        agent.on = False


if __name__ == '__main__':
    main()
