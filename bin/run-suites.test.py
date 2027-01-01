#!/usr/bin/env python3
# Tests for bin/run-suites. Run: python3 bin/run-suites.test.py
#
# What matters: a red run says which test failed, in the annotation, the
# summary and the `why` output; one failure never hides another; and a suite
# near the limit warns while it still passes.
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TOOL = Path(__file__).resolve().parent / "run-suites"

PASS = "print('fine')\n"
FAIL = ("import unittest\nclass T(unittest.TestCase):\n"
        "    def test_good(self): pass\n"
        "    def test_sum(self): self.assertEqual(1, 2)\n"
        "    def test_two(self): raise KeyError('x')\nunittest.main()\n")
HANG = ("import time, unittest\nclass T(unittest.TestCase):\n"
        "    def test_a(self): pass\n"
        "    def test_stuck(self): time.sleep(60)\nunittest.main()\n")
ORPHAN = "import subprocess, time\nprint(subprocess.Popen(['sleep', '60']).pid, flush=True)\ntime.sleep(60)\n"


class RunSuites(unittest.TestCase):
    def go(self, suites, *args, github=True):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            for name, text in suites.items():
                (t / name).write_text(text)
            env = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
            if github:
                env.update(GITHUB_ACTIONS="true", GITHUB_OUTPUT=str(t / "out"), GITHUB_STEP_SUMMARY=str(t / "sum"))
            r = subprocess.run([sys.executable, str(TOOL), *args, *suites], cwd=t, env=env,
                               capture_output=True, text=True, timeout=40)
            read = lambda p: p.read_text() if p.exists() else ""  # noqa: E731
            return r.returncode, r.stdout, read(t / "out"), read(t / "sum")

    def test_shards_run_every_suite_once_between_them(self):
        suites = {f"s{i}.test.sh": "true\n" for i in range(7)}
        ran = []
        for k in (1, 2, 3, 4):
            code, out, *_ = self.go(suites, "--shard", f"{k}/4")
            self.assertEqual(code, 0)
            ran += re.findall(r"(s\d\.test\.sh)", out.replace("::group::", "\n"))
        self.assertEqual(sorted(ran), sorted(suites))
        self.assertEqual(self.go(suites, "--shard", "5/4")[0], 2)

    def test_all_pass(self):
        code, out, why, summary = self.go({"a.test.py": PASS, "b.test.sh": "echo hi\n"})
        self.assertEqual((code, why), (0, ""))
        self.assertIn("2 of 2 suites passed", out)
        self.assertNotIn("::error", out)
        self.assertNotIn("::warning", out)
        self.assertIn("`a.test.py`", summary)

    def test_a_failure_is_named_everywhere_a_person_looks(self):
        code, out, why, summary = self.go({"a.test.py": FAIL, "b.test.py": PASS})
        self.assertEqual(code, 1)
        self.assertEqual(why, "why=a.test.py: test_two +1 more\n")
        self.assertIn("::error title=Test suite failed::a.test.py: test_two +1 more%0AKeyError: 'x'", out)
        self.assertIn("**`a.test.py`**: test_two +1 more", summary)
        # the reason is the end of the log, below the passing suites
        self.assertGreater(out.index("===== a.test.py"), out.index("OK    b.test.py"))

    def test_a_suite_that_fails_under_coverage_is_judged_without_it(self):
        slow = "echo ran; [ -z \"$COVERAGE_ROOT\" ] || { echo 'FAIL: too slow'; exit 1; }\n"
        with mock.patch.dict(os.environ, COVERAGE_ROOT=str(TOOL.parent.parent)):
            code, out, why, _ = self.go({"a.test.sh": slow, "b.test.sh": "exit 3\n"}, "--retry-uncovered")
            self.assertEqual((code, why), (1, "why=b.test.sh: failed, exit 3\n"))
            self.assertIn("::warning title=Failed under coverage::a.test.sh failed under coverage (too slow)", out)
            self.assertIn("1 of 2 suites passed", out)
            self.assertEqual(self.go({"a.test.sh": slow})[0], 1, "only when asked")
            many = {f"s{i}.test.sh": slow for i in range(4)}
            code, out, *_ = self.go(many, "--retry-uncovered")
            self.assertEqual(code, 1, "four failures are the change's own")
            self.assertNotIn("running it again", out)
            code, out, why, _ = self.go({"h.test.sh": "sleep 5\n"}, "--retry-uncovered", "--limit", "0.5")
            self.assertEqual(code, 1)
            self.assertIn("timed out", why)
            self.assertNotIn("running it again", out, "a suite stopped at its limit is not run twice")

    def test_every_suite_runs_and_every_failure_is_reported(self):
        code, _, why, _ = self.go({"a.test.sh": "echo 'FAIL: first thing'; exit 1\n", "b.test.sh": "exit 3\n"}, "-j", "1")
        self.assertEqual((code, why), (1, "why=a.test.sh: first thing; b.test.sh: failed, exit 3\n"))

    def test_a_timeout_names_the_test_it_was_in(self):
        code, out, why, _ = self.go({"a.test.py": HANG}, "--limit", "2")
        self.assertEqual((code, why), (1, "why=a.test.py: timed out after 2s in test_stuck\n"))
        self.assertIn("timed out after 2s in test_stuck", out)

    def test_a_timeout_ends_what_the_suite_started(self):
        code, out, why, _ = self.go({"a.test.py": ORPHAN}, "--limit", "1")
        self.assertEqual(code, 1)
        self.assertIn("timed out after 1s", why)
        pid = int(re.search(r"^===== a\.test\.py.*\n(\d+)$", out, re.M)[1])
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.02)
        else:
            self.fail(f"the suite's child {pid} outlived the limit")

    def test_the_cause_is_the_failing_tests_own(self):
        noisy = FAIL.replace("def test_good(self): pass", "def test_good(self): print('ValueError: expected', flush=True)")
        _, out, _, _ = self.go({"a.test.py": noisy})
        self.assertIn("test_two +1 more%0AKeyError: 'x'", out)

    def test_near_the_limit_warns_and_passes(self):
        code, out, why, summary = self.go({"a.test.sh": "sleep 2.2\n"}, "--limit", "3")
        self.assertEqual((code, why), (0, ""))
        self.assertIn("::warning title=Close to the time limit::a.test.sh took 2s of its 3s limit", out)
        self.assertIn("Close to the time limit", summary)

    def test_a_suite_sets_its_own_limit(self):
        code, _, why, _ = self.go({"a.test.sh": "# limit: 1s, measured\nsleep 5\n", "b.test.sh": "sleep 2\n"})
        self.assertEqual((code, why), (1, "why=a.test.sh: timed out after 1s\n"))

    def test_why_is_one_short_line(self):
        _, _, why, _ = self.go({f"suite-{i}.test.sh": "echo 'FAIL: a long name for a test'; exit 1\n" for i in range(9)})
        self.assertEqual(why.count("\n"), 1)
        self.assertLessEqual(len(why), len("why=\n") + 120)

    def test_a_missing_suite_is_an_error_not_a_pass(self):
        with tempfile.TemporaryDirectory() as t:
            r = subprocess.run([sys.executable, str(TOOL), "bin/*.nothing"], cwd=t, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no such suite", r.stderr)

    def test_off_github_prints_no_workflow_commands(self):
        code, out, _, _ = self.go({"a.test.py": FAIL}, github=False)
        self.assertEqual(code, 1)
        self.assertIn("FAIL  a.test.py: test_two +1 more", out)
        self.assertNotIn("::", out)


if __name__ == "__main__":
    unittest.main()
