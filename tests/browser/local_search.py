"""End-to-end search in an isolated room."""
from live_harness import LiveRoom


if __name__ == "__main__":
    with LiveRoom() as room:
        room.open_page()
        name, token = room.register("codex")
        room.post("/api/send", {"sender": name, "text": "needle <b>x</b> `example`", "channel": "general"}, token)
        room.wait("!!document.querySelector('.message[data-id]')", "message")
        room.call("Input.dispatchKeyEvent", type="keyDown", modifiers=10, key="F", code="KeyF", windowsVirtualKeyCode=70)
        room.wait("document.querySelector('#local-search').open", "keyboard shortcut")
        room.js("""(() => {
            const f = document.querySelector('#local-search form');
            f.elements.q.value = 'needle';
            f.elements.code.checked = true;
            f.elements.agent.value = '@codex';
            f.requestSubmit();
        })()""")
        room.wait("!!document.querySelector('#local-search section button')", "API results")
        assert room.js("document.querySelector('#local-search section').textContent.includes('<b>x</b>')")
        assert not room.js("!!document.querySelector('#local-search section b')")
        room.js("document.querySelector('#local-search section button').click()")
        room.wait("!!document.querySelector('.message.highlight')", "message jump")
        room.js("document.querySelector('#local-search-toggle').click()")
        room.wait("document.querySelector('#local-search').open", "button")
        room.js("""(async () => {
            const post = async (path, body) => {
                const r = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json',
                    'X-Session-Token':window.__SESSION_TOKEN__ || window.SESSION_TOKEN},body:JSON.stringify(body)});
                if(!r.ok) throw new Error('Failed job setup ' + r.status);
                return r.json();
            };
            await post('/api/jobs', {title:'Job jump'});
            await post('/api/jobs/1/messages', {text:'Job needle'});
            const f = document.querySelector('#local-search form');
            f.reset();
            f.elements.q.value = 'Job needle';
            f.elements.scope.value = 'jobs';
            f.requestSubmit();
        })()""")
        room.wait("!!document.querySelector('#local-search section button')", "job result")
        room.js("document.querySelector('#local-search section button').click()")
        room.wait("!!document.querySelector('.job-msg.search-target')", "job jump")
        print("Local search shortcut, filters, safe text, message jump, button and job jump passed")
