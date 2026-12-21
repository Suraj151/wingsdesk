"""A first review from the default setup through reopening the result after restart."""
from sessions_panel import LiveRoom, Desk, Agent, launcher, choose, active, check


def main():
    with LiveRoom() as room:
        desk = Desk(room)
        desk.open()
        agents = {a.name: a for a in (Agent(room, "claude"), Agent(room, "codex"))}
        desk.wait("Object.values(agentConfig).filter(a => a.state === 'active').length === 2", "two agents")
        launcher(desk)
        choose(desk, "Code Review")
        goal = "Review checkout retries"
        desk.fill("#session-goal-input", goal)
        desk.click(".session-start-btn")
        desk.wait("!!document.querySelector('.session-dock-row.active')", "active review in sidebar")
        before = active(desk)
        correction = "Correction – retry once only"
        desk.fill("#input", correction)
        desk.key("Enter")
        desk.wait(f"document.querySelector('#messages').innerText.includes('{correction}')", "plain correction")
        after = active(desk)
        check("the correction keeps the same turn", after["state"] != "paused" and
              (before["current_phase"], before["current_turn"]) == (after["current_phase"], after["current_turn"]))
        final = "Agreed on one retry with a test for duplicate charges."
        for _ in range(20):  # both agents answer until nothing is open, then one writes the result
            current = active(desk)
            if current["state"] == "review":
                break
            who = current["current_agent"]
            desk.wait(f"document.querySelector('.session-dock-row.active .session-dock-state')?.innerText.includes('{who}')", "person can see who is working")
            agents[who].tool("chat_send", channel="general", message=final + "\nStill open: none")
            desk.until(lambda: advanced(desk, current) or active(desk)["state"] == "review", who)
        desk.click("#session-accept-btn")
        desk.until(lambda: active(desk) is None, "accepted")
        check("review completed", active(desk) is None)
        for agent in agents.values():
            agent.on = False
        room.restart_server()
        desk.open()
        desk.wait(f"document.querySelector('.session-dock-past strong')?.textContent === '{goal}'", "find goal in history")
        desk.click(".session-dock-past")
        check("final answer after server restart", final in desk.text(".session-result"))
        check("no page errors", not desk.js("__errors.length"), desk.js("__errors"))


def advanced(desk, previous):
    now = active(desk)
    return not now or any(now.get(k) != previous.get(k) for k in ("current_phase", "current_turn", "round"))


if __name__ == "__main__":
    main()
