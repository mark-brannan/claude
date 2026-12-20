#!/usr/bin/env python3
# Tests for heavy-job. Run: python3 bin/heavy-job.test.py
#
# What matters: a second job waits for the first and then runs; a killed
# holder frees the lock, and a child it left running keeps it; --timeout gives
# up with 75 and runs nothing; a nested heavy-job does not wait for its own
# parent; the exit code is the command's. Each test has its own state home,
# so none waits on this machine's real lock.
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
TOOL = os.path.join(os.path.dirname(os.path.realpath(__file__)), "heavy-job")


class HeavyJobTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.env = dict(os.environ, XDG_STATE_HOME=str(self.dir / "state"))
        self.env.pop("HEAVY_JOB", None)

    def start(self, *args):
        p = subprocess.Popen([sys.executable, TOOL, *args], cwd=self.dir, env=self.env,
                             stderr=subprocess.PIPE, text=True)
        self.addCleanup(p.stderr.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def until(self, name):
        end = time.monotonic() + 20
        while not (self.dir / name).exists():
            self.assertLess(time.monotonic(), end, "no " + name)
            time.sleep(0.02)

    def holder(self):
        """A job that holds the lock until the file `go` appears."""
        p = self.start("sh", "-c", "touch held; while [ ! -e go ]; do sleep 0.05; done; touch first-done")
        self.until("held")
        return p

    def test_a_second_job_waits_and_then_runs(self):
        first = self.holder()
        second = self.start("sh", "-c", "[ -e first-done ] && touch second-ran")
        self.assertEqual(second.stderr.readline(), "heavy-job: waiting for sh (pid %d)\n" % first.pid)
        with self.assertRaises(subprocess.TimeoutExpired):
            second.wait(timeout=0.5)
        self.assertFalse((self.dir / "second-ran").exists())
        (self.dir / "go").touch()
        self.assertEqual(second.wait(timeout=20), 0)
        self.assertTrue((self.dir / "second-ran").exists())

    def test_a_killed_holder_frees_the_lock(self):
        first = self.start("sleep", "60")
        end = time.monotonic() + 20
        lock = self.dir / "state" / "heavy-job" / "lock"
        while not (lock.exists() and "sleep" in lock.read_text()):
            self.assertLess(time.monotonic(), end)
            time.sleep(0.02)
        second = self.start("touch", "second-ran")
        self.assertIn("waiting for sleep", second.stderr.readline())
        first.kill()
        self.assertEqual(second.wait(timeout=20), 0)
        self.assertTrue((self.dir / "second-ran").exists())

    def test_a_child_left_running_still_holds_it(self):
        first = self.start("sh", "-c", "(while [ ! -e go ]; do sleep 0.05; done) & touch held")
        self.until("held")
        first.wait(timeout=20)
        self.assertEqual(self.start("--timeout", "0", "touch", "ran").wait(timeout=20), 75)
        (self.dir / "go").touch()
        self.assertEqual(self.start("touch", "ran").wait(timeout=20), 0)

    def test_timeout_gives_up_without_running(self):
        self.holder()
        second = self.start("--timeout", "1", "touch", "second-ran")
        self.assertEqual(second.wait(timeout=20), 75)
        self.assertFalse((self.dir / "second-ran").exists())

    def test_a_nested_job_runs_under_the_lock_it_already_has(self):
        job = self.start("sh", "-c", '"$0" "$1" --timeout 0 touch inner', sys.executable, TOOL)
        self.assertEqual(job.wait(timeout=20), 0)
        self.assertTrue((self.dir / "inner").exists())

    def test_the_exit_code_is_the_commands(self):
        self.assertEqual(self.start("sh", "-c", "exit 7").wait(timeout=20), 7)
        self.assertEqual(self.start("no-such-command-here").wait(timeout=20), 127)

    def test_bad_arguments_are_a_usage_error(self):
        for args in ([], ["--timeout"], ["--timeout", "soon", "true"], ["--now", "true"]):
            self.assertEqual(self.start(*args).wait(timeout=20), 2, args)


if __name__ == "__main__":
    unittest.main()
