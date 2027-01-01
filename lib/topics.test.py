#!/usr/bin/env python3
# Tests for topics.py, and for `backlog label`, which fills its store. Run: python3 lib/topics.test.py
import contextlib
import datetime as dt
import importlib.machinery
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import backlog  # noqa: E402
import headless  # noqa: E402
import topics  # noqa: E402

loader = importlib.machinery.SourceFileLoader("backlog_tool", os.path.join(HERE, "..", "bin", "backlog"))
tool = importlib.util.module_from_spec(importlib.util.spec_from_loader("backlog_tool", loader))
loader.exec_module(tool)

MAP = {"mapped": "layer", "projects": {"layer": "the tools", "boat": "the boat"}, "areas": {"hardware": "parts"},
       "families": [{"name": "Delivery", "areas": [{"name": "Git safety", "functions": ["Delete stale branches", "Re-sign commits"]},
                                                   {"name": "Views", "functions": ["Draw a page"]}]},
                    {"name": "Outside", "areas": [{"name": "Governing text", "about": "the rules"}]}]}
DAY = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)


class Store(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name


class Topics(Store):
    def read(self, *lines):
        return {r["id"]: r for r in topics.read("\n".join(lines), {"c1", "c2"}, MAP)}

    def test_the_newest_line_for_an_item_wins_and_a_bad_one_is_skipped(self):
        topics.save([{"id": "c1", "project": "boat"}, {"id": "c2", "project": "boat"}], DAY, self.dir)
        path = topics.save([{"id": "c1", "project": "layer"}], DAY + dt.timedelta(days=1), self.dir)
        with open(path, "a") as f:
            f.write("not json\n")
        got = topics.load(self.dir)
        self.assertEqual({i: r["project"] for i, r in got.items()}, {"c1": "layer", "c2": "boat"})
        self.assertEqual(got["c1"]["at"], "2026-12-02T00:00:00Z")

    def test_no_store_labels_nothing(self):
        self.assertEqual((topics.load(self.dir + "/none"), topics.load_map(self.dir)), ({}, {}))

    def test_codes_in_a_reply_become_the_maps_names(self):
        got = self.read("c1|layer|P1|F2|bug|none|unsigned commits on a branch", "c2|boat|hardware|-|chore|user-hands|swap the fuse")
        self.assertEqual((got["c1"]["area"], got["c1"]["function"]), ("Git safety", "Re-sign commits"))
        self.assertEqual((got["c2"]["area"], got["c2"]["function"]), ("hardware", ""))

    def test_a_function_of_another_area_is_left_out_and_a_new_one_says_so(self):
        got = self.read("c1|layer|P1|F3|bug|none|x", "c2|layer|P2|NEW|feature|none|y")
        self.assertEqual((got["c1"]["function"], got["c2"]["function"]), ("", topics.NEW))

    def test_a_line_off_the_list_leaves_its_item_unlabelled(self):
        for bad in ("c1|mars|hardware|-|bug|none|x", "c1|boat|P1|-|bug|none|x", "c1|layer|P9|-|bug|none|x", "c1|boat|hardware|-|fun|none|x",
                    "c1|boat|hardware|-|bug|maybe|x", "c9|boat|hardware|-|bug|none|x", "c1 is about the boat"):
            self.assertEqual(self.read(bad), {}, bad)

    def test_the_prompt_offers_every_label(self):
        p = topics.prompt(MAP)
        for said in ("P3 Governing text: the rules", "F3 Draw a page", "boat (the boat)", "user-hands", "research"):
            self.assertIn(said, p)


class Label(Store):
    def run_label(self, answer, *args):
        cards = backlog.parse([[i, "agent", "ready", "", "2026-11-01T00:00:00Z", "-", f"**{i} title**"] for i in ("c1", "c2")])
        board = backlog.Board(cards, topics={"c2": {"project": "boat", "at": "2026-12-01T00:00:00Z"}})
        out = io.StringIO()
        with mock.patch.object(backlog, "load", lambda repo: board), mock.patch.object(topics, "load_map", lambda: MAP), \
                mock.patch.object(topics, "folder", lambda: self.dir), mock.patch.object(headless, "stream", side_effect=answer) as call, \
                mock.patch.object(sys, "argv", ["backlog", "label", *args]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return tool.main(), call, out.getvalue()

    def test_only_the_unlabelled_are_asked_about_and_the_answer_is_kept(self):
        code, call, out = self.run_label(lambda *a, **k: ("c1|boat|hardware|-|bug|none|x", 0.04))
        self.assertEqual((code, call.call_count), (0, 1), out)
        self.assertNotIn("c2", call.call_args.args[1])
        self.assertEqual(topics.load(self.dir)["c1"]["project"], "boat")

    def test_a_dry_run_calls_nothing(self):
        code, call, out = self.run_label(None, "--dry-run")
        self.assertEqual((code, call.call_count, out), (0, 0, "1 items not labelled, 1 calls\n"))

    def test_a_stopped_call_exits_1_and_an_unusable_answer_3(self):
        def stop(*a, **k):
            raise k["failed"]("out of money")
        for answer, want in ((stop, 1), (lambda *a, **k: ("I cannot", 0.01), 3)):
            code, _, out = self.run_label(answer)
            self.assertEqual((code, topics.load(self.dir)), (want, {}))
            self.assertIn("0 of 1 labelled", out)


if __name__ == "__main__":
    unittest.main()
