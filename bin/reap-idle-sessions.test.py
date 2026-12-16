#!/usr/bin/env python3
# Tests for reap-idle-sessions. Run: python3 bin/reap-idle-sessions.test.py
#
# What matters: only a background session with a live process, finished
# (done or failed), old enough, and not this one is stopped; a blocked or
# working one, an interactive one, or one with no process is never touched;
# a blocked one is counted; --dry-run stops nothing; a failed stop exits 1;
# a `claude` that cannot be read exits 0 with one stderr line. `claude` is a
# fake on PATH that logs its arguments.
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.realpath(__file__))
TOOL = os.path.join(HERE, "reap-idle-sessions")
NOW = time.time() * 1000
HOUR = 3600 * 1000


def row(id, state, age_h=2, pid=4242, kind="background", sid=None, name=None):
    r = {"id": id, "kind": kind, "state": state, "startedAt": NOW - age_h * HOUR,
         "sessionId": sid or id + "-0000-0000-0000-000000000000"}
    if pid:
        r["pid"] = pid
    if name:
        r["name"] = name
    return r


class ReapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(self.tmp)]))
        (self.tmp / "bin").mkdir()
        (self.tmp / "proc" / "4242").mkdir(parents=True)
        (self.tmp / "proc" / "4242" / "status").write_text("Name:\tclaude\nVmRSS:\t  319488 kB\n")
        self.log = self.tmp / "calls"

    def fake(self, rows, stop_rc=0, agents_rc=0):
        (self.tmp / "rows.json").write_text(json.dumps(rows))
        script = self.tmp / "bin" / "claude"
        script.write_text(
            "#!/bin/sh\necho \"$*\" >> %s\n"
            "case $1 in agents) cat %s; exit %d ;; stop) exit %d ;; esac\n"
            % (self.log, self.tmp / "rows.json", agents_rc, stop_rc))
        script.chmod(script.stat().st_mode | stat.S_IEXEC)

    def run_tool(self, *args, me="me-session"):
        env = dict(os.environ, PATH="%s:%s" % (self.tmp / "bin", os.environ["PATH"]),
                   CLAUDE_PROC=str(self.tmp / "proc"), CLAUDE_CODE_SESSION_ID=me)
        return subprocess.run([sys.executable, TOOL, "--after", "30", *args], capture_output=True, text=True, env=env)

    def stops(self):
        return [line.split()[1] for line in self.log.read_text().splitlines() if line.startswith("stop ")] \
            if self.log.exists() else []

    def test_only_finished_old_live_background_sessions_are_stopped(self):
        self.fake([row("aaaa0001", "done", name="Driver x"), row("aaaa0002", "failed"),
                   row("aaaa0003", "blocked"), row("aaaa0004", "working"),
                   row("aaaa0005", "done", pid=None), row("aaaa0006", "done", age_h=0.1),
                   row("aaaa0007", "done", kind="interactive"),
                   row("aaaa0008", "done", sid="me-session")])
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stops(), ["aaaa0001", "aaaa0002"])
        self.assertIn("stopped aaaa0001, Driver x (done, 312 MB)", r.stdout)
        self.assertIn("reaped 2 finished background sessions, ~624 MB; "
                      "1 session blocked on input left running", r.stdout)

    def test_dry_run_stops_nothing(self):
        self.fake([row("aaaa0001", "done")])
        r = self.run_tool("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stops(), [])
        self.assertIn("would stop aaaa0001, unnamed (done, 312 MB)", r.stdout)

    def test_a_failed_stop_exits_1(self):
        self.fake([row("aaaa0001", "done")], stop_rc=3)
        r = self.run_tool()
        self.assertEqual(r.returncode, 1)
        self.assertIn("claude stop aaaa0001 failed", r.stderr)

    def test_unreadable_agents_list_exits_0(self):
        self.fake([], agents_rc=1)
        r = self.run_tool()
        self.assertEqual(r.returncode, 0)
        self.assertIn("claude agents --json failed", r.stderr)
        self.assertEqual(self.stops(), [])


if __name__ == "__main__":
    unittest.main()
