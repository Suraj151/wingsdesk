"""The list of workspaces comes by itself when the first request failed, for instance while the host was starting."""
import time


from live_harness import LiveRoom
from page_tools import check, finish, ready, soon

with LiveRoom() as room:
    ready(room)
    room.js("""window.__real = window.fetch; window.__asked = 0;
        window.__answers = [503, 0, 200];
        window.fetch = (url, ...rest) => {
            if (!String(url).startsWith('/api/workspaces?')) return __real(url, ...rest);
            const status = __answers[Math.min(__asked++, __answers.length - 1)];
            if (!status) return Promise.reject(new TypeError('no connection'));
            return Promise.resolve(new Response(JSON.stringify(status === 200 ? {workspaces: [{id: 7, name: 'later', linked: true}]} : {detail: 'not reachable'}), {status}));
        }; Tags.load(); 1""")
    soon(room, "document.querySelector('#side-workspace').textContent.includes('later')", "the workspace appears by itself", 12)
    check("asked three times, not more", room.js("__asked") == 3, room.js("__asked"))
    room.js("window.__answers = [403]; window.__asked = 0; Tags.load(); 1")

    time.sleep(4)
    check("a refusal is not repeated", room.js("__asked") == 1, room.js("__asked"))
    room.js("window.fetch = window.__real; 1")
finish("workspace_retry")
