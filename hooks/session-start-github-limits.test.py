#!/usr/bin/env python3
"""Tests for session-start-github-limits.py. Run: python3 hooks/session-start-github-limits.test.py

Silent below warn and when no snapshot exists; one line for the worst
WARN/FAIL row of the latest snapshot; API quota rows speak like any other; garbage
never crashes. A scratch HOME, no network.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "session-start-github-limits.py"


def row(metric, value, limit, status, unit=""):
    return {"metric": metric, "value": value, "limit": limit, "unit": unit,
            "used": value / limit, "status": status, "note": ""}


def stamp(ago=timedelta(hours=1)):
    return (datetime.now(timezone.utc) - ago).strftime("%Y-%m-%dT%H:%M:%SZ")


class Line(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.snaps = self.home / ".local/state/github-limits/snapshots.jsonl"
        self.snaps.parent.mkdir(parents=True)
        self.at = stamp()
        self.repo = self.home / "state-repo"
        (self.repo / ".git").mkdir(parents=True)

    def snap(self, *rows, at=None):
        with self.snaps.open("a") as f:
            f.write(json.dumps({"at": at or self.at, "rows": list(rows)}) + "\n")

    def run_hook(self):
        p = subprocess.run([sys.executable, str(HOOK)], input="{}", capture_output=True, text=True,
                           env={**os.environ, "HOME": str(self.home), "CLAUDE_STATE_REPO": str(self.repo)}, timeout=10)
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        return json.loads(p.stdout)["systemMessage"] if p.stdout.strip() else None

    def test_no_snapshot_is_silent(self):
        self.assertIsNone(self.run_hook())

    def test_a_budget_burning_out_speaks_first(self):
        reset = int((datetime.now(timezone.utc) + timedelta(minutes=50)).timestamp())
        d = self.snaps.parent / "meter"
        d.mkdir()
        rows = [{"at": stamp(timedelta(minutes=m)), "who": "app", "resource": "graphql", "used": u, "limit": 6550, "reset": reset}
                for m, u in ((11, 0), (6, 900), (1, 1800))]
        for r in rows:
            with (d / (r["at"][:10] + ".jsonl")).open("a") as f:
                f.write(json.dumps(r) + "\n")
        self.snap(row("API core used this window", 4500, 5000, "WARN"))
        said = self.run_hook().split("\n")
        self.assertTrue(said[0].startswith("GitHub API: app graphql 1,800 of 6,550 (27%), WARN; at this rate empty by "), said)
        self.assertTrue(said[1].startswith("github-limits: "), said)

    def calls(self, *rows):
        d = self.snaps.parent / "calls"
        d.mkdir(exist_ok=True)
        for who, caller, call, ago in rows:
            at = stamp(ago)
            with (d / (at[:10] + ".jsonl")).open("a") as f:
                f.write(json.dumps({"at": at, "who": who, "caller": caller, "call": call}) + "\n")

    def test_agents_calls_that_ran_as_the_user_speak_first(self):
        hour = timedelta(hours=1)
        self.calls(("user", "session", "pr create", 3 * hour), ("user", "session", "pr edit", 2 * hour),
                   ("user", "session", "pr edit", hour))
        self.snap(row("deepest path", 30, 50, "WARN"))
        said = self.run_hook().split("\n")
        self.assertIn("3 times in the last 24 h (pr edit 2, pr create 1), last at ", said[0])
        self.assertTrue(said[1].startswith("github-limits: "), said)

    def test_a_write_that_skips_the_wrapper_is_counted(self):
        """The real write log: log-gh-writes.py sees a bare gh, and the next session start says so."""
        sysbin = self.home / "sys"
        sysbin.mkdir()
        (sysbin / "gh").write_text("#!/bin/sh\n")
        (sysbin / "gh").chmod(0o755)
        env = {**os.environ, "HOME": str(self.home), "CLAUDE_STATE_REPO": str(self.repo),
               "PATH": f"{sysbin}:/usr/bin:/bin", "CLAUDECODE": "1"}
        for cmd in ("gh pr comment 7 -R o/r -b x", "gh api -X POST repos/o/r/issues",
                    "gh pr merge 7 -R o/r", "git push origin b", "AGENT_BOT_OFF=$$ gh pr close 7 -R o/r"):
            ev = {"tool_name": "Bash", "session_id": "abc123", "cwd": str(self.home), "tool_input": {"command": cmd}}
            subprocess.run([sys.executable, str(HOOK.with_name("log-gh-writes.py"))], input=json.dumps(ev),
                           text=True, env=env, check=True, timeout=10)
        # equal counts are listed in the order they ran, or by name within one second
        self.assertRegex(self.run_hook(), "agents ran gh as the user, not the agent App, 2 times in the last 24 h "
                         r"\((api POST 1, pr comment 1|pr comment 1, api POST 1)\), last at ")

    def test_cloud_writes_are_named_and_send_nobody_to_self_check(self):
        d = self.repo / "state/global/metrics/gh-writes/ab"
        d.mkdir(parents=True)
        row = {"ts": stamp(), "verb": "pr edit", "as": "user"}
        (d / "a.jsonl").write_text(json.dumps({**row, "cloud": True}) + "\n")
        said = self.run_hook()
        self.assertIn("1 times in the last 24 h (pr edit 1, 1 in cloud sessions", said)
        self.assertNotIn("self-check", said)
        (d / "b.jsonl").write_text(json.dumps(row) + "\n")
        said = self.run_hook()
        self.assertIn("2 times in the last 24 h (pr edit 2, 1 in cloud sessions", said)
        self.assertIn("run `self-check`", said)

    def test_a_call_the_user_was_asked_about_is_not_counted(self):
        d = self.snaps.parent / "calls"
        d.mkdir()
        (d / f"{stamp()[:10]}.jsonl").write_text(json.dumps(
            {"at": stamp(), "who": "user", "caller": "session", "call": "pr close", "asked": True}) + "\n")
        self.assertIsNone(self.run_hook())

    def test_an_old_write_or_the_apps_is_not(self):
        d = self.repo / "state/global/metrics/gh-writes/ab"
        d.mkdir(parents=True)
        (d / "abc.jsonl").write_text("".join(json.dumps({"ts": stamp(ago), "verb": "pr edit", "as": who}) + "\n" for who, ago in
                                             (("user", timedelta(hours=25)), ("app", timedelta(hours=1)))) + "garbage\n")
        self.assertIsNone(self.run_hook())

    def test_calls_that_are_the_users_or_the_apps_or_old_are_silent(self):
        hour = timedelta(hours=1)
        self.calls(("app", "session", "pr create", hour), ("user", "session", "pr merge", hour),
                   ("user", "session", "api rest", hour), ("user", "shell", "pr create", hour),
                   ("user", "prt", "pr view", hour), ("user", "session", "pr create", 25 * hour))
        self.assertIsNone(self.run_hook())

    def test_ok_rows_are_silent(self):
        self.snap(row("deepest path", 5, 50, "OK"))
        self.assertIsNone(self.run_hook())

    def test_api_quota_rows_speak_like_any_other(self):
        self.snap(row("API core used this window", 4500, 5000, "WARN"))
        self.assertEqual(self.run_hook(),
                         "github-limits: API core used this window 4,500 of 5,000 (90%), WARN; "
                         f"snapshot {self.at[:16]}Z; run `github-limits` for the table")

    def test_worst_row_with_count_of_the_rest(self):
        self.snap(row("remote branches", 3000, 5000, "WARN"),
                  row("widest directory", 3100, 3000, "FAIL", "entries"),
                  row("deepest path", 30, 50, "WARN", "levels"))
        self.assertEqual(self.run_hook(),
                         "github-limits: widest directory 3,100 entries of 3,000 (103%), FAIL; +2 more; "
                         f"snapshot {self.at[:16]}Z; run `github-limits` for the table")

    def test_stale_snapshot_is_silent(self):
        self.snap(row("deepest path", 30, 50, "WARN"), at=stamp(timedelta(days=3)))
        self.assertIsNone(self.run_hook())

    def test_only_the_latest_snapshot_counts(self):
        self.snap(row("deepest path", 30, 50, "WARN"))
        self.snap(row("deepest path", 5, 50, "OK"))
        self.assertIsNone(self.run_hook())

    def test_garbage_is_survived(self):
        self.snaps.write_text("not json\n[1]\n{\"rows\": 3}\n")
        self.assertIsNone(self.run_hook())


if __name__ == "__main__":
    unittest.main()
