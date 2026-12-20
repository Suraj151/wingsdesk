import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wingsdesk import former_name  # noqa: E402
from wingsdesk.agents import start_check  # noqa: E402

# Stands in for Codex: refuses settings with the former name or the word "broken", as the real one refuses bad ones.
FAKE = """#!/bin/sh
for f in "$CODEX_HOME/config.toml" .codex/config.toml; do
  if [ -f "$f" ] && grep -q 'broken\\|agentchattr' "$f"; then echo "Error loading configuration: $PWD/$f: invalid transport" >&2; exit 1; fi
done
"""


@unittest.skipIf(os.name == "nt", "the stand-in is a shell script")
class StartCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.room = self.home / ".local/state/wingsdesk/room"
        self.codex = self.home / "codex"
        self.codex.write_text(FAKE)
        self.codex.chmod(0o755)
        self.global_home = self.home / "global"
        self.global_home.mkdir()

    def write(self, folder, text, name=".codex/config.toml"):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def check(self, folder, provider="codex", command=None):
        return start_check.check(provider, str(command or self.codex), ["-c", 'mcp_servers.wingsdesk.url="http://127.0.0.1:9/mcp"', "--add-dir", "/x"], folder,
                                 {**os.environ, "CODEX_HOME": str(self.global_home)}, self.home / "app", self.home)

    def kept(self, path):
        return list(path.parent.glob(path.name + ".broken-*"))

    def test_good_settings_are_left_alone(self):
        path = self.write(self.room, "good")
        self.assertEqual(self.check(self.room), (True, []))
        self.assertEqual([p.name for p in path.parent.iterdir()], ["config.toml"])

    def test_the_former_name(self):
        path = self.write(self.room, f"[mcp_servers.{former_name.NAME}.tools.chat_read]\n")
        ok, notes = self.check(self.room)
        self.assertTrue(ok and "former name" in notes[0], notes)
        self.assertEqual(path.read_text(), "[mcp_servers.wingsdesk.tools.chat_read]\n")
        self.assertFalse(self.kept(path))

    def test_a_broken_file_is_put_aside(self):
        path = self.write(self.room, "broken")
        ok, notes = self.check(self.room)
        self.assertTrue(ok and any("aside" in n for n in notes), notes)
        self.assertFalse(path.exists())
        self.assertEqual([p.read_text() for p in self.kept(path)], ["broken"])

    def test_the_owners_settings_and_projects_are_never_changed(self):
        own = self.write(self.room, "good")
        self.write(self.global_home, "broken", "config.toml")
        ok, notes = self.check(self.room)
        self.assertFalse(ok)
        self.assertIn("Nothing was changed", notes[-1])
        self.assertEqual((own.read_text(), self.kept(own)), ("good", []))
        (self.global_home / "config.toml").unlink()
        project = self.write(self.home / "project", "broken")
        self.assertFalse(self.check(self.home / "project")[0])
        self.assertEqual((project.read_text(), self.kept(project)), ("broken", []))

    def test_no_answer_does_not_stop_the_agent(self):
        self.write(self.room, "broken")
        self.assertEqual(self.check(self.room, command=self.home / "missing"), (True, []))

    def test_global_and_old(self):
        original = f'[mcp_servers.{former_name.NAME}.tools.chat_read]\n'
        path = self.write(self.room, original)
        self.write(self.global_home, 'broken', 'config.toml')
        self.assertFalse(self.check(self.room)[0])
        self.assertEqual(path.read_text(), original)

    def test_backup_collision(self):
        p = self.write(self.room, 'broken')
        for n in range(100):
            p.with_name(p.name + '.broken-stamp' + (f'-{n}' if n else '')).touch()
        with patch.object(start_check.time, 'strftime', return_value='stamp'):
            ok, notes = self.check(self.room)
        self.assertTrue(ok, notes)
        self.assertEqual(len(self.kept(p)), 101)

    def test_failed_backup(self):
        self.write(self.room, 'broken')
        with patch.object(Path, 'rename', side_effect=PermissionError('read only')):
            ok, notes = self.check(self.room)
        self.assertFalse(ok)
        self.assertIn("read only", notes[-1])

    def test_claude(self):
        path = self.write(self.room, '{"hooks": {}}', ".claude/settings.local.json")
        self.assertEqual(self.check(self.room, "claude"), (True, []))
        path.write_text('{"hooks": ')
        ok, notes = self.check(self.room, "claude")
        self.assertTrue(ok and not path.exists() and len(self.kept(path)) == 1, notes)
        self.assertEqual(self.check(self.home, "gemini"), (True, []))

    @unittest.skipUnless(shutil.which("codex") or os.environ.get("WD_CODEX"), "needs Codex")
    def test_real_codex(self):
        real = os.environ.get("WD_CODEX") or shutil.which("codex")
        path = self.write(self.room, f'[mcp_servers.{former_name.NAME}.tools.chat_read]\napproval_mode = "approve"\n')
        self.write(self.global_home, f"[projects.{json.dumps(str(self.room))}]\ntrust_level = \"trusted\"\n", "config.toml")
        ok, notes = self.check(self.room, command=real)
        self.assertTrue(ok and "former name" in notes[0], notes)
        path.write_text("[not toml")
        self.assertTrue(self.check(self.room, command=real)[0])
        self.assertEqual(len(self.kept(path)), 1)


if __name__ == "__main__":
    unittest.main()
