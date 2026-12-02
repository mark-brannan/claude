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


if __name__ == "__main__":
    unittest.main()
