"""The owner's card after End access, for each result of stopping an agent: what it says, and the button "Stop it anyway".

Only the page: what the server says about the agent is put into its answer here. Run: python system_stop_anyway.py
"""
import json

from live_harness import LiveRoom
from system_rooms import begin, card, click, ok, panel, workspace

FAKE = """(() => { const real = fetch; window.__stops = []; window.__posted = []; window.__answer = 200;
    window.fetch = async (u, o) => {
        if (String(u).endsWith('/workspace-use/system-stop')) {
            __posted.push(JSON.parse(o.body));
            await new Promise(r => setTimeout(r, 400));
            if (__answer === 200) __stops = __stops.map(s => ({...s, result: 'stopping'}));
            return new Response(JSON.stringify(__answer === 200 ? {ok: true} : {detail: 'It is no longer waiting.'}), {status: __answer});
        }
        const got = await real(u, o);
        if (!String(u).includes('/workspace-use?') || !got.ok) return got;
        const data = await got.json();
        for (const w of data.workspaces) w.system_stops = __stops;
        return new Response(JSON.stringify(data));
    }; })()"""
STOP = "Stop it anyway"

with LiveRoom() as maya, LiveRoom() as ben:
    begin(maya, {"ben": ben})
    workspace(maya, "shop")
    SHOP = card("shop")
    maya.js(FAKE)

    def show(result):
        maya.js("__stops = " + json.dumps([dict(grant="g1", number=7, agent="claude", name="ben", member="m", result=result)]))
        panel(maya)
        maya.js("Workspaces.refresh()")

    def buttons():
        return maya.js(f"[...({SHOP}).querySelectorAll('button')].filter(b => b.textContent === {json.dumps(STOP)}).length")

    for result, words in (("stopped", "@claude stopped working on ben’s message."), ("failed", "Warning: @claude may still work on ben’s message. Stop it in its window."),
                          ("stopping", "Stopping @claude…")):
        show(result)
        maya.wait(f"({SHOP})?.innerText.includes({json.dumps(words)})", result, 200)
        ok(f"{result}: its line, without a button", buttons() == 0)
    show("done")
    maya.wait(f"({SHOP}) && !({SHOP}).innerText.includes('@claude')", "done: no line", 200)
    ok("done: no line and no button", buttons() == 0)

    show("mixed")
    maya.wait(f"({SHOP})?.innerText.includes('together with a request of yours. Stopping it breaks off your request too.')", "mixed", 200)
    ok("mixed: one button", buttons() == 1)
    maya.js("__answer = 404")
    click(maya, STOP, SHOP)
    maya.wait("document.body.innerText.includes('It is no longer waiting.')", "the reason of a refusal", 200)
    maya.js("__answer = 200; __posted = []")
    for width, height in ((1280, 800), (360, 740)):
        maya.resize(width, height)
        panel(maya)
        ok(f"{width}x{height}: the button is in sight and nothing lies over it", maya.js(f"""(() => {{ const b = [...({SHOP}).querySelectorAll('button')].find(b => b.textContent === {json.dumps(STOP)});
            b.scrollIntoView({{block: 'center'}}); const r = b.getBoundingClientRect(); return r.x >= 0 && r.right <= innerWidth && b.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); }})()"""))
    click(maya, STOP, SHOP)
    maya.js(f"[...({SHOP}).querySelectorAll('button')].find(b => b.textContent === {json.dumps(STOP)})?.click()")
    maya.wait(f"({SHOP})?.innerText.includes('Stopping @claude…')", "stopping", 200)
    ok("sent once, for this agent and this message", maya.js("__posted.map(({grant, number, agent}) => [grant, number, agent])") == [["g1", 7, "claude"]], maya.js("__posted"))
    ok("no button while it stops", buttons() == 0)
    ok("the other side sees nothing of it", "Stop it anyway" not in ben.js("document.body.innerText"))
    print("Stop it anyway: passed")
