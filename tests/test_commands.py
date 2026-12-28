"""What is a command and what is a message to the agents. "/clear the build cache, then run the tests" once deleted the whole chat."""
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unittest

from tests.own_channels import TMP, App, wait
from tests.page_socket import Agent, Page
from wingsdesk.server.commands import ALONE, WITH_WORDS, command

ROOT = Path(__file__).resolve().parents[1]
WORDS = ("the build cache, then run the tests", "@claude", "now", ".", "/clear", "\nand the second line", "—", "😀")


class Rule(unittest.TestCase):
    def test_table(self):
        for name in ALONE:
            for text in (name, name.upper(), name.title(), f" {name} ", f"{name}\n"):
                self.assertEqual(command(text), (name, ""), repr(text))
            for words in WORDS:
                self.assertEqual(command(f"{name} {words}"), ("", ""), words)
        for name in WITH_WORDS:
            self.assertEqual(command(name), (name, ""))
            self.assertEqual(command(f"{name} two words"), (name, "two words"))
        for text in ("", " ", "/", "//", "clear", "/clearly", "/clear/", "/clears", "x /clear", "/home/maya/file.py is wrong", "/poetryhaiku", "\\/clear"):
            self.assertEqual(command(text), ("", ""), repr(text))

    def test_the_page_has_the_same_commands(self):
        rows = [(name, "alone: true" in rest) for name, rest in re.findall(r"\{ cmd: '(/\w+)([^}]*)\}", (ROOT / "static/chat.js").read_text())]
        self.assertEqual({name for name, alone in rows if alone}, set(ALONE))
        self.assertTrue(set(WITH_WORDS) <= {name for name, alone in rows if not alone})


class Running(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cmd-", dir=TMP)).resolve()
        cls.addClassCleanup(subprocess.run, ["rm", "-rf", "--", str(cls.tmp)])
        cls.app = App(cls.tmp / "maya")
        cls.addClassCleanup(cls.app.stop)
        cls.agent = Agent(cls.app)
        cls.job = cls.app.ok("POST", "/api/jobs", dict(title="A job", channel="three", created_by="Maya"))["id"]

    def said(self, channel):
        return [m["text"] for m in self.app.ok("GET", f"/api/messages?channel={channel}&limit=500")]

    def type(self, text, channel="one"):
        with Page(self.app) as page:
            page.send(dict(type="message", text=text, channel=channel, sender="Maya"))

    def test_words_after_a_command_reach_the_agents(self):
        self.type("keep me")
        for name in ALONE:
            for words in WORDS:
                if words == "@claude" and name in ("/hatmaking", "/roastreview"):
                    continue  # names do not count as words: these two only ask the agents for something
                with self.subTest(name, words=words):
                    self.type(f"{name} {words}")
                    self.assertIn(f"{name} {words}".strip(), self.said("one"))
                    self.assertIn("keep me", self.said("one"))

    def test_only_the_pages_own_clear_deletes(self):
        """An agent, a job, a schedule or a quote can hold the word: then it is only text."""
        self.type("keep me", "two")
        self.agent.call("chat_send", message="/clear", channel="two")
        self.agent.call("chat_send", message="@claude /clear", channel="two")
        self.app.ok("POST", f"/api/jobs/{self.job}/messages", dict(text="/clear", sender="Maya"))
        self.type("> /clear", "two")
        self.type("@claude /clear", "two")
        self.assertIn("keep me", self.said("two"))
        self.type("stays", "three")
        self.type("/clear", "two")
        self.assertEqual(self.said("two"), [])
        self.assertIn("stays", self.said("three"), "only the open channel is cleared")

    def test_a_scheduled_command_deletes_nothing(self):
        """The real runner, which looks every 30 seconds, with every command, alone and with words: nothing is deleted."""
        with Page(self.app) as page:
            page.send(dict(type="channel_create", name="four"))
        self.type("keep me", "four")
        texts = [f"{name}{words}" for name in ALONE + WITH_WORDS for words in ("", " the build cache")]
        for text in texts:
            self.app.ok("POST", "/api/schedules", dict(prompt=text, targets=["claude"], channel="four", spec="once", one_shot=True,
                                                       send_at=time.time() + 1, created_by="Maya"))
        wait(lambda: not self.app.ok("GET", "/api/schedules"), "all sent", 70)
        said = self.said("four")
        self.assertIn("keep me", said)
        for text in ("/clear", *(f"{name} the build cache" for name in ALONE)):  # the others ask the agents for something
            self.assertIn(f"@claude {text}", said)


if __name__ == "__main__":
    unittest.main()
