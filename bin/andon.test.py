#!/usr/bin/env python3
# Tests for andon. Run: python3 bin/andon.test.py
#
# What matters: pull leaves the mark before any cord runs, runs every cord's
# stop at once, and exits 0 only when every cord confirmed; a cord that fails
# or hangs is named and the pull exits 1, the others still stopped; each
# cord's line prints as it lands, never held by a slower one; a cord
# that fails the trust check is named, never run and never skipped; a mark
# that cannot be written still lets every cord run; a second pull keeps the
# first mark; with no cords the mark still stands; status reads the mark and each cord; reset
# clears the mark. Cords are stub scripts.
import os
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

    def run_(self, *args):
        env = dict(os.environ, ANDON_STATE=str(self.tmp / "state"), ANDON_CORDS=str(self.cords))
        return subprocess.run([sys.executable, str(TOOL), *args], env=env, capture_output=True, text=True)

    def test_pull_stops_every_cord_and_marks(self):
        self.cord("printer", f'[ -e {self.tmp}/state/pulled ] && echo "stopped, mark seen"')
        self.cord("router", "echo stopped")
        r = self.run_("pull")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("mark seen", r.stdout)
        self.assertEqual((self.tmp / "router.log").read_text(), "stop\n")

    def test_one_failing_cord_fails_the_pull_but_not_the_others(self):
        self.cord("a", "echo no route; exit 1")
        self.cord("b", "echo stopped")
        r = self.run_("pull")
        self.assertEqual(r.returncode, 1)
        self.assertIn("stop them by hand", r.stdout)
        self.assertTrue((self.tmp / "b.log").exists())

    def test_cords_run_in_parallel(self):
        # Each cord logs its start and end; parallel means each started before the other ended.
        for n in ("a", "b"):
            self.cord(n, f"python3 -c 'import time;print(time.time())' > {self.tmp}/{n}.start; sleep 1; python3 -c 'import time;print(time.time())' > {self.tmp}/{n}.end; echo ok")
        self.assertEqual(self.run_("pull").returncode, 0)
        t = {f"{n}.{e}": float((self.tmp / f"{n}.{e}").read_text()) for n in "ab" for e in ("start", "end")}
        self.assertLess(t["a.start"], t["b.end"])
        self.assertLess(t["b.start"], t["a.end"])

    def test_a_cord_line_prints_as_it_lands(self):
        # "a" sorts first but is slow; its wait must not hold "b"'s line.
        self.cord("a", "sleep 1; echo slow stopped")
        self.cord("b", "echo fast stopped")
        out = self.run_("pull").stdout
        self.assertLess(out.index("fast stopped"), out.index("slow stopped"), out)

    def test_untrusted_cord_is_named_not_skipped(self):
        self.cord("groupw", "echo stopped")
        (self.cords / "groupw").chmod(0o775)
        self.cord("noexec", "echo stopped")
        (self.cords / "noexec").chmod(0o644)
        r = self.run_("pull")
        self.assertEqual(r.returncode, 1, r.stdout)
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
        self.assertTrue((self.tmp / "printer.log").exists())

    def test_second_pull_keeps_the_first_mark(self):
        self.run_("pull")
        (self.tmp / "state/pulled").write_text("2000-01-01T00:00:00+0000 solace /first\n")
        self.run_("pull")
        self.assertEqual((self.tmp / "state/pulled").read_text(), "2000-01-01T00:00:00+0000 solace /first\n")

    def test_no_cords_still_marks(self):
        self.run_("pull")
        self.assertTrue((self.tmp / "state/pulled").exists())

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


if __name__ == "__main__":
    unittest.main()
