"""Usage limit reached · Paused until …, end to end with a real temporary server and the real page.

The app is started again with codex paused (a restart while limited). Then, as a user would:
the bottom status line, the note under the text field (@codex and a job's text field), "Ask claude instead",
Members with its clock, a named message kept, @all skipping codex, and at the reset time everything clears
by itself and codex gets exactly one hand-over with the kept message.
"""
import base64
import json
import os
import time
from pathlib import Path

from live_harness import LiveRoom
from panel_tools import Agent, Desk

RESET = 45  # seconds from the restart
SHOTS = os.environ.get("WD_SHOTS")  # a folder: pictures of the three places, for README and docs


def shot(room, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        (Path(SHOTS) / name).write_bytes(base64.b64decode(room.call("Page.captureScreenshot", format="png")["data"]))

with LiveRoom() as room:
    desk = Desk(room)
    data = room.tmp / "data"
    until = [0]

    def pause():
        until[0] = time.time() + RESET
        (data / "usage_pause.json").write_text(json.dumps({"codex": {"since": time.time() - 41, "until": until[0], "held": [], "dropped": 0}}))

    room.restart_server(between=pause)  # the pause was saved before this start: it must come back
    agents = [Agent(room, name) for name in ('claude', 'codex')]
    assert [a.name for a in agents] == ['claude', 'codex'], [a.name for a in agents]
    desk.open()
    js, wait = desk.js, desk.wait
    wait("Shared.agentsIn().length === 2", "both agents")

    # a) the bottom status line, brief, both phrases
    wait("!!document.querySelector('#activity-bar .activity-chip.paused[data-agent=codex]')", "paused chip")
    chip = desk.text('#activity-bar .activity-chip.paused[data-agent=codex]')
    assert 'Usage limit reached · Paused until ' in chip, chip
    assert js("document.querySelectorAll('#activity-bar .activity-chip[data-agent=codex]').length") == 1
    print('status line:', chip)

    # b) under the text field for @codex, with "Ask claude instead"
    desk.fill('#input', '@codex fix the build')
    wait("!document.querySelector('#paused-note').hidden", "composer note")
    note = desk.text('#paused-note')
    assert 'Usage limit reached · Paused until ' in note and 'the message will be delivered then' in note, note
    shot(room, 'usage-limit-status-and-note.png')
    desk.click('#paused-note .paused-swap')
    wait("document.querySelector('#input').value === '@claude fix the build'", "swapped to claude")
    wait("document.querySelector('#paused-note').hidden", "note gone for claude")
    # @all: no note (codex is skipped, the others answer)
    desk.fill('#input', '@all hello')
    time.sleep(.3)
    assert js("document.querySelector('#paused-note').hidden")
    # the job text field, typed tag
    js("(i => { i.value = '@codex please start'; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.getElementById('jobs-conv-input-text'))")
    wait("document.querySelector('#jobs-paused-note').textContent.includes('Paused until')", "job note")
    js("(i => { i.value = ''; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.getElementById('jobs-conv-input-text'))")
    wait("document.querySelector('#jobs-paused-note').hidden", "job note gone")

    # c) Members: a small clock and the same text
    desk.key('Escape')
    desk.click('#members-btn')
    wait("!!document.querySelector('[data-channel-agent=codex] .member-paused svg')", "members clock")
    member = desk.text('[data-channel-agent=codex] .member-paused')
    assert member.startswith('Usage limit reached · Paused until '), member
    shot(room, 'usage-limit-members.png')
    assert not js("!!document.querySelector('[data-channel-agent=claude] .member-paused')")
    desk.key('Escape')

    # Routing through the real server: named is kept, @all skips codex
    desk.fill('#input', '@codex kept for later')
    desk.key('Enter')
    desk.fill('#input', '@all hello everyone')
    desk.key('Enter')
    claude_q = data / f"{agents[0].name}_queue.jsonl"
    codex_q = data / f"{agents[1].name}_queue.jsonl"
    desk.until(lambda: claude_q.exists() and 'hello everyone' in claude_q.read_text(), "claude asked by @all")
    held = json.loads((data / "usage_pause.json").read_text())["codex"]["held"]
    assert [h["text"].split(": ", 1)[1] for h in held] == ['@codex kept for later'], held
    assert not codex_q.exists() or not codex_q.read_text().strip(), codex_q.read_text()

    # At the reset time everything clears by itself, and codex gets one hand-over
    left = until[0] - time.time()
    print(f'waiting {left:.0f}s for the reset')
    time.sleep(max(0, left) + 1)
    wait("!document.querySelector('#activity-bar .activity-chip.paused')", "chip cleared", tries=200)
    desk.until(lambda: codex_q.exists() and codex_q.read_text().strip(), "hand-over", tries=100)
    lines = [json.loads(x) for x in codex_q.read_text().splitlines() if x.strip()]
    assert len(lines) == 1 and 'kept for later' in lines[0]['prompt'] and 'hello everyone' not in lines[0]['prompt'], lines
    desk.fill('#input', '@codex now')
    time.sleep(.3)
    assert js("document.querySelector('#paused-note').hidden")
    assert not js('__errors'), js('__errors')
    print('PASS usage limit: status line, composer and job notes, Ask instead, Members, kept, @all skip, restart, reset hand-over')
