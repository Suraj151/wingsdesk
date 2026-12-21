"""Holes found by the security check before the release: each test failed before its fix."""
import json
import subprocess
import unittest
from unittest import mock

from tests.sharing_room import Room
from tests.test_work_limits import WorkLimits
from tests.test_workspace_access import AccessTest
from tests.test_workspace_security import LATER, Opened
from wingsdesk.server import changes, hats, mcp_bridge, state, team_git


class Poison(Room):
    """One member must not be able to break what the others read."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        code = await self.invite()
        self.asha, self.ben = await self.member(code, "asha"), await self.member(code, "ben")

    async def raw(self, who, text):
        return await who.post("work", content=text.encode(), headers={"Content-Type": "application/json"})

    async def work(self, who, method, path, data=None):
        return await self.raw(who, json.dumps(dict(method=method, path=path, data=data or {})))

    async def letter(self, value):
        bad = '{"method":"POST","path":"letters","data":{"to":"%s","kind":"ask","body":{"workspace":"x","n":%s}}}' % (self.ben.id, value)
        answer = (await self.raw(self.asha, bad)).status_code
        good = await self.work(self.asha, "POST", "letters", {"to": self.ben.id, "kind": "ask", "body": {"workspace": "y"}})
        self.assertEqual(good.status_code, 200, good.text)
        got = await self.work(self.ben, "GET", "letters", {"after": 0})
        self.assertEqual(got.status_code, 200, "ben gets no letter any more, for a week")
        self.assertEqual(answer, 422)
        self.assertEqual([r["body"] for r in got.json()["result"]], [{"workspace": "y"}])

    async def test_a_letter_that_is_not_a_number(self):
        await self.letter("NaN")

    async def test_a_letter_with_half_a_character(self):
        await self.letter('"\\ud800"')

    async def test_a_letter_with_hundreds_of_levels(self):
        await self.letter("[" * 5000 + "]" * 5000)

    async def test_half_a_character_in_the_team_list(self):
        space = (await self.work(self.asha, "POST", "workspaces", {"name": "shop"})).json()["result"]["id"]
        half = "x\ud800"
        await self.work(self.asha, "POST", "team/commit", dict(workspace=space, commit="a" * 40, subject=half, branch="", note="", files=1, pushed=False))
        await self.work(self.asha, "POST", "jobs", dict(title=half))
        await self.work(self.asha, "POST", "rules", dict(action="propose", text=half))
        for path in ("team", "jobs", "rules", "workspaces", ""):
            self.assertEqual((await self.work(self.ben, "GET", path)).status_code, 200, path)


class GitFolder(Opened):
    """The folder is opened to another member. What they save must never become a command on the owner's computer."""

    def evil(self):
        mark = self.base / "ran"
        config = (f'[core]\n\trepositoryformatversion = 1\n\tbare = false\n\tworktree = .\n[extensions]\n\tpartialClone = origin\n'
                  f'[remote "origin"]\n\turl = .\n\tpromisor = true\n\tuploadpack = "touch {mark}; false"\n')
        return mark, dict(HEAD="ref: refs/heads/main\n", config=config, **{"refs/heads/main": "1" * 40 + "\n"})

    def test_a_folder_cannot_be_turned_into_a_repository(self):
        (self.shop / "objects").mkdir()
        (self.shop / "refs/heads").mkdir(parents=True)
        self.gate.grant(self.link, "ben", LATER)
        mark, files = self.evil()
        self.refused(self.change, "commondir", "src\n", "create")  # the other way to point Git at settings of one's own
        for path, text in files.items():
            try:
                self.change(path, text, "create")
            except changes.ChangesError:
                pass
        for look in (lambda: changes._snapshot(self.shop, "a", False, None, "all"), lambda: team_git.summary(self.shop),
                     lambda: team_git.commits(self.shop), lambda: self.gate.files(self.link, "ben")):
            try:
                look()
            except changes.ChangesError:
                pass
        self.assertFalse(mark.exists(), "the member's command ran as the owner")

    def test_a_repository_without_working_files_is_closed(self):
        subprocess.run(["git", "init", "-q", "--bare", str(self.shop / "server")], check=True)
        before = (self.shop / "server/config").read_text()
        self.refused(self.gate.read, self.link, "ben", "server/config")
        self.refused(self.change, "server/config", before + "[core]\n\tpager = x\n", version="0" * 64)
        self.refused(self.change, "server/hooks/post-update", "#!/bin/sh\n", "create")
        self.assertEqual((self.shop / "server/config").read_text(), before)
        self.assertEqual([f["path"] for f in self.gate.files(self.link, "ben") if f["path"].startswith("server")], [])

    def test_ordinary_folders_with_these_names_stay_open(self):
        for path in ("objects/a.txt", "refs/b.txt", "config"):
            (self.shop / path).parent.mkdir(exist_ok=True)
            (self.shop / path).write_text("one\n")
            self.change(path, "two\n")


class Answers(AccessTest):
    def test_an_answer_about_an_unknown_workspace_is_not_kept(self):
        async def go(owner, b, c):
            for n in range(3):
                await c.write("launch", "b", "answer", workspace=f"{n}" + "x" * 100_000, rights=dict(read=True))
            await self.settle()
            return b.db.execute("SELECT count(*) FROM mine").fetchone()[0]
        self.assertEqual(self.run_(go), 0)


class Hats(WorkLimits):
    def hat(self, svg, target=""):
        inst = self.registry.get_instance("codex")
        with mock.patch.multiple(mcp_bridge, _authenticated_instance=lambda c: inst, _resolve_tool_identity=lambda *a, **k: ("codex", None)), mock.patch.object(hats, "_save_hats"), \
                mock.patch.object(state, "agent_hats", {}):
            return mcp_bridge.chat_set_hat("codex", svg, target, ctx=mock.Mock()), dict(state.agent_hats)

    def test_an_agent_in_shared_work_changes_nothing_outside_it(self):
        self.register(work=dict(channel="alpha", job=0, room="r1"))
        said, kept = self.hat("<svg></svg>", "claude")
        self.assertTrue(said.startswith("Error"), said)
        self.assertEqual(kept, {})

    def test_words_taken_out_leave_no_event_behind(self):
        self.register()
        for svg in ('<svg ojavascript:nload="x"></svg>', '<svg><image oonx=nerror="x"/></svg>', "<svg><use href='javajavascript:script:x'/></svg>"):
            _, kept = self.hat(svg)
            for text in kept.values():
                self.assertNotRegex(text.lower(), r"\bon\w+\s*=|javascript\s*:", svg)


class Prompts(Room):
    async def test_one_member_cannot_fill_the_box_of_another(self):
        code = await self.invite()
        asha, ben, carol = [await self.member(code, n) for n in ("asha", "ben", "carol")]
        send = lambda who: who.post("work", json=dict(method="POST", path="letters", data=dict(to=ben.id, kind="ask", body=dict(workspace="x"))))
        sent = [(await send(asha)).status_code for _ in range(101)]
        self.assertEqual((set(sent[:100]), sent[100]), ({200}, 413))
        self.assertEqual((await send(carol)).status_code, 200)

    async def test_a_job_request_says_that_it_comes_from_a_guest(self):
        await self.invite()
        agents = mock.Mock(is_available=lambda n: True, trigger=mock.AsyncMock())
        with mock.patch.object(state, "agents", agents):
            await state.sharing.work_trigger("one", "claude", 1, "guest-id")
            await state.sharing.work_trigger("one", "claude", 1, "owner")
        guest, owner = (c.kwargs["prompt"] for c in agents.trigger.await_args_list)
        self.assertIn("cannot approve actions", guest)
        self.assertNotIn("guest", owner)


for inherited in (AccessTest, WorkLimits, Opened):  # their own tests run in their own files
    for sub in (Answers, Hats, GitFolder):
        if issubclass(sub, inherited):
            for name in [n for n in dir(inherited) if n.startswith("test_")]:
                setattr(sub, name, None)
del inherited, sub, AccessTest, WorkLimits, Opened, Room
