#!/usr/bin/env python3
# Tests for cards.py. Run: python3 lib/cards.test.py
import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cards  # noqa: E402

ROWS = [
    ["a1", "human-click", "open", "", "2026-12-10T05:53:22Z", "mark-brannan/workshop",
     "**K2 back panel: chute screws**: two heads? ([dims](https://example.com/d#chute)) est: 2 min. id: a1"],
    ["a2", "human-ruling", "blocked", "", "2026-10-22T11:57:25Z", "symphony", "**D1 Address**: decide. id: a2"],
    ["a3", "human-ruling", "ready", "", "2026-11-01T00:00:00Z", "mark-brannan/symphony", "**D2 Phone**: decide."],
    ["a4", "agent", "ready", "", "2026-11-01T00:00:00Z", "mark-brannan/workshop", "**Not yours**"],
    ["a5", "human-click", "ready", "", "2026-11-01T00:00:00Z", "-", "plain brief with no bold title"],
]


NOW = __import__("datetime").datetime(2026, 12, 21, tzinfo=__import__("datetime").timezone.utc)


class Cards(unittest.TestCase):
    def test_every_owner_is_kept_and_an_unknown_one_dropped(self):
        rows = ROWS + [["a6", "someone", "open", "", "2026-11-01T00:00:00Z", "-", "**x**"]]
        self.assertEqual([c["id"] for c in cards.parse(rows)], ["a1", "a2", "a3", "a4", "a5"])

    def test_each_section_shows_its_label_beside_the_owner_in_code(self):
        frag = cards.fragment(cards.parse(ROWS))
        for want in ("Agora queue (<code>human-ruling</code>)", "Click work (<code>human-click</code>)",
                     "Agent&#x27;s work (<code>agent</code>)"):
            self.assertIn(want, frag)

    def test_the_agents_lane_starts_folded(self):
        frag = cards.fragment(cards.parse(ROWS))
        agent = frag[frag.index("<code>agent</code>"):]
        self.assertIn("<details><summary>workshop", agent)

    def test_title_link_and_estimate_come_from_the_brief(self):
        c = cards.parse(ROWS)[0]
        self.assertEqual((c["title"], c["link"], c["est"]),
                         ("K2 back panel: chute screws", "https://example.com/d#chute", "2 min"))

    def test_a_title_is_never_a_link_and_each_link_says_what_it_points_at(self):
        rows = [["1797000000aa", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "o/claude",
                 "**Keep the cap?** — keep it ([the PR](https://github.com/o/claude/pull/619), "
                 "[findings](https://github.com/o/s/blob/main/state/x/2026-findings.md)) "
                 "default: keep undo: revert risk: none Checkpoint: https://github.com/o/s/blob/HEAD/state/global/log/auto/a.md"]]
        c = cards.parse(rows)[0]
        self.assertEqual([(k["kind"], k["name"]) for k in c["links"]],
                         [("pull request", "claude#619: the PR"), ("document", "findings (2026-findings.md)"),
                          ("where the session left off", "checkpoint")])
        frag = cards.fragment(cards.parse(rows))
        self.assertIn("<span class=t>Keep the cap?</span>", frag)
        self.assertIn('<i>pull request</i><a href="https://github.com/o/claude/pull/619">', frag)

    def test_a_card_shows_its_question_and_what_happens_unanswered(self):
        rows = [["1797000000aa", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "-",
                 "**Price** — is it $4.99 on both stores? ([plan](https://example.com/p)) default: yes, $4.99 "
                 "undo: console edit until: 2026-12-01 risk: revenue mix est: 3 min id: 1797000000aa"]]
        c = cards.parse(rows)[0]
        self.assertEqual((c["ask"], c["default"], c["undo"], c["due"], c["est"]),
                         ("is it $4.99 on both stores?", "yes, $4.99", "console edit", "2026-12-01", "3 min"))
        frag = cards.fragment(cards.parse(rows), now=NOW)
        self.assertIn("<dt>If unanswered</dt><dd>yes, $4.99</dd>", frag)
        self.assertIn("was due 2026-12-01", frag)

    def test_a_card_whose_until_has_not_come_waits_and_a_blocked_one_is_parked(self):
        rows = [["1797000000aa", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "-", "**Soon** — a? until: 2026-12-01"],
                ["1797000000ab", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "-", "**Later** — b? until: 2999-01-01"],
                ["1797000000ac", "human-ruling", "blocked", "", "2026-12-10T00:00:00Z", "-", "**Held** — c?"]]
        frag = cards.fragment(cards.parse(rows), now=NOW)
        now_, wait, park = frag.index("Decide now"), frag.index("Waiting"), frag.index("Parked")
        self.assertTrue(now_ < frag.index("Soon") < wait < frag.index("Later") < park < frag.index("Held"))

    def test_click_work_is_quickest_first_and_totals_its_estimates(self):
        rows = [["1797000000aa", "human-click", "ready", "", "2026-12-10T00:00:00Z", "-", "**Long** — x why you: hands est: 30 min"],
                ["1797000000ab", "human-click", "ready", "", "2026-12-10T00:00:00Z", "-", "**Short** — y est: 2 min"],
                ["1797000000ac", "human-click", "ready", "", "2026-12-10T00:00:00Z", "-", "**Unknown** — z"]]
        frag = cards.fragment(cards.parse(rows), now=NOW)
        self.assertTrue(frag.index("Short") < frag.index("Long") < frag.index("Unknown"))
        self.assertIn("32 min estimated over 2 of them", frag)
        self.assertIn("<dt>Why you</dt><dd>hands</dd>", frag)

    def test_a_session_pickup_is_counted_apart_from_the_agents_work(self):
        rows = [["1797000000aa", "agent", "open", "", "2026-12-10T00:00:00Z", "o/r", "**fix-x session 8499788a**: Checkpoint: https://e.com/log/a.md"],
                ["1797000000ab", "agent", "ready", "", "2026-12-10T00:00:00Z", "o/r", "**Do the thing**: Estimate $8.00. Model: sonnet, effort medium."]]
        frag = cards.fragment(cards.parse(rows), now=NOW)
        self.assertIn("<tr><td>r</td><td>1</td><td>1</td><td></td><td>$8</td>", frag)
        self.assertIn("1 work, 1 pickups", frag)

    def test_a_card_with_no_home_is_global(self):
        self.assertIn("<span class=chip>global</span>", cards.fragment(cards.parse(ROWS)))

    def test_one_repo_written_two_ways_is_one_group(self):
        self.assertEqual({cards._group(c) for c in cards.parse(ROWS) if c["id"] in ("a2", "a3")}, {"symphony"})

    def test_repo_filter_keeps_a_repo_written_either_way(self):
        fake = type(sys)("state")
        fake.item_rows = lambda: (ROWS, None)
        fake.ruling_readiness = lambda brief: "ready"
        real = sys.modules.get("state")
        sys.modules["state"] = fake
        try:
            for want in ("symphony", "mark-brannan/symphony", "Mark-Brannan/Symphony"):
                got, _ = cards.load(want)
                self.assertEqual(sorted(c["id"] for c in got), ["a2", "a3"], want)
            got, _ = cards.load("workshop")
            self.assertEqual(sorted(c["id"] for c in got), ["a1", "a4"])
        finally:
            if real is None:
                sys.modules.pop("state")
            else:
                sys.modules["state"] = real

    def test_a_brief_cannot_inject_markup(self):
        rows = [["x", "human-click", "open", "", "2026-12-01T00:00:00Z", "-", "**<script>x</script>**"]]
        self.assertNotIn("<script>", cards.fragment(cards.parse(rows)))


if __name__ == "__main__":
    unittest.main()
