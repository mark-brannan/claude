#!/usr/bin/env python3
# Tests for reap-idle-sessions. Run: python3 bin/reap-idle-sessions.test.py
#
# What matters: only a background session with a live process, finished
# (done or failed), idle long enough by its transcript, launched by the batch
# (a driver, Remote Control or not; a spare-claimed session that is no
# hand-off), and not this one is stopped; one started long ago but active a
# minute ago, one with no transcript, a hand-off or another --remote-control
# session, a blocked or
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


def row(id, state, pid=4242, kind="background", sid=None, name=None):
    r = {"id": id, "kind": kind, "state": state, "startedAt": NOW - 5 * HOUR,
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
        self.process(4242, "claude bg-spare --bg-spare /tmp/cc-daemon-1000/x/spare/y.claim.sock")
        self.projects = self.tmp / "projects"
        self.log = self.tmp / "calls"

    def process(self, pid, args):
        d = self.tmp / "proc" / str(pid)
        d.mkdir(parents=True, exist_ok=True)
        (d / "status").write_text("Name:\tclaude\nVmRSS:\t  319488 kB\n")
        (d / "cmdline").write_bytes(args.replace(" ", "\0").encode() + b"\0")

    def transcript(self, r, idle_min):
        d = self.projects / "-home-x"
        d.mkdir(parents=True, exist_ok=True)
        p = d / (r["sessionId"] + ".jsonl")
        p.write_text("{}\n")
        t = time.time() - idle_min * 60
        os.utime(p, (t, t))
        return r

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
                   CLAUDE_PROC=str(self.tmp / "proc"), CLAUDE_PROJECTS_DIR=str(self.projects),
                   CLAUDE_CODE_SESSION_ID=me)
        return subprocess.run([sys.executable, TOOL, "--after", "30", *args], capture_output=True, text=True, env=env)

    def stops(self):
        return [line.split()[1] for line in self.log.read_text().splitlines() if line.startswith("stop ")] \
            if self.log.exists() else []

    def test_only_finished_idle_live_background_sessions_are_stopped(self):
        t = self.transcript
        self.fake([t(row("aaaa0001", "done", name="Driver x"), 45), t(row("aaaa0002", "failed"), 45),
                   t(row("aaaa0003", "blocked"), 45), t(row("aaaa0004", "working"), 45),
                   t(row("aaaa0005", "done", pid=None), 45), t(row("aaaa0007", "done", kind="interactive"), 45),
                   t(row("aaaa0008", "done", sid="me-session"), 45)])
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stops(), ["aaaa0001", "aaaa0002"])
        self.assertIn("stopped aaaa0001, Driver x (done, 312 MB)", r.stdout)
        self.assertIn("reaped 2 finished background sessions, ~624 MB; "
                      "1 session blocked on input left running", r.stdout)

    def test_idle_is_measured_from_the_transcript_not_the_start(self):
        self.fake([self.transcript(row("aaaa0001", "done"), 1), row("aaaa0002", "done")])
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stops(), [], "started 5 h ago but active a minute ago, or no transcript: kept")

    def test_a_driver_is_reaped_under_remote_control(self):
        self.process(5151, "claude --session-id x --remote-control Driver 1797 -n Driver 1797 /pickup 1797")
        self.fake([self.transcript(row("aaaa0001", "done", pid=5151, name="Driver 1797: tooling 2026-12-15 relay 2"), 90)])
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stops(), ["aaaa0001"])

    def test_a_hand_off_is_never_stopped(self):
        self.process(5151, "claude --session-id x --remote-control Hand-off -n Hand-off /pickup y")
        self.fake([self.transcript(row("aaaa0001", "done", pid=5151, name="Hand-off: Connect to the Macs"), 90),
                   self.transcript(row("aaaa0002", "done", name="Hand-off: claimed from a spare"), 90)])
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stops(), [])

    def test_another_remote_control_session_is_never_stopped(self):
        self.process(5151, "claude --session-id x --remote-control Confer x -n Confer x")
        self.fake([self.transcript(row("aaaa0001", "done", pid=5151, name="Confer signed comments"), 90)])
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stops(), [])

    def test_a_spare_claimed_session_is_judged_by_idle_time(self):
        self.fake([self.transcript(row("aaaa0001", "done", name="needs-a-hand NucBoxK12"), 90),
                   self.transcript(row("aaaa0002", "done", name="grind follow-on"), 5)])
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stops(), ["aaaa0001"])

    def test_dry_run_stops_nothing(self):
        self.fake([self.transcript(row("aaaa0001", "done"), 45)])
        r = self.run_tool("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stops(), [])
        self.assertIn("would stop aaaa0001, unnamed (done, 312 MB)", r.stdout)

    def test_a_failed_stop_exits_1(self):
        self.fake([self.transcript(row("aaaa0001", "done"), 45)], stop_rc=3)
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
