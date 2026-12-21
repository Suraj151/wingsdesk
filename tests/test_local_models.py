"""Add agent: what is written to config.local.toml, what a test of a model says, and who may ask for it."""
import json
import os
from pathlib import Path
import tempfile
import threading
import tomllib
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from starlette.testclient import TestClient

from wingsdesk.agents import local_models as models

ENTRY = dict(type="api", base_url="http://localhost:11434/v1", model="m", color="#8b5cf6", label="My model")


class File(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.local.toml"

    def data(self):
        return tomllib.loads(self.path.read_bytes().decode())

    def test_notes_and_other_settings_stay(self):
        for before in ("# mine\n[agents.old] # note\ntype = \"api\"\nmodel = 'x'\n\n# about the end\n[other]\na = [1, 2]",
                       "# only a note", "", "[agents]\n", "# cr\r\n[agents.old]\r\ntype = \"api\"\r\n"):
            with self.subTest(before):
                self.path.write_bytes(before.encode())
                models.add(self.path, "new", ENTRY)
                self.assertTrue(self.path.read_bytes().decode().startswith(before))
                self.assertEqual(self.data()["agents"]["new"], ENTRY)
                self.assertEqual(self.path.with_name("config.local.toml.previous").read_bytes(), before.encode())
                models.remove(self.path, "new")
                self.assertEqual(self.path.read_bytes().decode().strip(), before.strip())

    def test_a_new_file_is_private(self):
        models.add(self.path, "new", ENTRY)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.path.with_name("config.local.toml.previous").exists())

    def test_every_character_is_written_as_text(self):
        for value in ('a"b', "a\\b", "a\nb", "a\r\n[agents.evil]\nb = 1", "\x00\x01\x1f\x7f", "'''\"\"\"", "é 模型 😀", "#", "${X}"):
            with self.subTest(value):
                self.path.unlink(missing_ok=True)
                models.add(self.path, "new", dict(ENTRY, model=value))
                self.assertEqual(self.data(), dict(agents=dict(new=dict(ENTRY, model=value))))

    def test_a_broken_file_is_left_alone(self):
        for bad in (b"[agents.x\n", b"\xff\xfe", b"agents = 3\n", b"\xef\xbb\xbf[agents.x]\n"):
            with self.subTest(bad):
                self.path.write_bytes(bad)
                with self.assertRaisesRegex(models.ModelError, "has a mistake"):
                    models.add(self.path, "new", ENTRY)
                self.assertEqual(self.path.read_bytes(), bad)

    def test_what_cannot_be_changed_safely_is_not_changed(self):
        for text in ('agents = {old = {type = "api"}}\n', '[agents]\nold = {type = "api"}\n', 'agents.old.type = "api"\n',
                     '[agents.old]\ntype = "api"\nlist = [\n[1],\n[2]]\n', '[agents.old]\ntype = "api"\nnote = """\n[agents.two]\n"""\n'):
            with self.subTest(text):
                self.path.write_text(text)
                with self.assertRaisesRegex(models.ModelError, "can’t change safely"):
                    models.remove(self.path, "old")
                self.assertEqual(self.path.read_text(), text)

    def test_remove_takes_only_its_own_lines(self):
        self.path.write_text('# top\n[agents.one]\ntype = "api"\n# inside\nmodel = "m"\n\n# about two\n[agents."two"]\ntype = "api"\n[agents.two.more]\na = 1\n# end\n')
        models.remove(self.path, "one", dry=True)
        self.assertIn("one", self.data()["agents"])
        models.remove(self.path, "one")
        self.assertIn("# about two\n[agents.\"two\"]", self.path.read_text())
        models.remove(self.path, "two")
        self.assertEqual(self.path.read_text(), "# top\n\n# about two\n# end\n")
        with self.assertRaises(models.ModelError):
            models.remove(self.path, "two")

    def test_a_full_disk_changes_nothing(self):
        self.path.write_text("# mine\n")
        with patch.object(models, "replacing", side_effect=OSError("no space left: /secret/place")), \
                self.assertRaises(models.ModelError) as seen:
            models.add(self.path, "new", ENTRY)
        self.assertNotIn("secret", str(seen.exception))
        self.assertEqual(self.path.read_text(), "# mine\n")


class Words(unittest.TestCase):
    def test_names(self):
        self.assertEqual(models.names("  My model "), ("my-model", "My model"))
        self.assertEqual(models.names("Qwen_2.5 Coder"), ("qwen-2-5-coder", "Qwen_2.5 Coder"))
        for bad in ("", "  ", None, 3, "模型", "a/b", "@me", "-x", "a\nb", 'a"b', "x" * 41):
            with self.subTest(bad), self.assertRaises(models.ModelError) as seen:
                models.names(bad)
            self.assertEqual(seen.exception.field, "name")

    def test_used_names(self):
        taken = {"qwen", "claude", "llama-2"}
        for bad in ("qwen", "qwen-2", "all", "user", "llama"):
            with self.subTest(bad), self.assertRaises(models.ModelError):
                models.free(bad, taken)
        for good in ("qwen-coder", "llama-3", "my-model"):
            models.free(good, taken)

    def test_addresses(self):
        for typed, kept in ((" http://localhost:11434/v1/ ", "http://localhost:11434/v1"), ("https://x.example/v1/chat/completions", "https://x.example/v1"),
                            ("http://[::1]:8080/v1", "http://[::1]:8080/v1")):
            self.assertEqual(models.address(typed), kept)
        for bad in ("", "localhost:11434", "file:///etc/passwd", "ftp://x/v1", "http://", "http://a b/", "http://x:99999/", "http://x:0/", "http://x/v1?key=1",
                    "http://me:pw@x/v1", "http://x/\r\nHost: y", "javascript:alert(1)", "http://x/#a", None, "http://" + "a" * 400):
            with self.subTest(bad), self.assertRaises(models.ModelError) as seen:
                models.address(bad)
            self.assertNotIn("pw", str(seen.exception))

    def test_a_key_instead_of_a_name_is_refused_and_not_repeated(self):
        with patch.dict(os.environ, WD_TEST_KEY="k"):
            self.assertEqual(models.key_name("WD_TEST_KEY"), "WD_TEST_KEY")
        self.assertEqual(models.key_name(""), "")
        for key in ("sk-abcdef123", "gsk_abcdef123", "A B", 5, "1X"):
            with self.subTest(key), self.assertRaises(models.ModelError) as seen:
                models.key_name(key)
            self.assertNotIn(str(key), str(seen.exception).replace("variable", ""))


class Handler(BaseHTTPRequestHandler):
    plan, seen = {}, []

    def log_message(self, *args):
        pass

    def reply(self):
        self.seen.append((self.path, self.headers.get("Authorization")))
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        code, body, *more = self.plan.get(self.path, (404, "{}"))
        self.send_response(code)
        for k, v in more:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body.encode() if isinstance(body, str) else json.dumps(body).encode())

    do_GET = do_POST = reply


LIST = (200, dict(data=[dict(id="m:latest"), dict(id="other")]))
GOOD = (200, dict(choices=[dict(message=dict(content="OK"))]))


class Test(unittest.TestCase):
    def setUp(self):
        self.web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.web.server_port}"
        Handler.seen.clear()
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)

    def ask(self, listed, chat=GOOD, model="m", variable=""):
        Handler.plan = {"/models": listed, "/chat/completions": chat, "/else": LIST}
        return models.test(self.base, model, variable, quick=2, patient=2)

    def test_the_answers(self):
        secret = '{"error": {"message": "model gone, secret-text"}}'
        for expected, listed, chat, model in (
                ("works", LIST, GOOD, "m"), ("works", (404, ""), GOOD, "m"), ("works", LIST, GOOD, "not listed"),
                ("model", LIST, (404, secret), "x"), ("model", LIST, (400, secret), "x"), ("model", (404, ""), (404, secret), "x"),
                ("address", (404, ""), (404, ""), "m"), ("address", (200, "<html>"), GOOD, "m"), ("address", (302, "", ("Location", "/else")), GOOD, "m"),
                ("nokey", (401, secret), GOOD, "m"), ("nokey", LIST, (403, secret), "m"), ("failed", (500, secret), GOOD, "m"),
                ("failed", LIST, (500, secret), "m"), ("failed", LIST, (200, "{}"), "m"), ("choose", LIST, GOOD, ""),
                ("address", (200, " " * (models.LIMIT + 10)), GOOD, "m")):
            with self.subTest(expected=expected, chat=chat[0], listed=listed[0]):
                got = self.ask(listed, chat, model)
                self.assertEqual(got["result"], expected)
                self.assertNotIn("secret-text", json.dumps(got))
        self.assertNotIn("/else", [p for p, _ in Handler.seen])

    def test_the_key(self):
        with patch.dict(os.environ, WD_TEST_KEY="top-secret\n"):
            got = self.ask(LIST, variable="WD_TEST_KEY")
            self.assertEqual([a for _, a in Handler.seen], ["Bearer top-secret"] * 2)
            self.assertEqual(got["result"], "works")
            refused = self.ask((401, "top-secret"), variable="WD_TEST_KEY")
            self.assertEqual(refused["result"], "key")
            self.assertNotIn("top-secret", json.dumps([got, refused]))
        with patch.dict(os.environ, WD_TEST_KEY="schlüssel"):
            self.assertEqual(self.ask(LIST, variable="WD_TEST_KEY")["result"], "key")

    def test_nothing_there(self):
        with __import__("socket").socket() as s:
            s.bind(("127.0.0.1", 0))
            self.assertEqual(models.test(f"http://127.0.0.1:{s.getsockname()[1]}/v1", "m", "")["result"], "off")
            s.listen()  # takes the call and never says a word
            self.assertEqual(models.test(f"http://127.0.0.1:{s.getsockname()[1]}/v1", "m", "", quick=.3)["result"], "off")
        with patch.object(models, "_open", side_effect=models.urllib.error.URLError(models.socket.gaierror())):
            self.assertEqual(models.test("http://no.example/v1", "m", "")["result"], "unknown")


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        (cls.root / "data").mkdir()
        (cls.root / "config.toml").write_text('[agents.claude]\ncommand = "claude"\n[agents.kimi]\ncommand = "no-such-kimi"\n[agents.qwen]\ncommand = "qwen"\n')
        from wingsdesk.server import config, state
        from wingsdesk.server.app import app, configure
        from wingsdesk.server.routes import local_models as routes
        # Other route tests may have already served requests with this app.
        # Build the real security stack for this fixture, then restore the previous room.
        before = {k: v for k, v in vars(state).items() if not k.startswith("__")}
        cls.addClassCleanup(vars(state).update, before)
        cls.enterClassContext(patch.object(app, "middleware_stack", None))
        cls.enterClassContext(patch.object(app, "user_middleware", []))
        cls.state, cls.routes = state, routes
        p = patch.object(config, "ROOT", cls.root)
        p.start()
        cls.addClassCleanup(p.stop)
        configure({"server": {"data_dir": str(cls.root / "data"), "port": 8300}, "agents": routes._built_in()}, session_token="own")
        cls.app = app
        desktop = patch.object(state, "desktop_key", "test-window")
        desktop.start()
        cls.addClassCleanup(desktop.stop)

    def setUp(self):
        self.file = self.root / "config.local.toml"
        self.file.unlink(missing_ok=True)
        self.web = TestClient(self.app, base_url="http://127.0.0.1:8300", client=("127.0.0.1", 5000), headers={"X-Session-Token": "own", "x-wingsdesk-desktop": "test-window"})

    def add(self, **more):
        return self.web.post("/api/local-models", json=dict(dict(name="My model", address="http://localhost:1/v1", model="m"), **more))

    def test_only_the_owners_page(self):
        agent = self.state.registry.register("claude")
        self.addCleanup(self.state.registry.deregister, agent["name"])
        calls = [("GET", ""), ("POST", ""), ("POST", "/test"), ("POST", "/my-model/start"), ("POST", "/my-model/stop"), ("DELETE", "/my-model")]
        others = [dict(), {"X-Session-Token": "own"}, {"X-Session-Token": "wrong"}, {"Authorization": "Bearer " + agent["token"]}, {"X-Agent-Token": agent["token"]},
                  {"X-Session-Token": "own", "Origin": "http://evil.example"}]
        with patch.object(models, "test") as test, patch.object(self.routes, "_process") as process:
            for headers in others:
                web = TestClient(self.app, base_url="http://127.0.0.1:8300", client=("127.0.0.1", 5000), headers=headers)
                for method, path in calls:
                    with self.subTest(path=path, headers=list(headers)):
                        self.assertEqual(web.request(method, "/api/local-models" + path, json={}).status_code, 403)
            away = TestClient(self.app, base_url="http://127.0.0.1:8300", client=("192.168.1.9", 5000), headers={"X-Session-Token": "own"})
            query = TestClient(self.app, base_url="http://127.0.0.1:8300", client=("127.0.0.1", 5000))
            for web, end in ((away, ""), (query, "?token=own")):
                for method, path in calls:
                    self.assertEqual(web.request(method, "/api/local-models" + path + end, json={}).status_code, 403)
            test.assert_not_called()
            process.assert_not_called()
        self.assertFalse(self.file.exists())

    def test_add_list_and_remove(self):
        self.assertEqual(self.add().json(), dict(name="my-model", label="My model"))
        self.assertIn("my-model", self.state.registry.get_bases())
        self.assertTrue(self.state.router.is_agent("my-model"))
        got = self.web.get("/api/local-models").json()
        self.assertEqual([(m["name"], m["label"], m["running"]) for m in got["models"]], [("my-model", "My model", [])])
        kimi = next(a for a in got["agents"] if a["name"] == "kimi")
        self.assertFalse(kimi["installed"] or kimi["menu"])
        self.assertIn("start_kimi", kimi["how"])
        for name in ("My model", "my_MODEL", "qwen", "Claude", "Codex", "qwen-2", "user"):
            with self.subTest(name):
                answer = self.add(name=name)
                self.assertEqual((answer.status_code, answer.json()["field"]), (409, "name"))
        self.assertEqual(self.web.delete("/api/local-models/qwen").status_code, 409)
        self.assertEqual(self.web.delete("/api/local-models/my-model").json(), dict(ok=True))
        self.assertNotIn("my-model", self.state.registry.get_bases())
        self.assertFalse(self.state.router.is_agent("my-model"))
        self.assertEqual(self.web.get("/api/local-models").json()["models"], [])
        self.assertEqual(self.web.delete("/api/local-models/my-model").status_code, 409)

    def test_wrong_values_write_nothing(self):
        for field, more in (("address", dict(address="file:///x")), ("model", dict(model="")), ("model", dict(model="a\nb")), ("model", dict(model=[1])),
                            ("key_env", dict(key_env="sk-real-key")), ("name", dict(name={}))):
            with self.subTest(field):
                answer = self.add(**more)
                self.assertEqual((answer.status_code, answer.json()["field"]), (409, field))
                self.assertNotIn("sk-real-key", answer.text)
        self.assertFalse(self.file.exists())

    def test_a_broken_file(self):
        self.file.write_text("[oops\n")
        self.assertIn("mistake", self.web.get("/api/local-models").json()["broken"])
        self.assertIn("mistake", self.add().json()["error"])
        self.assertEqual(self.file.read_text(), "[oops\n")

    def test_a_start_that_fails_says_so_in_plain_words(self):
        self.add()
        import subprocess, sys
        with patch.object(self.routes, "_process", lambda key: subprocess.Popen([sys.executable, "-c", "raise SystemExit(3)"])):
            answer = self.web.post("/api/local-models/my-model/start", json={})
        self.assertIn("could not be started", answer.json()["error"])
        self.assertEqual(self.web.post("/api/local-models/claude/start", json={}).status_code, 409)
        self.web.delete("/api/local-models/my-model")


if __name__ == "__main__":
    unittest.main()
