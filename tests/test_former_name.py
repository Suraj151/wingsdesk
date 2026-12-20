"""An installation from before the rename must keep every file, conversation and approval."""
import json
import os
from pathlib import Path
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wingsdesk import former_name as fn


@unittest.skipIf(os.name == "nt", "needs links")
class FormerName(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        os.environ.pop("CODEX_HOME", None)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / ".local/share/wingsdesk"
        self.root.mkdir(parents=True)
        (self.root.parent / fn.NAME).symlink_to(self.root)
        self.old, self.new = fn._states(self.home)
        self.write(self.old / "owner-session.key", "secret", 0o600)
        self.write(self.root / "config.toml", f'cwd = "{self.old}/room"\nother = "{self.old}-else/room"\n', 0o640)
        self.write(self.old / "room/.claude/settings.local.json",
                   f'{{"c": "{self.root.parent}/{fn.NAME}/.venv/bin/python -B {self.root}/hook.py",'
                   f' "allow": ["mcp__{fn.NAME}__chat_read", "mcp__other__x"]}}', 0o600)
        self.write(self.old / "room/.codex/config.toml", f"[mcp_servers.{fn.NAME}.tools.chat_read]\n")
        self.write(self.home / ".codex/config.toml", f'[projects."{self.old}/room"]\ntrust_level = "trusted"\n[projects."/other"]\n', 0o600)
        self.slug = lambda p: self.home / ".claude/projects" / str(p).translate(str.maketrans("/._", "---"))
        self.write(self.slug(self.old / "room") / "memory/MEMORY.md", "remember")

    def write(self, path, text, mode=0o644):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)

    def move(self):
        return fn.move_state(self.home, self.root)

    def check(self):
        self.assertEqual((self.new / "owner-session.key").read_text(), "secret")
        self.assertEqual((self.new / "owner-session.key").stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.old.is_symlink())
        config = self.root / "config.toml"
        self.assertEqual(config.read_text(), f'cwd = "{self.new}/room"\nother = "{self.old}-else/room"\n')
        self.assertEqual(config.stat().st_mode & 0o777, 0o640)
        hooks = (self.new / "room/.claude/settings.local.json").read_text()
        self.assertNotIn(fn.NAME, hooks)
        self.assertIn(f"{self.root}/.venv/bin/python", hooks)
        self.assertIn("mcp__wingsdesk__chat_read", hooks)
        self.assertIn("mcp__other__x", hooks)
        self.assertIn("mcp_servers.wingsdesk.", (self.new / "room/.codex/config.toml").read_text())
        self.assertEqual((self.home / ".codex/config.toml").read_text(),
                         f'[projects."{self.new}/room"]\ntrust_level = "trusted"\n[projects."/other"]\n')
        for room in (self.old / "room", self.new / "room"):
            self.assertEqual((self.slug(room) / "memory/MEMORY.md").read_text(), "remember")

    @unittest.skipUnless(os.name == "posix", "POSIX file permissions")
    def test_new_folders_are_for_this_person_only(self):
        home = self.home / "fresh"
        home.mkdir()
        before = os.umask(0o002)
        self.addCleanup(os.umask, before)
        fn.own_folders(home)
        self.assertEqual([oct((home / p).stat().st_mode & 0o777) for p in (".local", ".local/state")], ["0o700", "0o700"])

    def test_moves_everything_once(self):
        self.assertTrue(self.move())
        self.check()
        files = sorted(self.home.rglob("*"))
        self.assertFalse(self.move())
        self.check()
        self.assertEqual(files, sorted(self.home.rglob("*")))

    def test_interrupted_after_the_folder_was_renamed(self):
        with patch.object(fn, "_link", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.move()
        self.assertFalse(os.path.lexists(self.old))
        self.move()
        self.check()
        self.assertFalse((self.new / fn.MARK).exists())

    def test_interrupted_before_the_conversations_were_linked(self):
        with patch.object(fn, "_link", side_effect=[None, KeyboardInterrupt]), self.assertRaises(KeyboardInterrupt):
            self.move()
        self.move()
        self.check()

    def test_new_folder_already_in_use(self):
        self.write(self.new / "theme", "light")
        self.move()
        self.check()
        self.assertEqual((self.new / "theme").read_text(), "light")

    def test_same_file_in_both_places_moves_nothing(self):
        self.write(self.old / "theme", "dark")
        self.write(self.new / "theme", "light")
        files = lambda: {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file() and "room" not in p.parts}
        before = files()
        self.assertFalse(self.move())
        self.assertEqual(before, files())
        # The agents go on in the old folder: their chat tools have the new name, and their sessions are found.
        self.assertIn("mcp_servers.wingsdesk.", (self.old / "room/.codex/config.toml").read_text())
        self.assertIn("mcp__wingsdesk__chat_read", (self.old / "room/.claude/settings.local.json").read_text())
        self.assertTrue((self.old / "room/.codex/config.toml.before-wingsdesk").is_file())
        self.assertEqual(fn.current_path(self.old / "room", self.home), self.old / "room")
        self.assertTrue((self.old / "room").is_dir(), "the folder named in the settings is still there")

    def test_a_key_the_server_made_again_is_no_obstacle(self):
        self.write(self.old / "desktop-8300.key", "old")
        self.write(self.new / "desktop-8300.key", "new")
        self.move()
        self.check()
        self.assertEqual((self.new / "desktop-8300.key").read_text(), "new")

    def test_the_app_ran_before_its_folder_was_moved(self):
        """Seen on the first computer: the program was updated while agents ran, and wrote in the new place."""
        self.write(self.old / "claude-telemetry/a.json", "old")
        self.write(self.old / "claude-telemetry/b.json", "only old")
        self.write(self.new / "claude-telemetry/a.json", "new")
        self.write(self.new / "owner-session.key", "new key")
        self.write(self.old / "workspaces/one/data/log", "first project")
        self.write(self.new / "workspaces/two/data/log", "second project")
        self.write(self.old / "team-credentials/x.json", "sign-in", 0o600)
        self.assertTrue(self.move())
        self.assertTrue(self.old.is_symlink())
        read = lambda name: (self.new / name).read_text()
        self.assertEqual([read(n) for n in ("claude-telemetry/a.json", "claude-telemetry/a.json.before-wingsdesk", "claude-telemetry/b.json")],
                         ["new", "old", "only old"])
        self.assertEqual((read("owner-session.key"), read("owner-session.key.before-wingsdesk")), ("new key", "secret"))
        self.assertEqual((read("workspaces/one/data/log"), read("workspaces/two/data/log")), ("first project", "second project"))
        self.assertEqual(read("team-credentials/x.json"), "sign-in")
        self.assertFalse(self.move())

    def test_new_installation_is_left_alone(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertFalse(fn.move_state(Path(t), Path(t)))
            self.assertEqual(list(Path(t).iterdir()), [])

    def test_chat_file(self):
        data = self.home / "data"
        self.write(data / f"{fn.NAME}_log.jsonl", "hello")
        self.assertEqual(fn.chat_file(data).read_text(), "hello")
        fn.move_chat(data)
        fn.move_chat(data)
        self.assertEqual(fn.chat_file(data), data / "wingsdesk_log.jsonl")
        self.assertEqual(fn.chat_file(data).read_text(), "hello")

    def test_messages_an_older_server_wrote_after_the_move(self):
        data = self.home / "data"
        row = lambda i, text, **m: json.dumps({"id": i, "sender": "maya", "text": text, "timestamp": i, **m}) + "\n"
        old, new = data / f"{fn.NAME}_log.jsonl", data / "wingsdesk_log.jsonl"
        self.write(old, row(0, "one") + row(1, "two"), 0o600)
        fn.move_chat(data)
        with new.open("a") as chat:
            chat.write(row(2, "three"))
        self.write(old, row(1, "two") + row(2, "late") + row(3, "answer", reply_to=2))
        for _ in range(2):
            fn.move_chat(data)
        rows = [json.loads(line) for line in new.read_text().splitlines()]
        self.assertEqual([(r["id"], r["text"]) for r in rows], [(0, "one"), (1, "two"), (2, "three"), (3, "late"), (4, "answer")])
        self.assertEqual(rows[-1]["reply_to"], 3)
        self.assertEqual(new.stat().st_mode & 0o777, 0o600)
        self.assertTrue((data / (old.name + ".added-1")).is_file())
        self.assertFalse(old.exists())

    def test_a_reply_that_comes_after_another_start(self):
        data = self.home / "data"
        row = lambda i, text, **m: json.dumps({"id": i, "sender": "maya", "text": text, "timestamp": i, **m}) + "\n"
        old, new = data / f"{fn.NAME}_log.jsonl", data / "wingsdesk_log.jsonl"
        self.write(new, row(1, "one") + row(2, "new two"))
        self.write(old, row(2, "old two"))
        fn.move_chat(data)
        self.write(old, row(3, "to the old two", reply_to=2) + row(4, "to the common one", reply_to=1))
        fn.move_chat(data)
        rows = {r["text"]: r for r in map(json.loads, new.read_text().splitlines())}
        self.assertEqual(rows["old two"]["id"], 3)
        self.assertEqual((rows["to the old two"]["id"], rows["to the old two"]["reply_to"]), (4, 3))
        self.assertEqual(rows["to the common one"]["reply_to"], 1)

    def test_interrupted_after_the_messages_were_added(self):
        data = self.home / "data"
        row = lambda i, text, **m: json.dumps({"id": i, "sender": "maya", "text": text, "timestamp": i, **m}) + "\n"
        old, new = data / f"{fn.NAME}_log.jsonl", data / "wingsdesk_log.jsonl"
        self.write(new, row(1, "one") + row(2, "new two"))
        self.write(old, row(2, "old two"))
        with patch.object(Path, "rename", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            fn.move_chat(data)
        with old.open("a") as chat:
            chat.write(row(3, "to the old two", reply_to=2))
        fn.move_chat(data)
        rows = [json.loads(line) for line in new.read_text().splitlines()]
        self.assertEqual([r["text"] for r in rows], ["one", "new two", "old two", "to the old two"])
        self.assertEqual(rows[-1]["reply_to"], 3)

    def test_one_server_per_data_folder(self):
        with fn.only_server(self.home / "data") as first, fn.only_server(self.home / "data", wait=0) as second:
            self.assertEqual((first, second), (True, False))
        with fn.only_server(self.home / "data", wait=0) as again:
            self.assertTrue(again)

    def test_variables_of_older_launchers(self):
        env = {fn.NAME.upper() + "_PORT": "9000", fn.NAME.upper() + "_DATA_DIR": "old", "WINGSDESK_DATA_DIR": "new"}
        fn.environment(env)
        self.assertEqual((env["WINGSDESK_PORT"], env["WINGSDESK_DATA_DIR"]), ("9000", "new"))

    def test_the_settings_name_the_room_where_it_is_not(self):
        """The owner wrote the new name into config.toml before the folder was moved."""
        room = lambda p: fn.agents_room(p, self.home)
        self.assertEqual(room(self.new / "room"), self.old / "room")
        self.assertFalse((self.new / "room").exists())
        self.move()
        self.assertEqual(room(self.new / "room"), self.new / "room")
        self.assertTrue(room(self.old / "room").samefile(self.new / "room"))
        self.assertEqual(room(self.home / "my-project"), self.home / "my-project")
        self.assertFalse((self.home / "my-project").exists(), "never make up the owner's own folder")
        with tempfile.TemporaryDirectory() as t:
            made = fn.agents_room(Path(t) / ".local/state/wingsdesk/room", Path(t))
            self.assertTrue(made.is_dir())
            self.assertEqual(made.stat().st_mode & 0o777, 0o700)

    def test_a_hand_edited_config_still_starts_and_moves(self):
        from wingsdesk.server.config import load_config
        (self.root / "config.toml").write_text(f'[agents.codex]\ncommand = "codex"\ncwd = "{self.new}/room"\n')
        with patch.object(fn.Path, "home", return_value=self.home):
            self.assertEqual(load_config(self.root)["agents"]["codex"]["cwd"], str(self.old / "room"))
            self.move()
            self.assertEqual(load_config(self.root)["agents"]["codex"]["cwd"], str(self.new / "room"))

    def test_an_entry_codex_wrote_again_is_not_doubled(self):
        """20 Dec 2026: the same entry twice made Codex refuse its whole settings file."""
        fn.move_state(self.home, self.root)
        mine = self.home / ".codex/config.toml"
        entry = '[hooks.state."{}/room/.codex/hooks.json:permission_request:0:0"]\ntrusted_hash = "{}"\n'
        text = mine.read_text() + "\n" + entry.format(self.new, "new") + "\n" + entry.format(self.old, "old")
        mine.write_text(text)
        for _ in range(2):
            fn.move_state(self.home, self.root)
            self.assertEqual(mine.read_text(), text, "the new entry stays, the old one is left as it is")
        tomllib.loads(mine.read_text())

    def test_a_readable_file_never_becomes_unreadable(self):
        path = self.home / "a.toml"
        path.write_text("a = 1\nb = 2\n")
        self.assertFalse(fn._rewrite(path, lambda text: text.replace("b", "a")))
        self.assertEqual(path.read_text(), "a = 1\nb = 2\n")

    def test_old_and_new_tool_names_together(self):
        path = self.old / "room/.codex/config.toml"
        path.write_text(f'[mcp_servers.{fn.NAME}.tools.chat_read]\na = 1\n[mcp_servers.wingsdesk.tools.chat_read]\na = 2\n')
        fn.move_state(self.home, self.root)
        got = tomllib.loads((self.new / "room/.codex/config.toml").read_text())
        self.assertEqual(got, {"mcp_servers": {"wingsdesk": {"tools": {"chat_read": {"a": 2}}}}})

    def test_old_paths_are_still_found(self):
        self.move()
        self.assertEqual(fn.current_path(self.old / "room", self.home), self.new / "room")
        self.assertEqual(fn.earlier_path(self.new / "room", self.home), self.old / "room")
        self.assertIsNone(fn.earlier_path(self.root, self.home))


if __name__ == "__main__":
    unittest.main()
