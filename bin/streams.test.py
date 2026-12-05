#!/usr/bin/env python3
# Tests for streams. Run: python3 bin/streams.test.py
#
# What matters: a folder shows its five most recently touched streams and
# counts the rest; the model may assign a session or open a stream and nothing
# else, so a rename it sends is ignored and its suggestion is kept as a line; a
# session opened by /pickup inherits its stream with no call; a dead stream
# stays dead when it takes a session and says so; merge moves the count; split
# closes the parent and opens children with its marks; every name the user
# gives lands in the ledger and every verb in the corrections log; a bad id
# exits 2. The model is a stub; no network.
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent / "streams"

STUB = r'''#!/usr/bin/env python3
import json, os, sys
d = os.environ["STREAMS_STUB"]
open(d + "/calls.log", "a").write(sys.stdin.read() + "\n=====\n")
print(json.dumps({"result": open(d + "/reply.json").read(), "total_cost_usd": 0.001}))
'''


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "pickup").mkdir()
        (self.d / "pickup" / "2026-01-01T00-00-aaaaaaaa.md").write_text("prompt: old\n---\nold\n")
        stub = self.d / "claude"
        stub.write_text(STUB)
        stub.chmod(0o755)
        seed = {"streams": [{"name": "Stream %d" % i, "subject": "Wiper", "kind": "project", "loop": "one", "sessions": i}
                            for i in range(1, 8)]}
        (self.d / "seed.json").write_text(json.dumps(seed))
        self.env = dict(os.environ, STREAMS_DIR=str(self.d / "streams"), STREAMS_PICKUP_DIR=str(self.d / "pickup"),
                        STREAMS_CLAUDE=str(stub), STREAMS_STUB=str(self.d))
        self.run_("init", str(self.d / "seed.json"))

    def tearDown(self):
        self.tmp.cleanup()

    def run_(self, *a, code=0):
        p = subprocess.run([sys.executable, str(TOOL), *a], capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, code, p.stderr + p.stdout)
        return p.stdout + p.stderr

    def state(self):
        return json.loads((self.d / "streams" / "streams.json").read_text())

    def item(self, name, prompt, body="did things"):
        (self.d / "pickup" / name).write_text("branch: b-%s claude/b\nprompt: %s\n---\n%s\n" % (name[:4], prompt, body))

    def reply(self, **r):
        (self.d / "reply.json").write_text(json.dumps(r))

    def calls(self):
        p = self.d / "calls.log"
        return p.read_text().count("=====") if p.exists() else 0

    def test_folder_shows_top_five_and_counts_the_rest(self):
        out = self.run_("show")
        self.assertIn("Projects  28 sessions, 7 streams", out)
        self.assertIn("... 2 more", out)
        self.assertNotIn("Stream 1 ", out)
        self.assertIn("Stream 1 ", self.run_("show", "--all"))

    def test_seed_reads_only_later_sessions(self):
        self.assertIn("0 sessions read, 0 calls", self.run_("update"))

    def test_an_item_that_lands_late_is_still_read(self):
        self.item("2026-02-01T00-05-cccccccc.md", "fix the wiper")
        self.reply(stream="s3")
        self.run_("update")
        self.item("2026-02-01T00-00-bbbbbbbb.md", "fix the wiper again")  # started earlier, first Stop later
        self.run_("update")
        self.assertEqual(self.state()["streams"]["s3"]["sessions"], 5)

    def test_a_failed_call_is_tried_again(self):
        self.item("2026-02-01T00-00-bbbbbbbb.md", "fix the wiper")
        (self.d / "reply.json").write_text("not json")
        self.assertIn("FAILED", self.run_("update"))
        self.assertNotIn("2026-02-01T00-00-bbbbbbbb.md", self.state()["seen"])
        self.reply(stream="s3")
        self.run_("update")
        self.assertEqual(self.state()["seen"]["2026-02-01T00-00-bbbbbbbb.md"], "s3")

    def test_model_assigns_and_cannot_rename(self):
        self.item("2026-02-01T00-00-bbbbbbbb.md", "fix the wiper")
        self.reply(stream="s3", name="A Better Name", next="print it", suggest="split: two things in here")
        self.run_("update")
        s = self.state()["streams"]["s3"]
        self.assertEqual((s["name"], s["sessions"], s["next"], s["suggest"]), ("Stream 3", 4, "print it", "split: two things in here"))
        self.assertIn("? split: two things in here", self.run_("show"))

    def test_model_opens_a_stream_with_marks(self):
        self.item("2026-02-01T00-00-bbbbbbbb.md", "the e-stop failed")
        self.reply(stream="new", name="Andon cord", subject="Safety", kind="corrective", loop="two")
        self.run_("update")
        s = self.state()["streams"]["s8"]
        self.assertEqual((s["name"], s["kind"], s["loop"], s["sessions"]), ("Andon cord", "corrective", "two", 1))
        self.assertIn("Loop two: the rules  1 sessions, 1 stream", self.run_("show", "--by", "loop"))

    def test_pickup_inherits_without_a_call(self):
        self.item("2026-02-01T00-00-bbbbbbbb.md", "fix the wiper")
        self.reply(stream="s2")
        self.run_("update")
        self.item("2026-02-02T00-00-cccccccc.md", "/pickup 2026-02-01T00-00-bbbbbbbb.md", body="")
        out = self.run_("update")
        self.assertIn("inherited s2", out)
        self.assertEqual((self.calls(), self.state()["streams"]["s2"]["sessions"]), (1, 4))

    def test_dead_stays_dead_and_says_so(self):
        self.run_("dead", "s7")
        self.assertIn("1 dead, hidden", self.run_("show"))
        self.item("2026-02-01T00-00-bbbbbbbb.md", "more of seven")
        self.reply(stream="s7")
        self.run_("update")
        s = self.state()["streams"]["s7"]
        self.assertTrue(s["dead"])
        self.assertIn("took a session while dead", s["suggest"])

    def test_merge_split_and_the_records(self):
        self.run_("merge", "s1", "s2")
        st = self.state()
        self.assertNotIn("s1", st["streams"])
        self.assertEqual(st["streams"]["s2"]["sessions"], 3)
        self.run_("split", "s6", "Spring", "Dovetail")
        st = self.state()
        self.assertTrue(st["streams"]["s6"]["closed"])
        self.assertEqual((st["streams"]["s9"]["name"], st["streams"]["s9"]["from"], st["streams"]["s9"]["subject"]), ("Dovetail", "s6", "Wiper"))
        self.run_("rename", "s3", "Nozzle", "wiper")
        self.run_("mark", "s3", "kind=sharpening", "subject=Sharpening the sword")
        self.assertEqual((self.d / "streams" / "ledger.txt").read_text().splitlines(),
                         ["Spring", "Dovetail", "Nozzle wiper", "Sharpening the sword"])
        log = [json.loads(l)["verb"] for l in (self.d / "streams" / "corrections.jsonl").read_text().splitlines()]
        self.assertEqual(log, ["merge", "split", "rename", "mark"])

    def test_bad_arguments_exit_2(self):
        self.assertIn("no stream s99", self.run_("dead", "s99", code=2))
        self.assertIn("mark takes", self.run_("mark", "s1", "kind=fun", code=2))
        self.assertIn("already exists", self.run_("init", str(self.d / "seed.json"), code=2))


if __name__ == "__main__":
    unittest.main()
