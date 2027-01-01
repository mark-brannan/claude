#!/usr/bin/env python3
# Tests for metrics-dashboard. Run: python3 bin/metrics-dashboard.test.py
#
# A smoke test over a synthetic database: metrics-db builds it from a
# throwaway state repo, the dashboard renders it, and the page must carry the
# four sections, the tiles with the right counts, and nothing that needs a
# network or a script. Dates are relative to today because the tiles are
# windows over the last 14 days. Nothing here is real data.
import time
import datetime as dt
import importlib.machinery
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zoneinfo
from pathlib import Path

sys.dont_write_bytecode = True
BIN = Path(__file__).resolve().parent
DASH = BIN / "metrics-dashboard"
DB = BIN / "metrics-db"
spec = importlib.util.spec_from_loader("metrics_dashboard", importlib.machinery.SourceFileLoader("metrics_dashboard", str(DASH)))
md = importlib.util.module_from_spec(spec)
spec.loader.exec_module(md)

TODAY = dt.datetime.now(dt.timezone.utc).date()


def day(n):
    """ISO timestamp n days ago, at noon UTC."""
    return (TODAY - dt.timedelta(days=n)).isoformat() + "T12:00:00Z"


def session(sid, ago, **kw):
    return {"session_id": sid, "started_at": day(ago), "ended_at": day(ago), "repo": "acme/widgets",
            "branch": "claude/fixture", "human_seconds": 1800, "agent_seconds": 7200, "tool_calls": 10,
            "commits": 1, "user_turns": 3, "friction": {"total": 2, "correction": 2},
            "decisions": {"total": 1, "gate": 1}, "assistant_turns": 10, "elapsed_seconds": 600,
            "cache_read_tokens": 90000, "cache_creation_tokens": 10000, "input_tokens": 0, "output_tokens": 500,
            "cost_usd": 2.0, "cost_usd_by_model": {"claude-opus-5-5": 1.5, "claude-sonnet-5-5": 0.5}, **kw}


class DashboardFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        repo = root / "state-repo"
        (repo / ".git").mkdir(parents=True)
        sd = repo / "state" / "global"
        (sd / "metrics" / "sessions").mkdir(parents=True)
        # Three sessions inside the last 7 days (one headless), one in the 7 before.
        for sid, ago, kw in (("typed-a", 1, {}), ("typed-b", 3, {}), ("headless-c", 2, {"user_turns": 0}),
                             ("typed-prior", 9, {}),
                             # outside both windows; no prompt count anywhere, so its typed count is NULL
                             ("unknown-d", 20, {"user_turns": None})):
            (sd / "metrics" / "sessions" / f"{sid}.json").write_text(json.dumps(session(sid, ago, **kw)))
        (sd / "commits.jsonl").write_text("".join(json.dumps(c) + "\n" for c in (
            {"ts": day(1), "session_id": "typed-a", "repo": "acme/widgets", "branch": "claude/fixture",
             "commit": "deadbeef"},
            {"ts": day(20), "session_id": "unknown-d", "repo": "acme/widgets", "branch": "claude/nulls",
             "commit": "cafef00d"})))
        # CI check rows as metrics-db --github writes them: one file per run, sharded; run 7 is a fork's.
        (sd / "metrics" / "headless-runs" / "41").mkdir(parents=True)
        (sd / "metrics" / "headless-runs" / "41" / "ci-41.jsonl").write_text("".join(json.dumps(r) + "\n" for r in (
            {"ts": day(2), "what": "claude-review", "repo": "acme/widgets", "run": 41, "trusted": True, "model": "claude-opus-5-5", "total_cost_usd": 1.0},
            {"ts": day(2), "what": "claude-maxims", "repo": "acme/widgets", "run": 41, "trusted": True, "model": "claude-sonnet-5-5", "total_cost_usd": 0.5},
            {"ts": day(2), "repo": "acme/widgets", "run": 41, "trusted": True, "model": "claude-opus-5-5", "total_cost_usd": 1.0})))  # no `what`, same run: a second review
        (sd / "metrics" / "headless-runs" / "41" / "ci-77.jsonl").write_text(json.dumps(
            {"ts": day(2), "what": "claude-arete", "repo": "acme/widgets", "run": 77, "trusted": False, "total_cost_usd": 99}) + "\n")
        (sd / "items").mkdir()
        (sd / "items" / "card-one.md").write_text(
            f"# Fixture card\n\n## Log\n{day(5)} abcd1234 status=open owner=human-ruling\n")
        # Re-owned: the agent's until day 3, then the user's, with a status-only line in between.
        (sd / "items" / "card-two.md").write_text(
            f"# Re-owned card\n\n## Log\n{day(5)} abcd1234 status=open owner=agent\n"
            f"{day(4)} abcd1234 status=claimed\n{day(3)} abcd1234 status=ready owner=human-ruling\n")
        (sd / "items" / "card-blocked.md").write_text(
            f"# Blocked card\n\n## Log\n{day(5)} abcd1234 status=ready owner=human-ruling\n"
            f"{day(2)} abcd1234 status=blocked\n")
        # A ruling answered at an agora: the sitting two days ago names it, and it opens and closes that
        # day, so it is never waiting at a day's end and the backlog counts above stay as they are.
        (sd / "items" / "1788912201d654192b.md").write_text(
            f"# Agora card\n\n## Log\n{day(2)[:10]}T09:00:00Z abcd1234 status=open owner=human-ruling repo=acme/widgets\n"
            f"{day(2)} abcd1234 status=done\n")
        # Re-routed by a line that names only the owner: the agent's, though still ready.
        (sd / "items" / "card-rerouted.md").write_text(
            f"# Rerouted card\n\n## Log\n{day(5)} abcd1234 status=ready owner=human-ruling\n"
            f"{day(2)} abcd1234 owner=agent rerouted\n")
        # Finished as the agent's, then passed to the user by an owner-only line: nobody answered a ruling.
        (sd / "items" / "card-done-rerouted.md").write_text(
            f"# Done then rerouted\n\n## Log\n{day(2)} abcd1234 status=done owner=agent\n"
            f"{day(2)} abcd1234 owner=human-ruling\n")
        # Timed cards, opened and done the same day so no backlog count moves: one named in its closing
        # session 20 minutes before done (no input data, so the window counts whole), one the user timed,
        # one whose est: has no unit and is left out.
        d1 = day(1)[:10]
        (sd / "items" / "1791000001e57e57e5.md").write_text(
            f"# Window-timed card\n\n## Brief\ndo it est: 5 min\n\n## Log\n{d1}T09:00:00Z e57e57e5 status=open owner=human-click\n"
            f"{d1}T09:30:00Z e57e57e5 status=done\n")
        (sd / "items" / "1791000002e57e57e5.md").write_text(
            f"# User-timed card\n\n## Brief\nest: 10 min\n\n## Log\n{d1}T09:00:00Z e57e57e5 status=open owner=human-click\n"
            f"{d1}T09:40:00Z e57e57e5 status=done took=5min\n")
        (sd / "items" / "1791000003e57e57e5.md").write_text(
            f"# Unitless card\n\n## Brief\nest: 18\n\n## Log\n{d1}T09:00:00Z e57e57e5 status=open owner=human-click\n"
            f"{d1}T09:40:00Z e57e57e5 status=done\n")
        # Agent cards, opened and done the same day: a batch priced by the session that claimed it (typed-prior,
        # $2 against $4), a child with a brief estimate and a logged actual ($8 against $4), one whose actual is
        # a guess and stays unmeasured, one with a scaled estimate ($1 against $2 raw, $1 scaled).
        agent = lambda name, brief, *log: (sd / "items" / f"{name}.md").write_text(
            f"# {name} title\n\n## Brief\n{brief}\n\n## Log\n{d1}T08:00:00Z a9e5a9e5 status=open owner=agent\n"
            + "".join(f"{d1}T{l}\n" for l in log))
        agent("agent-batch", "", "08:01:00Z a9e5a9e5 allocation=4usd", "08:02:00Z typed-pr status=claimed",
              "11:00:00Z a9e5a9e5 status=done")
        agent("brief-child", "Do it. Estimate ~$4.", "08:00:30Z a9e5a9e5 status=open parent=agent-batch",
              "10:00:00Z a9e5a9e5 status=done actual=8usd")
        agent("guess-child", "", "08:01:00Z a9e5a9e5 estimate=5usd", "10:00:00Z a9e5a9e5 status=done actual=3usd (guess)")
        agent("scaled-child", "", "08:01:00Z a9e5a9e5 estimate=2usd scaled=1usd", "10:00:00Z a9e5a9e5 status=done actual=1usd")
        (sd / "log").mkdir()
        (sd / "log" / f"{day(2)[:10]}-agora-widgets.md").write_text("# Agora sitting\n\n## 1788912201d654192b\nruled.\n")
        projects = root / "projects" / "-fixture"
        projects.mkdir(parents=True)
        # typed-a was resumed: a second transcript carries the same session id.
        # headless-c has a transcript with nothing typed in it: known to be headless.
        for name, sid, ago, text in (("typed-a", "typed-a", 1, "one two three"), ("typed-b", "typed-b", 3, "four five"),
                                     ("typed-a-resumed", "typed-a", 1, "six seven"),
                                     ("headless-c", "headless-c", 2, "<system-reminder>injected</system-reminder>")):
            rec = {"type": "user", "isSidechain": False, "sessionId": sid, "cwd": "/fixture", "timestamp": day(ago),
                   "message": {"role": "user", "content": text}}
            (projects / f"{name}.jsonl").write_text(json.dumps(rec, separators=(",", ":")) + "\n")
        (projects / "e57e57e5-0000.jsonl").write_text(json.dumps(
            {"type": "assistant", "timestamp": f"{d1}T09:10:00Z", "message": {"content": "card 1791000001e57e57e5"}}) + "\n")
        cls.env = {**os.environ, "CLAUDE_STATE_REPO": str(repo), "HOME": str(root)}
        cls.db = root / "out" / "metrics.db"
        cls.out = root / "out" / "index.html"
        r = subprocess.run([sys.executable, str(DB), "--db", str(cls.db), "--projects", str(root / "projects"),
                            "--quiet"], env=cls.env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        # GitHub rows go in directly: the repo's topic carries markup, to prove it is escaped.
        cx = sqlite3.connect(cls.db)
        cx.execute("insert into gh_repos values ('acme/widgets', 'project-<b>alpha', 0, 0)")
        cx.execute("insert into gh_repos values ('acme/other', '', 0, 0)")
        # Same branch name in another repo: the session committed in acme/widgets, not here.
        cx.execute("insert into gh_items values ('acme/other', 3, 'pr', ?, ?, ?, 'MERGED', 0, 'claude/fixture', 'someone', 'x')",
                   (day(4), day(2), day(2)))
        cx.execute("insert into gh_items values ('acme/widgets', 4, 'pr', ?, ?, ?, 'MERGED', 0, 'claude/nulls', 'someone', 'x')",
                   (day(4), day(2), day(2)))
        cx.executemany("insert into gh_items values ('acme/widgets', ?, ?, ?, ?, ?, ?, 0, ?, 'someone', 'x')", [
            (1, "issue", day(10), None, None, "OPEN", None),
            (2, "pr", day(4), day(2), day(2), "MERGED", "claude/fixture")])
        cx.execute("insert or replace into meta values ('gh_refreshed_at', '2026-01-01T00:00:00Z')")
        # Pencil calls as metrics-db reads them off a decisions branch: three now, one in the 28 days before.
        cx.executemany("insert into pencil values (?, 'acme/widgets', 'a call')", [(day(1),), (day(2),), (day(3),), (day(40),)])
        # Three dialogs by hand this week (5.5 h), one before; a question and one nobody settled are left out.
        cx.executemany("insert into dialogs values (?, ?, ?, 's', null, 'alpha', 'Bash', ?, 'guard-a', ?, ?)", [
            ("c1", day(1), day(1), 0, 3600, "hand"), ("c2", day(1), day(1), 0, 7200, "hand"), ("c3", day(2), day(2), 0, 9000, "hand"),
            ("c4", day(9), day(9), 0, 60, "hand"), ("c5", day(1), day(1), 1, 9000, "hand"), ("c6", day(1), day(1), 0, 9000, "nobody")])
        cx.executemany("insert into languette_verdicts values (?, ?, 's', 'Bash', 'deny', ?)",
                       [(f"d{n}", day(1), f"guard-g{n % 6}") for n in range(12)])
        cx.executemany("insert into dialogs_now values (?, 'alpha', ?, ?, ?)",
                       [("stuck-one", day(1), "guard-<b>x", 0), ("asks-one", day(1), "no rule", 1)])
        # The CI fixer: this week two threads not finished, one deferred, one fixed, one in a new wording; one not finished before.
        cx.executemany("insert into fixer_threads values (?, 'acme/widgets', 2, ?, ?, 'x', 1, ?, ?)", [
            ("u1", day(1), "nit", "failed", "round <b>cap"), ("u2", day(2), "should", "failed", "other"), ("u3", day(1), "nit", "deferred", "other"),
            ("u4", day(3), "nit", "fixed", "other"), ("u5", day(1), "nit", "unknown", "other"), ("u6", day(9), "other", "failed", "round <b>cap")])
        cx.execute("insert or replace into meta values ('fixer_unread', 'acme/<i>big')")
        # One heavy caller, one light, and spend nothing here made.
        cx.executemany("insert into gh_quota values (?, 'app', 'graphql', ?, 6550)", [(day(1), 5895), (day(2), 100)])
        cx.executemany("insert into gh_quota_use values (?, 'app', 'graphql', ?, ?, ?)",
                       [(day(1), "greedy-tool", 10, 5300.0), (day(1), "light-tool", 50, 50.0), (day(1), "not seen on this machine", 0, 545.0)])
        cx.commit()
        cx.close()
        cls.run_result = subprocess.run([sys.executable, str(DASH), "--db", str(cls.db), "--out", str(cls.out)],
                                        env=cls.env, capture_output=True, text=True)
        cls.page = cls.out.read_text() if cls.out.exists() else ""

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_estimates_measure_each_card_and_the_bias_is_their_geometric_mean(self):
        cx = sqlite3.connect(self.db)
        self.assertEqual(sorted(r[0] for r in cx.execute("select item_id from card_est")),
                         ["1791000001e57e57e5", "1791000002e57e57e5"])  # the unitless est is left out
        self.assertEqual(self.tile("overall bias, geometric mean of actual ÷ est"), "estimates run 1.4× low")  # 4× and 0.5×
        self.assertRegex(self.page, r"Window-timed card</td><td>[^<]*</td><td class=num>5 min</td><td class=num>20\.0 min</td><td>session window, no input data")
        self.assertRegex(self.page, r"User-timed card</td><td>[^<]*</td><td class=num>10 min</td><td class=num>5\.0 min</td><td>you said")

    def test_agent_estimates_measure_sessions_then_logged_and_skip_guesses(self):
        cx = sqlite3.connect(self.db)
        self.assertEqual(sorted(cx.execute("select item_id, kind, est_usd, scaled_usd, logged_usd from agent_est")),
                         [("agent-batch", "batch", 4.0, None, None), ("brief-child", "child", 4.0, None, 8.0),
                          ("guess-child", "child", 5.0, None, None), ("scaled-child", "child", 2.0, 1.0, 1.0)])
        rows = {c["item_id"]: (c["actual_usd"], c["how"]) for c in md.agent_est.measured(cx)}
        self.assertEqual(rows, {"agent-batch": (2.0, "sessions, floor"), "brief-child": (8.0, "logged"),
                                "guess-child": (None, "unmeasured"), "scaled-child": (1.0, "logged")})
        self.assertEqual(self.tile("batches: bias, actual ÷ est"), "none measured")  # its only batch is a sessions floor
        self.assertEqual(self.tile("children: bias, actual ÷ est"), "estimates on target")  # 2× and 0.5×
        self.assertEqual(self.tile("children: typical miss"), "2.0×")
        self.assertEqual(self.tile("children, scaled: bias, actual ÷ est"), "estimates on target")  # only the scaled card: 1 ÷ 1
        self.assertIn("brief-child title", self.page)
        self.assertNotIn("guess-child title", self.page)  # unmeasured cards are counted, not listed

    def test_the_fixers_failures_are_counted_apart_from_what_it_deferred(self):
        self.assertEqual(self.tile("threads the CI fixer did not finish, 7d; target 0"), "2")
        self.assertEqual(self.tile("of the threads it answered, not finished, 7d"), "40%")  # of five: deferred and unknown stay in
        self.assertEqual(self.tile("threads it deferred, 7d"), "1")
        self.assertEqual((self.tile("of those, on a [nit]"), self.tile("of those, on any other finding")), ("1", "1"))
        self.assertEqual(self.kpi("review threads it did not finish, 7d; target 0")[:2], ("work", "2"))
        self.assertIn(f"{day(1)[:10]}\nnot finished: 1\ndeferred: 1\nwording not recognised: 1\ntotal: 3", self.page)
        row = "<td>round &lt;b&gt;cap</td>" + "".join(f"<td class=num>{n}</td>" for n in (1, 1, 0, 0, 1, 2))
        self.assertIn(row, self.page)
        self.assertIn("counts may be short: acme/&lt;i&gt;big.", self.page)

    def test_stalls_count_what_a_person_answered(self):
        self.assertEqual(self.tile("dialogs answered by hand, 7d"), "3")
        self.assertEqual(self.tile("hours waited at them, 7d"), "5.5")
        self.assertEqual(self.tile("sessions at a permission dialog, at build"), "1")
        self.assertIn("guard-&lt;b&gt;x", self.page)
        self.assertRegex(self.page, r"g0: 2\ng1: 2\ng2: 2\ng3: 2\nother: 4\ntotal: 12")

    def tile(self, label):
        m = re.search(r'<div class="tile"><b>([^<]*)</b><span>' + re.escape(label) + r"</span>", self.page)
        self.assertIsNotNone(m, f"no tile {label!r}")
        return m.group(1)

    def kpi(self, label):
        m = re.search(r'<label class="kpi" for="tab-(\w+)"><span class="aim">[^<]*</span><b>([^<]*)</b><span>'
                      + re.escape(label) + r"</span>(<small[^>]*>)?", self.page)
        self.assertIsNotNone(m, f"no overview card {label!r}")
        return m.groups()


class RenderTest(DashboardFixture):

    def test_overview_cards_price_the_same_window_as_the_tiles_and_open_their_tab(self):
        tab, value, _ = self.kpi("API-equivalent $, 7d")
        self.assertEqual((tab, value), ("cost", self.tile("API-equivalent $, 7d")))
        self.assertEqual(self.kpi("PRs merged, 7d")[0], "work")

    def test_a_card_with_no_wanted_direction_never_colours_its_delta(self):
        for label in ("decisions per hour at the desk, games left out, 7d", "PRs merged, 7d"):
            small = self.kpi(label)[2]
            if small: self.assertIn('class="flat"', small)
        self.assertIn('class="flat"', md.delta(3, 1, None))
        self.assertIn('class="good"', md.delta(3, 1, "up"))

    def test_github_api_names_the_share_used_and_the_dear_caller(self):
        panel = self.page.split('id="p-api"')[1].split('id="p-backlog"')[0]
        self.assertIn("<b>90%</b><span>highest share of an hourly budget, 7d", panel)
        self.assertIn("<b>9%</b><span>spent by something not seen on this machine", panel)
        self.assertIn('<td>greedy-tool</td><td>agent App, GraphQL</td><td class="num">10</td><td class="num">5,300</td><td class="num">530.0</td>',
                      panel.replace("class=num", 'class="num"'))

    def test_every_tab_label_points_at_a_radio_and_a_panel(self):
        for t in re.findall(r'<label for="tab-(\w+)">', self.page):
            self.assertIn(f'id="tab-{t}"', self.page)
            self.assertIn(f'<section class="panel" id="p-{t}">', self.page)
    def test_exits_zero_and_prints_the_page_path(self):
        self.assertEqual(self.run_result.returncode, 0, self.run_result.stderr)
        self.assertEqual(self.run_result.stdout.strip(), str(self.out))

    def test_page_has_the_four_sections_and_their_charts(self):
        self.assertTrue(self.page.startswith("<!doctype html>"))
        self.assertIn("<title>Metrics</title>", self.page)
        for section in ("open", "sessions", "typing", "agent", "cost"):
            self.assertIn(f'<h2 id="{section}">', self.page)
        self.assertGreaterEqual(self.page.count("<svg "), 15)
        self.assertIn("Sessions per day: headless vs interactive", self.page)
        self.assertIn("Merged PRs per week, by prompts typed on the branch", self.page)
        self.assertIn("API-equivalent $ per week, by model", self.page)
        self.assertIn('<span><i class="s1"></i>opus</span><span><i class="s3"></i>sonnet</span>', self.page)

    def test_decision_flow_marks_agora_sittings_and_splits_rulings_by_where(self):
        self.assertIn('<h2 id="flow">', self.page)
        sitting = day(2)[:10]
        # the sitting is a dotted vertical on the daily backlog, hover-titled with its scope
        self.assertIn(f"<title>agora {sitting}: widgets</title>", self.page)
        # the card the sitting names, closed that day, is answered at an agora, not elsewhere
        self.assertRegex(self.page, r"answered at an agora: 1\b")
        self.assertNotRegex(self.page, r"answered elsewhere: [1-9]")

    def test_decision_flow_table_compares_the_last_28_days_with_the_28_before(self):
        row = re.search(r"<tr><td>widgets</td>(.*?)</tr>", self.page)
        self.assertIsNotNone(row, "no widgets row in the by-repo table")
        cells = re.findall(r"<td[^>]*>([^<]*)</td>", row.group(1))
        # pencil now, pencil before, rulings opened, answered, answered before, pencil per answer
        self.assertEqual(cells, ["3", "1", "1", "1", "0", "3.0"])

    def test_ci_checks_section_totals_runs_and_means_per_check(self):
        self.assertIn('<h2 id="ci">', self.page)
        # The two reviews on one run dedupe to one; the fork's $99 is left out.
        self.assertIn("<tr><td>claude-review</td><td class=num>$1.00</td><td class=num>1</td><td class=num>$1.00</td></tr>", self.page)
        self.assertIn("<tr><td>claude-maxims</td><td class=num>$0.500</td><td class=num>1</td><td class=num>$0.500</td></tr>", self.page)
        self.assertNotIn("claude-arete", self.page)
        self.assertIn("CI check $ per day, stacked by check", self.page)
        self.assertIn("CI check cost by repo", self.page)

    def test_a_model_or_stat_has_one_colour_on_every_chart(self):
        # fable is orange (slot 2) and opus blue (slot 1) wherever they are drawn, whatever their position
        import importlib.machinery, importlib.util
        loader = importlib.machinery.SourceFileLoader("md", os.path.join(os.path.dirname(os.path.abspath(__file__)), "metrics-dashboard"))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("md", loader)); loader.exec_module(mod)
        self.assertEqual((mod.slot("fable", 3), mod.slot("opus", 3), mod.slot("max", 0), mod.slot("p90", 5)), (2, 1, 2, 1))
        self.assertEqual(mod.slot("short", 0), 1)  # an unnamed series keeps its position

    def test_cost_tiles_price_the_window_and_read_the_session_shape(self):
        self.assertEqual(self.tile("API-equivalent $, 7d"), "6")       # three sessions at $2
        self.assertEqual(self.tile("cold context share, 7d"), "10%")   # 10k written of 100k context
        self.assertEqual(self.tile("context per turn, 7d"), "10k")     # 100k context over 10 turns

    def test_a_sessions_dollars_split_across_the_branches_it_committed_on(self):
        # typed-a committed on one branch only, so acme/widgets#2 carries its whole $2.
        self.assertIn("API-equivalent $ per merged PR, weekly mean", self.page)
        self.assertRegex(self.page, r"\n\$ per merged PR: 2(\.0)?</title>")

    def test_tiles_count_the_last_seven_days_and_headless_sessions_count(self):
        self.assertEqual(self.tile("sessions, 7d"), "3")
        self.assertEqual(self.tile("of them headless, 7d"), "1")
        self.assertEqual(self.tile("prompts typed, 7d"), "3")
        self.assertEqual(self.tile("words typed, 7d"), "7")
        self.assertEqual(self.tile("friction events, 7d"), "6")
        self.assertEqual(self.tile("open issues"), "1")

    def test_a_session_with_two_transcripts_is_counted_once(self):
        # typed-a has two transcript files; the sessions tile (3) is unchanged.
        self.assertEqual(self.tile("sessions, 7d"), "3")

    def test_pr_touch_buckets_match_on_repo_and_keep_unknown_counts_out_of_no_session(self):
        # PR 2 (acme/widgets): typed-a, 2 prompts over two transcripts -> 2-5.
        # PR 3 (acme/other, same branch name): no session committed there.
        # PR 4: a session whose prompt count is unknown -> 0-1, not "no session".
        self.assertRegex(self.page, r"0–1 prompts: 1\n2–5 prompts: 1\n6\+ prompts: 0\nno session: 1\ntotal: 3")

    def test_a_card_is_counted_under_its_owner_of_the_day_not_its_first_owner(self):
        d = lambda n: (TODAY - dt.timedelta(days=n)).isoformat()
        # Today both cards are the user's; the re-owned one has left the agent's queue.
        # Only a ready card waits: the open card-one and the blocked card-blocked are not counted.
        self.assertEqual(self.tile("rulings waiting"), "1")
        self.assertIn(f"{d(0)}\nhuman-ruling: 1\nhuman-click: 0", self.page)
        # card-rerouted left by an owner-only line, so it is the agent's one card today.
        self.assertIn(f"{d(0)}\nagent queue: 1", self.page)
        # While it was the agent's (a claimed line between keeps the owner), it was not the user's:
        # the rulings then are card-blocked and card-rerouted, ready until blocked or re-routed.
        self.assertIn(f"{d(4)}\nhuman-ruling: 2\nhuman-click: 0", self.page)
        self.assertIn(f"{d(4)}\nagent queue: 1", self.page)

    def test_days_under_the_tile_windows_do_not_crash(self):
        r = subprocess.run([sys.executable, str(DASH), "--db", str(self.db),
                            "--out", str(self.out.with_name("short.html")), "--days", "3"],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('id="open"', self.out.with_name("short.html").read_text())

    def test_tile_deltas_compare_with_the_prior_seven_days(self):
        # 3 sessions now against 1 in the week before: +200%, and up is the good direction.
        self.assertIn('<small class="good">+200% vs prior</small>', self.page)

    def test_header_shows_both_refresh_times(self):
        self.assertRegex(self.page, r"built \w{3} \d+ \w{3} \d+:\d\d [AP]M · GitHub refreshed Wed 31 Dec 4:00 PM")

    def test_self_contained_no_network_and_only_the_backlog_has_a_script(self):
        rest, backlog = self.page.split('id="p-backlog"')
        self.assertNotIn("<script", rest)
        self.assertNotIn("<script src", backlog)
        self.assertNotRegex(backlog, r"\bfetch\(|XMLHttpRequest|\bimport\(")
        self.assertNotRegex(self.page, r"(src|href)=\"https?:")
        self.assertNotIn("@import", self.page)

    def test_both_themes_are_a_stylesheet_not_a_second_render(self):
        self.assertIn("prefers-color-scheme: dark", self.page)
        self.assertIn('[data-theme="dark"]', self.page)

    def test_series_names_from_repo_topics_are_escaped(self):
        self.assertNotIn("<b>alpha", self.page)
        self.assertIn("&lt;b&gt;alpha", self.page)


def week_of(ago):
    d = TODAY - dt.timedelta(days=ago)
    return (d - dt.timedelta(days=d.weekday())).isoformat()


class TypedPromptTest(unittest.TestCase):
    """Typed counts come only from the transcripts' typed prompts; a transcript's
    prompts sit in the week of its first prompt, however early the session began."""
    # session id -> days ago it started
    STARTED = {"late": 20, "orphan": 2, "quiet": 3}

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        repo = root / "state-repo"
        (repo / ".git").mkdir(parents=True)
        sd = repo / "state" / "global"
        (sd / "metrics" / "sessions").mkdir(parents=True)
        cls.sess = {
            # begun 20 days ago, first prompt 1 day ago (two prompts); user_turns says 0
            "late": session("late", 20, user_turns=0, tool_calls=6, commits=2, friction={"total": 4}),
            # no transcript at all; user_turns says 0, which is no evidence of headless
            "orphan": session("orphan", 2, user_turns=0, tool_calls=10, commits=1, friction={"total": 3}),
            # a transcript with nothing typed in it
            "quiet": session("quiet", 3, user_turns=5, tool_calls=4, commits=0, friction={"total": 1}),
        }
        for sid, rec in cls.sess.items():
            (sd / "metrics" / "sessions" / f"{sid}.json").write_text(json.dumps(rec))
        projects = root / "projects" / "-fixture"
        projects.mkdir(parents=True)

        def user(sid, ago, text):
            return json.dumps({"type": "user", "isSidechain": False, "sessionId": sid, "cwd": "/fixture", "timestamp": day(ago),
                               "message": {"role": "user", "content": text}}, separators=(",", ":")) + "\n"
        (projects / "late.jsonl").write_text(user("late", 1, "first words") + user("late", 1, "second"))
        (projects / "quiet.jsonl").write_text(user("quiet", 3, "<system-reminder>injected</system-reminder>"))
        env = {**os.environ, "CLAUDE_STATE_REPO": str(repo), "HOME": str(root)}
        db, cls.out = root / "out" / "metrics.db", root / "out" / "index.html"
        for cmd in ([DB, "--db", db, "--projects", root / "projects", "--quiet"], [DASH, "--db", db, "--out", cls.out]):
            r = subprocess.run([sys.executable, *map(str, cmd)], env=env, capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
        cls.page = cls.out.read_text()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def tips(self, caption):
        """{x key: {series: value text}} for one chart, from its hover titles."""
        fig = re.search(r"<figure><figcaption>" + re.escape(caption) + r"</figcaption>.*?</figure>", self.page, re.S)
        self.assertIsNotNone(fig, f"no chart {caption!r}")
        out = {}
        for t in re.findall(r"<title>([^<]*)</title>", fig.group(0)):
            key, *rows = t.split("\n")
            out[key] = dict(r.split(": ", 1) for r in rows if ": " in r)
        return out

    def tile(self, label):
        return re.search(r'<div class="tile"><b>([^<]*)</b><span>' + re.escape(label) + r"</span>", self.page).group(1)

    def started_in(self, week, num):
        return sum(num(self.sess[sid]) for sid, ago in self.STARTED.items() if week_of(ago) == week)

    def test_a_session_with_no_transcript_is_unknown_not_headless(self):
        # orphan and quiet are in the window; only quiet is known to be headless.
        self.assertEqual(self.tile("sessions, 7d"), "2")
        self.assertEqual(self.tile("of them headless, 7d"), "1")

    def test_a_session_with_no_transcript_is_in_no_prompt_bucket(self):
        buckets = self.tips("Sessions per week, by prompts typed")
        total = lambda name: sum(int(v[name]) for v in buckets.values())
        self.assertEqual(total("0 (headless)"), 1)  # quiet
        self.assertEqual(total("2–5"), 1)           # late, two prompts
        self.assertEqual(total("1") + total("6+"), 0)

    def test_the_daily_mix_leaves_an_unknown_session_out_of_both_sides(self):
        day_of_orphan = (TODAY - dt.timedelta(days=2)).isoformat()
        mix = self.tips("Sessions per day: headless vs interactive")[day_of_orphan]
        self.assertEqual((mix["headless (nothing typed)"], mix["interactive"]), ("0", "0"))

    def test_weekly_per_prompt_charts_use_the_week_of_the_first_prompt(self):
        # late began in an earlier week than its two prompts: that week has no prompts, so no point;
        # the prompts' week divides the events of the sessions started in it by 2.
        w_start, w_typed = week_of(20), week_of(1)
        self.assertNotEqual(w_start, w_typed)
        cases = (("Friction per 100 prompts, weekly", "friction/100", lambda r: 100.0 * r["friction"]["total"]),
                 ("Tool calls per prompt, weekly", "tool calls/prompt", lambda r: r["tool_calls"]),
                 ("Commits per prompt, weekly", "commits/prompt", lambda r: r["commits"]))
        for caption, name, num in cases:
            tip = self.tips(caption)
            self.assertEqual(tip[w_start][name], "–", caption)
            digits = 2 if name.startswith("commits") else 1
            self.assertEqual(tip[w_typed][name], md.fmt(round(self.started_in(w_typed, num) / 2, digits)), caption)


class CliTest(unittest.TestCase):
    def run_dash(self, *args, env=None):
        return subprocess.run([sys.executable, str(DASH), *args], env=env or os.environ,
                              capture_output=True, text=True)

    def test_missing_db_is_exit_1_and_says_to_run_metrics_db(self):
        with tempfile.TemporaryDirectory() as d:
            r = self.run_dash("--db", os.path.join(d, "none.db"), "--out", os.path.join(d, "o.html"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("run metrics-db first", r.stderr)

    def test_no_state_repo_and_no_paths_is_exit_3(self):
        absolute = ["/home/user/claude_prompts_scratch", "/workspace/claude_prompts_scratch"]
        if any(os.path.isdir(os.path.join(p, ".git")) for p in absolute):
            self.skipTest("a fallback state repo exists on this machine")
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "CLAUDE_STATE_REPO": os.path.join(home, "nope")}
            r = self.run_dash(env=env)
        self.assertEqual(r.returncode, 3)

    def test_an_empty_database_still_renders(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "e.db")
            cx = sqlite3.connect(db)
            cx.executescript(subprocess.run(
                [sys.executable, "-c", "import importlib.machinery as m,importlib.util as u;"
                 f"l=m.SourceFileLoader('x','{DB}');s=u.spec_from_loader('x',l);o=u.module_from_spec(s);"
                 "l.exec_module(o);print(o.SCHEMA)"], capture_output=True, text=True).stdout)
            cx.close()
            out = os.path.join(d, "o.html")
            r = self.run_dash("--db", db, "--out", out, "--days", "14")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('<h2 id="open">', Path(out).read_text())


class HelpersTest(unittest.TestCase):
    def test_fmt(self):
        self.assertEqual(md.fmt(None), "–")
        self.assertEqual(md.fmt(1234), "1,234")
        self.assertEqual(md.fmt(12345), "12.3k")
        self.assertEqual(md.fmt(2.5), "2.5")
        self.assertEqual(md.fmt(3.0), "3")

    def test_ticks_cover_the_max_with_round_steps(self):
        self.assertEqual(md.ticks(0), [0, 1])
        self.assertEqual(md.ticks(7), [0, 2, 4, 6, 8])
        self.assertEqual(md.ticks(45), [0, 10, 20, 30, 40, 50])

    def test_ticks_below_zero_keep_zero_on_a_line(self):
        self.assertEqual(md.ticks(12000, -700), [-5000, 0, 5000, 10000, 15000])
        self.assertEqual(md.ticks(0, -30), [-30, -20, -10, 0])

    def boxes(self, fig):
        """[(top, bottom)] of a bar chart's segments, and the y of its zero line."""
        segs = re.findall(r'<rect class="s\d" [^>]*? y="([\d.]+)"[^>]* height="([\d.]+)"', fig)
        return [(float(y), float(y) + float(h)) for y, h in segs], float(re.search(r'class="base"[^>]*y1="([\d.]+)"', fig)[1])

    def test_a_week_below_zero_hangs_under_the_zero_line(self):
        (grew, code, tests), zero = self.boxes(md.bars("t", ["a", "b"], [("code", {"a": 100, "b": -60}), ("tests", {"b": -20})]))
        self.assertLess(grew[0], grew[1])
        self.assertAlmostEqual(grew[1], zero, places=0)
        self.assertAlmostEqual(code[0], zero, places=0)
        self.assertLess(code[1], tests[0])  # stacked downward, with a gap

    def test_a_capped_bar_stops_at_the_top_and_says_its_total(self):
        fig = md.bars("t", ["a", "b"], [("code", {"a": 900, "b": 90}), ("tests", {"a": 100})], cap=100)
        segs, zero = self.boxes(fig)
        self.assertEqual(len(segs), 2)
        self.assertGreaterEqual(min(top for top, _ in segs), md.MT)
        self.assertIn("↑ 1,000", fig)

    def test_days_and_mondays(self):
        end = dt.date(2026, 10, 8)
        self.assertEqual(md.days(3, end), ["2026-10-06", "2026-10-07", "2026-10-08"])
        self.assertEqual(md.mondays(dt.date(2026, 10, 1), end), ["2026-09-28", "2026-10-05"])

    def test_tile_delta_direction_and_markup_escape(self):
        self.assertIn('class="good"', md.tile("x", 12, 10, good="up"))
        self.assertIn('class="bad"', md.tile("x", 12, 10, good="down"))
        self.assertIn('class="flat"', md.tile("x", 100, 100, good="up"))
        self.assertIn("prior: 0", md.tile("x", 4, 0))
        self.assertIn("prior: -50", md.tile("x", 100, -50))  # no percentage of a shrinking week
        self.assertNotIn("<i>", md.tile("<i>label</i>", 1))


class WindowsAndBucketsTest(unittest.TestCase):
    """The spec's windows (daily: UTC, weekly: the whole record) and the session length buckets."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        l = importlib.machinery.SourceFileLoader("metrics_db_schema", str(DB))
        schema = importlib.util.module_from_spec(importlib.util.spec_from_loader("metrics_db_schema", l))
        l.exec_module(schema)
        cls.schema = schema.SCHEMA

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def render(self, name, setup, env=None):
        db = os.path.join(self.tmp.name, name + ".db")
        cx = sqlite3.connect(db)
        cx.executescript(self.schema)
        setup(cx)
        cx.commit()
        cx.close()
        out = os.path.join(self.tmp.name, name + ".html")
        r = subprocess.run([sys.executable, str(DASH), "--db", db, "--out", out],
                           env=env or os.environ, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return Path(out).read_text()

    @staticmethod
    def monday(n):
        d = TODAY - dt.timedelta(days=n)
        return (d - dt.timedelta(days=d.weekday())).isoformat()

    def test_daily_window_ends_on_the_utc_date_whatever_the_host_zone(self):
        # UTC+14 and UTC-11: at every hour of the day one of them is on another date than UTC.
        for tz in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
            try:
                zoneinfo.ZoneInfo(tz)
            except zoneinfo.ZoneInfoNotFoundError:
                self.skipTest(f"no tzdata for {tz}")  # an unknown TZ is read as UTC, which would prove nothing
            before = dt.datetime.now(dt.timezone.utc).date().isoformat()
            page = self.render("tz", lambda cx: None, {**os.environ, "TZ": tz})
            after = dt.datetime.now(dt.timezone.utc).date().isoformat()
            last = re.findall(r"<title>(\d{4}-\d{2}-\d{2})\nopen PRs: ", page)[-1]
            self.assertIn(last, {before, after}, tz)

    def test_weekly_charts_reach_back_to_the_earliest_typing_or_merged_pr(self):
        def setup(cx):
            cx.execute("insert into sessions(session_id, started_at, elapsed_seconds) values ('s', ?, 600)", (day(1),))
            cx.execute("insert into typing(path, session_id, first_ts, prompts, chars, words) values ('p', 'old', ?, 2, 20, 4)", (day(120),))
            cx.execute("insert into gh_items values ('acme/w', 1, 'pr', ?, ?, ?, 'MERGED', 0, 'claude/x', 'u', 't')", (day(101), day(100), day(100)))
        page = self.render("weekly", setup)
        self.assertIn(f"<title>{self.monday(120)}\nwords/prompt: 2", page)
        self.assertRegex(page, rf"<title>{self.monday(100)}\nclaude/\* branch: 1\n")

    def test_an_empty_database_still_renders(self):
        self.assertIn("No desk radar data yet", self.render("empty", lambda cx: None))

    def test_radar_presence_is_its_own_series_and_tiles_and_leaves_present_alone(self):
        def setup(cx):
            m = int((dt.datetime.combine(TODAY - dt.timedelta(days=1), dt.time(12), dt.timezone.utc)).timestamp() // 60)
            cx.executemany("insert into presence values ('desk', ?, ?, 60)", [(m + i, 30) for i in range(120)])
            cx.executemany("insert into input(host, minute, keys, clicks, scroll, move, afk, seen) values ('h', ?, 0, 0, 0, 0, 0, 60)",
                           [(m + i,) for i in range(60)])
        page = self.render("radar", setup)
        tile = lambda label: re.search(r'<b>([^<]*)</b><span>' + re.escape(label) + "</span>", page).group(1)
        self.assertEqual(tile("hours at desk (radar), 7d"), "1")
        self.assertEqual(tile("days with radar data, 7d"), "1")
        yday = (TODAY - dt.timedelta(days=1)).isoformat()
        self.assertRegex(page, rf"<title>{yday}\nwriting to agents: [^\n]*\nactive input: [^\n]*\npresent: 1h\nat desk \(radar\): 1h")
        # a day the radar has no rows for is a gap, not a zero
        self.assertRegex(page, rf"<title>{(TODAY - dt.timedelta(days=2)).isoformat()}\n[^<]*at desk \(radar\): –")

    def test_a_window_left_in_front_while_away_is_not_present_time(self):
        def setup(cx):
            m = int(dt.datetime.combine(TODAY - dt.timedelta(days=1), dt.time(12), dt.timezone.utc).timestamp() // 60)
            cx.executemany("insert into input(host, minute, keys, clicks, scroll, move, afk, seen) values ('h', ?, 0, 0, 0, 0, ?, 60)", [(m + i, 0 if i < 60 else 60) for i in range(180)])
            cx.executemany("insert into input_win values ('h', ?, 'browser', 60)", [(m + i,) for i in range(180)])
        self.assertRegex(self.render("fg", setup), r"\nbrowser: 1h\n")

    def test_no_presence_rows_leave_the_radar_tiles_empty(self):
        page = self.render("noradar", lambda cx: None)
        self.assertIn("<span>hours at desk (radar), 7d</span>", page)
        self.assertNotRegex(page, r"<title>[^<]*at desk \(radar\): 0h")
        self.assertNotRegex(page, r"<span>hours at desk \(radar\), 7d</span><small")  # no "prior: 0" from no coverage

    def repos_page(self, snaps, listed):
        """snaps: {repo: {at: (code, share of code copied, largest file) or "" before it began or None unknown}}"""
        def setup(cx):
            cx.executemany("insert into repo_listed values (?, ?)", listed.items())
            for repo, ats in snaps.items():
                for at, s in ats.items():
                    cx.execute("insert into repo_at values (?, ?, ?)", (repo, at, at if s else s))
                    if s:
                        cx.execute("insert into repo_snap values (?, ?, ?, 0, 0, 0, 0, 0, ?, null, ?)", (repo, at, s[0], s[1], json.dumps([[s[2], "a.py"]])))
        return self.render("repos", setup)

    def test_the_repos_tab_adds_up_each_week_and_window(self):
        w0, w1, w2 = self.monday(14), self.monday(7), self.monday(0)
        page = self.repos_page({
            "claude": {w0: "", w1: (100, 1.0, 50), w2: (40, 2.0, 30), "28": "", "14": "", "7": (100, 1.0, 50), "0": (40, 2.0, 30)},
            "alpha": {w0: "", w1: (10, 0.0, 9), w2: (15, 0.0, 9), "28": "", "14": "", "7": (10, 0.0, 9), "0": (15, 0.0, 9)},
            "beta": {w0: None, w1: None, w2: (7, 0.0, 7), "28": None, "14": None, "7": None, "0": (7, 0.0, 7)}},
            {"claude": None, "alpha": None, "beta": None, "gone": "no clone here"})
        self.assertIn(f"{w2}\ncode: -60\n", page)          # the cleanup week, below zero
        self.assertIn(f"{w1}\ncode: 100\n", page)
        self.assertIn(f"{w2}\ncode: 5\n", page)            # beta's past is unknown: no growth claimed for it
        tile = lambda label: re.search(rf'<div class="tile"><b>([^<]*)</b><span>{label}</span>(.*?)</div>', page).groups()
        self.assertEqual(tile("code lines added, 7d")[0], "-55")
        self.assertEqual(tile("copy-paste share of code, claude")[0], "2%")
        self.assertIn('class="bad"', tile("copy-paste share of code, claude")[1])
        self.assertEqual(tile("largest code file, lines")[0], "30")
        row = lambda repo: re.findall(r"<td[^>]*>([^<]*)</td>", re.search(rf"<tr><td>{repo}</td>.*?</tr>", page)[0])
        self.assertEqual(row("claude")[7:10], ["-60", "+40", "2.0%"])
        self.assertEqual(row("beta")[7:9], ["–", "–"])
        self.assertEqual(row("gone"), ["gone", "no clone here"] + ["–"] * 9)

    def test_no_list_of_repos_says_so(self):
        self.assertIn("is not on this machine", self.repos_page({}, {}))

    def test_usage_window_renders_and_cost_tab_is_13_weeks(self):
        page = self.render("window", lambda cx: None)
        self.assertIn("in this usage-limit window", page)
        self.assertIn("on pace for $0", page)
        self.assertIn("last 13 whole weeks", page)

    def test_session_cost_stats_get_one_chart_per_model(self):
        def setup(cx):
            for i, m in enumerate(("claude-opus-5-5", "claude-opus-5-5", "claude-opus-5-5", "claude-sonnet-5-5") * 2):
                cx.execute("insert into sessions(session_id, started_at, model, cost_usd) values (?, ?, ?, ?)", (f"m{i}", day(1), m, 1.0 + i))
        page = self.render("permodel", setup)
        self.assertIn("Session $ for opus (6 sessions), rolling 7 days: p25, avg, p90", page)
        self.assertIn("Session $ for sonnet (2 sessions)", page)

    def test_session_length_buckets_leave_no_gap(self):
        def setup(cx):
            for i, secs in enumerate((299.9, 300, 3599.5, 3600, 3600.5)):
                cx.execute("insert into sessions(session_id, started_at, elapsed_seconds) values (?, ?, ?)", (f"s{i}", day(1), secs))
        page = self.render("buckets", setup)
        self.assertRegex(page, r"under 5 min: 1\n5 min to 1 h: 3\nover 1 h: 1\ntotal: 5")


class DeskTest(unittest.TestCase):
    """lanes.Desk over a hand-built database: what counts as a sitting, and what its numbers carry."""
    NOW = int(time.time() // 60)

    def desk(self, stretches, keys=(), games=(), friction=(), prompts=(), present=None, end=None, sent=(), rebukes=()):
        """Minutes count back from now: stretches are (first, length) at the desk, the radar knowing every minute between."""
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "t.db"); at = {a + i for a, n in stretches for i in range(n)}
            cx = sqlite3.connect(db)
            cx.executescript("create table presence(device, minute, present, seen); create table input(host, minute, keys);"
                             "create table input_win(host, minute, category, seconds); create table friction(ts, retracted, session_id, turn_index, type);"
                             "create table sent_prompts(path, session_id, line, ts);"
                             "create table decisions(ts); create table typed_prompts(ts); create table sessions(session_id, started_at, ts, ended_at);")
            iso = lambda m: dt.datetime.fromtimestamp((self.NOW + m) * 60, dt.timezone.utc).isoformat()
            if at:
                cx.executemany("insert into presence values ('desk', ?, ?, 60)",
                               [(self.NOW + m, (present or {}).get(m, 60) if m in at else 0) for m in range(min(at), (max(at) if end is None else end) + 1)])
            cx.executemany("insert into input values ('h', ?, ?)", [(self.NOW + m, k) for m, k in keys])
            cx.executemany("insert into input_win values ('h', ?, 'game', 60)", [(self.NOW + m,) for m in games])
            cx.executemany("insert into friction(ts, retracted) values (?, 0)", [(iso(m),) for m in friction])
            cx.executemany("insert into sent_prompts values (?1, ?1, ?2, ?3)", [(s, line, iso(m)) for s, line, m in sent])
            cx.executemany("insert into friction values (null, 0, ?, ?, 'rebuke')", rebukes)
            cx.executemany("insert into typed_prompts values (?)", [(iso(m),) for m in prompts] + [(None,)])
            cx.commit(); cx.close()
            return md.lanes.Desk(db)

    def test_each_prompt_counts_once_and_a_rebuke_marks_the_prompt_it_was_queued_as(self):
        cx = sqlite3.connect(":memory:")
        cx.executescript("create table friction(session_id, turn_index, type, retracted); create table sent_prompts(path, session_id, line, ts);")
        self.assertEqual(md.lanes._sent(sqlite3.connect(":memory:")), [])  # a database from before the table
        at = "2026-10-05T10:0%d:00Z"
        cx.executemany("insert into sent_prompts values (?,?,?,?)", [("a", "a", 3, at % 0), ("a", "a", 9, at % 2), ("b", "b", 1, at % 1), ("fork", "f", 3, at % 0)])
        cx.executemany("insert into friction values (?,?,?,?)", [("a", 7, "rebuke", 0), ("b", 1, "rebuke", 1), ("b", 1, "override", 0)])
        self.assertEqual([(s, bad) for _, s, bad in md.lanes._sent(cx)], [("a", False), ("b", False), ("a", True)])

    def test_a_gap_over_the_break_length_ends_a_sitting(self):
        brk = md.lanes.BREAK
        for gap, want in ((brk, [40 + brk]), (brk + 1, [20, 20])):
            with self.subTest(gap=gap):
                self.assertEqual([s.n for s in self.desk([(-100, 20), (-80 + gap, 20)]).sittings], want)

    def test_the_notice_starts_a_sitting_where_the_page_does(self):
        """metrics-live.py's start, asked at every minute you were there of a day of all sorts of breaks."""
        m = self.NOW - 600; at = {m - 1: 0}
        for there, away in ((50, 1), (20, 5), (30, 6), (3, 5), (9, 40), (1, 7), (70, 5), (45, 90), (20, 0)):
            at.update({m + i: 60 for i in range(there)}); m += there
            at.update({m + i: 0 for i in range(away)}); m += away
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "presence", "desk"))
            for k, s in at.items():
                day = dt.datetime.fromtimestamp(k * 60, dt.timezone.utc).strftime("%Y-%m-%d")
                with open(os.path.join(d, "presence", "desk", day + ".jsonl"), "a") as f:
                    f.write('{"minute":%d,"present":%d,"seen":60}\n' % (k, s))
            read = md.lanes.radar(d, m)
        self.assertEqual(read, at)
        page = self.desk([(k - self.NOW, 1) for k, s in at.items() if s])
        starts = {k: s.a for s in page.sittings for k in range(s.a, s.a + s.n) if at[k]}
        self.assertEqual(len(page.sittings), 4)  # the lone minute is too short to draw
        for k, a in starts.items():
            self.assertEqual(md.lanes.sat_down(at, k * 60 + 59) // 60, a)
        self.assertIsNone(md.lanes.sat_down(at, (m + md.lanes.BREAK + 1) * 60))
        self.assertIsNone(md.lanes.sat_down({}, m * 60))

    def test_half_a_minute_there_keeps_the_minute(self):
        for secs, want in ((30, [45]), (29, [19, 20])):  # the minute lost makes five empty ones six
            with self.subTest(secs=secs):
                self.assertEqual([s.n for s in self.desk([(-100, 20), (-75, 20)], present={-81: secs}).sittings], want)

    def test_a_sitting_carries_only_its_own_keys_and_friction(self):
        d = self.desk([(-100, 20), (-60, 20)], keys=[(-90, 100), (-70, 7), (-50, 30)], friction=(-95, -65, -45, -44))
        self.assertEqual([(sum(s.keys), len(s.friction)) for s in d.sittings], [(100, 1), (30, 2)])
        self.assertEqual(d.typed(self.NOW - 100, self.NOW), 137)  # keys away from the desk still count in the day

    def test_a_game_counts_in_the_hours_and_is_told_apart(self):
        d = self.desk([(-120, 120)], keys=[(-100, 500), (-10, 40)], games=range(-120, -30))
        a, b = self.NOW - 120, self.NOW
        self.assertEqual((d.hours(a, b), d.hours(a, b, True), d.typed(a, b), d.typed(a, b, True)), (2, 1.5, 540, 500))
        self.assertTrue(d.sittings[0].game)
        self.assertIn('class="ga"', md.lanes.sittings_html(d))

    def test_prompts_no_computer_recorded_mark_the_keys_incomplete(self):
        for prompts, want in (((-50, -40), False), ((-50, -40, -30), True)):
            self.assertEqual(self.desk([(-60, 60)], prompts=prompts).sittings[0].incomplete, want)
        self.assertFalse(self.desk([(-60, 60)], keys=[(m, 9) for m in range(-60, 0)], prompts=(-50, -40, -30)).sittings[0].incomplete)

    def test_a_week_the_radar_barely_saw_is_not_compared(self):
        d = self.desk([(-60, 60)])
        self.assertEqual(d.windows(d.hours, 2), [None, 1])

    def test_keys_from_before_the_radar_are_still_a_record(self):
        week = md.lanes.WEEK
        every = lambda first, last: [(m, 10) for m in range(first, last, 30)]
        for old, want in ((every(-3 * week, -week), [False, True, True, True]),
                          (every(-5 * week // 2, -week), [False, False, True, True]),  # half a week is too little to compare
                          (every(-3 * week, -3 * week + 1440) + every(-2 * week, -week), [False, False, True, True]),  # so is one day of it
                          ([(m, 0) for m, _ in every(-3 * week, -2 * week)] + every(-2 * week, -week), [False, False, True, True])):  # rows from before keys were counted
            with self.subTest(first=old[0][0], rows=len(old)):
                d = self.desk([(-60, 60)], keys=old + [(m, 10) for m in range(-60, 0)])
                self.assertEqual([v is not None for v in d.windows(d.typed, 4, share=d.recorded)], want)

    def test_the_page_says_when_the_radar_went_silent(self):
        self.assertIn("sitting now", md.lanes.sittings_html(self.desk([(-60, 60)])))
        html = md.lanes.sittings_html(self.desk([(-600, 60)]))
        self.assertIn("radar silent since", html)

    def test_a_break_ends_the_sitting_on_the_page(self):
        self.assertIn("last sitting, until", md.lanes.sittings_html(self.desk([(-90, 60)], end=-1)))

    def test_every_chart_is_well_formed(self):
        import xml.etree.ElementTree as ET
        d = self.desk([(-9000, 200), (-2000, 100), (-300, 90), (-60, 60)], keys=[(m, 50) for m in range(-9000, 0)], friction=(-50,), games=range(-2000, -1900),
                      sent=[("a", 1, 0), ("b", 1, 0.1), ("a", 5, 0.2)], rebukes=[("a", 4)])
        svgs = re.findall(r"<svg.*?</svg>", md.lanes.sittings_html(d) + md.lanes.hours_html(d), re.S)
        self.assertEqual(len(svgs), 5)
        hops = next(s for s in svgs if "3 prompts across 2 sessions" in s)
        self.assertEqual((hops.count("<circle"), hops.count(", a rebuke")), (2, 1))
        for s in svgs: ET.fromstring(s)

    def test_a_day_starts_at_eight(self):
        t = lambda *a: int(dt.datetime(*a, tzinfo=md.lanes.TZ).timestamp() // 60)
        self.assertEqual(md.lanes.day_start(t(2026, 12, 18, 4, 3)), t(2026, 12, 17, 8))
        self.assertEqual(md.lanes.day_start(t(2026, 12, 18, 8, 0)), t(2026, 12, 18, 8))
        self.assertEqual(md.lanes.day_start(t(2026, 11, 1, 12, 0)), t(2026, 11, 1, 8))  # the clocks changed that night


if __name__ == "__main__":
    unittest.main()
