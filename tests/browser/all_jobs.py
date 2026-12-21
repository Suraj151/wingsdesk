"""All jobs across boards, including two jobs with the same number."""
from live_harness import LiveRoom
from panel_tools import Agent, Desk


with LiveRoom() as room:
    d = Desk(room)
    d.open()
    js, wait = d.js, d.wait
    agent = Agent(room, 'claude')
    wait("!!agentConfig.claude", "agent online")
    d.api("jobs", "POST", dict(channel="general", title="Local task", status="open"))
    d.share("launch", "claude")
    d.api("channel-work/launch/jobs", "POST", dict(title="Team task", status="open"))
    d.go("general")
    d.open()
    wait("Shared.host('launch') && localBoard.jobs.length === 1", "known team")
    d.click("#side-job .side-more")
    wait("document.querySelectorAll('#jobs-list .job-title').length === 2", "both boards before visiting launch")
    assert js("[...document.querySelectorAll('#jobs-list .job-card')].every(c => c.querySelector('.workspace-channel').textContent === (c.querySelector('.job-title').textContent === 'Local task' ? '#general' : '#launch'))")
    assert d.texts("#side-job .side-name span") == ["Local task"]
    assert js("localBoard.jobs[0].id === JobBoard.of('launch').jobs[0].id")
    box = "#jobs-conv-input-text"
    for channel, title, draft in [("general", "Local task", "private draft"), ("launch", "Team task", "team draft")]:
        d.click((".job-title", title))
        wait(f"activeChannel === '{channel}' && document.querySelector('#jobs-conv-title').textContent === '{title}'", title)
        assert js("document.querySelector('#jobs-conv-input-text').value") == ""
        d.fill(box, draft)
        d.click(f".channel-sidebar-row[data-channel={'launch' if channel == 'general' else 'general'}]")
        d.click("#side-job .side-more")
        wait("document.querySelectorAll('#jobs-list .job-title').length === 2", "all jobs after switching")
        assert d.texts("#side-job .side-name span") == (["Team task"] if channel == "general" else ["Local task"])
    for channel, title, draft in [("launch", "Team task", "team draft"), ("general", "Local task", "private draft")]:
        d.click((".job-title", title))
        wait(f"activeChannel === '{channel}' && document.querySelector('#jobs-conv-input-text').value === '{draft}'", "correct draft")
        d.click(".jobs-back-btn")
        wait("document.querySelectorAll('#jobs-list .job-title').length === 2", "back to all jobs")
    d.net("(m,p) => p === '/api/channel-work/launch' ? [503, {}] : null")
    d.click("#side-job .side-more")
    wait("document.querySelector('#jobs-list').innerText.includes('Could not refresh jobs in #launch')", 'unavailable board')
    assert d.sees("#jobs-list .job-card[data-id]")
    d.net(None)
    d.click("#side-job .side-more")
    wait("!document.querySelector('#jobs-list').innerText.includes('Could not refresh')", 'retry recovered')
    d.click("#jobs-panel .jobs-create-btn")
    d.fill(".job-create-title", "unsent local job")
    d.click("#side-job .side-more")
    assert not d.sees(".job-create-form")
    d.click((".job-title", "Team task"))
    wait("board.openId && board.channel === 'launch'", "team job selected")
    d.click(".jobs-back-btn")
    d.click("#jobs-panel .jobs-create-btn")
    assert js("document.querySelector('.job-create-title').value") == ""
    d.click(".job-create-form .cancel-btn")
    d.click((".job-title", "Local task"))
    wait("board.openId && activeChannel === 'general'", "local job selected")
    d.click(".jobs-back-btn")
    d.click("#jobs-panel .jobs-create-btn")
    assert js("document.querySelector('.job-create-title').value") == "unsent local job"
    d.click(".job-create-form .cancel-btn")
    long_name = "project-" + "x" * 92
    js(f"ws.send(JSON.stringify({{type:'channel_create',name:'{long_name}'}}))")
    wait(f"channelList.includes('{long_name}')", "100-character channel")
    d.api("jobs", "POST", dict(channel=long_name, title="W" * 120, status="open"))
    wait(f"!!document.querySelector('.job-other[data-channel={long_name}]')", "new job in another channel")
    room.resize(375, 740)
    assert not d.fits("#jobs-list .job-card, #jobs-list .workspace-channel")
    assert js("document.querySelector('#jobs-list').scrollWidth <= document.querySelector('#jobs-list').clientWidth")
    js(f"ws.send(JSON.stringify({{type:'channel_delete',name:'{long_name}'}}))")
    wait(f"!channelList.includes('{long_name}') && !document.querySelector('.job-card[data-channel={long_name}]')", "no stale channel label")
    assert not js("__errors"), js("__errors")
    print("PASS cross-channel jobs, colliding IDs, drafts, return path and mobile layout")
