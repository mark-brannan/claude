#!/usr/bin/env python3
# Tests for paced-run. Run: python3 bin/paced-run.test.py
# Fakes stand in for claude, gh and back-translate, and a local bare repo for
# GitHub, so no call leaves the machine and nothing is spent.
import calendar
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
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "paced-run"
spec = importlib.util.spec_from_loader("paced_run", importlib.machinery.SourceFileLoader("paced_run", str(ENGINE)))
pr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr)

# Logs each call; FAKE_PLAY says, per call in turn, what to do: "refuse", "page",
# "lean" (a commit and a named statement) or "mute" (no report).
CLAUDE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys
d = os.environ["FAKE_DIR"]
n = len([f for f in os.listdir(d) if f.startswith("claude")])
open(f"{d}/claude{n:02}", "w").write(json.dumps({"argv": sys.argv, "in": sys.stdin.read(), "cwd": os.getcwd()}))
play = (os.environ.get("FAKE_PLAY") or "page").split(",")
act = play[n] if n < len(play) else play[-1]
if act == "refuse":
    print(json.dumps({"type": "assistant", "request_id": f"req_{n}", "message": {"model": "m", "stop_reason": "refusal"}}))
    print(json.dumps({"type": "result", "subtype": "success", "result": "", "total_cost_usd": 0.25}))
    sys.exit(0)
report = {"found": f"--run {n} found a thing, dashes first", "done": False, "page": None}
if act == "page":
    out = sys.argv[sys.argv.index("--add-dir") + 1]
    open(f"{out}/notes.md", "w").write("# Notes\n\nA page.\n")
    report["page"] = "notes.md"
if act == "lean":
    open("Thing.lean", "w").write("theorem t : True := trivial\n")
    subprocess.run(["git", "add", "Thing.lean"], check=True)
    subprocess.run(["git", "commit", "-qm", "add t"], check=True)
    report.update(title="lean: add t", body="Adds t.", targets=[{"package": ".", "target": "Thing:t"}])
result = "" if act == "mute" else "Done.\n" + json.dumps(report)
print(json.dumps({"type": "result", "subtype": "success", "result": result, "total_cost_usd": 1.25}))
'''
GH = '''#!/bin/sh
echo "$@" > "$FAKE_DIR/gh"
cp "$(echo "$@" | sed 's/.*--body-file //')" "$FAKE_DIR/body"
echo https://github.com/o/r/pull/7
'''
BACK = '''#!/bin/sh
echo "$@" > "$FAKE_DIR/back"
echo "### Thing:t says nothing at all"
'''
CHECK = '''import sys
print("complexity\\n  build      1 s  ok\\n  refuto     2 s  nothing refuted")
'''
CONFIG = {
    "plan": {"week_usd": 700, "resets": "Tuesday 14:00 UTC", "shares": {"birds": 10}},
    "queues": {"birds": {"entries": ["notes"], "dir": "queue", "repo": "o/r", "clone": "CLONE",
                         "checks": ["python3", "check.py"], "effort": "high",
                         "models": {"breadth": "claude-opus-5-5", "depth": "claude-fable-5-2",
                                    "unranked": "claude-opus-5-5", "rank": "claude-fable-5-2"}}},
    "limits": {"priced_queue": {"usd_per_call": 1, "seconds_per_call": 60, "entry_chars": 600},
               "back_translate": {"usd_per_call": 1},
               "paced_run": {"usd_per_run": 6, "usd_per_day": 8, "usd_per_entry": 2, "every_hours": 24,
                             "minutes_per_run": 60, "seconds_per_entry": 60, "seconds_per_check": 60}},
}
NOW = calendar.timegm(time.strptime("2026-12-26T18:00", "%Y-%m-%dT%H:%M"))  # a Saturday; the week began Tuesday 14:00


def git(*args, cwd=None):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


class PacedRunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(os.path.realpath(tmp.name))
        self.root, self.calls, self.clone = base / "st", base / "calls", base / "clone"
        for d in (self.root / ".git", self.root / "notes", self.root / "queue", self.calls, base / "bin"):
            d.mkdir(parents=True)
        for name in ("heron", "owl", "wren"):
            (self.root / "notes" / f"{name}.md").write_text(f"# The {name}\n\nLook for it.")
        (self.root / "queue/prices.json").write_text(json.dumps({"look": {"what": "a look", "usd": 1.5, "guess": True, "from": "a guess"}}))
        self.ranked(("heron", "breadth"), ("owl", "depth"))
        git("init", "-q", "--bare", "-b", "main", str(base / "origin.git"))
        git("clone", "-q", str(base / "origin.git"), str(self.clone))
        for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
            git("config", k, v, cwd=self.clone)
        (self.clone / "check.py").write_text(CHECK)
        git("add", "check.py", cwd=self.clone)
        git("commit", "-qm", "init", cwd=self.clone)
        git("push", "-q", "origin", "main", cwd=self.clone)
        for name, text in (("claude", CLAUDE), ("gh", GH), ("back", BACK)):
            (base / "bin" / name).write_text(text)
            (base / "bin" / name).chmod(0o755)
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(CLAUDE_STATE_REPO=str(self.root), HOME=str(base), XDG_STATE_HOME=str(base / "xdg"),
                          FAKE_DIR=str(self.calls), PACED_RUN_CLAUDE=str(base / "bin/claude"),
                          PACED_RUN_GH=str(base / "bin/gh"), PACED_RUN_BACK_TRANSLATE=str(base / "bin/back"),
                          GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        self.config = json.loads(json.dumps(CONFIG))
        self.config["queues"]["birds"]["clone"] = str(self.clone)
        for target, value in ((pr.config, None), (pr.pq.config, None)):
            p = mock.patch.object(target, "load", lambda *a: self.config)
            p.start()
            self.addCleanup(p.stop)
        for p in (mock.patch.object(pr.memfloor, "refusal", lambda *a, **k: None),
                  mock.patch.object(pr.pq, "rank", self.fake_rank)):
            p.start()
            self.addCleanup(p.stop)
        self.ranks = []

    def fake_rank(self, q, a):
        self.ranks.append(a.model)

    def ranked(self, *rows):
        (self.root / "queue/queue.json").write_text(json.dumps({"ranked": "2026-12-26T00:00:00Z", "by": "claude-fable-5-2 high", "entries": [
            {"entry": f"notes/{n}.md", "title": f"The {n}", "kind": k, "run": f"look at the {n}", "reads": [], "uses": {"look": 1},
             "usd": 1.5, "guessed_usd": 1.5, "minutes": 0, "why": "new"} for n, k in rows]}))

    def run_(self, *args, now=NOW):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(pr.time, "time", lambda: now):
            code = pr.main(["birds", *args])
        return code, out.getvalue()

    def claude_calls(self):
        return [json.loads((self.calls / f).read_text()) for f in sorted(os.listdir(self.calls)) if f.startswith("claude")]

    def ledger(self):
        path = self.root / "queue" / pr.LEDGER
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def runs(self):
        path = self.root / "queue/runs.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def test_a_dry_run_says_what_it_would_take_and_does_nothing(self):
        code, out = self.run_("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("budget $6.00", out)
        self.assertIn("claude-fable-5-2  depth", out)
        self.assertIn("would take 3 of 3", out)  # two ranked at $1.50, the wren unranked at the $2 entry cap
        self.assertEqual((self.claude_calls(), self.ledger(), self.runs(), self.ranks), ([], [], [], []))

    def test_a_run_spends_in_order_and_keeps_what_each_found(self):
        os.environ["FAKE_PLAY"] = "page,lean,page"
        code, out = self.run_()
        self.assertEqual(code, 0, out)
        calls = self.claude_calls()
        self.assertEqual([c["argv"][c["argv"].index("--model") + 1] for c in calls],
                         ["claude-opus-5-5", "claude-fable-5-2", "claude-opus-5-5"])
        self.assertIn("look at the heron", calls[0]["in"])
        self.assertIn("None: the ranking does not hold this entry", calls[2]["in"])
        self.assertEqual(calls[0]["argv"][calls[0]["argv"].index("--max-budget-usd") + 1], "2.00")
        self.assertEqual(self.ranks, ["claude-fable-5-2"])
        self.assertEqual([r["entry"] for r in self.runs()], ["notes/heron.md", "notes/owl.md", "notes/wren.md"])
        self.assertIn("https://github.com/o/r/pull/7", self.runs()[1]["found"])
        body = (self.calls / "body").read_text()
        self.assertIn("Refuto ran", body)
        self.assertIn("Thing:t says nothing", body)
        self.assertIn("1 pull request, Refuto ran on 1 change of 1", out)
        self.assertEqual(len(list((self.root / "notes").glob("*-notes*.md"))), 2)  # two pages, neither over the other
        self.assertEqual([r["event"] for r in self.ledger()], ["start", "end"])

    def test_a_refusal_is_kept_skipped_and_never_sent_again(self):
        os.environ["FAKE_PLAY"] = "refuse,page"
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND)
        self.assertIn("refused: notes/heron.md, request req_0", out)
        self.assertEqual(len(self.claude_calls()), 3)  # it went on to the owl and the wren
        refused = [r for r in self.ledger() if r["event"] == "refused"]
        self.assertEqual(refused[0]["request_id"], "req_0")
        self.ranked(("heron", "breadth"))
        code, out = self.run_("--dry-run", now=NOW + pr.pace.DAY)
        self.assertIn("The heron: refused before, text unchanged", out)

    def test_the_share_or_the_spend_unreadable_spends_nothing(self):
        (self.root / "queue/runs.jsonl").write_text('{"ts": "2026-12-26T00:00:00Z", "usd": 1}\nnot a row\n')
        code, out = self.run_()
        self.assertEqual((code, self.claude_calls()), (1, []))
        self.assertIn("nothing spent: the spend cannot be read: runs.jsonl line 2", out)
        (self.root / "queue/runs.jsonl").unlink()
        del self.config["plan"]["shares"]["birds"]
        code, out = self.run_()
        self.assertEqual((code, self.claude_calls()), (1, []))
        self.assertIn("nothing spent", out)

    def test_a_bare_model_alias_spends_nothing(self):
        self.config["queues"]["birds"]["models"]["depth"] = "opus"
        code, out = self.run_()
        self.assertEqual((code, self.claude_calls()), (1, []))
        self.assertIn("full model id", out)

    def test_on_pace_spends_nothing_and_says_so(self):
        (self.root / "queue/runs.jsonl").write_text(json.dumps({"ts": "2026-12-26T12:00:00Z", "entry": "x", "usd": 50}) + "\n")
        code, out = self.run_()
        self.assertEqual((code, self.claude_calls()), (0, []))
        self.assertIn("nothing to spend", out)
        self.assertEqual(self.ledger()[-1]["event"], "end")

    def test_the_day_cap_counts_the_last_24_hours(self):
        (self.root / "queue/runs.jsonl").write_text(json.dumps({"ts": "2026-12-26T10:00:00Z", "entry": "x", "usd": 6.5}) + "\n")
        code, out = self.run_("--dry-run")
        self.assertIn("budget $1.50", out)
        self.assertIn("would take 1 of 3", out)

    def test_a_run_that_never_ended_counts_at_its_whole_budget(self):
        (self.root / "queue" / pr.LEDGER).write_text(json.dumps({"ts": "2026-12-26T10:00:00Z", "run": "a", "event": "start", "budget": 8}) + "\n")
        code, out = self.run_()
        self.assertEqual((code, self.claude_calls()), (0, []))
        self.assertIn("1 earlier run never ended", out)

    def test_the_last_run_before_the_reset_drains(self):
        monday = NOW + 2 * pr.pace.DAY  # Monday 18:00; the next run would fall after Tuesday 14:00
        _, out = self.run_("--dry-run", now=monday)
        self.assertIn("drain: $70.00 spare", out)

    def test_one_run_at_a_time(self):
        holder = Path(os.environ["XDG_STATE_HOME"]) / pr.NAME / "birds.lock"
        holder.parent.mkdir(parents=True)
        with open(holder, "w") as fd:
            pr.lock.acquire(fd)
            code, out = self.run_()
        self.assertEqual((code, self.claude_calls()), (0, []))
        self.assertIn("another run holds the lock", out)

    def test_a_refused_ranking_is_said_and_the_last_order_is_worked(self):
        def refuse(q, a):
            raise pr.pq.Refused("req_R")

        with mock.patch.object(pr.pq, "rank", refuse):
            code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND)
        self.assertIn("ranking refused, request req_R; the last order stands", out)
        self.assertEqual(len(self.claude_calls()), 3)

    def test_what_a_ranking_cost_counts_against_the_week(self):
        def costly(q, a):
            pr.jsonl.append(f"{pr.state.state_dir()}/metrics/headless-runs/{pr.pq.NAME}.jsonl",
                            {"ts": pr.when.stamp(), "total_cost_usd": 0.75})

        with mock.patch.object(pr.pq, "rank", costly):
            self.run_()
        self.assertEqual(self.ledger()[-1]["other_usd"], 0.75)
        self.assertEqual(pr.spend(self.root / "queue", NOW - pr.pace.DAY)[0], 0.75 + 3 * 1.25)


if __name__ == "__main__":
    unittest.main()
