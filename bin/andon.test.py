#!/usr/bin/env python3
# Tests for andon. Run: python3 bin/andon.test.py
#
# What matters: pull leaves the mark before any cord runs, then freezes: each
# cord's pause, then its status into a snapshot file, and no stop without
# --hard or a y; a cord that can't pause is named and runs on, and the pull exits 1;
# the stop comes after the freeze and snapshot, from --hard or a y at a
# terminal, and with no terminal it is only offered; the stop runs every
# cord's stop at once and exits 0 only when every cord confirmed; a cord that
# fails or hangs is named and the pull exits 1, the others still stopped;
# each cord's line prints as it lands, never held by a slower one; a cord
# that fails the trust check is named, never run and never skipped; a mark
# that cannot be written still lets every cord run, and its snapshot is
# printed; a second pull keeps the first mark; with no cords the mark still
# stands and pull and status exit 1, as they do for a link whose target is
# missing or a cord that cannot run; status reads the mark and each cord; reset
# clears the mark. Cords are stub scripts.
import os
import pty
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent / "andon"


class Andon(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cords = self.tmp / "cords"
        self.cords.mkdir()

    def cord(self, name, body):
        p = self.cords / name
        p.write_text(f"#!/bin/sh\necho \"$1\" >> {self.tmp}/{name}.log\n{body}\n")
        p.chmod(0o755)

    def run_(self, *args, stdin=subprocess.DEVNULL):
        env = dict(os.environ, ANDON_STATE=str(self.tmp / "state"), ANDON_CORDS=str(self.cords))
        return subprocess.run([sys.executable, str(TOOL), *args], env=env, capture_output=True, text=True, stdin=stdin)

    def log(self, name):
        return (self.tmp / f"{name}.log").read_text().split()

    def snapshot(self):
        (shot,) = (self.tmp / "state/snapshots").iterdir()
        return shot.read_text()

    def test_pull_freezes_and_snapshots_without_stopping(self):
        self.cord("printer", f'[ -e {self.tmp}/state/pulled ] && echo "$1 done, mark seen"')
        self.cord("router", 'echo "router $1"')
        r = self.run_("pull")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("printer      PAUSED   pause done, mark seen", r.stdout)
        self.assertIn("andon pull --hard", r.stdout)
        self.assertRegex(r.stdout, r"would stop for real: .*printer \(paused\)")
        self.assertIn("asks the user first", r.stdout)
        self.assertNotIn("STOPPED", r.stdout)
        self.assertEqual(self.log("router"), ["pause", "status"])
        shot = self.snapshot()
        self.assertIn("router: paused (router pause); status: router status", shot)
        self.assertIn("mark: ", shot)

    def test_a_cord_that_cannot_pause_is_named_and_runs_on(self):
        self.cord("heater", '[ "$1" = pause ] && { echo "usage: heater stop|status" >&2; exit 64; }; echo "heater at 60C"')
        self.cord("printer", "echo ok")
        r = self.run_("pull")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("heater       RUNS ON  usage: heater stop|status", r.stdout)
        self.assertIn("1 cord(s) not paused, still running: heater.", r.stdout)
        self.assertEqual(self.log("heater"), ["pause", "status"])
        self.assertIn("heater: runs on (usage: heater stop|status); status: heater at 60C", self.snapshot())

    def test_stop_comes_after_the_freeze_and_snapshot(self):
        self.cord("printer", f'[ "$1" = stop ] && ls {self.tmp}/state/snapshots; echo "$1 ok"')
        r = self.run_("pull", "--hard")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.log("printer"), ["pause", "status", "stop"])
        self.assertIn("printer      STOPPED  stop ok", r.stdout)
        self.assertLess(r.stdout.index("Snapshot:"), r.stdout.index("Hard stop: stopping"))

    def test_a_terminal_is_asked_and_its_y_stops(self):
        for answer, verbs in (("y", ["pause", "status", "stop"]), ("", ["pause", "status"])):
            (self.tmp / "printer.log").unlink(missing_ok=True)
            self.cord("printer", "echo ok")
            main, tty = pty.openpty()
            os.write(main, f"{answer}\n".encode())
            try:
                r = self.run_("pull", stdin=tty)
            finally:
                os.close(tty)
                os.close(main)
            self.assertIn("[y/N]", r.stdout)
            self.assertEqual(self.log("printer"), verbs, answer)

    def test_one_failing_cord_fails_the_pull_but_not_the_others(self):
        self.cord("a", '[ "$1" = stop ] && { echo no route; exit 1; }; echo ok')
        self.cord("b", "echo stopped")
        r = self.run_("pull", "--hard")
        self.assertEqual(r.returncode, 1)
        self.assertIn("stop them by hand", r.stdout)
        self.assertIn("stop", self.log("b"))

    def test_cords_run_in_parallel(self):
        # Each cord logs its start and end; parallel means each started before the other ended.
        for n in ("a", "b"):
            self.cord(n, f"python3 -c 'import time;print(time.time())' > {self.tmp}/{n}.start; sleep 1; python3 -c 'import time;print(time.time())' > {self.tmp}/{n}.end; echo ok")
        self.assertEqual(self.run_("pull", "--hard").returncode, 0)
        t = {f"{n}.{e}": float((self.tmp / f"{n}.{e}").read_text()) for n in "ab" for e in ("start", "end")}
        self.assertLess(t["a.start"], t["b.end"])
        self.assertLess(t["b.start"], t["a.end"])

    def test_a_cord_line_prints_as_it_lands(self):
        # "a" sorts first but is slow; its wait must not hold "b"'s line.
        self.cord("a", 'sleep 1; echo "slow $1"')
        self.cord("b", 'echo "fast $1"')
        out = self.run_("pull", "--hard").stdout
        self.assertLess(out.index("fast pause"), out.index("slow pause"), out)
        self.assertLess(out.index("fast stop"), out.index("slow stop"), out)

    def test_untrusted_cord_is_named_not_skipped(self):
        self.cord("groupw", "echo stopped")
        (self.cords / "groupw").chmod(0o775)
        self.cord("noexec", "echo stopped")
        (self.cords / "noexec").chmod(0o644)
        r = self.run_("pull", "--hard")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("groupw       RUNS ON  not run: writable by others", r.stdout)
        self.assertIn("groupw       NOT CONFIRMED  not run: writable by others", r.stdout)
        self.assertIn("noexec       NOT CONFIRMED  not run: not executable", r.stdout)
        self.assertFalse((self.tmp / "groupw.log").exists())
        self.assertFalse((self.tmp / "noexec.log").exists())

    def test_unwritable_mark_still_pulls_the_cords(self):
        self.cord("printer", "echo stopped")
        (self.tmp / "state").write_text("a file, not a directory")
        r = self.run_("pull")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("MARK NOT WRITTEN", r.stdout)
        self.assertIn("SNAPSHOT NOT WRITTEN", r.stdout)
        self.assertIn("printer: paused (stopped); status: stopped", r.stdout)
        self.assertEqual(self.log("printer"), ["pause", "status"])

    def test_unreadable_mark_still_freezes(self):
        self.cord("printer", "echo ok")
        (self.tmp / "state/pulled").mkdir(parents=True)  # stands, but reads fail
        r = self.run_("pull")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.log("printer"), ["pause", "status"])
        self.assertIn("mark: unreadable: ", self.snapshot())
        self.assertIn("PULLED unreadable: ", self.run_("status").stdout)

    def test_second_pull_keeps_the_first_mark(self):
        self.run_("pull")
        (self.tmp / "state/pulled").write_text("2000-01-01T00:00:00+0000 solace /first\n")
        self.run_("pull")
        self.assertEqual((self.tmp / "state/pulled").read_text(), "2000-01-01T00:00:00+0000 solace /first\n")

    def test_no_cords_marks_and_fails(self):
        for args in (("pull",), ("pull", "--hard"), ("status",)):
            r = self.run_(*args)
            self.assertEqual(r.returncode, 1, (args, r.stdout))
        self.assertTrue((self.tmp / "state/pulled").exists())

    def test_one_good_cord_passes(self):
        self.cord("printer", "echo ok")
        for args in (("pull",), ("pull", "--hard"), ("status",)):
            r = self.run_(*args)
            self.assertEqual(r.returncode, 0, (args, r.stdout))

    def test_a_missing_or_unrunnable_cord_fails_beside_a_good_one(self):
        def dangling(p):
            p.symlink_to(self.tmp / "gone")

        def no_interpreter(p):
            p.write_text("#!/no/such/interpreter\n")
            p.chmod(0o755)

        def failing_status(p):
            p.write_text('#!/bin/sh\n[ "$1" = status ] && exit 127\nexit 0\n')
            p.chmod(0o755)

        self.cord("good", "echo ok")
        broken = self.cords / "broken"
        for make, args in (
            (dangling, ("pull",)),
            (dangling, ("status",)),
            (no_interpreter, ("pull",)),
            (no_interpreter, ("status",)),
            (failing_status, ("status",)),
        ):
            broken.unlink(missing_ok=True)
            make(broken)
            r = self.run_(*args)
            self.assertEqual(r.returncode, 1, (make.__name__, args, r.stdout))

    def test_status_and_reset(self):
        self.cord("printer", "echo printer ready")
        self.assertIn("not pulled", self.run_().stdout)
        self.run_("pull")
        s = self.run_("status").stdout
        self.assertIn("PULLED", s)
        self.assertIn("printer ready", s)
        self.assertEqual(self.run_("reset").returncode, 0)
        self.assertFalse((self.tmp / "state/pulled").exists())

    def test_unknown_verb(self):
        self.assertEqual(self.run_("pull", "k2").returncode, 64)
        self.assertEqual(self.run_("pull", "--hard", "now").returncode, 64)


if __name__ == "__main__":
    unittest.main()
