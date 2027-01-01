"""Agent selection survives an older reading while the next response is in flight."""
from live_harness import LiveRoom
from panel_tools import Agent, Desk, check


with LiveRoom() as room:
    desk = Desk(room)
    desk.open()
    agents = [Agent(room, base) for base in ("codex", "claude")]
    room.wait("!!agentConfig.claude && !!agentConfig.codex", "both agents connected")
    desk.click("#overview-toggle")
    room.wait("document.querySelectorAll('#ov-picklist button').length === 2", "Agents populated")
    room.js("""(() => {
        const read = window.Held.fetch;
        window.Held = {...window.Held, fetch: async (...args) => {
            const res = await read(...args);
            if (args[0] !== '/api/overview' || !window.holdReading) return res;
            const data = await res.json();
            await new Promise(resolve => window.releaseReading = resolve);
            if (window.gone) data.agents = data.agents.filter(a => a.name !== window.gone);
            return Response.json(data);
        }};
    })()""")
    first, second = room.js("[...document.querySelectorAll('#ov-picklist button')].map(b => b.dataset.agent)")
    chosen = "document.querySelector('#ov-picklist [aria-selected=true]')?.dataset.agent"

    def hold():
        room.js("window.holdReading = true; window.releaseReading = null; AgentsPanel.refresh(true); 0")
        room.wait("!!window.releaseReading", "held response")

    def release(name):
        room.js("window.holdReading = false; releaseReading()")
        room.wait(f"{chosen} === '{name}' && !document.querySelector('#overview-list .ov-agent > [inert]')", "fresh selection")

    hold()
    desk.click(f"#ov-picklist button[data-agent='{first}']")
    check("click during refresh", room.js(chosen) == first)
    release(first)
    hold()
    desk.click("#ov-search")
    desk.key("ArrowDown")
    check("keyboard during refresh", room.js(chosen) == second)
    release(second)
    room.js(f"window.gone = '{second}'")
    hold()
    release(first)
    check("gone agent removed", room.js("document.querySelectorAll('#ov-picklist button').length") == 1)
    print("ALL OK")
