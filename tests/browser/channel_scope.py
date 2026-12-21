"""Switch local channels without mixing jobs, rules, workspace tags or suggestions."""
import base64
import os
from pathlib import Path
import sys

from live_harness import LiveRoom
from panel_tools import Agent, Desk

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wingsdesk.server import workspaces  # noqa: E402


def shot(desk, name):
    if where := os.environ.get("WD_SHOTS"):
        Path(where, f"scope-{name}.png").write_bytes(base64.b64decode(desk.room.call("Page.captureScreenshot", format="png")["data"]))


def main():
    with LiveRoom(1440, 900) as room:
        desk = Desk(room)
        desk.open()
        desk.js("ws.send(JSON.stringify({type:'channel_create', name:'side'}))")
        desk.wait("channelList.includes('side')", "second channel")
        for channel in ('general', 'side', ''):
            rule = desk.api('rules', 'POST', dict(action='propose', text=(channel or 'global') + '-rule', channel=channel))
            desk.api('rules', 'POST', dict(action='activate', id=rule['id']))
            if channel:
                desk.api('jobs', 'POST', dict(title=channel + '-job', channel=channel))
                row = desk.api('workspaces?channel=' + channel, 'POST', dict(name=channel + '-ws'))
                folder = room.tmp / channel
                folder.mkdir()
                workspaces.link(room.tmp / 'data', row['link_id'], folder)
        desk.js("Tags.load(activeChannel)")
        for here in ('general', 'side', 'general'):
            other = 'side' if here == 'general' else 'general'
            desk.go(here)
            desk.wait(f"document.querySelector('#side-workspace .side-name span')?.textContent === '{here}-ws'", "workspace")
            desk.wait(f"[...document.querySelectorAll('.suggestion-text')].some(e=>e.textContent.includes('#{here}-ws'))", "suggestions")
            assert sorted(desk.js("tagRules().map(r => r.text)")) == sorted([here + '-rule', 'global-rule'])
            desk.click("#side-job .side-more")
            desk.wait("document.querySelectorAll('#jobs-list .job-title').length === 2", "all jobs")
            titles = dict(zip(desk.texts("#jobs-list .job-title"), desk.texts("#jobs-list .workspace-channel")))
            assert titles == {'general-job': '#general', 'side-job': '#side'}, titles
            for kind, expected in [('job', [here + '-job']), ('workspace', [here + '-ws'])]:
                names = desk.js(f"[...document.querySelectorAll('#side-{kind} .side-name span')].map(e => e.textContent)")
                assert sorted(names) == sorted(expected), (kind, names)
            suggestions = desk.js("[...document.querySelectorAll('.suggestion-text')].map(e=>e.textContent).join(' ')")
            assert here + '-job' in suggestions and other + '-' not in suggestions, suggestions
            desk.js("closePages(); document.querySelector('#input').focus()")
            desk.type('#')
            desk.wait("!!document.querySelector('#tag-menu .tag-item')", "picker")
            tags = desk.texts('#tag-menu .tag-item')
            words = ' '.join(tags)
            assert all(here + '-' + k in words for k in ('ws','job','rule')) and 'global-rule' in words and other + '-' not in words, tags
            desk.key('Escape')
            desk.key('Backspace')
            active = desk.api('rules/active?channel=' + here)['rules']
            assert sorted(active) == sorted([here + '-rule', 'global-rule']), active
            print('passed', here)
        # A message came while a page covered the chat. Going straight to another channel must not count it as seen.
        news = Agent(room, 'codex')
        left = lambda name: desk.js(f"document.querySelector('.channel-sidebar-row[data-channel={name}] .channel-sidebar-row-unread')?.textContent || ''")
        desk.click("#side-job .side-more")
        for n in range(2):
            news.tool('chat_send', channel='general', message=f'News {n}', choices=[])
        desk.wait("document.querySelector('.channel-sidebar-row[data-channel=general] .channel-sidebar-row-unread')?.textContent === '2'", "counted at the open channel")
        desk.click(".channel-sidebar-row[data-channel=side]")
        desk.wait("activeChannel === 'side' && !document.querySelector('#app-main > aside:not(.hidden)')", "the other channel")
        assert left('general') == '2', left('general')
        news.tool('chat_send', channel='general', message='News 3', choices=[])
        desk.wait("document.querySelector('.channel-sidebar-row[data-channel=general] .channel-sidebar-row-unread')?.textContent === '3'", "and counted on")
        desk.click(".channel-sidebar-row[data-channel=general]")
        desk.wait("activeChannel === 'general' && !document.querySelector('.channel-sidebar-row[data-channel=general] .channel-sidebar-row-unread')", "seen now")
        news.on = False
        print('passed counts')

        # What waits in another channel marks that channel's row: a job's new message, and a session.
        dot = "[...document.querySelectorAll('#channel-sidebar-list [data-channel=side] .channel-needs')].map(e => e.title).join()"
        desk.go('general')
        assert desk.js(dot) == "", desk.js(dot)
        side = next(j['id'] for j in desk.api('jobs') if j['title'] == 'side-job')
        Agent(room, 'claude').tool('chat_send', job_id=side, message='Half done', choices=[])
        desk.wait(dot + " === 'New in the job: side-job'", "the mark on the other channel")
        assert not desk.js("document.querySelectorAll('#side-job .job-unread-dot').length"), "not under this channel's jobs"
        sessions = """SessionSetup.dock([{id: 1, channel: 'side', template_name: 'Brainstorm', current_phase: 0, total_phases: 2, state: 'review'},
            {id: 2, channel: 'general', template_name: 'Bug Hunt', current_phase: 0, total_phases: 2, state: 'active', current_agent: 'claude'}])"""
        desk.js(sessions)
        assert desk.js("[...document.querySelectorAll('.session-dock-row:not(.session-dock-past) strong')].map(e => e.textContent)") == ['Bug Hunt']
        desk.wait(dot + ".includes('Its session needs you')", "the session's mark")
        shot(desk, 'marks')
        desk.go('side')
        # The server's own list, which is empty, may still arrive after this one.
        desk.wait("(() => { " + sessions + "; return [...document.querySelectorAll('.session-dock-row:not(.session-dock-past) strong')].map(e => e.textContent).join() === 'Brainstorm'; })()", "only this channel's session")
        desk.wait(dot + " === ''", "the open channel needs no mark")
        # A rule moves between one channel and all of them. The page for a new one offers both.
        desk.js("toggleRulesPanel()")
        desk.wait("document.querySelectorAll('.rule-card').length === 3", "one page for all rules")
        desk.js("""const card = [...document.querySelectorAll('.rule-card')].find(c => c.querySelector('.rule-text').textContent === 'global-rule');
            card.querySelector('.rule-tags button').click();
            card.querySelector('#rules-list .channel-picker input[type=checkbox]').click()""")
        desk.type("side")
        desk.key("Enter")
        desk.until(lambda: next(r for r in desk.api('rules/book')['rules'] if r['text'] == 'global-rule')['channels'] == ['side'], "moved")
        assert desk.api('rules/active?channel=general')['rules'] == ['general-rule']
        desk.js("showCreateRule()")
        assert desk.js("[...document.querySelectorAll('.job-create-form .channel-picker-chosen .channel-tag')].map(o => o.firstChild.textContent + ' ×')") == ['#side ×']
        shot(desk, 'rules')
        print('marks and moved rule passed')


if __name__ == '__main__':
    main()
