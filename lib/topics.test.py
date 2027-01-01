#!/usr/bin/env python3
# Tests for topics.py, categories.py and duplicates.py, and for `backlog label`, which runs them. Run: python3 lib/topics.test.py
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
import categories  # noqa: E402
import duplicates  # noqa: E402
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

    def test_a_second_save_in_the_same_second_is_the_newer(self):
        for project in ("boat", "layer"):
            topics.save([{"id": "c1", "project": project}], DAY, self.dir)
        self.assertEqual(topics.load(self.dir)["c1"]["project"], "layer")

    def test_a_label_whose_name_left_the_map_is_emptied_and_keeps_its_mark(self):
        def kept(m=MAP, **t):
            return topics.on_map({"c1": {"id": "c1", "kind": "bug", "leftover": "Duplicate", **t}}, m)["c1"]
        for t in ({"project": "gone", "area": "hardware"}, {"project": "boat", "area": "gone"}, {"project": "layer", "area": "gone"},
                  {"project": "layer", "area": "Views", "function": "gone"}):
            self.assertEqual(kept(**t), {"id": "c1", "kind": "bug", "leftover": "Duplicate", "project": "", "area": "", "function": ""}, t)
            self.assertEqual(kept({}, **t)["project"], t["project"], "no map read")
        for t in ({"project": "boat", "area": "hardware"}, {"project": "layer", "area": "Views", "function": topics.NEW},
                  {"project": "layer", "area": "Views", "function": "Draw a page"}, {"project": "layer", "area": "Governing text", "function": ""}):
            self.assertEqual(kept(**t)["project"], t["project"], t)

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
        labelling = [c for c in call.call_args_list if c.kwargs["model"] == "sonnet"]
        self.assertEqual((code, len(labelling)), (0, 1), out)
        self.assertNotIn("c2", labelling[0].args[1])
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

    def test_a_new_card_that_repeats_an_open_one_is_marked_with_its_twin(self):
        def answer(system, text, *a, **k):
            return ("c1|1" if system == duplicates.LOOK else "yes|the same" if system == duplicates.CONFIRM else "c1|boat|hardware|-|bug|none|x"), 0.01
        code, _, out = self.run_label(answer)
        self.assertIn("1 marked duplicate", out)
        self.assertEqual((code, topics.load(self.dir)["c1"]["leftover"], topics.load(self.dir)["c1"]["twin"]), (0, "Duplicate", "c2"))

    def test_a_duplicate_check_cut_off_keeps_the_labels_and_exits_1(self):
        def answer(system, text, *a, **k):
            if system == duplicates.LOOK:
                raise k["failed"]("out of time")
            return "c1|boat|hardware|-|bug|none|x", 0.01
        code, _, out = self.run_label(answer)
        self.assertEqual((code, topics.load(self.dir)["c1"]["project"]), (1, "boat"), out)

    def test_the_labels_are_on_disk_before_the_duplicate_check(self):
        def answer(system, text, *a, **k):
            if system == duplicates.LOOK:
                raise KeyboardInterrupt
            return "c1|boat|hardware|-|bug|none|x", 0.01
        with self.assertRaises(KeyboardInterrupt):
            self.run_label(answer)
        self.assertEqual(topics.load(self.dir)["c1"]["project"], "boat")

    def test_a_check_stopped_midway_keeps_what_it_confirmed(self):
        def confirmed_one(*a):
            yield "c1", "c2"
            raise tool.Stopped("out of time")
        with mock.patch.object(duplicates, "find", confirmed_one):
            code, _, out = self.run_label(lambda *a, **k: ("c1|boat|hardware|-|bug|none|x", 0.01))
        self.assertEqual((code, topics.load(self.dir)["c1"]["twin"]), (1, "c2"), out)

    def test_a_card_marked_this_run_is_not_offered_to_the_categories(self):
        def answer(system, text, *a, **k):
            return ("c1|1" if system == duplicates.LOOK else "yes|same" if system == duplicates.CONFIRM else "c1|boat|hardware|-|bug|none|x"), 0.01
        with mock.patch.object(tool, "find_categories") as look:
            self.run_label(answer)
        self.assertEqual({i["id"]: i["left"] for i in look.call_args.args[0]}, {"c1": "Duplicate", "c2": ""})


def item(i, title, ask=""):
    return {"id": i, "title": title, "ask": ask, "repo": "claude"}


class Duplicates(unittest.TestCase):
    POOL = [item("a", "Delete the old work-item page"), item("b", "Swap the old bilge fuse"), item("n1", "Remove the old work-item page"),
            item("n2", "Delete the work-item page that is old")]

    def find(self, look, confirm=lambda s, t: "yes|same"):
        return dict(duplicates.find(self.POOL[2:], self.POOL, look, confirm, nearest=6, per_look=8))

    def test_of_two_new_twins_only_the_later_is_offered_the_other(self):
        seen = []
        self.find(lambda s, t: seen.append(t) or "")
        first, second = seen[0].split("### n2")
        self.assertNotIn("that is old", first)
        self.assertIn("Remove the old", second)

    def test_a_pair_confirmed_before_a_failure_is_handed_over(self):
        confirm = mock.Mock(side_effect=["yes|same", TimeoutError])
        pairs = duplicates.find(self.POOL[2:], self.POOL, lambda s, t: "n1|1\nn1|2", confirm, nearest=6, per_look=8)
        self.assertEqual(next(pairs), ("n1", "a"))
        with self.assertRaises(TimeoutError):
            next(pairs)

    def test_only_a_confirmed_pick_counts(self):
        pick = lambda s, t: "n1|1\nn2|none"
        self.assertEqual(self.find(pick), {"n1": "a"})
        self.assertEqual(self.find(pick, lambda s, t: "no|the index link"), {})

    def test_a_number_from_another_items_list_is_dropped(self):
        self.assertEqual(self.find(lambda s, t: "n2|1\nn1|99\nzz|1"), {})

    def test_the_mark_goes_when_the_twin_closes_or_the_card_changes(self):
        rows = [[i, "agent", "ready", "", "2026-11-01T00:00:00Z", "-", f"**{i} title**"] for i in ("c1", "c2")]
        def left(at, cards):
            b = backlog.Board(backlog.parse(cards), topics={"c1": {"project": "boat", "leftover": "Duplicate", "twin": "c2", "at": at}})
            return next((i["left"], i["twin"]) for i in backlog.page_items(b, DAY) if i["id"] == "c1")
        self.assertEqual(left("2026-12-01T00:00:00Z", rows), ("Duplicate", "c2 title"))
        self.assertEqual(left("2026-12-01T00:00:00Z", rows[:1]), ("", ""))
        self.assertEqual(left("2026-10-01T00:00:00Z", rows), ("", ""))


class Categories(unittest.TestCase):
    MAP = {**MAP, "projects": {**MAP["projects"], "other": "none of them"},
           "families": MAP["families"] + [{"name": "Rest", "areas": [{"name": "No clear area"}]}]}
    IDS = ["i1", "i2", "i3", "i4"]
    GROUP = {"place": "projects", "name": "Standards data", "about": "tables", "items": IDS}

    def labels(self, **to):
        return {i: {"id": i, "project": "layer", "area": "Git safety", "function": "", "kind": "bug", "waits": "none", "subject": "s", "at": "x", **to}
                for i in self.IDS}

    def test_each_misfit_is_asked_about_where_a_name_is_missing(self):
        items = [item(i, i) for i in self.IDS]
        for to, place in (({"project": "other"}, "projects"), ({"area": "No clear area"}, "areas"), ({"function": topics.NEW}, "Git safety"),
                          ({"area": "Governing text"}, "Governing text")):
            self.assertEqual(list(categories.misfits(items, self.labels(**to), self.MAP, 4)), [place])
        self.assertEqual(categories.misfits(items, self.labels(function="Re-sign commits"), self.MAP, 4), {})
        self.assertEqual(categories.misfits(items[:3], self.labels(project="other"), self.MAP, 4), {})

    def test_a_proposal_needs_enough_real_items_and_a_new_name(self):
        ask = lambda reply: categories.propose("projects", [item(i, i) for i in self.IDS], self.MAP, lambda s, t: reply, 4)
        self.assertEqual(ask("Standards data | tables | i1, i2, i3, i4"), [self.GROUP])
        for bad in ("Standards data | tables | i1, i2, i3, i9", "Boat | x | i1, i2, i3, i4", "a|b; c | x | i1,i2,i3,i4", "none fit"):
            self.assertEqual(ask(bad), [], bad)

    def test_a_function_that_holds_most_of_its_area_is_the_area_again(self):
        ask = lambda n: categories.propose("Git safety", [item(f"i{k}", "t") for k in range(1, n + 1)], self.MAP, lambda s, t: "Tags | x | i1,i2,i3,i4", 4)
        self.assertEqual([len(ask(7)), len(ask(8))], [0, 1])

    def test_a_group_is_added_on_a_later_sighting_and_only_once(self):
        day = lambda n: DAY + dt.timedelta(days=n)
        first = categories.settle([self.GROUP], [], day(0), 6)
        self.assertFalse(first[0]["added"])
        again = {**self.GROUP, "name": "Reference tables", "items": ["i2", "i3", "i4", "i5", "i6"]}
        self.assertFalse(categories.settle([again], first, day(1), 6)[0]["added"], "too soon")
        second = categories.settle([again], first, day(7), 6)
        self.assertTrue(second[0]["added"])
        self.assertFalse(categories.settle([again], first + second, day(14), 6)[0]["added"], "a name taken out by hand stays out")
        other = {**again, "items": ["i7", "i8", "i9", "i10"]}
        third = categories.settle([other], first + second, day(14), 6)
        self.assertFalse(categories.settle([other], first + second + third, day(20), 6)[0]["added"], "nor under its name with other items")
        self.assertFalse(categories.settle([{**again, "place": "areas"}], first, day(7), 6)[0]["added"])

    def test_adding_moves_the_items_and_leaves_the_old_map_alone(self):
        for place, want in (("projects", ("standards-data", "Git safety", "")), ("areas", ("layer", "Standards data", "")),
                            ("Governing text", ("layer", "Governing text", "Standards data"))):
            start = self.labels(**({"area": "Governing text"} if place == "Governing text" else {}))
            new, rows = categories.add(self.MAP, start, [{**self.GROUP, "place": place}])
            self.assertEqual({(r["project"], r["area"], r["function"]) for r in rows}, {want})
            self.assertIn("tandards", topics.prompt(new))
            self.assertNotIn("tandards", topics.prompt(self.MAP))

    def test_a_moved_item_leaves_its_lapsed_mark_behind(self):
        _, rows = categories.add(self.MAP, self.labels(leftover="Duplicate", twin="c9"), [self.GROUP])
        self.assertEqual([set(r) & {"at", "leftover", "twin"} for r in rows], [set()] * 4)

    def test_a_run_is_due_after_the_wait_even_when_the_last_found_nothing(self):
        ran = [{"at": "2026-12-01T00:00:00Z", "place": "run", "items": []}]
        self.assertEqual([categories.due(ran, DAY + dt.timedelta(days=n), 6) for n in (1, 6)], [False, True])
        self.assertTrue(categories.due([], DAY, 6))


if __name__ == "__main__":
    unittest.main()
