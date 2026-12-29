"""Unit tests for desktop_ui (no GUI: fake window, fake tray, fake HTTP)."""
import io
import json
import os
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from wingsdesk.desktop import ui as du

URL = "http://127.0.0.1:8300/?desktop=1"
PAGE = b'<script>window.__SESSION_TOKEN__="0123456789abcdef0123456789abcdef";</script>'


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeServer:
    def __init__(self, rows, tokens=None):
        self.rows = rows
        self.calls = []
        self.fail_overview_once = False
        self.down = False

    def __call__(self, req, timeout=None):
        self.calls.append((req.full_url, dict(req.header_items())))
        if self.down:
            raise urllib.error.URLError("refused")
        if req.full_url.endswith("/"):
            return _Resp(PAGE)
        if req.full_url.endswith("/api/overview"):
            if req.get_header("X-session-token") != "0123456789abcdef0123456789abcdef":
                raise urllib.error.HTTPError(req.full_url, 403, "no", {}, None)
            if self.fail_overview_once:
                self.fail_overview_once = False
                raise urllib.error.HTTPError(req.full_url, 403, "restart", {}, None)
            return _Resp(json.dumps({"agents": self.rows}).encode())
        raise AssertionError(req.full_url)


class Events:
    def __init__(self):
        self.closing = Hook()


class Hook:
    def __init__(self):
        self.fns = []

    def __iadd__(self, fn):
        self.fns.append(fn)
        return self

    def fire(self):
        return [fn() for fn in self.fns]


class FakeWindow:
    def __init__(self, title, url, js_api=None, **kw):
        self.title, self.url, self.api, self.kw = title, url, js_api, kw
        self.events = Events()
        self.hidden = self.destroyed = False
        self.confirm_answer = True
        self.current = url

    def get_current_url(self):
        return self.current

    def hide(self):
        self.hidden = True

    def show(self):
        self.hidden = False

    def restore(self):
        pass

    def destroy(self):
        self.destroyed = True
        self.events.closing.fire()

    def set_title(self, t):
        self.title = t

    def create_confirmation_dialog(self, title, message):
        self.last_dialog = message
        return self.confirm_answer


class FakeTray:
    def __init__(self, ui, icon, available=True):
        self.available = available
        self.updates = []
        self.hidden = False

    def update(self, snap, messages):
        self.updates.append((snap, messages))

    def hide(self):
        self.hidden = True


ROWS = [
    {"name": "claude", "label": "Claude", "state": "working", "model": "claude-opus-5-5",
     "approval": "Review the requested action", "tool": "Bash", "tokens": 5},
    {"name": "codex", "label": "Codex Astra", "state": "idle", "model": "gpt-6.3-astra"},
]


def make(rows=ROWS, tray=True):
    server = FakeServer([dict(r) for r in rows])
    ui = du.DesktopUi(FakeWindow, URL, Path("/tmp"), client=du.OverviewClient(URL, opener=server),
                      tray_factory=(lambda ui, icon: FakeTray(ui, icon, available=tray)))
    ui.start = lambda: setattr(ui, "tray", ui._tray_factory(ui, ui._icon))  # no poll thread
    ui.start()
    return ui, server


class ParseTests(unittest.TestCase):
    def test_keeps_only_safe_fields(self):
        snap = du.parse_overview({"agents": ROWS})
        self.assertEqual([(a.name, a.state, a.model) for a in snap.agents],
                         [("claude", "working", "claude-opus-5-5"), ("codex", "idle", "gpt-6.3-astra")])
        self.assertFalse(hasattr(snap.agents[0], "approval"))

    def test_rejects_bad_names_states_models(self):
        snap = du.parse_overview({"agents": [
            {"name": "../x", "state": "working"},
            {"name": "ok", "state": "<script>", "model": "a b; rm -rf"},
            "junk", None]})
        self.assertEqual([(a.name, a.state, a.model) for a in snap.agents], [("ok", "unknown", "")])

    def test_all_overview_states_survive(self):
        for state in ("working", "active", "tool", "busy", "idle", "approval", "offline"):
            snap = du.parse_overview({"agents": [{"name": "a", "state": state}]})
            self.assertEqual(snap.agents[0].state, state)
        snap = du.parse_overview({"agents": [{"name": "a", "state": "tool"}, {"name": "b", "state": "active"},
                                             {"name": "c", "state": "idle"}]})
        self.assertEqual([a.name for a in snap.active], ["a", "b"])

    def test_garbage_payload(self):
        self.assertEqual(du.parse_overview(None).agents, [])
        self.assertEqual(du.parse_overview({"agents": "x"}).agents, [])


class ClientTests(unittest.TestCase):
    def test_reads_token_then_overview(self):
        ui, server = make()
        snap = ui.client.snapshot()
        self.assertTrue(snap.ok)
        self.assertEqual(len(snap.agents), 2)
        self.assertTrue(server.calls[0][0].endswith("/"))

    def test_refreshes_token_after_server_restart(self):
        ui, server = make()
        ui.client.snapshot()
        server.fail_overview_once = True
        self.assertTrue(ui.client.snapshot().ok)

    def test_server_down_is_not_ok(self):
        ui, server = make()
        server.down = True
        self.assertFalse(ui.client.snapshot().ok)

    def test_default_opener_has_no_proxy_and_no_redirects(self):
        import urllib.request
        handlers = du._SAFE_OPENER.handlers
        self.assertTrue(any(isinstance(h, du._NoRedirect) for h in handlers))
        proxy = [h for h in handlers if isinstance(h, urllib.request.ProxyHandler)]
        self.assertTrue(all(not h.proxies for h in proxy))  # empty ProxyHandler replaces the env-proxy default
        self.assertIsNone(du._NoRedirect().redirect_request(None, None, 302, "", {}, "http://evil/"))

    def test_refuses_remote_server(self):
        for bad in ("http://example.com:8300/", "https://127.0.0.1:8300/", "file:///etc/passwd"):
            with self.assertRaises(ValueError):
                du.OverviewClient(bad)
            with self.assertRaises(ValueError):
                du.DesktopUi(FakeWindow, bad, Path("/tmp"))


class NotifyTests(unittest.TestCase):
    def test_quiet_prevents_banners_and_does_not_replay(self):
        from wingsdesk.desktop import ui as desktop_ui
        n = desktop_ui.Notifier()
        n.quiet = True
        snap = desktop_ui.parse_overview([dict(name="claude", state="approval")])
        self.assertFalse(n.changes(snap))
        n.quiet = False
        self.assertFalse(n.changes(snap))
        n.changes(desktop_ui.parse_overview([]))
        self.assertTrue(n.changes(snap))
        self.assertEqual(n.target, "claude")

    def test_simultaneous_alerts_share_one_banner(self):
        notifier = du.Notifier()
        waiting = du.parse_overview([dict(name=f"agent-{i}", state="approval") for i in range(50)])
        self.assertEqual(notifier.changes(waiting), ["50 agents need attention. Open Agents to review."])
        self.assertEqual(notifier.target, "agent-0")
        self.assertEqual(notifier.changes(waiting), [])

    def test_jobs_and_agents_share_one_banner_without_losing_job_alerts(self):
        for count in (1, 2):
            with self.subTest(count=count):
                n = du.Notifier()
                n.changes(du.parse_overview([]))
                snap = du.parse_overview({
                    "agents": [dict(name=f"agent-{i}", state="question") for i in range(count)],
                    "ready_jobs": [[1, 10.0]],
                })
                messages = n.changes(snap)
                self.assertEqual(len(messages), 1)
                self.assertIn("A job is ready", messages[0])
                self.assertIn("needs your answer" if count == 1 else "2 agents", messages[0])
                self.assertEqual(n.target, "agent-0")
                self.assertEqual(n.terminal_target, "agent-0" if count == 1 else None)
                self.assertEqual(n.changes(snap), [])
                next_job = du.parse_overview({"agents": [], "ready_jobs": [[2, 11.0]]})
                self.assertEqual(n.changes(next_job), ["A job is ready to check. Open Jobs."])
                self.assertIsNone(n.target)
                self.assertIsNone(n.terminal_target)

    def test_notifies_once_per_new_wait(self):
        n = du.Notifier()
        waiting = du.parse_overview({"agents": [{"name": "codex", "label": "Codex", "state": "approval"}]})
        idle = du.parse_overview({"agents": [{"name": "codex", "label": "Codex", "state": "idle"}]})
        self.assertEqual(len(n.changes(waiting)), 1)
        self.assertEqual(n.changes(waiting), [])
        self.assertEqual(n.changes(idle), [])
        self.assertEqual(len(n.changes(waiting)), 1)

    def test_disabled_still_tracks(self):
        n = du.Notifier()
        n.enabled = False
        waiting = du.parse_overview({"agents": [{"name": "codex", "state": "approval"}]})
        self.assertEqual(n.changes(waiting), [])
        n.enabled = True
        self.assertEqual(n.changes(waiting), [])  # already seen while muted

    def test_unreachable_server_does_not_clear_or_notify(self):
        n = du.Notifier()
        waiting = du.parse_overview({"agents": [{"name": "codex", "state": "approval"}]})
        n.changes(waiting)
        self.assertEqual(n.changes(du.Snapshot()), [])
        self.assertEqual(n.changes(waiting), [])


class WindowTests(unittest.TestCase):
    def test_a_job_ready_to_check_is_announced_once(self):
        n, snap = du.Notifier(), lambda *jobs: du.parse_overview({"agents": [], "ready_jobs": [list(j) for j in jobs]})
        self.assertEqual(n.changes(snap((1, 10.0))), [])  # it was ready before the app opened
        self.assertEqual(n.changes(snap((1, 10.0), (2, 11.0))), ["A job is ready to check. Open Jobs."])
        self.assertEqual(n.changes(snap((1, 10.0))), [])
        self.assertEqual(n.changes(snap((1, 10.0), (2, 11.0))), [])  # the same report again
        self.assertEqual(n.changes(snap((1, 20.0), (2, 21.0))), ["2 jobs are ready to check. Open Jobs."])
        self.assertEqual(n.changes(du.parse_overview({"agents": [], "ready_jobs": ["x", [1], [None, 2]]})), [])

    def test_unchanged_polls_and_recovery(self):
        from unittest.mock import Mock
        ui, server = make([dict(ROWS[0], state="approval")])
        ui.window.set_title = Mock(wraps=ui.window.set_title)
        for _ in range(100):
            ui.tick()
        self.assertEqual(ui.window.set_title.call_count, 1)
        self.assertEqual(len(ui.tray.updates), 1)
        server.rows[0]["model"] = "updated"
        ui.tick()
        self.assertEqual(len(ui.tray.updates), 2)
        self.assertEqual(ui.window.set_title.call_count, 1)
        server.down = True
        ui.tick()
        self.assertFalse(ui.tray.updates[-1][0].ok)
        server.down = False
        ui.tick()
        self.assertEqual(ui.tray.updates[-1][1], [])
        server.rows[0]["state"] = "idle"
        ui.tick()
        server.rows[0]["state"] = "approval"
        ui.tick()
        self.assertEqual(len(ui.tray.updates[-1][1]), 1)

    def test_title_and_tray_follow_waiting(self):
        rows = [dict(ROWS[0], state="approval"), ROWS[1]]
        ui, _ = make(rows)
        ui.tick()
        self.assertEqual(ui.window.title, "WingsDesk (1 waiting)")
        snap, messages = ui.tray.updates[-1]
        self.assertEqual(messages, ["Claude is waiting for your approval in its terminal."])
        self.assertIn("Claude (claude-opus-5-5): approval", du.tooltip(snap))

    def test_an_additional_window_names_its_folder(self):
        snap = du.Snapshot(ok=False)
        with mock.patch.dict(os.environ, {"WINGSDESK_WORKSPACE": "/work/asha-window"}):
            self.assertEqual(du.app_title(), "asha-window – WingsDesk")
            self.assertEqual(du.tooltip(snap), "asha-window – WingsDesk: server not reachable")
        with mock.patch.dict(os.environ, {"WINGSDESK_WORKSPACE": ""}):
            self.assertEqual(du.app_title(), "WingsDesk")

    def test_close_hides_to_tray(self):
        ui, _ = make()
        self.assertEqual(ui.window.events.closing.fire(), [False])
        self.assertTrue(ui.window.hidden)
        self.assertFalse(ui.quitting)

    def test_close_without_tray_quits_when_nothing_active(self):
        ui, _ = make([dict(ROWS[1])], tray=False)  # only an idle agent
        ui.tick()
        ui.window.events.closing.fire()
        self.asked()
        self.assertTrue(ui.window.destroyed)
        self.assertFalse(hasattr(ui.window, "last_dialog"))

    def asked(self):
        import threading
        for t in threading.enumerate():
            if t.name == "desktop-quit":
                t.join(4)

    def test_unsaved_text_is_named_before_closing(self):
        for tray in (True, False):  # Quit in the menu; and closing the window where nothing else asks
            ui, _ = make([dict(ROWS[1])], tray=tray)
            ui.tick()
            ui.window.evaluate_js = lambda code: "hasUnsaved" in code
            asked = []
            ui._ask_quit = lambda dialog: asked.append(dialog) or "cancel"
            ui.confirm_quit() if tray else ui.window.events.closing.fire()
            self.asked()
            self.assertEqual(asked[0].details[0], du.UNSAVED)   # the first line, before anything about agents
            self.assertFalse(ui.window.destroyed)

    def test_quit_goes_on_when_the_page_hangs_or_fails(self):
        import threading
        stuck = threading.Event()
        self.addCleanup(stuck.set)
        def fails(code):
            raise RuntimeError("no page")
        for page in (lambda code: stuck.wait(), fails, lambda code: "true", lambda code: None):
            ui, _ = make([dict(ROWS[1])])   # nothing active: quits without a question
            ui.window.evaluate_js = page
            asked = []
            ui._ask_quit = lambda dialog: asked.append(dialog) or "cancel"
            ui.confirm_quit()
            self.asked()
            self.assertTrue(ui.window.destroyed)
            self.assertEqual(asked, [])

    def test_close_without_tray_asks_when_active_or_unknown(self):
        import threading
        for rows, tick in ((ROWS, True), (ROWS, False)):   # active agent; status unknown
            ui, _ = make(rows, tray=False)
            if tick:
                ui.tick()
            asked = []
            ui._ask_quit = lambda dialog: asked.append(dialog) or "cancel"
            self.assertEqual(ui.window.events.closing.fire(), [False])
            for t in threading.enumerate():
                if t.name == "desktop-quit":
                    t.join(2)
            self.assertIn("Claude (claude-opus-5-5): working (not started by this app", asked[0].details[0])
            self.assertFalse(ui.quitting)
            self.assertFalse(ui.window.destroyed)

    def test_quit_never_asks_and_skips_tray_logic(self):
        ui, _ = make(tray=False)
        ui.tick()                      # an agent is active
        ui.window.confirm_answer = False
        ui.quit()
        self.assertTrue(ui.quitting)
        self.assertTrue(ui.window.destroyed)
        self.assertFalse(hasattr(ui.window, "last_dialog"))

    def test_only_one_quit_dialog_at_a_time(self):
        import threading
        ui, _ = make()
        gate = threading.Event()
        calls = []
        def slow(*a):
            calls.append(1); gate.wait(2); return "cancel"
        ui._ask_quit = slow
        ui.confirm_quit(); ui.confirm_quit(); ui.confirm_quit()
        gate.set()
        for t in threading.enumerate():
            if t.name == "desktop-quit":
                t.join(2)
        self.assertEqual(len(calls), 1)
        self.assertFalse(ui.quitting)

    def test_dialog_failure_never_quits(self):
        ui, _ = make()
        def boom(*a):
            raise RuntimeError("no dialog")
        ui.window.create_confirmation_dialog = boom
        self.assertFalse(ui._confirm())
        ui._ask_quit = boom
        ui.confirm_quit()
        self.asked()
        self.assertFalse(ui.quitting)
        self.assertFalse(ui.window.destroyed)

    def test_quit_message_lists_active_agents(self):
        ui, _ = make()
        ui.tick()
        self.assertIn("Claude (claude-opus-5-5): working", du.quit_message(ui.snapshot))
        self.assertNotIn("Codex", du.quit_message(ui.snapshot))  # idle is not active

    def test_quit_message_warns_when_server_stops(self):
        ui, _ = make()
        ui.tick()
        self.assertIn("chat server will stop", du.quit_message(ui.snapshot, owns_server=True))
        self.assertIn("keep running", du.quit_message(ui.snapshot, owns_server=False))
        self.assertEqual(du.quit_message(du.Snapshot()), "Quit WingsDesk?")

    def test_confirm_quit_yes_destroys_no_keeps(self):
        import threading
        ui, _ = make()
        for answer in ("cancel", "keep"):   # Keep running hides the window; the app goes on
            ui.window.show()
            ui._ask_quit = lambda dialog, answer=answer: answer
            ui.confirm_quit()
            self.asked()
            self.assertFalse(ui.window.destroyed)
            self.assertFalse(ui.quitting)
            self.assertEqual(ui.window.hidden, answer == "keep")
        ui._ask_quit = lambda dialog: "stop"
        ui.confirm_quit()
        for t in threading.enumerate():
            if t.name == "desktop-quit":
                t.join(2)
        self.assertTrue(ui.window.destroyed)
        self.assertTrue(ui.tray.hidden)


class ApiTests(unittest.TestCase):
    def test_status_only_for_server_origin(self):
        ui, _ = make()
        ui.tick()
        self.assertEqual(ui.api.status()["agents"][0]["name"], "claude")
        for bad in ("http://127.0.0.1:9999/", "https://evil.example/", "about:blank", None):
            ui.window.current = bad
            self.assertFalse(ui.api.request_stop("codex"))
            self.assertFalse(ui.api.open_terminal("codex"))
            self.assertIsNone(ui.api.choose_workspace_folder())
            self.assertFalse(ui.api.start_agent_menu())
            self.assertFalse(ui.api.request_switch("codex"))
            self.assertEqual(ui.api.request_compact("codex"), "unavailable")
            self.assertEqual(ui.api.request_permissions("codex"), "unavailable")
            self.assertIsNone(ui.api.status(), bad)
            self.assertIsNone(ui.api.notifications(False), bad)
        self.assertTrue(ui.notifier.enabled)

    def test_workspace_paths_are_local_to_owner(self):
        import tempfile
        from wingsdesk.server import workspaces
        ui, _ = make()
        with tempfile.TemporaryDirectory() as tmp:
            ui.data_dir = Path(tmp)
            expected = {}
            for name in ("first", "second"):
                path = Path(tmp, name, "wingsdesk")
                path.mkdir(parents=True)
                rows = workspaces.local({"server": {"data_dir": tmp}}, "general", name)
                token = next(w["link_id"] for w in rows if w["name"] == name)
                workspaces.link(ui.data_dir, token, path)
                expected[token] = str(path.resolve())
            self.assertEqual(ui.api.workspace_paths(list(expected)), expected)
            self.assertEqual(ui.api.workspace_paths(["0" * 32]), {})
            ui.room_server = mock.Mock(guest=True)
            self.assertEqual(ui.api.workspace_paths(list(expected)), {})
            ui.room_server = None
            ui.window.current = "https://example.org/"
            self.assertEqual(ui.api.workspace_paths(list(expected)), {})

    def test_status_never_leaks_details(self):
        ui, _ = make()
        ui.tick()
        text = json.dumps(ui.api.status())
        for secret in ("Review the requested action", "Bash", "tokens", "0123456789abcdef"):
            self.assertNotIn(secret, text)

    def test_api_surface_is_minimal(self):
        public = sorted(n for n in dir(du.DesktopApi) if not n.startswith("_"))
        self.assertEqual(public, ["appearance_changed", "choose_workspace_folder", "notifications", "open_in_editor", "open_terminal", "request_compact", "request_model", "request_permissions", "request_stop", "request_switch", "review_account", "start_agent_menu", "status", "update_now", "update_result", "workspace_paths"])


if __name__ == "__main__":
    unittest.main()
