"""Make the README pictures from the real app in a throwaway room with made-up people, agents and files.

No real chat, account, path or repository is read. Needs Chrome and ImageMagick (convert).
Usage:  .tools/desktop-qt/bin/python qa/readme_shots.py      (writes docs/images/)
"""
import base64
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "browser"))
from live_harness import LiveRoom  # noqa: E402

OUT = ROOT / "docs" / "images"
DIFF = "\n".join(["@@ -12,6 +12,9 @@ function showRecipe(recipe) {", "   const page = document.querySelector('#recipe');",
                  "   page.querySelector('h1').textContent = recipe.name;", "-  page.querySelector('p').textContent = recipe.steps;",
                  "+  for (const step of recipe.steps) {", "+    page.querySelector('ol').append(makeStep(step));", "+  }",
                  "+  page.querySelector('.time').textContent = recipe.minutes + ' min';", "   page.hidden = false;", " }"])
FILES = [("src/recipe.js", "modified", 4, 1), ("src/recipe.css", "modified", 18, 2), ("tests/recipe.test.js", "added", 31, 0)]
CHANGES = """
(() => {
  window.pywebview = {api: {choose_workspace_folder: async () => null}};
  const real = window.fetch, json = b => Promise.resolve(new Response(JSON.stringify(b), {headers: {'Content-Type': 'application/json'}}));
  window.fetch = (url, opts) => {
    const u = new URL(String(url), location.origin), path = u.searchParams.get('path');
    if (u.pathname === '/api/workspaces') return json({workspaces: [
      {id: '1', name: 'helloworldapp', linked: true, git: true, folder: 'helloworldapp', link_id: 'a'}, {id: '2', name: 'notes', linked: true, git: false, folder: 'notes', link_id: 'b'}]});
    if (u.pathname !== '/api/changes') return real(url, opts);
    if (u.searchParams.has('status')) return json({upstream: 'origin/main', staged: 0, unstaged: 3, conflicts: 0, ahead: 1, behind: 0, draft: 'Show recipe steps as a list'});
    return json(path ? {agent: 'claude', path, binary: false, truncated: false, diff: %s}
      : {agent: 'claude', folder: 'recipe-site', branch: 'recipe-steps', head: 'a1b2c3d', shared: false, truncated: false, files: %s});
  };
})();
""" % (json.dumps(DIFF), json.dumps([dict(path=p, status=s, additions=a, deletions=d, binary=False) for p, s, a, d in FILES]))


# Made-up agent activity, no welcome tour, and the room notice about approvals hidden.
AGENTS = """
(() => {
  localStorage.setItem('help_seen', '1');
  const real = window.fetch, t = () => Math.floor(Date.now() / 1000);
  const common = {permissions: 'workspace-write', permission_turn: 'first', preset: 'default', children: []};
  const rate = (mean, low, high, n) => ({mean, low, high, n});
  const profile = {kind: 'claude', model: 'Opus', capacity: 200000, first_seen: t() - 9 * 86400, channels: ['general', 'recipe-site'],
    active_share: {mean: 0.94, seconds: 30 * 3600}, reply5: rate(0.86, 0.68, 0.96, 14), reply30: rate(0.94, 0.8, 0.99, 14),
    at_once: rate(0.79, 0.58, 0.92, 12), noting: rate(0.83, 0.6, 0.95, 10), reported_share: rate(0.9, 0.72, 0.98, 12),
    rejections: rate(0.1, 0.02, 0.27, 9), slips: [['decision:12', 1.5], ['tool:this task works only in #…', 1]],
    kinds: {test: rate(0.91, 0.75, 0.98, 10), ui: rate(0.7, 0.45, 0.88, 6)}, latency: 95, reply_chars: 620,
    errors_per_100: {mean: 2.4, n: 210}, compactions: 6, compaction_every: 2700, corrections: 1.5};
  const worker = (id, title, model, state, minutes, more) => ({id, name: 'general-purpose ' + id.slice(0, 7), kind: 'general-purpose', title, model, state, started: t() - minutes * 60, updated: t() - 4, ...more});
  const workers = () => [
    worker('a49fe55c01', 'Recipe pages: check the phone layout', 'claude-opus-5-6', 'tool', 12, {activity: 'tool:command', doing: 'Run the layout tests', tools: 64, tokens: 82000}),
    worker('a0b47e3c02', 'Search box: find recipes by name', 'claude-sonnet-5', 'tool', 18, {activity: 'tool:edit', tools: 41, tokens: 57000}),
    worker('a1ae5e0c03', 'Check every photo link', 'claude-haiku-4-5', 'waiting', 25, {said: 'The link check is running over 412 pages.', tools: 9, tokens: 21000}),
    worker('a448477c04', 'Cooking time in minutes', 'claude-opus-5-6', 'idle', 31, {said: 'All 6 tests pass.', reported: true, updated: t() - 420, tools: 38, tokens: 49000})];
  window.fetch = (url, opts) => {
    const path = new URL(String(url), location.origin).pathname;
    if (path === '/api/overview/worker') return Promise.resolve(new Response(JSON.stringify({reported: false,
      said: 'The recipe page fits on a phone now. The photo is still too wide on small screens; I am fixing that next.',
      task: 'Open every recipe page at 360 px width. Nothing may be cut off. Fix what does not fit and add a test for it.'}), {headers: {'Content-Type': 'application/json'}}));
    if (path !== '/api/overview') return real(url, opts);
    return Promise.resolve(new Response(JSON.stringify({agents: [
      {...common, name: 'claude', provider: 'claude', label: 'Claude', state: window.__state || 'working', updated: t(), model: 'Opus', tokens: 46000, capacity: 200000, weekly_left: 72, choices: ['default'], profile, children: window.__workers ? workers() : []},
      {...common, name: 'codex', provider: 'codex', label: 'Codex', state: window.__state || 'tool', updated: t(), model: 'GPT', tokens: 31000, capacity: 200000, weekly_left: 64, choices: ['default', 'workspace-write', 'read-only']}]}), {headers: {'Content-Type': 'application/json'}}));
  };
})();
"""


class Shots:
    def __init__(self, room):
        self.room, self.frames, self.tmp = room, [], Path(tempfile.mkdtemp())

    def png(self, path):
        path.write_bytes(base64.b64decode(self.room.call("Page.captureScreenshot", format="png")["data"]))

    def still(self, name):
        time.sleep(.6)
        raw = self.tmp / "still.png"
        self.png(raw)
        subprocess.run(["convert", raw, "-strip", "-colors", "200", f"PNG8:{OUT / name}"], check=True)

    def frame(self, hold):
        """One picture of a moving image, shown for `hold` hundredths of a second."""
        path = self.tmp / f"{len(self.frames):03}.png"
        self.png(path)
        self.frames.append((path, hold))

    def movie(self, name):
        args = ["convert", "-loop", "0"]
        for path, hold in self.frames:
            args += ["-delay", str(hold), str(path)]
        subprocess.run([*args, "-resize", "900x", "+dither", "-colors", "96", "-layers", "Optimize", str(OUT / name)], check=True)
        self.frames = []


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with LiveRoom(1280, 800, desktop_picture=True) as room:
        for source in (AGENTS, CHANGES):
            room.call("Page.addScriptToEvaluateOnNewDocument", source=source)
        room.open_page()
        agents = {n: t for n, t in (room.register("claude"), room.register("codex"))}
        room.wait("document.querySelectorAll('#agent-status .status-pill').length >= 2", "agents")
        for name, token in agents.items():
            room.post(f"/api/heartbeat/{name}", {"active": True}, token)
        time.sleep(1.5)
        s = Shots(room)
        # Two made-up skills, so the left panel shows Skills under Sessions as it does in use.
        room.js("""(async () => { for (const [name, description, body] of [['recipe-style', 'How recipe pages look', 'Steps as a numbered list, time under the title.'], ['test-first', 'Write the test before the fix', 'Add a failing test, then fix.']])
          await fetch('/api/skills', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN}, body: JSON.stringify({name, description, body, all: true, channels: []})});
          await window.Skills?.load(); })()""")
        room.wait("/test-first/.test(document.querySelector('#side-skill')?.textContent || '')", "skills in the panel")

        def say(name, text, **extra):
            room.post("/api/send", {"sender": name, "text": text, "channel": "general", **extra}, agents[name])
            time.sleep(.7)

        def typed(text, step=9):
            for k in range(step, len(text) + step, step):
                room.js("(() => { const i = document.querySelector('#input'); i.focus(); i.value = %s; i.dispatchEvent(new Event('input', {bubbles: true})); document.querySelector('#mention-menu')?.classList.add('hidden'); })()" % json.dumps(text[:k]))
                s.frame(9)
            room.js("sendMessage()")
            time.sleep(.6)
            s.frame(90)

        typed("@claude @codex show each recipe step as a list, and add a cooking time")
        say("claude", "I'll do the page. @codex can you write the tests?")
        s.frame(150)
        say("codex", "On it. I'll check that **every step** shows and the time is right.")
        s.frame(150)
        say("claude", "The steps are in `src/recipe.js`. One question for you: where should the cooking time go?",
            choices=["Under the title", "Next to the photo"])
        s.frame(190)
        room.js("[...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'Under the title')?.click()")
        time.sleep(.8)
        s.frame(110)
        say("claude", "Done. The time now shows under the title.")
        s.frame(120)
        say("codex", "All 6 tests pass ✅")
        s.frame(320)
        s.movie("chat.gif")
        s.still("chat.png")
        room.js("Changes.toggle(true)")
        room.wait("document.querySelectorAll('.workspace').length === 2", "workspaces")
        s.still("workspaces.png")
        try:  # older layout: the files of a workspace in the same panel
            room.js("document.querySelector('.workspace button').click()")
            room.wait("document.querySelectorAll('.changes-file').length === 3", "files", 40)
            room.js("document.querySelector('.changes-file').click()")
            room.wait("document.querySelectorAll('.changes-line').length > 5", "diff", 40)
            s.still("changes.png")
        except AssertionError as e:
            print("changes.png kept as it was:", str(e)[:80])
        room.js("Changes.toggle(false); document.querySelectorAll('dialog[open]').forEach(d => d.close())")

        room.js("""(async () => { for (const [title, body] of [['Recipe steps as a list', 'Show each step on its own line.'], ['Add a search box', 'Find recipes by name.'], ['Check the phone layout', 'Make sure photos fit.']])
          await fetch('/api/jobs', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN}, body: JSON.stringify({title, body, channel: 'general'})}); })()""")
        time.sleep(.6)
        room.js("toggleJobsPanel()")
        s.still("jobs.png")
        room.js("toggleJobsPanel()")

        room.js("document.querySelector('#local-search-toggle').click()")
        time.sleep(.3)
        bar = "document.querySelector('#local-search .local-find:not([hidden]) .find-bar')"
        if room.js(f"!!{bar}"):  # the shared search bar (find-bar.js), when the room has the search engine
            room.js(f"(i => {{ i.value = 'time'; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})({bar}.querySelector('.fb-text'))")
            room.wait(f"!{bar}.hasAttribute('aria-busy') && /result/.test({bar}.querySelector('.fb-count').textContent) && !!{bar}.querySelector('mark')", "search results")
            room.js(f"{bar}.querySelector('.fb-filter-toggle').click(); {bar}.querySelector('.fb-text').focus()")
            time.sleep(.3)
        else:
            room.js("(() => { const f = document.querySelector('#local-search form'); f.elements.q.value = 'time'; f.requestSubmit(); })()")
        s.still("search.png")
        room.js("document.querySelector('#local-search').close()")

        room.js("document.querySelector('#overview-toggle').click()")
        s.still("agents.png")
        # The agent's Profile: what the app learned about it, used for its own context (made-up numbers).
        room.js("(d => { d.open = true; d.scrollIntoView({block: 'start'}); })(document.querySelector('.ov-agent[data-agent=claude] .ov-profile'))")
        s.still("agent-profile.png")
        room.js("document.querySelector('.ov-agent[data-agent=claude] .ov-profile').open = false")
        # The background agents of Claude, with the details of the first one open.
        room.js("window.__workers = true; window.AgentsPanel.refresh(true)")
        room.wait("document.querySelectorAll('.ov-worker').length === 4", "background agents")
        room.js("(d => { d.open = true; d.querySelector('.ov-worker').click(); })(document.querySelector('.ov-workers'))")
        room.wait("/360 px/.test(document.querySelector('.ov-worker-details')?.textContent || '')", "worker details")
        room.js("document.activeElement?.blur(); document.querySelector('.ov-workers').scrollIntoView({block: 'start'})")
        s.still("background-agents.png")
        room.js("window.__workers = false; window.AgentsPanel.refresh(true)")
        room.js("document.querySelector('#overview-toggle').click()")
        time.sleep(.3)

        # The shared search bar on the Rules page.
        room.js("""(async () => { const ask = body => fetch('/api/rules', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': SESSION_TOKEN}, body: JSON.stringify(body)}).then(r => r.json());
          for (const text of ['Run the tests before you say a job is done.', 'Keep recipe pages readable on a phone.', 'Ask before deleting a file.', 'Write the cooking time in minutes.']) {
            const made = await ask({action: 'propose', text, channel: 'general'}); await ask({action: 'activate', id: made.id}); } })()""")
        try:
            room.js("pageButton('rules-panel')")
            bar = "document.querySelector('#rules-panel .find-bar')"
            room.wait(f"!!{bar} && {bar}.checkVisibility()", "rules search bar", 60)
            room.js(f"(i => {{ i.value = 'test'; i.dispatchEvent(new Event('input', {{bubbles: true}})); }})({bar}.querySelector('.fb-text'))")
            room.wait(f"!{bar}.hasAttribute('aria-busy') && /\\d/.test({bar}.querySelector('.fb-count').textContent) && !!document.querySelector('#rules-panel mark')", "rules results", 60)
            s.still("rules-search.png")
        except AssertionError as e:
            print("rules-search.png not made:", room.js(f"{bar}?.querySelector('.fb-count')?.textContent"), room.js("document.querySelector('#rules-panel').innerText.slice(0, 300)"))
        room.js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); window.closePages?.()")
        time.sleep(.3)

        # All channels: every channel as a card with Open, Rename and Delete.
        room.js("for (const name of ['recipe-site', 'phone-layout', 'release-notes']) ws.send(JSON.stringify({type: 'channel_create', name}))")
        room.wait("channelList.length >= 4", "channels made")
        room.js("document.querySelectorAll('dialog[open]').forEach(d => d.close()); document.querySelector('#side-all-channels').click()")
        room.wait("document.querySelectorAll('#all-channels-page[open] .channel-card').length >= 4", "channel cards")
        room.js("document.activeElement?.blur()")
        s.still("all-channels.png")
        room.js("document.querySelector('#all-channels-page').close()")

        # The left panel folded to icons, with the numbers on them.
        room.js("document.querySelector('#side-rail-toggle').click()")
        room.wait("document.body.classList.contains('side-folded')", "panel folded")
        room.js("document.activeElement?.blur()")
        s.still("panel-folded.png")
        room.js("document.querySelector('#side-rail-toggle').click()")
    for p in sorted(OUT.iterdir()):
        print(f"{p.name}: {p.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
