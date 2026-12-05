#!/usr/bin/env python3
# Tests for dispatch-room and memfloor.dispatch_room. Run: python3 bin/dispatch-room.test.py
#
# What matters: available RAM under the floor, or the 1-minute load per core
# at or over the ceiling, is no room (exit 1) with the numbers; under both
# limits is room (exit 0); swap never counts as room; what cannot be read, or
# has no limit in config, refuses nothing and says so; the limits are read
# from config.json's limits.dispatch; --wait asks again until there is room
# and gives up at its timeout with the no-room line. $CLAUDE_PROC points at a
# faked /proc.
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


def fake_proc(root, avail_gb, load, swapfree_gb=8):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "meminfo").write_text(
        "MemTotal:       %8d kB\nMemAvailable:   %8d kB\nSwapTotal:      %8d kB\nSwapFree:       %8d kB\n"
        % (14 * GIB, round(avail_gb * GIB), 16 * GIB, round(swapfree_gb * GIB)))
    if load is not None:
        (root / "loadavg").write_text("%.2f 1.00 0.80 3/2105 2189162\n" % load)
    return str(root)


class DispatchRoomTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def limits(self, floor, ceiling):
        vals = {"limits.dispatch.mem_available_floor_gb": floor, "limits.dispatch.load_per_core_ceiling": ceiling}

        def get(key, *a, **k):
            if vals.get(key) is None:
                raise config.ConfigError("config.json has no " + key)
            return vals[key]
        patch = mock.patch.object(config, "get", side_effect=get)
        patch.start()
        self.addCleanup(patch.stop)

    def room(self, avail, load, cores=16, **k):
        return memfloor.dispatch_room(fake_proc(self.tmp.name, avail, load, **k), cores=cores)

    def test_under_both_limits_is_room(self):
        self.limits(2.0, 0.75)
        self.assertEqual(self.room(4.0, 1.6),
                         (True, "room: 4.0 GB available (floor 2.0), load 0.10 per core of 16 (ceiling 0.75)"))

    def test_memory_under_the_floor_is_no_room_and_swap_does_not_count(self):
        self.limits(2.0, 0.75)
        self.assertEqual(self.room(1.4, 1.6, swapfree_gb=12),
                         (False, "no room: 1.4 GB available, under the 2.0 GB floor; "
                                 "load 0.10 per core of 16 (ceiling 0.75)"))

    def test_load_at_the_ceiling_is_no_room(self):
        self.limits(2.0, 0.75)
        room, line = self.room(8.0, 12.0)
        self.assertFalse(room)
        self.assertIn("load 0.75 per core of 16, at or over the 0.75 ceiling", line)

    def test_no_limits_in_config_refuse_nothing(self):
        self.limits(None, None)
        self.assertEqual(self.room(0.5, 40.0),
                         (True, "room: 0.5 GB available (floor unset), load 2.50 per core of 16 (ceiling unset)"))

    def test_what_cannot_be_read_refuses_nothing(self):
        self.limits(2.0, 0.75)
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        self.assertEqual(memfloor.dispatch_room(str(empty), cores=16),
                         (True, "room: memory unread, load unread"))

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
