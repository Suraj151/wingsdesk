"""A job shortcut must never paint the jobs list while loading the conversation."""
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check


def run(route):
    with LiveRoom() as room:
        desk = Desk(room)
        desk.open()
        desk.go("general")
        if route in ("other", "ask"):
            agent = Agent(room, "claude")
            desk.wait("!!agentConfig.claude", "agent online")
            desk.share("launch", "claude")
            desk.api("channel-work/launch/jobs", "POST", {"title": "Direct job", "status": "open"})
            if route == "other":
                desk.go("general")
            desk.click("#side-job .side-more")
            button = ".job-other" if route == "other" else ".job-ask"
        elif route == "accept":
            agent = Agent(room, "claude")
            agent.tool("chat_propose_job", title="Direct job", body="Grid trial", channel="general")
            button = "#messages .proposal-accept"
        else:
            job = desk.api("jobs", "POST", {"title": "Direct job", "channel": "general"})["id"]
            desk.wait(f"board.jobs.some(j => j.id === {job})", "job available")
            button = "#messages .job-breadcrumb-link"
            if route in ("sidebar", "keyboard"):
                button = "#side-job .side-name"
            elif route == "card":
                desk.click("#side-job .side-more")
                button = "#jobs-list .job-title"
            elif route == "search":
                desk.api(f"jobs/{job}/messages", "POST", {"text": "Needle"})
                desk.click("#local-search-toggle")
                desk.js("""(() => { const f = document.querySelector('#local-search form');
                    f.reset(); f.elements.q.value = 'Needle'; f.elements.scope.value = 'jobs'; f.requestSubmit(); })()""")
                button = "#local-search .fb-row"
            elif route == "tag":
                desk.js("""(() => { const node = document.createElement('div');
                    node.textContent = '#task'; document.querySelector('#messages').append(node);
                    Tags.decorate(node, [{type:'job', label:'task', name:'Direct job', id:board.jobs[0].id}]); })()""")
                button = "#messages .msg-tag"
        desk.wait(f"!!document.querySelector('{button}')", "job shortcut")
        desk.js(r"""(() => {
            const original = window.fetch;
            window.fetch = async (...args) => {
                if (/jobs\/\d+\/messages/.test(String(args[0]))) {
                    window.delayedJob = true;
                    await new Promise(resolve => setTimeout(resolve, 800));
                }
                return original(...args);
            };
            window.listFrames = window.samples = 0;
            document.addEventListener('click', () => {
                requestAnimationFrame(function sample() {
                    window.samples++;
                    if (document.querySelector('#jobs-panel:not(.hidden) #jobs-list-view')?.checkVisibility({visibilityProperty: true})) window.listFrames++;
                    requestAnimationFrame(sample);
                });
            }, {capture:true, once:true});
        })()""")
        if route == "keyboard":
            desk.js(f"document.querySelector('{button}').focus()")
            desk.key("Enter")
        else:
            desk.click(button)
        desk.wait("window.delayedJob && document.querySelector('#jobs-conversation-view').checkVisibility({visibilityProperty: true}) && document.querySelector('#jobs-conv-title').textContent === 'Direct job' && document.activeElement.id === 'jobs-conv-input-text'", "job ready")
        frames = desk.js("window.listFrames")
        check(f"{route} skips the list", frames == 0 and desk.js("window.samples") > 0, frames)
        check("no page errors", not desk.js("__errors.length"))


if __name__ == "__main__":
    for route in ("search", "keyboard", "sidebar", "card", "tag", "chat", "accept", "other", "ask"):
        run(route)
