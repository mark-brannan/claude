#!/usr/bin/env python3
# Tests for scoping-lock. Run: python3 bin/scoping-lock.test.py
#
# What matters: a second session refuses and names the holder, on this
# machine and from another; the holder's own re-take keeps the original time,
# so it never extends the lease; check reads the clock; a lapsed lock is
# retaken by its holder or taken over by another, saying whose it was;
# release never removes another's lock. The steps share one origin and run
# in order, so they are numbered.
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SL = Path(__file__).resolve().parent / "scoping-lock"
D = "state/global/curia/q"
# lib/state.py searches these before $HOME. Where one holds a repo, a test
# with no state repo of its own would find that one, the real one.
CLOUD_REPO = any(os.path.isdir(d + "/.git") for d in
                 ("/home/user/claude_prompts_scratch", "/workspace/claude_prompts_scratch"))
LIB = str(SL.parent.parent / "lib")
# Exit 0 when another process holds the push lock (lib/lock.py), 1 when it is free.
HELD = f"import sys; sys.path.insert(0, {LIB!r}); import lock; sys.exit(0 if lock.held(sys.argv[1]) else 1)"
# Hold the lock for argv[2] seconds, saying so once held.
HOLD_FOR = (f"import sys, time; sys.path.insert(0, {LIB!r}); import lock\n"
            "with lock.locked(sys.argv[1]):\n    print('held', flush=True); time.sleep(float(sys.argv[2]))\n")


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class ScopingLockTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        S = cls.S = Path(cls.tmp.name)
        (S / "home").mkdir()
        cls.env = {**os.environ, "HOME": str(S / "home"), "GIT_CONFIG_GLOBAL": "/dev/null",
                   "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        os.environ.update(cls.env)
        git("init", "-q", "--bare", "-b", "main", "origin.git", cwd=S)
        git("clone", "-q", "origin.git", "a", cwd=S)
        (S / "a" / D).mkdir(parents=True)
        (S / "a" / D / "digest.md").write_text("record\n")
        for args in (["add", "."], ["commit", "-qm", "init"], ["push", "-q", "origin", "HEAD:main"],
                     ["branch", "-q", "-u", "origin/main"]):
            git(*args, cwd=S / "a")
        git("clone", "-q", "origin.git", "b", cwd=S)
        # c clones a copy of origin frozen before any lock, so its sync sees none.
        git("clone", "-q", "--bare", "origin.git", "stale.git", cwd=S)
        git("clone", "-q", "stale.git", "c", cwd=S)
        cls.record = str(S / "a" / D / "digest.md")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_sl(self, repo, *args, lease=None, cwd=None, exe=None, **extra):
        env = {**self.env, "CLAUDE_STATE_REPO": str(self.S / repo), **extra}
        if lease is not None:
            env["SCOPING_LOCK_STALE_SECS"] = str(lease)
        p = subprocess.run([sys.executable, exe or str(SL), *args], env=env, cwd=cwd,
                           capture_output=True, text=True)
        return p.returncode, p.stdout + p.stderr

    def lock(self):
        return (self.S / "a" / D / "LOCK").read_text()

    def test_01_read_of(self):
        rc, out = self.run_sl("a", "read-of", self.record)
        self.assertRegex(out.strip(), r"^[0-9a-f]{7,}$")
        type(self).read_at = out.strip()
        with open(self.record, "a") as f:
            f.write("edit\n")
        self.assertIn("+dirty", self.run_sl("a", "read-of", self.record)[1], "an edited record is marked")
        git("checkout", "-q", "--", f"{D}/digest.md", cwd=self.S / "a")

    def test_02_first_take(self):
        self.assertEqual("free", self.run_sl("a", "read", D)[1].strip())
        self.assertIn("taken:", self.run_sl("a", "take", D, "sid-one", self.record)[1])
        line = self.lock()
        self.assertRegex(line, rf"^sid-one [0-9T:-]+Z {re.escape(self.read_at)}\n$",
                         "one line: session, time, the record commit taken after the sync")
        shown = subprocess.run(["git", "show", f"origin/main:{D}/LOCK"], cwd=self.S / "a",
                               capture_output=True, text=True).stdout
        self.assertEqual(line, shown, "the lock reached origin")
        self.assertIn("live sid-one", self.run_sl("a", "read", D)[1])
        type(self).line = line

    def test_03_others_refuse(self):
        for repo, sid in (("a", "sid-two"), ("b", "sid-three")):
            rc, out = self.run_sl(repo, "take", D, sid, "x")
            self.assertEqual(1, rc, f"{sid} on {repo} refuses")
            self.assertIn("held: sid-one", out, "and names the holder")

    def test_04_lost_race_fails_closed(self):
        # c syncs from a copy older than the lock, then its push is rejected.
        # It must leave no unpushed lock commit, which would wedge every later push.
        c = self.S / "c"
        git("remote", "set-url", "--push", "origin", str(self.S / "origin.git"), cwd=c)
        pre = subprocess.run(["git", "rev-parse", "HEAD"], cwd=c, capture_output=True, text=True).stdout
        rc, _ = self.run_sl("c", "take", D, "sid-race", "x")
        self.assertEqual(2, rc)
        self.assertEqual(pre, subprocess.run(["git", "rev-parse", "HEAD"], cwd=c,
                                             capture_output=True, text=True).stdout)

    def test_05_own_retake_keeps_the_lease(self):
        time.sleep(1)
        rc, out = self.run_sl("a", "take", D, "sid-one", self.read_at)
        self.assertEqual(0, rc)
        self.assertIn("kept, 0m of 25m", out)
        self.assertEqual(self.line, self.lock(), "the original time stays, so the lease never extends")
        self.assertIn("read moved:", self.run_sl("a", "take", D, "sid-one", "other-read")[1])
        self.run_sl("a", "take", D, "sid-one", self.read_at)

    def test_06_check(self):
        self.assertEqual((0, "ours 0m of 25m\n"), self.run_sl("a", "check", D, "sid-one"))
        self.assertEqual((1, "held sid-one 0m\n"), self.run_sl("a", "check", D, "sid-two"))
        self.assertEqual((3, "lapsed 0m\n"), self.run_sl("a", "check", D, "sid-one", lease=0))
        self.assertIn("retaken:", self.run_sl("a", "take", D, "sid-one", self.read_at, lease=0)[1])

    def test_07_release_is_the_holders_alone(self):
        rc, _ = self.run_sl("b", "release", D, "sid-three")
        self.assertEqual(1, rc)
        self.assertTrue((self.S / "a" / D / "LOCK").is_file())

    def test_08_lapsed_lock_is_taken_over(self):
        rc, out = self.run_sl("b", "take", D, "sid-three", "x", lease=0)
        self.assertEqual(0, rc)
        self.assertIn("stale: sid-one", out, "and says whose it was")
        self.assertIn("released:", self.run_sl("b", "release", D, "sid-three")[1])
        git("pull", "-q", "--rebase", cwd=self.S / "a")
        self.assertEqual("free", self.run_sl("a", "read", D)[1].strip(), "released everywhere")

    def session(self, sid, alive):
        """A registry entry for sid in a fixture sessions dir, and a fake /proc
        that has its process only when alive."""
        reg, proc = self.S / "sessions", self.S / "proc"
        reg.mkdir(exist_ok=True)
        proc.mkdir(exist_ok=True)
        (reg / "4242.json").write_text(json.dumps({"pid": 4242, "sessionId": sid, "cwd": "/x",
                                                   "procStart": "777", "status": "idle"}))
        if not alive:
            shutil.rmtree(proc / "4242", True)
        elif not (proc / "4242").exists():
            (proc / "4242").mkdir()
            (proc / "4242" / "stat").write_text(
                "4242 (claude) " + " ".join(["S"] + ["0"] * 18 + ["777"] + ["0"] * 10) + "\n")
        return {"CLAUDE_SESSIONS_DIR": str(reg), "CLAUDE_PROC_ROOT": str(proc)}

    def test_08b_a_dead_holder_is_free_at_once(self):
        self.assertIn("taken:", self.run_sl("a", "take", D, "sid-dead-0001", self.read_at)[1])
        git("pull", "-q", "--rebase", cwd=self.S / "b")
        # alive in the registry: the lease holds, however idle
        e = self.session("sid-dead-0001", alive=True)
        rc, out = self.run_sl("b", "take", D, "sid-three", "x", **e)
        self.assertEqual((1, True), (rc, "held: sid-dead-0001" in out), "a live holder keeps the lock")
        # unknown to the registry (another machine's): the lease holds
        e = self.session("some-other-session", alive=False)
        self.assertEqual(1, self.run_sl("b", "take", D, "sid-three", "x", **e)[0])
        self.assertIn("held sid-dead-0001", self.run_sl("b", "check", D, "sid-three", **e)[1])
        # its process gone: free at once, with the lease nowhere near run out
        e = self.session("sid-dead-0001", alive=False)
        self.assertEqual((3, "free\n"), self.run_sl("b", "check", D, "sid-three", **e))
        rc, out = self.run_sl("b", "take", D, "sid-three", "x", **e)
        self.assertEqual(0, rc)
        self.assertIn("stale: sid-dead-0001", out, "and says whose it was")
        self.assertIn("released:", self.run_sl("b", "release", D, "sid-three")[1])
        git("pull", "-q", "--rebase", cwd=self.S / "a")

    def test_09_relative_invocation(self):
        rc, _ = self.run_sl("a", "take", "state/global/curia/r", "sid-rel", self.record,
                            cwd=SL.parent, exe="./scoping-lock")
        self.assertEqual(0, rc)

    def test_10_fails_closed(self):
        # A missing $CLAUDE_STATE_REPO falls through to lib/state.py's search
        # path; where a cloud path holds the real state repo, `take` would
        # lock and push there. Never run that case on such a machine.
        if not CLOUD_REPO:
            self.assertEqual(2, self.run_sl("none", "take", D, "s", "x")[0], "no state repo")
        git("remote", "set-url", "origin", str(self.S / "gone.git"), cwd=self.S / "a")
        self.assertEqual(2, self.run_sl("a", "take", D, "sid-four", "x")[0], "an unreachable origin")

    def test_11_finds_the_repo_where_state_py_does(self):
        # $HOME/src is on lib/state.py's search path, never on the old
        # private one ($CLAUDE_STATE_REPO or ~/claude_prompts_scratch only).
        if CLOUD_REPO:
            self.skipTest("a cloud path holds a state repo here; read would prove nothing")
        home = self.S / "home11"
        git("clone", "-q", str(self.S / "origin.git"), str(home / "src" / "claude_prompts_scratch"), cwd=self.S)
        env = {k: v for k, v in self.env.items() if k != "CLAUDE_STATE_REPO"}
        p = subprocess.run([sys.executable, str(SL), "read", D], env={**env, "HOME": str(home)},
                           capture_output=True, text=True)
        self.assertEqual(0, p.returncode, p.stderr)

    def test_12_a_stale_rebase_dir_costs_nothing(self):
        # A rebase killed before it began leaves rebase-merge/autostash alone:
        # `pull --rebase` refuses to start and `rebase --abort` refuses too.
        # The first take must clear it, pull again and succeed.
        S = self.S
        git("clone", "-q", "origin.git", "d", cwd=S)
        d2 = D + "-stale"
        (S / "d" / d2).mkdir(parents=True)
        (S / "d" / d2 / "digest.md").write_text("record\n")
        for args in (["add", "."], ["commit", "-qm", "stale-case"], ["push", "-q", "origin", "HEAD:main"]):
            git(*args, cwd=S / "d")
        git("clone", "-q", "origin.git", "e", cwd=S)
        # A local commit and an origin that moved make the pull a real rebase.
        git("commit", "-q", "--allow-empty", "-m", "local", cwd=S / "e")
        git("commit", "-q", "--allow-empty", "-m", "origin-ahead", cwd=S / "d")
        git("push", "-q", "origin", "HEAD:main", cwd=S / "d")
        gd = Path(subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=S / "e",
                                 capture_output=True, text=True, check=True).stdout.strip())
        (gd / "rebase-merge").mkdir()
        (gd / "rebase-merge" / "autostash").write_text(
            subprocess.run(["git", "rev-parse", "HEAD"], cwd=S / "e", capture_output=True, text=True).stdout)
        rc, out = self.run_sl("e", "take", d2, "sid-stale", str(S / "e" / d2 / "digest.md"))
        self.assertEqual(0, rc, out)
        self.assertFalse((gd / "rebase-merge").is_dir(), "the stale dir is cleared")

    def test_13_waits_on_the_push_lock(self):
        # scoping-lock runs git in the same clone as the Stop hook and session
        # start, so it takes their push lock, in the clone's git dir, first.
        S = self.S
        git("clone", "-q", "origin.git", "f", cwd=S)
        lock = S / "f" / ".git" / "claude-state-push.lock"
        holder = subprocess.Popen([sys.executable, "-c", HOLD_FOR, str(lock), "2"], stdout=subprocess.PIPE, text=True)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        t0 = time.time()
        rc, out = self.run_sl("f", "release", D, "nobody")
        holder.wait()
        self.assertGreaterEqual(time.time() - t0, 1.5, "it waited for the holder")
        self.assertIn(rc, (0, 1), out)
        self.assertEqual(subprocess.run([sys.executable, "-c", HELD, str(lock)]).returncode, 1,
                         "and released the lock after")

    def test_14_every_git_call_runs_under_one_hold(self):
        # The sync, the commit, the push and a failed push's reset all run in
        # the clone the Stop hook pulls in; none of them may fall between holds.
        S = self.S
        git("clone", "-q", "origin.git", "g", cwd=S)
        lock = S / "g" / ".git" / "claude-state-push.lock"
        calls, real = S / "g-calls", shutil.which("git")
        shim = S / "g-bin"
        shim.mkdir()
        (S / "held.py").write_text(HELD)
        (shim / "git").write_text(f'#!/bin/sh\n{sys.executable} {S / "held.py"} "{lock}" && echo "held $1" >> {calls} '
                                  f'|| echo "free $1" >> {calls}\nexec {real} "$@"\n')
        (shim / "git").chmod(0o755)
        path = f"{shim}:{os.environ['PATH']}"
        for args in (("take", "state/global/curia/one-hold", "g-sid", "read"), ("release", "state/global/curia/one-hold", "g-sid")):
            rc, out = self.run_sl("g", *args, PATH=path)
            self.assertEqual(0, rc, out)
        seen = calls.read_text().split("\n")
        self.assertIn("held push", seen, "the shim saw the push")
        self.assertEqual([c for c in seen if c.startswith("free")], [], "no git call ran outside the lock")
        self.assertEqual(subprocess.run([sys.executable, "-c", HELD, str(lock)]).returncode, 1,
                         "and the lock is released after each command")

    def test_15_a_deleted_then_untracked_file_does_not_wedge_the_pull(self):
        # The Stop hook drops a session's live metrics file and commits the
        # deletion; metrics-live.py writes it again, untracked, on the next
        # event. Until that commit is pushed, origin still tracks the path, so
        # the rebase's checkout of origin would overwrite it and git refuses.
        S = self.S
        git("clone", "-q", "origin.git", "h", cwd=S)
        git("clone", "-q", "origin.git", "i", cwd=S)
        live = "state/global/metrics/live/ab/ab12-sid.json"
        (S / "h" / live).parent.mkdir(parents=True)
        (S / "h" / live).write_text('{"turn": 1}\n')
        for args in (["add", live], ["commit", "-qm", "live file"], ["push", "-q", "origin", "HEAD:main"]):
            git(*args, cwd=S / "h")
        git("rm", "-q", live, cwd=S / "h")
        git("commit", "-qm", "stop: drop the live file", cwd=S / "h")
        (S / "h" / live).parent.mkdir(parents=True, exist_ok=True)  # git rm took the empty dir
        (S / "h" / live).write_text('{"turn": 2}\n')
        # Origin moves on, so the pull is a real rebase.
        git("pull", "-q", "--rebase", cwd=S / "i")
        git("commit", "-q", "--allow-empty", "-m", "another machine", cwd=S / "i")
        git("push", "-q", "origin", "HEAD:main", cwd=S / "i")
        rc, out = self.run_sl("h", "take", "state/global/curia/aside", "sid-aside", "read")
        self.assertEqual(0, rc, out)
        self.assertEqual('{"turn": 2}\n', (S / "h" / live).read_text(), "the writer's copy is back")
        self.assertIn(live, subprocess.run(["git", "ls-files", "--others"], cwd=S / "h",
                                           capture_output=True, text=True).stdout, "untracked, as it was")
        gd = S / "h" / ".git"
        self.assertFalse((gd / "claude-pull-aside").exists(), "nothing left aside")
        self.assertIn("released:", self.run_sl("h", "release", "state/global/curia/aside", "sid-aside")[1])
        # A killed run's leftover: dropped where the path is back on disk,
        # restored where it is still absent.
        left = gd / "claude-pull-aside" / "999"
        gone = "state/global/metrics/live/cd/cd34-sid.json"
        for f, body in ((live, '{"turn": 0}\n'), (gone, '{"turn": 9}\n')):
            (left / f).parent.mkdir(parents=True, exist_ok=True)
            (left / f).write_text(body)
        self.assertEqual(0, self.run_sl("h", "release", "state/global/curia/aside", "sid-aside")[0])
        self.assertEqual('{"turn": 2}\n', (S / "h" / live).read_text(), "the newer copy on disk wins")
        self.assertEqual('{"turn": 9}\n', (S / "h" / gone).read_text(), "an absent path gets the leftover")
        self.assertFalse((gd / "claude-pull-aside").exists(), "nothing left aside")

    def test_16_a_failed_pull_puts_the_file_back(self):
        # The same deleted-then-untracked file, but the rebase conflicts and
        # is aborted: the take fails closed and the writer's copy is back.
        S = self.S
        git("clone", "-q", "origin.git", "j", cwd=S)
        git("clone", "-q", "origin.git", "k", cwd=S)
        live, x = "state/global/metrics/live/ef/ef56-sid.json", "state/global/clash.md"
        (S / "j" / live).parent.mkdir(parents=True)
        (S / "j" / live).write_text('{"turn": 1}\n')
        for args in (["add", live], ["commit", "-qm", "live file"], ["push", "-q", "origin", "HEAD:main"]):
            git(*args, cwd=S / "j")
        git("rm", "-q", live, cwd=S / "j")
        git("commit", "-qm", "stop: drop the live file", cwd=S / "j")
        (S / "j" / x).write_text("j\n")
        git("add", x, cwd=S / "j")
        git("commit", "-qm", "j's clash", cwd=S / "j")
        (S / "j" / live).parent.mkdir(parents=True, exist_ok=True)
        (S / "j" / live).write_text('{"turn": 2}\n')
        git("pull", "-q", "--rebase", cwd=S / "k")
        (S / "k" / x).write_text("k\n")
        for args in (["add", x], ["commit", "-qm", "k's clash"], ["push", "-q", "origin", "HEAD:main"]):
            git(*args, cwd=S / "k")
        rc, out = self.run_sl("j", "take", "state/global/curia/clash", "sid-clash", "read")
        self.assertEqual((2, True), (rc, "cannot sync" in out), out)
        self.assertEqual('{"turn": 2}\n', (S / "j" / live).read_text(), "the writer's copy is back")
        self.assertIn(live, subprocess.run(["git", "ls-files", "--others"], cwd=S / "j",
                                           capture_output=True, text=True).stdout, "untracked, as it was")
        self.assertFalse((S / "j" / ".git" / "claude-pull-aside").exists(), "nothing left aside")


if __name__ == "__main__":
    unittest.main()
