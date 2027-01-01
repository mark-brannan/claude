#!/usr/bin/env python3
# Tests for prose-drift. Run: python3 bin/prose-drift.test.py
# Offline: three throwaway repos under a temporary home, with dated commits.
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
TOOL = Path(__file__).resolve().parent / "prose-drift"
spec = importlib.util.spec_from_loader("prose_drift", importlib.machinery.SourceFileLoader("prose_drift", str(TOOL)))
pd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pd)

NOW = 1_800_000_000
DAY = 86400
LONG = "word " * 40


class ProseDriftTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for name in pd.REPOS:
            self.git(name, "init", "-q")
            self.git(name, "remote", "add", "origin", f"https://github.com/o/{name}.git")
            self.commit(name, 60, {"README.md": "one two three\n"})

    def git(self, name, *args, **env):
        root = self.home / name
        root.mkdir(exist_ok=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args], cwd=root,
                       check=True, capture_output=True, env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", **env})

    def commit(self, name, days_ago, files, title="change (#7)"):
        for path, text in files.items():
            p = self.home / name / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        self.git(name, "add", ".")
        when = f"@{NOW - int(days_ago * DAY)} +0000"
        self.git(name, "commit", "-q", "-m", title, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        self.git(name, "update-ref", "refs/remotes/origin/main", "HEAD")

    def measure(self, name="claude"):
        return pd.measure(str(self.home / name), NOW)

    def run_main(self, *args, **env):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.dict(os.environ, env):
            return pd.main(list(args), home=str(self.home), now=NOW), out.getvalue(), err.getvalue()

    def test_words_land_in_their_week_and_their_audience(self):
        self.commit("claude", 10, {"README.md": "one two three four five\n"})
        self.commit("claude", 2, {"README.md": "one\n", "lib/prompt.md": "a b c\n", "CLAUDE.md": "d e\n"})
        r = self.measure()
        self.assertEqual(r["nets"], {True: [0, 0, 2, -4], False: [0, 0, 0, 5]})
        self.assertEqual(r["words"], {True: 1, False: 5})
        self.assertEqual([net for net, _ in r["this_week"]], [-4])

    def test_the_first_line_answers_from_the_weeks_before(self):
        for weeks, want in (([100, 100, 100, 0], "No:"), ([100, 100, 100, -5], "No:"), ([100, 100, 100, 110], "Yes, about as fast"),
                            ([100, 100, 100, 200], "Yes, and faster"), ([100, 100, 100, 20], "Yes, but slower"),
                            ([None, None, None, 7], "+7 words this week, with nothing earlier")):
            with self.subTest(weeks):
                self.assertTrue(pd.verdict(weeks).startswith(want), pd.verdict(weeks))

    def test_records_code_and_generated_files_are_not_prose(self):
        text = "a b c\n"
        self.commit("claude", 2, {"CHANGELOG.md": text, "docs/decisions.md": text, "docs/agent_decisions.md": text, "a.py": text,
                                  "dist/x.md": text, "docs/x.md": "# a b\n\n```\na b\n```\n"})
        self.assertEqual(self.measure()["nets"][True], [0, 0, 0, 0])

    def test_a_week_before_the_first_commit_is_unknown_not_zero(self):
        self.git("new", "init", "-q")
        self.git("new", "remote", "add", "origin", "https://github.com/o/new.git")
        self.commit("new", 10, {"README.md": "a b\n"})
        r = self.measure("new")
        self.assertEqual(r["nets"][True], [None, None, None, 0])
        self.assertEqual(r["added"], [None, None, None, 0])

    def test_reads_origin_main_not_the_checkout(self):
        (self.home / "claude" / "README.md").write_text("much longer in the working tree only\n")
        self.assertEqual(self.measure()["words"][True], 3)

    def test_which_list_items_are_proposed(self):
        old = "- short\n- " + "older " * 30 + "\n"
        for name, path, text, want in (
                ("a long new item", "docs/a.md", old + f"- {LONG}\n", 1),
                ("longer than its neighbour, but one rendered line", "docs/a.md", old + "- a little longer\n", 0),
                ("an item only rewrapped", "docs/a.md", "- short\n- " + "older\n  " * 30 + "\n", 0),
                ("an item reworded to about the same length", "docs/a.md", "- short\n- " + "older " * 29 + "newer\n", 0),
                ("an item made much longer", "docs/a.md", "- short\n- " + "older " * 45 + "\n", 1),
                ("standing instructions", "CLAUDE.md", old + f"- {LONG}\n", 0)):
            with self.subTest(name):
                self.commit("claude", 20, {path: old, "n": name})
                self.commit("claude", 2, {path: text, "n": ""})
                self.assertEqual(len(self.measure()["cuts"]), want)
                self.git("claude", "reset", "-q", "--hard", "HEAD~2")

    def test_a_file_over_its_cap_heads_the_list(self):
        self.commit("dotfiles", 20, {"RUNBOOK.md": "a\n" * 12, "docs/budgets.json": json.dumps({"lines": {"RUNBOOK.md": 10, "README.md": 5}})})
        self.commit("claude", 20, {"README.md": "- a\n"})
        self.commit("claude", 2, {"README.md": f"- a\n- {LONG}\n"})
        r = self.measure("dotfiles")
        self.assertEqual((r["caps"], r["over"]), (2, {"RUNBOOK.md": (12, 10)}))
        listed, more = pd.proposals({n: self.measure(n) for n in pd.REPOS})
        self.assertEqual(more, 0)
        self.assertIn("RUNBOOK.md", listed[0])
        self.assertIn("README.md?plain=1#L2", listed[1])

    def test_a_paused_repo_is_counted_and_never_proposed(self):
        self.commit("languette", 20, {"README.md": "- a\n"})
        self.commit("languette", 2, {"README.md": f"- a\n- {LONG}\n"})
        r = self.measure("languette")
        self.assertEqual((r["added"][-1], len(r["cuts"])), (1, 1))
        self.assertEqual(pd.proposals({"languette": r}), ([], 0))

    def test_an_unread_repo_is_named_and_the_rest_still_reported(self):
        (self.home / "claude").rename(self.home / "moved")
        rc, out, err = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("claude", err)
        self.assertIn("claude, no clone here", out)
        self.assertIn("| dotfiles |", out)

    def test_write_saves_one_dated_file_and_changes_no_repo(self):
        state = self.home / "state"
        (state / ".git").mkdir(parents=True)
        rc, out, _ = self.run_main("--write", CLAUDE_STATE_REPO=str(state))
        self.assertEqual(rc, 0)
        self.assertEqual([str(p) for p in (state / "reports").iterdir()], [out.strip()])
        for name in pd.REPOS:
            self.assertEqual(subprocess.run(["git", "status", "--porcelain"], cwd=self.home / name, capture_output=True).stdout, b"")


if __name__ == "__main__":
    unittest.main()
