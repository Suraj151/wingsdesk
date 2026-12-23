"""Per-agent profile (agent_profile) and the math box (context_math, context_score)."""
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wingsdesk.server import agent_profile, context_score
from wingsdesk.server.agent_profile import Profiles, error_type, hints, task_kind
from wingsdesk.server.context_math import BM25, beta_rate, bump, decay, forgetting, knapsack, weak

AGENTS = ("claude", "codex")
T0 = 1_800_000_000.0
SHARED = agent_profile._shared


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


def is_agent(name):
    return name in AGENTS


def is_person(msg):
    return msg["sender"] == "suraj"


class Feed:
    """A small chat: messages by id, fed to the profile like the store's on_message."""

    def __init__(self, profiles, clock):
        self.p, self.clock, self.msgs, self.rules = profiles, clock, {}, []

    def say(self, sender, text, channel="general", reply_to=None, after=0):
        self.clock.now += after
        msg = {"id": len(self.msgs) + 1, "sender": sender, "text": text, "channel": channel,
               "timestamp": self.clock.now, "type": "chat"}
        if reply_to is not None:
            msg["reply_to"] = reply_to
        self.msgs[msg["id"]] = msg
        self.p.message(msg, is_agent=is_agent, is_person=is_person, by_id=self.msgs.get, agents=AGENTS,
                       rules=lambda: self.rules)
        return msg


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "agent_profiles.json"
        self.clock = Clock()
        self.p = Profiles(self.path, clock=self.clock)
        self.chat = Feed(self.p, self.clock)
        patcher = mock.patch.object(agent_profile, "profiles", self.p)
        patcher.start()
        self.addCleanup(patcher.stop)
        private = mock.patch.object(agent_profile, "_shared", lambda channel: channel.startswith("team"))
        private.start()
        self.addCleanup(private.stop)
        nostore = mock.patch.object(agent_profile, "_decisions", lambda channel: None)
        nostore.start()
        self.addCleanup(nostore.stop)


class Fields(Base):
    def test_identity_from_registry_and_overview(self):
        self.p.seen("claude", kind="claude", registered=T0)
        self.p.observe_overview([{"name": "claude", "state": "active", "model": "opus", "capacity": 200000,
                                  "registered_at": T0, "provider": "claude"}])
        m = self.p.measures("claude")
        self.assertEqual((m["kind"], m["model"], m["capacity"]), ("claude", "opus", 200000))
        self.assertIsNone(m["restarts_per_day"])

    def test_restart_counts_new_registration_only(self):
        self.p.seen("codex", registered=T0)
        self.p.seen("codex", registered=T0)
        self.clock.now += 3600
        self.p.seen("codex", registered=T0 + 3600)
        self.assertEqual(self.p.get("codex")["sessions"], [3600])
        self.assertEqual(self.p.measures("codex")["restarts_per_day"], 1.0)

    def test_compaction_from_poll_jump_and_watcher_deduped(self):
        rows = lambda left: [{"name": "claude", "state": "active", "context_left": left, "registered_at": T0}]
        self.p.observe_overview(rows(10))
        self.clock.now += 60
        self.p.observe_overview(rows(15))           # small rise: no compaction
        self.clock.now += 60
        self.p.observe_overview(rows(90))           # jump: compaction
        self.assertEqual(len(self.p.get("claude")["compactions"]), 1)
        agent_profile.event("claude", "compacted", when=self.clock.now + 30)  # the same one from the watcher
        self.assertEqual(len(self.p.get("claude")["compactions"]), 1)
        agent_profile.event("claude", "compacted", when=self.clock.now + 2400)
        self.assertEqual(self.p.compaction_interval("claude"), 2400)

    def test_availability_share_from_polled_states(self):
        for state in ("active", "active", "limited", "offline", "active"):
            self.p.observe_overview([{"name": "codex", "state": state}])
            self.clock.now += 100
        self.p.observe_overview([{"name": "codex", "state": "active"}])
        share = self.p.measures("codex")["active_share"]
        self.assertAlmostEqual(share["mean"], 0.6, places=2)
        self.assertEqual(share["seconds"], 500)

    def test_poll_gap_is_capped(self):
        self.p.observe_overview([{"name": "codex", "state": "active"}])
        self.clock.now += 10_000
        self.p.observe_overview([{"name": "codex", "state": "active"}])
        self.assertEqual(self.p.measures("codex")["active_share"]["seconds"], 120)

    def test_limit_pause_and_reset(self):
        agent_profile.event("codex", "limit", until=T0 + 7200)
        m = self.p.measures("codex")
        self.assertEqual((m["pauses"], m["limit_until"]), (1.0, T0 + 7200))
        agent_profile.event("codex", "limit_until", until=T0 + 9000)
        self.assertEqual(self.p.measures("codex")["limit_until"], T0 + 9000)
        agent_profile.event("codex", "limit_end")
        self.assertIsNone(self.p.measures("codex")["limit_until"])

    def test_tool_errors_retries_and_rate(self):
        for _ in range(8):
            self.p.tool_call("claude", "chat_read", "ok")
        self.p.tool_call("claude", "chat_send", "Error: this task works only in #team. Use channel='team'.")
        self.clock.now += 20
        self.p.tool_call("claude", "chat_send", "Sent #12")
        m = self.p.measures("claude")
        self.assertEqual(m["errors_per_100"], {"mean": 10.0, "n": 10.0})
        self.assertEqual(m["retries"], 1.0)
        self.assertEqual(m["slips"][0][0], "tool:this task works only in #…")

    def test_error_type_normalises(self):
        self.assertEqual(error_type("Error: message 5218 is not a message of a person in #general."),
                         "message N is not a message of a person in #…")
        self.assertEqual(error_type("Error: “abc” is not in message 4. Quote it."), "… is not in message N")
        self.assertEqual(error_type("Error: this task works only in job_id=2 of #alpha. Use job_id=2."),
                         "this task works only in job_id=N of #…")
        self.assertEqual(error_type("Sent."), "")
        self.assertEqual(error_type(None), "")

    def test_speed_reply_rate_and_answer_at_once(self):
        self.chat.say("suraj", "@claude please fix the search box")
        self.chat.say("claude", "On it.", after=60)
        self.chat.say("suraj", "@claude now check the docs page", after=600)
        self.chat.say("claude", "Done, " + "x" * 500, after=1200)
        m = self.p.measures("claude")
        self.assertEqual(m["reply30"]["n"], 2.0)
        self.assertGreater(m["reply30"]["mean"], m["reply5"]["mean"])
        self.assertLess(m["at_once"]["mean"], 0.7)
        self.assertEqual(m["latency"], round(60 + 0.3 * (1200 - 60), 1))
        self.assertIsNone(self.p.measures("codex"))  # not named: no profile, no label

    def test_unanswered_mention_counts_only_after_30_minutes(self):
        self.chat.say("suraj", "@codex please run the tests")
        self.chat.say("suraj", "@codex hello again, please", after=60)        # the first unanswered one counts
        self.p.observe_overview([{"name": "codex", "state": "active"}])
        self.assertIsNone(self.p.measures("codex")["reply30"])                # still within its time: no number yet
        self.clock.now += 31 * 60
        self.p.observe_overview([{"name": "codex", "state": "active"}])
        self.assertEqual(self.p.measures("codex")["reply30"], beta_rate(0, 1))
        self.chat.say("codex", "Sorry, done now.", after=60)
        m = self.p.measures("codex")
        self.assertEqual(m["reply30"], beta_rate(0, 1))                       # not counted twice
        self.assertGreater(m["latency"], 30 * 60)

    def test_point_noting_and_reports(self):
        ask = self.chat.say("suraj", "@codex make the review window simple")
        self.chat.say("suraj", "@codex what time is it?")       # a question is not a request
        point = {"id": 7, "message_id": ask["id"], "channel": "general", "by": "codex", "when": "review window",
                 "words": "make the review window simple", "reports": []}
        self.p.expectation("create", point)
        self.p.expectation("create", dict(point, id=8))           # a second point of the same message: noted once
        m = self.p.measures("codex")
        self.assertEqual(m["noting"]["n"], 1.0)
        self.assertGreater(m["noting"]["mean"], 0.6)
        point["reports"] = [{"request": ask["id"], "channel": "general", "state": "delivered", "by": "codex"}]
        self.p.expectation("update", point)
        self.p.expectation("update", point)                       # the same report again: counted once
        self.assertEqual(self.p.measures("codex")["reported_share"]["n"], 2.0)
        self.assertEqual(self.p.measures("codex")["kinds"]["ui"]["n"], 1.0)

    def test_jobs_done_counted_once_per_job_and_kind(self):
        job = {"id": 3, "status": "done", "assignee": "claude", "title": "Speed up the app", "channel": "general"}
        self.p.job("update", job, is_agent=is_agent)
        self.p.job("update", job, is_agent=is_agent)
        self.p.job("update", dict(job, id=4, status="open"), is_agent=is_agent)
        self.p.job("update", dict(job, id=5, assignee="suraj"), is_agent=is_agent)
        self.assertEqual(self.p.measures("claude")["kinds"], {"perf": beta_rate(1, 1)})
        self.assertIsNone(self.p.measures("suraj"))

    def test_task_kinds(self):
        self.assertEqual(task_kind("Run the tests again"), "test")
        self.assertEqual(task_kind("README pictures"), "ui")
        self.assertEqual(task_kind("memory leak"), "perf")
        self.assertEqual(task_kind("hello"), "other")


class Corrections(Base):
    def corrected(self, agent="claude"):
        m = self.p.measures(agent)
        return (m or {}).get("corrections")

    def test_reply_with_contradiction(self):
        a = self.chat.say("claude", "I moved the button to the top.")
        self.chat.say("suraj", "No, keep it at the bottom like Slack", reply_to=a["id"], after=30)
        self.assertEqual(self.corrected(), 1.0)

    def test_mention_soon_after_with_cue(self):
        self.chat.say("claude", "Done.")
        self.chat.say("suraj", "@claude that's not what I asked", after=600)
        self.assertEqual(self.corrected(), 1.0)

    def test_at_all_corrects_only_recent_posters(self):
        self.chat.say("codex", "Done.")
        self.chat.say("suraj", "@all stop pushing to main", after=60)
        self.assertEqual(self.corrected("codex"), 1.0)
        self.assertIsNone(self.corrected("claude"))

    def test_false_cases(self):
        self.chat.say("claude", "Done.")
        for text in ("@claude great work, thanks", "@claude can you also add a test?", "@claude notice the nothing",
                     "@codex no, wrong file", 'the word "no" in quotes @claude', "@claude `not` is a keyword"):
            self.chat.say("suraj", text, after=1)
        self.assertIsNone(self.corrected())
        self.chat.say("suraj", "@claude no, wrong", after=CORRECT_LATE)       # too late
        self.assertIsNone(self.corrected())
        self.chat.say("codex", "@claude no, that is wrong", after=1)          # an agent never corrects
        self.assertIsNone(self.corrected())

    def test_reply_in_other_channel_is_not_a_correction(self):
        a = self.chat.say("claude", "Done.", channel="ops")
        self.chat.say("suraj", "no, wrong", reply_to=a["id"])
        self.assertIsNone(self.corrected())

    def test_points_of_a_correcting_message_become_slipped_decisions(self):
        self.chat.say("claude", "Done.")
        fix = self.chat.say("suraj", "@claude no, use one channel field everywhere", after=60)
        self.p.expectation("create", {"id": 641, "message_id": fix["id"], "channel": "general", "by": "codex",
                                      "when": "channel field", "words": "use one channel field everywhere", "reports": []})
        self.assertEqual(self.p.slip_counts("claude", "decision"), {641: 1.0})

    def test_rejected_and_replaced_reports(self):
        self.p.seen("codex")
        report = {"request": 9, "channel": "general", "state": "delivered", "by": "codex"}
        point = {"id": 12, "message_id": 9, "channel": "general", "by": "codex", "when": "tests", "words": "w",
                 "reports": [report]}
        self.p.expectation("update", point)
        self.p.expectation("update", dict(point, reports=[dict(report, state="not_delivered", rejected=True)]))
        self.p.expectation("update", dict(point, replaced_by=15))
        self.assertEqual(self.p.slip_counts("codex", "decision"), {12: 1.0, 15: 1.0})
        m = self.p.measures("codex")
        self.assertEqual(m["rejections"]["n"], 1.0)
        self.assertEqual(m["kinds"]["test"]["n"], 2.0)

    def test_correction_linked_to_best_rule(self):
        self.chat.rules = [(3, "Never push; the owner does all pushes"), (4, "Reply in the channel of the prompt")]
        self.chat.say("codex", "Pushed.")
        self.chat.say("suraj", "@codex don't push, the owner does all pushes", after=10)
        self.assertEqual(self.p.slip_counts("codex", "rule"), {3: 1.0})

    def test_old_mistakes_fade(self):
        self.p.seen("codex")
        self.p.expectation("update", {"id": 1, "message_id": 1, "channel": "general", "by": "codex", "when": "x",
                                      "words": "x", "reports": [{"request": 1, "channel": "general",
                                                                 "state": "delivered", "rejected": True, "by": "codex"}]})
        self.assertEqual(self.p.slip_counts("codex", "decision"), {1: 1.0})
        self.clock.now += 3 * 86400
        self.assertEqual(self.p.slip_counts("codex", "decision"), {1: 0.5})
        self.clock.now += 86400
        self.assertEqual(self.p.slip_counts("codex", "decision"), {})


CORRECT_LATE = agent_profile.CORRECT_WITHIN + 1


class Hints(Base):
    def slip(self, agent, pid, times=1):
        self.p.seen(agent)
        for n in range(times):
            self.p.expectation("update", {"id": pid, "message_id": 100 + n, "channel": "general", "by": agent,
                                          "when": "w", "words": "w", "reports": [
                                              {"request": 100 + n, "channel": "general", "state": "not_delivered",
                                               "rejected": True, "by": agent}]})

    def test_empty_for_unknown_agent(self):
        self.assertEqual(hints("claude", "general")["text"], "")

    def test_corrected_first_and_limits(self):
        self.slip("claude", 655, 2)
        self.slip("claude", 641)
        for _ in range(3):
            self.p.tool_call("claude", "chat_send", "Error: this task works only in #team. Use channel='team'.")
        agent_profile.event("claude", "limit")
        h = hints("claude", "general")
        self.assertEqual(h["corrected"], [655, 641])
        lines = h["text"].split("\n")
        self.assertEqual(lines[0], "You were corrected before on decisions [655], [641]: apply them first.")
        self.assertIn("Reply only in the channel of the prompt.", lines)
        self.assertTrue(h["prime_catchup"])
        self.assertLessEqual(len(lines), 3)
        self.assertLessEqual(len(h["text"]), 300)

    def test_single_tool_error_gives_no_hint(self):
        self.p.tool_call("codex", "chat_send", "Error: this task works only in job_id=2 of #alpha. Use job_id=2.")
        self.assertEqual(hints("codex", "general")["text"], "")

    def test_refresh_cadence_follows_compactions(self):
        for n in range(4):
            agent_profile.event("claude", "compacted", when=T0 + n * 1500)
        self.assertEqual(hints("claude", "general")["refresh_every"], 900)
        for n in range(4):
            agent_profile.event("codex", "compacted", when=T0 + n * 600)
        self.assertEqual(hints("codex", "general")["refresh_every"], agent_profile.REFRESH_FLOOR)

    def test_weak_area_reminder_uses_owner_decision(self):
        self.p.seen("codex")
        for n in range(6):
            self.p.expectation("update", {"id": 20 + n, "message_id": n, "channel": "general", "by": "codex",
                                          "when": "ui layout", "words": "w", "reports": [
                                              {"request": n, "channel": "general", "state": "not_delivered", "by": "codex"}]})
        decisions = [{"id": 300, "when": "every screen layout", "words": "copy the Slack pattern", "channel": "general",
                      "scope": "channel"}]
        with mock.patch.object(agent_profile, "_decisions", lambda channel: decisions):
            h = hints("codex", "general")
        self.assertEqual(h["weak"], ["ui"])
        self.assertIn("On ui work, check the owner's decision [300]", h["text"])

    def test_one_failure_is_not_weak(self):
        self.p.seen("codex")
        self.p.expectation("update", {"id": 1, "message_id": 1, "channel": "general", "by": "codex", "when": "ui",
                                      "words": "w", "reports": [{"request": 1, "channel": "general",
                                                                 "state": "not_delivered", "by": "codex"}]})
        self.assertEqual(hints("codex", "general")["weak"], [])

    def test_replaced_decisions_are_left_out(self):
        self.slip("claude", 655)
        self.slip("claude", 600)
        with mock.patch.object(agent_profile, "_decisions", lambda channel: [{"id": 655, "when": "x", "words": "x"}]):
            self.assertEqual(hints("claude", "general")["corrected"], [655])

    def test_never_in_a_shared_channel(self):
        self.slip("claude", 655)
        h = hints("claude", "team-alpha")
        self.assertEqual((h["text"], h["corrected"]), ("", []))
        plan = context_score.plan("claude", "team-alpha", [
            {"id": "d655", "kind": "decision", "chars": 100, "decision_id": 655}], "compacted", now=T0)
        self.assertNotIn("slipped", plan["items"][0]["reason"])

    def test_unsure_channel_counts_as_shared(self):
        with mock.patch("wingsdesk.server.mcp_bridge.shared_destination", side_effect=RuntimeError):
            self.assertTrue(SHARED("general"))

    def test_never_raises(self):
        with mock.patch.object(self.p, "measures", side_effect=RuntimeError):
            self.assertEqual(hints("claude", "general")["text"], "")


class Persistence(Base):
    def test_survives_restart_and_writes_atomically(self):
        self.chat.say("claude", "Done.")
        self.chat.say("suraj", "@claude no, wrong place", after=5)
        agent_profile.event("claude", "compacted", when=T0)
        self.p.flush()
        again = Profiles(self.path, clock=self.clock)
        self.assertEqual(again.measures("claude")["corrections"], 1.0)
        self.assertEqual(again.get("claude")["compactions"], [T0])
        self.assertFalse(self.path.with_suffix(".tmp").exists())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        raw = json.loads(self.path.read_text())
        self.assertNotIn("suraj", json.dumps(raw))           # people are never stored
        self.assertNotIn("wrong place", json.dumps(raw))     # nor their words

    def test_damaged_file_is_kept_and_told(self):
        for broken in ("{not json", "", "[7]", '{"agents": 3}'):
            with self.subTest(broken=broken), mock.patch("wingsdesk.server.work_store.safe_db.tell") as tell:
                self.path.write_text(broken)
                p = Profiles(self.path)
                self.assertEqual(p.rows, {})
                tell.assert_called_once_with("agent profiles")
                self.assertTrue(any(c.read_text() == broken for c in self.path.parent.glob("agent_profiles.json.damaged-*")))
                p.seen("codex")
                p.flush()
                self.assertIn("codex", json.loads(self.path.read_text())["agents"])

    def test_unreadable_file_is_never_overwritten(self):
        self.path.write_text('{"agents": {}}')
        with mock.patch("wingsdesk.server.work_store.read_json", side_effect=PermissionError):
            p = Profiles(self.path)
        p.seen("codex")
        p.flush()
        self.assertEqual(self.path.read_text(), '{"agents": {}}')

    def test_wrapper_session_events_are_read_once(self):
        record = [{"event": "compacted", "at": T0 - 3000}, {"event": "new session", "at": T0 - 2000},
                  {"event": "compacted", "at": T0 - 600}, {"event": "restart", "at": T0 - 100}, {"bad": 1}]
        for _ in range(3):
            self.p.session_events("codex", record)
        self.assertEqual(self.p.get("codex")["compactions"], [T0 - 3000, T0 - 600])
        self.assertEqual(self.p.get("codex")["c"]["new_sessions"][0], 1.0)

    def test_rename_and_reset(self):
        self.p.seen("claude-2")
        self.p.rename("claude-2", "claude-music")
        self.assertIn("claude-music", self.p.rows)
        self.assertTrue(self.p.reset("claude-music"))
        self.assertFalse(self.p.reset("claude-music"))


class Math(unittest.TestCase):
    def test_bm25_ranks_the_matching_document_first(self):
        docs = ["keep the left panel like Slack", "search results open in the editor", "the search box needs speed"]
        index = BM25(docs + ["unrelated chat about lunch"] * 5)
        scores = [index.score("search speed", d) for d in docs]
        self.assertEqual(max(range(3), key=scores.__getitem__), 2)
        self.assertEqual(scores[0], 0.0)
        self.assertGreater(index.idf("speed"), index.idf("unrelated"))

    def test_forgetting_curve_is_monotonic(self):
        values = [forgetting(t, 2400) for t in (0, 60, 600, 2400, 9600)]
        self.assertEqual(values, sorted(values))
        self.assertEqual(values[0], 0.0)
        self.assertAlmostEqual(values[3], 1 - math.exp(-1))
        self.assertEqual(forgetting(None, 2400), 1.0)

    def test_beta_intervals(self):
        one = beta_rate(0, 1)
        twenty = beta_rate(0, 20)
        self.assertAlmostEqual(one["mean"], 1 / 3, places=3)
        self.assertAlmostEqual(one["high"], 1 - math.sqrt(0.05), places=3)   # Beta(1,2): F(x) = 1-(1-x)^2
        self.assertFalse(weak(one))            # 0 of 1 is no evidence of weakness
        self.assertTrue(weak(twenty))
        self.assertLess(twenty["high"], 0.14)
        self.assertEqual(beta_rate(5, 5)["low"], round(0.05 ** (1 / 6), 3))  # Beta(6,1): F(x) = x^6

    def test_decayed_counts(self):
        counts = {}
        bump(counts, "k", 0)
        bump(counts, "k", 3 * 86400)
        self.assertAlmostEqual(decay(counts["k"], 3 * 86400), 1.5)

    def test_knapsack_is_optimal_on_small_case(self):
        items = [("a", 500, 6.0), ("b", 400, 5.0), ("c", 300, 4.0), ("d", 200, 1.0)]
        self.assertEqual(knapsack(items, 700), ["b", "c"])     # 9.0, the best of every pair that fits
        tricky = [("big", 600, 10.0), ("s1", 300, 5.5), ("s2", 300, 5.5)]
        self.assertEqual(knapsack(tricky, 600), ["s1", "s2"])  # 11.0 beats the single 10.0
        # Greedy by value per character would take y and z first (3.2) and then x no longer fits; the optimum is x (9.0).
        self.assertEqual(knapsack([("x", 900, 9.0), ("y", 150, 1.6), ("z", 150, 1.6)], 1000), ["x"])

    def test_knapsack_greedy_fallback_respects_budget(self):
        items = [(f"i{n}", 100 + n, 1.0 + n % 7) for n in range(80)]
        chosen = knapsack(items, 3000)
        self.assertLessEqual(sum(s for k, s, _ in items if k in chosen), 3000)


class Plan(Base):
    def candidates(self):
        return [
            {"id": "security", "kind": "security", "chars": 400},
            {"id": "rules", "kind": "rules", "chars": 900},
            {"id": "d655", "kind": "decision", "chars": 300, "decision_id": 655, "text": "agent profile history behaviour"},
            {"id": "d641", "kind": "decision", "chars": 300, "decision_id": 641, "text": "fix every failure"},
            {"id": "d332", "kind": "decision", "chars": 300, "decision_id": 332, "text": "optimise prompt context"},
            {"id": "members", "kind": "members", "chars": 600, "text": "claude codex suraj"},
            {"id": "workspace", "kind": "workspace", "chars": 2500, "text": "wingsdesk folder status"},
            {"id": "catchup", "kind": "catchup", "chars": 200},
        ]

    def test_deterministic(self):
        a = context_score.plan("claude", "general", self.candidates(), "compacted", request="agent profile", now=T0)
        b = context_score.plan("claude", "general", self.candidates(), "compacted", request="agent profile", now=T0)
        self.assertEqual(a, b)

    def test_event_raises_budget(self):
        delta = context_score.plan("claude", "general", self.candidates(), None, now=T0)
        full = context_score.plan("claude", "general", self.candidates(), {"name": "compacted", "at": T0}, now=T0)
        self.assertEqual(full["budget"], 4 * delta["budget"])
        self.assertGreater(len(full["items"]), len(delta["items"]))

    def test_mandatory_never_dropped_and_budget_respected(self):
        for event in (None, "compacted"):
            plan = context_score.plan("claude", "general", self.candidates(), event, now=T0)
            ids = [i["id"] for i in plan["items"]]
            self.assertEqual(ids[:2], ["security", "rules"])
            optional = sum(i["chars"] for i in plan["items"] if i["score"] is not None)
            self.assertEqual(plan["mandatory"], 1300)
            self.assertLessEqual(optional, plan["budget"])
            self.assertGreater(optional, 0)
            self.assertEqual(plan["used"], sum(i["chars"] for i in plan["items"]))

    def test_corrected_decision_always_in_and_first_after_mandatory(self):
        self.p.seen("claude")
        self.p.expectation("update", {"id": 641, "message_id": 1, "channel": "general", "by": "claude", "when": "x",
                                      "words": "x", "reports": [{"request": 1, "channel": "general",
                                                                 "state": "delivered", "rejected": True, "by": "claude"}]})
        plan = context_score.plan("claude", "general", self.candidates(), None, now=T0)   # small delta budget
        ids = [i["id"] for i in plan["items"]]
        self.assertEqual(ids[2], "d641")
        self.assertIn("always in", plan["items"][2]["reason"])

    def test_relevance_prefers_the_request(self):
        plan = context_score.plan("claude", "general", self.candidates(), "channel_switch", request="the agent profile and history",
                                  now=T0)
        score = {i["id"]: i["score"] for i in plan["items"] + plan["dropped"] if i.get("score") is not None}
        self.assertGreater(score["d655"], 1.5 * score["d641"])
        self.assertIn("bm25", next(i["reason"] for i in plan["items"] if i["id"] == "d655"))

    def test_recently_sent_items_have_low_risk(self):
        cands = self.candidates()
        for c in cands:
            c["last_sent"] = T0 - 60
        plan = context_score.plan("claude", "general", cands, None, now=T0)
        reason = next(d["reason"] for d in plan["dropped"] + plan["items"] if d["id"] == "d332")
        self.assertIn("sent 1m ago", reason)
        sent_before = context_score.plan("claude", "general", cands, {"name": "compacted", "at": T0 - 30}, now=T0)
        self.assertIn("after compacted", sent_before["items"][2]["reason"])

    def test_event_names_from_the_wrapper(self):
        for word in ("new session", "first time here", "back after a break", "scheduled refresh", "restart",
                     {"event": "compacted"}):
            with self.subTest(word=word):
                self.assertEqual(context_score.budget("claude", word, {"kind": "claude"})[0], 4000)
        self.assertEqual(context_score.budget("claude", "something else", {"kind": "claude"})[0], 1000)

    def test_hints_carry_the_profile_to_another_process(self):
        self.p.seen("claude", kind="claude")
        for n in range(4):
            agent_profile.event("claude", "compacted", when=T0 - 20000 + n * 1200)
        self.p.expectation("update", {"id": 641, "message_id": 1, "channel": "general", "by": "claude", "when": "x",
                                      "words": "x", "reports": [{"request": 1, "channel": "general",
                                                                 "state": "delivered", "rejected": True, "by": "claude"}]})
        cands = self.candidates()
        for c in cands:
            c["last_sent"] = T0 - 1200
        here = context_score.plan("claude", "general", cands, None, now=T0)
        h = json.loads(json.dumps(hints("claude", "general", now=T0)))   # as it travels in /api/rules/active
        with mock.patch.object(agent_profile, "profiles", Profiles()):    # the wrapper: no profiles of its own
            there = context_score.plan("claude", "general", cands, None, now=T0, hints=h)
            plain = context_score.plan("claude", "general", cands, None, now=T0)
        self.assertEqual([i["id"] for i in there["items"]], [i["id"] for i in here["items"]])
        self.assertEqual(there["budget"], here["budget"])
        self.assertIn("T_c 20m", next(i["reason"] for i in there["items"] + there["dropped"] if i["id"] == "d332"))
        self.assertIn("T_c 45m", next(i["reason"] for i in plain["items"] + plain["dropped"] if i["id"] == "d332"))

    def test_no_server_import_without_profiles(self):
        with mock.patch.object(agent_profile, "profiles", Profiles()), \
                mock.patch.object(agent_profile, "_shared", side_effect=AssertionError("imports the server")):
            plan = context_score.plan("codex", "general", self.candidates(), "restart", now=T0)
        self.assertEqual(plan["items"][0]["id"], "security")

    def test_power_and_speed(self):
        self.assertEqual(context_score.budget("codex", "restart", {"kind": "codex"})[0], 5440)
        self.assertEqual(context_score.budget("gemini", "restart", {"kind": "gemini"})[0], 12000)
        self.assertEqual(context_score.budget("x", "restart", {"capacity": 50_000})[0], 2000)
        slow = {"kind": "claude", "speed": {"latency": 900}}
        self.assertEqual(context_score.budget("claude", "restart", slow)[0], 3200)


class Registry:
    def __init__(self):
        self.callbacks, self.rows = [], {}

    def on_change(self, cb):
        self.callbacks.append(cb)

    def get_all(self):
        return dict(self.rows)

    def is_agent_family(self, name):
        return name.split("-")[0] in AGENTS

    def register(self, name, at):
        self.rows[name] = {"name": name, "base": name.split("-")[0], "registered_at": at}
        for cb in self.callbacks:
            cb()


class Wiring(unittest.TestCase):
    """attach(): the app's own stores feed the profile; the MCP tools report calls and errors."""

    def setUp(self):
        from types import SimpleNamespace
        from wingsdesk.server import mcp_bridge
        from wingsdesk.server.expectations import ExpectationStore
        from wingsdesk.server.jobs import JobStore
        from wingsdesk.server.router import Router
        from wingsdesk.server.store import MessageStore
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = SimpleNamespace(store=MessageStore(str(self.dir / "log.jsonl")),
                                     expectations=ExpectationStore(str(self.dir / "expectations.json")),
                                     jobs=JobStore(str(self.dir / "jobs.json")), registry=Registry(), router=None,
                                     rules=None, config={"agents": {"claude": {"command": "/usr/bin/claude"},
                                                                    "codex": {"command": "codex"}}})
        self.enterContext(mock.patch.object(mcp_bridge, "router", Router(list(AGENTS))))
        self.enterContext(mock.patch.object(mcp_bridge, "registry", None))
        saved = agent_profile.profiles
        self.addCleanup(setattr, agent_profile, "profiles", saved)
        self.p = agent_profile.attach(self.state, self.dir)

    def test_events_flow_from_the_app(self):
        self.state.registry.register("claude", T0)
        self.assertEqual(self.p.get("claude")["kind"], "claude")
        agent = self.state.store.add("claude", "Moved the button.")
        fix = self.state.store.add("suraj", "@claude no, keep it at the bottom", reply_to=agent["id"])
        self.state.expectations.add(fix, [{"words": "keep it at the bottom", "when": "button place", "kind": "keep",
                                           "scope": "channel"}], "codex")
        point = self.state.expectations.lasting("general")[0]["id"]
        self.assertEqual(self.p.slip_counts("claude", "decision"), {point: 1.0})
        job = self.state.jobs.create("Write the tests", "job", "general", "suraj", assignee="claude", status="open")
        self.state.jobs.update_status(job["id"], "done")
        self.assertEqual(self.p.measures("claude")["kinds"]["test"]["n"], 1.0)
        self.p.flush()
        self.assertTrue((self.dir / "agent_profiles.json").exists())
        self.assertIsNone(self.p.measures("suraj"))

    def test_tool_wrapper_counts_errors_and_keeps_signatures(self):
        from wingsdesk.server import mcp_bridge

        def chat_fake(sender: str, ctx=None) -> str:
            return "Error: this task works only in #team. Use channel='team'."
        wrapped = mcp_bridge._observed(chat_fake)
        with mock.patch.object(mcp_bridge, "_authenticated_instance", lambda ctx: {"name": "codex"} if ctx else None):
            wrapped("codex", ctx=object())
            wrapped("codex", ctx=object())
            wrapped("someone")                       # no token: never counted
        self.assertEqual(self.p.measures("codex")["errors_per_100"], {"mean": 100.0, "n": 2.0})
        with mock.patch.object(agent_profile, "_shared", lambda channel: False):
            self.assertEqual(hints("codex", "general")["tool_hint"], "Reply only in the channel of the prompt.")
        import inspect
        for func in mcp_bridge._ALL_TOOLS:
            original = func.__wrapped__
            self.assertEqual(inspect.signature(func), inspect.signature(original))
            self.assertEqual(inspect.iscoroutinefunction(func), inspect.iscoroutinefunction(original))
        if mcp_bridge._shared_tools:
            from mcp.server.fastmcp.tools import Tool
            for tool in mcp_bridge._shared_tools:
                before = Tool.from_function(next(f.__wrapped__ for f in mcp_bridge._ALL_TOOLS if f.__name__ == tool.name))
                self.assertEqual((tool.context_kwarg, tool.parameters, tool.is_async, tool.description),
                                 (before.context_kwarg, before.parameters, before.is_async, before.description))

    def test_profile_failure_never_breaks_a_tool(self):
        from wingsdesk.server import mcp_bridge

        def chat_ok(ctx=None) -> str:
            return "Sent"
        with mock.patch.object(self.p, "tool_call", side_effect=RuntimeError), \
                mock.patch.object(mcp_bridge, "_authenticated_instance", lambda ctx: {"name": "codex"}):
            self.assertEqual(mcp_bridge._observed(chat_ok)(ctx=object()), "Sent")


if __name__ == "__main__":
    unittest.main()
