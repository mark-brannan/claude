#!/usr/bin/env python3
# Tests for driver-start. Run: python3 bin/driver-start.test.py
#
# What matters: one background session per parent, with Remote Control on and
# `/pickup <parent>` as its prompt, in --cwd; the parent's model and effort
# passed when its create line names them; `driver_session=<uuid>` logged on
# the parent; a parent whose logged driver is not dead (live, parked, or unknown
# to a faked session registry) refused, and nothing started; a dead one gets a
# successor logged with relayed_from=, unless another session holds the parent; the
# claude.ai/code link read from the session's output and printed, or said
# missing without failing; a failing `claude --bg` passes its code through.
# --relay: allowed only from the session holding the parent, however the
# driver was started; it releases the parent, starts a successor under the
# batch's name and logs it, and claims the parent back when the successor
# cannot start, or says how when that is refused. Under the memory floor
# (a faked /proc/meminfo), a start or a relay is refused with the numbers.
# `claude` and `work-item` are stubs; the tool runs from a copy beside the
# work-item stub, as it finds its own work-item.
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent / "driver-start"
PARENT = "17939595623168262a"
NAME = "Driver %s: hooks-guards-languette-batch-6-children 2026-11-06" % PARENT
UUID = "3aa1df25-b265-443b-8cc2-40e2313ef52c"

# claude stub: logs argv, and the cwd of a --bg; --bg prints what the real one prints;
# `agents --json` lists the session; `logs` prints the link, ANSI-wrapped,
# unless $STUB_NO_LINK is set; $STUB_BG_RC makes --bg fail; `auth status`
# says logged in, or logged out when $STUB_LOGGED_OUT is set.
CLAUDE = r'''#!/bin/sh
printf '%s\n' "$*" >> "$STUB_LOG"
[ "$1" = --bg ] && pwd -P >> "$STUB_LOG.pwd"
case "$1" in
  --bg)
    [ -n "$STUB_BG_RC" ] && { echo "boom" >&2; exit "$STUB_BG_RC"; }
    printf 'Starting background service\342\200\246\nbackgrounded \302\267 3aa1df25\n  claude agents             list sessions\n' ;;
  auth) [ -n "$STUB_LOGGED_OUT" ] && { echo '{"loggedIn": false, "authMethod": "none"}'; exit 1; }
    echo '{"loggedIn": true}' ;;
  agents) [ -n "$STUB_AGENTS" ] && { echo "$STUB_AGENTS"; exit 0; }
    echo '[{"id": "0000aaaa", "sessionId": "x"}, {"id": "3aa1df25", "sessionId": "3aa1df25-b265-443b-8cc2-40e2313ef52c"}]' ;;
  logs) [ -z "$STUB_NO_LINK" ] && printf '\033[1m/remote-control is active \302\267 at \033[4mhttps://claude.ai/code/session_01YKXwAD8LvCtzSVyNvDgUcb\033[0m\n' ;;
esac
exit 0
'''

# work-item stub: `show` prints $STUB_ITEM; `log` appends to $STUB_ITEM.log;
# `fold` prints holder=$STUB_HOLDER; `release` and `claim` append their verb to
# $STUB_ITEM.moves ($STUB_CLAIM_RC makes claim fail).
WORK_ITEM = r'''#!/bin/sh
case "$1" in
  show) [ -f "$STUB_ITEM" ] || { echo "no such item" >&2; exit 1; }; cat "$STUB_ITEM" ;;
  log) shift; echo "$*" >> "$STUB_ITEM.log"; [ -z "$STUB_LOG_RC" ] || exit "$STUB_LOG_RC" ;;
  fold) echo "holder=$STUB_HOLDER"; echo "holder_stale=${STUB_HOLDER_STALE:-no}" ;;
  release|claim) echo "$1" >> "$STUB_ITEM.moves"
    [ "$1" = claim ] && [ -n "$STUB_CLAIM_RC" ] && { echo "held elsewhere" >&2; exit "$STUB_CLAIM_RC"; }
    exit 0 ;;
esac
'''

ITEM = """# Drive the 2026-11-06 hooks-guards + languette batch: 6 children

## Brief
The driver brief. https://example.com/plan

## Log
2026-11-06T10:06:02Z c116ad7b status=open owner=agent repo=mark-brannan/claude parent=- model=%s effort=%s
2026-11-06T10:06:03Z c116ad7b status=ready
2026-11-06T10:06:03Z c116ad7b driver=workflow
"""

# A faked /proc/meminfo ($CLAUDE_PROC): 14 GB RAM, 4 GB swap; MemAvailable and SwapFree in kB.
GIB = 1024 * 1024
MEMINFO = ("MemTotal:       14680064 kB\nMemAvailable:   %d kB\n"
           "SwapTotal:       4194304 kB\nSwapFree:       %d kB\n")


class DriverStart(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        tools, stubs = self.tmp / "tools", self.tmp / "stubs"
        tools.mkdir()
        stubs.mkdir()
        shutil.copy(TOOL, tools / "driver-start")
        # lib/ beside the copy, so it reads this checkout's memfloor and config.json.
        (self.tmp / "lib").symlink_to(TOOL.parent.parent / "lib")
        self.proc = self.tmp / "proc"
        self.proc.mkdir()
        (self.proc / "meminfo").write_text(MEMINFO % (8 * GIB, 4 * GIB))
        (tools / "work-item").write_text(WORK_ITEM)
        (stubs / "claude").write_text(CLAUDE)
        for p in (tools / "work-item", stubs / "claude", tools / "driver-start"):
            p.chmod(0o755)
        self.tool = tools / "driver-start"
        self.cwd = self.tmp / "here"
        self.cwd.mkdir()
        self.item = self.tmp / "item.md"
        self.item.write_text(ITEM % ("-", "-"))
        self.claude_log = self.tmp / "claude.log"
        # The session registry and /proc that lib/sidlive.py reads a driver's liveness from.
        self.sessions, self.pids = self.tmp / "sessions", self.tmp / "pids"
        self.sessions.mkdir()
        self.pids.mkdir()
        self.env = dict(os.environ, PATH="%s:%s" % (stubs, os.environ["PATH"]),
                        STUB_LOG=str(self.claude_log), STUB_ITEM=str(self.item),
                        CLAUDE_PROC=str(self.proc), CLAUDE_SESSIONS_DIR=str(self.sessions),
                        CLAUDE_PROC_ROOT=str(self.pids))

    def run_tool(self, *args, **env):
        return subprocess.run([sys.executable, str(self.tool), "--cwd", str(self.cwd), "--wait", "0", *args],
                              text=True, capture_output=True, env=dict(self.env, **env))

    def calls(self):
        return self.claude_log.read_text().splitlines() if self.claude_log.exists() else []

    def logged(self):
        p = Path(str(self.item) + ".log")
        return p.read_text().splitlines() if p.exists() else []

    def test_starts_one_background_driver_with_remote_control(self):
        r = self.run_tool(PARENT)
        self.assertEqual(r.returncode, 0, r.stderr)
        bg = [c for c in self.calls() if c.startswith("--bg")]
        self.assertEqual(bg, ["--bg --remote-control %s -n %s /pickup %s" % (NAME, NAME, PARENT)])
        self.assertEqual(Path(str(self.claude_log) + ".pwd").read_text().splitlines()[0], str(self.cwd.resolve()))

    def test_logs_the_full_session_id_on_the_parent(self):
        self.run_tool(PARENT)
        self.assertEqual(self.logged(), ["%s driver_session=%s driver_about=hooks-guards-languette-batch-6-children" % (PARENT, UUID)])

    def test_prints_how_to_attach(self):
        out = self.run_tool(PARENT).stdout
        self.assertIn("driver started: %s, session %s" % (NAME, UUID), out)
        self.assertIn('Claude Desktop: the session list, "%s"' % NAME, out)
        self.assertIn("https://claude.ai/code/session_01YKXwAD8LvCtzSVyNvDgUcb\n", out)
        self.assertIn("claude attach 3aa1df25", out)

    def test_about_names_the_session(self):
        self.run_tool("--about", "Hooks-guards curia + languette", PARENT)
        bg = [c for c in self.calls() if c.startswith("--bg")][0]
        self.assertIn("-n Driver %s: hooks-guards-curia-languette 2026-11-06 /pickup" % PARENT, bg)

    def test_a_long_title_is_cut_at_a_word(self):
        self.item.write_text(ITEM.replace("hooks-guards + languette batch: 6 children",
                                          "every open issue in the signalk-noaa repo, oldest first") % ("-", "-"))
        self.run_tool(PARENT)
        bg = [c for c in self.calls() if c.startswith("--bg")][0]
        self.assertIn("-n Driver %s: every-open-issue-in-the-signalk-noaa 2026-11-06 /pickup" % PARENT, bg)

    def test_a_logged_out_cli_is_refused_and_starts_nothing(self):
        r = self.run_tool(PARENT, STUB_LOGGED_OUT="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("claude auth login", r.stderr)
        self.assertEqual(self.calls(), ["agents --json", "auth status"])
        self.assertEqual(self.logged(), [])

    def test_under_the_memory_floor_is_refused_with_the_numbers(self):
        (self.proc / "meminfo").write_text(MEMINFO % (round(1.4 * GIB), round(0.2 * GIB)))
        for args in ((PARENT,), ("--relay", PARENT)):
            r = self.run_tool(*args, STUB_HOLDER="aaaaaaaa", CLAUDE_CODE_SESSION_ID="aaaaaaaa-1")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(r.stderr, "driver-start: 1.4 GB available + 0.2 GB swap, "
                                       "under the 3.0 GB floor; not starting\n")
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.logged(), [])
        self.assertEqual(self.moves(), [])

    def test_a_missing_link_is_said_not_failed(self):
        r = self.run_tool(PARENT, STUB_NO_LINK="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("(no link yet)", r.stdout)

    def test_passes_the_parents_model_and_effort(self):
        self.item.write_text(ITEM % ("opus", "high"))
        self.run_tool(PARENT)
        bg = [c for c in self.calls() if c.startswith("--bg")][0]
        self.assertIn("--model opus --effort high /pickup", bg)

    def test_refuses_a_parent_that_has_a_driver(self):
        self.item.write_text(ITEM % ("-", "-") + "2026-11-06T10:07:00Z c116ad7b driver_session=%s\n" % UUID)
        r = self.run_tool(PARENT)
        self.assertEqual(r.returncode, 1)
        self.assertIn("one session per yes", r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.logged(), [])

    # A logged driver read as /pickup reads a claim's holder: only a dead one gets a successor.
    OLD = "c0ffee00-1111-2222-3333-444455556666"

    def register(self, sid, pid, alive=True, status="busy", updated=1000):
        (self.sessions / ("%d.json" % pid)).write_text(json.dumps(
            {"pid": pid, "sessionId": sid, "procStart": "777", "status": status,
             "statusUpdatedAt": updated, "updatedAt": updated}))
        if alive:
            (self.pids / str(pid)).mkdir()
            (self.pids / str(pid) / "stat").write_text("%d (claude) S %s 777 0\n" % (pid, " ".join(["0"] * 18)))

    def logged_driver(self, sid):
        self.item.write_text(ITEM % ("-", "-") + "2026-11-06T10:07:00Z c116ad7b driver_session=%s "
                             "driver_about=batch-x\n" % sid)

    def test_a_dead_driver_gets_a_successor(self):
        self.logged_driver(self.OLD)
        self.register(self.OLD, 4242, alive=False)
        r = self.run_tool(PARENT, STUB_HOLDER="c0ffee00", STUB_HOLDER_STALE="yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        n = "Driver %s: batch-x 2026-11-06 relay 1" % PARENT
        bg = [c for c in self.calls() if c.startswith("--bg")]
        self.assertEqual(bg, ["--bg --remote-control %s -n %s /pickup %s" % (n, n, PARENT)])
        self.assertEqual(self.logged(), ["%s driver_session=%s driver_about=batch-x relayed_from=c0ffee00"
                                         % (PARENT, UUID)])
        self.assertEqual(self.moves(), [])

    def test_a_dead_driver_whose_successor_cannot_start_claims_nothing(self):
        self.logged_driver(self.OLD)
        self.register(self.OLD, 4242, alive=False)
        r = self.run_tool(PARENT, STUB_BG_RC="3")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.moves(), [])
        self.assertEqual(self.logged(), [])

    def assert_refused(self, r, verdict):
        self.assertEqual(r.returncode, 1)
        self.assertIn("session %s, %s: one session per yes" % (self.OLD, verdict), r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.logged(), [])

    def test_a_live_driver_is_refused(self):
        self.logged_driver(self.OLD)
        self.register(self.OLD, 4242)
        self.assert_refused(self.run_tool(PARENT), "live")

    def listed(self, sid, name):
        return json.dumps([{"id": sid[:8], "sessionId": sid, "name": name, "state": "working"}])

    def test_a_named_driver_the_log_does_not_know_is_refused(self):
        # 2026-12-12: a first start cut off before driver_session= landed; the second made two.
        self.register(self.OLD, 4242)
        r = self.run_tool(PARENT, STUB_AGENTS=self.listed(self.OLD, "Driver %s: batch-x 2026-11-06" % PARENT))
        self.assertEqual(r.returncode, 1)
        self.assertIn("already has a running driver session, %s" % self.OLD, r.stderr)
        self.assertEqual([c for c in self.calls() if c.startswith("--bg")], [])
        self.assertEqual(self.logged(), [])

    def test_a_dead_or_other_named_session_does_not_refuse(self):
        self.register(self.OLD, 4242, alive=False)
        r = self.run_tool(PARENT, STUB_AGENTS=self.listed(self.OLD, "Driver %s: batch-x" % PARENT))
        self.assertEqual(r.returncode, 0, r.stderr)
        other = "Driver %sff: batch-y" % PARENT
        r = self.run_tool(PARENT, STUB_AGENTS=self.listed(self.OLD, other))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_parked_driver_is_refused(self):
        # Idle while the user prompts elsewhere is how a driver waits on its workflow.
        self.logged_driver(self.OLD)
        self.register(self.OLD, 4242, status="idle", updated=1000)
        self.register("other-session", 5151, updated=2000)
        self.assert_refused(self.run_tool(PARENT), "parked")

    def test_a_driver_this_box_does_not_know_is_refused(self):
        self.logged_driver(self.OLD)
        self.assert_refused(self.run_tool(PARENT), "not known on this box")

    def test_a_waiting_driver_is_refused(self):
        # A permission prompt: alive, and never free to replace.
        self.logged_driver(self.OLD)
        self.register(self.OLD, 4242, status="waiting")
        self.assert_refused(self.run_tool(PARENT), "waiting")

    def test_a_dead_driver_is_not_replaced_while_another_session_holds_the_parent(self):
        self.logged_driver(self.OLD)
        self.register(self.OLD, 4242, alive=False)
        r = self.run_tool(PARENT, STUB_HOLDER="bbbbbbbb")
        self.assertEqual(r.returncode, 1)
        self.assertIn("session bbbbbbbb holds the parent", r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.logged(), [])

    def test_refuses_an_unreadable_parent(self):
        self.item.unlink()
        r = self.run_tool(PARENT)
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot read work item", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_bad_id_is_usage(self):
        r = self.run_tool("not an id")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.calls(), [])

    def test_a_failing_bg_passes_its_code_and_logs_nothing(self):
        r = self.run_tool(PARENT, STUB_BG_RC="3")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.logged(), [])

    def test_an_unlogged_driver_still_prints_attach_and_exits_1(self):
        r = self.run_tool(PARENT, STUB_LOG_RC="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("claude attach 3aa1df25", r.stdout)
        self.assertIn("driver_session not logged", r.stderr)

    # --relay: the session holding the parent hands the batch on.
    def has_driver(self, *sessions):
        # Every line after the first is a relay, as driver-start logs one.
        extra = "".join("2026-11-06T10:07:0%dZ c116ad7b driver_session=%s driver_about=batch-x%s\n"
                        % (i, x, " relayed_from=c116ad7b" if i else "")
                        for i, x in enumerate(sessions))
        self.item.write_text(ITEM % ("-", "-") + extra)

    def moves(self):
        p = Path(str(self.item) + ".moves")
        return p.read_text().split() if p.exists() else []

    def relay(self, holder="aaaaaaaa", me="aaaaaaaa-1111-2222", **env):
        return self.run_tool("--relay", PARENT, STUB_HOLDER=holder, CLAUDE_CODE_SESSION_ID=me, **env)

    def test_a_logged_out_relay_keeps_the_parent(self):
        self.has_driver("old-1", "old-2")
        r = self.relay(STUB_LOGGED_OUT="1")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.moves(), [])

    def test_relay_from_the_holder_starts_a_successor_under_the_batch_name(self):
        self.has_driver("old-1", "old-2")
        r = self.relay()
        self.assertEqual(r.returncode, 0, r.stderr)
        n = "Driver %s: batch-x 2026-11-06 relay 2" % PARENT
        bg = [c for c in self.calls() if c.startswith("--bg")]
        self.assertEqual(bg, ["--bg --remote-control %s -n %s /pickup %s" % (n, n, PARENT)])
        self.assertEqual(self.logged(), ["%s driver_session=%s driver_about=batch-x relayed_from=aaaaaaaa"
                                         % (PARENT, UUID)])
        self.assertEqual(self.moves(), ["release"])

    def test_relay_needs_no_driver_session_in_the_log(self):
        r = self.relay()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.moves(), ["release"])
        self.assertTrue(any(" relay 1 " in c for c in self.calls() if c.startswith("--bg")), self.calls())

    def test_memory_pressure_refuses_a_start_but_not_a_relay(self):
        (self.proc / "pressure").mkdir()
        (self.proc / "pressure" / "memory").write_text(
            "some avg10=60.00 avg60=55.00 avg300=20.00 total=1\nfull avg10=50.00 avg60=45.00 avg300=15.00 total=1\n")
        r = self.run_tool(PARENT)
        self.assertEqual(r.returncode, 1)
        self.assertIn("memory pressure 45% full avg60, at or over", r.stderr)
        self.assertEqual(self.calls(), [])
        r = self.relay()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.moves(), ["release"])

    def test_relay_from_a_non_holder_is_refused(self):
        self.has_driver("old-1")
        for me in ("", "bbbbbbbb-1111", "stranger"):
            r = self.relay(me=me)
            self.assertEqual(r.returncode, 1)
            self.assertIn("may relay", r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.moves(), [])

    def test_a_relay_that_cannot_start_takes_the_parent_back(self):
        self.has_driver("old-1")
        r = self.relay(STUB_BG_RC="3")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.moves(), ["release", "claim"])
        self.assertEqual(self.logged(), [])

    def test_a_refused_claim_back_is_said(self):
        self.has_driver("old-1")
        r = self.relay(STUB_BG_RC="3", STUB_CLAIM_RC="1")
        self.assertEqual(r.returncode, 3)
        self.assertIn("could not claim %s back: held elsewhere; run work-item claim %s" % (PARENT, PARENT), r.stderr)


if __name__ == "__main__":
    unittest.main()
