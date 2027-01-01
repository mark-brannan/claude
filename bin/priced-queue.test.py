#!/usr/bin/env python3
# Tests for priced-queue. Run: python3 bin/priced-queue.test.py
# A fake claude stands in for the model, so no call leaves the machine.
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "priced-queue"
spec = importlib.util.spec_from_loader("priced_queue", importlib.machinery.SourceFileLoader("priced_queue", str(ENGINE)))
pq = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pq)

# Keeps what it was handed; answers with $FAKE_REPLY, or plays $FAKE_STREAM.
CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_DIR"]
open(f"{d}/{len(os.listdir(d)):02}", "w").write(json.dumps({"argv": sys.argv, "in": sys.stdin.read()}))
print(os.environ.get("FAKE_STREAM") or json.dumps({"type": "result", "subtype": "success", "result": os.environ["FAKE_REPLY"],
                                                   "total_cost_usd": 0.1, "modelUsage": {"m": {}}}))
'''
CONFIG = {
    "plan": {"week_usd": 700, "shares": {"birds": 10}},
    "queues": {"birds": {"entries": ["notes", "queue/entries"], "dir": "queue", "priorities": "says", "written": "plan.md"}, "unpaid": {"entries": [], "dir": "queue"}},
    "limits": {"priced_queue": {"usd_per_call": 1, "seconds_per_call": 60, "entry_chars": 60}},
}
PRICES = {"count": {"what": "one count", "usd": 0, "minutes": 2, "guess": False, "from": "timed"},
          "visit": {"what": "one visit", "usd": 4, "guess": True, "from": "a guess"},
          "letter": {"what": "one letter", "usd": 0.5, "guess": False, "from": "the last ten"}}


def item(n, uses=None, **kw):
    return {"n": n, "kind": "breadth", "run": f"look at {n}", "uses": uses or {"letter": 1}, "reads": [], "why": "new", **kw}


def order(*items, **kw):
    return "Here it is:\n" + json.dumps({"order": items, "note": "a bet", **kw})


PLAN = """# A plan

| heron | named in a table, which is not the order |

1. **owl.** The owl first,
   then photo while it is light.
2. Not herons, not a-heron, but the [heron](notes/2026-01-02-heron.md).

The wren is only in prose.
"""
REFUSED = json.dumps({"type": "assistant", "request_id": "req_A", "message": {"model": "m", "stop_reason": "refusal"}})


class QueueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name)) / "st"
        self.calls, tool = self.root.parent / "calls", self.root.parent / "claude"
        for d in (self.root / ".git", self.root / "notes", self.root / "queue/entries", self.calls):
            d.mkdir(parents=True)
        (self.root / "notes/README.md").write_text("# How to add a note")
        (self.root / "notes/heron.md").write_text("# Where the heron sleeps\n\nNobody has looked. " + "x" * 80 + "TAIL")
        (self.root / "notes/photo.jpg").write_bytes(b"\xff\xd8\xff\xe0")
        (self.root / "queue/entries/owl").write_text("an owl, no heading")
        (self.root / "queue/prices.json").write_text(json.dumps(PRICES))
        tool.write_text(CLAUDE)
        tool.chmod(0o755)
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(CLAUDE_STATE_REPO=str(self.root), HOME=str(self.root.parent), PRICED_QUEUE_CLAUDE=str(tool), FAKE_DIR=str(self.calls),
                          FAKE_REPLY=order(item(3, {"visit": 2, "count": 3}), item(1), item(2)))
        patch = mock.patch.object(pq.config, "load", lambda *a: CONFIG)
        patch.start()
        self.addCleanup(patch.stop)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = pq.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def now(self):
        return json.loads(self.run_main("show", "birds", "--json")[1])

    def handed(self):
        return [json.loads(p.read_text()) for p in sorted(self.calls.iterdir())]

    def test_every_file_is_an_entry_and_shows_before_any_ranking(self):
        got = self.now()
        self.assertEqual([(e["entry"], e["title"]) for e in got["unranked"]], [
            ("notes/heron.md", "Where the heron sleeps"), ("notes/photo.jpg", "photo.jpg"), ("queue/entries/owl", "owl")])
        self.assertEqual((got["entries"], got["ranked"], self.handed()), ([], None, []))

    def test_the_share_is_a_percent_of_the_plan_week(self):
        self.assertEqual(self.now()["share"], {"percent": 10, "week_usd": 70, "day_usd": 10})

    def test_the_model_orders_and_the_script_prices(self):
        self.assertEqual(self.run_main("rank", "birds")[0], 0)
        got = self.now()
        self.assertEqual([(e["entry"], e["usd"], e["guessed_usd"], e["minutes"]) for e in got["entries"]], [
            ("queue/entries/owl", 8, 8, 6), ("notes/heron.md", 0.5, 0, 0), ("notes/photo.jpg", 0.5, 0, 0)])
        self.assertEqual((got["usd"], got["guessed_usd"], got["minutes"], got["unranked"]), (9, 8, 6, []))

    def test_the_session_can_do_nothing_and_a_cut_is_said(self):
        self.run_main("rank", "birds")
        (call,) = self.handed()
        for flag in ("--tools", "--setting-sources"):
            self.assertEqual(call["argv"][call["argv"].index(flag) + 1], "")
        self.assertIn("Where the heron sleeps", call["in"])
        self.assertNotIn("TAIL", call["in"])
        self.assertRegex(call["in"], r"cut here: \d+ more")
        self.assertNotIn("How to add a note", call["in"])

    def test_the_default_model_is_named_in_full(self):
        self.run_main("rank", "birds")
        (call,) = self.handed()
        self.assertEqual(call["argv"][call["argv"].index("--model") + 1], "claude-opus-5-5")  # `opus` alone is the newest
        self.assertEqual(self.now()["by"], "claude-opus-5-5 high")

    def test_nothing_new_costs_nothing(self):
        self.run_main("rank", "birds")
        self.run_main("rank", "birds")
        self.assertEqual(len(self.handed()), 1)
        self.run_main("rank", "birds", "--again")
        self.assertEqual(len(self.handed()), 2)

    def test_a_run_is_counted_and_read_by_the_next_ranking(self):
        self.run_main("rank", "birds")
        self.assertEqual(self.run_main("ran", "birds", "notes/heron.md", "--usd", "0.7", "--found", "it sleeps\nin the reeds")[0], 0)
        heron = next(e for e in self.now()["entries"] if e["entry"] == "notes/heron.md")
        self.assertEqual((heron["runs"], heron["spent_usd"]), (1, 0.7))
        self.run_main("rank", "birds")
        self.assertIn("$0.70: it sleeps in the reeds", self.handed()[1]["in"])

    def test_a_done_entry_leaves_and_a_new_file_joins(self):
        self.run_main("rank", "birds")
        self.run_main("ran", "birds", "queue/entries/owl", "--usd", "1", "--found", "seen", "--done")
        (self.root / "notes/wren.md").write_text("# A wren")
        got = self.now()
        self.assertEqual([e["entry"] for e in got["entries"]], ["notes/heron.md", "notes/photo.jpg"])
        self.assertEqual(got["usd"], 1)
        self.assertEqual([e["entry"] for e in got["unranked"]], ["notes/wren.md"])

    def test_a_page_a_run_left_is_not_an_entry(self):
        for name in ("page", "page-2", "mine"):
            (self.root / f"notes/{name}.md").write_text(f"# {name}")
        (self.root / "queue" / pq.LEDGER).write_text(
            json.dumps({"ts": "2026-01-01T00:00:00Z", "event": "start"}) + "\n" + json.dumps({"event": "end", "kept": [
                "notes/heron.md: its 2 commits on local branch b in /c, not pushed; its page notes/page.md; its page notes/page-2.md",
                "notes/photo.jpg: its 1 commit on local branch d in /c, not pushed"]}) + "\n")
        self.assertEqual([e["entry"] for e in self.now()["unranked"]],
                         ["notes/heron.md", "notes/mine.md", "notes/photo.jpg", "queue/entries/owl"])

    def test_an_unusable_reply_keeps_the_old_ranking(self):
        self.run_main("rank", "birds")
        before = (self.root / "queue/queue.json").read_text()
        for name, reply in {
            "no JSON": "I would rather not say", "one left out": order(item(1), item(2)), "one twice": order(item(1), item(1), item(2)),
            "a price that is not there": order(item(1, {"yacht": 1}), item(2), item(3)),
            "half a unit": order(item(1, {"visit": 0.5}), item(2), item(3)), "a true unit": order(item(1, {"visit": True}), item(2), item(3)),
            "no reason": order(item(1, why=""), item(2), item(3)), "a new kind": order(item(1, kind="hunch"), item(2), item(3)),
            "a list": "{" + json.dumps([1, 2]) + "}",
        }.items():
            with self.subTest(name):
                os.environ["FAKE_REPLY"] = reply
                code, out, err = self.run_main("rank", "birds", "--again")
                self.assertEqual(code, 0)
                self.assertIn("not ranked", err)
                self.assertIn("the reply cannot be used", out)
                self.assertIn("the last good ranking's", out)
                self.assertIn("owl", out)
                self.assertEqual((self.root / "queue/queue.json").read_text(), before)

    def test_a_refusal_is_logged_shown_and_never_sent_again(self):
        self.run_main("rank", "birds")
        before = (self.root / "queue/queue.json").read_text()
        shapes = {
            "message": {"type": "assistant", "request_id": "req_A", "message": {"model": "m", "stop_reason": "refusal", "stop_details": {"category": "c"}}},
            "fallback": {"type": "system", "subtype": "model_refusal_no_fallback", "request_id": "req_A", "api_refusal_category": "c"},
            "result": {"type": "result", "subtype": "success", "stop_reason": "refusal", "request_id": "req_A", "result": order(item(1), item(2), item(3))},
        }
        for n, (name, event) in enumerate(shapes.items(), 2):
            with self.subTest(name):
                (self.root / "notes/heron.md").write_text(f"# Heron, version {n}")
                os.environ["FAKE_STREAM"] = json.dumps(event)
                for again in ((), (), ("--again",)):
                    code, out, err = self.run_main("rank", "birds", *again)
                    self.assertEqual(code, 0)
                    self.assertIn("the last good ranking's", out)
                    self.assertIn("req_A", err)
                    self.assertIn("req_A", out)
                self.assertEqual(len(self.handed()), n)
                self.assertEqual((self.root / "queue/queue.json").read_text(), before)
        log = [json.loads(x) for x in (self.root / "state/global/metrics/headless-runs/priced-queue.jsonl").read_text().splitlines()]
        self.assertEqual([(r["outcome"], r.get("request_id")) for r in log], [("success", None)] + [("refusal", "req_A")] * 3)
        rows = pq.refusals.recent(str(self.root / "state/global"))
        self.assertEqual(sorted((r["request_id"], r["mode"], r["form"], r["category"]) for r in rows), [
            ("req_A", "headless", "fallback", "c"), ("req_A", "headless", "stopped", "c"), ("req_A", "headless", "stopped", "unknown")])
        del os.environ["FAKE_STREAM"]
        (self.root / "notes/heron.md").write_text("# Another heron")
        self.assertEqual(self.run_main("rank", "birds")[0], 0)
        self.assertIsNone(self.now()["refused"])

    def test_an_error_from_the_model_is_no_ranking(self):
        os.environ["FAKE_STREAM"] = json.dumps({"type": "result", "is_error": True, "result": "usage limit"})
        code, out, err = self.run_main("rank", "birds", "--json")
        self.assertEqual(code, 0)
        self.assertIn("usage limit", err)
        self.assertIn("usage limit", json.loads(out)["failed"])

    def test_the_accounts_usage_limit_is_told_apart_from_another_failure(self):
        os.environ["FAKE_STREAM"] = json.dumps({"type": "result", "is_error": True, "api_error": "usage_limit_reached",
                                                "result": "You've hit your weekly limit"})
        with self.assertRaises(pq.Limited):
            pq.ask("text", "claude-fable-5-2", "high")

    def test_with_no_ranking_the_written_order_stands_and_is_named(self):
        (self.root / "notes/heron.md").rename(self.root / "notes/2026-01-02-heron.md")
        (self.root / "notes/wren.md").write_text("# A wren")
        (self.root / "plan.md").write_text(PLAN)
        os.environ["FAKE_STREAM"] = REFUSED
        code, out, _ = self.run_main("rank", "birds")
        self.assertEqual(code, 0)
        self.assertIn("req_A", out)
        self.assertIn("the written one, from plan.md", out)
        got = self.now()
        self.assertEqual((got["order"], [(e["entry"], e["placed"]) for e in got["unranked"]]), ("written", [
            ("queue/entries/owl", "written"), ("notes/photo.jpg", "written"), ("notes/2026-01-02-heron.md", "written"), ("notes/wren.md", "path")]))
        self.run_main("ran", "birds", "queue/entries/owl", "--usd", "1", "--found", "seen")
        last = self.now()["unranked"][-1]  # one run on each before a second on any
        self.assertEqual((last["entry"], last["runs"], last["spent_usd"]), ("queue/entries/owl", 1, 1))

    def test_with_nothing_written_either_the_order_is_by_path(self):
        os.environ["FAKE_REPLY"] = "no"
        code, out, _ = self.run_main("rank", "birds")
        self.assertEqual((code, self.now()["order"]), (0, "path"))
        self.assertIn("by path", out)

    def test_an_unusable_queue_is_an_error(self):
        (self.root / "queue/prices.json").write_text("{")
        self.assertEqual(self.run_main("rank", "birds")[0], 1)
        self.assertEqual(self.handed(), [])

    def test_a_refused_text_is_not_sent_again_under_a_new_prompt(self):
        os.environ["FAKE_STREAM"] = REFUSED
        self.run_main("rank", "birds")
        prompt = self.root.parent / "prompt.md"
        prompt.write_text("Another prompt.")
        with mock.patch.object(pq, "PROMPT", prompt):
            _, out, _ = self.run_main("rank", "birds", "--model", "other")
        self.assertIn("req_A", out)
        self.assertEqual(len(self.handed()), 1)

    def test_a_stated_priority_is_read_first_and_answered(self):
        self.run_main("rank", "birds")
        self.assertNotIn("Stated priority", self.handed()[0]["in"])
        says = self.root / "says"
        says.mkdir()
        (says / "README.md").write_text("how to add one")
        (says / "a.txt").write_text("herons before anything")
        (says / "b.md").write_text("# No photos")
        self.assertEqual([(p["title"], p["state"]) for p in self.now()["priorities"]], [("a.txt", "not read yet"), ("No photos", "not read yet")])
        items = item(1), item(3), item(2)
        for bad in ({}, {"priorities": [{"n": 1, "moved": "x"}]}, {"priorities": [{"n": 1, "moved": "x"}, {"n": 2, "moved": " "}]},
                    {"priorities": [{"n": n, "moved": "x"} for n in (1, 2, 2)]}):
            with self.subTest(bad):
                os.environ["FAKE_REPLY"] = order(*items, **bad)
                self.assertIn("cannot be used", self.run_main("rank", "birds")[2])
        os.environ["FAKE_REPLY"] = order(*items, priorities=[{"n": 2, "moved": "photo fell"}, {"n": 1, "moved": "heron rose"}])
        _, out, err = self.run_main("rank", "birds")
        self.assertEqual(err, "")
        self.assertIn("a.txt: heron rose", out)
        sent = self.handed()[-1]["in"]
        self.assertTrue(sent.startswith("# Stated priority 1: says/a.txt\n\nherons before anything"))
        self.assertNotIn("how to add one", sent)
        (says / "a.txt").write_text("owls before anything")
        (says / "b.md").unlink()
        self.assertEqual([(p["file"], p["state"], p["moved"]) for p in self.now()["priorities"]], [
            ("says/a.txt", "changed since", "heron rose"), ("says/b.md", "removed since", "photo fell")])

    def test_usage(self):
        for args in (["show", "fish"], ["show", "unpaid"], ["ran", "birds", "notes/none.md", "--usd", "1", "--found", "x"],
                     ["ran", "birds", "notes/heron.md", "--usd", "-1", "--found", "x"], ["ran", "birds", "notes/heron.md", "--usd", "nan", "--found", "x"]):
            with self.subTest(args), self.assertRaises(SystemExit) as e:
                self.run_main(*args)
            self.assertEqual(e.exception.code, 2)


class ShippedTest(unittest.TestCase):
    def test_every_queue_has_a_share_and_together_they_fit_the_week(self):
        shares = pq.config.get("plan.shares")
        names = [k for k, v in pq.config.get("queues").items() if isinstance(v, dict)]
        self.assertTrue(names)
        self.assertLessEqual(set(names), set(shares))
        self.assertTrue(all(0 <= v <= 100 for v in shares.values()))
        self.assertLessEqual(sum(shares.values()), 100)


if __name__ == "__main__":
    unittest.main()
