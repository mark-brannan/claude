#!/usr/bin/env python3
# Tests for grind-watch. Run: python3 bin/grind-watch.test.py
#
# What matters: a watch prints each event once, however often it passes and
# however often it is armed again on the same seen file. batch: a parent's
# stall, stop, walk, done and denied log lines print, and nothing the brief
# says does; a waiting driver is named at once, a lapsed lease on its second
# reading and no registry verdict ever, the newest driver_session being the driver; a done parent is not
# read for liveness; the PR cap counts the batch's left, waiting and denied
# PRs that are open now, across parents, once each. driver: a tool call with
# no result is a stall only past limits.grind.stall_minutes plus the call's
# own timeout; an answered call, a finished agent and a torn line are none;
# the clock and the live cost each stop once. stopped: a stop= log line or a
# passed clock, never a word in the brief. pr: waits out OPEN, gives up at
# the timeout (4) and on a second failed read (2).
# The pacing bands read the batch's own dollars, never another session's,
# each band from its own line, a drain's run straight to its hard stop.
# batch's METER line comes back every
# limits.grind.meter_minutes and only under --meter, a watch armed again
# inside the window stays quiet; a driver given its parent prints WRAP and
# STOP hard once each; wrapping is a wrap= or stop=hard line and no other
# stop, so a tapered plan's running children still get their fix rounds.
# What a watch has printed lives in the tool's own cache folder, a file per
# parent and per driver-session; an id that is no file name is refused.
# spend: only messages stamped inside the window count, a sub-agent's and a
# Workflow agent's as their session's, and the batch is its own sessions and
# its drivers, so another session's spend is never the batch's (the
# 2026-12-15 drain blamed itself for a Fable session's $44). ratio: the
# window starts at a reset this week a log holds, in each form logs have
# written one, and a ratio far off the recent ones is flagged. preflight:
# each of the 2026-12-12 and 12-15 walls fails its line (quota, an unknown
# signing key, no node where a repo needs it, a live claim). graded: each
# source at its own version, and a source it cannot read logs nothing at all.
# recheck: a child whose sources held still is clear, one whose source moved
# names it, one that cannot be read is never clear; the filing's and the
# take's own log lines move nothing, or every child would read as moved; a
# merge from the child's own plan is no move, anyone else's change beside it is.
# kept: a plan built and not yet taken or done, its children counted.
# One budget over every box: a driver with no transcript here is counted from
# its newest spent= line, once however often it logged; one priced here never
# is, so no session counts twice; a figure missing or old is named, never a
# silent zero. TwoBoxTest runs it whole, two clones of one origin.
# A driver stuck on another box: its box logs the wait once and its end once,
# from a job that needs no session; it prints here once, a driver of this box
# never twice, and the lines are no sign of life.
# Temporary directories, a stub `gh` and a made-up registry: no network, no session.
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
TOOL = Path(__file__).resolve().parent / "grind-watch"
loader = importlib.machinery.SourceFileLoader("grind_watch", str(TOOL))
gw = importlib.util.module_from_spec(importlib.util.spec_from_loader("grind_watch", loader))
loader.exec_module(gw)

P1, P2, P3 = "1796000001aaaaaaaa", "1796000002bbbbbbbb", "1796000003cccccccc"
BRIEF = ("# Batch\n\n## Brief\nThe close logs status=done evidence=<PR>, and a stop= line ends it.\n"
         "2026-12-01T00:00:00Z brief00 stop=not a log line\nhttps://example.com\n\n## Log\n")
OPEN = "2026-12-04T10:00:00Z aaaaaaaa status=open owner=agent"
GH = '''#!/bin/sh
# gh pr view <n> -R <owner/repo> --json state -q .state
echo "$3" >> "$GH_LOG"
case "$3" in 12) echo MERGED ;; 99) exit 1 ;; *) echo OPEN ;; esac
'''


def use(i, name, **inp):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": inp}]}}


def result(i):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": "ok"}]}}


PROMPT = {"type": "user", "message": {"content": "a plain string prompt"}}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.items = self.tmp / "items"
        self.items.mkdir()
        self.seen_file = str(self.tmp / "seen")
        self.agents = self.tmp / "proj" / "sid" / "subagents"
        (self.agents / "workflows" / "wf_1").mkdir(parents=True)
        self.now = time.time()

    def item(self, parent, *lines):
        path = self.items / (parent + ".md")
        path.write_text(BRIEF + "\n".join((OPEN,) + lines) + "\n")
        return str(path)

    def said(self, fn):
        """What one call prints, as lines."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fn()
        return out.getvalue().splitlines()

    def batch(self, paths, cap=0, live=None, states=None, stop_usd=None, costs=None, jobs=None, at=None, idle=30,
              meter=None, leases=None, refused=None, **kw):
        """One pass by a watch armed afresh: each parent's seen file is read anew.
        live is the registry's verdict per session, leases the lease per parent;
        every driver's transcripts are here unless here says otherwise."""
        self.reads = []
        kw.setdefault("here", lambda sid: True)

        def read_state(ref):
            self.reads.append(ref)
            return (states or {}).get(ref, "OPEN")
        parents = {p: (path, gw.Seen(str(self.tmp / (p + ".seen")))) for p, path in paths.items()}
        return self.said(lambda: gw.batch_pass(parents, cap, liveness=lambda sid: (live or {}).get(sid, "live"),
                                               read_state=read_state, stop_usd=stop_usd,
                                               cost=lambda sid: (costs or {}).get(sid),
                                               job=lambda sid: (jobs or {}).get(sid), now=at or self.now, idle=idle,
                                               meter_minutes=meter, lease=lambda p, f=True: (leases or {}).get(p, "live"),
                                               refused=lambda sid: (refused or {}).get(sid, []), **kw))

    def agent(self, name, records, age_minutes, raw=""):
        path = self.agents / "workflows" / "wf_1" / f"agent-{name}.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in records) + raw)
        at = self.now - age_minutes * 60
        os.utime(path, (at, at))

    def driver(self, minutes=5, clock=None, stop_usd=None, cost=None, seen=None, parent=None, renew=None):
        return self.said(lambda: gw.driver_pass(seen or gw.Seen(self.seen_file), [str(self.agents)], minutes,
                                                clock, stop_usd, cost, self.now, parent=parent, renew=renew))


class BatchTest(Base):
    def test_a_driver_refusal_is_its_own_line_once(self):
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s1")}
        refused = {"s1": [{"request_id": "req_R", "category": "cryptanalysis"}]}
        self.assertEqual(self.batch(paths, refused=refused), [f"REFUSAL {P1} s1 cryptanalysis req_R"])
        self.assertEqual(self.batch(paths, refused=refused), [])

    def test_event_lines_print_with_their_parent_and_the_brief_is_never_read(self):
        stall = "2026-12-04T10:22:00Z bbbbbbbb stall=child 3, EnterWorktree"
        denied = "2026-12-04T10:21:00Z bbbbbbbb child=2 outcome=denied pr=o/r#12 [Undermining Oversight] text"
        stop = "2026-12-04T10:30:00Z cccccccc stop=clock"
        walk = "2026-12-04T11:00:00Z dddddddd walk=state/global/scoping/x/walk.md"
        done = "2026-12-04T11:00:01Z dddddddd status=done evidence=walk.md"
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s1",
                               "2026-12-04T10:05:00Z bbbbbbbb child=1 pr=o/r#11",
                               "2026-12-04T10:20:00Z bbbbbbbb child=1 outcome=left pr=o/r#11 safety path: hooks/",
                               denied, stall, stop, walk, done)}
        self.assertEqual(self.batch(paths), [f"{P1} {l}" for l in (denied, stall, stop, walk, done)])

    def test_a_line_prints_once_over_passes_and_over_a_watch_armed_again(self):
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s1",
                               "2026-12-04T10:30:00Z cccccccc stop=clock")}
        parents = {P1: (paths[P1], gw.Seen(str(self.tmp / (P1 + ".seen"))))}
        self.assertEqual(len(self.said(lambda: gw.batch_pass(parents, 0, liveness=lambda sid: "live", lease=lambda p, f=True: "live"))), 1)
        self.assertEqual(self.said(lambda: gw.batch_pass(parents, 0, liveness=lambda sid: "live", lease=lambda p, f=True: "live")), [])
        self.assertEqual(self.batch(paths), [])
        with open(self.items / (P1 + ".md"), "a") as f:
            f.write("2026-12-04T10:40:00Z cccccccc stall=child 4, Bash\n")
        self.assertEqual(self.batch(paths),
                         [f"{P1} 2026-12-04T10:40:00Z cccccccc stall=child 4, Bash"])

    def test_a_waiting_driver_is_named_at_once_and_a_live_one_never(self):
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s-wait driver_about=x"),
                 P2: self.item(P2, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s-live")}
        self.assertEqual(self.batch(paths, live={"s-wait": "waiting"}), [f"WAITING {P1} s-wait"])

    def test_a_lapsed_lease_is_named_on_its_second_reading_and_the_newest_session_is_the_driver(self):
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s-old",
                               "2026-12-04T10:09:00Z aaaaaaaa driver_session=s-new relayed_from=aaaaaaaa")}
        leases = {P1: "lapsed"}
        self.assertEqual(self.batch(paths, leases=leases), [])
        self.assertEqual(self.batch(paths, leases=leases), [f"LAPSED {P1} s-new"])
        self.assertEqual(self.batch(paths, leases=leases), [])

    def test_the_2026_12_10_drivers_that_sat_blocked_are_named(self):
        """The two batch-2 parents' logs as they ran (trimmed to the driver lines
        and the last line before the silence), and the job states the two
        drivers held; the watch printed nothing for either that day."""
        p1, p2 = "179690777137952a72", "1796907751b456351a"
        paths = {
            p1: self.item(p1,
                          "2026-12-10T14:04:07Z 380a0609 driver_session=e916ff2b-ce11-4186-8d2e-e3a4d5ac12b5 relayed_from=380a0609",
                          "2026-12-10T14:37:34Z e916ff2b stop",
                          "2026-12-10T14:50:18Z e916ff2b relay_state: driver e916ff2b launched nothing; no child dispatched. No room"),
            p2: self.item(p2,
                          "2026-12-10T22:05:40Z 2ae4ab2e driver_session=3cd2359d-bf3b-407b-815d-f31a7266e075 relayed_from=2ae4ab2e",
                          "2026-12-10T22:10:59Z 3cd2359d close_pending: walk logged, held cards 27/28 done")}
        jobs = {"e916ff2b-ce11-4186-8d2e-e3a4d5ac12b5": {"state": "blocked", "tempo": "blocked",
                                                         "detail": "awaiting driver restart",
                                                         "updatedAt": "2026-12-10T14:50:30.000Z"},
                "3cd2359d-bf3b-407b-815d-f31a7266e075": {"state": "blocked", "tempo": "blocked",
                                                         "detail": "session 2ae4ab2e stuck on approval dialog",
                                                         "needs": "end or answer session 2ae4ab2e (stuck on 'approve SendMessage' dialog)",
                                                         "updatedAt": "2026-12-10T22:12:00.000Z"}}
        at = gw.utc("2026-12-10T23:00:00Z")
        got = self.batch(paths, jobs=jobs, at=at)
        self.assertEqual(got, [
            f"BLOCKED {p1} e916ff2b-ce11-4186-8d2e-e3a4d5ac12b5 489m awaiting driver restart",
            f"BLOCKED {p2} 3cd2359d-bf3b-407b-815d-f31a7266e075 48m end or answer session 2ae4ab2e (stuck on 'approve SendMessage' dialog)"])
        self.assertEqual(self.batch(paths, jobs=jobs, at=at + 600), [])

    def test_a_blocked_job_inside_the_window_a_working_one_and_a_done_one_are_not_named(self):
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s-1")}
        at = gw.utc("2026-12-04T10:20:00Z")
        for job in ({"state": "blocked", "updatedAt": "2026-12-04T10:00:00Z"},
                    {"state": "working", "tempo": "active"},
                    {"state": "done", "tempo": "idle", "updatedAt": "2026-12-04T09:00:00Z"},
                    {"state": "blocked"}, None):
            self.assertEqual(self.batch(paths, jobs={"s-1": job}, at=at, idle=30), [], job)
        self.assertEqual(self.batch(paths, jobs={"s-1": {"state": "blocked", "updatedAt": "2026-12-04T10:00:00Z"}},
                                    at=at, idle=15), [f"BLOCKED {P1} s-1 20m"])

    def test_an_idle_job_with_no_parent_log_line_is_named_once_and_a_log_line_clears_it(self):
        job = {"s-1": {"state": "working", "tempo": "idle"}}
        quiet = self.item(P1, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s-1")
        paths = {P1: quiet}
        self.assertEqual(self.batch(paths, jobs=job, at=gw.utc("2026-12-04T10:20:00Z")), [])
        self.assertEqual(self.batch(paths, jobs=job, at=gw.utc("2026-12-04T10:40:00Z")), [f"IDLE {P1} s-1 39m"])
        self.assertEqual(self.batch(paths, jobs=job, at=gw.utc("2026-12-04T11:40:00Z")), [])
        paths = {P2: self.item(P2, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s-1",
                               "2026-12-04T10:30:00Z s-1 child=1 pr=o/r#1")}
        self.assertEqual(self.batch(paths, jobs=job, at=gw.utc("2026-12-04T10:40:00Z")), [])

    def test_a_done_parent_is_not_read_for_a_blocked_driver(self):
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s-1",
                               "2026-12-04T10:05:00Z s-1 status=done evidence=x")}
        job = {"s-1": {"state": "blocked", "updatedAt": "2026-12-04T10:00:00Z"}}
        self.assertEqual(self.batch(paths, jobs=job, at=gw.utc("2026-12-04T12:00:00Z")),
                         [f"{P1} 2026-12-04T10:05:00Z s-1 status=done evidence=x"])

    def test_the_job_state_is_read_from_the_jobs_folder_by_the_sessions_first_eight(self):
        d = self.tmp / "jobs" / "e916ff2b"
        d.mkdir(parents=True)
        (d / "state.json").write_text(json.dumps({"state": "blocked"}))
        with mock.patch.dict(os.environ, {"CLAUDE_JOBS_DIR": str(self.tmp / "jobs")}):
            self.assertEqual(gw.driver_job("e916ff2b-ce11"), {"state": "blocked"})
            self.assertIsNone(gw.driver_job("ffffffff-0000"))

    def test_no_registry_verdict_names_a_driver_gone(self):
        # docs/distributed-grind.md §5: liveness is the lease on origin alone.
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s1")}
        for verdict in ("dead", "parked", "unseen"):
            for lease in ("live", "unknown"):
                for _ in (1, 2):
                    self.assertEqual(self.batch(paths, live={"s1": verdict}, leases={P1: lease}), [], (verdict, lease))
        with mock.patch.object(gw.sidlive, "verdict", return_value=None):
            self.assertEqual(gw.driver_liveness("s-elsewhere"), "unseen")
        with mock.patch.object(gw.sidlive, "verdict", side_effect=ValueError("an odd registry")):
            self.assertEqual(gw.driver_liveness("s-elsewhere"), "unseen")

    def test_a_parent_with_no_driver_and_no_lease_reads_lapsed(self):
        paths = {P1: self.item(P1)}
        self.batch(paths, leases={P1: "free"})
        self.assertEqual(self.batch(paths, leases={P1: "free"}), [f"LAPSED {P1} -"])

    def test_a_done_parent_is_not_read_for_liveness(self):
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z aaaaaaaa driver_session=s-dead",
                               "2026-12-04T11:00:01Z dddddddd status=done evidence=walk.md")}
        for _ in (1, 2):
            lines = self.batch(paths, leases={P1: "lapsed"})
        self.assertEqual(lines, [])

    def test_the_cap_counts_open_prs_left_waiting_or_denied_across_parents_once_each(self):
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z a driver_session=s1",
                               "2026-12-04T10:20:00Z b child=1 outcome=left pr=o/r#11 safety path",
                               "2026-12-04T10:21:00Z b child=2 outcome=denied pr=o/r#12 text",
                               "2026-12-04T10:22:00Z b child=3 outcome=merged pr=o/r#13"),
                 P2: self.item(P2, "2026-12-04T10:00:01Z a driver_session=s2",
                               "2026-12-04T10:30:00Z c child=1 outcome=waiting pr=o/q#21 merge label on",
                               "2026-12-04T10:31:00Z c child=1 outcome=waiting pr=o/q#21 merge label on")}
        states = {"o/r#12": "MERGED"}
        denied = f"{P1} 2026-12-04T10:21:00Z b child=2 outcome=denied pr=o/r#12 text"
        self.assertEqual(self.batch(paths, cap=3, states=states), [denied])
        self.assertEqual(sorted(self.reads), ["o/q#21", "o/r#11", "o/r#12"])
        self.assertEqual(self.batch(paths, cap=2, states=states), ["CAP 2 of the batch's PRs wait on the user"])
        self.assertEqual(self.batch(paths, cap=2, states=states), [])
        self.assertEqual(self.reads, [], "once the cap has printed, no PR is read again")
        self.assertEqual(self.batch({P2: paths[P2]}, cap=1), [], "nor by a watch over fewer of the parents")

    def test_no_cap_reads_no_pr_and_an_unreadable_pr_is_not_counted(self):
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z a driver_session=s1",
                               "2026-12-04T10:20:00Z b child=1 outcome=left pr=o/r#11 x")}
        self.assertEqual(self.batch(paths, cap=0), [])
        self.assertEqual(self.reads, [])
        self.assertEqual(self.batch(paths, cap=1, states={"o/r#11": ""}), [])


    def test_one_budget_for_the_batch_sums_every_driver_session_once(self):
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z a driver_session=s1",
                               "2026-12-04T10:09:00Z a driver_session=s1b relayed_from=a"),
                 P2: self.item(P2, "2026-12-04T10:00:01Z a driver_session=s2")}
        costs = {"s1": 40.0, "s1b": 20.0, "s2": 30.0}
        self.assertEqual(self.batch(paths, stop_usd=100, costs=costs), [])
        costs["s2"] = 41.0
        self.assertEqual(self.batch(paths, stop_usd=100, costs=costs), ["STOP budget 101.00"])
        self.assertEqual(self.batch(paths, stop_usd=100, costs=costs), [])
        self.assertEqual(self.batch(paths, costs=costs), [], "no --stop-usd, no budget line")

    def test_the_meter_line_comes_back_each_window_and_never_inside_one(self):
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z a driver_session=s1"),
                 P2: self.item(P2, "2026-12-04T10:00:01Z a driver_session=s2")}
        t = 1796378400  # 2026-12-04T10:00:00Z
        self.assertEqual(self.batch(paths, at=t), [], "no --meter, no line")
        costs = {"s1": 40.0, "s2": 2.5}
        self.assertEqual(self.batch(paths, at=t, meter=10, costs=costs), ["METER 10:00Z 42.50"])
        self.assertEqual(self.batch(paths, at=t + 599, meter=10), [], "armed again inside the window")
        self.assertEqual(self.batch({P2: paths[P2]}, at=t + 599, meter=10), [], "and over fewer parents")
        self.assertEqual(self.batch(paths, at=t + 600, meter=10), ["METER 10:10Z 0.00"], "no cost read is none")
        self.assertEqual(self.batch(paths, at=t + 660, meter=10), [])

    def test_a_wrap_line_is_an_event(self):
        wrap = "2026-12-04T10:30:00Z cccccccc wrap=meter 92"
        paths = {P1: self.item(P1, "2026-12-04T10:00:01Z a driver_session=s1", wrap)}
        self.assertEqual(self.batch(paths), [f"{P1} {wrap}"])


class DriverTest(Base):
    def test_a_refused_request_is_its_own_line_once(self):
        refused = {"type": "assistant", "requestId": "req_R", "timestamp": "2026-12-26T16:44:25Z",
                   "message": {"stop_reason": "refusal", "model": "claude-opus-5-6",
                               "stop_details": {"category": "cryptanalysis"},
                               "content": [{"type": "tool_use", "id": "r", "name": "Bash", "input": {"command": "cat x"}}]}}
        self.agent("w1", [PROMPT, refused, result("r")], 0)
        self.assertEqual(self.driver(), ["REFUSAL agent-w1 cryptanalysis req_R Bash: cat x"])
        self.assertEqual(self.driver(), [])

    def test_a_call_with_no_result_past_the_window_is_a_stall(self):
        self.agent("hung", [PROMPT, use("e", "EnterWorktree", path="/x/y")], 6)
        self.agent("fresh", [PROMPT, use("g", "EnterWorktree", path="/x/z")], 1)
        self.assertEqual(self.driver(), ["STALL agent-hung EnterWorktree /x/y"])
        self.assertEqual(self.driver(), [], "a second pass over the same seen file prints nothing")

    def test_a_bash_call_is_given_its_own_timeout_first(self):
        self.agent("ci7", [PROMPT, use("a", "Bash", command="pr-blockers --wait o/r#1", timeout=600000)], 7)
        self.agent("ci16", [PROMPT, use("b", "Bash", command="pr-blockers --wait o/r#2", timeout=600000)], 16)
        self.agent("bash6", [PROMPT, use("c", "Bash", command="npm test")], 6)
        self.agent("bash8", [PROMPT, use("d", "Bash", command="x" * 80)], 8)
        self.assertEqual(self.driver(), ["STALL agent-bash8 Bash " + "x" * 60,
                                         "STALL agent-ci16 Bash pr-blockers --wait o/r#2"])

    def test_an_answered_call_a_finished_agent_and_a_torn_line_are_no_stall(self):
        self.agent("answered", [PROMPT, use("f", "Bash", command="ls"), result("f")], 90)
        self.agent("finished", [PROMPT, use("h", "StructuredOutput"), result("h"), {"type": "attachment"}], 90)
        self.agent("torn", [PROMPT, use("i", "Read", path="/a"), result("i")], 90, raw='{"type": "assist')
        self.agent("empty", [], 90)
        self.assertEqual(self.driver(), [])

    def test_the_last_open_call_is_the_one_named(self):
        self.agent("two", [PROMPT, use("j", "Read", path="/a"), result("j"), use("k", "Skill", skill="x")], 30)
        self.assertEqual(self.driver(), ["STALL agent-two Skill"])

    def test_the_clock_stops_once_at_or_past_it(self):
        self.assertEqual(self.driver(clock=self.now + 60), [])
        self.assertEqual(self.driver(clock=self.now), ["STOP clock"])
        self.assertEqual(self.driver(clock=self.now - 60), [])
        self.assertEqual(self.driver(clock=None, seen=gw.Seen(str(self.tmp / "other"))), [])

    def test_the_live_cost_stops_at_the_budget(self):
        self.assertEqual(self.driver(stop_usd=40.0, cost=39.99), [])
        self.assertEqual(self.driver(stop_usd=40.0, cost=None), [])
        self.assertEqual(self.driver(stop_usd=40.0, cost=40.0), ["STOP budget"])

    def test_the_parents_wrap_and_hard_stop_each_print_once(self):
        taper = "2026-12-04T10:20:00Z cccccccc stop=taper meter 85"
        path = self.item(P1, taper)
        self.assertEqual(self.driver(parent=path), [], "a taper or a target ends new children only")
        path = self.item(P1, taper, "2026-12-04T10:30:00Z cccccccc wrap=meter 92")
        self.assertEqual(self.driver(parent=path), ["WRAP"])
        path = self.item(P1, taper, "2026-12-04T10:30:00Z cccccccc wrap=meter 92",
                         "2026-12-04T10:40:00Z cccccccc stop=hard meter 94")
        self.assertEqual(self.driver(parent=path), ["STOP hard"])
        self.assertEqual(self.driver(parent=path), [])
        self.assertEqual(self.driver(seen=gw.Seen(str(self.tmp / "other"))), [], "no --parent, no line")

    def test_each_pass_renews_the_parents_lease_and_a_lost_one_prints_once(self):
        calls = []

        def renew(result):
            return lambda: calls.append(1) or result
        path = self.item(P1, "2026-12-04T10:20:00Z cccccccc status=claimed")
        self.assertEqual(self.driver(parent=path, renew=renew((False, ""))), [])
        self.assertEqual(self.driver(parent=path, renew=renew((True, "9a1b2c3d"))), ["LOST 9a1b2c3d"])
        self.assertEqual(self.driver(parent=path, renew=renew((True, "9a1b2c3d"))), [])
        self.assertEqual(len(calls), 3, "every pass")
        path = self.item(P1, "2026-12-04T10:40:00Z cccccccc status=done evidence=walk.md")
        self.assertEqual(self.driver(parent=path, renew=renew((True, "-"))), [])
        self.assertEqual(len(calls), 3, "a done parent's lease is not renewed")

    def test_a_pass_fetches_origin_once_for_all_its_parents(self):
        seen = []
        parents = {p: (self.item(p, "2026-12-04T10:40:00Z cccccccc driver_session=9a1b2c3d-0000"),
                       gw.Seen(str(self.tmp / (p + ".seen")))) for p in (P1, "1700000000bbbbbbbb")}
        self.said(lambda: gw.batch_pass(parents, 0, liveness=lambda s: "live", now=self.now,
                                        lease=lambda p, f=True: seen.append(f) or "live"))
        self.assertEqual(seen, [True, False])

    def test_the_lease_reads_and_the_renewal_go_through_work_item(self):
        stub = self.tmp / "work-item"
        stub.write_text('#!/bin/sh\necho "$CLAUDE_CODE_SESSION_ID $*" >> "$STUB_LOG"\n'
                        'case "$1" in\n  lease) echo "$STUB_OUT"; exit "${STUB_RC:-0}" ;;\n'
                        '  renew) echo "$STUB_ERR" >&2; exit "${STUB_RC:-0}" ;;\nesac\n')
        stub.chmod(0o755)
        log = self.tmp / "stub.log"
        with mock.patch.object(gw, "WORK_ITEM", str(stub)), \
                mock.patch.dict(os.environ, {"STUB_LOG": str(log), "STUB_OUT": "", "STUB_ERR": "", "STUB_RC": "0"}):
            for out, rc, want in (("live 077c62eb 2026-12-04T10:20:00Z 3m", "0", "live"), ("free", "0", "free"),
                                  ("lapsed 077c62eb 2026-12-04T10:20:00Z 30m", "0", "lapsed"),
                                  ("", "2", "unknown"), ("", "1", "unknown")):
                os.environ.update(STUB_OUT=out, STUB_RC=rc)
                self.assertEqual(gw.parent_lease(P1), want, (out, rc))
            self.assertIn(f"lease --fetch {P1}", log.read_text())
            gw.parent_lease(P1, fetch=False)
            self.assertIn(f"lease {P1}\n", log.read_text(), "no --fetch when the pass already fetched")
            for err, rc, want in (("renewed: x", "0", (False, "")), ("work-item: x: lease lost: 9a1b2c3d holds it", "1",
                                                                     (True, "9a1b2c3d")),
                                  ("work-item: x: lease lost: there is none; claim it again", "1", (True, "-")),
                                  ("work-item: the lease on origin: origin cannot be read", "2", (False, ""))):
                os.environ.update(STUB_ERR=err, STUB_RC=rc)
                self.assertEqual(gw.renew_lease(P1, "s-driver"), want, err)
            self.assertIn(f"s-driver renew {P1}", log.read_text(), "renewed as the driver's session")

    def test_the_live_cost_is_read_from_the_sessions_live_metrics_file(self):
        repo = self.tmp / "state-repo"
        live = repo / "state" / "global" / "metrics" / "live" / "ab"
        live.mkdir(parents=True)
        (repo / ".git").mkdir()
        (live / "abcd1234.json").write_text(json.dumps({"cost_usd": 12.5}))
        with mock.patch.dict(os.environ, {"CLAUDE_STATE_REPO": str(repo)}):
            self.assertEqual(gw.live_cost("abcd1234"), 12.5)
            self.assertIsNone(gw.live_cost("ffff0000"))

    def test_the_default_transcripts_are_the_sessions_own(self):
        home = self.tmp / "home"
        sub = home / ".claude" / "projects" / "-some-project" / "sid" / "subagents"
        sub.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(gw.agents_dirs("", "sid"), [str(sub)])
            self.assertEqual(gw.agents_dirs("/given", "sid"), ["/given"])


class StoppedTest(Base):
    def test_a_stop_line_or_a_passed_clock_stops_and_the_brief_does_not(self):
        path = self.item(P1, "2026-12-04T10:05:00Z bbbbbbbb child=1 pr=o/r#11")
        self.assertEqual(gw.stopped(path, None, self.now), (0, "clear"))
        self.assertEqual(gw.stopped(path, self.now + 60, self.now), (0, "clear"))
        self.assertEqual(gw.stopped(path, self.now, self.now), (1, "stopped: clock"))
        stop = "2026-12-04T10:30:00Z cccccccc stop=budget"
        path = self.item(P1, stop, "2026-12-04T10:31:00Z cccccccc stop=clock")
        self.assertEqual(gw.stopped(path, None, self.now), (1, "stopped: " + stop))


class WrappingTest(Base):
    def test_a_wrap_or_a_hard_stop_wraps_and_no_other_stop_does(self):
        path = self.item(P1, "2026-12-04T10:20:00Z cccccccc stop=taper meter 85",
                         "2026-12-04T10:25:00Z cccccccc stop=target meter 89")
        self.assertEqual(gw.wrapping(path), (0, "clear"))
        wrap = "2026-12-04T10:30:00Z cccccccc wrap=meter 92"
        path = self.item(P1, wrap, "2026-12-04T10:40:00Z cccccccc stop=hard meter 94")
        self.assertEqual(gw.wrapping(path), (1, "wrapping: " + wrap))
        hard = "2026-12-04T10:40:00Z cccccccc stop=hard meter 94"
        self.assertEqual(gw.wrapping(self.item(P1, hard)), (1, "wrapping: " + hard))


class WaitTest(Base):
    def wait(self, replies, timeout=60):
        replies = list(replies)
        with mock.patch.dict(os.environ, {"GRIND_WATCH_INTERVAL": "0"}):
            return gw.wait_pr("o/r#1", timeout, read_state=lambda ref: replies.pop(0) if len(replies) > 1 else replies[0])

    def test_it_waits_out_open_and_names_what_the_pr_became(self):
        self.assertEqual(self.wait(["OPEN", "OPEN", "MERGED"]), (0, "MERGED"))
        self.assertEqual(self.wait(["CLOSED"]), (0, "CLOSED"))

    def test_still_open_at_the_timeout_is_exit_4(self):
        self.assertEqual(self.wait(["OPEN"], timeout=0), (4, "OPEN"))

    def test_one_failed_read_is_retried_and_a_second_is_exit_2(self):
        self.assertEqual(self.wait(["", "OPEN", "", "MERGED"]), (0, "MERGED"))
        self.assertEqual(self.wait(["", ""])[0], 2)

    def test_a_watch_passes_again_after_its_interval(self):
        passes = []

        def one_pass():
            passes.append(1)
            if len(passes) == 3:
                raise KeyboardInterrupt
        with mock.patch.dict(os.environ, {"GRIND_WATCH_INTERVAL": "0"}), self.assertRaises(KeyboardInterrupt):
            gw.loop(False, one_pass)
        self.assertEqual(len(passes), 3)
        self.assertEqual(gw.loop(True, one_pass), 0)
        self.assertEqual(len(passes), 4)


class ToolTest(Base):
    """The commands as a session runs them: a stub gh on PATH and a registry
    of one session whose process is gone, which names no driver gone: the
    parents carry no driver=, so they have no lease to read."""

    def setUp(self):
        super().setUp()
        bindir = self.tmp / "bin"
        bindir.mkdir()
        gh = bindir / "gh"
        gh.write_text(GH)
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        self.env = dict(os.environ, PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}", HOME=str(self.tmp / "home"),
                        WORK_ITEM_DIR=str(self.items), GH_LOG=str(self.tmp / "gh.log"), GRIND_WATCH_INTERVAL="0",
                        XDG_CACHE_HOME=str(self.tmp / "cache"))
        (self.tmp / "cache" / "grind-watch").mkdir(parents=True)
        self.env.pop("CLAUDE_STATE_REPO", None)
        for name in ("sessions", "proc"):
            (self.tmp / name).mkdir()
        (self.tmp / "sessions" / "1.json").write_text(json.dumps({"pid": 4242, "sessionId": "s-dead"}))
        self.env.update(CLAUDE_SESSIONS_DIR=str(self.tmp / "sessions"), CLAUDE_PROC_ROOT=str(self.tmp / "proc"))

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, env=self.env,
                              timeout=30)

    def test_batch_reads_the_item_store_the_registry_and_gh(self):
        stop = "2026-12-04T10:30:00Z cccccccc stop=clock"
        denied = "2026-12-04T10:21:00Z b child=2 outcome=denied pr=o/r#12 y"
        self.item(P1, "2026-12-04T10:00:01Z a driver_session=s-dead",
                  "2026-12-04T10:20:00Z b child=1 outcome=left pr=o/r#11 x", denied, stop)
        self.item(P2, "2026-12-04T10:00:01Z a driver_session=s-gone-too",
                  "2026-12-04T10:30:00Z c child=1 outcome=waiting pr=o/q#21 z",
                  "2026-12-04T10:31:00Z c child=2 outcome=left pr=o/q#99 unreadable")
        args = ("batch", "--pr-cap", "2", "--once", P1, P2)
        r = self.run_tool(*args)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [f"{P1} {denied}", f"{P1} {stop}",
                                                 "CAP 2 of the batch's PRs wait on the user"])
        r = self.run_tool(*args)
        self.assertEqual(r.stdout.splitlines(), [], "a registry's dead and unseen are no verdict")

    def test_a_parent_with_no_item_is_a_usage_error(self):
        r = self.run_tool("batch", "--once", P3)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no work item " + P3, r.stderr)
        self.assertEqual(self.run_tool("batch", "--once", "../" + P3).returncode, 2)
        self.assertEqual(self.run_tool("driver", "--session", "../sid", "--once").returncode, 2)
        self.assertEqual(os.listdir(self.tmp / "cache" / "grind-watch"), [], "and nothing is written for either")

    def test_driver_reads_the_stall_window_from_config(self):
        minutes = gw.stall_minutes()
        self.agent("hung", [PROMPT, use("e", "EnterWorktree", path="/x/y")], minutes + 1)
        self.agent("inside", [PROMPT, use("g", "EnterWorktree", path="/x/z")], max(minutes - 1, 0))
        args = ("driver", "--session", "sid", "--agents", str(self.agents), "--clock", "1", "--stop-usd", "5", "--once")
        r = self.run_tool(*args)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["STALL agent-hung EnterWorktree /x/y", "STOP clock"])
        self.assertEqual(self.run_tool(*args).stdout, "", "armed again, it prints nothing twice")
        self.assertEqual(os.listdir(self.tmp / "cache" / "grind-watch"), ["sid.seen"])

    def test_stopped_exits_by_the_check(self):
        self.item(P1)
        r = self.run_tool("stopped", P1)
        self.assertEqual((r.returncode, r.stdout), (0, "clear\n"))
        r = self.run_tool("stopped", "--clock", "1", P1)
        self.assertEqual((r.returncode, r.stdout), (1, "stopped: clock\n"))

    def test_bands_need_both_dollars_and_the_split(self):
        self.item(P1)
        r = self.run_tool("batch", "--meter", "--once", "--target-usd", "20", P1)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("go together", r.stderr)
        r = self.run_tool("batch", "--meter", "--once", "--target-usd", "20", "--margin-usd", "4", P1)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("needs --meter and --since", r.stderr)

    def test_the_bands_as_a_session_runs_them(self):
        self.item(P1, "2026-12-04T10:00:01Z a driver_session=s-live")
        r = self.run_tool("batch", "--meter", "--once", P1)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout.splitlines()[0], r"^METER \d\d:\d\dZ 0\.00 \| .*s-live no figure$",
                         "no transcript here and nothing logged is said, never a bare zero")
        self.assertNotIn("METER", self.run_tool("batch", "--meter", "--once", P1).stdout)
        r = self.run_tool("wrapping", P1)
        self.assertEqual((r.returncode, r.stdout), (0, "clear\n"))
        hard = "2026-12-04T10:40:00Z c stop=hard meter 94"
        self.item(P1, "2026-12-04T10:00:01Z a driver_session=s-live", hard)
        r = self.run_tool("wrapping", P1)
        self.assertEqual((r.returncode, r.stdout), (1, f"wrapping: {hard}\n"))
        r = self.run_tool("driver", "--session", "sid", "--agents", str(self.agents), "--parent", P1, "--once")
        self.assertEqual((r.returncode, r.stdout), (0, "STOP hard\n"), r.stderr)
        self.assertEqual(self.run_tool("driver", "--session", "sid", "--parent", P3, "--once").returncode, 2)

    def test_pr_prints_the_state_the_pr_left_open_for(self):
        r = self.run_tool("pr", "o/r#12")
        self.assertEqual((r.returncode, r.stdout), (0, "MERGED\n"))
        r = self.run_tool("pr", "--timeout", "0", "o/r#11")
        self.assertEqual((r.returncode, r.stdout), (4, "OPEN\n"))
        self.assertEqual(self.run_tool("pr", "o/r#99").returncode, 2)
        self.assertEqual(self.run_tool("pr", "12").returncode, 2)

    def test_graded_logs_on_the_child_or_nothing_when_a_source_is_unread(self):
        self.item(P1)
        self.item(P2, "2026-12-04T12:00:00Z b status=ready")
        self.env["CLAUDE_CODE_SESSION_ID"] = "abcdef01-0000"
        r = self.run_tool("graded", P2)
        self.assertEqual((r.returncode, r.stdout), (0, f"graded={P2}@2026-12-04T12:00:00Z\n"), r.stderr)
        r = self.run_tool("graded", "--child", P1, P2, P3)
        self.assertEqual(r.returncode, 1)
        self.assertIn(P3, r.stderr)
        self.assertNotIn("graded=", (self.items / (P1 + ".md")).read_text())
        r = self.run_tool("graded", "--child", P1, P2)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"abcdef01 graded={P2}@2026-12-04T12:00:00Z", (self.items / (P1 + ".md")).read_text())

    def test_a_22_character_card_is_graded_and_rechecked(self):
        long = P2 + "7a62"
        self.item(P1)
        self.item(long, "2026-12-04T12:00:00Z b status=ready")
        self.env["CLAUDE_CODE_SESSION_ID"] = "abcdef01-0000"
        self.assertEqual(self.run_tool("graded", "--child", P1, long).returncode, 0)
        self.assertEqual(self.run_tool("recheck", P1).stdout, "clear\n")
        self.item(long, "2099-01-01T00:00:00Z b status=done evidence=o/r#9")
        self.assertIn(f"moved: {long} ", self.run_tool("recheck", P1).stdout)

    def test_recheck_reads_back_what_graded_logged(self):
        self.item(P1)
        self.env["CLAUDE_CODE_SESSION_ID"] = "abcdef01-0000"
        self.assertEqual(self.run_tool("graded", "--child", P1, P1).returncode, 0)
        r = self.run_tool("recheck", P1)
        self.assertEqual((r.returncode, r.stdout), (0, "clear\n"), r.stderr)
        with open(self.items / (P1 + ".md"), "a", encoding="utf-8") as f:
            f.write("2099-01-01T00:00:00Z b status=done evidence=o/r#9\n")
        r = self.run_tool("recheck", P1)
        self.assertEqual((r.returncode, r.stdout),
                         (1, f"moved: {P1} was 2026-12-04T10:00:00Z, now 2099-01-01T00:00:00Z\n"), r.stderr)
        self.assertEqual(self.run_tool("recheck", P3).returncode, 2)

    def test_spend_splits_the_window_by_session_from_the_transcripts(self):
        t = 1796378400  # 2026-12-04T10:00:00Z
        root = self.tmp / "home" / ".claude" / "projects" / "p"
        root.mkdir(parents=True)
        (root / "s-dead.jsonl").write_text(json.dumps(usage("2026-12-04T10:05:00Z", "m1", OPUS)) + "\n")
        (root / "s-other.jsonl").write_text(json.dumps(usage("2026-12-04T10:06:00Z", "m2", OPUS)) + "\n")
        self.item(P1, "2026-12-04T10:00:01Z a driver_session=s-dead")
        r = self.run_tool("spend", "--since", str(t), "--session", "s-grind", P1)
        self.assertEqual(r.returncode, 0, r.stderr)
        usd = gw.claude_costing.rates(OPUS)["output"]
        self.assertEqual(r.stdout.splitlines()[-1], f"batch ${usd:.2f} of ${2 * usd:.2f} (50%) others ${usd:.2f}")


OPUS, SONNET, FABLE = "claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5"


def usage(ts, mid, model, out=1_000_000):
    """One assistant message of a million output tokens: its price is the model's output rate."""
    return {"type": "assistant", "timestamp": ts,
            "message": {"id": mid, "model": model, "usage": {"input_tokens": 0, "output_tokens": out}}}


class SpendTest(Base):
    def transcript(self, rel, *events):
        path = self.tmp / "projects" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(e) + "\n" for e in events))
        return path

    def test_only_the_window_counts_and_sub_and_workflow_agents_are_their_session(self):
        t = 1796378400  # 2026-12-04T10:00:00Z
        self.transcript("p/sess-a.jsonl", usage("2026-12-04T09:59:59Z", "m0", OPUS),
                        usage("2026-12-04T10:00:00.5Z", "m1", OPUS))
        self.transcript("p/sess-a/subagents/agent-1.jsonl", usage("2026-12-04T10:02:00Z", "m2", SONNET))
        self.transcript("p/sess-a/subagents/workflows/wf_1/agent-2.jsonl", usage("2026-12-04T10:05:00Z", "m3", SONNET))
        self.transcript("q/sess-b.jsonl", usage("2026-12-04T10:01:00Z", "m4", FABLE))
        old = self.transcript("q/sess-c.jsonl", usage("2026-12-04T10:30:00Z", "m5", OPUS))
        os.utime(old, (t - 60, t - 60))  # not written since the window opened: not read
        got = gw.window_spend(t, str(self.tmp / "projects"))
        rate = lambda m: gw.claude_costing.rates(m)["output"]  # noqa: E731
        self.assertEqual(set(got), {"sess-a", "sess-b"})
        self.assertAlmostEqual(got["sess-a"][0], rate(OPUS) + 2 * rate(SONNET))
        self.assertEqual(got["sess-a"][1], 0)
        self.assertAlmostEqual(got["sess-b"][1], got["sess-b"][0])
        self.assertGreater(got["sess-b"][0], 0)

    def test_the_2026_12_15_drain_split_puts_the_fable_sessions_outside_the_batch(self):
        spent = {"962df3c0-grind": (21.2, 0.0), "2f2eeafd-ideas": (44.4, 44.4), "e66819b2-prt": (25.0, 12.0),
                 "8bd5c9ea-driver": (5.8, 0.0)}
        path = self.item(P1, "2026-12-15T12:38:38Z a driver_session=8bd5c9ea-driver")
        rows, mine, total = gw.split_spend(spent, {"962df3c0"} | gw.driver_sessions([path]))
        self.assertAlmostEqual(mine, 27.0)
        self.assertAlmostEqual(total, 96.4)
        self.assertEqual([(r[0][:8], r[3]) for r in rows], [("2f2eeafd", False), ("e66819b2", False),
                                                          ("962df3c0", True), ("8bd5c9ea", True)])

    def test_the_meter_line_carries_the_batch_split_when_asked(self):
        path = self.item(P1, "2026-12-04T10:00:01Z a driver_session=s1")
        parents = {P1: (path, gw.Seen(str(self.tmp / "p1.seen")))}
        asked = []

        def attribute(drivers):
            asked.append(set(drivers))
            return 30.0, 100.0
        out = self.said(lambda: gw.batch_pass(parents, 0, liveness=lambda s: "live", lease=lambda p, f=True: "live", cost=lambda s: 5.0, here=lambda s: True,
                                              job=lambda s: None, now=1796378400, meter_minutes=10,
                                              attribute=attribute))
        self.assertEqual(out, ["METER 10:00Z 5.00 batch 30.00 others 70.00"])
        self.assertEqual(asked, [{"s1"}])

    def test_the_band_reads_the_batch_dollars_never_the_others(self):
        # The 2026-12-17 1% test reached its target before any child started:
        # the bands read the account meter, which other sessions moved.
        path = self.item(P1, "2026-12-04T10:00:01Z a driver_session=s1")
        parents = {P1: (path, gw.Seen(str(self.tmp / "p1.seen")))}
        out = self.said(lambda: gw.batch_pass(parents, 0, liveness=lambda s: "live", lease=lambda p, f=True: "live", cost=lambda s: 5.0, here=lambda s: True,
                                              job=lambda s: None, now=1796378400, meter_minutes=10,
                                              attribute=lambda d: (3.0, 500.0), bands=(20.0, 4.0)))
        self.assertEqual(out, ["METER 10:00Z 5.00 batch 3.00 others 497.00 band run"])

    def test_each_band_starts_at_its_line(self):
        # target $20, margin $4: taper from 16, target at 20, wrap at 22, hard at 24.
        got = {usd: gw.band(usd, 20.0, 4.0) for usd in (0, 15.99, 16, 19.99, 20, 21.99, 22, 23.99, 24, 90)}
        self.assertEqual(got, {0: "run", 15.99: "run", 16: "taper", 19.99: "taper", 20: "target",
                               21.99: "target", 22: "wrap", 23.99: "wrap", 24: "hard", 90: "hard"})

    def test_a_drain_runs_until_its_hard_stop(self):
        self.assertEqual([gw.band(usd, 50.0, 0.0) for usd in (0, 49.99, 50, 60)], ["run", "run", "hard", "hard"])


T0 = 1796378400  # 2026-12-04T10:00:00Z


class AwayTest(Base):
    """Drivers whose transcripts are on another box, counted from the figures they log."""
    FAR, NEXT, NEAR = "9a1b2c3d-0000", "077c62eb-0000", "aaaa1111-0000"

    def meter(self, paths, at, local=(3.0, 10.0), here=(), late=45, costs=None):
        with contextlib.suppress(FileNotFoundError):
            for p in paths:
                (self.tmp / (p + ".seen")).unlink()
        out = self.batch(paths, at=at, meter=10, since=T0, attribute=lambda d: local, bands=(20.0, 4.0),
                         here=lambda sid: sid in {h[:8] for h in here}, late=late, costs=costs)
        return next(l for l in out if l.startswith("METER"))

    def test_a_driver_with_no_transcript_here_moves_the_band(self):
        started = f"2026-12-04T10:00:01Z a driver_session={self.FAR}"
        first = "2026-12-04T10:15:00Z 9a1b2c3d spent=8.00usd"
        paths = {P1: self.item(P1, started, first)}
        self.assertEqual(self.meter(paths, T0 + 1200),
                         "METER 10:20Z 8.00 batch 11.00 others 7.00 band run | logged elsewhere 8.00")
        paths = {P1: self.item(P1, started, first, "2026-12-04T10:30:00Z 9a1b2c3d spent=17.50usd")}
        self.assertEqual(self.meter(paths, T0 + 2400),
                         "METER 10:40Z 17.50 batch 20.50 others 7.00 band target | logged elsewhere 17.50",
                         "the later figure replaces the first")

    def test_a_session_priced_here_ignores_what_it_logged(self):
        paths = {P1: self.item(P1, f"2026-12-04T10:00:01Z a driver_session={self.NEAR}",
                               "2026-12-04T10:15:00Z aaaa1111 spent=17.50usd")}
        self.assertEqual(self.meter(paths, T0 + 1200, here=[self.NEAR], costs={self.NEAR: 3.0}),
                         "METER 10:20Z 3.00 batch 3.00 others 7.00 band run")

    def test_a_relayed_driver_and_its_successor_each_count_once(self):
        log = (f"2026-12-04T10:00:01Z a driver_session={self.FAR}", "2026-12-04T10:15:00Z 9a1b2c3d spent=5.00usd",
               "2026-12-04T10:30:00Z 9a1b2c3d spent=6.00usd",
               f"2026-12-04T10:31:00Z a driver_session={self.NEXT} relayed_from=9a1b2c3d",
               "2026-12-04T13:00:00Z 077c62eb spent=4.00usd")
        away = gw.away_spend([gw.log_lines(self.item(P1, *log))], T0, T0 + 3 * 3600, here=lambda s: False)
        self.assertEqual({s: (a.usd, a.wrong) for s, a in away.items()}, {"9a1b2c3d": (6.0, ""), "077c62eb": (4.0, "")},
                         "one that ended is old by its own end, not by now")

    def test_a_missing_or_an_old_figure_is_named(self):
        paths = {P1: self.item(P1, f"2026-12-04T10:00:01Z a driver_session={self.FAR}",
                               "2026-12-04T10:15:00Z 9a1b2c3d spent=8.00usd"),
                 P2: self.item(P2, f"2026-12-04T10:00:01Z a driver_session={self.NEXT}")}
        self.assertTrue(self.meter(paths, T0 + 60 * 60).endswith(
            "| logged elsewhere 8.00, reads low: 077c62eb no figure"), "45 minutes is not yet old")
        self.assertTrue(self.meter(paths, T0 + 61 * 60).endswith(
            "| logged elsewhere 8.00, reads low: 077c62eb no figure, 9a1b2c3d 46m old"))

    def test_only_what_was_spent_inside_the_window_counts(self):
        log = gw.log_lines(self.item(P1, f"2026-12-04T09:00:01Z a driver_session={self.FAR}",
                                     "2026-12-04T09:50:00Z 9a1b2c3d spent=5.00usd",
                                     "2026-12-04T10:05:00Z 9a1b2c3d spent=7.00usd"))
        away = gw.away_spend([log], T0, T0 + 600, here=lambda s: False)["9a1b2c3d"]
        self.assertEqual((away.usd, away.total), (2.0, 7.0))
        ended = gw.log_lines(self.item(P2, f"2026-12-04T08:00:01Z a driver_session={self.NEXT}",
                                       "2026-12-04T09:00:00Z a status=done evidence=walk.md"))
        away = gw.away_spend([ended], T0, T0 + 600, here=lambda s: False)
        self.assertEqual(gw.reads_low(away), "", "a driver that ended before the window spent nothing in it")

    def test_the_budget_stop_counts_the_logged_dollars(self):
        paths = {P1: self.item(P1, f"2026-12-04T10:00:01Z a driver_session={self.FAR}",
                               f"2026-12-04T10:01:00Z a driver_session={self.NEAR}",
                               "2026-12-04T10:15:00Z 9a1b2c3d spent=60.00usd")}
        self.assertEqual(self.batch(paths, stop_usd=100, costs={self.NEAR: 40.0}, at=T0 + 1200,
                                    here=lambda sid: sid == "aaaa1111"), ["STOP budget 100.00"])

    def test_a_spent_line_does_not_hide_an_idle_driver(self):
        paths = {P1: self.item(P1, f"2026-12-04T10:00:00Z a driver_session={self.NEAR}",
                               "2026-12-04T10:30:00Z aaaa1111 spent=2.00usd")}
        self.assertEqual(self.batch(paths, jobs={self.NEAR: {"state": "working", "tempo": "idle"}}, at=T0 + 1860),
                         [f"IDLE {P1} {self.NEAR} 31m"])

    def test_the_driver_logs_on_its_step_and_once_after_the_close(self):
        def logs(at, *lines):
            made = []
            path = self.item(P1, *lines)
            self.said(lambda: gw.driver_pass(gw.Seen(self.seen_file), [], 5, None, None, None, at, parent=path,
                                             session=self.FAR, every=15, spent=lambda: made.append(1)))
            return len(made)
        mine, other = "2026-12-04T10:00:00Z 9a1b2c3d spent=1.00usd", "2026-12-04T10:14:00Z 077c62eb spent=9.00usd"
        done = "2026-12-04T10:05:00Z 9a1b2c3d status=done evidence=walk.md"
        self.assertEqual(logs(T0), 1, "none yet")
        self.assertEqual(logs(T0, other), 1, "another session's is not its own")
        self.assertEqual(logs(T0 + 899, mine, other), 0)
        self.assertEqual(logs(T0 + 900, mine, other), 1)
        self.assertEqual(logs(T0 + 360, mine, done), 1, "the last figure, whatever the step")
        self.assertEqual(logs(T0 + 9000, mine, done, "2026-12-04T10:06:00Z 9a1b2c3d spent=2.00usd"), 0)


class StuckTest(Base):
    """A driver stuck on another box: what its own box logs, and what this one prints."""
    FAR, NEXT = "9a1b2c3d-0000", "077c62eb-0000"
    START = f"2026-12-04T10:00:00Z a driver_session={FAR}"
    OPENED, OVER = "2026-12-04T10:05:00Z", "2026-12-04T10:40:00Z"

    def lines(self, *log, at, verdict="live", job=None, status=None, here=False):
        """What this box would log on a parent with that log."""
        path = self.item(P1, self.START, *log)
        return [l for _, l in gw.stuck_lines(gw.log_lines(path), T0 + at, liveness=lambda s: verdict, job=lambda s: job,
                                             status_at=lambda s: status and T0 + status, here=lambda s: here)]

    def test_a_dialog_is_logged_once_from_when_it_opened_and_once_when_it_closes(self):
        opened = f"waits=WAITING since={self.OPENED}"
        self.assertEqual(self.lines(at=400, verdict="waiting", status=300), [opened])
        logged = f"2026-12-04T10:06:40Z 9a1b2c3d {opened}"
        self.assertEqual(self.lines(logged, at=700, verdict="waiting", status=300), [], "the same wait")
        closed = f"waited=WAITING since={self.OPENED} cleared={self.OVER}"
        self.assertEqual(self.lines(logged, at=2500, verdict="live", status=2400), [closed], "when it closed, not now")
        self.assertEqual(self.lines(logged, f"2026-12-04T10:41:40Z 9a1b2c3d {closed}", at=2800, status=2400), [])
        self.assertEqual(self.lines(logged, at=2500, verdict="waiting", status=2400),
                         [closed, f"waits=WAITING since={self.OVER}"], "a second dialog is a second wait")

    def test_a_dialog_with_no_time_in_the_registry_is_still_one_wait(self):
        logged = f"2026-12-04T10:06:40Z 9a1b2c3d waits=WAITING since={self.OPENED}"
        self.assertEqual(self.lines(logged, at=700, verdict="waiting"), [])

    def test_a_relayed_driver_at_a_dialog_is_logged_beside_the_one_before_it(self):
        relay = f"2026-12-04T10:01:00Z a driver_session={self.NEXT}"
        self.assertEqual(self.lines(relay, at=400, verdict="waiting", status=300), [f"waits=WAITING since={self.OPENED}"])

    def test_a_blocked_job_logs_its_short_detail_with_no_secret_and_no_fact(self):
        job = {"state": "blocked", "updatedAt": "2026-12-04T10:05:00Z",
               "needs": "status=done? token ghp_" + "a1B2c3D4e5F6g7H8i9J0" + "k1L2m3N4o5P6q7R8 " + "word " * 40}
        self.assertEqual(self.lines(at=1800, job=job), [], "inside the idle window")
        line, = self.lines(at=2100, job=job)
        self.assertTrue(line.startswith(f"waits=BLOCKED since={self.OPENED} status done?"), line)
        self.assertNotIn("ghp_a1", line)
        self.assertLessEqual(len(line), len(f"waits=BLOCKED since={self.OPENED} ") + 60)
        logged = f"2026-12-04T10:35:00Z 9a1b2c3d {line}"
        self.assertEqual(self.lines(logged, at=2400, job=job, verdict="dead"), [], "its process gone, still blocked")
        self.assertEqual(self.lines(logged, at=2400, job={"state": "working"}),
                         [f"waited=BLOCKED since={self.OPENED} cleared={self.OVER}"])

    def test_an_idle_driver_is_idle_since_its_own_last_line(self):
        job = {"state": "working", "tempo": "idle"}
        spent = "2026-12-04T10:20:00Z 9a1b2c3d spent=1.00usd"
        idle = "waits=IDLE since=2026-12-04T10:00:00Z"
        self.assertEqual(self.lines(spent, at=1800, job=job), [idle])
        logged = f"2026-12-04T10:30:00Z 9a1b2c3d {idle}"
        self.assertEqual(self.lines(spent, logged, at=3000, job=job), [], "the wait's own line is no sign of life")

    def test_only_this_boxs_newest_working_driver_starts_a_wait_and_only_its_own_end(self):
        blocked = {"state": "blocked", "updatedAt": "2026-12-04T10:05:00Z"}
        waits = f"2026-12-04T10:06:00Z 9a1b2c3d waits=WAITING since={self.OPENED}"
        self.assertEqual(self.lines(waits, at=3000, verdict="unseen"), [], "another box's wait is not ended here")
        self.assertEqual(self.lines(at=9000, verdict="dead", job=blocked), [], "a driver long gone starts none")
        self.assertEqual(self.lines("2026-12-04T10:30:00Z 9a1b2c3d status=done evidence=w", at=9000,
                                    verdict="waiting", status=300), [])
        self.assertEqual(self.lines(waits, f"2026-12-04T10:30:00Z a driver_session={self.NEXT}", at=2400),
                         [f"waited=WAITING since={self.OPENED} cleared={self.OVER}"], "relayed: its wait is over")
        self.assertEqual(self.lines(waits, at=2400, verdict="unseen", here=True),
                         [f"waited=WAITING since={self.OPENED} cleared={self.OVER}"], "gone from the registry, but ours")

    def far(self, *log, at, **kw):
        kw = {"live": {self.FAR: "unseen", self.NEXT: "unseen"}, "here": lambda s: False, **kw}
        return self.batch({P1: self.item(P1, self.START, *log)}, at=T0 + at, **kw)

    def test_a_wait_logged_elsewhere_is_printed_once_and_so_is_its_end(self):
        waits = f"2026-12-04T10:06:00Z 9a1b2c3d waits=WAITING since={self.OPENED}"
        waited = f"2026-12-04T10:41:00Z 9a1b2c3d waited=WAITING since={self.OPENED} cleared={self.OVER}"
        self.assertEqual(self.far(waits, at=600), [f"WAITING {P1} {self.FAR} 5m elsewhere"])
        self.assertEqual(self.far(waits, at=660), [])
        self.assertEqual(self.far(waits, waited, at=2500),
                         [f"CLEARED {P1} {self.FAR} WAITING 10:05Z to 10:40Z elsewhere"])
        self.assertEqual(self.far(waits, waited, at=2560), [])

    def test_a_blocked_one_keeps_its_detail_and_a_wait_already_over_says_nothing(self):
        waits = f"2026-12-04T10:36:00Z 9a1b2c3d waits=BLOCKED since={self.OPENED} which cable?"
        self.assertEqual(self.far(waits, at=2400), [f"BLOCKED {P1} {self.FAR} 35m elsewhere which cable?"])
        (self.tmp / (P1 + ".seen")).unlink()
        waited = f"2026-12-04T10:41:00Z 9a1b2c3d waited=BLOCKED since={self.OPENED} cleared={self.OVER}"
        self.assertEqual(self.far(waits, waited, at=2500), [])

    def test_a_driver_of_this_box_is_not_told_twice(self):
        waits = f"2026-12-04T10:06:00Z 9a1b2c3d waits=WAITING since={self.OPENED}"
        self.assertEqual(self.far(waits, at=600, live={self.FAR: "waiting"}), [f"WAITING {P1} {self.FAR}"])
        (self.tmp / (P1 + ".seen")).unlink()
        self.assertEqual(self.far(waits, at=600, here=lambda s: True), [], "nor one the registry has dropped")

    def test_a_logged_wait_does_not_hide_an_idle_driver(self):
        waits = f"2026-12-04T10:20:00Z 9a1b2c3d waits=WAITING since={self.OPENED}"
        self.assertEqual(self.far(waits, at=1860, live={}, jobs={self.FAR: {"state": "working", "tempo": "idle"}}),
                         [f"IDLE {P1} {self.FAR} 31m"])


class TwoBoxTest(unittest.TestCase):
    """Two boxes, each its own home and state clone, one origin. The driver runs on
    `far`; `near`, where the batch is watched, has none of its transcripts."""
    DRIVER, BATCH = "9a1b2c3d-0000-0000-0000-000000000000", "077c62eb-2979-4277-b798-0d0fd9e9bb8d"
    CARD = f"state/global/items/{P1}.md"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for d in ("sessions", "proc", "far-home", "near-home"):
            (self.tmp / d).mkdir()
        self.env = {k: v for k, v in os.environ.items() if k not in ("WORK_ITEM_DIR", "XDG_CACHE_HOME")}
        self.env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t", TMPDIR=str(self.tmp),
                        CLAUDE_SESSIONS_DIR=str(self.tmp / "sessions"), CLAUDE_PROC_ROOT=str(self.tmp / "proc"),
                        CLAUDE_JOBS_DIR=str(self.tmp / "jobs"), XDG_STATE_HOME=str(self.tmp / "xdg"))
        self.git("init", "-q", "--bare", "-b", "main", "origin.git")
        self.git("clone", "-q", "origin.git", "far")
        card = self.tmp / "far" / self.CARD
        card.parent.mkdir(parents=True)
        self.since = time.time() - 600
        at = lambda s: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.since + s))  # noqa: E731
        card.write_text(BRIEF + f"{at(0)} 077c62eb status=ready owner=agent driver=workflow\n"
                                f"{at(1)} 077c62eb driver_session={self.DRIVER}\n")
        (self.tmp / "far" / ".gitattributes").write_text("state/global/items/*.md merge=union\n")  # the state repo's own
        for args in (("add", "."), ("commit", "-qm", "init"), ("push", "-q", "origin", "HEAD:main")):
            self.git(*args, cwd="far")
        self.git("clone", "-q", "origin.git", "near")
        self.work_item("far", self.DRIVER, "claim", P1)
        agents = self.tmp / "far-home" / ".claude" / "projects" / "p" / self.DRIVER / "subagents"
        agents.mkdir(parents=True)
        self.main = agents.parent.with_suffix(".jsonl")
        self.main.write_text(json.dumps(usage(at(60), "m1", OPUS)) + "\n")
        (agents / "agent-1.jsonl").write_text(json.dumps(usage(at(120), "m2", SONNET)) + "\n")
        self.rate = lambda m: gw.claude_costing.rates(m)["output"]
        self.usd = self.rate(OPUS) + self.rate(SONNET)

    def git(self, *args, cwd="."):
        return subprocess.run(["git", *args], cwd=self.tmp / cwd, env=self.env, check=True, capture_output=True,
                              text=True).stdout

    def run_as(self, box, sid, tool, *args):
        env = dict(self.env, HOME=str(self.tmp / f"{box}-home"), CLAUDE_STATE_REPO=str(self.tmp / box),
                   CLAUDE_CODE_SESSION_ID=sid)
        r = subprocess.run([sys.executable, str(tool), *args], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def work_item(self, box, sid, *args):
        return self.run_as(box, sid, TOOL.parent / "work-item", *args)

    def driver(self):
        return self.run_as("far", self.DRIVER, TOOL, "driver", "--session", self.DRIVER, "--parent", P1, "--once")

    def batch(self, target):
        shutil.rmtree(self.tmp / "near-home" / ".cache", ignore_errors=True)
        out = self.run_as("near", self.BATCH, TOOL, "batch", "--meter", "--once", "--since", str(self.since),
                          "--target-usd", str(target), "--margin-usd", "1", P1).splitlines()
        return next(l for l in out if l.startswith("METER"))

    def spent(self):
        return [l for l in self.git("--git-dir", "origin.git", "show", f"main:{self.CARD}").splitlines()
                if " spent=" in l]

    def test_a_driver_on_another_box_moves_the_band_here(self):
        self.assertRegex(self.batch(self.usd), r" batch 0\.00 others 0\.00 band run \| logged elsewhere 0\.00, "
                                               r"reads low: 9a1b2c3d no figure$")
        self.assertEqual(self.driver(), "", "the figure is logged, not printed")
        self.assertRegex(self.spent()[0], rf"^\S+Z 9a1b2c3d spent={self.usd:.2f}usd$",
                         "its agents included, and no machine named")
        self.batch(self.usd)  # this pass fetches; the clone never pulls
        self.assertRegex(self.batch(self.usd), rf" batch {self.usd:.2f} others 0\.00 band target "
                                               rf"\| logged elsewhere {self.usd:.2f}$")
        self.driver()
        self.assertEqual(len(self.spent()), 1, "inside the step, no second line")
        out = self.run_as("near", self.BATCH, TOOL, "spend", "--since", str(self.since), P1).splitlines()
        self.assertRegex(out[1], rf"^  9a1b2c3d  \$ +{self.usd:.2f}  fable \$ +\?  batch  logged \d\d:\d\dZ$")
        self.assertEqual(out[-1], f"batch ${self.usd:.2f} of ${self.usd:.2f} (100%) others $0.00")
        far = self.run_as("far", self.BATCH, TOOL, "spend", "--since", str(self.since), P1).splitlines()
        self.assertEqual(far[-1], out[-1], "where its transcripts are, its logged figure is not added to them")

    def test_the_close_logs_the_last_dollars(self):
        self.driver()
        self.work_item("far", self.DRIVER, "log", P1, "status=done", "evidence=o/r#1")
        with open(self.main, "a") as f:
            f.write(json.dumps(usage("2026-12-04T10:00:00Z", "m3", OPUS)) + "\n")
        self.driver()
        self.assertEqual([l.split()[2] for l in self.spent()],
                         [f"spent={self.usd:.2f}usd", f"spent={self.usd + self.rate(OPUS):.2f}usd"])

    def test_the_drivers_own_lines_still_reach_origin_beside_its_figures(self):
        self.driver()
        self.work_item("far", self.DRIVER, "log", P1, "child=1", "outcome=merged", "pr=o/r#1")
        self.git("add", "state/", cwd="far")
        self.git("commit", "-qm", "State: a Stop", cwd="far")
        self.run_as("far", self.DRIVER, TOOL.parent / "state-push")  # the Stop hook's own push
        for card in (self.git("--git-dir", "origin.git", "show", f"main:{self.CARD}"),
                     (self.tmp / "far" / self.CARD).read_text()):
            self.assertEqual((card.count(" child=1 outcome=merged"), card.count(" spent=")), (1, 1), card)

    def dialog(self, status, at):
        """The driver's row in far's registry: its status, changed at that second."""
        (self.tmp / "far-sessions").mkdir(exist_ok=True)
        (self.tmp / "proc" / "4242").mkdir(exist_ok=True)
        (self.tmp / "proc" / "4242" / "stat").write_text("4242 (claude) S " + "0 " * 18 + "777 0\n")
        (self.tmp / "far-sessions" / "4242.json").write_text(json.dumps(
            {"pid": 4242, "sessionId": self.DRIVER, "procStart": "777", "status": status, "statusUpdatedAt": at * 1000}))

    def test_a_first_dialog_on_another_box_is_printed_here_once_and_its_end(self):
        def far_job():  # the five-minute job; the driver has armed no watch
            env, self.env = self.env, dict(self.env, CLAUDE_SESSIONS_DIR=str(self.tmp / "far-sessions"))
            env.pop("CLAUDE_CODE_SESSION_ID", None)
            self.run_as("far", "", TOOL.parent / "state-push")
            self.env = env

        def near():
            self.git("fetch", "-q", "origin", cwd="near")
            out = self.run_as("near", self.BATCH, TOOL, "batch", "--once", P1).splitlines()
            return [l for l in out if l.startswith(("WAITING", "CLEARED"))]
        opened, over = int(self.since) + 120, int(self.since) + 480
        lease = self.git("--git-dir", "origin.git", "show", f"main:state/global/grind/queue/{P1}/LEASE")
        self.dialog("waiting", opened)
        far_job()
        far_job()
        card = self.git("--git-dir", "origin.git", "show", f"main:{self.CARD}")
        self.assertEqual([l.split(" ", 1)[1] for l in card.splitlines() if " waits=" in l],
                         [f"9a1b2c3d waits=WAITING since={gw.iso(opened)}"], "once per wait")
        self.assertRegex(" ".join(near()), rf"^WAITING {P1} {self.DRIVER} \d+m elsewhere$")
        self.assertEqual(near(), [])
        self.dialog("busy", over)
        far_job()
        clock = lambda t: time.strftime("%H:%MZ", time.gmtime(t))  # noqa: E731
        self.assertEqual(near(), [f"CLEARED {P1} {self.DRIVER} WAITING {clock(opened)} to {clock(over)} elsewhere"])
        self.assertEqual(near(), [])
        self.assertEqual(self.git("--git-dir", "origin.git", "show", f"main:state/global/grind/queue/{P1}/LEASE"),
                         lease, "and no lease is renewed")

    def test_a_stop_logged_here_reaches_a_driver_whose_clone_has_not_pulled(self):
        self.work_item("near", self.BATCH, "log", "--origin", P1, "stop=hard", "batch", "20.00")
        self.git("fetch", "-q", "origin", cwd="far")
        self.assertEqual(self.driver(), "STOP hard\n")
        self.assertNotIn("stop=hard", (self.tmp / "far" / self.CARD).read_text())


class RatioTest(unittest.TestCase):
    RESETS_AT = gw.when("2026-12-15T14:00Z")
    NOW = gw.when("2026-12-15T12:00Z")
    FREE = gw.when("2026-12-11T17:12Z")

    def report(self, texts, used=91, usd=1849.0, reset=None):
        self.asked = []
        return gw.ratio_report(used, self.RESETS_AT, self.NOW, texts, lambda s: self.asked.append(s) or usd, 5,
                               reset)

    def test_a_reset_a_log_holds_starts_the_window_in_each_form_logs_have_written(self):
        for text in ("- 02:00Z meter 16%, after the user's free reset 2026-12-11 ~17:12Z. Ratio $21.21 per 1%",
                     "Ratio $20.32 per 1%, measured ($1,848.91 since the 2026-12-11 17:12Z free reset / 91%)",
                     "- log: ratio=20.32 since=2026-12-11T17:12Z",
                     "2026-12-11T17:20:00Z abcd1234 reset=2026-12-11T17:12:00Z"):
            lines = self.report([text])
            self.assertEqual(self.asked, [self.FREE], text)
            self.assertEqual(lines[1], "log: ratio=20.32 since=2026-12-11T17:12Z", text)

    def test_with_no_reset_this_week_the_window_is_resets_at_less_seven_days(self):
        self.report(["after the user's free reset 2026-12-04 ~17:12Z", "reset=2026-12-15T13:00Z"])
        self.assertEqual(self.asked, [self.RESETS_AT - 7 * 86400], "last week's reset and one after now are not it")
        self.report([], reset=self.FREE)
        self.assertEqual(self.asked, [self.FREE], "--reset names one")
        self.report(["reset=2026-12-12T09:00Z"], reset=self.FREE)
        self.assertEqual(self.asked, [gw.when("2026-12-12T09:00Z")], "an older --reset this week yields to a later logged one")

    def test_a_ratio_far_off_the_recent_median_is_checked(self):
        logs = ["Ratio $21.21 per 1%", "Ratio $21.28 per 1%", "ratio=20.81 since=2026-12-08T14:00Z"]
        self.assertFalse(self.report(logs, usd=91 * 20.32)[-1].startswith("check:"))
        self.assertTrue(self.report(logs, usd=91 * 15.65)[-1].startswith("check:"))

    def test_under_the_floor_the_last_logged_ratio_stands_and_spend_is_not_read(self):
        lines = self.report(["Ratio $21.21 per 1%", "Ratio $20.32 per 1%"], used=3)
        self.assertEqual((len(lines), self.asked), (1, []))
        self.assertTrue(lines[0].startswith("noise:") and "20.32" in lines[0], lines)


class KeptTest(Base):
    def test_each_source_is_read_at_its_own_version(self):
        sha = "0123456789abcdef0123456789abcdef01234567"
        calls = []

        def gh(args):
            calls.append(args[1])
            return {"repos/o/r/issues/7": (0, "2026-12-17T01:35:26Z\n"),
                    "repos/o/r/commits?path=docs/a%2Bb.md&per_page=1": (0, sha + "\n")}.get(args[1], (1, ""))
        words, missing = gw.graded(["o/r#7", "o/r:docs/a+b.md", P2], gh, card=lambda i: "2026-12-16T09:00:00Z")
        self.assertEqual(words, ["graded=o/r#7@2026-12-17T01:35:26Z", "graded=o/r:docs/a+b.md@0123456789ab",
                                 f"graded={P2}@2026-12-16T09:00:00Z"])
        self.assertEqual(missing, [])
        self.assertEqual(gw.graded(["o/r#8", P3], gh, card=lambda i: "")[1], ["o/r#8", P3],
                         "a source gh cannot read, or a card with no log, is named, never logged blank")
        for bad in ("docs/a.md", P2 + "7a"):
            with self.assertRaises(SystemExit):
                gw.graded([bad], gh)

    def test_a_cards_version_is_its_newest_log_line_whatever_the_file_order(self):
        self.item(P2, "2026-12-04T12:00:00Z b status=ready", "2026-12-04T11:00:00Z c note=merged-in-late")
        self.assertEqual(gw.card_updated(P2, str(self.items)), "2026-12-04T12:00:00Z")
        self.assertEqual(gw.card_updated(P3, str(self.items)), "")

    def test_kept_lists_plans_not_taken_and_not_done_with_their_children(self):
        kept = "2026-12-04T09:00:00Z a kept=state/global/scoping/x/p.md built_usd=1.50usd"
        self.item(P1, kept)
        self.item(P2, "2026-12-04T08:00:00Z a kept=p2.md built_usd=2.00usd",
                  "2026-12-04T10:00:00Z b taken=log/grind.md share=40.00usd clock=none")
        self.item(P3, "2026-12-04T07:00:00Z a kept=p3.md", "2026-12-04T11:00:00Z b status=done evidence=w.md")
        for kid, lines in (("1796000004dddddddd", ("status=open estimate=10.00usd",)),
                           ("1796000005eeeeeeee", ("status=open estimate=6.50usd", "lane=gated")),
                           ("1796000006ffffffff", ("status=claimed estimate=2.00usd",))):
            self.item(kid, f"2026-12-04T10:00:01Z a parent={P1}",
                      *(f"2026-12-04T10:00:0{2 + i}Z a {w}" for i, w in enumerate(lines)))
        now = gw.utc("2026-12-04T15:00:00Z")
        self.assertEqual(gw.kept_plans(str(self.items), now),
                         [f"{P1}  built 2026-12-04T09:00Z (6h)  children 3, 1 runnable  est $18.50  built $1.50  Batch"])


class RecheckTest(Base):
    AT = "2026-12-04T10:00:00Z"  # OPEN's stamp: the card as the filing graded it
    SHA = "0123456789abcdef0123456789abcdef01234567"

    def recheck(self, gh=lambda args: (1, "")):
        return gw.recheck(P1, lambda item: gw.card_log(item, str(self.items)), gh)

    def child(self, *lines, graded=f"graded={P1}@{AT}"):
        self.item(P1, f"2026-12-04T10:00:01Z filer {graded}", *lines)

    def test_a_pr_and_a_file_are_compared_at_the_version_graded(self):
        answers = {"repos/o/r/issues/7": (0, self.AT + "\n"),
                   "repos/o/r/commits?path=a.md&per_page=1": (0, self.SHA + "\n")}
        gh = lambda args: answers.get(args[1], (1, ""))  # noqa: E731
        self.child(graded=f"graded=o/r#7@{self.AT} graded=o/r:a.md@{self.SHA[:12]}")
        self.assertEqual(self.recheck(gh), (0, ["clear"]))
        answers["repos/o/r/issues/7"] = (0, "2026-12-05T08:00:00Z\n")
        self.assertEqual(self.recheck(gh), (1, [f"moved: o/r#7 was {self.AT}, now 2026-12-05T08:00:00Z"]))
        del answers["repos/o/r/commits?path=a.md&per_page=1"]
        self.assertEqual(self.recheck(gh)[0], 1, "a move is a move whatever else is unread")
        self.assertEqual(self.recheck(gh)[1][1], "unread: o/r:a.md")

    def test_a_source_that_cannot_be_read_is_never_clear(self):
        self.child(graded=f"graded=o/r#7@{self.AT}")
        self.assertEqual(self.recheck(), (2, ["unread: o/r#7"]))
        self.child(graded=f"graded={P2}@{self.AT}")
        self.assertEqual(self.recheck(), (2, [f"unread: {P2}"]), "no such card here")
        self.item(P2)
        self.child(graded=f"graded={P2}@2026-12-04T11:00:00Z")
        self.assertEqual(self.recheck(), (2, [f"unread: {P2}"]), "a clone behind the one that graded it")
        self.item(P1)
        self.assertEqual(self.recheck(), (2, [f"unread: {P1} has no graded= line"]))

    def test_the_filings_and_the_takes_own_lines_are_no_move(self):
        self.child("2026-12-04T10:00:02Z filer estimate=10.00usd scaled=4.30usd",
                   "2026-12-04T10:00:03Z filer briefed",
                   "2026-12-04T10:00:04Z filer lane=gated",
                   f"2026-12-04T10:00:05Z filer parent={P3} model=sonnet effort=medium",
                   "2026-12-06T09:00:00Z taker status=ready")
        self.assertEqual(self.recheck(), (0, ["clear"]))

    def test_any_other_line_on_a_card_is_a_move_and_is_named(self):
        for line in ("briefed", "status=done evidence=o/r#9", "note=the user said no",
                     "owner=human-ruling", "status=ready note=half done"):
            with self.subTest(line=line):
                self.child("2026-12-06T09:00:00Z taker status=ready", f"2026-12-06T10:00:00Z other {line}")
                self.assertEqual(self.recheck(), (1, [f"moved: {P1} was {self.AT}, now 2026-12-06T10:00:00Z"]),
                                 "the line's own text stays out: logged on the parent, status=done would be a fact")

    def test_a_start_is_the_takes_on_the_child_and_a_move_on_another_card(self):
        self.item(P2, "2026-12-06T10:00:00Z w1 dispatched")
        self.child(graded=f"graded={P2}@{self.AT}")
        self.assertEqual(self.recheck(), (1, [f"moved: {P2} was {self.AT}, now 2026-12-06T10:00:00Z"]))

    def test_a_file_changed_only_by_the_plans_own_merges_is_clear(self):
        one, two, other = "a" * 40, "b" * 40, "c" * 40
        path = "repos/o/r/commits?path=a.md&per_page="
        answers = {"repos/o/r/pulls/9": (0, one + "\n"), "repos/o/r/pulls/10": (0, two + "\n")}
        gh = lambda args: answers.get(args[1], (1, ""))  # noqa: E731

        def history(*shas):
            answers[path + "1"] = (0, shas[0] + "\n")
            answers[path + "100"] = (0, "\n".join(shas) + "\n")

        def plan(*lines):
            self.item(P3, *lines)
            self.child(f"2026-12-04T10:00:05Z filer parent={P3}", graded=f"graded=o/r:a.md@{self.SHA[:12]}")

        ours = ("2026-12-06T09:00:00Z w1 child=1 pr=o/r#9", "2026-12-06T09:30:00Z d child=1 outcome=merged pr=o/r#9 ok",
                "2026-12-06T10:00:00Z w2 child=2 pr=o/r#10")
        plan(*ours)
        history(two, one, self.SHA)
        self.assertEqual(self.recheck(gh), (0, ["clear: o/r:a.md changed only by this plan's o/r#10 o/r#9"]))
        moved = (1, [f"moved: o/r:a.md was {self.SHA[:12]}, now {two[:12]}"])
        history(two, other, one, self.SHA)
        self.assertEqual(self.recheck(gh), moved, "someone else's change among the plan's")
        history(two, one)
        self.assertEqual(self.recheck(gh), moved, "the graded commit is not in the history read")
        history(two, one, self.SHA)
        answers["repos/o/r/pulls/9"] = (0, "")
        self.assertEqual(self.recheck(gh), moved, "a PR of the plan's that has not merged")
        answers["repos/o/r/pulls/9"] = (0, one + "\n")
        plan("2026-12-06T09:00:00Z w1 child=1 pr=x/y#9", "2026-12-06T10:00:00Z w2 note=see pr=o/r#10")
        self.assertEqual(self.recheck(gh), moved, "another repo's PR, and one no child opened")
        plan()
        self.assertEqual(self.recheck(gh), moved, "a plan that has opened nothing")

    def test_a_child_already_started_is_resumed_until_it_is_handed_back(self):
        start = ("2026-12-06T10:00:00Z w1 dispatched", "2026-12-06T10:00:01Z w1 status=claimed")
        gone = f"graded=o/r#7@{self.AT}"
        self.child(*start, graded=gone)
        self.assertEqual(self.recheck(), (0, ["clear: already started"]))
        self.child(*start, "2026-12-06T11:00:00Z w1 status=ready", graded=gone)
        self.assertEqual(self.recheck(), (2, ["unread: o/r#7"]), "handed back, it is taken afresh")
        self.child(*start, "2026-12-06T11:00:00Z w1 status=ready")
        self.assertEqual(self.recheck(), (0, ["clear"]), "an earlier take's lines are still a take's")

    def test_a_child_graded_again_is_held_to_the_newest_record(self):
        self.child("2026-12-05T09:00:00Z other briefed",
                   f"2026-12-05T09:00:01Z filer2 graded={P1}@2026-12-05T09:00:00Z")
        self.assertEqual(self.recheck(), (0, ["clear"]))


class PreflightTest(unittest.TestCase):
    @staticmethod
    def gh(answers):
        """A gh runner: the first answer whose key starts the call, else a failure."""
        return lambda args: next((a for k, a in answers.items() if " ".join(args).startswith(k)), (1, ""))

    def test_quota_under_the_floor_or_unread_fails(self):
        body = json.dumps({"resources": {"graphql": {"limit": 5000, "remaining": 12, "reset": 1797350160},
                                         "core": {"limit": 5000, "remaining": 4000, "reset": 1797350160}}})
        lines = gw.check_quota(1000, self.gh({"api rate_limit": (0, body)}))
        self.assertEqual([l.split()[0] for l in lines], ["FAIL", "OK"])
        self.assertEqual(gw.check_quota(1000, self.gh({}))[0].split()[0], "FAIL")

    def test_a_signing_key_github_does_not_know_fails_as_the_2026_12_12_mac_did(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pub = Path(tmp.name) / "id.pub"
        pub.write_text("ssh-ed25519 AAAAwsl me@box\n")
        gh = self.gh({"api users/someone/ssh_signing_keys": (0, json.dumps([{"key": "ssh-ed25519 AAAAwsl"}])),
                      "api user ": (0, "someone\n")})

        def cfg(key, sign="true"):
            return {"commit.gpgsign": sign, "gpg.format": "ssh", "user.signingkey": key}.get
        word = lambda key, sign="true": gw.check_signing(lambda n: cfg(key, sign)(n) or "", gh)[0].split()[0]  # noqa: E731
        self.assertEqual(word("key::ssh-ed25519 AAAAmac"), "FAIL")
        self.assertEqual(word("key::ssh-ed25519 AAAAwsl"), "OK")
        self.assertEqual(word(str(pub)), "OK")
        self.assertEqual(word("key::sk-ssh-ed25519@openssh.com AAAAwsl"), "OK", "a literal FIDO key is no path")
        self.assertEqual(word("key::ssh-ed25519 AAAAmac", sign="false"), "OK", "unsigned commits need no key")
        self.assertEqual(gw.check_signing(lambda n: cfg(str(pub))(n) or "", self.gh({}))[0].split()[0], "FAIL")

    def test_node_missing_fails_for_the_repos_that_need_it_only(self):
        gh = self.gh({"api repos/o/web/contents/package.json": (0, "")})
        lines = gw.check_node(["o/web", "o/py"], gh, which=lambda t: None)
        self.assertTrue(lines[0].startswith("FAIL") and "o/web" in lines[0] and "o/py" not in lines[0], lines)
        self.assertEqual(gw.check_node(["o/py"], gh, which=lambda t: None)[0].split()[0], "OK")
        self.assertEqual(gw.check_node(["o/web"], gh, which=lambda t: "/usr/bin/" + t)[0].split()[0], "OK")

    def test_a_live_or_unread_claim_fails_and_a_stale_one_does_not(self):
        reads = {"o/r#1": ["live\t75630ba6\tbox\t8m\thttps://github.com/o/r/pull/1"],
                 "o/r#2": ["stale\tabcd1234\tbox\t90m\thttps://github.com/o/r/pull/2"],
                 "o/r#3": ["unverified: gh failed"], "o/r#4": ["free https://github.com/o/r/pull/4"]}
        lines = gw.check_claims(list(reads), reads.get)
        self.assertEqual([(l.split()[0], l.split()[2]) for l in lines], [("FAIL", "o/r#1"), ("FAIL", "o/r#3")])
        self.assertEqual(gw.check_claims(["o/r#2", "o/r#4"], reads.get)[0].split()[0], "OK")


if __name__ == "__main__":
    unittest.main()
