#!/usr/bin/env python3
"""Tests for needs-a-hand. Run: python3 bin/needs-a-hand.test.py

The command line only: exit 0 on an empty list, 1 with items, 2 when the
tool could not run; the table and --json shapes. The collectors are
lib/needs_a_hand.test.py's. A scratch HOME, no network. Cost per push:
under a second.
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.dont_write_bytecode = True
TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "needs-a-hand")
_loader = importlib.machinery.SourceFileLoader("needs_a_hand_cli", TOOL)
_spec = importlib.util.spec_from_loader("needs_a_hand_cli", _loader)
cli = importlib.util.module_from_spec(_spec)
_loader.exec_module(cli)


class Cli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        os.makedirs(os.path.join(self.home, ".config"))
        os.makedirs(os.path.join(self.home, ".local/state/jobs"))
        cfg = os.path.join(self.home, "config.json")
        with open(cfg, "w") as f:
            json.dump({"clone_sync": {"clones": {}}}, f)
        self.env = {**os.environ, "HOME": self.home, "CLAUDE_STATE_REPO": "", "NEEDS_A_HAND_CONFIG": cfg}
        self.env.pop("NEEDS_A_HAND_STATE", None)

    def run_tool(self, *args):
        return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True,
                              env=self.env, timeout=30)

    def failing(self, name):
        with open(os.path.join(self.home, ".config/jobs"), "a") as f:
            f.write(f"{name}  1m  */5 * * * *  true\n")
        with open(os.path.join(self.home, f".local/state/jobs/{name}.last"), "w") as f:
            json.dump({"name": name, "ended": "2099-01-01T00:00:00Z", "exit": 1}, f)

    def test_empty_list_exits_0(self):
        p = self.run_tool()
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "needs a hand: nothing\n", ""))

    def test_items_print_a_table_and_exit_1(self):
        self.failing("prune-scratch")
        p = self.run_tool()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertEqual(p.stdout.splitlines(), [
            "needs a hand: 1 item, oldest 0 d", "",
            "AGE    SOURCE             WHAT",
            "  0 d  job prune-scratch  failed (exit 1)"])
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".local/state/needs-a-hand/items.json")))

    def test_json(self):
        self.failing("a")
        p = self.run_tool("--json")
        [it] = json.loads(p.stdout)
        self.assertEqual(set(it), {"id", "source", "text", "first_seen", "last_seen", "age_days"})
        self.assertEqual(p.returncode, 1)

    def test_a_tool_that_cannot_run_exits_2(self):
        err = io.StringIO()
        with mock.patch.object(cli.nah, "gather", side_effect=RuntimeError("boom")), \
                redirect_stdout(io.StringIO()), redirect_stderr(err):
            self.assertEqual(cli.main([]), 2)
        self.assertIn("boom", err.getvalue())


if __name__ == "__main__":
    unittest.main()
