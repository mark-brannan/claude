#!/usr/bin/env python3
# Tests for dispatch-room and memfloor.dispatch_room. Run: python3 bin/dispatch-room.test.py
#
# What matters: available RAM under the floor, memory pressure (PSI full
# avg60) at or over its ceiling, or the 5-minute load per core at or over its
# ceiling, is no room (exit 1) with the numbers; under every limit is room
# (exit 0); swap never counts as room; the 1-minute load is never read on
# Linux; a Mac (a `sysctl` file in the faked /proc) is read from the kernel's
# counters against limits.dispatch.mac, the 1-minute load included; what cannot be read, or
# has no limit in config, refuses nothing and says so; the limits are read
# from config.json's limits.dispatch; --wait asks again until there is room
# and gives up at its timeout with the no-room line. $CLAUDE_PROC points at a
# faked /proc.
import importlib.machinery
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import config  # noqa: E402
import memfloor  # noqa: E402

GIB = 1024 * 1024  # kB
TOOL = os.path.join(HERE, "dispatch-room")


def fake_proc(root, avail_gb, load5, swapfree_gb=8, full60=1.0, load1=0.5):
    root = Path(root)
    (root / "pressure").mkdir(parents=True, exist_ok=True)
    (root / "meminfo").write_text(
        "MemTotal:       %8d kB\nMemAvailable:   %8d kB\nSwapTotal:      %8d kB\nSwapFree:       %8d kB\n"
        % (14 * GIB, round(avail_gb * GIB), 16 * GIB, round(swapfree_gb * GIB)))
    if load5 is not None:
        (root / "loadavg").write_text("%.2f %.2f 0.80 3/2105 2189162\n" % (load1, load5))
    if full60 is not None:
        (root / "pressure" / "memory").write_text(
            "some avg10=9.00 avg60=%.2f avg300=3.02 total=91234567\n"
            "full avg10=7.00 avg60=%.2f avg300=1.10 total=41234567\n" % (full60 + 2, full60))
    return str(root)


def fake_mac(root, avail_gb, level=1, load1=4.9, load5=20.88):
    """A Mac's counters as sysctl(8) prints them, avail_gb split over its three kinds of page."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    pages = round(avail_gb * 65536)  # 16 KiB pages in a GiB
    (root / "sysctl").write_text(
        "vm.pagesize: 16384\nvm.page_free_count: 9858\nvm.page_purgeable_count: 2480\n"
        "vm.page_pageable_external_count: %d\nkern.memorystatus_vm_pressure_level: %d\n"
        % (pages - 9858 - 2480, level))
    (root / "loadavg").write_text("%.2f %.2f 50.14 1/1 1\n" % (load1, load5))
    return str(root)


class DispatchRoomTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def limits(self, floor, psi, ceiling):
        vals = {"limits.dispatch.mem_available_floor_gb": floor, "limits.dispatch.psi_full_avg60_ceiling": psi,
                "limits.dispatch.load5_per_core_ceiling": ceiling}

        def get(key, *a, **k):
            if vals.get(key) is None:
                raise config.ConfigError("config.json has no " + key)
            return vals[key]
        patch = mock.patch.object(config, "get", side_effect=get)
        patch.start()
        self.addCleanup(patch.stop)

    def room(self, avail, load, cores=16, **k):
        return memfloor.dispatch_room(fake_proc(self.tmp.name, avail, load, **k), cores=cores)

    def test_under_every_limit_is_room(self):
        self.limits(2.0, 15, 3.0)
        self.assertEqual(self.room(4.0, 1.6),
                         (True, "room: 4.0 GB available (floor 2.0), memory pressure 1% full avg60 (ceiling 15%), "
                                "load5 0.10 per core of 16 (ceiling 3.00)"))

    def test_memory_under_the_floor_is_no_room_and_swap_does_not_count(self):
        self.limits(2.0, 15, 3.0)
        self.assertEqual(self.room(1.4, 1.6, swapfree_gb=12),
                         (False, "no room: 1.4 GB available, under the 2.0 GB floor; "
                                 "memory pressure 1% full avg60 (ceiling 15%); load5 0.10 per core of 16 (ceiling 3.00)"))

    def test_memory_pressure_at_the_ceiling_is_no_room(self):
        self.limits(2.0, 15, 3.0)
        room, line = self.room(3.0, 1.6, full60=15.0)
        self.assertFalse(room)
        self.assertIn("memory pressure 15% full avg60, at or over the 15% ceiling", line)

    def test_load5_at_the_ceiling_is_no_room(self):
        self.limits(2.0, 15, 3.0)
        room, line = self.room(8.0, 48.0)
        self.assertFalse(room)
        self.assertIn("load5 3.00 per core of 16, at or over the 3.00 ceiling", line)

    def test_a_one_minute_spike_is_not_read(self):
        self.limits(2.0, 15, 3.0)
        room, line = self.room(4.0, 8.0, load1=97.0)
        self.assertTrue(room, line)

    def test_no_limits_in_config_refuse_nothing(self):
        self.limits(None, None, None)
        self.assertEqual(self.room(0.5, 40.0, full60=60.0),
                         (True, "room: 0.5 GB available (floor unset), memory pressure 60% full avg60 (ceiling unset), "
                                "load5 2.50 per core of 16 (ceiling unset)"))

    def test_what_cannot_be_read_refuses_nothing(self):
        self.limits(2.0, 15, 3.0)
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        self.assertEqual(memfloor.dispatch_room(str(empty), cores=16),
                         (True, "room: memory unread, memory pressure unread, load unread"))

    def test_a_replacing_start_asks_only_the_floor(self):
        self.limits(2.0, 15, 3.0)
        with mock.patch.dict(os.environ, {"CLAUDE_PROC": fake_proc(self.tmp.name, 2.5, 1.0, full60=40.0)}), \
                mock.patch.object(memfloor, "floor_gb", return_value=3.0):
            self.assertIn("at or over the 15% ceiling", memfloor.refusal())
            self.assertIsNone(memfloor.refusal(room=False))
        with mock.patch.dict(os.environ, {"CLAUDE_PROC": fake_proc(self.tmp.name, 1.0, 1.0, swapfree_gb=1.0)}), \
                mock.patch.object(memfloor, "floor_gb", return_value=3.0):
            self.assertIn("under the 3.0 GB floor", memfloor.refusal(room=False))

    def mac_limits(self, floor=2.0, level=2, load1=3.0, load5=3.0):
        vals = {"mac.mem_available_floor_gb": floor, "mac.pressure_level_ceiling": level,
                "mac.load1_per_core_ceiling": load1, "load5_per_core_ceiling": load5}
        patch = mock.patch.object(memfloor, "_limit", side_effect=vals.get)
        patch.start()
        self.addCleanup(patch.stop)

    def mac(self, avail, **k):
        return memfloor.dispatch_room(fake_mac(Path(self.tmp.name) / "mac", avail, **k), cores=8)

    def test_a_mac_under_every_limit_is_room(self):
        self.mac_limits()
        self.assertEqual(self.mac(4.3),
                         (True, "room: 4.3 GB available (floor 2.0), memory pressure normal (ceiling warning), "
                                "load1 0.61 per core of 8 (ceiling 3.00)"))

    def test_a_mac_low_on_memory_is_no_room(self):
        self.mac_limits()
        room, line = self.mac(1.2)
        self.assertFalse(room)
        self.assertIn("1.2 GB available, under the 2.0 GB floor", line)

    def test_a_mac_under_memory_pressure_is_no_room(self):
        self.mac_limits()
        for level, name in ((2, "warning"), (4, "critical")):
            room, line = self.mac(4.3, level=level)
            self.assertFalse(room)
            self.assertIn("memory pressure %s, at or over the warning ceiling" % name, line)

    def test_a_mac_answers_by_the_load_now_both_ways(self):
        self.mac_limits()
        room, line = self.mac(4.3, load1=170.0, load5=23.0)
        self.assertFalse(room)
        self.assertIn("load1 21.25 per core of 8, at or over the 3.00 ceiling", line)
        self.assertTrue(self.mac(4.3, load1=3.75, load5=60.0)[0])

    def test_a_mac_with_no_load1_limit_falls_back_to_load5(self):
        self.mac_limits(load1=None)
        self.assertTrue(self.mac(4.3, load1=170.0, load5=23.0)[0])
        self.assertFalse(self.mac(4.3, load1=3.75, load5=60.0)[0])

    def test_what_a_mac_cannot_read_or_has_no_limit_for_refuses_nothing(self):
        self.mac_limits(None, None, None, None)
        self.assertTrue(self.mac(0.5, level=4, load1=170.0)[0])
        empty = Path(self.tmp.name) / "no-counters"
        empty.mkdir()
        (empty / "sysctl").write_text("")
        self.assertEqual(memfloor.dispatch_room(str(empty), cores=8),
                         (True, "room: memory unread, memory pressure unread, load unread"))

    def test_the_tool_refuses_on_a_mac_low_on_memory(self):
        floor = config.get("limits.dispatch.mac.mem_available_floor_gb")
        for avail, rc in ((floor + 2, 0), (floor - 0.5, 1)):
            p = fake_mac(Path(self.tmp.name) / "mac", avail, load1=0.0)
            r = subprocess.run([sys.executable, TOOL], capture_output=True, text=True,
                               env=dict(os.environ, CLAUDE_PROC=p))
            self.assertEqual(r.returncode, rc, r.stdout + r.stderr)

    def test_the_mac_limits_are_in_config_json(self):
        for key in ("mem_available_floor_gb", "pressure_level_ceiling", "load1_per_core_ceiling"):
            self.assertIsInstance(memfloor._limit("mac." + key), float, key)

    def test_only_a_mac_reads_the_kernel_counters(self):
        with mock.patch.object(sys, "platform", "linux"):
            self.assertIsNone(memfloor.mac_counters("/proc"))

    @unittest.skipUnless(sys.platform == "darwin", "reads this Mac's own counters")
    def test_this_mac_reads(self):
        got = memfloor.mac_counters("/proc")
        self.assertEqual(set(got), set(memfloor.MAC_PAGES) | {"vm.pagesize", memfloor.MAC_PRESSURE})
        self.assertIn(got[memfloor.MAC_PRESSURE], memfloor.MAC_LEVELS)
        self.assertNotIn("unread", memfloor.dispatch_room("/proc")[1])

    def test_the_default_wait_is_under_the_cache_life(self):
        loader = importlib.machinery.SourceFileLoader("dispatch_room", TOOL)
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("dispatch_room", loader))
        loader.exec_module(mod)
        self.assertLess(mod.WAIT_S, 300)

    def run_tool(self, avail, load):
        p = fake_proc(Path(self.tmp.name) / "proc", avail, load)
        return subprocess.run([sys.executable, TOOL], capture_output=True, text=True,
                              env=dict(os.environ, CLAUDE_PROC=p))

    def test_the_tool_reads_config_and_exits_by_room(self):
        floor = config.get("limits.dispatch.mem_available_floor_gb")
        r = self.run_tool(floor + 4, 0.0)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("(floor %.1f)" % floor, r.stdout)
        r = self.run_tool(max(floor - 1, 0.1), 0.0)
        self.assertEqual(r.returncode, 1)
        self.assertTrue(r.stdout.startswith("no room: "), r.stdout)
        self.assertIn("under the %.1f GB floor" % floor, r.stdout)

    def test_the_tool_refuses_on_the_thrash_floor_first(self):
        floor = config.get("memory.floor_gb")
        p = fake_proc(Path(self.tmp.name) / "proc", 1.0, 0.0, swapfree_gb=max(floor - 1.5, 0))
        r = subprocess.run([sys.executable, TOOL], capture_output=True, text=True,
                           env=dict(os.environ, CLAUDE_PROC=p))
        self.assertEqual(r.returncode, 1)
        self.assertIn("GB swap, under the %.1f GB floor; not starting" % floor, r.stdout)

    def test_an_argument_is_a_usage_error(self):
        for args in (["--now"], ["--timeout", "5"], ["--wait", "--timeout", "soon"]):
            r = subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, args)

    def wait_tool(self, avail, *args):
        floor = config.get("limits.dispatch.mem_available_floor_gb")
        p = fake_proc(Path(self.tmp.name) / "proc", floor + avail, 0.0)
        return subprocess.Popen([sys.executable, TOOL, "--wait", *args], stdout=subprocess.PIPE, text=True,
                                env=dict(os.environ, CLAUDE_PROC=p, DISPATCH_ROOM_INTERVAL="0.05"))

    def test_wait_holds_until_there_is_room(self):
        tool = self.wait_tool(-1)
        self.addCleanup(tool.kill)
        with self.assertRaises(subprocess.TimeoutExpired):
            tool.wait(timeout=0.5)  # still asking: no room is not an answer to --wait
        fake_proc(Path(self.tmp.name) / "proc", config.get("limits.dispatch.mem_available_floor_gb") + 4, 0.0)
        out, _ = tool.communicate(timeout=20)
        self.assertEqual(tool.returncode, 0)
        self.assertTrue(out.startswith("room: "), out)
        self.assertEqual(out.count("\n"), 1, "one line, the answer")

    def test_wait_with_room_answers_at_once(self):
        tool = self.wait_tool(4)
        out, _ = tool.communicate(timeout=20)
        self.assertEqual(tool.returncode, 0)
        self.assertTrue(out.startswith("room: "), out)

    def test_wait_gives_up_at_the_timeout_with_the_no_room_line(self):
        tool = self.wait_tool(-1, "--timeout", "0.2")
        out, _ = tool.communicate(timeout=20)
        self.assertEqual(tool.returncode, 1)
        self.assertTrue(out.startswith("no room: "), out)


if __name__ == "__main__":
    unittest.main()
