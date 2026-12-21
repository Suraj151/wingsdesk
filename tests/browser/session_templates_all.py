"""Run every built-in session through the default UI, real MCP turns and acceptance."""
from session_review import advanced
from sessions_panel import Agent, Desk, LiveRoom, active, check, choose, launcher


def main():
    with LiveRoom() as room:
        desk = Desk(room)
        desk.open()
        agents = {a.name: a for a in (Agent(room, "claude"), Agent(room, "codex"))}
        desk.wait("Object.values(agentConfig).filter(a => a.state === 'active').length === 2", "two agents")
        templates = [t for t in desk.api("sessions/templates") if not t.get("is_custom")]
        assert templates
        for template in templates:
            name = template["name"]
            print("Starting", name, flush=True)
            launcher(desk)
            choose(desk, name)
            desk.fill("#session-goal-input", f"Check checkout retries with {name}")
            desk.click(".session-start-btn")
            desk.until(lambda: active(desk), f"{name} starts")
            phases = set()
            for turn in range(40):
                current = active(desk)
                if current["state"] == "review":
                    break
                phases.add(current["current_phase"])
                who = current["current_agent"]
                agents[who].tool("chat_send", channel="general", message=f"{name} turn {turn}.\nStill open: none")
                desk.until(lambda: advanced(desk, current) or active(desk)["state"] == "review", f"{name} turn {turn}")
            else:
                raise AssertionError(f"{name} did not reach review")
            check(f"{name} visited all phases", phases == set(range(len(template["phases"]))), phases)
            desk.click("#session-accept-btn")
            desk.until(lambda: active(desk) is None, f"{name} accepted")
            check(f"{name} accepted without browser errors", not desk.js("__errors.length"), desk.js("__errors"))
        print(f"Passed {len(templates)} templates", flush=True)


if __name__ == "__main__":
    main()
