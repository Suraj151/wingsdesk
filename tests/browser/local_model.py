"""Somebody adds a local model: it answers in the channel and in a job, and says so when the model is off."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import live_harness
from page_tools import check, finish, ready

def put(page, selector, text):
    page.js(f"(() => {{ const i = document.querySelector({json.dumps(selector)}); i.value = {json.dumps(text)}; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})()")


asked, reply = [], dict(code=200, text="")


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"])
        out = json.dumps(dict(choices=[dict(message=dict(content=reply["text"]))])).encode()
        self.send_response(reply["code"])
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


with tempfile.TemporaryDirectory() as folder:
    # Its own copy of the app: the file with local agents lies beside config.toml.
    copy = Path(folder) / "app"
    shutil.copytree(live_harness.ROOT, copy, ignore=shutil.ignore_patterns(
        ".git", ".tools", ".venv", "data", "uploads", "tests", "docs", "qa", "__pycache__", "config.local.toml"))
    live_harness.ROOT = copy
    port = live_harness.free_port()
    web = HTTPServer(("127.0.0.1", port), Model)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    entry = f'type = "api"\nbase_url = "http://127.0.0.1:{port}/v1"\nmodel = "m"\n'
    (copy / "config.local.toml").write_text(f'[agents.mymodel]\nlabel = "My model"\n{entry}[agents.qwen]\n{entry}')

    with live_harness.LiveRoom() as room:
        ready(room)
        args = room.server.args[room.server.args.index("--port"):]
        env = dict(os.environ, HOME=str(room.home))

        def start(name, **more):
            return subprocess.Popen([sys.executable, "-u", "-m", "wingsdesk.agents.wrapper_api", name, *args],
                                    cwd=copy, env=env, text=True, stderr=subprocess.STDOUT, **more)

        taken = start("qwen", stdout=subprocess.PIPE)
        said = taken.communicate(timeout=30)[0]
        check("a name that is taken is explained", taken.returncode and "Choose another name" in said, said)

        def get(path):
            return room.js(f"fetch({json.dumps(path)}, {{headers: {{'X-Session-Token': window.__SESSION_TOKEN__}}}}).then(r => r.json())")

        def post(path, body):
            return room.js(f"fetch({json.dumps(path)}, {{method: 'POST', headers: {{'Content-Type': 'application/json', "
                           f"'X-Session-Token': window.__SESSION_TOKEN__}}, body: {json.dumps(json.dumps(body))}}}).then(r => r.json())")

        def answers(path, count, seconds=20):
            end = time.time() + seconds
            while True:
                found = [m["text"] for m in get(path) if m["sender"] == "mymodel"]
                if len(found) >= count or time.time() > end:
                    return found
                time.sleep(.2)

        with open(Path(folder) / "agent.log", "w+") as log:
            agent = start("mymodel", stdout=log)
            try:
                room.wait("document.body.innerText.includes('My model')", "the new agent is shown")
                channel = "/api/messages?limit=50&channel=general"
                say = lambda text: room.js("ws.send(JSON.stringify({type: 'message', text: " + json.dumps(text) + ", sender: 'user', channel: 'general'}))")
                reply["text"] = "mymodel: Hello to you"
                say("@mymodel hello")
                check("it answers in the channel, without its own name in front", answers(channel, 1) == ["Hello to you"], answers(channel, 1))

                job = post("/api/jobs", dict(title="Fix the cart", body="Quantity three counts as one", channel="general", created_by="user"))["id"]
                inside = f"/api/jobs/{job}/messages"
                reply["text"] = "Look at the sum"
                post(inside, dict(sender="user", text="@mymodel where would you look?"))
                check("asked in a job, it answers in the job", answers(inside, 1) == ["Look at the sum"], answers(inside, 1))
                seen = " ".join(m["content"] for m in asked[-1])
                check("it got the job and the question", all(t in seen for t in ("Fix the cart", "Quantity three counts as one", "where would you look?")), seen)
                check("and nothing of it went to the channel", len(answers(channel, 1)) == 1)

                with live_harness.LiveRoom() as ben:
                    maya = room
                    ready(ben)
                    maya.wait("Shared.canHost() && Shared.canJoin()", "the page knows what can be shared: before that, + makes a private channel", 400)
                    maya.wait("""(() => {
                        document.querySelector('#channel-add-menu')?.remove();
                        [...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))?.click();
                        const ready = document.querySelectorAll('#channel-add-menu button').length === 3;
                        document.querySelector('#channel-add-menu')?.remove();
                        return ready; })()""", "a shared channel can be made")
                    maya.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))?.click(); document.querySelectorAll('#channel-add-menu button')[2].click()")
                    put(maya, "#new-shared-dialog input", "launch")
                    maya.js("document.querySelector('#new-shared-dialog input[value=mymodel]').click(); document.querySelector('#new-shared-dialog .primary').click()")
                    maya.wait("!!document.querySelector('#invite-dialog')", "invite dialog")
                    maya.js("window.__copied = ''; copyChatContent = async t => { __copied = t; }")
                    if maya.js("username") == "user":
                        put(maya, "#invite-dialog input", "maya")
                    maya.js("document.querySelector('#invite-dialog .primary').click()")
                    maya.wait("!!window.__copied", "invite copied", 400)
                    maya.js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
                    ben.js("[...document.querySelectorAll('#channel-sidebar-add, #channel-add-btn')].find(b => b.checkVisibility({visibilityProperty: true}))?.click(); document.querySelectorAll('#channel-add-menu button')[1].click()")
                    put(ben, "#join-dialog input", maya.js("__copied"))
                    ben.wait("/Hosted by maya/.test(document.querySelector('#join-dialog').innerText)", "preview")
                    put(ben, "#join-dialog .shared-card ~ label input", "ben")
                    ben.js("document.querySelector('#join-dialog .primary').click()")
                    ben.wait("Shared.is(activeChannel) && !document.querySelector('#join-dialog')", "joined", 400)
                    key = ben.js("activeChannel")

                    jobs = "/api/channel-work/launch/jobs"
                    shared = post(jobs, dict(title="Shared basket", body="Only shared items"))
                    check("private and shared jobs have the same number", shared.get("id") == job, shared)
                    target = jobs + "/" + str(shared["id"])
                    reply["text"] = "shared reply only"
                    post(target + "/messages", dict(text="@mymodel count items"))
                    room.wait(f"""fetch('{target}', {{headers: {{'X-Session-Token': SESSION_TOKEN}}}}).then(r=>r.json()).then(j=>j.messages.some(m=>m.text==='shared reply only'))""", "shared reply", 400)
                    seen = " ".join(m["content"] for m in asked[-1])
                    check("shared job stays separate", "Shared basket" in seen and "count items" in seen and "Fix the cart" not in seen, seen)
                    check("private job unchanged", answers(inside, 1) == ["Look at the sum"])
                    ben.wait(f"""fetch('/api/channel-work/{key}/jobs/{shared["id"]}', {{headers: {{'X-Session-Token': SESSION_TOKEN}}}}).then(r=>r.json()).then(j=>j.messages.some(m=>m.text==='shared reply only'))""", "member sees job reply", 400)
                    print("ok: shared reply reaches guest", flush=True)

                    def guest_message(text):
                        url = f"/api/channel-work/{key}/jobs/{shared['id']}/messages"
                        return ben.js(f"""fetch('{url}', {{method:'POST', headers:{{'X-Session-Token':SESSION_TOKEN,
                            'Content-Type':'application/json'}}, body:JSON.stringify({{text:{json.dumps(text)}}})}}).then(r=>r.status)""")

                    before = len(asked)
                    check("guest posts without model access", guest_message("@maya/mymodel first") == 200)
                    ben.js("document.querySelector('#members-btn').click()")
                    ben.wait("document.querySelector('#members-dialog')?.innerText.includes('Ask to use')", "can request access")
                    ben.js("[...document.querySelectorAll('#members-dialog button')].find(b=>b.innerText==='Ask to use').click()")
                    room.wait("!!document.querySelector('#agent-requests .accept')", "request reached owner")
                    time.sleep(1)
                    check("no model call before approval", len(asked) == before)
                    room.js("document.querySelector('#agent-requests .accept').click()")
                    ben.wait("document.querySelector('#members-dialog')?.innerText.includes('Allowed to use')", "owner allowed")
                    reply["text"] = "guest job reply"
                    check("guest can ask now", guest_message("@maya/mymodel second") == 200)
                    ben.wait(f"""fetch('/api/channel-work/{key}/jobs/{shared["id"]}', {{headers: {{'X-Session-Token': SESSION_TOKEN}}}}).then(r=>r.json()).then(j=>j.messages.some(m=>m.text==='guest job reply'))""", "guest job reply", 400)
                    check("one guest call with shared context only", len(asked) == before + 1 and "second" in str(asked[-1]) and "Fix the cart" not in str(asked[-1]))

                    room.js("document.querySelector('#members-btn').click()")
                    room.wait("!!document.querySelector('#members-dialog [data-manage=mymodel]')", "manage local model")
                    room.js("document.querySelector('#members-dialog [data-manage=mymodel]').click()")
                    room.wait("!!document.querySelector('.agent-users button')", "guest is listed")
                    room.js("[...document.querySelectorAll('.agent-users button')].find(b=>b.innerText==='Stop').click()")
                    ben.wait("document.querySelector('#members-dialog')?.innerText.includes('Ask to use')", "access removed")
                    check("guest can still post", guest_message("@maya/mymodel after removal") == 200)
                    reply["text"] = "owner still works"
                    post(target + "/messages", dict(text="@mymodel owner check"))
                    room.wait(f"""fetch('{target}', {{headers: {{'X-Session-Token': SESSION_TOKEN}}}}).then(r=>r.json()).then(j=>j.messages.some(m=>m.text==='owner still works'))""", "owner reply", 400)
                    check("only owner triggers after removal", len(asked) == before + 2)
                    room.js("document.querySelector('#members-dialog').close()")

                for n, (code, text, words) in enumerate(((200, "", "empty or unreadable"), (401, "", "refused the access key"),
                                                         (404, "", "name or address"), (500, "", "reported an error")), 2):
                    reply.update(code=code, text=text)
                    say("@mymodel and now?")
                    last = answers(channel, n)
                    check(f"the chat says: {words}", len(last) == n and words in last[-1], last[-1:])

                web.shutdown()
                web.server_close()
                say("@mymodel are you there?")
                last = answers(channel, 6)
                check("model off: the chat says it", len(last) == 6 and "isn't running" in last[-1], last[-1:])
                post(inside, dict(sender="user", text="@mymodel still there?"))
                last = answers(inside, 2)
                check("model off: the job says it", len(last) == 2 and "isn't running" in last[-1], last[-1:])
                check("no address in the chat", str(port) not in json.dumps(get(channel)) + json.dumps(get(inside)))
                left = [p.name for p in (room.tmp / "data").glob("mymodel_queue*uncertain*")]
                check("nothing is kept as undelivered", not left, left)
            except BaseException:
                log.seek(0)
                print(log.read()[-3000:])
                raise
            finally:
                agent.terminate()
                agent.wait(10)
finish("local model")
