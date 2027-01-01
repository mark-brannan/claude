#!/usr/bin/env python3
# Tests for driver-start. Run: python3 bin/driver-start.test.py
#
# What matters: one background session per parent, with Remote Control on and
# `/pickup <parent>` as its prompt, in --cwd; the parent's model and effort
# passed when its create line names them; `driver_session=<uuid>` logged on
# the parent; liveness is the parent's lease on origin alone: live is refused
# and nothing started, whatever a faked session registry reads; a logged driver
# whose lease lapsed or is gone gets a successor logged with relayed_from=; a
# logged driver with no lease, or a lease origin cannot give, is refused; the
# new session is claimed as itself, and a claim lost to another box stops it
# and logs nothing; the claude.ai/code link read from the session's output and printed, or said
# missing without failing; a failing `claude --bg` passes its code through.
# --relay: allowed only from the session holding the parent, however the
# driver was started; it releases the parent, starts a successor under the
# batch's name and logs it, and claims the parent back when the successor
# cannot start, or says how when that is refused. Under the memory floor
# (a faked /proc/meminfo), a start or a relay is refused with the numbers.
# --host: every `claude` call runs on the other box, a second home behind a
# fake `ssh`, and every work-item write here; each refusal starts and claims
# nothing; a session whose first turn asks for a login is stopped unclaimed.
# The running background service's log decides the login before
# `claude auth status` does.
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
  daemon) [ -n "$STUB_SERVICE" ] && printf 'pid:     77\nversion: 2\nlog:     %s\n' "$STUB_SERVICE" || echo 'not running' ;;
  agents) [ -n "$STUB_AGENTS" ] && { echo "$STUB_AGENTS"; exit 0; }
    echo '[{"id": "0000aaaa", "sessionId": "x"}, {"id": "3aa1df25", "sessionId": "3aa1df25-b265-443b-8cc2-40e2313ef52c"}]' ;;
  logs) [ -z "$STUB_NO_LINK" ] && printf '\033[1m/remote-control is active \302\267 at \033[4mhttps://claude.ai/code/session_01YKXwAD8LvCtzSVyNvDgUcb\033[0m\n' ;;
esac
exit 0
'''

# work-item stub: `show` prints $STUB_ITEM; `log` appends to $STUB_ITEM.log;
# `fold` prints holder=$STUB_HOLDER; `lease --fetch` prints $STUB_LEASE (free
# by default; $STUB_LEASE_RC makes it fail); `release` appends its verb to
# $STUB_ITEM.moves, `claim` its verb and session ($STUB_CLAIM_RC makes it fail).
WORK_ITEM = r'''#!/bin/sh
case "$1" in
  show) [ -f "$STUB_ITEM" ] || { echo "no such item" >&2; exit 1; }; cat "$STUB_ITEM" ;;
  log) shift; echo "$*" >> "$STUB_ITEM.log"; [ -z "$STUB_LOG_RC" ] || exit "$STUB_LOG_RC" ;;
  fold) echo "holder=$STUB_HOLDER"; echo "holder_stale=${STUB_HOLDER_STALE:-no}" ;;
  lease) [ "$2" = --fetch ] || exit 9
    [ -n "$STUB_LEASE_RC" ] && { echo "lease unread" >&2; exit "$STUB_LEASE_RC"; }
    echo "${STUB_LEASE:-free}" ;;
  release) echo release >> "$STUB_ITEM.moves"; exit 0 ;;
  claim) echo "claim:$CLAUDE_CODE_SESSION_ID" >> "$STUB_ITEM.moves"
    [ -n "$STUB_CLAIM_RC" ] && { echo "held elsewhere" >&2; exit "$STUB_CLAIM_RC"; }
    exit 0 ;;
esac
'''

# ssh stub: logs its arguments, one a line; $STUB_SSH_DOWN makes the box
# unreachable; else runs the command as sshd would, with the far box's home
# and a bare PATH, which its .profile (it also prints a banner) completes.
FAKE_SSH = r'''#!/bin/sh
printf '%s\n' "$@" >> "$STUB_LOG.ssh"
[ -n "$STUB_SSH_DOWN" ] && { echo "ssh: connect to host far-box port 22: Connection timed out" >&2; exit 255; }
for last; do :; done
case "$last" in *"$STUB_SSH_LOST"*) [ -n "$STUB_SSH_LOST" ] && exit 255 ;; esac
cd "$STUB_FAR" && HOME="$STUB_FAR" SHELL=/bin/sh PATH=/usr/bin:/bin exec /bin/sh -c "$last"
'''
FAR = {
    ".profile": 'PATH="$HOME/bin:$PATH"\necho "Welcome to the far box"\n',
    "bin/claude": '#!/bin/sh\nSTUB_LOG="$STUB_LOG.far" exec "$STUB_CLAUDE" "$@"\n',
    "bin/uname": '#!/bin/sh\necho "${STUB_UNAME:-Linux}"\n',
    ".claude/bin/work-item": '#!/bin/sh\n[ -z "$STUB_FAR_NO_ITEM" ] || { echo "no such item" >&2; exit 2; }\necho ok\n',
    ".claude/bin/dispatch-room": '#!/bin/sh\n[ -z "$STUB_FAR_FULL" ] && echo "room: 7 GB" && exit 0\n'
                                 'echo "no room: 1.3 GB available, under the 2.0 GB floor; not starting"; exit 1\n',
    ".claude/lib/state.py": "import os\ndef state_repo(): return os.path.expanduser('~/state')\n",
}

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
        self.assertEqual(self.calls(), ["daemon status", "auth status"])
        self.assertEqual(self.logged(), [])

    # A running service holds the login the new session gets; pid 77 is the
    # stub's, and an older service's lines are not its.
    def service(self, *auth, pid=77):
        log = self.tmp / "daemon.log"
        lines = ["daemon start --- version=2 pid=12 origin=transient", "auth: no token found, will re-check"]
        lines += ["daemon start --- version=2 pid=%d origin=transient" % pid] + ["auth: " + a for a in auth]
        log.write_text("".join("[2026-12-26T14:30:01.6Z] [supervisor] %s\n" % x for x in lines))
        return str(log)

    OUT = "no token found, will re-check keychain every 30s"
    IN = "scheduling proactive refresh in 28559s"

    def test_a_logged_out_service_is_refused_though_this_shell_is_logged_in(self):
        r = self.run_tool(PARENT, STUB_SERVICE=self.service(self.OUT))
        self.assertEqual(r.returncode, 1)
        self.assertIn("background service on this box is logged out", r.stderr)
        self.assertFalse([c for c in self.calls() if c.startswith("--bg")])
        self.assertEqual((self.logged(), self.moves()), ([], []))

    def test_a_logged_in_service_starts_though_this_shell_is_logged_out(self):
        for auth in ((self.IN,), (self.OUT, "token found via keychain re-check")):
            r = self.run_tool(PARENT, STUB_LOGGED_OUT="1", STUB_SERVICE=self.service(*auth))
            self.assertEqual(r.returncode, 0, r.stderr)

    def needs_login(self, home):
        job = home / "3aa1df25"
        job.mkdir(parents=True)
        (job / "state.json").write_text('{"state": "blocked", "needs": "login required \u2014 run /login"}')
        return str(home)

    def test_a_service_that_does_not_say_has_its_first_turn_read_before_the_claim(self):
        jobs = self.needs_login(self.tmp / "jobs")
        for auth, pid in (((), 78), (("proactive refresh failed, retrying in ~60s",), 77)):
            env = dict(STUB_SERVICE=self.service(*auth, pid=pid), STUB_LOGGED_OUT="1", STUB_NO_LINK="1")
            with self.subTest(auth):
                self.assertEqual(self.run_tool(PARENT, **env).returncode, 0)
                self.assertEqual(self.moves(), ["claim:" + UUID])
                Path(str(self.item) + ".moves").unlink()
                Path(str(self.item) + ".log").unlink()
                r = self.run_tool(PARENT, CLAUDE_JOBS_DIR=jobs, **env)
                self.assertEqual(r.returncode, 1)
                self.assertIn("is logged out, so it is stopped; nothing claimed", r.stderr)
                self.assertIn("stop 3aa1df25", self.calls())
                self.assertEqual((self.logged(), self.moves()), ([], []))

    # --host
    def on_far(self, *args, **env):
        far = self.tmp / "far home"
        if not far.exists():
            for name, text in FAR.items():
                p = far / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text)
                p.chmod(0o755)
            (far / "state").mkdir()
            ssh = self.tmp / "stubs" / "ssh"
            ssh.write_text(FAKE_SSH)
            ssh.chmod(0o755)
        self.far = far
        return subprocess.run([sys.executable, str(self.tool), "--host", "far-box", "--wait", "0", *args],
                              text=True, capture_output=True,
                              env=dict(self.env, STUB_FAR=str(far),
                                       STUB_CLAUDE=str(self.tmp / "stubs" / "claude"), **env))

    def far_calls(self, verb):
        p = Path(str(self.claude_log) + ".far")
        return [c for c in (p.read_text().splitlines() if p.exists() else []) if c.startswith(verb)]

    def test_host_starts_there_and_claims_here(self):
        self.item.write_text(ITEM % ("opus", "high"))
        r = self.on_far("--about", "it's $HOME; `x`", PARENT)
        self.assertEqual(r.returncode, 0, r.stderr)
        n = "Driver %s: it-s-home-x 2026-11-06" % PARENT
        self.assertEqual(self.far_calls("--bg"), ["--bg --remote-control %s -n %s --model opus --effort high /pickup %s"
                                                  % (n, n, PARENT)])
        self.assertEqual(self.calls(), [], "no claude call runs here")
        self.assertEqual(self.moves(), ["claim:" + UUID])
        self.assertEqual(self.logged(), ["%s driver_session=%s driver_about=it-s-home-x" % (PARENT, UUID)])
        self.assertIn("driver started: %s, session %s" % (n, UUID), r.stdout)
        self.assertIn("https://claude.ai/code/session_", r.stdout)
        self.assertNotIn("Welcome", r.stdout)
        cwd = Path(str(self.claude_log) + ".far.pwd").read_text().strip()
        self.assertEqual(cwd, str((self.far / "state").resolve()))

    def test_host_never_waits_at_a_prompt(self):
        self.on_far(PARENT)
        sent = Path(str(self.claude_log) + ".ssh").read_text().splitlines()
        self.assertIn("BatchMode=yes", sent)
        self.assertTrue(any(x.startswith("ConnectTimeout=") for x in sent))
        self.assertEqual(sent[sent.index("--") + 1], "far-box")

    def test_host_cwd_under_this_home_is_the_same_place_there(self):
        home = self.tmp / "near"
        home.mkdir()
        self.on_far(PARENT, HOME=str(home))
        (self.far / "it's here").mkdir()
        for cwd in (str(home / "it's here"), "~/it's here"):
            r = self.on_far("--cwd", cwd, PARENT, HOME=str(home))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(Path(str(self.claude_log) + ".far.pwd").read_text().splitlines()[-1],
                             str((self.far / "it's here").resolve()))
        self.assertEqual(self.on_far("--cwd", "/no/such", PARENT).returncode, 2)

    def test_host_refusals_start_and_claim_nothing(self):
        for why, env in {
            "cannot reach far-box over SSH: ssh: connect to host far-box port 22: Connection timed out":
                {"STUB_SSH_DOWN": "1"},
            "far-box cannot read work item %s: no such item" % PARENT: {"STUB_FAR_NO_ITEM": "1"},
            "far-box: no room: 1.3 GB available": {"STUB_FAR_FULL": "1"},
            "the claude CLI on far-box is logged out": {"STUB_LOGGED_OUT": "1"},
            "background service on far-box is logged out": {"STUB_SERVICE": self.service(self.OUT)},
            "its lease on origin is c0ffee00's": {"STUB_LEASE": self.LIVE},
        }.items():
            with self.subTest(why):
                r = self.on_far(PARENT, **env)
                self.assertEqual(r.returncode, 1)
                self.assertIn(why, r.stderr)
                self.assertEqual(self.far_calls("--bg"), [])
                self.assertEqual((self.logged(), self.moves()), ([], []))

    def test_a_mac_gets_the_desktop_cure(self):
        for env in ({"STUB_LOGGED_OUT": "1"}, {"STUB_SERVICE": self.service(self.OUT)}):
            r = self.on_far(PARENT, STUB_UNAME="Darwin", **env)
            self.assertIn("On that Mac's own desktop", r.stderr)
            self.assertEqual("daemon stop" in r.stderr, "STUB_SERVICE" in env, "only a running service is stopped")

    def test_host_session_that_asks_for_a_login_is_stopped_unclaimed(self):
        self.on_far(PARENT, STUB_SSH_DOWN="1")
        self.needs_login(self.far / ".claude" / "jobs")
        env = dict(STUB_SERVICE=self.service(self.IN), STUB_NO_LINK="1")
        r = self.on_far(PARENT, **env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("on far-box is logged out, so it is stopped; nothing claimed", r.stderr)
        self.assertEqual(self.far_calls("stop"), ["stop 3aa1df25"])
        self.assertEqual((self.logged(), self.moves()), ([], []))
        r = self.on_far("--relay", PARENT, STUB_HOLDER="aaaaaaaa", CLAUDE_CODE_SESSION_ID="aaaaaaaa-1", **env)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.moves(), ["release", "claim:aaaaaaaa-1"], "the old driver keeps the parent")

    def test_host_passes_a_failing_bg_code(self):
        r = self.on_far(PARENT, STUB_BG_RC="3")
        self.assertEqual(r.returncode, 3)
        self.assertEqual((self.logged(), self.moves()), ([], []))

    def test_host_lost_before_the_start_ran_says_nothing_started(self):
        r = self.on_far("--relay", PARENT, STUB_SSH_LOST="--bg", STUB_HOLDER="aaaaaaaa",
                        CLAUDE_CODE_SESSION_ID="aaaaaaaa-1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot reach far-box over SSH; nothing started", r.stderr)
        self.assertEqual(self.moves(), ["release", "claim:aaaaaaaa-1"], "the old driver keeps the parent")

    def test_a_relay_asks_the_login_once_before_it_lets_go(self):
        r = self.on_far("--relay", PARENT, STUB_HOLDER="aaaaaaaa", CLAUDE_CODE_SESSION_ID="aaaaaaaa-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.moves(), ["release", "claim:" + UUID])
        self.assertEqual(self.far_calls("auth"), ["auth status"])

    def test_host_dropped_during_the_start_says_one_may_run(self):
        r = self.on_far(PARENT, STUB_BG_RC="255")
        self.assertEqual(r.returncode, 255)
        self.assertIn("may be running there", r.stderr)
        self.assertEqual((self.logged(), self.moves()), ([], []))

    def test_an_option_is_no_ssh_name(self):
        self.on_far(PARENT, STUB_SSH_DOWN="1")
        for host in ("-oProxyCommand=touch x", "a b", "$(x)"):
            r = self.run_tool("--host=" + host, PARENT)
            self.assertEqual(r.returncode, 2)
            self.assertIn("not an ssh name", r.stderr)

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

    LIVE = "live c0ffee00 2026-11-06T10:07:00Z 3m"
    LAPSED = "lapsed c0ffee00 2026-11-06T10:07:00Z 31m"

    def test_refuses_a_parent_whose_lease_is_live(self):
        self.item.write_text(ITEM % ("-", "-") + "2026-11-06T10:07:00Z c116ad7b driver_session=%s\n" % UUID)
        r = self.run_tool(PARENT, STUB_LEASE=self.LIVE)
        self.assertEqual(r.returncode, 1)
        self.assertIn("lease on origin is c0ffee00's, renewed 3m ago: one session per yes", r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.logged(), [])

    # Liveness is the parent's lease on origin (docs/distributed-grind.md §5),
    # never this box's session registry, faked here to show it is not read.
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

    def test_a_lapsed_driver_gets_a_successor_claimed_as_itself(self):
        self.logged_driver(self.OLD)
        self.register(self.OLD, 4242)  # live here, and it makes no difference
        for lease in (self.LAPSED, "free"):
            for f in (self.claude_log, Path(str(self.item) + ".log"), Path(str(self.item) + ".moves")):
                f.unlink(missing_ok=True)
            r = self.run_tool(PARENT, STUB_LEASE=lease, STUB_HOLDER_STALE="yes")
            self.assertEqual(r.returncode, 0, r.stderr)
            n = "Driver %s: batch-x 2026-11-06 relay 1" % PARENT
            bg = [c for c in self.calls() if c.startswith("--bg")]
            self.assertEqual(bg, ["--bg --remote-control %s -n %s /pickup %s" % (n, n, PARENT)])
            self.assertEqual(self.logged(), ["%s driver_session=%s driver_about=batch-x relayed_from=c0ffee00"
                                             % (PARENT, UUID)])
            self.assertEqual(self.moves(), ["claim:" + UUID])

    def test_a_free_lease_with_a_fresh_driver_is_refused(self):
        # a parent claimed before parents were leased has no LEASE: not a lapsed one
        self.logged_driver(self.OLD)
        r = self.run_tool(PARENT, STUB_LEASE="free", STUB_HOLDER_STALE="no")
        self.assertEqual(r.returncode, 1)
        self.assertIn("no lease on origin yet to say it has lapsed", r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.logged(), [])

    # A driver that released its parent leaves no lease and no holder.
    def after_driver(self, *lines):
        self.logged_driver(self.OLD)
        with open(self.item, "a") as f:
            f.write("".join(x + "\n" for x in lines))

    CLAIMED = "2026-11-06T10:06:59Z c0ffee00 status=claimed"
    RELEASED = "2026-11-06T10:30:00Z c0ffee00 status=ready"

    def test_a_driver_that_released_gets_a_successor(self):
        self.after_driver(self.CLAIMED, self.RELEASED)
        r = self.run_tool(PARENT, STUB_LEASE="free")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.logged(), ["%s driver_session=%s driver_about=batch-x relayed_from=c0ffee00"
                                         % (PARENT, UUID)])
        self.assertEqual(self.moves(), ["claim:" + UUID])

    def test_a_release_is_ordered_by_its_time_not_its_place_in_the_file(self):
        # a union merge of two machines' appends leaves file order unsorted
        self.item.write_text(ITEM % ("-", "-") + self.RELEASED + "\n"
                             "2026-11-06T10:07:00Z c116ad7b driver_session=%s\n" % self.OLD)
        r = self.run_tool(PARENT, STUB_LEASE="free")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_holder_is_no_proof_of_release(self):
        for why, lines in {
            "claim not landed": (),
            "released before this driver was logged": ("2026-11-06T10:06:30Z c0ffee00 status=ready",),
            "another session's ready": ("2026-11-06T10:30:00Z c116ad7b status=ready",),
            "claimed again": (self.RELEASED, "2026-11-06T10:31:00Z c0ffee00 status=claimed"),
            "done since": (self.RELEASED, "2026-11-06T10:31:00Z c116ad7b status=done evidence=x"),
            "a newer driver": (self.RELEASED, "2026-11-06T10:31:00Z c116ad7b driver_session=beefbeef-1"),
        }.items():
            with self.subTest(why):
                self.after_driver(*lines)
                r = self.run_tool(PARENT, STUB_LEASE="free")
                self.assertEqual(r.returncode, 1)
                self.assertIn("one session per yes", r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.logged(), [])

    def test_a_release_does_not_override_a_holder_or_the_lease(self):
        self.after_driver(self.CLAIMED, self.RELEASED)
        for code, env in ((1, {"STUB_HOLDER": "beefbeef"}), (1, {"STUB_LEASE": self.LIVE}),
                          (2, {"STUB_LEASE_RC": "2"}), (1, {"STUB_LEASE_RC": "1"})):
            with self.subTest(env):
                r = self.run_tool(PARENT, **env)
                self.assertEqual(r.returncode, code, r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.logged(), [])

    def test_a_lapsed_driver_whose_successor_cannot_start_claims_nothing(self):
        self.logged_driver(self.OLD)
        r = self.run_tool(PARENT, STUB_LEASE=self.LAPSED, STUB_BG_RC="3")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.moves(), [])
        self.assertEqual(self.logged(), [])

    def test_a_live_lease_is_refused_whatever_this_box_reads(self):
        self.logged_driver(self.OLD)
        for status, alive in (("busy", False), ("idle", True)):  # dead here; parked here
            self.register(self.OLD, 4242, alive=alive, status=status)
            r = self.run_tool(PARENT, STUB_LEASE=self.LIVE)
            self.assertEqual(r.returncode, 1)
            self.assertIn("one session per yes", r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.logged(), [])

    def test_a_logged_driver_with_no_lease_is_refused(self):
        self.logged_driver(self.OLD)
        r = self.run_tool(PARENT, STUB_LEASE_RC="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("no lease on origin to say it has gone", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_a_lease_origin_cannot_give_is_refused(self):
        r = self.run_tool(PARENT, STUB_LEASE_RC="2")
        self.assertEqual(r.returncode, 2)
        self.assertIn("cannot read %s's lease on origin" % PARENT, r.stderr)
        self.assertEqual(self.calls(), [])

    def test_a_session_claude_agents_does_not_list_is_stopped_not_claimed_as_its_short_id(self):
        r = self.run_tool(PARENT, STUB_AGENTS="[]", DRIVER_START_ID_WAIT_SECS="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("could not be read", r.stderr)
        self.assertIn("stop 3aa1df25", self.calls())
        self.assertEqual(self.moves(), [], "never claimed as the short id")
        self.assertEqual(self.logged(), [])

    def test_a_claim_lost_to_another_box_stops_the_new_session(self):
        r = self.run_tool(PARENT, STUB_CLAIM_RC="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("claim for the new session %s was refused, so it is stopped: held elsewhere" % UUID,
                      r.stderr)
        self.assertIn("stop 3aa1df25", self.calls())
        self.assertEqual(self.logged(), [], "the loser names no driver_session")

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
        self.assertEqual(self.moves(), ["release", "claim:" + UUID])

    def test_relay_needs_no_driver_session_in_the_log(self):
        r = self.relay()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.moves(), ["release", "claim:" + UUID])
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
        self.assertEqual(self.moves(), ["release", "claim:" + UUID])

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
        self.assertEqual(self.moves(), ["release", "claim:aaaaaaaa-1111-2222"])
        self.assertEqual(self.logged(), [])

    def test_a_refused_claim_back_is_said(self):
        self.has_driver("old-1")
        r = self.relay(STUB_BG_RC="3", STUB_CLAIM_RC="1")
        self.assertEqual(r.returncode, 3)
        self.assertIn("could not claim %s back: held elsewhere; run work-item claim %s" % (PARENT, PARENT), r.stderr)


if __name__ == "__main__":
    unittest.main()
