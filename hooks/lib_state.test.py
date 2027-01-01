#!/usr/bin/env python3
# Tests for hooks/lib_state.py, the shim over lib/state.py.
# Run: python3 hooks/lib_state.test.py
#
# What matters: the hooks' import still works and gets lib/state.py's
# functions, not a copy; and with lib/ missing (a seed whose INSTALL lacks
# it) the shim fails open -- a hook that imports it still exits 0.
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HOOKS = Path(__file__).resolve().parent
sys.path.insert(0, str(HOOKS))
import lib_state  # noqa: E402
import state  # noqa: E402  (on sys.path now, put there by the shim)


class ShimTest(unittest.TestCase):
    def test_reexports_lib_state_dir(self):
        self.assertIs(lib_state.state_dir, state.state_dir)
        self.assertIs(lib_state.state_repo, state.state_repo)
        self.assertEqual(Path(state.__file__).resolve(), HOOKS.parent / "lib" / "state.py")

    def test_missing_lib_fails_open(self):
        with tempfile.TemporaryDirectory() as t:
            hooks = Path(t) / "hooks"
            hooks.mkdir()
            for f in ("lib_state.py", "curia-roll.py", "curia_words.py"):
                shutil.copy(HOOKS / f, hooks / f)
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "HOME": t, "CLAUDE_STATE_REPO": ""}
            p = subprocess.run([sys.executable, "-c",
                                "import lib_state; print(lib_state.state_dir(), lib_state.state_repo())"],
                               cwd=hooks, env=env, capture_output=True, text=True)
            self.assertEqual((p.returncode, p.stdout.strip()), (0, "None None"))
            self.assertIn("lib/state.py not importable", p.stderr, "says why, on stderr")
            ev = json.dumps({"session_id": "s", "prompt": "/curia x"})
            p = subprocess.run([sys.executable, str(hooks / "curia-roll.py")], input=ev,
                               env=env, capture_output=True, text=True)
            self.assertEqual((p.returncode, p.stdout), (0, ""), "a hook on the shim still exits 0")


class GhTest(unittest.TestCase):
    """A hook's gh is the wrapper, though the app's PATH finds the user's gh first."""

    def ran(self, code, claudecode="1", wrapper=True):
        with tempfile.TemporaryDirectory() as t:
            dirs = {Path(t) / "sys": "user"} | ({Path(t) / ".claude" / "bin": "app"} if wrapper else {})
            for d, who in dirs.items():
                d.mkdir(parents=True)
                for n in ("gh", "gh-agent") if who == "app" else ("gh",):
                    (d / n).write_text(f"#!/bin/sh\necho {who} >> '{t}/ran'\n")
                    (d / n).chmod(0o755)
            env = {**os.environ, "HOME": t, "CLAUDE_STATE_REPO": "", "CLAUDECODE": claudecode, "CI": "",
                   "GITHUB_ACTIONS": "", "PATH": f"{t}/sys:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}
            subprocess.run([sys.executable, *code], cwd=HOOKS, env=env, capture_output=True, timeout=30)
            ran = Path(t) / "ran"
            return set(ran.read_text().split()) if ran.exists() else set()

    def test_a_hooks_gh_and_its_childs_run_the_wrapper(self):
        for call in ('subprocess.run(["gh"])', 'subprocess.run(["sh", "-c", "gh"])'):
            self.assertEqual(self.ran(["-c", f"import lib_state, subprocess; {call}"]), {"app"}, call)

    def test_claim_stamp_calls_the_wrapper(self):
        url = "https://github.com/o/r/pull/7"
        self.assertEqual(self.ran([str(HOOKS / "claim-stamp.py"), "read", url]), {"app"})

    def test_outside_a_session_or_with_no_wrapper_gh_is_paths(self):
        code = ["-c", 'import lib_state, subprocess; subprocess.run(["gh"])']
        self.assertEqual(self.ran(code, claudecode=""), {"user"})
        self.assertEqual(self.ran(code, wrapper=False), {"user"})

    def test_every_hook_that_can_reach_gh_is_routed(self):
        reach = re.compile(r"""\[["']gh["'],|^\s*(?:import|from) state\b""", re.M)
        found = [p for p in HOOKS.glob("*.py") if ".test." not in p.name and p.name != "lib_state.py"
                 and reach.search(p.read_text(encoding="utf-8"))]
        self.assertGreater(len(found), 10, "the pattern no longer finds them")
        for p in found:
            self.assertRegex(p.read_text(encoding="utf-8"), r"(?m)^\s*(?:import lib_state\b|ghwho\.route\(\))", p.name)


class LanguetteScanTest(unittest.TestCase):
    def scan(self, code, timeout=None):
        """languette_scan's answer from an install whose scanner is code; None: no install."""
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "languette").mkdir()
            (Path(t) / "languette/__main__.py").write_text(code or "")
            with mock.patch.object(lib_state, "languette_root", lambda: "" if code is None else t):
                return lib_state.languette_scan("git push", "git", timeout)

    def test_the_segments_come_back_as_the_scanner_printed_them(self):
        echo = "import json, sys\nprint(json.dumps({'segments': [sys.stdin.read(), *sys.argv[1:]]}))"
        self.assertEqual(self.scan(echo), ["git push", "scan", "--command", "git"])

    def test_no_usable_answer_is_none(self):
        for name, code in {"no install": None, "no output": "", "not JSON": "print('x')", "no segments": "print('{}')",
                           "a list": "print('[]')", "a failure": "print('{\"segments\": []}'); raise SystemExit(3)",
                           "a hang": "import time; time.sleep(60)"}.items():
            with self.subTest(name):
                self.assertIsNone(self.scan(code, timeout=1 if name == "a hang" else None))


class TraceFailureTest(unittest.TestCase):
    def test_stage_and_session_reach_the_row(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / ".git").mkdir()
            old = os.environ.get("CLAUDE_STATE_REPO")
            os.environ["CLAUDE_STATE_REPO"] = t
            lib_state.LAST["session_id"] = "ab6"
            try:
                lib_state.trace_failure("some-hook", "Stop", ValueError("x"), "read")
                lib_state.trace_failure("some-hook", "Stop", ValueError("y"))
            finally:
                lib_state.LAST.clear()
                if old is None:
                    os.environ.pop("CLAUDE_STATE_REPO")
                else:
                    os.environ["CLAUDE_STATE_REPO"] = old
            rows = [json.loads(ln) for ln in
                    (Path(t) / "state/global/metrics/hook-errors/ab/ab6.jsonl").read_text().splitlines()]
            self.assertEqual([(r["hook"], r["event"], r["stage"], r["error"]) for r in rows],
                             [("some-hook", "Stop", "read", "ValueError: x"), ("some-hook", "Stop", "main", "ValueError: y")])


if __name__ == "__main__":
    unittest.main()
