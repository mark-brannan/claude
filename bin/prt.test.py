#!/usr/bin/env python3
# Tests for prt: planning, launching and merging. Run: python3 bin/prt.test.py
# What holds a PR, its verdicts and cards are in prt-judge.test.py; the gh stub
# and run_prt are in prt_harness.py.
#
# What matters: a dry run writes nothing and posts nothing; every PR gets
# one next step (merge, fix, wait, you, park) from its signals; a PR another
# session holds waits, and so does one whose claim could not be read; the cap
# and the budget hold, counting what a continued run already spent; missing or
# malformed config exits 2; a launch claims each fix PR before writing anything
# for it; the scope is every repo by default, and named PRs are the whole
# scope; a Decide line becomes one Needs-ruling card, and pull/1 is not
# pull/12; spend is priced from the agent's transcript and recorded as one
# critical-review row; the queue line is only printed unless --merge, and
# --merge enforces the criteria and puts the merge label on as the agent App;
# clean removes only the prt-* worktrees nothing claims.
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True  # no __pycache__ left beside the tools
from prt_harness import (
    ACTIONS, BOT, CLAUDE, CLEAR, CONFIG, CS, FIXES, HUMAN, NEXT, PRS, PRT, REPO, SID, UNJUDGED, PrtBase, load_prt,
    ROOT, node, page, rest_fixtures, run_or_stub, run_prt,
)


class PrtTest(PrtBase):
    def test_00_the_program_and_the_in_process_run_answer_alike(self):
        """What run_prt stands in for: prt as a program, its gh the stub on PATH; and
        what a forked tool stands in for: the tool as a program."""
        reached = False
        for args in ([*FIXES, "--dry-run", "--json", "--run", "prt-same"], ["queue", f"https://github.com/{REPO}/pull/1"],
                     [*FIXES, "--dry-run", "--cap", "fifteen"], ["--help"]):
            with mock.patch.dict(os.environ, {"PRT_TEST_SPAWN": "1"}):
                program = run_prt(args, self.env)
            (self.T / "stub" / "calls").unlink(missing_ok=True)
            here = run_prt(args, self.env)
            self.assertEqual(here, program, args)
            reached = reached or bool(self.calls())
        self.assertTrue(reached, "no in-process run reached the stub")
        store = str(ROOT / "bin" / "work-item")
        for words in ([str(CS), "read", f"https://github.com/{REPO}/pull/5"], [str(CS), "card-claim"],
                      [store, "list"], [store, "fold", "nope"], [store]):
            program, forked = (run([sys.executable, *words], env=self.env, capture_output=True, text=True)
                               for run in (subprocess.run, run_or_stub))
            self.assertEqual((forked.returncode, forked.stdout, forked.stderr),
                             (program.returncode, program.stdout, program.stderr), words)

    def test_01_dry_run_plans_a_next_step_for_every_pr_and_writes_nothing(self):
        out = json.loads(self.prt("--repo", REPO, "--dry-run", "--json"))
        p = {f["number"]: f for g in out["repos"] for f in g["prs"]}
        self.assertEqual({n: f["next"] for n, f in p.items()}, NEXT)
        self.assertTrue(p[3]["why"].startswith("labelled blocked"))
        self.assertEqual(p[4]["why"], "answer 1 thread(s) from a person")
        self.assertIn("claimed by 99999999", p[5]["why"])
        self.assertEqual(p[7]["why"], "auto-merge armed by me")
        self.assertIn("threads unread", p[8]["why"])
        self.assertEqual((p[1]["why"], p[1]["judge"]), (UNJUDGED, [UNJUDGED]))
        # a path and a Decide thread say where to look, and decide nothing
        for n, path in ((2, "hooks/a.sh"), (10, "skills/x/decided.md")):
            self.assertTrue(p[n]["why"].startswith(UNJUDGED + ": look for "), p[n]["why"])
            self.assertIn(path, p[n]["why"])
            self.assertEqual(p[n]["answer_for"], [path])
        self.assertIn("1 Decide thread(s) open", p[18]["judge"][0])
        self.assertEqual(p[9]["desk"], [])
        self.assertEqual(p[12]["why"], "draft: its author has not finished it")
        self.assertEqual((p[13]["why"], p[13]["judge"]), (UNJUDGED, [UNJUDGED]), "a release is judged like any other")
        self.assertEqual(p[19]["why"], "checks pending")
        self.assertIn("merge label", p[17]["why"])
        self.assertEqual((p[15]["why"], p[15]["model"]), ("fixup-hard: one retry on the stronger model", "opus"))
        self.assertEqual(p[1]["start_sha"], f"{1:040d}")
        self.assertIsNone(p[1]["sid"])
        self.assertIn("answer bot threads", p[6]["actions"])
        self.assertIn("resolve conflicts", p[11]["actions"])
        self.assertEqual(p[6]["pencils"], 1)
        self.assertIsNone(p[1]["est_usd"])
        self.assertEqual(list((self.T / "items").iterdir()), [])
        self.assertEqual(self.writes(), [])
        self.assertEqual(out["next"], {"merge": 1, "fix": 4, "wait": 14, "you": 0, "park": 0})
        self.assertEqual(out["batch"]["worked"], 4)
        text = self.prt("--repo", REPO, "--dry-run")
        self.assertIn("next: merge 1 · fix 4 · wait 14 · you 0 · park 0", text)

    def test_01a_behind_is_shown_never_an_action(self):
        """The fixup contract (pickup skill, section 6): the queue updates a merely-behind branch."""
        p = self.plan(*FIXES, "--dry-run", env={"PRT_FAKE_BEHIND": "3"})
        self.assertEqual(p[6]["behind"], 3)
        self.assertNotIn("update", p[6]["actions"])

    def test_01b_without_graphql_the_rest_path_plans_the_same(self):
        """Cloud sessions refuse GraphQL; REST plus the CCR threads must give the same plan."""
        rest_fixtures(self.T / "stub", REPO, PRS)
        want = self.plan("--repo", REPO, "--dry-run")
        refused = "GitHub GraphQL is not available from Claude Code sessions; use the REST API (HTTP 403)"
        got = self.plan("--repo", REPO, "--dry-run", env={"STUB_GRAPHQL_FAIL": refused})
        # #8 fakes a GraphQL page cap that the CCR route does not have. pr-blockers' own
        # lines differ only by the threads the GraphQL stub does not serve it.
        same = lambda p: {n: {k: v for k, v in f.items() if k != "blockers"} for n, f in p.items() if n != 8}
        self.assertEqual(same(got), same(want))
        self.assertEqual(got[6]["bot_threads"], 1)
        self.assertEqual(got[4]["human_threads"], 1)
        self.assertEqual(got[1]["ci"], "green")
        self.assertEqual(self.writes(), [])

    def test_01e_a_named_pr_is_read_by_number_never_by_listing_its_repo(self):
        """GitHub prices a listing by its page size: one named PR cost 53 points of a shared hourly budget."""
        calls = self.T / "stub" / "calls"
        calls.write_text("")
        got = self.plan(f"{REPO}#1", f"{REPO}#6", "--dry-run")
        self.assertEqual(sorted(got), [1, 6])
        self.assertEqual(got[1], self.plan("--repo", REPO, "--dry-run")[1])
        calls.write_text("")
        self.plan(f"{REPO}#1", "--dry-run")
        self.assertNotIn("pullRequests(", calls.read_text())

    def test_01h_left_scopes_the_plan_to_threads_ending_on_the_ci_fixers_hand_off(self):
        """The CI fixer never returns to a thread it replied to, so its hand-off waits on a run."""
        sign = "\n\n🤖 claude-fixer · claude-sonnet-5-5 · medium · run 9\n"

        def ending(n, *lasts):
            pr = node(n, threads=[(CLAUDE, "[should] x")] * len(lasts))
            for t, last in zip(pr["reviewThreads"]["nodes"], lasts):
                who, body = last if isinstance(last, tuple) else (ACTIONS, last)
                t["last"] = {"nodes": [{"body": body, "author": who}]}
            return {**pr, "url": f"https://github.com/o/z/pull/{n}"}
        left = "🤖 Left for the author: needs a test in another file." + sign
        nodes = [ending(91, left, "🤖 Not taken by the fixer: a deletion." + sign, "🤖 Fixed in abc1234 (agent edit)." + sign,
                        "🤖 Deferred: needs a test in another file." + sign),  # its thread stayed open: the resolve failed
                 ending(92, "🤖 Rejected by the fixer: moot. No change made." + sign, "[should] x"),
                 # answered since, a person quoting the words, and the words with no fixer signature
                 ending(93, "Done in abc1234.", "> 🤖 Left for the author: x." + sign, "🤖 Left for the author: x.",
                        # the fixer's exact words from anyone else: a public pull request takes any comment
                        (HUMAN, left), ({"login": "stranger"}, left), (None, left))]
        (self.T / "stub" / "graphql-z.json").write_text(page(nodes))
        every = self.plan("--repo", "o/z", "--dry-run")
        self.assertEqual({n: f["fixer_left"] for n, f in every.items()}, {91: 3, 92: 0, 93: 0})
        got = self.plan("--repo", "o/z", "--left", "--dry-run")
        self.assertEqual(sorted(got), [91])
        self.assertEqual(got[91], every[91])
        self.assertIn("3 left by the CI fixer", self.prt("--repo", "o/z", "--left", "--dry-run"))
        # a PR whose threads were not all read may hold one: it stays in
        nodes[1]["reviewThreads"]["totalCount"] = 101
        (self.T / "stub" / "graphql-z.json").write_text(page(nodes))
        self.assertEqual(sorted(self.plan("--repo", "o/z", "--left", "--dry-run")), [91, 92])

    def test_01f_a_named_number_that_is_no_open_pr_is_left_out(self):
        closed = {**node(90), "state": "CLOSED"}
        (self.T / "stub" / "graphql-z.json").write_text(page([{**closed, "url": "https://github.com/o/z/pull/90"}]))
        self.assertEqual(self.plan("o/z#90", "o/z#91", "--dry-run"), {})

    def test_01g_the_rest_path_reads_only_the_named_prs(self):
        rest_fixtures(self.T / "stub", REPO, PRS)
        calls = self.T / "stub" / "calls"
        calls.write_text("")
        refused = "GitHub GraphQL is not available from Claude Code sessions; use the REST API (HTTP 403)"
        self.assertEqual(sorted(self.plan(f"{REPO}#1", "--dry-run", env={"STUB_GRAPHQL_FAIL": refused})), [1])
        self.assertNotIn(f"repos/{REPO}/pulls/6", calls.read_text())

    def test_01d_a_full_ccr_thread_list_reads_as_unread(self):
        """The CCR route does not page, so 100 threads may be a truncated list."""
        rest_fixtures(self.T / "stub", REPO, PRS)
        (self.T / "stub" / "rest-pulls-r-1-ccr-review_threads.json").write_text(json.dumps(
            [{"resolved": True, "outdated": False, "path": "x", "line": 1, "comment_ids": [i]} for i in range(100)]))
        refused = "GitHub GraphQL is not available from Claude Code sessions; use the REST API (HTTP 403)"
        got = self.plan(f"{REPO}#1", "--dry-run", env={"STUB_GRAPHQL_FAIL": refused})
        self.assertIn("threads unread", got[1]["why"])
        (self.T / "stub" / "rest-pulls-r-1-ccr-review_threads.json").write_text("[]")

    def test_01c_any_other_graphql_failure_is_not_a_fallback(self):
        out = self.prt("--repo", REPO, "--dry-run", env={"STUB_GRAPHQL_FAIL": "HTTP 502 bad gateway"}, code=1)
        self.assertEqual(out, "")

    def test_02_cap_holds_smallest_first(self):
        p = self.plan(*FIXES, "--dry-run", "--cap", "1")
        self.assertEqual([n for n, f in p.items() if f["next"] == "fix"], [11])
        self.assertTrue(p[6]["why"].startswith("over the cap of 1: "), p[6]["why"])
        self.assertEqual(p[6]["next"], "wait")

    def test_02a_default_is_no_cap_config_sets_it_and_a_flag_beats_config(self):
        env = self.config("prt-config.json", CONFIG)
        out = json.loads(self.prt(*FIXES, "--dry-run", "--json", env=env))
        self.assertEqual(out["cap"], 0)
        self.assertEqual(self.fixing(self.plan(*FIXES, "--dry-run", env=env)), [6, 11, 15])
        env = self.config("prt-config.json", dict(CONFIG, limits={"prt": {"pr_cap": 1, "budget_usd": 60, "pr_budget_usd": 5}}))
        p = self.plan(*FIXES, "--dry-run", env=env)
        self.assertEqual(self.fixing(p), [11])
        self.assertIn("over the cap of 1", p[6]["why"])
        self.assertEqual(len(self.fixing(self.plan(*FIXES, "--dry-run", "--cap", "2", env=env))), 2)

    def test_02b_a_cap_that_cannot_be_read_refuses_and_an_absent_one_is_no_cap(self):
        um = CONFIG["unattended_merge"]
        for absent in ({"prt": {"budget_usd": 60, "pr_budget_usd": 5}}, {"prt": {"pr_cap": None, "budget_usd": 60, "pr_budget_usd": 5}}):
            env = self.config("prt-config-bad.json", {"limits": absent, "unattended_merge": um})
            out = json.loads(self.prt(*FIXES, "--dry-run", "--json", env=env))
            self.assertEqual(out["cap"], 0, absent)
        for bad in ("fifteen", "15", -1, 1.5, True, [3]):
            env = self.config("prt-config-bad.json", {"limits": {"prt": {"pr_cap": bad, "budget_usd": 60, "pr_budget_usd": 5}},
                                                      "unattended_merge": um})
            rc, out, err = run_prt([*FIXES, "--dry-run"], {**self.env, **env})
            self.assertEqual((rc, out), (2, ""), (bad, err))
            self.assertIn("limits.prt.pr_cap", err)
            self.assertIn("is not a count of PRs", err)
        self.assertEqual(run_prt([*FIXES, "--dry-run", "--cap", "fifteen"], {**self.env, **env}),
                         (2, "", "prt: --cap fifteen is not a count of PRs\n"))
        self.assertEqual(len(self.fixing(self.plan(*FIXES, "--dry-run", "--cap", "2", env=env))), 2)

    def test_02c_missing_or_malformed_budget_and_criteria_refuse_with_exit_2(self):
        um = CONFIG["unattended_merge"]
        cases = [
            ({"limits": {"prt": {}}, "unattended_merge": um}, "limits.prt.budget_usd"),
            ({"limits": {"prt": {"budget_usd": "60"}}, "unattended_merge": um}, "limits.prt.budget_usd"),
            ({"limits": {"prt": {"budget_usd": 0}}, "unattended_merge": um}, "limits.prt.budget_usd"),
            ({"limits": {"prt": {"budget_usd": 60, "pr_budget_usd": 5}}}, "unattended_merge is missing"),
            ({"limits": {"prt": {"budget_usd": 60, "pr_budget_usd": 5}}, "unattended_merge": dict(um, visual="maybe")},
             "unattended_merge.visual"),
            # no path is a criterion: the key a config once had is refused, never quietly ignored
            ({"limits": {"prt": {"budget_usd": 60, "pr_budget_usd": 5}},
              "unattended_merge": dict(um, safety_paths="owner-yes")}, "unattended_merge.safety_paths is not a criterion"),
            # the fixed count of rounds is gone: the per-PR budget is the bound
            ({"limits": {"prt": {"budget_usd": 60, "pr_budget_usd": 5}}, "unattended_merge": dict(um, rounds_max=3)},
             "unattended_merge.rounds_max is not a criterion"),
            ({"limits": {"prt": {"budget_usd": 60}}, "unattended_merge": um}, "limits.prt.pr_budget_usd"),
            ({"limits": {"prt": {"budget_usd": 60, "pr_budget_usd": "5"}}, "unattended_merge": um},
             "limits.prt.pr_budget_usd"),
            ({"limits": {"prt": {"budget_usd": 60, "pr_budget_usd": 0}}, "unattended_merge": um},
             "limits.prt.pr_budget_usd"),
            ({"limits": {"prt": {"budget_usd": 60, "pr_budget_usd": 5}}, "unattended_merge": dict(um, enabled="no")},
             "unattended_merge.enabled"),
        ]
        for data, said in cases:
            env = self.config("prt-config-bad.json", data)
            for cmd in ([*FIXES, "--dry-run"], ["queue", f"{REPO}#9"]):
                if cmd[0] == "queue" and "budget" in said:
                    continue  # queue spends nothing, so it never reads the budget
                rc, out, err = run_prt(cmd, {**self.env, **env})
                self.assertEqual((rc, out), (2, ""), (data, cmd, err))
                self.assertIn(said, err)
        # the flag is the way past a budget config cannot give
        env = self.config("prt-config-bad.json", {"limits": {"prt": {"pr_budget_usd": 5}}, "unattended_merge": um})
        self.assertEqual(self.fixing(self.plan(*FIXES, "--dry-run", "--budget", "60", env=env)), [6, 11, 15])

    def test_02d_the_budget_stop_claims_only_what_fits(self):
        # A fix is guessed at $1.75 on sonnet: $2 fits one, smallest first.
        p = self.plan(*FIXES, "--dry-run", "--budget", "2")
        self.assertEqual(self.fixing(p), [11])
        self.assertTrue(p[6]["why"].startswith("budget: $0.00 spent of $2.00"), p[6]["why"])
        self.assertEqual(p[6]["next"], "wait")
        # A continued run counts what it already logged as spent.
        items = self.T / "budget-items"
        items.mkdir(exist_ok=True)
        (items / "a.md").write_text("## Log\n2026-01-01T00:00:00Z abcdef12 cost tokens=1 usd=59.0 by=prt run=prt-x\n"
                                    "2026-01-01T00:00:00Z abcdef12 cost tokens=1 usd=50.0 by=prt run=prt-other\n")
        env = {"WORK_ITEM_DIR": str(items)}
        out = json.loads(self.prt(*FIXES, "--dry-run", "--json", "--run", "prt-x", env=env))
        self.assertEqual(out["batch"]["spent_usd"], 59.0)
        self.assertEqual(out["next"]["fix"], 0)
        out = json.loads(self.prt(*FIXES, "--dry-run", "--json", "--run", "prt-y", env=env))
        self.assertEqual((out["run"], out["batch"]["spent_usd"], out["next"]["fix"]), ("prt-y", 0.0, 3))
        self.prt(*FIXES, "--dry-run", "--run", "x;y", code=2)
        self.prt(*FIXES, "--dry-run", "--budget", "lots", code=2)

    def test_02e_the_pr_budget_and_a_fixup_hard_retry_park_and_nothing_else(self):
        items = self.T / "round-items"
        items.mkdir(exist_ok=True)
        est = "2026-01-01T00:00:00Z abcdef12 prt estimate usd=1.75 score=1 run=prt-{}\n"
        cost = "2026-01-01T00:00:00Z abcdef12 cost tokens=1 usd={} by=prt run=prt-{}\n"
        stop = "## Log\n2026-01-01T00:00:00Z abcdef12 stop home={}\n"
        # spend over every run counts against the PR's budget of $5
        (items / "six.md").write_text(stop.format(f"{REPO}#6") + est.format("a") + est.format("b")
                                      + cost.format(3.0, "a") + cost.format(2.5, "b"))
        (items / "eleven.md").write_text(stop.format(f"{REPO}#11") + est.format("a") + cost.format(4.9, "a"))
        (items / "fifteen.md").write_text(stop.format(f"{REPO}#15") + est.format("a").strip() + " retry=fixup-hard\n")
        p = self.plan(*FIXES, "--dry-run", env={"WORK_ITEM_DIR": str(items)})
        self.assertEqual((p[6]["next"], p[6]["why"]), ("park", "spent $5.50 of $5.00 over 2 rounds; left: answer bot threads"))
        self.assertEqual((p[11]["next"], p[11]["rounds"], p[11]["pr_spent_usd"]), ("fix", 1, 4.9))
        self.assertEqual(p[15]["next"], "park")
        self.assertIn("retry on the stronger model gave up too", p[15]["why"])
        # a round whose fixer logged no spend counts at its estimate: three reach the budget
        (items / "six.md").write_text(stop.format(f"{REPO}#6") + est.format("a") * 2 + est.format("b"))
        (items / "eleven.md").write_text(stop.format(f"{REPO}#11") + est.format("a") * 2 + cost.format(1.0, "a"))
        p = self.plan(*FIXES, "--dry-run", env={"WORK_ITEM_DIR": str(items)})
        self.assertEqual((p[6]["next"], p[6]["why"]), ("park", "spent $5.25 of $5.00 over 3 rounds; left: answer bot threads"))
        self.assertEqual((p[11]["next"], p[11]["pr_spent_usd"]), ("fix", 2.75))

    def test_03_a_claim_read_that_says_nothing_waits(self):
        p = self.plan(*FIXES, "--dry-run", env={"CLAUDE_CLAIM_STAMP": "off"})
        self.assertEqual((p[6]["next"], p[6]["why"]), ("wait", "unverified: claim-stamp gave no answer"))

    def test_04_scope_bare_is_every_repo_and_named_prs_are_the_whole_job(self):
        out = self.prt("--project", "p", "--owner", "o", "--dry-run")
        self.assertIn(" in 2 repos", out.splitlines()[0])
        self.assertIn("  s#1 ", out)
        self.assertIn("  r#1 ", out)
        self.assertLess(out.index("o/r · clone"), out.index("o/s · clone"))
        self.assertIn("(cloned at launch)", out)
        quick = {"STUB_REPO": REPO, "CLAUDE_CLAIM_STAMP": "off"}
        # No scope flag: every repo of the owner with an open PR, whatever the checkout.
        bare = json.loads(self.prt("--dry-run", "--json", env=quick))
        self.assertEqual([g["repo"] for g in bare["repos"]], ["o/r", "o/s"])
        self.assertEqual(bare["scope"], "every repo of o")
        # Named PRs, as refs or URLs, are the scope: nothing else is planned.
        named = self.plan("--dry-run", f"{REPO}#6", "https://github.com/o/s/pull/1", by_ref=True, env=quick)
        self.assertEqual(sorted(named), ["o/r#6", "o/s#1"])
        one = json.loads(self.prt(f"{REPO}#11", "--dry-run", "--json", env=quick))
        self.assertEqual([g["repo"] for g in one["repos"]], [REPO])
        self.assertEqual([f["number"] for g in one["repos"] for f in g["prs"]], [11])
        self.assertEqual(self.writes(), [])

    def test_05_launch_claims_first_and_a_second_run_finds_them_claimed(self):
        run_or_stub([sys.executable, str(CS), "card-claim", f"https://github.com/{REPO}/pull/6", "f" * 32],
                    env=self.env, check=True, capture_output=True)
        before = len(self.writes())
        first = self.plan(*FIXES)
        self.assertEqual(first[6]["next"], "wait")
        self.assertIn("ffffffff", first[6]["why"])
        self.assertIsNone(first[6]["sid"])
        worked = self.fixing(first)
        self.assertEqual(worked, [11, 15])
        for n in worked:
            self.assertRegex(first[n]["sid"], r"^[0-9a-f]{32}$")
            self.assertEqual(first[n]["start_sha"], f"{n:040d}")
            self.assertEqual(first[n]["clone"], str(self.T / "cache" / "prt" / "o" / "r"))
        posted = [c for c in self.writes()[before:] if "/comments" in c]
        self.assertEqual(sorted(int(c.split("issues/")[1].split("/")[0]) for c in posted), worked)
        second = self.plan(*FIXES)
        self.assertEqual(self.fixing(second), [])
        self.assertIn("claimed", second[11]["why"])
        items = sorted((self.T / "items").glob("*.md"))
        homes = [l.split("home=")[1].strip() for f in items for l in f.read_text().splitlines()
                 if "home=" in l]
        self.assertEqual(sorted(homes), sorted(f"{REPO}#{n}" for n in worked))
        text = "".join(f.read_text() for f in items)
        self.assertEqual(text.count("prt estimate usd="), 2)
        self.assertEqual(text.count("push=yes"), 2, "each round's estimate records how it may push")
        self.assertEqual(text.count("retry=fixup-hard"), 1, "only the fixup-hard PR's round is its retry")
        self.prt("release", f"{REPO}#11", first[11]["sid"])
        again = self.plan(*FIXES, "--dry-run")
        self.assertEqual((again[11]["next"], again[11]["rounds"]), ("fix", 1))
        # A store error releases the claim just taken instead of holding it for an hour.
        frozen = [self.T / "items", *(self.T / "items").glob("*.md")]
        for f in frozen:
            f.chmod(0o500 if f.is_dir() else 0o400)
        try:
            third = self.plan(*FIXES)
        finally:
            for f in frozen:
                f.chmod(0o700 if f.is_dir() else 0o600)
        self.assertTrue(third[11]["why"].startswith("store write failed, claim released"), third[11]["why"])
        self.assertIsNone(third[11]["sid"])
        self.assertEqual(self.plan(*FIXES, "--dry-run")[11]["next"], "fix")
        self.prt("release", f"{REPO}#15", first[15]["sid"])

    def triage_store(self, name):
        """(items dir, add): a store of its own; add(n, state, ...) puts a card for o/z#n there and
        that PR's state in the stub, and returns the card's id."""
        items = self.T / f"{name}-items"
        items.mkdir()

        def add(n, state, merged=False, brief="Triage {url}: one critical review, fixes to the fixup contract.",
                home="o/z#{n}", held="", owner="agent", log=()):
            i, at = f"{1791000000 + n}bbbbbbbb", "2026-01-01T00:00:00Z"
            pr = self.T / "stub" / f"rest-pulls-z-{n}.json"
            pr.write_text(json.dumps({"number": n, "state": state, "merged": merged}) if state else "not json")
            self.addCleanup(pr.unlink)
            (items / f"{i}.md").write_text(
                f"# pr {n}\n\n## Brief\n{brief.format(url=f'https://github.com/o/z/pull/{n}')}\n\n## Log\n"
                f"{at} abcdef12 status=open owner={owner} repo=o/z home={home.format(n=n)}\n"
                + (f"{held} 99999999 status=claimed\n" if held else "")
                + "".join(f"{at} abcdef12 {l}\n" for l in log))
            return i
        return items, add

    def fold(self, items, i):
        out = run_or_stub([sys.executable, str(ROOT / "bin" / "work-item"), "fold", i], check=True, text=True,
                          capture_output=True, env={**self.env, "WORK_ITEM_DIR": str(items)}).stdout
        return dict(l.split("=", 1) for l in out.splitlines())

    def test_05b_a_new_run_closes_the_triage_and_unstick_cards_of_a_pr_that_merged_or_closed(self):
        items, add = self.triage_store("triage")
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        merged, closed = add(1, "closed", merged=True), add(2, "closed")
        quiet = add(13, "closed", merged=True, held="2026-01-01T00:00:01Z")  # a holder gone quiet has let go
        stuck = "Unstick {url}: parked"
        unstuck = [add(14, "closed", merged=True, brief=stuck), add(15, "closed", brief=stuck)]
        kept = {"open PR": add(3, "open"),
                "open PR, stuck": add(16, "open", brief=stuck),
                "held, stuck": add(17, "closed", merged=True, held=now, brief=stuck),
                "held": add(4, "closed", merged=True, held=now),
                "another kind of card": add(6, "closed", merged=True, brief="Review {url}: parked"),
                "triage in words, not prt's own": add(7, "closed", merged=True, brief="Triage the warnings on {url}: two"),
                "another home": add(8, "closed", merged=True, home="o/z#3"),
                "the user's": add(9, "closed", merged=True, owner="human-ruling"),
                "unreadable PR": add(10, "")}
        env = {"WORK_ITEM_DIR": str(items)}
        before = {p.name: p.read_text() for p in items.iterdir()}

        def run(*args):
            return json.loads(self.prt("--repo", "o/s", "--json", *args, env=env))
        dry = run("--dry-run")
        self.assertEqual([l.split()[1] for l in dry["cards_closed"]], [merged, closed, quiet, *unstuck])
        self.assertEqual(run("--run", "prt-x")["cards_closed"], [], "a later round of a run closes none")
        self.assertEqual({p.name: p.read_text() for p in items.iterdir()}, before)

        out = run()
        self.assertEqual([l.split()[1] for l in out["cards_closed"]], [merged, closed, quiet, *unstuck])
        self.assertEqual([l.split()[1] for l in out["cards_not_closed"]], [kept["unreadable PR"]])
        for n, i, how in ((1, merged, "PR merged"), (2, closed, "PR closed unmerged"), (13, quiet, "PR merged"),
                          (14, unstuck[0], "PR merged"), (15, unstuck[1], "PR closed unmerged")):
            self.assertEqual(self.fold(items, i)["status"], "done")
            self.assertTrue((items / f"{i}.md").read_text().rstrip().endswith(
                f"status=done evidence=https://github.com/o/z/pull/{n} {how}"))
        for why, i in kept.items():
            self.assertEqual((items / f"{i}.md").read_text(), before[f"{i}.md"], why)
        self.assertEqual(run()["cards_closed"], [], "closed once")

    def test_05b2_a_card_that_asks_for_more_than_its_pr_stays_open(self):
        items, add = self.triage_store("more")
        own, minted = "Triage {url}: one critical review, fixes to the fixup contract.", "PR: {url}"
        said = f"prt verdict kind=judged sha={'a' * 40} value="
        hold, clear, yes = f"{said}hold note=Hidden: nobody would see it", f"{said}clear", f"prt said-yes sha={'a' * 40}"
        shut = [add(1, "closed", merged=True, brief=minted),
                add(2, "closed", merged=True, log=[hold, clear]),
                add(3, "closed", merged=True, log=[hold, yes]),
                add(18, "closed", merged=True, brief="points: 2\n" + own)]
        kept = {"a second step under prt's line": add(4, "closed", merged=True, brief=own + "\n\nThen deploy it to the boat."),
                "a second step on prt's line": add(5, "closed", merged=True, brief=own + " Then deploy it."),
                "a second step under a stuck line": add(6, "closed", merged=True, brief="Unstick {url}: parked\nThen deploy it."),
                "the session's prompt": add(7, "closed", merged=True, brief="Fix the gate, then deploy it\n\nPR: {url}"),
                "a hand-off": add(8, "closed", merged=True, brief="Merge it, then check the boat.\nlink: {url}\nmodel: sonnet"),
                "a hold nobody answered": add(9, "closed", merged=True, log=[clear, hold]),
                "work a judgment left": add(10, "closed", merged=True, log=[f"{said}unfinished note=card the question"]),
                "a concern about the pictures": add(11, "closed", merged=True, log=[
                    f"prt verdict kind=visual sha={'a' * 40} value=concern note=Hidden: it is cut off", clear]),
                "a session's work, its PR closed unmerged": add(12, "closed", brief=minted)}
        before = {i: (items / f"{i}.md").read_text() for i in kept.values()}
        out = json.loads(self.prt("--repo", "o/s", "--json", env={"WORK_ITEM_DIR": str(items)}))
        self.assertEqual(sorted(l.split()[1] for l in out["cards_closed"]), sorted(shut))
        self.assertEqual(out["cards_not_closed"], [])
        for why, i in kept.items():
            self.assertEqual((items / f"{i}.md").read_text(), before[i], why)

    @unittest.skipIf(os.environ.get("PRT_TEST_SPAWN"), "the agent App is stubbed in this process only")
    def test_05b3_the_scheduled_run_closes_them_and_reads_no_pr_it_listed_as_open(self):
        items, add = self.triage_store("scheduled")
        ended, working = add(1, "closed", merged=True), add(2, "open")
        (self.T / "stub" / "graphql-z.json").write_text(page([node(2)]))
        calls, env = self.T / "stub" / "calls", {"WORK_ITEM_DIR": str(items), "STUB_AGENT": "1"}
        calls.write_text("")
        self.assertIn(f"card {ended} would close", self.prt("requests", "--repo", "o/z", "--dry-run", env=env))
        self.assertEqual(self.fold(items, ended)["status"], "open")
        self.assertIn(f"card {ended} closed", self.prt("requests", "--repo", "o/z", env=env))
        self.assertEqual(self.fold(items, ended)["status"], "done")
        self.assertEqual(self.fold(items, working)["status"], "open")
        self.assertNotRegex(calls.read_text(), r"repos/o/z/pulls/2(?![\d/])")

    def test_05c_named_prs_read_only_their_own_triage_cards(self):
        """Each card looked at is a REST read, out of an hourly budget every agent here shares."""
        items, add = self.triage_store("named")
        own = add(1, "closed", merged=True)
        add(2, "closed", merged=True), add(3, "open", brief="Unstick {url}: parked"), add(4, "open")
        for name in ("z", "Z"):  # the stub's fixtures are case-bound, GitHub's names are not
            (self.T / "stub" / f"graphql-{name}.json").write_text(page([]))
        calls = self.T / "stub" / "calls"

        def run(*args):
            calls.write_text("")
            out = json.loads(self.prt(*args, "--dry-run", "--json", env={"WORK_ITEM_DIR": str(items)}))
            read = sorted(int(n) for n in re.findall(r"repos/o/z/pulls/(\d+)\b", calls.read_text()))
            return [l.split()[1] for l in out["cards_closed"]], read
        self.assertEqual(run("o/z#9"), ([], []), "a named PR with no card reads none")
        # Named in another case, or by URL: still its own card, and that one read.
        for ref in ("o/z#1", "O/Z#1", "https://github.com/o/z/pull/1"):
            self.assertEqual(run(ref), ([own], [1]), ref)
        closed, read = run("--repo", "o/z")
        self.assertEqual((len(closed), read), (2, [1, 2, 3, 4]), "with no PR named, every card is read")

    def test_06_decide_makes_one_ruling_card(self):
        line = (f"- **direction** · Ship it? default: yes · undo: a revert · risk: none much · "
                f"[thread](https://github.com/{REPO}/pull/6#discussion_r1)\n")
        first = self.prt("decide", f"{REPO}#6", "-", stdin=line).strip()
        again = self.prt("decide", f"{REPO}#6", "-", stdin=line).strip()
        self.assertEqual(again, f"{first} (exists)")
        text = (self.T / "items" / f"{first}.md").read_text()
        self.assertIn("owner=human-ruling", text)
        self.assertIn("status=ready", text)
        self.assertIn(f"until: {REPO}#6 merges", text)
        self.assertIn("judgment: direction", text)
        self.assertIn(f"evidence: [thread](https://github.com/{REPO}/pull/6#discussion_r1)", text)
        self.assertEqual(text.splitlines()[0].lstrip("# "), "Ship it?", "the title is the question, never the ref")
        self.prt("decide", f"{REPO}#6", "-", stdin="- **taste** · x? default: a · undo: b · risk: c",
                 code=1)
        dear = self.prt("decide", f"{REPO}#6", "-", stdin="- **risk** · Ship it on macOS? default: yes · undo: a revert · "
                        f"risk: not tested there · unchecked: a macOS run, one CI job · [run](https://github.com/{REPO}/pull/6#r2)").strip()
        self.assertIn("unchecked: a macOS run, one CI job evidence: ", (self.T / "items" / f"{dear}.md").read_text())

    def test_07_decide_tells_pull_1_from_pull_12(self):
        line = "- **risk** · The same question? default: a · undo: b · risk: c\n"
        twelve = self.prt("decide", f"{REPO}#12", "-", stdin=line).strip()
        self.assertNotIn("ruling card", self.prt("queue", f"{REPO}#1"))  # #12's card is not #1's
        one = self.prt("decide", f"{REPO}#1", "-", stdin=line).strip()
        self.assertNotIn("exists", one)
        self.assertNotEqual(one, twelve)
        # The same boundary holds for a thread: discussion_r1 is not _r10.
        for thread in (10, 1):
            linked = line.strip() + f" · [thread](https://github.com/{REPO}/pull/1#discussion_r{thread})"
            card = self.prt("decide", f"{REPO}#1", "-", stdin=linked).strip()
            self.assertNotIn("(exists)", card)
            self.assertEqual(self.prt("decide", f"{REPO}#1", "-", stdin=linked).strip(),
                             f"{card} (exists)")

    def test_07b_a_card_links_its_pr_whatever_its_question_links(self):
        items = self.T / "linked-items"
        items.mkdir(exist_ok=True)
        env = {"WORK_ITEM_DIR": str(items)}
        for k, url in enumerate(("https://x/y/berths.png", f"https://github.com/{REPO}/issues/7", f"https://github.com/{REPO}/pull/12")):
            line = f"- **direction** · Which of these, {k}? default: A · undo: a revert · risk: low · [see]({url})\n"
            made = {}
            for n in (1, 9):  # the same question behind the same link, on two PRs: a card each
                made[n] = self.prt("decide", f"{REPO}#{n}", "-", stdin=line, env=env).strip()
                self.assertNotIn("exists", made[n])
                self.assertIn(url, (items / f"{made[n]}.md").read_text())
                self.assertEqual(self.prt("decide", f"{REPO}#{n}", "-", stdin=line, env=env).strip(), f"{made[n]} (exists)")
                self.assertIn(made[n], self.plan(f"{REPO}#{n}", "--dry-run", env=env)[n]["cards"])

        # a question that links the PR is not the one behind a picture, on either side
        asked = {}
        for q, link in (("Dark or light?", "[see](https://x/y/night.png)"), ("Ship it now?", f"[the PR](https://github.com/{REPO}/pull/16)"),
                        ("Bigger type?", "[see](https://x/y/type.png)"),
                        ("Whose words?", f"[thread](https://github.com/{REPO}/pull/16#discussion_r3)")):
            line = f"- **direction** · {q} default: A · undo: a revert · risk: low · {link}\n"
            asked[q] = self.prt("decide", f"{REPO}#16", "-", stdin=line, env=env).strip()
            self.assertNotIn("exists", asked[q], q)
            self.assertEqual(self.prt("decide", f"{REPO}#16", "-", stdin=line, env=env).strip(), f"{asked[q]} (exists)")
        self.assertEqual(set(self.plan(f"{REPO}#16", "--dry-run", env=env)[16]["cards"]), set(asked.values()))

    def test_08_queue_prints_unless_merge_and_enforces_the_criteria(self):
        before = len(self.writes())
        self.assertIn(UNJUDGED, self.prt("queue", f"{REPO}#9"))
        self.prt("queue", f"{REPO}#9", "--merge", code=1)
        self.judged(9, 2)
        self.judge(1)
        out = self.prt("queue", f"{REPO}#9")
        self.assertIn("label merge", out)
        self.assertNotIn("refused", out)
        self.assertNotIn("refused", self.prt("queue", f"{REPO}#2"), "a hooks/ path holds nothing once judged")
        self.assertNotIn("refused", self.prt("queue", f"{REPO}#1"), "test_07's card was there when it was judged")
        self.assertIn("unresolved thread", self.prt("queue", f"{REPO}#6"))
        self.assertNotIn("Pencil", self.prt("queue", f"{REPO}#6"), "pencils never hold a PR")
        for n in (6, 10, 5, 3, 13):
            self.prt("queue", f"{REPO}#{n}", "--merge", code=1)
        # The user's yes waives the judgment and the holds, never an unfinished PR.
        for n in (3, 5, 6, 12):
            self.prt("queue", f"{REPO}#{n}", "--merge", "--said-yes", code=1)
        self.assertEqual(self.writes()[before:], [])
        bot = json.dumps([{"event": "labeled", "label": {"name": "merge"}, "actor": {"login": "agent[bot]", "type": "Bot"}}])
        for n in (9, 10, 13):
            (self.T / "stub" / f"events-{n}.json").write_text(bot)
        self.prt("queue", f"{REPO}#9", "--merge")
        self.prt("queue", f"https://github.com/{REPO}/pull/10", "--merge", "--said-yes")
        self.prt("queue", f"https://github.com/{REPO}/pull/13", "--merge", "--said-yes")
        # The merge label, as the agent App: no comment, and no AGENT_BOT_OFF, so
        # the labeled event names the agent and touch-count never counts it the user's.
        self.assertEqual(self.writes()[before:], [f"api -X POST repos/{REPO}/issues/{n}/labels -f labels[]=merge --silent"
                                                  for n in (9, 10, 13)])
        self.assertEqual((self.T / "stub" / "write-env").read_text().splitlines()[-3:], ["", "", ""],
                         "the queue's label goes as the agent App, never AGENT_BOT_OFF=1")
        # The shim fell back to the human: the label's event names a User, so it comes off and nothing is queued.
        user = json.dumps([{"event": "labeled", "label": {"name": "merge"}, "actor": {"login": "o", "type": "User"}}])
        (self.T / "stub" / "events-9.json").write_text(user)
        before = len(self.writes())
        self.prt("queue", f"{REPO}#9", "--merge", code=1)
        self.assertEqual(self.writes()[before:], [f"api -X POST repos/{REPO}/issues/9/labels -f labels[]=merge --silent",
                                                  f"api -X DELETE repos/{REPO}/issues/9/labels/merge --silent"])
        (self.T / "stub" / "events-9.json").unlink()

    def test_08a_the_merge_label_is_a_yes_only_from_the_owner(self):
        """#17 is held by its judgment: its merge label is a yes only if the owner put it on."""
        self.judge(17, "hold", "drifted: a worker may now push to main")
        before = len(self.writes())
        events = self.T / "stub" / "events-17.json"
        for actor, ok in (({"login": "agent", "type": "Bot"}, False), ({"login": "me", "type": "User"}, False),
                          ({"login": "o", "type": "User"}, True)):
            events.write_text(json.dumps([{"event": "labeled", "label": {"name": "merge"}, "actor": actor}]))
            out = self.prt("queue", f"{REPO}#17")
            self.assertEqual("refused" not in out, ok, (actor, out))
            if not ok:
                self.assertIn("Drifted: a worker may now push to main", out)
                self.assertIn(f"merge label put on by {actor['login']}, not the owner", out)
        # the last labeled event is the one that counts
        events.write_text(json.dumps([
            {"event": "labeled", "label": {"name": "merge"}, "actor": {"login": "o", "type": "User"}},
            {"event": "unlabeled", "label": {"name": "merge"}, "actor": {"login": "o", "type": "User"}},
            {"event": "labeled", "label": {"name": "merge"}, "actor": {"login": "agent", "type": "Bot"}}]))
        self.assertIn("not the owner", self.prt("queue", f"{REPO}#17"))
        events.unlink()
        self.assertEqual(self.writes()[before:], [])

    @unittest.skipIf(os.environ.get("PRT_TEST_SPAWN"), "the agent App is stubbed in this process only")
    def test_08d_a_label_prt_queued_merges_no_other_change(self):
        """The merge label `prt queue` puts on is for the change it checked: once the PR's own patch is another one,
        unjudged, the PR is judged and the label comes off. A base merged in, whoever merged it, and a label anyone
        else put on, change nothing; a patch nobody could read leaves the label and says so."""
        W, stub, env, log = self.queue_repo("w", 41)
        pr, patch, labelled = stub.pr, stub.patch, stub.labelled
        moved, queued = "e" * 40, f"{41:040d}"

        def step(*args):
            log.unlink(missing_ok=True)
            f = self.plan(W, *args, env=env)[41]
            if f["sid"]:
                self.prt("release", W, f["sid"], env=env)
            return f["next"], bool(log.exists() and "DELETE repos/o/w/issues/41/labels/merge" in log.read_text())

        def why():
            return self.plan(W, "--dry-run", env=env)[41]["why"]
        on = "merge label on: the queue has it"
        pr(labels=())
        self.judged(41, repo="o/w", env=env)
        labelled(900)
        self.prt("queue", W, "--merge", env=env)
        pr()
        self.assertEqual((step(), why()), (("wait", False), on))
        # the base merged in moves the lines the same patch sits on
        pr(head=moved)
        patch(queued, "new", line=1)
        patch(moved, "new", line=40)
        self.assertEqual((step(), why()), (("wait", False), on))
        # a push, or a conflict resolved another way, whoever made the commit: the patch is another one
        patch(moved, "resolved")
        f = self.plan(W, "--dry-run", env=env)[41]
        self.assertEqual((f["next"], bool(f["judge"])), ("wait", True))
        log.unlink(missing_ok=True)
        why()
        self.assertFalse(log.exists(), "a dry run wrote")
        self.assertEqual(step(), ("wait", True))
        # checks still running: it is off before they turn green
        pr(head=moved, ci="PENDING")
        self.assertEqual(step(), ("wait", True))
        # the scheduled run takes it off too
        pr(head=moved)
        log.unlink(missing_ok=True)
        self.assertIn("taken off", self.prt("requests", W, env=env))
        self.assertIn("labels/merge", log.read_text())
        # a read that failed says nothing of the change: the label stays, and the run says so
        patch(moved, None)
        self.assertEqual(step(), ("wait", False))
        self.assertIn("unread", why())
        log.unlink(missing_ok=True)
        self.assertIn("unread", self.prt("requests", W, env=env, code=1))
        self.assertFalse(log.exists())
        patch(moved, "resolved")
        # a fixer's push would be one more change: the label is off before the fixer goes out, or none goes
        pr(mergeable="CONFLICTING")
        self.assertEqual(step(), ("fix", True))
        out = self.plan(W, env={**env, "STUB_AGENT_FAIL": "HTTP 403"})[41]
        self.assertEqual((out["next"], out["sid"]), ("wait", None))
        # put on by the owner, or by a driver with the same App: their standing choice, whatever was pushed
        pr(head=moved)
        for who in (("o", "User"), ("agent[bot]", "Bot")):
            labelled(901, *who)
            self.assertEqual((step(), why()), (("wait", False), on), who)
        # and queueing a PR that has the driver's label leaves it the driver's
        pr()
        items = Path(env["WORK_ITEM_DIR"])
        before = [p.read_text() for p in items.glob("*.md")]
        self.prt("queue", W, "--merge", env=env)
        self.assertEqual([p.read_text() for p in items.glob("*.md")], before)
        # judged free to merge, the new change keeps prt's label
        labelled(900)
        pr(head=moved)
        self.prt("verdict", W, moved, "clear", "--answers-for", "bin/x", "--by", "agent-j", env=env)
        self.assertEqual(step(), ("wait", False))

    @unittest.skipIf(os.environ.get("PRT_TEST_SPAWN"), "the agent App is stubbed in this process only")
    def test_08e_the_user_s_yes_lasts_as_long_as_the_change_it_was_given_for(self):
        """A yes passed with --said-yes is not asked for again after a flaky check, a nit or a base merged in; a
        changed change is judged again."""
        W, stub, env, log = self.queue_repo("y", 42)
        moved, queued, hold = "e" * 40, f"{42:040d}", "Serious: a force-push to main now only asks"
        stub.pr(labels=())
        self.judged(42, repo="o/y", env=env, hold=hold)
        self.assertEqual(self.plan(W, "--dry-run", env=env)[42]["next"], "you")
        stub.labelled(900)
        self.prt("queue", W, "--merge", "--said-yes", env=env)

        def step(off=False, **kw):
            stub.pr(**kw)
            f = self.plan(W, *([] if off else ["--dry-run"]), env=env)[42]
            if f["sid"]:
                self.prt("release", W, f["sid"], env=env)
            return f["next"]
        # a check flakes, then a nit comes: the label is off while a fixer is out, the yes is not
        for work in ({"ci": "FAILURE"}, {"threads": ((BOT, "🤖 [nit] a comma"),)}):
            self.assertEqual(step(off=True, **work), "fix", work)
            self.assertIn("DELETE repos/o/y/issues/42/labels/merge", log.read_text())
            self.assertEqual(step(labels=()), "merge", work)
            self.assertNotIn("refused", self.prt("queue", W, env=env))
        # the base merged in, the same patch: still the change the user said yes to
        stub.patch(queued, "new")
        stub.patch(moved, "new", line=9)
        self.assertEqual(step(labels=(), head=moved), "merge")
        # in a repo whose merges wait for the user too: their yes is what it waits for
        shut = self.config("shut.json", dict(CONFIG, unattended_merge=dict(CONFIG["unattended_merge"], repos={"y": {"enabled": False}})))
        self.assertEqual(self.plan(W, "--dry-run", env={**env, **shut})[42]["next"], "merge")
        # nobody could read whether it is: not queued, and not asked again
        stub.patch(moved, None)
        self.assertEqual(step(labels=(), head=moved), "wait")
        self.assertIn("unread", self.prt("queue", W, env=env))
        # and the scheduled run says a PR with a yes is waiting on that read, label or none
        self.assertIn("o/y#42: the user's yes waits", self.prt("requests", W, env=env, code=1))
        stub.patch(moved, "more")  # a change the yes never saw: read, so nothing to report
        self.assertNotIn("the user's yes waits", self.prt("requests", W, env=env))
        # a person takes the label off after the yes: it ends there. prt's own removal, or one before the yes, ends nothing
        stub.patch(moved, "new", line=9)
        for at, login, kind, then in (("2999-01-01T00:00:00Z", "agent[bot]", "Bot", "merge"),
                                      ("2020-01-01T00:00:00Z", "o", "User", "merge"),
                                      ("2999-01-01T00:00:00Z", "o", "User", "wait")):
            stub.unlabelled(at, login, kind)
            self.assertEqual(step(labels=(), head=moved), then, (at, login))
        self.prt("queue", W, "--merge", env=env, code=1)
        stub.labelled(900)
        # the same lines moved into another block: another change
        stub.patch(moved, "new", line=9, under="def y")
        self.assertEqual(step(labels=(), head=moved), "wait")
        # another patch: the yes never saw it
        stub.patch(moved, "more")
        stub.pr(labels=(), head=moved)
        f = self.plan(W, "--dry-run", env=env)[42]
        self.assertEqual((f["next"], bool(f["judge"])), ("wait", True))
        self.prt("queue", W, "--merge", env=env, code=1)

    def test_08f_a_patch_is_its_lines_and_the_blocks_they_sit_in(self):
        mod = load_prt()

        def own(patch):
            files = [{"filename": "bin/x", "status": "modified", "sha": "s", "patch": patch}]
            with mock.patch.object(mod, "rest", lambda path: {"files": files}):
                return mod.own_patch("o/r", "main", "a" * 40)
        one = own("@@ -1,2 +1,2 @@ def a\n x\n-old\n+new")
        self.assertEqual(one, own("@@ -41,2 +50,2 @@ def a\n y\n-old\n+new"), "only the line numbers moved")
        self.assertNotEqual(one, own("@@ -1,2 +1,2 @@ def b\n x\n-old\n+new"))
        self.assertNotEqual(one, own("@@ -1,2 +1,2 @@\n x\n-old\n+new"))
        for sep in ("\r", "\x0c", "\u2028"):
            self.assertNotEqual(one, own(f"@@ -1,2 +1,2 @@ def a\n x\n-old\n+new{sep}more"), ascii(sep))
        # lines merged in between two changes of one block split its hunk: the same change
        self.assertEqual(own("@@ -1,3 +1,3 @@ def a\n-p\n+q\n x\n-old\n+new"),
                         own("@@ -1,1 +1,1 @@ def a\n-p\n+q\n@@ -20,1 +20,1 @@ def a\n-old\n+new"))

    def test_08b_queue_names_what_pr_blockers_finds(self):
        stub = self.T / "stub" / "commits-pr-9.json"
        stub.write_text(json.dumps({"data": {"repository": {"pullRequest": {"commits": {"nodes": [{"commit": {
            "oid": "d" * 40, "author": {"name": "x", "user": {"login": "coderabbitai[bot]"}},
            "signature": None}}]}}}}}))
        try:
            out = self.prt("queue", f"{REPO}#9")
            self.assertIn("unsigned commit ddddddd by coderabbitai[bot]", out)
            self.assertIn("state.py branch_brief", out)
            p = self.plan(f"{REPO}#9", "--dry-run")
            self.assertEqual((p[9]["next"], p[9]["why"]), ("fix", "re-sign commits"))
        finally:
            stub.unlink()
        self.assertNotIn("unsigned", self.prt("queue", f"{REPO}#9"))

    def test_08c_queue_refuses_when_pr_blockers_cannot_read_the_pr(self):
        stub = self.T / "stub" / "commits-pr-9.json"
        stub.write_text("not json")  # pr-blockers dies on it; that must not read as "no blockers"
        try:
            self.assertIn("pr-blockers could not read the PR", self.prt("queue", f"{REPO}#9"))
            self.prt("queue", f"{REPO}#9", "--merge", code=1)
            self.assertEqual(self.plan(f"{REPO}#9", "--dry-run")[9]["next"], "wait")
        finally:
            stub.unlink()

    def test_09_spent_logs_the_transcript_price(self):
        d = self.T / "home" / ".claude" / "projects" / "p" / SID / "subagents"
        d.mkdir(parents=True)
        usage = {"input_tokens": 1000000, "output_tokens": 0, "cache_read_input_tokens": 0,
                 "cache_creation_input_tokens": 0}
        (d / "agent-a1.jsonl").write_text(json.dumps({"type": "assistant", "effort": "high", "message": {
            "id": "m1", "model": "claude-sonnet", "usage": usage, "content": [
                {"type": "text", "text": "**Fixed**\n- one `abc`\n\n**Look at**\n- None.\n\n"
                                         "**Pencil**\n- **risk** · a\n- **direction** · b\n\n**Decide**\n"}]}})
            + "\n")
        self.assertEqual(self.prt("cost", "a1").split()[0], "$2.0000")
        self.prt("spent", f"{REPO}#11", "a1", "--run", "prt-x")
        self.prt("spent", f"{REPO}#11", "a1", "--run", "prt-x")
        text = "".join(f.read_text() for f in (self.T / "items").glob("*.md"))
        self.assertIn("cost tokens=1000000 usd=2.0 by=prt run=prt-x model=claude-sonnet effort=high", text)
        rows = (self.T / "home" / ".claude" / "state" / "global" / "metrics" / "critical-review"
                / SID[:2] / f"{SID}.jsonl").read_text().splitlines()
        self.assertEqual(len(rows), 1, "a second spent for one agent replaces its row")
        row = json.loads(rows[0])
        self.assertEqual({k: row[k] for k in ("session_id", "review_id", "pr", "pr_guessed", "by", "run",
                                               "model", "effort", "input_tokens", "usd", "turns")},
                         {"session_id": SID, "review_id": "agent-a1", "pr": f"{REPO}#11", "pr_guessed": False,
                          "by": "prt", "run": "prt-x", "model": "claude-sonnet", "effort": "high",
                          "input_tokens": 1000000, "usd": 2.0, "turns": 1})
        self.assertEqual([row[k] for k in ("fixed", "look_at", "pencil", "decide")], [1, 0, 2, 0])
        # A digest's PR has no item yet: spent makes one, so the run's ledger counts it.
        self.prt("spent", f"{REPO}#4", "a1", "--run", "prt-y")
        made = next(f.read_text() for f in (self.T / "items").glob("*.md") if "run=prt-y" in f.read_text())
        self.assertIn("pr 4", made, "the card it makes is titled by the PR's title")
        self.assertIn("cost tokens=1000000 usd=2.0 by=prt run=prt-y",
                      "".join(f.read_text() for f in (self.T / "items").glob("*.md")))
        # The estimate still reads the cost line with model= and effort= on it.
        spec = importlib.util.spec_from_loader("prt", importlib.machinery.SourceFileLoader("prt", str(PRT)))
        prt = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(prt)
        old = os.environ.get("WORK_ITEM_DIR")
        os.environ["WORK_ITEM_DIR"] = self.env["WORK_ITEM_DIR"]
        try:
            self.assertEqual(prt.measured_means(), {"opus": (0.0, 0), "sonnet": (2.0, 3)})
            f = {"model": "opus", "conflicting": False, "ci": "green", "bot_threads": 0}
            means = {"opus": (10.0, 3), "sonnet": (2.0, 5)}
            self.assertEqual(prt.estimate(f, means, 5.0), 10.0, "an opus mean takes no price factor")
            self.assertEqual(prt.estimate(dict(f, model="sonnet"), means, 5.0), 2.0)
            self.assertEqual(prt.estimate(f, {"opus": (10.0, 2), "sonnet": (2.0, 5)}, 5.0), 3.75)
        finally:
            if old is None:
                os.environ.pop("WORK_ITEM_DIR")
            else:
                os.environ["WORK_ITEM_DIR"] = old

    def test_09b_spent_counts_the_agents_an_agent_started(self):
        """Found by parentAgentId at any depth, each once; what cannot be read is said."""
        d = self.T / "home" / ".claude" / "projects" / "q" / SID / "subagents"
        d.mkdir(parents=True)
        usage = {"input_tokens": 1000000, "output_tokens": 0, "cache_read_input_tokens": 0,
                 "cache_creation_input_tokens": 0}

        def agent(name, meta):
            (d / f"agent-{name}.jsonl").write_text(json.dumps({"type": "assistant", "message": {
                "id": f"msg-{name}", "model": "claude-sonnet", "usage": usage, "content": []}}) + "\n")
            if meta is not None:
                (d / f"agent-{name}.meta.json").write_text(meta)
        parent = lambda p: json.dumps({"parentAgentId": p})
        agent("top", parent("grandchild"))  # a cycle back to the named agent
        agent("child", parent("top"))
        agent("grandchild", parent("child"))
        agent("other", parent("someone-else"))
        agent("garbled", "{not json")
        agent("bare", None)
        (d / "agent-lost.meta.json").write_text(parent("top"))  # its transcript is gone
        rc, out, err = run_prt(["cost", "top"], self.env)
        self.assertEqual((rc, out.split()[0]), (0, "$6.0000"), err)
        for name in ("agent-garbled.meta.json", "agent-bare.jsonl", "agent-lost.jsonl"):
            self.assertIn(name, err)
        self.prt("spent", f"{REPO}#11", "top", "--run", "prt-nest")
        self.assertIn("cost tokens=3000000 usd=6.0 by=prt run=prt-nest",
                      "".join(f.read_text() for f in (self.T / "items").glob("*.md")))
        rows = [json.loads(x) for x in (self.T / "home" / ".claude" / "state" / "global" / "metrics"
                / "critical-review" / SID[:2] / f"{SID}.jsonl").read_text().splitlines()]
        row = next(r for r in rows if r["review_id"] == "agent-top")
        self.assertEqual((row["usd"], row["input_tokens"], row["subagents"]), (6.0, 3000000, 2))
        # A bare path outside any session's subagents is priced alone, as before.
        alone = self.T / "alone.jsonl"
        alone.write_text((d / "agent-top.jsonl").read_text())
        self.assertEqual(self.prt("cost", str(alone)).split()[0], "$2.0000")

    def test_10_clean_removes_only_unclaimed_prt_worktrees(self):
        clone, wt = self.T / "home" / "c", self.T / "wt"

        def git(*a):
            return subprocess.run(["git", "-C", str(clone), "-c", "user.name=t",
                                   "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *a],
                                  env=self.env, check=True, capture_output=True, text=True).stdout
        clone.mkdir()
        git("init", "-q", "-b", "main")
        git("remote", "add", "origin", "git@github.com:o/c.git")
        git("commit", "-q", "--allow-empty", "-m", "x")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        for name in ("prt-c-1", "prt-c-5", "prt-c-7", "prt-c-8", "other-1"):
            git("worktree", "add", "-q", "--detach", str(wt / name))
        git("-C", str(wt / "prt-c-7"), "commit", "-q", "--allow-empty", "-m", "unpushed")
        (wt / "prt-c-8" / "untracked").write_text("x")
        names = lambda: sorted(Path(l[9:]).name for l in git("worktree", "list", "--porcelain").splitlines()
                               if l.startswith("worktree ") and Path(l[9:]) != clone)
        self.assertIn(f"would remove {wt / 'prt-c-1'}", self.prt("clean", "--repo", "o/c", "--dry-run"))
        self.assertEqual(names(), ["other-1", "prt-c-1", "prt-c-5", "prt-c-7", "prt-c-8"])
        out = self.prt("clean", "--repo", "o/c")
        self.assertIn(f"kept {wt / 'prt-c-7'}: commits no remote branch has", out)
        self.assertIn(f"kept {wt / 'prt-c-8'}: uncommitted files", out)
        self.assertEqual(names(), ["other-1", "prt-c-5", "prt-c-7", "prt-c-8"])

    def test_11_score_bands(self):
        """Conflict and red CI make a PR fix-first, not higher scored; paths weigh by kind."""
        mod = load_prt()

        def of(repo, **kw):
            return mod.facts(repo, node(1, repo=repo, **kw))

        plain = of("o/r")
        self.assertEqual((plain["score"], plain["fix_first"]), (0, False))
        red = of("o/r", ci="FAILURE", mergeable="CONFLICTING")
        self.assertEqual((red["score"], red["fix_first"]), (0, True))
        hard = of("o/r", hard=True)
        self.assertEqual((hard["score"], hard["model"]), (0, "opus"))
        guards = ("languette/guards/x.py",)
        self.assertEqual(of("o/languette", paths=guards)["score"], 2)
        self.assertEqual(of("o/r", paths=guards)["score"], 0)
        self.assertEqual(of("o/languette", paths=("languette/scan.py",))["score"], 2)
        self.assertEqual(of("o/languette", paths=("languette/rules/ask_first.py",))["score"], 2)
        self.assertEqual(of("o/languette", paths=("tools/scan.py", "run.py"))["score"], 0)
        self.assertEqual(of("o/r", paths=("hooks/a.sh",))["score"], 2)
        self.assertEqual(of("o/r", paths=("docs/adr.md",))["score"], 3)
        self.assertEqual(of("o/r", paths=("docs/agent_decisions.md",))["score"], 0)

    def test_11_fixer_model_by_kind_of_fix(self):
        """Sonnet for a mechanical fix, whatever the PR's size; Opus for threads on governing
        text and for a [blocker] or [should] on a high-rated PR."""
        mod = load_prt()

        def model(**kw):
            return mod.facts("o/r", node(1, **kw))["model"]

        nit, should = (CLAUDE, "🤖 [nit] a word"), (CLAUDE, "🤖 [should] tighten y")
        big = dict(lines=1000, paths=("hooks/a.sh",))  # rated high
        self.assertEqual(model(**big, threads=(nit,), ci="FAILURE", mergeable="CONFLICTING"), "sonnet")
        self.assertEqual(model(**big, threads=(should,)), "opus")
        self.assertEqual(model(threads=(should,)), "sonnet", "a small code PR's should is the round-3 escalation's")
        self.assertEqual(model(paths=("docs/adr.md",), threads=(nit,)), "opus")
        self.assertEqual(model(paths=("docs/adr.md",), mergeable="CONFLICTING"), "sonnet")

    def test_11_agent_app_pr_is_worked_not_skipped(self):
        """A PR the agent App opened is an agent's, not a regenerating bot's."""
        mod = load_prt()
        um = CONFIG["unattended_merge"]

        def step(login):
            f = mod.facts("o/r", node(1, author={"login": login, "__typename": "Bot"}))
            f["marks"] = {"judged": "clear"}
            return mod.next_step(f, um)

        self.assertEqual(step("agent"), CLEAR)
        self.assertEqual(step("agent[bot]")[0], "merge")
        self.assertEqual(step("app/agent")[0], "merge")
        # a bot's own branch merges once finished, and no fixer pushes to it: the bot would undo that
        for other in ("coderabbitai", "agent-x[bot]", "xagent[bot]", "agent[bot]x", "Agent[bot]", "agent [bot]"):
            self.assertEqual(step(other), CLEAR, other)
            f = mod.facts("o/r", node(1, author={"login": other, "__typename": "Bot"}, ci="FAILURE"))
            self.assertEqual(mod.next_step(f, um)[0], "wait", other)
        for dep in ("dependabot[bot]", "app/dependabot", "renovate"):
            self.assertEqual(step(dep)[0], "merge", dep)

    def test_11_fixer_prompt_turns_a_bot_finding_on_a_governing_doc_into_a_decide(self):
        root = Path(__file__).resolve().parent.parent / "skills"
        for name in ("prt", "critical-review"):
            text = " ".join((root / name / "SKILL.md").read_text().split())
            self.assertIn("governing document", text, name)
            self.assertIn("never an edit", text, name)
            self.assertIn("Decide line", text, name)


if __name__ == "__main__":
    unittest.main(verbosity=1)
