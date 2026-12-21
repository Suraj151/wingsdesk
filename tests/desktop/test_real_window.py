"""The real app window on a hidden screen, used with mouse and keyboard. See real_window.py.

    .tools/desktop-qt/bin/python -B -m unittest discover -s tests/desktop -v
    WD_SHOTS=/some/folder ...    keeps the pictures to look at

Not part of `discover -s tests`: it takes some minutes and needs Xvnc, metacity and ImageMagick.
"""
import json
from pathlib import Path
import shutil
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from real_window import MENUS, Desk, missing, until

OPEN = "[...document.querySelectorAll('dialog[open]')].map(d => d.id).join()"
LACKING = missing()


@unittest.skipIf(LACKING, "needs " + LACKING)
class OnScreen(unittest.TestCase):
    size = 1800, 1100

    def setUp(self):
        self.desk = self.enterContext(Desk(*self.size))

    def tearDown(self):
        self.desk.shot(f"{self._testMethodName}-end")

    # --- small steps ---
    def send(self, text):
        d = self.desk
        d.click_page("#input")
        d.type(text)
        d.key("Return")
        until(f"the message {text!r} is kept", 10, lambda: any(m["text"] == text for m in d.messages()))

    def quit(self):
        d = self.desk
        d.menu("WingsDesk", "Quit WingsDesk…")
        # With no agent of this app working, nothing unsaved and no team hosted, Quit asks nothing (QUIT-STOPS-AGENTS).
        time.sleep(1.5)
        if "WingsDesk" in d.titles():
            self.say_yes("WingsDesk")
        until(lambda: f"everything has ended, left: {d.processes()}", 20, lambda: not d.processes())
        d.app.wait(timeout=5)

    def say_yes(self, title):
        """Cancel has the focus in these questions; the button before it goes on."""
        self.desk.dialog(title)
        time.sleep(.4)
        self.desk.key("Tab", "space")
        self.desk.closed(title)

    def restore_point(self):
        d = self.desk
        before = d.log().count("Restore point saved")
        until("a good start is kept", 60, lambda: d.log().count("Restore point saved") > before)

    def go_back(self):
        """In the repair window. The question, then the answer, then the app."""
        d = self.desk
        window = d.dialog("Repair WingsDesk", 30)
        time.sleep(.4)
        d.click(window.x + window.width - 67, window.y + window.height - 171)
        self.say_yes("Go back?")
        until("the app says what it did", 30, lambda: d.titles().count("Repair WingsDesk") == 2)
        time.sleep(.4)
        d.shot(self._testMethodName + "-went-back")
        d.key("Return")
        d.closed("Repair WingsDesk")


class RealWindow(OnScreen):
    def test_decision_cancel_picker_and_retry(self):
        d = self.desk
        (d.home / "Downloads").mkdir(exist_ok=True)
        d.start()
        self.send("Keep the cache")
        d.wait("!!document.querySelector('.save-decision')", "message actions")
        d.js("document.querySelector('.save-decision').focus()")
        d.key("Return")
        d.click_page("#save-decision [name=reason]")
        d.type("Avoid delays")
        d.key("Tab")
        d.type("Fetch again")
        d.click_page("#save-decision .review-main")
        d.dialog("Save file")
        time.sleep(.3)
        d.key("Escape")
        d.closed("Save file")
        self.assertEqual(d.js("[...document.querySelectorAll('#save-decision textarea')].map(t => t.value)"),
                         ["Keep the cache", "Avoid delays", "Fetch again"])
        self.assertFalse(list((d.home / "Downloads").glob("*.md")))
        d.click_page("#save-decision .review-main")
        d.dialog("Save file")
        time.sleep(.3)
        d.key("Return")
        d.closed("Save file")
        saved = until("Markdown saved", 10, lambda: next((d.home / "Downloads").glob("decision-*.md"), None))
        for text in ("Keep the cache", "Avoid delays", "Fetch again"):
            self.assertIn(text, saved.read_text())
        d.click_page("#save-decision .review-plain")
        d.wait("!document.querySelector('#save-decision')", "decision closed")

    def test_every_menu_entry(self):
        d = self.desk
        d.start()
        until("the first step is a button, not words for a browser", 5, lambda: "own window" not in d.js("document.body.innerText"))
        windows = {("WingsDesk", "Quick actions…"): "Quick actions", ("WingsDesk", "Start agent", "Codex…"): "Start an agent",
                   ("WingsDesk", "Start agent", "Claude…"): "Start an agent", ("WingsDesk", "Start agent", "Gemini…"): "Start an agent",
                   ("WingsDesk", "Accounts…"): "Accounts", ("WingsDesk", "Terminals…"): "Terminals",
                   ("WingsDesk", "New window…"): "Choose the project folder for the new window",
                   ("WingsDesk", "Tests and runs…"): "Tests and runs", ("WingsDesk", "Server", "Restart Server…"): "Restart Server?",
                   ("Help", "Repair WingsDesk…"): "Repair WingsDesk"}
        pages = {("WingsDesk", "Settings…"): ("settings-dialog", "Settings"), ("Help", "Keyboard shortcuts"): ("settings-dialog", "Ctrl+K"),
                 ("Help", "Check for updates…"): ("update-dialog", "Software update"), ("Help", "About WingsDesk"): ("about-dialog", "About WingsDesk")}
        others = {("WingsDesk", "Do Not Disturb"), ("WingsDesk", "Stop agent"), ("View", "Zoom in"), ("View", "Zoom out"),
                  ("View", "Actual size"), ("View", "Reload page"), ("Help", "Guide"), ("WingsDesk", "Quit WingsDesk…")}
        tried = {(way[0], way[1]) for way in [*windows, *pages, *others]}
        self.assertEqual(tried, {(menu, entry) for menu, (_, entries) in MENUS.items() for entry in entries if entry})

        for way, title in windows.items():
            with self.subTest(way):
                d.menu(*way)
                window = d.dialog(title)
                time.sleep(.3)
                d.shot("menu-" + "-".join(way).replace("…", "").replace(" ", "-"))
                self.assertGreaterEqual(min(window.x, window.y), 0)
                if title == "Terminals":  # Escape belongs to the agent in it
                    d.close(title)
                else:
                    d.key("Escape")
                    d.closed(title)
        for way, (name, words) in pages.items():
            with self.subTest(way):
                d.menu(*way)
                d.wait(f"{OPEN} === {name!r} && document.getElementById({name!r}).innerText.includes({words!r})", f"{way} opens")
                d.key("Escape")
                d.wait(f"{OPEN} === ''", f"{way} closes")
        with self.subTest("Guide"):
            d.menu("Help", "Guide")
            d.wait("document.getElementById('help-guide')?.innerText.includes('Guide')", "the guide opens")
            time.sleep(.3)
            d.shot("menu-Help-Guide")
            d.key("Escape")
            d.wait("!document.getElementById('help-guide')", "the guide closes")
        with self.subTest("zoom"):
            for entry, zoom in (("Zoom in", 1.1), ("Actual size", 1), ("Zoom out", .9), ("Actual size", 1)):
                d.menu("View", entry)
                d.wait(f"Math.abs(devicePixelRatio - {zoom}) < .01", entry)
        with self.subTest("stop agent"):
            shown = d.open_menu("WingsDesk")
            d.click(shown.x + 60, shown.y + 6 + 4 * 28 + 9 + 14)
            until("Stop agent says that there is none", 5, lambda: len(d.popups()) == 2 and d.popups()[-1].height == 40)
            d.key("Escape", "Escape")
            until("the menus close", 5, lambda: not d.popups())
        with self.subTest("do not disturb"):
            d.menu("WingsDesk", "Do Not Disturb")
            d.open_menu("WingsDesk")
            d.shot("menu-Do-Not-Disturb-ticked")
            d.key("Escape")
        d.js("window.before = true")
        d.menu("View", "Reload page")
        d.wait("!window.before", "the page is loaded again")
        d.ready()
        self.quit()

    def test_keys_and_messages(self):
        d = self.desk
        d.start()
        # The message box has the focus. Its web view would delete the rest of the line at Ctrl+K.
        d.click_page("#input")
        d.type("keep these words")
        d.key("Home", "Control_L+k")
        d.dialog("Quick actions")
        self.assertEqual(d.js("input.value"), "keep these words")
        d.type("settings")
        d.key("Return")
        d.closed("Quick actions")
        d.wait(f"{OPEN} === 'settings-dialog'", "the chosen action runs")
        d.key("Escape")
        d.wait(f"{OPEN} === ''", "settings close")
        d.key("Control_L+comma")
        d.wait(f"{OPEN} === 'settings-dialog'", "Ctrl+, opens the settings")
        d.key("Escape")
        d.wait(f"{OPEN} === ''", "settings close")
        for keys, zoom in (("Control_L+equal", 1.1), ("Control_L+minus", 1), ("Control_L+minus", .9), ("Control_L+0", 1)):
            d.click_page("#input")
            d.key(keys)
            d.wait(f"Math.abs(devicePixelRatio - {zoom}) < .01", keys)
        d.click_page("#input")
        d.key("End", "Return")
        until("Enter sends", 10, lambda: [m["text"] for m in d.messages()] == ["keep these words"])
        self.assertEqual(d.js("input.value"), "")

        d.click_page("#channel-sidebar-add")
        d.wait("!!document.getElementById('channel-add-menu')", "the menu for channels opens")
        d.click_page("#channel-add-menu .add-item")
        d.wait("document.activeElement.placeholder === 'channel-name'", "the name can be typed")
        d.type("second")
        d.key("Return")
        d.wait("activeChannel === 'second'", "the new channel is open")
        self.send("written in the second channel")
        d.click_page(".channel-sidebar-row[title='#general']")
        d.wait("activeChannel === 'general' && document.body.innerText.includes('keep these words')", "general is open again")
        self.send("back in general")
        self.assertEqual([(m["channel"], m["text"]) for m in d.messages() if m["sender"] == "user"], [
            ("general", "keep these words"), ("second", "written in the second channel"), ("general", "back in general")])

    def test_tray_second_start_quit_and_messages_stay(self):
        d = self.desk
        d.start()
        self.send("before the restart")
        d.js("window.same = true")

        def to_tray():
            window = d.main()
            d.click(window.x + window.width - 25, window.y + 27)
            until("the window hides", 5, lambda: not d.main())
            self.assertTrue(d.server())
        to_tray()
        second = d.launch()
        until("the window is back and active", 20, lambda: d.main() and d.screen.active() == d.main().number)
        self.assertEqual(second.wait(timeout=20), 0)
        self.assertTrue(d.js("window.same"), "the first window itself came back")
        to_tray()
        d.click(self.size[0] - 14, self.size[1] - 14)
        until("a click on the tray icon shows it", 10, d.main)
        d.click(self.size[0] - 14, self.size[1] - 14, 3)
        until("the tray menu opens", 5, d.popups)
        d.shot("tray-menu")
        d.key("Escape")
        self.send("it still works")

        self.quit()
        self.assertEqual(d.app.returncode, 0)
        self.assertIn("Stopping owned server", d.log())
        d.start()
        d.wait("['before the restart', 'it still works'].every(t => document.getElementById('messages').innerText.includes(t))", "the messages are there")

    def test_a_window_from_before_an_update_offers_a_restart(self):
        d = self.desk
        d.start()
        self.send("written in the old window")
        first, mark = d.app, d.data / ".desktop/running-code"
        self.assertTrue(mark.is_file())
        for answer in ("Escape", "Return"):
            mark.write_text("an older version", "utf-8")
            second = d.launch()
            until("the question opens", 30, lambda: [w for w in d.screen.windows() if not w.popup and w.title == "WingsDesk" and w.height < 400])
            d.shot("window-updated-" + answer.lower())
            time.sleep(.4)
            d.key(answer)
            if answer == "Escape":
                self.assertEqual(second.wait(timeout=20), 0)
                self.assertIsNone(first.poll(), "the open window stays")
        self.assertEqual(first.wait(timeout=60), 0)
        d.app = second
        d.forget_page()
        d.ready()
        d.wait("document.getElementById('messages').innerText.includes('written in the old window')", "the message is there")
        self.assertNotEqual(mark.read_text("utf-8"), "an older version")

    def test_the_pointer_follows_the_screens_scaling(self):
        if not shutil.which("xrdb") or not Path("/usr/share/icons/Yaru/cursors").is_dir():
            self.skipTest("needs xrdb and the Yaru pointers")
        d = self.desk
        d.screen.pointer_size(24)
        d.start()
        x, y = d.page_at()
        spot = d.js("(() => { const r = document.querySelector('.channel-sidebar-grip').getBoundingClientRect(), z = devicePixelRatio;"
                    " return [(r.left + r.width / 2) * z, (r.top + r.height / 2) * z]; })()")
        window = d.main()
        places = {"the divider": (x + spot[0], y + spot[1]), "the message field": None, "the bar": (window.x + window.width // 2, window.y + 20)}
        field = d.js("(() => { const r = document.querySelector('#input').getBoundingClientRect(), z = devicePixelRatio;"
                     " return [(r.left + r.width / 2) * z, (r.top + r.height / 2) * z]; })()")
        places["the message field"] = x + field[0], y + field[1]

        def widths():
            found = {}
            for name, (at_x, at_y) in places.items():
                d.screen.move(at_x - 1, at_y)
                d.screen.move(at_x, at_y)
                time.sleep(.3)
                found[name] = d.screen.pointer()
            return found
        small = widths()
        for _ in range(3):
            d.screen.pointer_size(48)
            time.sleep(.5)
            large = widths()
            for name in places:
                self.assertGreaterEqual(large[name], small[name] * 1.6, f"{name}: {small} then {large}")
            d.screen.pointer_size(24)
            time.sleep(.5)
            self.assertEqual(widths(), small)
        self.assertNotIn("Using Qt cursors", (d.tmp / "app.log").read_text() + d.log())
        self.quit()

    def test_the_window_keeps_its_size(self):
        """Asking, the tray and a second start bring the window to the front. It must not shrink or move."""
        d = self.desk
        d.start()
        place = lambda: (lambda w: w and (w.x, w.y, w.width, w.height))(d.main())

        def same(before, what):
            time.sleep(.7)
            self.assertEqual(place(), before, what)

        def ask(before, what):
            d.menu("Help", "Repair WingsDesk…")
            d.dialog("Repair WingsDesk")
            same(before, what + ", while asking")
            d.key("Escape")
            d.closed("Repair WingsDesk")
            same(before, what + ", after Cancel")
        normal = place()
        ask(normal, "a normal window")
        w = d.main()
        d.click(w.x + w.width - 65, w.y + 27)  # the maximize button
        until("it fills the screen", 5, lambda: place() != normal)
        time.sleep(.5)
        large = place()
        self.assertGreater(large[2], normal[2])
        ask(large, "a maximized window")
        self.assertEqual(d.launch().wait(timeout=20), 0)
        same(large, "a second start")
        w = d.main()
        d.click(w.x + w.width - 25, w.y + 27)  # to the tray
        until("the window hides", 5, lambda: not d.main())
        d.click(self.size[0] - 14, self.size[1] - 14)
        until("the tray shows it", 10, d.main)
        same(large, "back from the tray")

    def test_a_chosen_folder_shows_its_whole_path(self):
        """A new workspace: the app's own folder window, then the form says which folder it is, before Create."""
        d = self.desk
        folders = [d.tmp / "projects/shop", d.tmp / "old projects/shop"]  # the same name twice: only the path tells
        for f in folders:
            f.mkdir(parents=True)
        d.start()
        d.click_page("[aria-label='New workspace']")
        d.wait("!!document.querySelector('.workspace-new #workspace-name')", "the form")
        picked = "document.querySelector('.workspace-picked').textContent"

        def choose(path, key):
            d.click_page(".workspace-new .workspace-row button")
            d.dialog("Choose the project folder")
            time.sleep(.5)
            if path:
                d.key("Control_L+a")
                d.type(str(path))
                time.sleep(.3)
            d.key(key)
            d.closed("Choose the project folder")
        choose(None, "Escape")
        self.assertEqual(d.js(picked), "No folder chosen")
        for f in folders:
            choose(f, "Return")
            d.wait(f"{picked} === {str(f)!r}", "the whole path")
            d.shot("folder-" + f.parent.name.replace(" ", "-"))
        choose(None, "Escape")
        self.assertEqual(d.js(picked), str(folders[1]), "Cancel keeps the folder")
        d.click_page("#workspace-name")
        d.type("shop")
        d.click_page(".workspace-new button[type=submit]")
        d.wait(f"document.querySelector('.workspace-local-path')?.textContent === {str(folders[1])!r}", "the card names it too")

    def test_broken_files(self):
        d = self.desk
        d.start()
        self.send("stays")
        made = d.js("fetch('/api/jobs', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Session-Token': window.__SESSION_TOKEN__},"
                    " body: JSON.stringify({title: 'Kept job', type: 'job', channel: 'general', created_by: 'user'})}).then(r => r.status)")
        self.assertEqual(made, 200)
        self.restore_point()
        self.quit()
        with self.subTest("config.toml"):
            good = d.config.read_bytes()
            d.config.write_text("[server\nport = oops")
            d.app = d.launch()
            d.dialog("Repair WingsDesk", 30)
            d.shot("broken-config")
            self.assertIsNone(d.main())
            self.go_back()
            d.ready()
            self.assertEqual(d.config.read_bytes(), good)
            d.wait("document.body.innerText.includes('stays')", "the messages are there")
            self.quit()
        with self.subTest("jobs.json"):
            jobs = d.data / "jobs.json"
            good = jobs.read_bytes()
            jobs.write_bytes(good[:20])
            d.start()
            d.wait("document.body.innerText.includes('Could not load jobs')", "the app says that it can't read the jobs")
            d.menu("Help", "Repair WingsDesk…")
            self.go_back()
            d.ready()
            d.wait("document.getElementById('app').innerText.includes('Kept job')", "the job is back")
            self.assertIn(b"Kept job", jobs.read_bytes())

    def test_server_dies(self):
        d = self.desk
        d.start()
        self.send("before")
        d.click_page("#input")
        d.type("not sent yet")
        first = d.server()
        d.kill(first)
        d.wait("document.body.innerText.includes('Connection lost')", "the page says that the connection is lost", 5)
        until("the app starts its server again", 20, lambda: d.server() not in (None, first))
        d.wait("!document.body.innerText.includes('Connection lost')", "the page is connected again", 20)
        d.ready()
        self.assertEqual(d.js("input.value"), "not sent yet")
        d.click_page("#input")
        d.key("End", "Return")
        until("sending works again", 10, lambda: d.messages()[-1]["text"] == "not sent yet")
        # A server that dies again at once is left alone. The menu starts it, without a terminal.
        d.kill(d.server())
        until("the app gives up", 10, lambda: "so it stays stopped" in d.log())
        self.assertIsNone(d.server())
        d.menu("WingsDesk", "Server", "Restart Server…")
        self.say_yes("Restart Server?")
        until("the server runs", 30, d.server)
        d.wait("!document.body.innerText.includes('Connection lost')", "the page is connected", 20)
        d.ready()
        self.send("after")
        self.quit()

    def start_codex(self):
        d = self.desk
        if not d.tmux:
            self.skipTest("needs tmux")
        d.start()
        d.menu("WingsDesk", "Start agent", "Codex…")
        window = d.dialog("Start an agent")
        time.sleep(.4)
        d.shot("agent-start")
        d.click(window.x + window.width - 326, window.y + window.height - 27)
        d.closed("Start an agent")
        until("the stand-in runs", 30, (d.agent / "codex.starts").exists)

    def test_agent_in_the_background(self):
        d = self.desk
        (d.agent / "codex.screen").write_text("Welcome\n\n› Ask Codex to do anything\n\n  100% context left")
        self.start_codex()
        pill = "document.querySelector('#agent-status .status-pill')"
        d.wait(f"!!{pill}", "the agent is in the chat", 30)
        time.sleep(15)
        self.assertFalse((d.folder / "terminal.log").exists() or (d.agent / "terminal.log").exists(), "no window of its own")
        self.assertNotIn("Terminals", d.titles())
        # The top-bar tags are gone: Open terminal is in the agent's own window (Agents).
        d.js("AgentsPanel.focus('codex')")
        entry = ".ov-agent[data-agent=codex] .ov-actions .review-plain"
        d.wait(f"!!document.querySelector('{entry}')", "the agent's window has the entry")
        time.sleep(.5)
        d.shot("agent-menu")
        d.click_page(entry)
        d.dialog("Terminals")
        time.sleep(2)
        d.shot("agent-menu-terminal")
        d.close("Terminals")
        self.assertEqual(len((d.agent / "codex.starts").read_text().splitlines()), 1, "closing the view leaves the agent running")

    def test_agent_that_needs_the_owner_first(self):
        d = self.desk
        (d.agent / "codex.screen").write_text("Welcome to Codex\n\n  Sign in to use it\n\n› 1. Sign in with ChatGPT\n  2. Use an API key\n\n  Press enter to continue")
        self.start_codex()
        d.dialog("Terminals", 40)
        time.sleep(2)
        d.shot("agent-sign-in")
        d.type("1")
        d.key("Return")
        until("the answer reaches the agent", 10, (d.agent / "codex.typed").exists)

    def test_agent(self):
        d = self.desk
        if not d.tmux:
            self.skipTest("needs tmux")
        d.start()
        d.menu("WingsDesk", "Start agent", "Codex…")
        window = d.dialog("Start an agent")
        time.sleep(.4)
        d.click(window.x + window.width - 326, window.y + window.height - 27)
        d.closed("Start an agent")
        until("the stand-in runs", 30, (d.agent / "codex.starts").exists)
        shown, box = d.agent / "codex.screen", "document.getElementById('terminal-questions')"
        shown.write_text("Update the settings file?\n\nContinue? [y/n] ")
        d.wait(f"!{box}.hidden && {box}.innerText.includes('Codex needs your answer')", "the question is in the chat", 30)
        d.shot("agent-question")
        d.click_page("#terminal-questions button")
        d.dialog("Terminals")
        time.sleep(2)
        d.shot("agent-terminal")
        d.type("y")
        d.key("Return")
        until("the answer reaches the agent", 10, lambda: (d.agent / "codex.typed").exists())
        self.assertEqual((d.agent / "codex.typed").read_text(), "y\n")
        d.close("Terminals")
        shown.write_text("■ failed to load the project: config.toml line 23\n\n› Ask Codex to do anything")
        d.wait(f"{box}.innerText.includes('Codex stopped with an error: failed to load the project: config.toml line 23')", "the error is in the chat", 30)
        d.shot("agent-error")
        shown.write_text("ready")
        d.wait(f"{box}.hidden", "a solved error goes away", 30)
        (d.agent / "codex.crash").touch()
        d.wait("document.getElementById('messages').innerText.includes('Codex closed twice right after it started')", "the crash is in the chat", 60)
        d.wait("Recipients.running().length === 0 && document.getElementById('recipients-note').hidden", "nobody answers now, and the message still goes to everyone", 30)


class Sizes(OnScreen):
    """Nothing lies outside the window or the screen."""

    def look(self, name):
        d = self.desk
        d.shot(f"{name}-chat")
        write = lambda text: d.js("(i => { i.value = %s; i.dispatchEvent(new Event('input', {bubbles: true})); })(document.querySelector('#input'))" % json.dumps(text))
        write("@codex hello")  # nobody by this name is running, so the note beside Send is there too
        d.wait("document.querySelector('#recipients-note').checkVisibility()", "the note that Codex isn't running", 10)
        cut = d.js("""['#input', '#send', '#channel-sidebar-add', '#settings-toggle', '#recipients-note', '#messages'].filter(s => {
            const r = document.querySelector(s).getBoundingClientRect();
            return !r.width || r.left < 0 || r.top < 0 || r.right > innerWidth + 1 || r.bottom > innerHeight + 1; })""")
        self.assertEqual(cut, [])
        self.assertLessEqual(d.js("document.documentElement.scrollWidth - innerWidth"), 0)
        write("")
        main = d.main()
        self.assertEqual((main.x, main.y, main.width, main.height), (0, 0, *self.size))
        for way, title in ((("WingsDesk", "Quick actions…"), "Quick actions"), (("WingsDesk", "Accounts…"), "Accounts"),
                           (("WingsDesk", "Start agent", "Codex…"), "Start an agent"), (("WingsDesk", "Tests and runs…"), "Tests and runs"),
                           (("WingsDesk", "New window…"), "Choose the project folder for the new window"),
                           (("Help", "Repair WingsDesk…"), "Repair WingsDesk")):
            d.menu(*way)
            w = d.dialog(title)
            time.sleep(.4)
            d.shot(f"{name}-{title.replace(' ', '-')}")
            self.assertTrue(w.x >= 0 and w.y >= 0 and w.x + w.width <= self.size[0] and w.y + w.height <= self.size[1], w)
            d.key("Escape")
            d.closed(title)
        d.menu("WingsDesk", "Settings…")
        d.wait(f"{OPEN} === 'settings-dialog'", "settings open")
        time.sleep(.4)
        d.shot(f"{name}-settings")
        self.assertTrue(d.js("(r => r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight)"
                             "(document.getElementById('settings-dialog').getBoundingClientRect())"))
        d.key("Escape")


class Small(Sizes):
    size = 1024, 600

    def test_small(self):
        self.desk.start()
        self.look("small")


class Large(Sizes):
    size = 1920, 1080

    def test_large(self):
        d = self.desk
        d.start()
        window = d.main()
        d.click(window.x + window.width - 65, window.y + 27)  # Maximize
        until("the window fills the screen", 10, lambda: d.main() and d.main().width == 1920)
        time.sleep(.5)
        self.look("large")


if __name__ == "__main__":
    unittest.main()
