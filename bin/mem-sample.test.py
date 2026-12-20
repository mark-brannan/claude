#!/usr/bin/env python3
# Tests for mem-sample. Run: python3 bin/mem-sample.test.py
#
# What matters: the samples print as one table, oldest first, the last N;
# --refused keeps only the checks that said no room; a line that is not a
# sample, a missing reading and no file at all each print something sane
# and exit 0.
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
TOOL = os.path.join(os.path.dirname(os.path.realpath(__file__)), "mem-sample")
ROWS = [
    {"t": "2026-12-20T10:14:02Z", "room": False, "why": ["memory pressure warning"], "avail_gb": 2.4,
     "pressure": 2, "compressed_gb": 4.1, "swap_used_gb": 0.0, "load1": 3.9, "cores": 8,
     "top": [["Google Chrome", 5.2], ["Claude", 3.6]]},
    {"t": "2026-12-20T12:41:30Z", "room": True, "why": [], "avail_gb": 6.4, "pressure": 1, "cores": 8, "top": []},
]


class MemSampleToolTest(unittest.TestCase):
    def run_tool(self, *args, text=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "samples.jsonl"
            if text is not None:
                path.write_text(text)
            r = subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True,
                               env=dict(os.environ, CLAUDE_MEM_SAMPLES=str(path)))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def test_the_table(self):
        text = "not json\n" + "".join(json.dumps(r) + "\n" for r in ROWS)
        out = self.run_tool(text=text)
        self.assertEqual(out, [
            "time (UTC)      room  avail  pressure  compressed  swap  load1  largest",
            "12-20 10:14:02  no      2.4  warning          4.1   0.0   3.90  Google Chrome 5.2, Claude 3.6",
            "12-20 12:41:30  yes     6.4  normal             -     -      -  -"])
        self.assertEqual(len(self.run_tool("-n", "1", text=text)), 2)
        self.assertIn("12:41:30", self.run_tool("-n", "1", text=text)[1])

    def test_refused_keeps_only_no_room(self):
        out = self.run_tool("--refused", text="".join(json.dumps(r) + "\n" for r in ROWS))
        self.assertEqual(len(out), 2)
        self.assertIn("  no  ", out[1])

    def test_the_set_aside_copy_is_read_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "samples.jsonl"
            Path(str(path) + ".1").write_text(json.dumps(ROWS[0]) + "\n")
            path.write_text(json.dumps(ROWS[1]) + "\n")
            r = subprocess.run([sys.executable, TOOL, "--refused"], capture_output=True, text=True,
                               env=dict(os.environ, CLAUDE_MEM_SAMPLES=str(path)))
            out = subprocess.run([sys.executable, TOOL], capture_output=True, text=True,
                                 env=dict(os.environ, CLAUDE_MEM_SAMPLES=str(path))).stdout.splitlines()
        self.assertIn("10:14:02", r.stdout)
        self.assertEqual([ln[6:14] for ln in out[1:]], ["10:14:02", "12:41:30"])

    def test_nothing_yet(self):
        self.assertIn("no samples yet", self.run_tool()[0])
        self.assertIn("no samples yet", self.run_tool("--refused", text=json.dumps(ROWS[1]) + "\n")[0])


if __name__ == "__main__":
    unittest.main()
