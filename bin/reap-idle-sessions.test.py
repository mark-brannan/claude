#!/usr/bin/env python3
# Tests for reap-idle-sessions. Run: python3 bin/reap-idle-sessions.test.py
#
# What matters: only a background session with a live process, finished
# (done or failed), idle long enough by its transcript, launched by the batch
# (a driver, Remote Control or not; a spare-claimed session that is no
# hand-off), and not this one is stopped; one started long ago but active a
# minute ago, one with no transcript, a hand-off or another --remote-control
# session, a
# working one, an interactive one, or one with no process is never touched;
# a blocked one is counted, and retired only when it is a driver whose batch
# card names a later driver or is done, its question written down first; --dry-run stops nothing; a failed stop exits 1;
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
        self.state = self.tmp / "state-repo"
        self.items = self.state / "state" / "global" / "items"
        self.items.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.state)], check=True)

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
            "case $1 in agents) cat %s; exit %d ;; stop|rm) exit %d ;; esac\n"
            % (self.log, self.tmp / "rows.json", agents_rc, stop_rc))
        script.chmod(script.stat().st_mode | stat.S_IEXEC)

    def run_tool(self, *args, me="me-session"):
        env = dict(os.environ, PATH="%s:%s" % (self.tmp / "bin", os.environ["PATH"]),
                   CLAUDE_PROC=str(self.tmp / "proc"), CLAUDE_PROJECTS_DIR=str(self.projects),
                   CLAUDE_JOBS_DIR=str(self.tmp / "jobs"), CLAUDE_STATE_REPO=str(self.state),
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

    # A blocked driver whose batch has moved on.

    def batch(self, *log):
        self.parent = "1793965273abcdef01"
        (self.items / (self.parent + ".md")).write_text(
            "# Batch\n\n## Brief\nhttps://example.com\n\n## Log\n"
            "2026-11-06T10:00:00Z aaaaaaaa status=open owner=agent repo=- parent=- model=- effort=-\n"
            + "".join("2026-11-06T10:0%d:00Z aaaaaaaa %s\n" % (i + 1, w) for i, w in enumerate(log)))

    def driver(self, id="bbbb0001", idle=90, pid=4242, needs="merge x/y#1?", flight=0):
        d = self.tmp / "jobs" / id
        d.mkdir(parents=True)
        (d / "state.json").write_text(json.dumps({"needs": needs, "inFlight": {"tasks": flight, "queued": 0}}))
        return self.transcript(row(id, "blocked", pid=pid, name="Driver %s: batch 2026-11-06" % self.parent), idle)

    def calls(self):
        return [c for c in (self.log.read_text().splitlines() if self.log.exists() else []) if c[:2] in ("st", "rm")]

    def parent_text(self):
        return (self.items / (self.parent + ".md")).read_text()

    def new_cards(self):
        return [p.read_text() for p in self.items.glob("*.md") if p.stem != self.parent]

    RELAYED = ("driver_session=bbbb0001-0000-0000-0000-000000000000", "driver_session=cccc0001-0000-0000-0000-000000000000")
    ME = "deadbeef-0000-0000-0000-000000000000"

    def test_a_relayed_blocked_drivers_question_goes_on_a_card(self):
        self.batch(*self.RELAYED)
        self.fake([self.driver()])
        r = self.run_tool(me=self.ME)
        self.assertEqual((r.returncode, self.calls()), (0, ["stop bbbb0001"]), r.stderr)
        self.assertIn("question_from=bbbb0001", self.parent_text())
        self.assertIn("merge x/y#1?", self.new_cards()[0])

    def test_one_whose_transcript_is_gone_is_judged_by_its_job_file(self):
        self.batch(*self.RELAYED)
        rows = [self.driver(), self.driver(id="cccc0009")]
        rows[1]["name"] = rows[0]["name"]
        for p in self.projects.rglob("*.jsonl"):
            p.unlink()
        job = self.tmp / "jobs" / "bbbb0001" / "state.json"
        job.write_text(json.dumps({"needs": "", "updatedAt": "2026-11-06T18:33:11.487Z"}))
        self.fake(rows)
        r = self.run_tool(me=self.ME)
        self.assertEqual((r.returncode, self.calls()), (0, ["stop bbbb0001"]), r.stderr)

    def test_one_whose_process_is_gone_is_removed_not_stopped(self):
        self.batch(*self.RELAYED)
        self.fake([self.driver(pid=None)])
        r = self.run_tool(me=self.ME)
        self.assertEqual((r.returncode, self.calls()), (0, ["rm bbbb0001"]), r.stderr)

    def test_one_whose_worktree_is_still_there_is_left(self):
        self.batch(*self.RELAYED)
        self.fake([self.driver(pid=None)])
        job = self.tmp / "jobs" / "bbbb0001" / "state.json"
        for path, calls in ((self.tmp, []), (self.tmp / "gone", ["rm bbbb0001"])):
            job.write_text(json.dumps({"needs": "", "worktreePath": str(path)}))
            r = self.run_tool(me=self.ME)
            self.assertEqual((r.returncode, self.calls()), (0, calls), r.stderr)

    def test_a_done_batch_puts_the_question_on_a_new_card_once(self):
        self.batch(self.RELAYED[0], "status=done evidence=https://example.com")
        self.fake([self.driver(idle=1500)], stop_rc=3)
        r = self.run_tool(me=self.ME)
        self.assertEqual(r.returncode, 1, "the stop failed")
        self.assertEqual(self.run_tool(me=self.ME).returncode, 1)
        cards = self.new_cards()
        self.assertEqual(len(cards), 1, "a second run moves it once")
        self.assertIn("merge x/y#1?", cards[0])
        self.assertIn("status=ready", cards[0])
        self.assertIn("question_from=bbbb0001", self.parent_text())

    def test_a_done_batchs_fresh_question_waits_a_day(self):
        self.batch(self.RELAYED[0], "status=done evidence=https://example.com")
        self.fake([self.driver(idle=90)])
        r = self.run_tool(me=self.ME)
        self.assertEqual((r.returncode, self.calls()), (0, []), r.stderr)
        self.assertIn("1 session blocked on input left running", r.stdout)

    def test_blocked_drivers_still_in_charge_are_left(self):
        for name, log, kw in (("the newest driver", self.RELAYED[:1], {}),
                              ("one the log does not name", self.RELAYED[1:], {}),
                              ("one with work in flight", self.RELAYED, {"flight": 1}),
                              ("one active a minute ago", self.RELAYED, {"idle": 1})):
            with self.subTest(name):
                subprocess.run(["rm", "-rf", str(self.tmp / "jobs")])
                self.batch(*log)
                self.fake([self.driver(**kw)])
                r = self.run_tool(me=self.ME)
                self.assertEqual((r.returncode, self.calls()), (0, []), r.stderr)

    def test_the_newest_driver_is_read_by_time_and_only_from_facts(self):
        self.batch(self.RELAYED[0], "note=quoting " + self.RELAYED[1], "talk of " + self.RELAYED[1])
        p = self.items / (self.parent + ".md")
        p.write_text(p.read_text() + "2026-11-06T09:00:00Z aaaaaaaa %s\n" % self.RELAYED[1])
        self.fake([self.driver()])
        r = self.run_tool(me=self.ME)
        self.assertEqual((r.returncode, self.calls()), (0, []), r.stderr)

    def test_a_question_that_cannot_be_written_keeps_the_driver(self):
        self.batch(*self.RELAYED)
        self.fake([self.driver()])
        os.chmod(self.items / (self.parent + ".md"), 0o444)
        os.chmod(self.items, 0o555)
        self.addCleanup(os.chmod, self.items, 0o755)
        r = self.run_tool(me=self.ME)
        self.assertEqual((r.returncode, self.calls()), (1, []), r.stdout)

    def job(self, **kw):
        (self.tmp / "jobs" / "bbbb0001" / "state.json").write_text(json.dumps(kw))

    def test_an_empty_needs_falls_back_to_the_detail_and_never_to_silence(self):
        for kw, words in (({"needs": None, "detail": "release set needs your yes"}, "release set needs your yes"),
                          ({"needs": None}, "not recorded")):
            with self.subTest(words):
                subprocess.run(["rm", "-rf", str(self.tmp / "jobs"), *map(str, self.items.glob("*.md"))])
                self.batch(*self.RELAYED)
                self.fake([self.driver()])
                self.job(**kw)
                r = self.run_tool(me=self.ME)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual([words in c for c in self.new_cards()], [True])

    def test_an_unreadable_job_file_leaves_the_driver(self):
        self.batch(*self.RELAYED)
        self.fake([self.driver(pid=None)])
        for spoil in (lambda p: p.write_text('{"needs": "x", "worktreePa'), lambda p: p.unlink()):
            spoil(self.tmp / "jobs" / "bbbb0001" / "state.json")
            r = self.run_tool(me=self.ME)
            self.assertEqual((r.returncode, self.calls(), self.new_cards()), (0, [], []), r.stderr)

    def test_a_second_question_gets_its_own_card(self):
        self.batch(*self.RELAYED)
        self.fake([self.driver()])
        self.run_tool(me=self.ME)
        self.job(needs="and x/y#2?")
        self.run_tool(me=self.ME)
        self.assertEqual(sorted("and x/y#2?" in c for c in self.new_cards()), [False, True])

    def test_a_batch_card_that_cannot_be_written_makes_no_card(self):
        self.batch(*self.RELAYED)
        self.fake([self.driver()])
        os.chmod(self.items / (self.parent + ".md"), 0o444)
        for _ in range(2):
            r = self.run_tool(me=self.ME)
            self.assertEqual((r.returncode, self.calls(), self.new_cards()), (1, [], []), r.stdout)

    def test_a_run_cut_short_after_the_note_finishes_the_same_card(self):
        self.batch(*self.RELAYED)
        self.fake([self.driver()], stop_rc=3)
        self.run_tool(me=self.ME)
        card, = [p for p in self.items.glob("*.md") if p.stem != self.parent]
        card.unlink()  # as if killed between the note and the card
        self.run_tool(me=self.ME)
        self.assertEqual([p for p in self.items.glob("*.md") if p.stem != self.parent], [card])

    def test_outside_a_session_no_driver_is_retired(self):
        self.batch(*self.RELAYED)
        self.fake([self.driver()])
        r = self.run_tool(me="")
        self.assertEqual((r.returncode, self.calls(), r.stderr), (0, [], ""))

    def test_dry_run_moves_no_question(self):
        self.batch(*self.RELAYED)
        self.fake([self.driver()])
        before = self.parent_text()
        r = self.run_tool("--dry-run", me=self.ME)
        self.assertEqual((r.returncode, self.calls(), self.parent_text()), (0, [], before), r.stderr)
        self.assertIn("would retire bbbb0001", r.stdout)
        self.assertIn("asks: merge x/y#1?", r.stdout)


if __name__ == "__main__":
    unittest.main()
