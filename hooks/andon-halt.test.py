#!/usr/bin/env python3
# Tests for andon-halt. Run: python3 hooks/andon-halt.test.py
#
# What matters: with the cord not pulled every call passes; pulled, reads,
# stops and andon pull/status pass and everything else is denied, including
# andon reset, a chain that hides a start behind andon, and an Edit.
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent / "andon-halt.py"


def call(state, tool, **inp):
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"tool_name": tool, "tool_input": inp}),
                       env=dict(os.environ, ANDON_STATE=state), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return "deny" if '"deny"' in r.stdout else "allow"


class Halt(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp()

    def pull(self):
        Path(self.state, "pulled").write_text("2026-12-04T10:05:36-0800 solace /x\n")

    def test_not_pulled_passes_everything(self):
        self.assertEqual(call(self.state, "Bash", command="git push"), "allow")

    def test_pulled_allows_reads_stops_and_andon(self):
        self.pull()
        for tool, inp in [("Read", {"file_path": "/x"}), ("TaskStop", {}), ("mcp__ccd_turn__wrap_up", {}),
                          ("Bash", {"command": "andon"}), ("Bash", {"command": "andon pull"}),
                          ("Bash", {"command": "andon pull --hard"}),
                          ("Bash", {"command": "~/.claude/bin/andon status"}), ("Bash", {"command": "kill 1234"}),
                          ("Bash", {"command": "kill -9 1234"}), ("Bash", {"command": "pkill -TERM -f 'shop watch'"}),
                          ("Bash", {"command": "kill -s TERM 1234"}), ("Bash", {"command": "kill -n 15 1234"}),
                          ("Bash", {"command": "killall -TERM node"}), ("Bash", {"command": "pkill --signal=TERM x"}),
                          ("Bash", {"command": "/Users/u/.claude/bin/andon pull"})]:
            self.assertEqual(call(self.state, tool, **inp), "allow", (tool, inp))

    def test_pulled_denies_the_rest(self):
        self.pull()
        for tool, inp in [("Bash", {"command": "andon reset"}), ("Bash", {"command": "andon pull; shop watch start x"}),
                          ("Bash", {"command": "kill 1; make"}), ("Bash", {"command": "curl -X POST http://p/start"}),
                          ("Edit", {"file_path": "/x"}), ("Agent", {}), ("Workflow", {}),
                          ("Bash", {"command": "kill 1234\nshop watch start x"}), ("Bash", {"command": "andon pull\nmake"}),
                          ("Bash", {"command": "andon pull --hard; make"}),
                          ("Bash", {"command": "kill -CONT 1234"}), ("Bash", {"command": "kill -18 1234"}),
                          ("Bash", {"command": "kill -s CONT 1234"}), ("Bash", {"command": "pkill -HUP x"}),
                          ("Bash", {"command": "kill $(pgrep x)"}),
                          ("Bash", {"command": "kill -s HUP 1234"}), ("Bash", {"command": "killall -CONT node"}),
                          ("Bash", {"command": "pkill --signal=CONT x"})]:
            self.assertEqual(call(self.state, tool, **inp), "deny", (tool, inp))


if __name__ == "__main__":
    unittest.main()
