#!/usr/bin/env python3
# Tests for backlog.py. Run: python3 lib/backlog.test.py
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backlog  # noqa: E402

ROWS = [
    ["a1", "human-click", "open", "", "2026-12-10T05:53:22Z", "mark-brannan/workshop",
     "**K2 back panel: chute screws**: two heads? ([dims](https://example.com/d#chute)) est: 2 min. id: a1"],
    ["a2", "human-ruling", "blocked", "", "2026-10-22T11:57:25Z", "symphony", "**D1 Address**: decide. id: a2"],
    ["a3", "human-ruling", "ready", "", "2026-11-01T00:00:00Z", "mark-brannan/symphony", "**D2 Phone**: decide."],
    ["a4", "agent", "ready", "", "2026-11-01T00:00:00Z", "mark-brannan/workshop", "**Not yours**"],
    ["a5", "human-click", "ready", "", "2026-11-01T00:00:00Z", "-", "plain brief with no bold title"],
]


NOW = __import__("datetime").datetime(2026, 12, 21, tzinfo=__import__("datetime").timezone.utc)


def items(rows, known=None, **kw):
    """The page's items by id."""
    cards = backlog.parse(rows)
    backlog.grade(cards, known or {})
    return {i["id"]: i for i in backlog.page_items(backlog.Board(cards, **kw), NOW)}


class Backlog(unittest.TestCase):
    def test_every_owner_is_kept_and_an_unknown_one_dropped(self):
        rows = ROWS + [["a6", "someone", "open", "", "2026-11-01T00:00:00Z", "-", "**x**"]]
        self.assertEqual([c["id"] for c in backlog.parse(rows)], ["a1", "a2", "a3", "a4", "a5"])

    def test_title_link_and_estimate_come_from_the_brief(self):
        c = backlog.parse(ROWS)[0]
        self.assertEqual((c["title"], c["link"], c["est"]),
                         ("K2 back panel: chute screws", "https://example.com/d#chute", "2 min"))

    def test_a_title_is_never_a_link_and_each_link_says_what_it_points_at(self):
        rows = [["1797000000aa", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "o/claude",
                 "**Keep the cap?** — keep it ([the PR](https://github.com/o/claude/pull/619), "
                 "[findings](https://github.com/o/s/blob/main/state/x/2026-findings.md)) "
                 "default: keep undo: revert risk: none Checkpoint: https://github.com/o/s/blob/HEAD/state/global/log/auto/a.md"]]
        c = backlog.parse(rows)[0]
        self.assertEqual([(k["kind"], k["name"]) for k in c["links"]],
                         [("pull request", "claude#619: the PR"), ("document", "findings (2026-findings.md)"),
                          ("where the session left off", "checkpoint")])

    def test_a_card_shows_its_question_and_what_happens_unanswered(self):
        rows = [["1797000000aa", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "-",
                 "**Price** — is it $4.99 on both stores? ([plan](https://example.com/p)) default: yes, $4.99 "
                 "undo: console edit until: 2026-12-01 risk: revenue mix est: 3 min id: 1797000000aa"]]
        c = backlog.parse(rows)[0]
        self.assertEqual((c["ask"], c["default"], c["undo"], c["due"], c["est"]),
                         ("is it $4.99 on both stores?", "yes, $4.99", "console edit", "2026-12-01", "3 min"))
        i = items(rows)["1797000000aa"]
        self.assertEqual((i["default"], i["due"], i["late"], i["min"]), ("yes, $4.99", "2026-12-01", True, 3))

    def test_a_card_whose_until_has_not_come_waits_and_a_blocked_one_is_parked(self):
        rows = [["1797000000aa", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "-", "**Soon** — a? until: 2026-12-01"],
                ["1797000000ab", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "-", "**Later** — b? until: 2999-01-01"],
                ["1797000000ac", "human-ruling", "blocked", "", "2026-12-10T00:00:00Z", "-", "**Held** — c?"]]
        self.assertEqual({i["title"]: i["lane"] for i in items(rows).values()},
                         {"Soon": "decide", "Later": "waiting", "Held": "waiting"})

    def test_a_session_pickup_is_marked_and_a_cards_own_estimate_prices_it(self):
        rows = [["1797000000aa", "agent", "open", "", "2026-12-10T00:00:00Z", "o/r", "**fix-x session 8499788a**: Checkpoint: https://e.com/log/a.md"],
                ["1797000000ab", "agent", "ready", "", "2026-12-10T00:00:00Z", "o/r", "**Do the thing**: Estimate $8.00. Model: sonnet, effort medium."]]
        got = items(rows)
        self.assertTrue(got["1797000000aa"]["pickup"])
        self.assertEqual((got["1797000000ab"]["lo"], got["1797000000ab"]["hi"]), (8, 8))

    def test_a_card_with_no_home_is_global(self):
        self.assertEqual(items(ROWS)["a5"]["repo"], "global")

    def test_one_repo_written_two_ways_is_one_group(self):
        self.assertEqual({backlog._group(c) for c in backlog.parse(ROWS) if c["id"] in ("a2", "a3")}, {"symphony"})

    def test_repo_filter_keeps_a_repo_written_either_way(self):
        fake = type(sys)("state")
        fake.item_rows = lambda: (ROWS, None)
        fake.ruling_readiness = lambda brief: "ready"
        fake.state_dir_or_none = lambda: None
        fake.items_dir = lambda: "/nowhere"
        real = sys.modules.get("state")
        sys.modules["state"] = fake
        rate = mock.patch.object(backlog, "session_rate", lambda: None)
        rate.start()
        self.addCleanup(rate.stop)
        try:
            for want in ("symphony", "mark-brannan/symphony", "Mark-Brannan/Symphony"):
                got = backlog.load(want)
                self.assertEqual(sorted(c["id"] for c in got.cards), ["a2", "a3"], want)
            got = backlog.load("workshop")
            self.assertEqual(sorted(c["id"] for c in got.cards), ["a1", "a4"])
        finally:
            if real is None:
                sys.modules.pop("state")
            else:
                sys.modules["state"] = real

    def test_a_brief_cannot_inject_markup(self):
        rows = [["x", "human-click", "open", "", "2026-12-01T00:00:00Z", "-", "**</script><script>x</script>**"]]
        out = backlog.fragment(backlog.Board(backlog.parse(rows)), now=NOW)
        self.assertNotIn("<script>x", out)
        data = out.split('type="application/json">')[1].split("</script>")[0]
        self.assertEqual(json.loads(data)["items"][0]["title"], "</script><script>x</script>")

    def test_every_grade_and_owner_has_one_lane(self):
        known = {i: self.known(g) for i, g in (("g", "green"), ("m", "amber"), ("r", "red"), ("d", "dead"))}
        rows = [self.agent(i) for i in "gmrdu"] + [["1797000000aa", "human-click", "ready", "", "2026-12-10T00:00:00Z", "-", "**x**"]]
        self.assertEqual({i: v["lane"] for i, v in items(rows, known).items()},
                         {"g": "ready", "m": "answer", "r": "yours", "d": "dead", "u": "ungraded", "1797000000aa": "hands"})

    def test_an_item_says_what_it_is_about_and_one_never_read_says_so(self):
        about = {"a4": {"project": "workshop", "area": "hardware", "kind": "bug", "waits": "user-hands", "at": "2026-12-01T00:00:00Z"}}
        got = items(ROWS, topics=about, families={"Views": "Measurement"})
        self.assertEqual([got["a4"][k] for k in ("proj", "area", "fn", "job", "waits")],
                         ["workshop", "hardware", "No function given", "Something is wrong", "Your hands"])
        self.assertEqual(got["a1"]["proj"], backlog.UNLABELLED)

    def test_a_leftover_is_work_again_once_its_card_changes(self):
        read = {"project": "workshop", "leftover": "Looks finished"}
        for at, want in (("2026-11-02T00:00:00Z", "Looks finished"), ("2026-10-02T00:00:00Z", "")):
            self.assertEqual(items(ROWS, topics={"a4": {**read, "at": at}})["a4"]["left"], want)

    def test_an_issue_is_never_a_leftover_since_its_last_change_is_not_known(self):
        gh = [{"grade": "", "sessions": None, "what": "", "id": "o/r#1", "repo": "o/r", "number": 1, "kind": "issue", "title": "T",
               "made": "2026-12-01T00:00:00Z", "draft": False}]
        about = {"o/r#1": {"project": "boat", "leftover": "Looks finished", "at": "2026-12-20T00:00:00Z"}}
        self.assertEqual(items([], github=gh, topics=about)["o/r#1"]["left"], "")

    def test_an_open_issue_no_card_carries_is_on_the_page_and_a_closed_or_carried_one_is_not(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "m.db")
            cx = sqlite3.connect(db)
            cx.execute("create table gh_items(repo, number, kind, title, created_at, draft, state)")
            cx.executemany("insert into gh_items values('o/r',?,?,?,'2026-12-01T00:00:00Z',?,?)",
                           [(1, "issue", "Graded", 0, "OPEN"), (2, "pr", "New", 1, "OPEN"), (3, "issue", "Shut", 0, "CLOSED"),
                            (4, "issue", "On a card", 0, "OPEN")])
            cx.commit(); cx.close()
            known = {"o/r#1": self.known("green", 2), "o/r#3": self.known("green", 1), "o/r#4": {**self.known("green", 1), "carried": True}}
            with mock.patch.object(backlog.agent_est, "default_db", lambda: db):
                gh = backlog._open_github(known)
        got = {i["id"]: i for i in backlog.page_items(backlog.Board([], rate=(5.0, 10.0), github=gh), NOW)}
        self.assertEqual({k: (v["kind"], v["title"], v["lane"], v["hi"], v["status"]) for k, v in got.items()},
                         {"o/r#1": ("Issue", "Graded", "ready", 20, ""), "o/r#2": ("Pull request", "New", "ungraded", 0, "draft")})
        self.assertEqual(got["o/r#2"]["links"][0]["url"], "https://github.com/o/r/pull/2")

    def fold(self, rows, known, *gh):
        """The page's items by id, after folding; gh is (number, grade, sessions)."""
        b = self.board(rows, known)
        gh = [{**self.known(g, s, "from the issue"), "id": f"O/r#{n}", "repo": "O/r", "number": n, "kind": "issue",
               "title": f"Issue {n}", "made": "", "draft": False} for n, g, s in gh]
        b.cards, b.github = backlog._fold(b.cards, gh)
        return {i["id"]: i for i in backlog.page_items(b, NOW)}

    LINK = "**T**: do it ([%s](https://github.com/o/r/issues/%d#issuecomment-1))"

    def test_an_issue_a_card_links_is_that_card_and_is_priced_once(self):
        got = self.fold([self.agent("a1", self.LINK % ("issue", 1)), self.agent("a2", self.LINK % ("issue", 1))],
                        {"a1": self.known("green", 2), "a2": self.known("green")}, (1, "green", 3), (2, "green", 1))
        self.assertEqual({k: v["hi"] for k, v in got.items()}, {"a1": 20, "a2": 0, "O/r#2": 10})
        self.assertEqual(got["a1"]["links"][0]["name"], "r#1: Issue 1")

    def test_a_card_with_no_price_takes_the_issues_size_once(self):
        rows = [self.agent("a1", self.LINK % ("issue", 1)), self.agent("a2", self.LINK % ("issue", 1))]
        self.assertEqual({k: v["hi"] for k, v in self.fold(rows, {}, (1, "green", 3)).items()}, {"a1": 30, "a2": 0})

    def test_a_parent_does_not_take_the_issues_size_over_its_childrens(self):
        cards = backlog.parse([self.agent("a1", self.LINK % ("issue", 1)), self.agent("a2", "**U**: Estimate $4")])
        cards[1]["parent"] = "a1"
        gh = [{**self.known("green", 3), "id": "o/r#1", "number": 1, "title": "I"}]
        cards, gh = backlog._fold(cards, gh)
        self.assertEqual(([c["sessions"] for c in cards], gh), ([None, None], []))

    def test_live_work_only_a_dead_card_links_is_shown_as_the_issue(self):
        rows = [self.agent("a1", self.LINK % ("issue", 1))]
        self.assertEqual(list(self.fold(rows, {"a1": self.known("dead")}, (1, "green", 1))), ["O/r#1"])
        self.assertEqual(list(self.fold(rows, {"a1": self.known("dead")}, (1, "dead", None))), ["a1"])
        both = self.agent("a1", self.LINK % ("issue", 1) + " " + self.LINK % ("issue", 2))
        self.assertEqual(list(self.fold([both], {"a1": self.known("dead")}, (1, "green", 1), (2, "dead", None))), ["O/r#1", "O/r#2"])

    def agent(self, i, title="**T**", updated="2026-12-10T00:00:00Z"):
        return [i, "agent", "ready", "", updated, "o/r", title]

    def board(self, rows, known, rate=(5.0, 10.0)):
        cards = backlog.parse(rows)
        backlog.grade(cards, known)
        return backlog.Board(cards, rate=rate)

    def known(self, grade, sessions=None, what="w"):
        return {"grade": grade, "sessions": sessions, "what": what, "at": "2026-12-20T00:00:00Z", "carried": False}

    def test_a_grades_row_prices_its_sessions_at_both_rates(self):
        b = self.board([self.agent("a1"), self.agent("a2", "**U**: Estimate $3"), self.agent("a3"), self.agent("a4")],
                       {"a1": self.known("green", 2), "a2": self.known("green"), "a3": self.known("green")})
        rows = {r[0]: r[2:] for r in backlog.summary(b)}
        self.assertEqual(rows["green"], (3, 2, "$13–$23", 1, 0))
        self.assertEqual(rows[""], (1, 0, "–", 1, 0))

    def test_work_an_agent_will_not_do_has_no_price(self):
        b = self.board([self.agent("a1", "**T**: Estimate $9"), self.agent("a2", "**T**: Estimate $9")],
                       {"a1": self.known("red"), "a2": self.known("dead")})
        rows = {r[0]: r[4:6] for r in backlog.summary(b)}
        self.assertEqual((rows["red"], rows["dead"]), (("–", 0), ("–", 0)))

    def test_a_card_touched_after_its_grade_is_counted_and_marked(self):
        b = self.board([self.agent("a1", updated="2026-12-21T00:00:00Z"), self.agent("a2")],
                       {"a1": self.known("green", 1), "a2": self.known("green", 1)})
        self.assertEqual(backlog.summary(b)[0][6], 1)
        self.assertEqual([i["touched"] for i in backlog.page_items(b, NOW)], [True, False])

    def test_an_unmeasured_rate_leaves_the_card_unpriced(self):
        b = self.board([self.agent("a1")], {"a1": self.known("green", 1)}, rate=None)
        self.assertEqual(backlog.summary(b)[0][4:6], ("–", 1))
        self.assertIn("No price per session", backlog.text(b))

    def test_a_parent_with_open_children_keeps_no_price_of_its_own(self):
        with tempfile.TemporaryDirectory() as d:
            for i, text in (("a1", "# **Batch** of two\n## Log\n2026-12-01T00:00:00Z s estimate=50usd\n"),
                            ("a2", "# T\n## Log\n2026-12-01T00:00:00Z s parent=a1 estimate=4usd\n")):
                with open(os.path.join(d, i + ".md"), "w") as f:
                    f.write(text)
            cards = backlog.parse([self.agent("a1"), self.agent("a2")])
            fake = type(sys)("state")
            fake.items_dir = lambda: d
            with mock.patch.dict(sys.modules, {"state": fake}):
                backlog._read_items(cards)
        self.assertEqual([c["usd"] for c in cards], [None, 4.0])
        self.assertEqual(cards[1]["parent_title"], "Batch of two")

    def test_the_survey_text_cannot_inject_markup(self):
        b = self.board([self.agent("a1")], {"a1": self.known("green", 1, "<script>x</script>")})
        self.assertNotIn("<script>x", backlog.fragment(b, now=NOW))


if __name__ == "__main__":
    unittest.main()
