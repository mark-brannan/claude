#!/usr/bin/env python3
# Tests for loop-back. Run: python3 bin/loop-back.test.py
# A fake claude stands in for the model, so no call leaves the machine. Every
# reading, finding, run and refusal here is invented.
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "loop-back"
spec = importlib.util.spec_from_loader("loop_back", importlib.machinery.SourceFileLoader("loop_back", str(ENGINE)))
lb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lb)

# Keeps what it was handed; plays $FAKE_STREAM when set, else answers $FAKE_REPLY.
CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_DIR"]
n = len(os.listdir(d))
open(f"{d}/{n:02}", "w").write(json.dumps({"argv": sys.argv, "in": sys.stdin.read(),
                                           "env": {k: v for k, v in os.environ.items() if "REFUSAL" in k}}))
if os.environ.get("FAKE_STREAM"):
    for ln in os.environ["FAKE_STREAM"].splitlines():
        print(ln, flush=True)
    sys.exit(0)
print(json.dumps({"type": "result", "subtype": "success", "result": os.environ["FAKE_REPLY"], "total_cost_usd": 0.05,
                  "modelUsage": {"m": {}}}))
'''

REFUSED = "\n".join(json.dumps(e) for e in [
    {"type": "stream_event", "event": {"type": "message_delta", "delta": {"stop_reason": "refusal", "stop_details": {"category": "cyber"}}}},
    {"type": "stream_event", "request_id": "req_test_1", "event": {"type": "message_stop"}}])


def seeds_reply(*seeds, note="Nothing else stood out."):
    return json.dumps({"seeds": [{"from": f, "title": t, "line": f"One line on {t}.", "body": f"What to pull at in {t}.\n\nA second paragraph."}
                                 for f, t in seeds], "note": note})


def ago(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))


class Case(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.top = Path(os.path.realpath(d.name))
        self.state, self.repo = self.top / "state-repo", self.top / "book"
        (self.state / ".git").mkdir(parents=True)
        self.seeds, self.dir = self.state / "state/book/seeds", self.state / "state/book/loop-back"
        self.seeds.mkdir(parents=True)
        (self.seeds / "README.md").write_text("# How to add one\n")
        (self.seeds / "2026-01-01-an-old-seed.md").write_text("# An old seed\n\nIt was here first.\n")
        self.pkg = self.repo / "pkg"
        self.pkg.mkdir(parents=True)
        (self.pkg / "lakefile.toml").write_text('name = "pkg"\n[[lean_lib]]\nname = "Book"\n')
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        self.readings, self.runs = self.pkg / "back-translation", self.top / "runs"
        self.runs.mkdir()
        self.calls = self.top / "calls"
        self.calls.mkdir()
        fake = self.top / "claude"
        fake.write_text(CLAUDE)
        fake.chmod(0o755)
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(CLAUDE_STATE_REPO=str(self.state), LOOP_BACK_CLAUDE=str(fake), FAKE_DIR=str(self.calls),
                          FAKE_REPLY=seeds_reply())
        os.environ.pop("FAKE_STREAM", None)
        self.cfg = {
            "loops": {"book": {"record": "book", "queue": "book", "seeds": "state/book/seeds", "dir": "state/book/loop-back",
                               "seeds_per_run": 2, "days": 7, "refusals_of": ["back-translate", "loop-back"]}},
            "records": {"book": {"repo": str(self.repo), "refuto_runs": str(self.top / "runs"), "prose": ["state/book/seeds"],
                                 "read": "state/book/read", "dir": "state/book/record"}},
            "queues": {"book": {"entries": ["state/book/seeds"], "dir": "state/book/queue"}},
            "plan": {"week_usd": 100, "shares": {"book": 10}},
            "limits": {"loop_back": {"usd_per_call": 1, "seconds_per_call": 60, "chars": 60000}}}
        patch = mock.patch.object(lb.config, "load", lambda *a: self.cfg)
        patch.start()
        self.addCleanup(patch.stop)

    def reading(self, name, ts, aloud="Worth pulling at: the bound is not in the statement.", flags=(), sha="s1"):
        row = {"ts": ts, "target": f"Book:{name}", "sha": sha, "lean": f"{name} : legs 2 = 4", "words": "Two legs make four.",
               "aloud": aloud, "flags": list(flags), "note": "", "by": "m high", "usd": 0.04}
        self.readings.mkdir(exist_ok=True)
        with open(self.readings / f"{name}.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")

    def refuto_run(self, name, started, opens=(), report=True):
        """A Refuto run record as its check script leaves one: run-info.json, and report.json once it ends."""
        d = self.runs / name
        d.mkdir()
        (d / "run-info.json").write_text(json.dumps({"parameters": {"directory": str(self.pkg)}, "started": started}))
        if report:
            (d / "report.json").write_text(report if isinstance(report, str) else json.dumps({"bindings": [], "open_statements": [
                {"subject": n, "constant": n, "refute": r, "hypotheses": {"state": "nothing-found", "findings": []}} for n, r in opens]}))

    def run_(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = lb.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def sent(self):
        return [json.loads(p.read_text()) for p in sorted(self.calls.iterdir())]

    def new_seeds(self):
        return sorted(p.name for p in self.seeds.iterdir() if p.is_file() and p.name not in ("README.md", "2026-01-01-an-old-seed.md"))

    def rows(self, name):
        f = self.dir / name
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


class SeedsTest(Case):
    def test_at_most_two_seeds_each_linked_to_its_readings(self):
        self.reading("legs_two", ago(3600))
        self.reading("legs_pos", ago(1800), flags=[{"kind": "too_weak", "why": "no bound"}])
        os.environ["FAKE_REPLY"] = seeds_reply(([1, 2], "A bound the comment claims"), ([2], "Legs at zero"), ([1], "A third thread"))
        code, out, err = self.run_("seeds", "book")
        self.assertEqual(code, 0, err)
        today = time.strftime("%Y-%m-%d", time.gmtime())
        self.assertEqual(self.new_seeds(), [f"{today}-a-bound-the-comment-claims.md", f"{today}-legs-at-zero.md"])
        text = (self.seeds / f"{today}-a-bound-the-comment-claims.md").read_text()
        self.assertTrue(text.startswith("# A bound the comment claims\n\nOne line on A bound the comment claims.\n\nWhat to pull at"))
        came = text[text.index("## Where it came from"):]
        self.assertIn("- `book:Book:legs_two`, read back ", came)
        self.assertIn("- `book:Book:legs_pos`, read back ", came)
        self.assertIn("1 flag: the row of that time in `pkg/back-translation/legs_pos.jsonl` in the book checkout", came)
        self.assertIn("An agent's seed", text)
        self.assertIn("1 more past the cap of 2 were left out.", out)
        row = self.rows("harvested.jsonl")[0]
        self.assertEqual((row["outcome"], len(row["readings"]), len(row["seeds"])), ("seeded", 2, 2))

    def test_what_is_sent_names_the_cap_the_old_seeds_and_no_tools(self):
        self.reading("legs_two", ago(60))
        self.run_("seeds", "book")
        call = self.sent()[0]
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--model") + 1], "claude-opus-5-5")
        self.assertIn("at most 2 threads", argv[argv.index("--system-prompt") + 1])
        self.assertNotIn("<most>", argv[argv.index("--system-prompt") + 1])
        self.assertIn("- An old seed", call["in"])
        self.assertNotIn("How to add one", call["in"])
        self.assertIn("# Read-back 1: book:Book:legs_two", call["in"])
        self.assertEqual(call["env"]["CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK"], "1")

    def test_a_reading_is_handed_over_once(self):
        self.reading("legs_two", ago(3600))
        self.run_("seeds", "book")
        code, out, _ = self.run_("seeds", "book")
        self.assertEqual((code, len(self.sent())), (0, 1))
        self.assertIn("No read-back since the last call", out)
        self.reading("legs_two", ago(60), aloud="A new thought.", sha="s2")
        self.run_("seeds", "book")
        self.assertEqual(len(self.sent()), 2)
        self.assertIn("A new thought.", self.sent()[1]["in"])
        self.assertNotIn("the bound is not in the statement", self.sent()[1]["in"])

    def test_no_thread_is_a_good_answer(self):
        self.reading("legs_two", ago(60))
        code, out, _ = self.run_("seeds", "book")
        self.assertEqual(code, 0)
        self.assertIn("No thread was worth a seed.", out)
        self.assertEqual(self.new_seeds(), [])
        self.assertEqual(self.rows("harvested.jsonl")[0]["outcome"], "none")

    def test_a_seed_never_takes_the_place_of_another(self):
        today = time.strftime("%Y-%m-%d", time.gmtime())
        (self.seeds / f"{today}-legs-at-zero.md").write_text("mine")
        self.reading("legs_two", ago(60))
        os.environ["FAKE_REPLY"] = seeds_reply(([1], "Legs at zero"))
        self.run_("seeds", "book")
        self.assertEqual((self.seeds / f"{today}-legs-at-zero.md").read_text(), "mine")
        self.assertIn(f"{today}-legs-at-zero-2.md", self.new_seeds())

    def test_an_unusable_reply_keeps_nothing_and_the_readings_wait(self):
        self.reading("legs_two", ago(60))
        for reply in ("not json", seeds_reply(([2], "Out of range")), json.dumps({"seeds": [{"from": [1], "title": "", "line": "x", "body": "y"}]})):
            with self.subTest(reply=reply):
                os.environ["FAKE_REPLY"] = reply
                code, _, err = self.run_("seeds", "book")
                self.assertEqual(code, 1)
                self.assertIn("the reply cannot be used", err)
                self.assertEqual((self.new_seeds(), self.rows("harvested.jsonl")), ([], []))
        os.environ["FAKE_REPLY"] = seeds_reply()
        self.assertEqual(self.run_("seeds", "book")[0], 0)
        self.assertEqual(len(self.rows("harvested.jsonl")), 1)

    def test_a_refusal_is_logged_and_its_readings_never_sent_again(self):
        self.reading("legs_two", ago(60))
        os.environ["FAKE_STREAM"] = REFUSED
        code, out, err = self.run_("seeds", "book")
        self.assertEqual(code, 3)
        self.assertIn("req_test_1", out)
        self.assertIn("refused, cyber, req_test_1", err)
        self.assertEqual([self.rows("harvested.jsonl")[0][k] for k in ("outcome", "request_id")], ["refused", "req_test_1"])
        logged = list((self.state / "state/global/metrics/refusals").rglob("*.jsonl"))
        self.assertEqual(json.loads(logged[0].read_text().splitlines()[0])["title"], "loop-back seeds book")
        code, out, _ = self.run_("seeds", "book")
        self.assertEqual((code, len(self.sent())), (0, 1))

    def test_what_does_not_fit_waits_for_the_next_call(self):
        self.cfg["limits"]["loop_back"]["chars"] = 400
        self.reading("legs_two", ago(3600))
        self.reading("legs_pos", ago(60))
        code, out, _ = self.run_("seeds", "book")
        self.assertIn("1 newer read-backs did not fit", out)
        self.assertNotIn("legs_pos", self.sent()[0]["in"])
        self.run_("seeds", "book")
        self.assertIn("legs_pos", self.sent()[1]["in"])

    def test_a_dry_run_sends_and_writes_nothing(self):
        self.reading("legs_two", ago(60))
        code, out, _ = self.run_("seeds", "book", "--dry-run")
        self.assertEqual((code, self.sent(), self.rows("harvested.jsonl")), (0, [], []))
        self.assertIn("# Read-back 1: book:Book:legs_two", out)

    def test_readings_kept_in_the_state_repo_link_relatively(self):
        self.cfg["records"]["book"]["back_translation"] = "state/book/back-translation"
        self.readings = self.state / "state/book/back-translation"
        self.reading("legs_two", ago(60))
        os.environ["FAKE_REPLY"] = seeds_reply(([1], "Legs"))
        self.run_("seeds", "book")
        text = (self.seeds / self.new_seeds()[0]).read_text()
        self.assertIn("in [legs_two.jsonl](../back-translation/legs_two.jsonl)", text)


class WeekTest(Case):
    def setUp(self):
        super().setUp()
        os.environ["FAKE_REPLY"] = "# What repeats\n\nThe bound is left out twice.\n\n## Changes to propose\n\nNothing."

    def red(self):
        self.reading("legs_two", ago(3600), flags=[{"kind": "too_weak", "why": "no bound"}])
        self.reading("legs_old", "2000-01-01T00:00:00Z", flags=[{"kind": "false", "why": "an old flag"}])
        kept = self.seeds / "prose-check"
        kept.mkdir()
        finding = {"ts": ago(600), "file": "2026-01-01-an-old-seed.md", "title": "An old seed", "seed_sha": "x", "sha": "y", "by": "m",
                   "claim": "c", "note": "", "usd": 0.1, "cut": 0, "web": False, "risk": "high",
                   "questions": {"known": "Is it already known?"},
                   "answers": {"known": {"answer": "yes", "why": "a textbook result", "sources": []}}}
        (kept / "2026-01-01-an-old-seed.md.jsonl").write_text(json.dumps(finding) + "\n")
        record = self.state / "state/book/record"
        record.mkdir(parents=True)
        (record / "record.json").write_text(json.dumps({"statements": [
            {"id": "book:Book:legs_two", "checks": [{"check": "refuto", "ts": ago(900), "result": "refuted", "incomplete": False,
                                                     "flags": [{"kind": "refuted", "why": "a counterexample"}]}]},
            {"id": "book:Book:legs_pos", "checks": [{"check": "refuto", "ts": ago(900), "result": "ran out of time", "incomplete": True, "flags": []},
                                                    {"check": "refuto", "ts": "2000-01-01T00:00:00Z", "result": "refuted", "incomplete": False,
                                                     "flags": [{"kind": "refuted", "why": "old"}]}]}]}))
        queue = self.state / "state/book/queue"
        queue.mkdir(parents=True)
        (queue / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in [
            {"ts": ago(1200), "entry": "state/book/seeds/2026-01-01-an-old-seed.md", "usd": 1.5, "found": "Nothing to keep: a dead end."},
            {"ts": ago(700), "entry": "state/book/seeds/2026-01-01-an-old-seed.md", "usd": 0.5, "found": "Proved it.", "done": True}]))
        lb.refusals.record(str(self.state / "state/global"), "s1", [
            {"ts": ago(300), "request_id": "req_a", "category": "cyber", "title": "back-translate Book:legs_two"},
            {"ts": ago(300), "request_id": "req_b", "category": "cyber", "title": "pr-judge 12"}])

    def test_nothing_in_red_is_a_page_with_no_call(self):
        code, out, _ = self.run_("week", "book")
        self.assertEqual((code, self.sent()), (0, []))
        self.assertIn("Nothing in red since", out)
        pages = list((self.dir / "weeks").iterdir())
        self.assertEqual(len(pages), 1)
        self.assertEqual(self.rows("weeks.jsonl")[0]["outcome"], "empty")

    def test_everything_in_red_is_counted_and_handed_over(self):
        self.red()
        code, out, err = self.run_("week", "book")
        self.assertEqual(code, 0, err)
        self.assertIn("| Read-back flags | 1 |", out)
        self.assertIn("| Prose-check findings, medium or high | 1 |", out)
        self.assertIn("| Refuto: refuted, found something, ran out of time | 1, 0, 1 |", out)
        self.assertIn("| Runs, and those done | 2, 1 |", out)
        self.assertIn("| API refusals | 1 |", out)
        told = self.sent()[0]["in"]
        for said in ("book:Book:legs_two", "too_weak: no bound", "Is it already known? yes: a textbook result", "refuted; refuted: a counterexample",
                     "Nothing to keep: a dead end.", "back-translate Book:legs_two, category cyber"):
            self.assertIn(said, told)
        for left in ("an old flag", "pr-judge", "old\n"):
            self.assertNotIn(left, told)
        self.assertIn("## What repeats", out)
        self.assertNotIn("\n# What repeats", out)
        self.assertIn("changes nothing", out)
        system = self.sent()[0]["argv"][self.sent()[0]["argv"].index("--system-prompt") + 1]
        self.assertIn("## Changes to propose", system)

    def test_a_page_stands_for_a_week_and_again_rewrites_its_window(self):
        self.red()
        self.run_("week", "book")
        code, out, _ = self.run_("week", "book")
        self.assertEqual((code, len(self.sent())), (0, 1))
        self.assertIn("stands until", out)
        code, out, _ = self.run_("week", "book", "--again")
        self.assertEqual((code, len(self.sent())), (0, 2))
        self.assertEqual(len(list((self.dir / "weeks").iterdir())), 2)
        first, second = self.rows("weeks.jsonl")
        self.assertEqual(first["since"], second["since"])
        # The page being rewritten is not the page before it: there is none.
        self.assertNotIn("# The page before this one", self.sent()[1]["in"])

    def test_again_reads_the_page_of_the_window_before(self):
        self.red()
        self.run_("week", "book")
        rows = self.rows("weeks.jsonl")
        rows[0]["ts"] = ago(8 * 86400)
        (self.dir / "weeks.jsonl").write_text(json.dumps(rows[0]) + "\n")
        self.run_("week", "book")
        self.run_("week", "book", "--again")
        told = self.sent()[2]["in"]
        self.assertIn("# The page before this one", told)
        self.assertIn(f"# In red: {rows[0]['since'][:10]}", told.partition("# The page before this one")[2])

    def test_flags_of_readings_refused_to_seeds_are_counted_and_not_sent(self):
        self.reading("legs_two", ago(3600), flags=[{"kind": "too_weak", "why": "a refused why"}])
        os.environ["FAKE_STREAM"] = REFUSED
        self.assertEqual(self.run_("seeds", "book")[0], 3)
        del os.environ["FAKE_STREAM"]
        self.reading("legs_pos", ago(60), flags=[{"kind": "false", "why": "a new flag"}])
        code, out, _ = self.run_("week", "book")
        self.assertEqual((code, len(self.sent())), (0, 2))
        self.assertIn("| Read-back flags | 2 |", out)
        told = self.sent()[1]["in"]
        self.assertIn("a new flag", told)
        self.assertIn("1 more, of read-backs the API refused", told)
        self.assertIn("loop-back seeds book, category cyber", told)
        self.assertNotIn("a refused why", told)

    def test_a_week_of_held_flags_alone_makes_no_call(self):
        self.reading("legs_two", ago(3600), flags=[{"kind": "too_weak", "why": "a refused why"}])
        self.dir.mkdir(parents=True)
        (self.dir / "harvested.jsonl").write_text(json.dumps(
            {"ts": ago(60), "readings": [lb.readings(lb.Loop("book"))[0]["key"]], "seeds": [], "outcome": "refused"}) + "\n")
        code, out, _ = self.run_("week", "book")
        self.assertEqual((code, self.sent()), (0, []))
        self.assertIn("counted above, not sent", out)

    def test_a_week_cut_to_fit_says_so_and_keeps_every_section(self):
        self.red()
        for n in range(40):
            self.reading(f"many_{n}", ago(120), flags=[{"kind": "too_weak", "why": "x" * 200}])
        self.cfg["limits"]["loop_back"]["chars"] = 3000
        code, out, _ = self.run_("week", "book")
        self.assertEqual(code, 0)
        self.assertIn("Cut to fit limits.loop_back.chars", out)
        self.assertIn("Read-back flags,", out.partition("Cut to fit")[2])
        self.assertNotIn("Runs and what each found,", out.partition("Cut to fit")[2])
        told = self.sent()[0]["in"]
        self.assertIn("Nothing to keep: a dead end.", told)
        self.assertIn("back-translate Book:legs_two, category cyber", told)
        self.assertTrue(self.rows("weeks.jsonl")[0]["cut"]["Read-back flags"] > 0)

    def test_the_next_page_reads_from_the_last(self):
        self.red()
        self.run_("week", "book")
        rows = self.rows("weeks.jsonl")
        rows[0]["ts"] = ago(8 * 86400)
        (self.dir / "weeks.jsonl").write_text(json.dumps(rows[0]) + "\n")
        code, out, _ = self.run_("week", "book")
        self.assertEqual(self.rows("weeks.jsonl")[1]["since"], rows[0]["ts"])

    def test_a_refusal_leaves_the_table_and_is_not_sent_again(self):
        self.red()
        os.environ["FAKE_STREAM"] = REFUSED
        code, out, _ = self.run_("week", "book")
        self.assertEqual(code, 3)
        self.assertIn("refused this page's reading (category cyber, request `req_test_1`)", out)
        self.assertIn("| Read-back flags | 1 |", out)
        self.assertEqual(self.rows("weeks.jsonl")[0]["outcome"], "refused")
        code, _, err = self.run_("week", "book", "--again")
        self.assertEqual((code, len(self.sent())), (3, 1))
        self.assertIn("not sent again", err)
        self.cfg["loops"]["book"]["days"] = 0  # the next page is due now, and reads from where the refused one ended
        del os.environ["FAKE_STREAM"]
        self.reading("legs_pos", ago(0), flags=[{"kind": "false", "why": "a new flag"}])
        self.run_("week", "book")
        self.assertEqual(len(self.sent()), 2)
        self.assertIn("a new flag", self.sent()[1]["in"])
        self.assertNotIn("too_weak: no bound\n", self.sent()[1]["in"].partition("# The page before")[0])

    def test_a_refutation_in_a_run_the_record_has_not_caught_up_with_is_counted(self):
        # No statement-record update since the run: there is no record.json at all.
        self.refuto_run("monday", ago(3600), opens=[("legs_two", "refuted"), ("legs_pos", "nothing-found")])
        self.refuto_run("long-ago", "2000-01-01T00:00:00Z", opens=[("legs_old", "refuted")])
        code, out, err = self.run_("week", "book")
        self.assertEqual(code, 0, err)
        self.assertIn("| Refuto: refuted, found something, ran out of time | 1, 0, 0 |", out)
        self.assertNotIn("Nothing in red", out)
        told = self.sent()[0]["in"]
        self.assertIn("legs_two", told.partition("# Refuto")[2])
        self.assertNotIn("legs_old", told)
        self.assertNotIn("legs_pos", told.partition("# Refuto")[2].partition("\n# ")[0])

    def test_a_refutation_in_both_the_record_and_its_run_counts_once(self):
        started = ago(900)
        self.refuto_run("r", started, opens=[("legs_two", "refuted")])
        record = self.state / "state/book/record"
        record.mkdir(parents=True)
        (record / "record.json").write_text(json.dumps({"statements": [
            {"id": "book:Book:legs_two", "name": "legs_two", "checks": [{"check": "refuto", "ts": started, "result": "refuted",
                                                                       "incomplete": False, "flags": [{"kind": "refuted", "why": "x"}]}]}]}))
        code, out, err = self.run_("week", "book")
        self.assertIn("| Refuto: refuted, found something, ran out of time | 1, 0, 0 |", out)
        self.assertIn("book:Book:legs_two", self.sent()[0]["in"])

    def test_runs_that_cannot_be_read_are_said_and_never_read_as_clean(self):
        self.refuto_run("broken", ago(600), report="{not json")
        self.refuto_run("unfinished", ago(300), report=False)
        (self.runs / "no-info").mkdir()
        self.refuto_run("long-ago", "2000-01-01T00:00:00Z", report="{not json")
        code, out, err = self.run_("week", "book")
        self.assertEqual(code, 0, err)
        self.assertIn("| Refuto runs that could not be read | 3 |", out)
        said = out.partition("3 Refuto runs could not be read:")[2]
        self.assertIn("this is not a clean week", out)
        for name in ("broken", "unfinished", "no-info"):
            self.assertIn(name, said)
        self.assertNotIn("long-ago", out)
        self.assertNotIn("Nothing in red since", out)
        self.assertEqual(self.rows("weeks.jsonl")[0]["outcome"], "empty")

    def finish(self, name):
        (self.runs / name / "report.json").write_text(json.dumps({"bindings": [], "open_statements": [
            {"subject": "legs_two", "constant": "legs_two", "refute": "refuted", "hypotheses": {}}]}))

    def test_a_run_still_going_at_one_page_is_counted_on_the_next_and_once(self):
        self.refuto_run("slow", ago(600), report=False)
        self.assertIn("slow: no report yet", self.run_("week", "book")[1])
        self.assertEqual(self.rows("weeks.jsonl")[0]["unread"], ["slow"])
        self.finish("slow")
        self.cfg["loops"]["book"]["days"] = 0  # the next page is due now; the run started before its window
        refuted = "| Refuto: refuted, found something, ran out of time | 1, 0, 0 |"
        for argv in (("week", "book"), ("week", "book", "--again")):  # --again reads what its window's first page read
            code, out, err = self.run_(*argv)
            self.assertEqual(code, 0, err)
            self.assertIn(refuted, out)
            self.assertNotIn("not a clean week", out)
            self.assertIn("legs_two", self.sent()[-1]["in"].partition("# Refuto")[2])
        self.assertEqual(self.rows("weeks.jsonl")[-1]["unread"], [])
        self.assertNotIn(refuted, self.run_("week", "book")[1])

    def test_a_run_that_never_reports_is_named_on_two_pages_and_no_more(self):
        self.refuto_run("stopped", ago(600), report=False)
        self.run_("week", "book")
        self.cfg["loops"]["book"]["days"] = 0
        out = self.run_("week", "book")[1]
        self.assertIn("stopped: no report yet, still running or stopped (named on the page before too; not looked at again)", out)
        self.assertIn("this is not a clean week", out)
        self.assertNotIn("stopped", self.run_("week", "book")[1].partition("# The page before")[0])

    def test_no_folder_of_runs_is_said(self):
        for case in ("unnamed", "missing"):
            with self.subTest(case=case):
                if case == "unnamed":
                    del self.cfg["records"]["book"]["refuto_runs"]
                else:
                    self.cfg["records"]["book"]["refuto_runs"] = str(self.top / "nowhere")
                code, out, _ = self.run_("week", "book", "--again")
                self.assertEqual(code, 0)
                self.assertIn("| Refuto runs that could not be read | all |", out)
                self.assertIn("this is not a clean week", out)
                self.assertIn("names no refuto_runs" if case == "unnamed" else "nowhere", out)

    def test_a_failed_call_writes_no_page(self):
        self.red()
        os.environ["FAKE_STREAM"] = json.dumps({"type": "result", "subtype": "error_max_budget_usd", "is_error": True, "result": ""})
        code, _, err = self.run_("week", "book")
        self.assertEqual(code, 1)
        self.assertFalse((self.dir / "weeks.jsonl").exists())


class PromptTest(unittest.TestCase):
    def test_both_sections_and_their_replies(self):
        got = lb.prompts()
        self.assertIn("<most>", got["Seeds"])
        self.assertIn('{"seeds":', got["Seeds"])
        self.assertNotIn("This comment is not sent", got["Seeds"] + got["Week"])
        self.assertIn("You change nothing", got["Week"])

    def test_a_slug_is_plain(self):
        self.assertEqual(lb.slug("Gödel's «bound», at n = 0!"), "godel-s-bound-at-n-0")
        self.assertEqual(lb.slug("∀∃"), "seed")


if __name__ == "__main__":
    unittest.main()
