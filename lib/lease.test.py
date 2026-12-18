#!/usr/bin/env python3
# Tests for lib/lease.py. Run: python3 lib/lease.test.py
#
# What matters: one holder per key; a re-take keeps the time unless it
# renews; renew and release are the holder's alone; a lapsed lease, and
# only a lapsed one, is taken over and says whose it was; fresh reads
# origin's tip, read the local copy; the push lock is re-entrant, so a
# caller can widen the hold; origin
# that cannot be reached raises. bin/scoping-lock.test.py covers the race,
# the push lock and the untouched clone through the CLI. The steps share
# one origin and run in order, so they are numbered.
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import lease  # noqa: E402

KEY = "state/global/grind/queue/1700000000aaaaaaaa/LEASE"


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class LeaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        S = cls.S = Path(cls.tmp.name)
        os.environ.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                          GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        git("init", "-q", "--bare", "-b", "main", "origin.git", cwd=S)
        git("clone", "-q", "origin.git", "a", cwd=S)
        (S / "a" / "README").write_text("state\n")
        for args in (["add", "."], ["commit", "-qm", "init"], ["push", "-q", "origin", "HEAD:main"]):
            git(*args, cwd=S / "a")
        git("clone", "-q", "origin.git", "b", cwd=S)
        cls.a, cls.b = S / "a", S / "b"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def on_origin(self):
        r = subprocess.run(["git", "--git-dir", str(self.S / "origin.git"), "show", f"main:{KEY}"],
                           capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None

    def test_01_take(self):
        o = lease.take(self.a, KEY, "sid-one", 1500, rest="r1")
        self.assertEqual((0, "taken", None), tuple(o))
        line = self.on_origin()
        self.assertRegex(line, r"^sid-one \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ r1\n$")
        self.assertEqual("sid-one", lease.read(self.a, KEY).holder, "read is the tracking copy")
        self.assertFalse((self.a / KEY).exists(), "nothing is written to the tree")
        type(self).line = line

    def test_02_retake_keeps_renew_moves(self):
        time.sleep(1.1)
        head = git("rev-parse", "origin/main", cwd=self.a)
        self.assertEqual("kept", lease.take(self.a, KEY, "sid-one", 1500, rest="r1").done)
        self.assertEqual(head, git("rev-parse", "origin/main", cwd=self.a), "nothing new: nothing pushed")
        self.assertEqual(self.line, self.on_origin())
        self.assertEqual("renewed", lease.take(self.a, KEY, "sid-one", 1500, rest="r1", renew=True).done)
        self.assertNotEqual(self.line, self.on_origin(), "a renewing take moves the time")

    def test_03_held_from_another_clone(self):
        o = lease.take(self.b, KEY, "sid-two", 1500)
        self.assertEqual((1, "held", "sid-one"), (o.rc, o.done, o.was.holder))
        self.assertEqual((1, "lost"), tuple(lease.renew(self.b, KEY, "sid-two"))[:2])
        self.assertEqual((1, "not ours"), tuple(lease.release(self.b, KEY, "sid-two"))[:2])
        self.assertIn("sid-one", self.on_origin(), "left in place")

    def test_04_renew_keeps_rest(self):
        time.sleep(1.1)
        before = self.on_origin()
        self.assertEqual("renewed", lease.renew(self.a, KEY, "sid-one").done)
        after = self.on_origin()
        self.assertNotEqual(before.split()[1], after.split()[1])
        self.assertEqual("r1", after.split()[2], "renew keeps the caller's rest")

    def test_05_lapsed_is_taken_over(self):
        o = lease.take(self.b, KEY, "sid-two", 0)
        self.assertEqual(("taken over", "sid-one"), (o.done, o.was.holder))
        self.assertEqual((1, "lost"), tuple(lease.renew(self.a, KEY, "sid-one"))[:2],
                         "the old holder's renew finds it lost")

    def test_06_fresh_reads_origin_read_the_tracking_copy(self):
        time.sleep(1.1)
        self.assertEqual("renewed", lease.renew(self.b, KEY, "sid-two").done)
        self.assertNotEqual(lease.read(self.a, KEY).at, lease.fresh(self.a, KEY).at,
                            "a's copy trails until it fetches")
        self.assertEqual(lease.fresh(self.a, KEY).at, lease.read(self.a, KEY).at, "and the fetch brings it")
        o = lease.take(self.a, KEY, "sid-one", 1500)
        self.assertEqual(1, o.rc, "live is held, whatever a caller knows of its session")
        o = lease.take(self.a, KEY, "sid-one", 0)
        self.assertEqual(("taken over", "sid-two"), (o.done, o.was.holder))

    def test_07_release(self):
        self.assertEqual("released", lease.release(self.a, KEY, "sid-one").done)
        self.assertIsNone(self.on_origin())
        self.assertEqual("free", lease.release(self.a, KEY, "sid-one").done)
        self.assertEqual((1, "free"), tuple(lease.renew(self.a, KEY, "sid-one"))[:2])

    def test_08_locked_is_reentrant(self):
        with lease.locked(self.a):
            self.assertEqual("taken", lease.take(self.a, KEY, "sid-one", 1500).done)
            self.assertEqual("released", lease.release(self.a, KEY, "sid-one").done)

    def test_09_unreachable_raises(self):
        git("clone", "-q", str(self.S / "origin.git"), "c", cwd=self.S)
        git("remote", "set-url", "origin", str(self.S / "gone.git"), cwd=self.S / "c")
        with self.assertRaises(lease.Unreachable):
            lease.take(self.S / "c", KEY, "sid-three", 1500)

    def test_10_parse(self):
        self.assertEqual("?", lease.parse("").holder)
        h = lease.parse("sid notatime x y")
        self.assertEqual(("sid", "x y"), (h.holder, h.rest))
        self.assertTrue(lease.lapsed(h, 1500), "an undatable line reads lapsed")
        self.assertTrue(lease.lapsed(lease.parse(""), 1500), "an empty file reads lapsed")
        self.assertTrue(lease.lapsed(lease.parse("  \n"), 1500), "a blank file reads lapsed")

    def test_11_wait_zero_does_not_queue_on_a_held_push_lock(self):
        git("clone", "-q", str(self.S / "origin.git"), "d", cwd=self.S)
        d = self.S / "d"
        code = ("import sys; sys.path.insert(0, %r); import state, time; "
                "h = state.push_lock_take(5, %r); print(h, flush=True); time.sleep(8)") % (str(Path(__file__).resolve().parent), str(d))
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual("True", p.stdout.readline().strip())
            t = time.time()
            with self.assertRaises(lease.Unreachable):
                lease.renew(d, KEY, "sid-one", wait=0)
            self.assertLess(time.time() - t, 2)
        finally:
            p.kill()
            p.wait()


if __name__ == "__main__":
    unittest.main()
