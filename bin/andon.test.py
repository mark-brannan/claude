#!/usr/bin/env python3
# Tests for andon. Run: python3 bin/andon.test.py
#
# What matters: pull leaves the mark before any cord runs, runs every cord's
# stop at once, and exits 0 only when every cord confirmed; a cord that fails
# or hangs is named and the pull exits 1, the others still stopped; with no
# cords the mark still stands; status reads the mark and each cord; reset
# clears the mark. Cords are stub scripts.
import os
import subprocess
import sys
import tempfile
import time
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
        self.cord("a", "sleep 1; echo ok")
        self.cord("b", "sleep 1; echo ok")
        t = time.monotonic()
        self.assertEqual(self.run_("pull").returncode, 0)
        self.assertLess(time.monotonic() - t, 1.8)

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
