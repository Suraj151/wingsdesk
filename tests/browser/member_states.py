"""Another member's agent shows the same status as it does to its owner, whatever that member allows us to do with it.

Two real installations: Maya hosts #launch with claude, Ben brings codex. What the programs report is set by this test
(a file beside each server's data, in the place of a real terminal), everything after that is the real way: overview,
usage pause, sharing in both directions and both pages. Nobody gives anybody a permission first.
Run: ../../.tools/desktop-qt/bin/python member_states.py [--shots FOLDER] [--old FOLDER] [--old-host FOLDER]
--old, --old-host: Ben or Maya runs the WingsDesk in that folder, from before these states.
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import live_harness
from live_harness import ROOT, LiveRoom
from system_rooms import begin

SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
OLD = {who: sys.argv[sys.argv.index(flag) + 1] for who, flag in (("ben", "--old"), ("maya", "--old-host")) if flag in sys.argv}
STAND_IN = """import json, os, runpy, sys
sys.path.insert(0, os.getcwd())
from wingsdesk.agents import overview
real = overview.collect
def collect(cfg, instances, status):
    rows = real(cfg, instances, status)
    try:
        with open(os.path.join(cfg["server"]["data_dir"], "said.json"), encoding="utf-8") as f: said = json.load(f)
    except OSError: said = {}
    for row in rows["agents"]:
        if row["state"] != "offline": row.update(said.get(row["name"], {"state": "idle"}))
    return rows
overview.collect = collect
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
# Everything a program may report beside its state. None of it may reach another member.
PRIVATE = dict(approval="Run marker-secret.sh?", tool="Bash marker-secret", error="marker-secret failed", model="marker-secret-model",
               account="marker-secret@example.com", permissions="marker-secret", cwd="/home/marker-secret", lines="marker-secret")
CHIP = "document.querySelector('#activity-bar .activity-chip[data-agent=\"%s\"]')"
DOT = "document.querySelector('#members-faces .agent-dot[data-agent=\"%s\"]')"


def check(name, ok, detail=""):
    assert ok, f"{name}: {detail}"
    print("ok:", name, flush=True)


def shot(page, name):
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        time.sleep(.3)
        (SHOTS / f"member-states-{name}.png").write_bytes(base64.b64decode(page.call("Page.captureScreenshot", format="png")["data"]))


def say(room, name, **row):
    """What the program of this agent reports from now on."""
    path = room.tmp / "data" / "said.json"
    fresh = path.with_suffix(".new")
    fresh.write_text(json.dumps({name: {**PRIVATE, **row}}), encoding="utf-8")
    os.replace(fresh, path)


def until_text(page, when):
    return page.js(f"UsagePause.words({{until: {when}}})")


def main():
    script = Path(tempfile.mkstemp(suffix=".py")[1])
    script.write_text(STAND_IN)
    run, rooms = subprocess.Popen, []  # the data folders, Maya's first

    def start(command, **more):
        if "run.py" in command:
            at = command.index("run.py")
            folder = command[command.index("--data-dir") + 1]
            command = [*command[:at], str(script), *command[at:]]
            if folder not in rooms:
                rooms.append(folder)
            more["cwd"] = OLD.get(("maya", "ben")[rooms.index(folder)], ROOT)
        return run(command, **more)
    live_harness.subprocess.Popen = start
    try:
        with LiveRoom() as maya, LiveRoom() as ben:
            both(maya, ben)
    finally:
        live_harness.subprocess.Popen = run
        script.unlink()
    print("member_states: all passed")


def both(maya, ben):
    begin(maya, {"ben": ben})
    ben.js("document.querySelector('#members-btn').click()")
    ben.wait("!!document.querySelector('#members-dialog .add-agent')", "ben's codex is not here yet", 400)
    ben.js("document.querySelector('#members-dialog .add-agent').click(); document.querySelector('#ask-once .review-main').click()")
    ben.wait("!!document.querySelector('#members-dialog [data-manage=codex]')", "ben brought codex", 400)
    ben.js("document.querySelector('#members-dialog').close()")
    for page in (maya, ben):
        page.js("window.__live = []; ws.addEventListener('message', e => { if (e.data.includes('channel_live')) __live.push(e.data); })")
        page.wait("!document.querySelector('.toast')", "notices are gone", 600)
    if OLD:
        return older(maya, ben)
    ways = ((ben, "codex", maya, "ben/codex"), (maya, "claude", ben, "maya/claude"))
    for home, name, away, tag in ways:
        who = f"{tag} at {'maya' if away is maya else 'ben'}"
        away.wait(f"Shared.offers().some(a => a.tag === '{tag}' && a.online)", who + " is there", 600)
        check(who + ": nothing is allowed yet", away.js(f"Shared.offers().find(a => a.tag === '{tag}').state") == "none")
        text = f"Activity.memberText('{tag}')"
        chip, dot = CHIP % tag, DOT % tag

        def shows(words, colour, on_line, **row):
            say(home, name, **row)
            away.wait(f"{text} === {json.dumps(words)}", f"{who}: {words}, but it says " + str(away.js(text)), 400)
            away.js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(1))))")
            seen = away.js(f"({{dot: {dot}?.dataset.state, title: {dot}?.parentElement.title, chip: {chip}?.querySelector('.activity-what').textContent || ''}})")
            check(f"{who}: {words}", seen == dict(dot=colour, title=f"{tag} · {words}", chip=words if on_line else ""), seen)
            return seen

        shows("Ready", "idle", False, state="idle")
        shows("Working", "working", False, state="tool")
        for words, colour, row in (("Sign-in needed", "problem", dict(state="signin")), ("Billing problem", "problem", dict(state="billing")),
                                   ("Stopped with an error", "problem", dict(state="failed")), ("Context full", "problem", dict(state="context_full")),
                                   ("Waiting for its owner’s approval", "waiting", dict(state="approval")),
                                   ("Waiting for its owner’s answer", "waiting", dict(state="question")),
                                   ("No recent signal", "idle", dict(state="unknown"))):
            shows(words, colour, colour != "idle", **row)
        reset = time.time() + 25
        say(home, name, state="limited", limit_reset=reset)
        away.wait(f"{chip}?.classList.contains('paused')", who + " is paused", 400)
        paused = until_text(away, reset)
        check(who + " says until when", "Paused until " in paused and away.js(text) == paused, away.js(text))
        home.wait(f"UsagePause.text('{name}') !== ''", "its owner sees it", 400)
        check(who + ": the same sentence as for its owner", home.js(f"UsagePause.text('{name}')") == paused)
        check(who + ": a red dot, as its owner has", away.js(f"{dot}.dataset.state") == "problem" and home.js(f"agentStateOf('{name}')") == "problem")
        check(who + ": no word about 'you'", "need you" not in away.js("document.querySelector('#activity-bar').innerText"))

        # Members: the sentence beside its name, drawn again in place, without a second one from an own agent of that name.
        away.js("document.querySelector('#members-btn').click()")
        line = f"document.querySelector('#members-dialog .member-state[data-member-agent=\"{tag}\"]')"
        away.wait(f"{line}?.textContent === {json.dumps(paused)}", who + " in Members")
        shot(away, f"members-{name}")
        away.js("document.querySelector('#members-dialog').close()")

        # The @ list: its picture has the dot and the words.
        away.js("(i => { i.value = '@'; i.focus(); i.setSelectionRange(1, 1); i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('#input'))")
        item = f"document.querySelector('#mention-menu .mention-item[data-name=\"{tag}\"]')"
        if away.js(f"!!{item}"):  # only agents one may ask are in the list
            check(who + " in the @ list", away.js(f"{item}.querySelector('.agent-dot').dataset.state") == "problem")
        away.js("(i => { i.value = ''; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('#input'))")

        say(home, name, state="idle")
        check(who + ": the pause goes on after its program is silent", away.js(text) == paused)
        away.wait(f"{text} === 'Ready' && !{chip}", who + " is ready again at the reset time, by itself", 800)

    permitted(maya, ben)
    gone(maya, ben)
    for page in (maya, ben):
        raw = page.js("__live.join('\\n')")
        check("no private word of the other computer in any event", "waiting:" in raw and "marker-secret" not in raw and '"held"' not in raw, raw[-300:])


def fill(page, text):
    page.js(f"(i => {{ i.value = {json.dumps(text)}; i.focus(); i.setSelectionRange(999, 999); i.dispatchEvent(new Event('input', {{bubbles: true}})); }})(document.querySelector('#input'))")


def asked(page, tag):
    """In the line below the newest message and among the faces: what this page says about that agent."""
    return page.js(f"({{chip: {CHIP % tag}?.querySelector('.activity-what').textContent || '', title: {CHIP % tag}?.title || '', text: window.Activity.memberText?.('{tag}')}})")


def permitted(maya, ben):
    """Maya may ask ben/codex now: the note under the message field, for her own codex and for Ben's."""
    maya.js("document.querySelector('#members-btn').click(); [...document.querySelectorAll('#members-dialog button')].find(b => b.textContent === 'Ask to use').click()")
    ben.wait("document.querySelector('#agent-requests .accept')?.checkVisibility()", "ben is asked", 600)
    ben.js("document.querySelector('#agent-requests .accept').click()")
    maya.wait("Shared.offers().some(a => a.tag === 'ben/codex' && a.state === 'allowed')", "maya may ask it", 600)
    maya.js("document.querySelector('#members-dialog').close()")
    say(ben, "codex", state="limited", limit_reset=time.time() + 7200)
    note = "document.querySelector('#paused-note')"
    fill(maya, "@ben/codex look at this")
    maya.wait(f"!{note}.hidden && {note}.innerText.includes('@ben/codex · Usage limit reached · Paused until ')", "the note names ben's codex", 400)
    shot(maya, "note")
    fill(maya, "@claude look at this")
    maya.wait(f"{note}.hidden", "no note for the own agent")
    fill(maya, "@")
    maya.wait("document.querySelector('#mention-menu .mention-item[data-name=\"ben/codex\"] .agent-dot')?.dataset.state === 'problem'", "the @ list has the dot")
    title = maya.js("document.querySelector('#mention-menu .mention-item[data-name=\"ben/codex\"] .avatar-wrap').title")
    check("and the words", title.startswith("ben/codex · Usage limit reached · Paused until "), title)
    shot(maya, "list")
    fill(maya, "")
    say(ben, "codex", state="idle")
    # Ben asks his own agent here: the kind of its work is told, in the words Ben reads.
    fill(ben, "@codex go")
    ben.js("void sendMessage()")
    say(ben, "codex", state="tool", tool="Bash")
    for page, tag in ((ben, "codex"), (maya, "ben/codex")):
        page.wait(f"{CHIP % tag}?.querySelector('.activity-what').textContent === 'Running a command'", "the kind of work on both computers", 400)
    say(ben, "codex", state="limited", limit_reset=time.time() + 7200)
    maya.wait(f"{CHIP % 'ben/codex'}?.innerText.includes('Usage limit reached · Paused until ')", "then its limit, in the same chip", 400)
    check("one chip, not two", maya.js("document.querySelectorAll('#activity-bar .activity-chip').length") == 1)


def gone(maya, ben):
    """The computer that tells us is away: no old status stays, and none is made up."""
    say(maya, "claude", state="signin")
    ben.wait("Activity.memberText('maya/claude') === 'Sign-in needed'", "ben sees maya's agent", 400)
    maya.restart_server(between=lambda: ben.wait(f"Activity.memberText('maya/claude') === 'No recent signal' && !{CHIP % 'maya/claude'}", "maya is away: nothing known", 800))
    maya.open_page()
    maya.js("switchChannel('launch'); window.__live = []; ws.addEventListener('message', e => { if (e.data.includes('channel_live')) __live.push(e.data); })")
    ben.wait("Activity.memberText('maya/claude') === 'Sign-in needed'", "maya is back", 1200)
    maya.wait("Activity.memberText('ben/codex').startsWith('Usage limit reached · Paused until ')", "maya knows ben's agent again without a change there", 1200)
    shot(maya, "after-restart")
    ben.server.terminate()
    maya.wait(f"Activity.memberText('ben/codex') === 'Offline' && !{CHIP % 'ben/codex'} && {DOT % 'ben/codex'}.dataset.state === 'idle'", "ben's computer is off", 1200)


def older(maya, ben):
    """One of both has a WingsDesk from before these states: it says 'waiting' for everything that stops an agent."""
    new, tag, home, name = (maya, "ben/codex", ben, "codex") if "ben" in OLD else (ben, "maya/claude", maya, "claude")
    new.wait(f"Activity.memberText('{tag}') === 'Online'", "online, and not 'Ready', which nobody said", 600)
    say(home, name, state="signin")
    time.sleep(6)
    check("without work here an older one tells nothing", asked(new, tag) == dict(chip="", title="", text="Online"), asked(new, tag))
    fill(home, f"@{name} go")
    home.js("void sendMessage()")
    new.wait(f"{CHIP % tag}?.querySelector('.activity-what').textContent === 'On hold'", "held up, in the one word that is true", 400)
    say(home, name, state="limited", limit_reset=time.time() + 7200)
    time.sleep(6)
    new.wait(f"{CHIP % tag}?.querySelector('.activity-what').textContent === 'On hold'", "on hold: true for a limit, a question and an error", 400)
    check("and why no more is known", "older WingsDesk" in asked(new, tag)["title"], asked(new, tag))
    shot(new, "older")
    # The other way: the older one gets what it always got.
    old, mine, own = (ben, "maya/claude", "claude") if "ben" in OLD else (maya, "ben/codex", "codex")
    say(new, own, state="signin")
    time.sleep(5)
    check("the older page shows no new row", old.js(f"!{CHIP % mine}"))
    fill(new, f"@{own} go")
    new.js("void sendMessage()")
    old.wait(f"{CHIP % mine}?.querySelector('.activity-what').textContent === 'Waiting for its owner'", "the older page says what it always said", 400)


if __name__ == "__main__":
    main()
