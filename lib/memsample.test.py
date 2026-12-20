#!/usr/bin/env python3
# Tests for memsample. Run: python3 lib/memsample.test.py
#
# What matters: a room check's reading becomes one line with its verdict and
# the largest apps; Chrome and its helpers count as one app; a full file is
# set aside, one old copy kept; switched off, or unable to write, nothing is
# written and nothing raises; a fixture's reading is never recorded.
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import memfloor  # noqa: E402
import memsample  # noqa: E402

PAGE = 16384
PER_GB = 1024 ** 3 // PAGE
COUNTERS = {"vm.pagesize": PAGE, "vm.page_free_count": PER_GB // 2, "vm.page_pageable_external_count": 2 * PER_GB,
            "vm.page_purgeable_count": 0, "kern.memorystatus_vm_pressure_level": 2}
WHY = ["memory pressure warning, at or over the warning ceiling"]


class MemSampleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "state" / "samples.jsonl")
        for target, value in (("top_apps", [["Google Chrome", 5.2], ["Claude", 3.6]]),
                              ("unread", {"compressed_gb": 4.1, "swap_used_gb": 0.0})):
            patch = mock.patch.object(memsample, target, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ, {"CLAUDE_MEM_SAMPLES": self.path})
        env.start()
        self.addCleanup(env.stop)

    def rows(self, path=None):
        return [json.loads(ln) for ln in Path(path or self.path).read_text().splitlines()]

    def test_a_refusal_is_one_line_with_the_reading_and_the_largest_apps(self):
        memsample.record(COUNTERS, (3.9, 2.0, 1.0), 8, WHY)
        (row,) = self.rows()
        self.assertEqual(row["t"][-1], "Z")
        del row["t"]
        self.assertEqual(row, {
            "room": False, "why": WHY, "avail_gb": 2.5, "free_gb": 0.5, "cache_gb": 2.0, "purgeable_gb": 0.0,
            "pressure": 2, "compressed_gb": 4.1, "swap_used_gb": 0.0, "load1": 3.9, "cores": 8,
            "top": [["Google Chrome", 5.2], ["Claude", 3.6]]})

    def test_room_is_recorded_too_and_what_did_not_read_is_left_out(self):
        row = memsample.record({"vm.pagesize": PAGE}, None, 8, [])
        self.assertTrue(row["room"])
        for key in ("avail_gb", "pressure", "load1"):
            self.assertNotIn(key, row)
        self.assertEqual(len(self.rows()), 1)

    def test_an_app_is_its_outermost_bundle_else_the_program(self):
        helper = ("/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Framework.framework/"
                  "Helpers/Google Chrome Helper (Renderer).app/Contents/MacOS/Google Chrome Helper (Renderer)")
        self.assertEqual(memsample.app_name(helper), "Google Chrome")
        self.assertEqual(memsample.app_name("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                         "Google Chrome")
        self.assertEqual(memsample.app_name("/usr/libexec/siriactionsd"), "siriactionsd")

    def test_a_full_file_is_set_aside_and_one_old_copy_kept(self):
        with mock.patch.object(memsample, "MAX_BYTES", 10):
            for _ in range(3):
                memsample.record(COUNTERS, (1.0, 1.0, 1.0), 8, [])
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(len(self.rows(self.path + ".1")), 1)

    def test_switched_off_or_unwritable_writes_nothing_and_raises_nothing(self):
        with mock.patch.dict(os.environ, {"CLAUDE_MEM_SAMPLES": ""}):
            self.assertIsNone(memsample.record(COUNTERS, None, 8, []))
        blocker = Path(self.tmp.name) / "file"
        blocker.write_text("x")
        with mock.patch.dict(os.environ, {"CLAUDE_MEM_SAMPLES": str(blocker / "samples.jsonl")}):
            self.assertIsNone(memsample.record(COUNTERS, None, 8, []))
        with mock.patch.object(memsample, "top_apps", side_effect=OSError("no libproc")):
            self.assertIsNone(memsample.record(COUNTERS, None, 8, []))
        self.assertFalse(os.path.exists(self.path))

    def test_the_room_check_records_this_machines_reading_never_a_fixtures(self):
        fixture = Path(self.tmp.name) / "mac"
        fixture.mkdir()
        (fixture / "sysctl").write_text("".join("%s: %d\n" % kv for kv in COUNTERS.items()))
        (fixture / "loadavg").write_text("0.10 0.10 0.10 1/100 1\n")
        memfloor.dispatch_room(str(fixture), cores=8, record=True)
        self.assertFalse(os.path.exists(self.path))
        with mock.patch.object(memfloor, "mac_counters", return_value=dict(COUNTERS)), \
                mock.patch.object(memfloor, "proc_dir", return_value="/proc"), \
                mock.patch.object(memfloor, "loadavg", return_value=(0.1, 0.1, 0.1)):
            memfloor.dispatch_room(cores=8)
            self.assertFalse(os.path.exists(self.path), "the default, the gate's, writes nothing")
            room, _ = memfloor.dispatch_room(cores=8, record=True)
        (row,) = self.rows()
        self.assertEqual(row["room"], room)

    @unittest.skipUnless(sys.platform == "darwin", "reads this Mac's own processes")
    def test_this_mac_names_its_largest_apps(self):
        mock.patch.stopall()
        apps = memsample.top_apps()
        self.assertTrue(apps and all(isinstance(n, str) and g >= 0 for n, g in apps), apps)
        self.assertEqual(apps, sorted(apps, key=lambda a: -a[1]))
        self.assertIn("compressed_gb", memsample.unread())


if __name__ == "__main__":
    unittest.main()
