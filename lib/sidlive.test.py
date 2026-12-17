#!/usr/bin/env python3
# Tests for sidlive.py tell. Run: python3 lib/sidlive.test.py
#
# Cost per push: about a second, a step in CI's existing Python suites job.
# Each case runs sidlive.py tell as the picker does, a subprocess, against a
# fixture registry and /proc, with the real hooks/takeover-notice.py as the
# writer, XDG_STATE_HOME in a temp dir and the claim stamp a stub.
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TOOL = HERE / "sidlive.py"
NOTICE = HERE.parent / "hooks" / "takeover-notice.py"
HOLDER = "aaaaaaaa-1111-2222-3333-444444444444"
TAKER = "bbbbbbbb-5555-6666-7777-888888888888"
LINK = "https://github.com/o/r/pull/7"

STUB = """import sys, os
open(os.path.join(os.path.dirname(__file__), "calls"), "a").write(" ".join(sys.argv[1:]) + "\\n")
"""


class TakeoverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.reg, self.proc = self.dir / "sessions", self.dir / "proc"
        self.reg.mkdir()
        self.proc.mkdir()
        self.wt = self.dir / "wt"
        (self.wt / "sub").mkdir(parents=True)
        (self.wt / ".git").write_text("gitdir: elsewhere\n")
        (self.dir / "stub.py").write_text(STUB)
        self.env = {**os.environ, "XDG_STATE_HOME": str(self.dir / "state"),
                    "CLAUDE_SESSIONS_DIR": str(self.reg), "CLAUDE_PROC_ROOT": str(self.proc),
                    "TAKEOVER_CLAIM_STAMP": str(self.dir / "stub.py"), "CLAUDE_CODE_SESSION_ID": TAKER}
        self.pid = 5000

    def tearDown(self):
        self.tmp.cleanup()

    def session(self, sid, cwd=None, status="idle", alive=True):
        """A registry entry, and a /proc entry when alive, idle ten minutes."""
        self.pid += 1
        now = int(time.time()) * 1000
        (self.reg / f"{self.pid}.json").write_text(json.dumps({
            "pid": self.pid, "sessionId": sid, "cwd": str(cwd or self.wt / "sub"), "procStart": "777",
            "status": status, "statusUpdatedAt": now - 600_000, "updatedAt": now - 600_000}))
        if alive:
            (self.proc / str(self.pid)).mkdir()
            (self.proc / str(self.pid) / "stat").write_text(
                f"{self.pid} (claude) " + " ".join(["S"] + ["0"] * 18 + ["777"] + ["0"] * 10) + "\n")

    def prompted_elsewhere(self):
        """The user has since prompted another session: an idle holder is parked."""
        (self.reg / "9999.json").write_text(json.dumps(
            {"pid": 9999, "sessionId": "cccccccc-other", "updatedAt": int(time.time()) * 1000}))

    def tell(self, *args, **env):
        return subprocess.run([sys.executable, str(TOOL), "tell", *args], capture_output=True, text=True,
                              env={**self.env, **env})

    def holder_sees(self, sid=HOLDER):
        r = subprocess.run([sys.executable, str(NOTICE)], capture_output=True, text=True, env=self.env,
                           input=json.dumps({"session_id": sid, "prompt": "go on"}))
        return json.loads(r.stdout)["systemMessage"] if r.stdout.strip() else None

    def calls(self):
        p = self.dir / "calls"
        return p.read_text().splitlines() if p.exists() else []

    def test_parked_holder_of_a_worktree_is_told_and_sees_it(self):
        self.session(HOLDER)
        self.prompted_elsewhere()
        r = self.tell(str(self.wt), "branch claude/foo")
        self.assertEqual((r.returncode, r.stdout.split()), (0, [HOLDER]), r.stderr)
        seen = self.holder_sees()
        self.assertIn("branch claude/foo", seen)
        self.assertIn("`bbbbbbbb`", seen)
        self.assertEqual(self.calls(), [], "no link, no claim moved")

    def test_a_sid8_names_the_holder(self):
        self.session(HOLDER, cwd="/elsewhere")
        self.prompted_elsewhere()
        self.assertEqual(self.tell("aaaaaaaa", "work item 1793").stdout.split(), [HOLDER])
        self.assertIn("work item 1793", self.holder_sees())

    def test_link_moves_the_card_claim(self):
        self.session(HOLDER)
        self.prompted_elsewhere()
        self.tell(str(self.wt), "branch claude/foo", LINK)
        self.assertEqual(self.calls(), [f"card-release {LINK} {HOLDER}", f"card-claim {LINK} {TAKER}"])
        self.assertIn(LINK, self.holder_sees())

    def test_only_parked_is_told(self):
        for status, alive in (("busy", True), ("waiting", True), ("idle", False)):
            with self.subTest(status=status, alive=alive):
                for f in self.reg.glob("*.json"):
                    f.unlink()
                self.session(HOLDER, status=status, alive=alive)
                self.prompted_elsewhere()
                r = self.tell(str(self.wt), "branch claude/foo")
                self.assertEqual((r.returncode, r.stdout), (0, ""))
                self.assertIsNone(self.holder_sees())

    def test_idle_with_nothing_newer_is_live_and_not_told(self):
        self.session(HOLDER)
        self.assertEqual(self.tell(str(self.wt), "branch claude/foo").stdout, "")

    def test_a_session_outside_the_worktree_is_not_its_holder(self):
        self.session(HOLDER, cwd=self.dir)
        self.prompted_elsewhere()
        self.assertEqual(self.tell(str(self.wt), "branch claude/foo").stdout, "")

    def test_the_taker_is_never_told(self):
        self.session(TAKER)
        self.prompted_elsewhere()
        self.assertEqual(self.tell(str(self.wt), "branch claude/foo").stdout, "")

    def test_a_missing_writer_tells_nobody_and_exits_0(self):
        self.session(HOLDER)
        self.prompted_elsewhere()
        r = self.tell(str(self.wt), "branch claude/foo", TAKEOVER_NOTICE=str(self.dir / "none.py"))
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, "")

    def test_usage(self):
        self.assertEqual(self.tell(str(self.wt)).returncode, 2)
        self.assertEqual(self.tell("", "branch x").returncode, 2)
        self.assertEqual(self.tell(str(self.wt), "branch x", CLAUDE_CODE_SESSION_ID="").returncode, 2)
        r = subprocess.run([sys.executable, str(TOOL)], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 2)


class VerdictCacheTest(TakeoverTest):
    """verdict() in one process: each registry file opens once, and the
    answers are state.holder_liveness's."""

    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(HERE))
        import sidlive
        import state
        self.sidlive, self.state = sidlive, state
        self.saved = {k: os.environ.get(k) for k in ("CLAUDE_SESSIONS_DIR", "CLAUDE_PROC_ROOT")}
        os.environ["CLAUDE_SESSIONS_DIR"], os.environ["CLAUDE_PROC_ROOT"] = str(self.reg), str(self.proc)
        sidlive.reread()

    def tearDown(self):
        for k, v in self.saved.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.sidlive.reread()
        super().tearDown()

    def test_each_registry_file_opens_once_per_run(self):
        ids = [f"{n:08x}-0000-0000-0000-000000000000" for n in range(6)]
        for sid in ids:
            self.session(sid)
        opened = []
        real = open

        def counting(path, *a, **k):
            if str(path).startswith(str(self.reg)):
                opened.append(str(path))
            return real(path, *a, **k)

        builtins = __import__("builtins")
        builtins.open = counting
        try:
            for sid in ids:
                self.sidlive.verdict(sid[:8])
            self.sidlive.verdict("ffffffff")
        finally:
            builtins.open = real
        self.assertEqual(len(opened), 6)
        self.assertEqual(len(set(opened)), 6)

    def test_verdicts_match_holder_liveness(self):
        self.session(HOLDER, status="busy")
        self.session("dddddddd-dead", alive=False)
        self.session("eeeeeeee-idle")
        self.prompted_elsewhere()
        for sid in (HOLDER, "dddddddd-dead", "eeeeeeee-idle", "cccccccc-other", "nobody"):
            want = self.state.holder_liveness(sid, 0, str(self.reg), str(self.proc))
            got = self.sidlive.verdicts(sid[:8]).get(sid)
            self.assertEqual(got, None if sid == "nobody" else want, sid)


class NoProcTest(TakeoverTest):
    """macOS has no /proc: the start time cannot be compared, so only a pid
    the kernel reports gone reads dead; a running one never does."""

    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(HERE))
        import state
        self.state = state

    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(HERE))
        import state
        self.state = state

    def entry(self, sid, pid):
        now = int(time.time()) * 1000
        (self.reg / f"{pid}.json").write_text(json.dumps({
            "pid": pid, "sessionId": sid, "cwd": str(self.wt), "procStart": "777",
            "status": "busy", "statusUpdatedAt": now, "updatedAt": now}))

    def test_running_pid_is_not_dead(self):
        self.entry("aaaaaaaa-live", os.getpid())
        got = self.state.holder_liveness("aaaaaaaa-live", 0, str(self.reg), str(self.dir / "no-proc"))
        self.assertEqual(got, "live")

    def test_gone_pid_is_dead(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        self.entry("bbbbbbbb-gone", p.pid)
        got = self.state.holder_liveness("bbbbbbbb-gone", 0, str(self.reg), str(self.dir / "no-proc"))
        self.assertEqual(got, "dead")

    def test_unsignalable_pid_is_not_dead(self):
        self.entry("cccccccc-root", 1)  # init: exists, EPERM when not root
        got = self.state.holder_liveness("cccccccc-root", 0, str(self.reg), str(self.dir / "no-proc"))
        self.assertNotEqual(got, "dead")


if __name__ == "__main__":
    unittest.main()
