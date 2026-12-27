#!/usr/bin/env python3
# Tests for prt-sweep. Run: python3 bin/prt-sweep.test.py
# Offline: prt, claude and the memory reading are injected.
import importlib.machinery
import importlib.util
import io
import json
import sys
import time
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.dont_write_bytecode = True
TOOL = Path(__file__).resolve().parent / "prt-sweep"
spec = importlib.util.spec_from_loader("prt_sweep", importlib.machinery.SourceFileLoader("prt_sweep", str(TOOL)))
ps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ps)

NOW = lambda: time.strptime("2026-12-21T21:10", "%Y-%m-%dT%H:%M")


def plan(**nexts):
    """A prt plan with one PR per next step named, n of each."""
    prs = [{"ref": f"o/r#{k}{i}", "next": n} for k, (n, c) in enumerate(nexts.items(), 1) for i in range(c)]
    return json.dumps({"repos": [{"repo": "o/r", "prs": prs}],
                       "next": {n: nexts.get(n, 0) for n in ("merge", "fix", "wait", "you", "park")}})


def reply(out="", code=0, err=""):
    return SimpleNamespace(stdout=out, stderr=err, returncode=code)


def not_read():
    raise AssertionError("the first turn is read only when the login is unknown")


class Sweep(unittest.TestCase):
    def go(self, argv, prt, claude=reply("backgrounded · 1a2b3c4d"), room=None, login=lambda: None,
           turn=lambda *a, **k: not_read()):
        self.calls = []

        def run(cmd):
            self.calls.append(cmd)
            return prt if cmd[0].endswith("/prt") else claude
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ps.main(argv, run=run, no_room=lambda: room, require_login=login, now=NOW, first_turn=turn)
        return code, out.getvalue(), err.getvalue()

    def started(self):
        return [c for c in self.calls if c[0] == "claude"]

    def test_fixable_work_starts_one_session_on_those_pull_requests(self):
        code, out, _ = self.go([], reply(plan(fix=2, park=1)))
        self.assertEqual(code, 0)
        self.assertEqual(self.calls[0][1:], ["--left", "--dry-run", "--json"])
        (cmd,) = self.started()
        self.assertEqual(cmd[-1], "/prt o/r#10 o/r#11")
        self.assertEqual(cmd[1:4], ["--bg", "--model", "opus"])
        self.assertIn("prt sweep 2026-12-21T2110Z", cmd)
        self.assertIn("o/r#10, o/r#11", out)
        self.assertIn("fix 2, park 1", out)

    def test_claude_starts_without_crons_github_token_and_prt_keeps_it(self):
        with mock.patch.dict("os.environ", {"GH_TOKEN": "t", "KEPT": "1"}), mock.patch.object(ps.subprocess, "run") as ran:
            ps.run(["claude", "--bg"])
            env = ran.call_args.kwargs["env"]
            self.assertEqual((env.get("GH_TOKEN"), env["KEPT"]), (None, "1"))
            ps.run(["/x/prt", "--left"])
            self.assertIsNone(ran.call_args.kwargs["env"], "prt inherits everything")

    def test_nothing_fixable_starts_nothing_and_is_no_failure(self):
        for nexts in ({}, {"park": 3}, {"wait": 1, "you": 2}):
            code, out, _ = self.go([], reply(plan(**nexts)))
            self.assertEqual((code, self.started()), (0, []), nexts)
            self.assertIn("nothing to start", out)

    def test_the_scope_and_model_are_passed_on(self):
        code, _, _ = self.go(["--model", "fable", "--repo", "o/r"], reply(plan(fix=1)))
        self.assertEqual(code, 0)
        self.assertEqual(self.calls[0][1:], ["--left", "--dry-run", "--json", "--repo", "o/r"])
        (cmd,) = self.started()
        self.assertEqual((cmd[3], cmd[-1]), ("fable", "/prt o/r#10"))

    def test_dry_run_starts_nothing_and_shows_the_command(self):
        code, out, _ = self.go(["--dry-run"], reply(plan(fix=1)))
        self.assertEqual((code, self.started()), (0, []))
        self.assertIn("would start on o/r#10", out)
        self.assertIn("'/prt o/r#10'", out)

    def test_no_room_on_the_machine_refuses_the_start(self):
        code, _, err = self.go([], reply(plan(fix=1)), room="1.2 GB free of a 4 GB floor")
        self.assertEqual((code, self.started()), (1, []))
        self.assertIn("1.2 GB free", err)

    def test_a_logged_out_claude_refuses_the_start(self):
        def logged_out():
            sys.exit(1)
        with self.assertRaises(SystemExit) as e:
            self.go([], reply(plan(fix=1)), login=logged_out)
        self.assertEqual((e.exception.code, self.started()), (1, []))

    def test_an_unknown_login_is_read_from_the_first_turn(self):
        with mock.patch.object(ps.ds, "stop_session", return_value="so it is stopped") as stop, \
                mock.patch.object(ps.ds, "cure", return_value=""):
            for link, want in (("https://claude.ai/code/session_x", 0), ("", 0), (None, 1)):
                code, out, err = self.go([], reply(plan(fix=1)), login=lambda: False, turn=lambda *a, **k: link)
                self.assertEqual(code, want)
                self.assertEqual("started" in out, not want)
        stop.assert_called_once_with("1a2b3c4d")

    def test_an_unreadable_plan_fails_and_starts_nothing(self):
        for prt in (reply("not json"), reply("", 1, "gh: rate limited"), reply("[]")):
            code, _, err = self.go([], prt)
            self.assertEqual((code, self.started()), (1, []))
            self.assertIn("could not be read", err)

    def test_a_scope_prt_refuses_is_a_usage_error(self):
        code, _, err = self.go(["--bogus"], reply("", 2, "prt: unknown argument --bogus"))
        self.assertEqual((code, self.started()), (2, []))
        self.assertIn("unknown argument", err)

    def test_a_claude_that_refuses_fails_even_on_exit_zero(self):
        for claude in (reply("", 1, "no login"), reply("Workspace not trusted", 0), reply("", 0)):
            code, _, err = self.go([], reply(plan(fix=1)), claude)
            self.assertEqual(code, 1)
            self.assertIn("did not start", err)


if __name__ == "__main__":
    unittest.main()
