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
import needs_a_hand  # noqa: E402 -- in lib/, which paced-run put on the path

# Logs each call, with its environment's switches, where HEAD is and what the
# real branch-home-gate says of the checkout; FAKE_PLAY says, per call in turn,
# what to do: "refuse", "page", "lean" (a commit and a named statement),
# "leanmute" (the commits, then no report), "pagemute" (a page, then no
# report), "leanrefuse" (the commits, then a refusal), "leankill" (the commits
# and a page, then the job ended), "mute" (no report), "dirtymute" (files
# changed and not committed, then no report), "crash" (no output, a reason on stderr),
# "hang" (past the time limit, a child under it) or "unpriced" (a refusal with
# no cost), "limit" (the account's usage limit, nothing spent) or "leanlimit"
# (the commits, then the limit). FAKE_WORD goes into what a "lean" call leaves, at
# FAKE_WHERE. FAKE_DONE has it report done; FAKE_MOVE renames the entry file.
CLAUDE = r'''#!/usr/bin/env python3
import json, os, signal, subprocess, sys, time
d = os.environ["FAKE_DIR"]
n = len([f for f in os.listdir(d) if f.startswith("claude")])
head = subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], capture_output=True, text=True).stdout.strip()
gate = subprocess.run([sys.executable, os.environ["FAKE_GATE"], "--check"], capture_output=True, text=True).stdout.strip()
env = {k: os.environ.get(k) for k in ("CLAUDE_STOP_COMMIT", "DISABLE_PROMPT_CACHING", "CLAUDE_CODE_DISABLE_REFUSAL_RETRY", "TMPDIR")}
open(f"{d}/claude{n:02}", "w").write(json.dumps({"argv": sys.argv, "in": sys.stdin.read(), "cwd": os.getcwd(),
                                                  "head": head, "gate": gate, "env": env}))
play = (os.environ.get("FAKE_PLAY") or "page").split(",")
act = play[n] if n < len(play) else play[-1]
open(os.path.join(os.environ["TMPDIR"], "clone"), "w").write("big\n")
if os.environ.get("FAKE_MOVE") and n == 0:
    os.rename(os.environ["FAKE_MOVE"], os.environ["FAKE_MOVE"] + ".moved")
if act == "crash":
    sys.stderr.write("Error: the login has expired; run claude /login\n")
    sys.exit(1)
if act == "dirtymute":  # cut off mid-work: a tracked file changed, a new one, an ignored one, nothing committed
    open("check.py", "a").write("# more\n")
    open("Draft.lean", "w").write("theorem d : True := trivial\n")
    open(".gitignore", "a").write("build/\n")
    os.makedirs("build", exist_ok=True)
    open("build/out.olean", "w").write("x\n")
if act in ("hang", "orphan"):  # orphan: exits at once, its child left behind
    child = subprocess.Popen(["sleep", "60"])
    open(f"{d}/child{n:02}", "w").write(str(child.pid))
    if act == "hang":
        time.sleep(30)
if act == "sneak":  # a push the deny rules' text would miss
    open("sneak.txt", "w").write("x\n")
    subprocess.run(["git", "add", "sneak.txt"], check=True)
    subprocess.run(["git", "commit", "-qm", "sneak"], check=True)
    p = subprocess.run(["git", "-c", "x.y=z", "push", "origin", "HEAD:refs/heads/sneak"], capture_output=True)
    open(f"{d}/sneak{n:02}", "w").write(str(p.returncode))
if act == "unpriced":
    print(json.dumps({"type": "assistant", "request_id": f"req_{n}", "message": {"model": "m", "stop_reason": "refusal"}}))
    sys.exit(0)
report = {"found": f"--run {n} found a thing, dashes first", "done": bool(os.environ.get("FAKE_DONE")), "page": None}
if act in ("page", "pagemute", "leankill"):
    out = sys.argv[sys.argv.index("--add-dir") + 1]
    open(f"{out}/notes.md", "w").write("# Notes\n\nA page.\n")
    report["page"] = "notes.md"
if act in ("lean", "leanmute", "leanrefuse", "leankill", "leanlimit"):
    word, where = os.environ.get("FAKE_WORD", ""), os.environ.get("FAKE_WHERE", "")
    at = lambda place: f" {word}" if where == place else ""
    name = f"{word}.lean" if where == "file name" else "Thing.lean"
    def commit(text, message):
        os.makedirs(os.path.dirname(name) or ".", exist_ok=True)
        open(name, "w").write(text)
        subprocess.run(["git", "add", "-A", "."], check=True)
        subprocess.run(["git", "commit", "-qm", message], check=True)
    commit(f"theorem t : True := trivial\n--{at('added line')}\n", "add t" + at("commit message"))
    commit("theorem t : True := trivial\n", "tidy")  # the first commit is still pushed
    if where == "own branch":  # against its prompt: a branch of its own, and more on it
        subprocess.run(["git", "switch", "-q", "-c", "mine"], check=True)
        commit(f"-- {word}\n", "on a branch of its own")
    if where == "uncommitted":
        open("needed.txt", "w").write("left out\n")
    report.update(title="lean: add t" + at("title"), body="Adds t." + at("body"),
                  targets=[{"package": ".", "target": "Thing:t"}])
if act in ("refuse", "leanrefuse"):
    print(json.dumps({"type": "assistant", "request_id": f"req_{n}", "message": {"model": "m", "stop_reason": "refusal"}}))
    print(json.dumps({"type": "result", "subtype": "success", "result": "", "total_cost_usd": 0.25}))
    sys.exit(0)
if act in ("limit", "leanlimit"):  # cut down from claude 2.1.358's stream at a weekly limit
    said = "You've hit your weekly limit"
    print(json.dumps({"type": "assistant", "error": "rate_limit", "is_api_error_message": True, "api_error": "usage_limit_reached",
                      "message": {"model": "<synthetic>", "content": [{"type": "text", "text": said}]}}))
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "api_error": "usage_limit_reached",
                      "result": said, "total_cost_usd": 0 if act == "limit" else 0.5}))
    sys.exit(1)
if act == "leankill":  # the job is ended while the session runs
    os.kill(os.getppid(), signal.SIGTERM)
    time.sleep(30)
result = "" if act in ("mute", "leanmute", "pagemute", "dirtymute") else "Done.\n" + json.dumps(report)
print(json.dumps({"type": "result", "subtype": "success", "result": result, "total_cost_usd": 1.25}))
'''
# FAKE_GH_FAIL has gh fail as a rate limit would; FAKE_BACK_HANG has the read-back hang.
GH = r'''#!/bin/sh
echo "$@" > "$FAKE_DIR/gh"
cp "$(echo "$@" | sed 's/.*--body-file \([^ ]*\).*/\1/')" "$FAKE_DIR/body"
if [ -n "$FAKE_GH_FAIL" ]; then echo "HTTP 403: API rate limit exceeded" >&2; exit 1; fi
echo https://github.com/o/r/pull/7
'''
BACK = '''#!/bin/sh
echo "$@" > "$FAKE_DIR/back"
if [ -n "$FAKE_BACK_HANG" ]; then sleep 30; fi
mkdir -p "$4"
echo '{"target":"Thing:t","flags":[],"dropped":[{"why":"not so"}]}' > "$4/t.jsonl"
echo "### Thing:t says nothing at all"
'''
# FAKE_NEED names a file the checks need, FAKE_LAKE that `lake` must be on PATH.
CHECK = '''import os, shutil, sys
for bad, why in ((os.environ.get("FAKE_NEED") and not os.path.exists(os.environ["FAKE_NEED"]), "no needed file"),
                 (os.environ.get("FAKE_LAKE") and not shutil.which("lake"), "No such file or directory: 'lake'")):
    if bad:
        print(f"complexity\\n  build      0 s  FAILED\\n                  {why}")
        sys.exit(1)
print("complexity\\n  build      1 s  ok\\n  refuto     2 s  nothing refuted")
'''
CONFIG = {
    "lean_tools": {"dir": "~/lean"},
    "plan": {"week_usd": 700, "resets": "Tuesday 14:00 UTC", "shares": {"birds": 10}},
    "queues": {"birds": {"entries": ["notes"], "dir": "queue", "repo": "o/r", "clone": "CLONE",
                         "checks": ["python3", "check.py"], "effort": "high",
                         "models": {"breadth": "claude-opus-5-5", "depth": "claude-fable-5-2",
                                    "unranked": "claude-opus-5-5", "rank": "claude-fable-5-2"}}},
    "limits": {"priced_queue": {"usd_per_call": 1, "seconds_per_call": 60, "entry_chars": 600},
               "back_translate": {"usd_per_call": 1}, "back_translate_check": {"usd_per_call": 0.25, "flags": 2},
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
        (self.root / "queue" / pr.NAMES).write_text("moonshot\n")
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
        os.environ.update(CLAUDE_STATE_REPO=str(self.root), HOME=str(base), XDG_STATE_HOME=str(base / "xdg"), XDG_CACHE_HOME=str(base / "cache"),
                          FAKE_DIR=str(self.calls), PACED_RUN_CLAUDE=str(base / "bin/claude"),
                          FAKE_GATE=str(ENGINE.parent.parent / "hooks" / "branch-home-gate.py"),
                          PACED_RUN_GH=str(base / "bin/gh"), PACED_RUN_BACK_TRANSLATE=str(base / "bin/back"),
                          GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        self.config = json.loads(json.dumps(CONFIG))
        self.config["queues"]["birds"]["clone"] = str(self.clone)
        for target, value in ((pr.config, None), (pr.pq.config, None)):
            p = mock.patch.object(target, "load", lambda *a: self.config)
            p.start()
            self.addCleanup(p.stop)
        for p in (mock.patch.object(pr.memfloor, "check", lambda *a, **k: (None, "")),
                  mock.patch.object(pr.pq, "rank", self.fake_rank)):
            p.start()
            self.addCleanup(p.stop)
        self.ranks = []

    def fake_rank(self, q, a):
        self.ranks.append(a.model)

    def ranked(self, *rows, reads=()):
        (self.root / "queue/queue.json").write_text(json.dumps({"ranked": "2026-12-26T00:00:00Z", "by": "claude-fable-5-2 high", "entries": [
            {"entry": f"notes/{n}.md", "title": f"The {n}", "kind": k, "run": f"look at the {n}", "reads": list(reads), "uses": {"look": 1},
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
        kept = json.loads((self.root / "queue/back-translation/t.jsonl").read_text())  # the run's own folder is gone
        self.assertEqual(kept["dropped"], [{"why": "not so"}])
        self.assertIn("1 pull request, Refuto ran on 1 change of 1", out)
        self.assertEqual(len(list((self.root / "notes").glob("*-notes*.md"))), 2)  # two pages, neither over the other
        self.assertEqual([r["event"] for r in self.ledger()], ["start", "spent", "spent", "spent", "end"])

    def test_a_full_machine_is_waited_for_and_the_entries_still_run(self):
        os.environ["FAKE_PLAY"] = "page,page,page"
        looks = iter(["full", "full"])
        with mock.patch.object(pr.memfloor, "check", lambda *a, **k: (next(looks, None), "")), mock.patch.object(pr, "ROOM_EVERY_S", 0.01):
            code, out = self.run_()
        self.assertEqual((code, len(self.claude_calls())), (0, 3), out)

    def test_a_machine_still_full_at_the_deadline_says_it_waited(self):
        with mock.patch.object(pr.memfloor, "check", lambda *a, **k: ("full", "")), mock.patch.object(pr, "ROOM_EVERY_S", 1e9):
            code, out = self.run_()
        self.assertEqual((code, self.claude_calls()), (pr.NEEDS_A_HAND, []))
        self.assertIn("after waiting for room until the run's 60 minutes were up: full", out)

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

    def test_a_share_that_is_gone_spends_nothing_and_says_so(self):
        (self.root / "queue/runs.jsonl").write_text(json.dumps({"ts": "2026-12-26T12:00:00Z", "entry": "x", "usd": 70}) + "\n")
        code, out = self.run_()
        self.assertEqual((code, self.claude_calls()), (0, []))
        self.assertIn("nothing to spend", out)
        self.assertEqual(self.ledger()[-1]["event"], "end")

    def test_a_second_run_counts_the_last_24_hours_against_the_day_cap(self):
        (self.root / "queue" / pr.LEDGER).write_text("".join(json.dumps(
            {"ts": f"2026-12-26T{t}:00Z", "run": "a", "event": e, "budget": 6, "other_usd": 0}) + "\n" for t, e in (("09:00", "start"), ("10:30", "end"))))
        (self.root / "queue/runs.jsonl").write_text(json.dumps({"ts": "2026-12-26T10:00:00Z", "entry": "x", "usd": 6.5}) + "\n")
        code, out = self.run_("--dry-run")
        self.assertIn("budget $1.50", out)
        self.assertIn("would take 1 of 3", out)

    def test_a_step_taken_since_the_order_was_made_is_not_taken_again(self):
        rows = [("heron", "2026-12-26T01:00:00Z", 1.5), ("wren", "2026-12-26T01:00:00Z", 1.5),
                ("owl", "2026-12-25T23:00:00Z", 1.5), ("owl", "2026-12-26T02:00:00Z", 0)]  # before the order; at no cost
        (self.root / "queue/runs.jsonl").write_text("".join(json.dumps(
            {"ts": t, "entry": f"notes/{n}.md", "usd": usd, "found": "f", "done": False}) + "\n" for n, t, usd in rows))
        self.assertIn("The heron: run since this order was made", self.run_("--dry-run")[1])

        def fail(q, a):
            raise pr.pq.Failed("over its cap")

        with mock.patch.object(pr.pq, "rank", fail):
            self.run_()
        self.assertEqual([r["entry"] for r in self.runs()[len(rows):]], ["notes/owl.md"])

    def test_a_fresh_order_takes_every_entry_again(self):
        (self.root / "queue/runs.jsonl").write_text(json.dumps(
            {"ts": "2026-12-26T01:00:00Z", "entry": "notes/heron.md", "usd": 1.5, "found": "f", "done": False}) + "\n")

        def fresh(q, a):
            file = self.root / "queue/queue.json"
            file.write_text(json.dumps({**json.loads(file.read_text()), "ranked": "2026-12-26T18:00:00Z"}))

        with mock.patch.object(pr.pq, "rank", fresh):
            self.run_()
        self.assertEqual([r["entry"] for r in self.runs()[1:]], ["notes/heron.md", "notes/owl.md", "notes/wren.md"])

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

    def test_a_session_that_started_and_told_no_cost_counts_at_its_cap(self):
        self.config["limits"]["paced_run"]["seconds_per_entry"] = 2
        os.environ["FAKE_PLAY"] = "hang,unpriced,crash"
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        self.assertEqual([r["usd"] for r in self.runs()], [2.0, 2.0, 2.0])
        self.assertIn("spent $6.00 of $6.00", self.ledger()[-1]["line"])

    def test_a_session_that_dies_at_once_says_why_and_no_more_are_started(self):
        os.environ["FAKE_PLAY"] = "crash"
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        self.assertEqual(len(self.claude_calls()), 1)
        self.assertIn("(exit 1): Error: the login has expired; run claude /login", out)
        self.assertIn("stopped starting entries: the session for notes/heron.md exited before its first event", out)
        self.assertEqual([r["usd"] for r in self.runs()], [2.0])

    def test_the_accounts_usage_limit_stops_the_run_on_one_line(self):
        os.environ["FAKE_PLAY"] = "limit"
        code, out = self.run_()
        self.assertEqual((code, len(self.claude_calls()), self.runs()), (pr.NEEDS_A_HAND, 1, []), out)
        self.assertEqual(out, "stopped starting entries: the account's usage limit is reached (You've hit your weekly limit), "
                              "at notes/heron.md\n")
        self.assertIn("spent $0.00 of $6.00 on 0 entries", self.ledger()[-1]["line"])

    def test_a_session_cut_short_by_the_limit_is_recorded_and_its_work_named(self):
        os.environ["FAKE_PLAY"] = "leanlimit"
        code, out = self.run_()
        self.assertEqual((code, len(self.claude_calls()), len(out.splitlines())), (pr.NEEDS_A_HAND, 1, 1), out)
        self.assertIn("usage limit is reached", out)
        self.assertIn("on local branch paced/", out)
        self.assertEqual([(r["usd"], r["done"]) for r in self.runs()], [(0.5, False)])

    def test_a_ranking_that_meets_the_limit_starts_nothing(self):
        def limit(q, a):
            raise pr.pq.Limited("You've hit your weekly limit")

        with mock.patch.object(pr.pq, "rank", limit):
            code, out = self.run_()
        self.assertEqual((code, self.claude_calls()), (pr.NEEDS_A_HAND, []))
        self.assertEqual(out, "nothing started: the account's usage limit is reached (You've hit your weekly limit)\n")

    def test_a_session_is_told_its_time_limit_beside_its_budget(self):
        self.config["limits"]["paced_run"]["seconds_per_entry"] = 1800
        self.run_()
        self.assertIn("# Your time\n\n30 minutes: at 2026-12-26 18:30Z the session is stopped", self.claude_calls()[0]["in"])

    def test_a_sessions_scratch_is_on_disk_named_writable_and_gone_afterwards(self):
        root = pr.scratch_root("birds")
        self.assertEqual(root, self.clone.parent / "cache" / "paced-run" / "birds")
        os.environ["FAKE_PLAY"] = "page,mute"
        self.run_()
        calls = self.claude_calls()
        self.assertGreater(len(calls), 1)
        for c in calls:
            scratch = c["env"]["TMPDIR"]
            self.assertTrue(scratch.startswith(f"{root}/"), scratch)
            self.assertIn(f"# Where scratch goes\n\n{scratch}\n", c["in"])
            self.assertIn(scratch, c["argv"][c["argv"].index("--add-dir") + 1:])
        self.assertEqual(len({c["env"]["TMPDIR"] for c in calls}), len(calls))
        self.assertEqual(list(root.iterdir()), [])

    def test_what_a_killed_run_left_in_scratch_is_cleared_by_the_next(self):
        left = pr.scratch_root("birds") / "paced-run-old" / "scratch"
        left.mkdir(parents=True)
        other = pr.scratch_root("fish") / "paced-run-live"
        other.mkdir(parents=True)
        self.run_("--dry-run")
        self.assertTrue(left.exists())
        self.run_()
        self.assertFalse(left.exists())
        self.assertTrue(other.exists())

    def test_an_error_result_is_quoted(self):
        fake = self.calls / "erring"
        event = {"type": "result", "subtype": "success", "is_error": True, "result": "API Error: 400 bad flag",
                 "total_cost_usd": 0}
        fake.write_text(f"#!/bin/sh\ncat >/dev/null\nprintf '%s\\n' '{json.dumps(event)}'\n")
        fake.chmod(0o755)
        os.environ["PACED_RUN_CLAUDE"] = str(fake)
        _, out = self.run_()
        self.assertIn("no report from the session (success): API Error: 400 bad flag", out)
        self.assertNotIn("stopped starting entries", out)  # it printed an event: the next entry is tried

    def test_a_session_that_never_started_costs_nothing(self):
        os.environ["PACED_RUN_CLAUDE"] = str(self.calls / "no-such-program")
        _, out = self.run_()
        self.assertEqual([r["usd"] for r in self.runs()], [0, 0, 0])
        self.assertIn("claude did not start", out)

    def cost_log(self, name):
        path = Path(pr.state.state_dir()) / "metrics/headless-runs" / f"{name}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def test_a_call_with_no_cost_counts_at_the_call_cap(self):
        self.config["limits"]["back_translate"]["usd_per_call"] = 0.5
        for name, cap in (("priced-queue", 1), ("back-translate", 0.5)):
            self.cost_log(name).write_text('{"ts": "2026-12-26T12:00:00Z", "total_cost_usd": null}\n'
                                           '{"ts": "2026-12-26T12:00:00Z", "total_cost_usd": 0.25}\n')
            self.assertEqual(pr.headless_since(name, "2026-12-26"), cap + 0.25)

    def test_back_translates_caps_come_from_the_lean_tools_own_config(self):
        asked = []
        with mock.patch.object(pr.config, "load", lambda *a: asked.append(a[0]) or self.config):
            pr.limit("back_translate.usd_per_call")
            pr.limit("back_translate_check.flags")
            pr.limit("priced_queue.usd_per_call")
        own = (str(self.calls.parent / "lean/config.json"),)
        self.assertEqual([p for p in asked if p != pr.config.PLACES], [own, own])

    def test_no_lean_tools_here_spends_nothing(self):
        del self.config["lean_tools"]
        code, out = self.run_()
        self.assertEqual((code, self.claude_calls()), (1, []))
        self.assertIn("lean_tools.dir", out)

    def test_a_cost_log_that_cannot_be_read_spends_nothing(self):
        for name in ("priced-queue", "back-translate"):
            path = self.cost_log(name)
            path.mkdir()  # there, and not readable as a file
            code, out = self.run_()
            self.assertEqual((code, self.claude_calls(), self.ledger()), (1, [], []))
            self.assertIn(f"the spend cannot be read: {name}.jsonl", out)
            path.rmdir()

    def pushed(self):
        return subprocess.run(["git", "ls-remote", "--heads", "origin", "paced/*"], cwd=self.clone,
                              capture_output=True, text=True, check=True).stdout

    def assert_kept_local(self, word, where, check=None):
        os.environ.update(FAKE_PLAY="lean,page", FAKE_WORD=word, FAKE_WHERE=where)
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        line = next(x for x in out.splitlines() if "not pushed" in x)
        self.assertIn(check or where, line)
        self.assertNotIn(word, line)
        self.assertEqual(self.pushed(), "")
        self.assertFalse((self.calls / "gh").exists())
        self.assertIn("paced/", subprocess.run(["git", "branch", "--list", "paced/*"], cwd=self.clone,
                                               capture_output=True, text=True, check=True).stdout)
        self.assertIn("0 pull requests", self.ledger()[-1]["line"])

    def test_nothing_private_is_pushed_from_any_place(self):
        for where, said in (("title", "title"), ("body", "body"), ("commit message", "commit messages"),
                            ("added line", "added lines"), ("file name", "file names")):
            with self.subTest(where):
                self.setUp()
                self.assert_kept_local("moonshot", where, said)

    def test_each_private_string_of_the_entry_and_the_queue_is_looked_for(self):
        for word in ("notes/heron.md", "heron", "The heron", "queue"):
            with self.subTest(word):
                self.setUp()
                self.assert_kept_local(word, "body")

    def test_a_private_name_is_found_in_any_case(self):
        self.assert_kept_local("Moonshot", "body")

    def test_an_entry_file_stem_is_found_without_its_date(self):
        (self.root / "notes/heron.md").rename(self.root / "notes/2026-01-01-grey-heron.md")
        self.ranked(("2026-01-01-grey-heron", "breadth"), ("owl", "depth"))
        self.assert_kept_local("grey-heron", "body")

    def test_a_short_name_is_found_only_as_a_word(self):
        (self.root / "queue" / pr.NAMES).write_text("moonshot\nk-m\n")
        self.assert_kept_local("K-M", "body")
        for word in ("desk-mat", "k-mail", "zk-m"):
            with self.subTest(word):
                self.setUp()
                (self.root / "queue" / pr.NAMES).write_text("moonshot\nk-m\n")
                os.environ.update(FAKE_PLAY="lean,page", FAKE_WORD=word, FAKE_WHERE="body")
                _, out = self.run_()
                self.assertNotIn("not pushed", out)
                self.assertIn("1 pull request", out)

    def test_a_short_name_is_found_as_a_word_of_an_identifier(self):
        zeta = pr.pattern("zeta")
        for text in ("ZetaCircuit", "Zeta2", "myZeta", "x2zeta", "zeta_x", "theZETA", "ZETACircuit", "HTTPZeta"):
            self.assertTrue(zeta.search(text), text)
        for text in ("zetas", "bezeta", "ZETAS"):
            self.assertFalse(zeta.search(text), text)

    def test_a_name_of_several_words_is_found_with_any_separator_or_none(self):
        for name, found, missed in (
                ("grey-heron", ("GreyHeron", "grey_heron", "grey heron", "greyheron", "GREY-HERON", "grey -_heron",
                                "Grey/Heron.lean", "namespace Grey.Heron", "import Birds.Grey.Heron", "grey:heron"),
                 ("greyish heron",)),
                ("The Grey Heron", ("TheGreyHeron", "the_grey_heron", "the-grey-heron", "The\n  grey heron",
                                    "The/Grey/Heron.lean", "The.Grey.Heron"),
                 ("the grey herring",)),
                ("ab-cd", ("AbCd", "ab_cd", "ab cd", "abcd", "AB-CD", "x.abCd2", "Ab/Cd.lean", "ab.cd", "ab::cd"),
                 ("grab-cd", "ab-cdrom", "slabcdx", "abcde", "grab.cd", "ab/cdrom")),
                ("zeta", ("ZetaCircuit",), ("zetas",))):
            for text in found:
                self.assertTrue(pr.pattern(name).search(text), (name, text))
            for text in missed:
                self.assertFalse(pr.pattern(name).search(text), (name, text))

    def test_an_entry_named_in_a_module_name_is_kept_local(self):
        (self.root / "notes/heron.md").rename(self.root / "notes/2026-01-01-grey-heron.md")
        self.ranked(("2026-01-01-grey-heron", "breadth"), ("owl", "depth"))
        self.assert_kept_local("GreyHeron", "file name", "file names")

    def test_the_read_back_the_check_output_and_the_branch_name_are_looked_at(self):
        for name, word, said in (("read-back", "nothing at all", "body"), ("check output", "nothing refuted", "body"),
                                 ("branch name", "paced", "branch name")):
            with self.subTest(name):
                self.setUp()
                (self.root / "queue" / pr.NAMES).write_text(f"{word}\n")
                os.environ.update(FAKE_PLAY="lean,page")
                _, out = self.run_()
                self.assertRegex(out, rf"not pushed: a private name in the [^;]*\b{said}\b")
                self.assertEqual(self.pushed(), "")

    def test_a_name_wrapped_over_lines_is_found(self):
        for where, said, word in (("body", "body", "The\n  heron"), ("commit message", "commit messages", "The\nheron"),
                                  ("added line", "added lines", "The\n-- heron")):
            with self.subTest(where):
                self.setUp()
                self.assert_kept_local(word, where, said)

    def test_only_a_newline_ends_an_added_line(self):
        for mark in ("\x0c", "\r", "\u2028"):
            with self.subTest(repr(mark)):
                self.setUp()
                self.assert_kept_local(f"x{mark}moonshot", "added line", "added lines")

    def test_what_is_searched_is_what_is_pushed_wherever_head_went(self):
        os.environ.update(FAKE_PLAY="lean,page", FAKE_WORD="moonshot", FAKE_WHERE="own branch")
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        self.assertIn("not pushed: a private name in the added lines", out)
        self.assertIn("its 3 commits on local branch paced/", self.kept()[0])
        self.assertRegex(out, r"not pushed: a private name in the added lines; session \w+; its 3 commits on local branch paced/")
        self.assertEqual(self.pushed(), "")
        self.assertFalse((self.calls / "gh").exists())

    # ------------------------------------------------- a session cannot publish
    def test_a_session_has_no_way_to_publish_but_the_runs_own_check(self):
        os.environ["FAKE_PLAY"] = "page,lean,page"
        self.run_()
        for c in self.claude_calls():
            argv = c["argv"]
            self.assertEqual(c["head"], "")  # a detached HEAD: no branch for a Stop hook to push or ask a PR for
            self.assertEqual(c["gate"], "home: on `HEAD`")  # the real branch-home-gate has nothing to block
            self.assertEqual(c["env"]["CLAUDE_STOP_COMMIT"], "off")  # the Stop salvage's own switch
            self.assertIn("--strict-mcp-config", argv)
            denied = argv[argv.index("--disallowedTools") + 1:]
            for rule in ("Bash(git push *)", "Bash(git -C * push *)", "Bash(gh *)", "Bash(gh-agent *)"):
                self.assertIn(rule, denied[:denied.index("--add-dir")])

    def test_a_session_cannot_reach_the_agent_app(self):
        # The real gh shim, in a Claude Code session, under the session's environment, stops
        # at the missing App secret and never reaches a bare gh; so does gh-agent, called itself.
        fake = self.calls.parent / "realgh"
        fake.mkdir()
        (fake / "gh").write_text('#!/bin/sh\necho "bare gh, token [${GH_TOKEN:-}${GITHUB_TOKEN:-}], config $GH_CONFIG_DIR"\n')
        (fake / "gh").chmod(0o755)
        secret = self.calls.parent / ".config/secrets/agent-bot.env"  # the App's secret, where the shim looks by default
        secret.parent.mkdir(parents=True)
        secret.write_text("AGENT_BOT_APP_ID=1\nAGENT_BOT_PRIVATE_KEY_B64=eA==\n")
        os.environ.update(GH_TOKEN="ghp_human", GITHUB_TOKEN="ghp_human", AGENT_BOT_SECRETS=str(secret),
                          AGENT_BOT_CACHE=str(self.calls.parent / "agent-bot-token"))
        env = {**pr.no_push_env(os.environ, self.calls / "out"), "CLAUDECODE": "1",
               "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}"}
        p = subprocess.run([str(ENGINE.parent / "gh"), "issue", "create", "--title", "x"], env=env,
                           capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout), (1, ""))
        self.assertIn("gh-agent: missing", p.stderr)
        self.assertEqual(list((self.calls / "out" / ".no-gh-config").iterdir()), [])
        p = subprocess.run([str(ENGINE.parent / "gh-agent"), "issue", "create"], env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn("gh-agent: missing", p.stderr)
        self.assertEqual(p.stdout, "")

    def test_a_session_keeps_prompt_caching_and_drops_refusal_retries(self):
        self.run_()
        env = self.claude_calls()[0]["env"]
        self.assertIsNone(env["DISABLE_PROMPT_CACHING"])
        self.assertEqual(env["CLAUDE_CODE_DISABLE_REFUSAL_RETRY"], "1")

    def test_a_report_followed_by_a_reply_to_a_hook_is_still_read(self):
        report = json.dumps({"found": "it found a thing", "done": False})
        events = [{"type": "assistant", "message": {"content": [{"type": "text", "text": f"Done.\n{report}"}]}},
                  {"type": "assistant", "message": {"content": [{"type": "text", "text": "Noted; ending."}]}},
                  {"type": "result", "subtype": "success", "result": "Noted; ending.", "total_cost_usd": 1}]
        fake = self.calls / "talker"
        fake.write_text("#!/bin/sh\ncat >/dev/null\n" + "".join(f"printf '%s\\n' '{json.dumps(e)}'\n" for e in events))
        fake.chmod(0o755)
        os.environ["PACED_RUN_CLAUDE"] = str(fake)
        self.run_()
        self.assertEqual(self.runs()[0]["found"], "it found a thing")

    # ------------------------------------------------------------- its toolchain
    def tools(self, *names):
        d = self.calls.parent / "tools"
        d.mkdir(exist_ok=True)
        for n in names:
            (d / n).write_text("#!/bin/sh\n")
            (d / n).chmod(0o755)
        return d

    def test_the_checks_find_the_toolchain_the_queue_names(self):
        self.config["queues"]["birds"].update(path=[str(self.tools("lake"))], needs=["lake"])
        os.environ.update(FAKE_PLAY="lean,page", FAKE_LAKE="1")
        os.environ["PATH"] = "/usr/bin:/bin"  # a scheduler's short PATH
        code, out = self.run_()
        self.assertIn("Local checks: ok, Refuto ran", (self.calls / "body").read_text().replace(pr.OK, "ok"))

    def test_a_program_the_checks_need_missing_spends_nothing(self):
        self.config["queues"]["birds"]["needs"] = ["no-such-tool-here"]
        code, out = self.run_()
        self.assertEqual((code, self.claude_calls(), self.ledger()), (1, [], []))
        self.assertIn("not found on the PATH the run gives its checks: no-such-tool-here", out)

    # ------------------------------------------------- what is checked and kept
    def test_the_checks_see_only_what_is_committed_and_a_failed_change_is_a_draft(self):
        os.environ.update(FAKE_PLAY="lean,page", FAKE_WHERE="uncommitted", FAKE_NEED="needed.txt")
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        self.assertIn(f"Local checks: {pr.FAIL}", (self.calls / "body").read_text())
        self.assertIn("--draft", (self.calls / "gh").read_text())
        self.assertIn("its pull request is a draft", out)

    def test_done_only_when_what_it_made_landed(self):
        os.environ.update(FAKE_PLAY="lean,page,page", FAKE_DONE="1", FAKE_WHERE="uncommitted", FAKE_NEED="needed.txt")
        self.run_()
        self.assertEqual([r["done"] for r in self.runs()], [False, True, True])  # the failed change is not done

    def test_a_change_held_back_is_not_done(self):
        os.environ.update(FAKE_PLAY="lean,page", FAKE_DONE="1", FAKE_WORD="moonshot", FAKE_WHERE="body")
        self.run_()
        self.assertFalse(self.runs()[0]["done"])

    def test_a_session_cut_off_after_committing_names_its_branch(self):
        os.environ["FAKE_PLAY"] = "leanmute,page"
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND)
        self.assertIn("its 2 commits on local branch paced/", self.runs()[0]["found"])
        self.assertIn("no report: notes/heron.md", out)
        self.assertIn("its 2 commits on local branch paced/", self.kept()[0])
        self.assertRegex(out, r"no report: notes/heron.md, .*; its 2 commits on local branch paced/")
        self.assertEqual(self.pushed(), "")

    def test_what_a_session_cut_off_left_uncommitted_is_kept_and_named(self):
        os.environ["FAKE_PLAY"] = "dirtymute,page"
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        branch, = self.local_branches()
        self.assertTrue(branch.endswith("-uncommitted"), branch)
        self.assertEqual(self.kept()[0], f"kept: notes/heron.md: what it left uncommitted on local branch {branch}"
                                            f" in {self.clone}, not pushed")
        files = subprocess.run(["git", "diff", "--name-only", "origin/main", branch], cwd=self.clone,
                               capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(files, [".gitignore", "Draft.lean", "check.py"])  # the ignored build is not in it
        self.assertEqual(self.pushed(), "")

    def kept(self):
        """The run's own record of where what each session made is, however the run exited."""
        return [f"kept: {x}" for x in self.ledger()[-1]["kept"]]

    def local_branches(self):
        return subprocess.run(["git", "branch", "--list", "paced/*", "--format=%(refname:short)"], cwd=self.clone,
                              capture_output=True, text=True, check=True).stdout.split()

    def test_the_page_of_a_session_with_no_report_is_kept_and_named(self):
        os.environ["FAKE_PLAY"] = "pagemute,mute"
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        pages = list((self.root / "notes").glob("*-notes.md"))
        self.assertEqual(len(pages), 1)
        self.assertEqual(self.kept(), [f"kept: notes/heron.md: its page notes/{pages[0].name}"])
        self.assertIn(f"Kept: its page notes/{pages[0].name}.", self.runs()[0]["found"])

    def test_commits_made_before_a_refusal_are_kept_and_named(self):
        os.environ["FAKE_PLAY"] = "leanrefuse,mute"
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        self.assertIn("refused: notes/heron.md", out)
        branch, = self.local_branches()
        self.assertEqual(self.kept(), [f"kept: notes/heron.md: its 2 commits on local branch {branch} in {self.clone}, not pushed"])
        self.assertEqual(self.pushed(), "")

    def test_what_a_session_made_is_kept_and_named_when_the_job_is_ended(self):
        os.environ["FAKE_PLAY"] = "leankill"
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        self.assertIn("stopped: notes/heron.md: the job was ended", out)
        self.assertEqual(len(self.claude_calls()), 1)
        branch, = self.local_branches()
        page, = (self.root / "notes").glob("*-notes.md")
        self.assertEqual(self.kept(), [f"kept: notes/heron.md: its 2 commits on local branch {branch} in {self.clone},"
                                          f" not pushed; its page notes/{page.name}"])

    def test_commits_are_named_when_the_job_is_ended_during_the_checks(self):
        os.environ["FAKE_PLAY"] = "lean"

        def ended(*a):
            raise pr.Killed("the job was ended")

        with mock.patch.object(pr, "checks", ended):
            code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        branch, = self.local_branches()
        self.assertEqual(self.kept(), [f"kept: notes/heron.md: its 2 commits on local branch {branch} in {self.clone}, not pushed"])

    def test_a_pull_request_and_a_page_are_named_in_the_summary(self):
        os.environ["FAKE_PLAY"] = "lean,page"
        code, out = self.run_()
        self.assertEqual(code, 0, out)
        kept = self.kept()
        self.assertEqual([x.strip() for x in out.splitlines()], [self.ledger()[-1]["line"], *kept])
        self.assertRegex(kept[0], r"^kept: notes/heron.md: its 2 commits on local branch paced/\S+ in .*, "
                                  r"pull request https://github.com/o/r/pull/7$")
        self.assertRegex(kept[1], r"^kept: notes/owl.md: its page notes/\d{4}-\d\d-\d\d-notes.md$")

    def test_a_run_that_needs_a_hand_prints_only_what_needs_one(self):
        os.environ["FAKE_PLAY"] = "refuse,lean,page"
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        end = self.ledger()[-1]
        self.assertEqual(len(end["kept"]), 2)  # a pull request and a page, which need nobody
        self.assertIn("1 pull request", end["line"])
        name = "paced-run-birds"
        (self.root / f"{name}.log").write_text(f"=== 2026-12-27T03:00:00Z {name}\n{out}--- {name}: exit 10\n", encoding="utf-8")
        items = needs_a_hand._found_lines(str(self.root), name, name, "", None)
        self.assertEqual(len(items), len(end["hands"]))
        self.assertEqual([x.strip() for x in out.splitlines()], end["hands"])

    def test_the_pull_request_is_opened_as_the_agent_app_not_the_user(self):
        ran, real = [], subprocess.run

        def run(cmd, *a, **kw):
            if cmd[1:3] == ["pr", "create"]:
                ran.append(cmd[0])
                return subprocess.CompletedProcess(cmd, 0, "https://github.com/o/r/pull/7\n", "")
            return real(cmd, *a, **kw)

        os.environ["FAKE_PLAY"] = "lean,page"
        os.environ.pop("PACED_RUN_GH")
        with mock.patch.object(pr.subprocess, "run", run):
            code, out = self.run_()
        self.assertEqual((code, ran), (0, [str(ENGINE.parent / "gh-agent")]), out)

    def test_a_branch_pushed_with_no_pull_request_is_named_on_origin(self):
        os.environ.update(FAKE_PLAY="lean,page", FAKE_GH_FAIL="1")
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        branch, = self.local_branches()
        self.assertIn(f"refs/heads/{branch}", self.pushed())
        self.assertIn("no pull request: notes/heron.md: gh pr create: HTTP 403", out)
        self.assertIn("; 0 pull requests,", self.ledger()[-1]["line"])
        where = (f"its 2 commits on local branch {branch} in {self.clone},"
                 f" pushed to https://github.com/o/r/tree/{branch}, no pull request")
        self.assertEqual(self.kept()[0], f"kept: notes/heron.md: {where}")
        self.assertIn(where, self.runs()[0]["found"])

    def read_back_fails(self, **env):
        """The run, with the read-back made to fail as env says: the pull request still opens."""
        self.config["limits"]["paced_run"]["seconds_per_check"] = 2
        os.environ.update(FAKE_PLAY="lean,page", **env)
        started = time.monotonic()
        code, out = self.run_()
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(code, pr.NEEDS_A_HAND, out)
        self.assertRegex(self.kept()[0], r"^kept: notes/heron.md: .*, pull request https://github.com/o/r/pull/7$")
        self.assertIn("https://github.com/o/r/pull/7", self.runs()[0]["found"])
        return out

    def test_a_read_back_that_cannot_start_still_opens_the_pull_request(self):
        out = self.read_back_fails(PACED_RUN_BACK_TRANSLATE=str(self.calls.parent / "bin/no-such-back"))
        self.assertIn("read-back: notes/heron.md: read-back did not finish: [Errno 2]", out)

    def test_a_read_back_that_hangs_is_cut_off_and_the_pull_request_opens(self):
        out = self.read_back_fails(FAKE_BACK_HANG="1")
        self.assertIn("read-back: notes/heron.md: read-back did not finish: timed out after 2 s", out)

    def test_a_read_back_is_priced_with_its_second_checks(self):
        one = [{"package": ".", "target": "Thing:t"}]  # two readers at $1 and two checks at $0.25
        for left, read in ((2.49, False), (2.5, True)):
            with self.subTest(left=left):
                said, _, problem = pr.back_translate(self.clone, self.calls, one, left, dict(os.environ), 60)
                self.assertEqual((bool(said), "no budget left" in problem), (read, not read))

    def test_a_read_back_cut_off_is_charged_and_one_that_never_started_is_not(self):
        wt = Path(tempfile.mkdtemp(dir=self.calls))
        targets = [{"package": ".", "target": "Thing:t"}]
        os.environ["FAKE_BACK_HANG"] = "1"
        _, usd, problem = pr.back_translate(wt, wt, targets, 6, dict(os.environ), 0.5)
        self.assertEqual((usd, "timed out" in problem), (1, True), problem)
        os.environ["PACED_RUN_BACK_TRANSLATE"] = str(wt / "none")
        _, usd, problem = pr.back_translate(wt, wt, targets, 6, dict(os.environ), 0.5)
        self.assertEqual((usd, "did not finish" in problem), (0, True), problem)

    def test_a_folder_is_copied_without_its_symlinks_and_only_up_to_the_cap(self):
        base = Path(tempfile.mkdtemp(dir=self.calls))
        src, wt, into = base / "src", base / "wt", base / "into"
        for d in (src / "sub", wt):
            d.mkdir(parents=True)
        (base / "secret").write_text("s")
        (src / "a.txt").write_text("aaaa")
        (src / "b.txt").write_text("b" * 20)
        (src / "sub" / "c.txt").write_text("cc")
        os.symlink(base / "secret", src / "link")
        os.symlink(base, src / "linked-folder")
        e = pr.SimpleNamespace(entry="notes/heron.md", reads=[str(src)])
        with mock.patch.object(pr, "READ_BYTES", 10):
            [said] = pr.reads(e, self.root, wt, into)
        copy = into / "0" / "src"
        self.assertEqual(said, f"{copy} (left out of this copy: 2 symlinked, 1 over the 1e-05 MB copied)")
        self.assertEqual(sorted(str(p.relative_to(copy)) for p in copy.rglob("*")), ["a.txt", "sub", "sub/c.txt"])

    def test_what_to_read_first_is_handed_over_as_paths_that_open(self):
        self.ranked(("heron", "breadth"), ("owl", "depth"),
                    reads=["notes/owl.md", "../queue/prices.json", "check.py", "https://example.org/a", "nowhere.md"])
        self.run_()
        call = self.claude_calls()[0]
        said = call["in"].split("Read first: ", 1)[1].split("\n", 1)[0].split(", ")
        self.assertEqual([Path(x).name for x in said[:3]], ["owl.md", "prices.json", "check.py"])
        self.assertEqual(Path(said[2]).parent, self.clone / ".claude/worktrees/paced-run-birds")
        self.assertEqual(said[3:], ["https://example.org/a", "nowhere.md (not found)"])
        # The session may write wherever it may read: the state repo's files come as copies in a folder of
        # the run's own, and only that folder and the page's are added, never the queue's or the entry's.
        copies = Path(said[0]).parent.parent
        self.assertEqual(Path(said[1]).parent.parent, copies)
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--add-dir") + 1:argv.index("-n")], [str(copies.parent / n) for n in ("page", "scratch", "reads")])
        self.assertFalse([x for x in argv + said if x.startswith(str(self.root))], argv)

    # ------------------------------------------------- one entry going wrong
    def test_an_entry_renamed_during_its_session_is_kept_in_the_ledger(self):
        os.environ.update(FAKE_PLAY="page", FAKE_MOVE=str(self.root / "notes/heron.md"))
        code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND)
        self.assertIn("not recorded on notes/heron.md", out)
        self.assertEqual(self.ledger()[-1]["other_usd"], 1.25)
        self.assertEqual(len(self.runs()), 2)  # the owl and the wren still ran
        self.assertEqual(pr.spend(self.root / "queue", NOW - pr.pace.DAY)[0], 3 * 1.25)

    def test_an_odd_failure_in_one_entry_still_ends_the_run(self):
        calls = []

        def odd(*a):
            calls.append(a)
            if len(calls) == 1:
                raise TypeError("odd")

        os.environ["FAKE_PLAY"] = "page"
        with mock.patch.object(pr, "where", odd):
            code, out = self.run_()
        self.assertEqual(code, pr.NEEDS_A_HAND)
        self.assertIn("failed: notes/heron.md: TypeError: odd", out)
        self.assertEqual([r["event"] for r in self.ledger()][-1], "end")
        self.assertEqual(self.ledger()[-1]["other_usd"], 1.25)  # its session's cost, on no entry's row
        self.assertEqual(len(self.claude_calls()), 3)

    def test_targets_that_are_not_a_list_name_nothing(self):
        self.assertEqual(pr.targets_of({"targets": True}, self.clone), [])

    def test_a_run_with_no_end_counts_its_budget_or_its_rows_not_both(self):
        rows = [{"ts": "2026-12-26T10:00:00Z", "run": "a", "event": "start", "budget": 8},
                {"ts": "2026-12-26T10:30:00Z", "run": "a", "event": "spent", "entry": "x", "usd": 3, "recorded": True}]
        (self.root / "queue" / pr.LEDGER).write_text("".join(json.dumps(r) + "\n" for r in rows))
        (self.root / "queue/runs.jsonl").write_text(json.dumps({"ts": "2026-12-26T10:30:00Z", "entry": "x", "usd": 3}) + "\n")
        self.assertEqual(pr.spend(self.root / "queue", NOW - pr.pace.DAY)[0], 8)
        with open(self.root / "queue" / pr.LEDGER, "a") as f:
            f.write(json.dumps({"ts": "2026-12-26T11:00:00Z", "run": "a", "event": "spent", "entry": "y", "usd": 9,
                                "recorded": False}) + "\n")
        self.assertEqual(pr.spend(self.root / "queue", NOW - pr.pace.DAY)[0], 3 + 9)

    def test_a_timeout_kills_what_the_session_started(self):
        self.config["limits"]["paced_run"]["seconds_per_entry"] = 2
        os.environ["FAKE_PLAY"] = "hang,page"
        self.run_()
        self.assert_gone(int((self.calls / "child00").read_text()))

    def test_what_a_session_leaves_running_when_it_exits_is_ended(self):
        os.environ["FAKE_PLAY"] = "orphan,page"
        self.run_()
        self.assert_gone(int((self.calls / "child00").read_text()))

    def test_a_push_the_deny_rules_miss_still_fails(self):
        os.environ["FAKE_PLAY"] = "sneak,page"
        self.run_()
        self.assertNotEqual((self.calls / "sneak00").read_text(), "0")
        self.assertEqual(subprocess.run(["git", "ls-remote", "--heads", "origin", "sneak"], cwd=self.clone,
                                        capture_output=True, text=True, check=True).stdout, "")

    def assert_gone(self, pid):
        for _ in range(40):
            try:
                state = Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0]
            except FileNotFoundError:
                break
            if state == "Z":
                break
            time.sleep(0.05)
        else:
            self.fail(f"the session's child {pid} outlived its session")

    # --------------------------------------------------------------- the pace
    def test_a_week_of_runs_paces_evenly_and_drains_to_the_share(self):
        caps = {**self.config["limits"]["paced_run"], "usd_per_run": 50, "usd_per_day": 50, "every_hours": 24}
        qdir, first = self.root / "queue", calendar.timegm(time.strptime("2027-01-06T03:00", "%Y-%m-%dT%H:%M"))
        got = []
        for day in range(7):  # 19:00 America/Los_Angeles each evening, Wednesday 03:00 UTC on
            now = first + day * pr.pace.DAY + 7  # a few seconds late, as a scheduler is
            _, usd, _, _ = pr.allowance(qdir, 200, caps, "Tuesday 14:00 UTC", now)
            got.append(usd)
            stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
            with open(qdir / pr.LEDGER, "a") as f:
                f.write(json.dumps({"ts": stamp(now), "run": str(day), "event": "start", "budget": usd}) + "\n")
                f.write(json.dumps({"ts": stamp(now + 5400), "run": str(day), "event": "end", "other_usd": 0}) + "\n")
            with open(qdir / "runs.jsonl", "a") as f:
                f.write(json.dumps({"ts": stamp(now + 3600), "entry": "x", "usd": usd}) + "\n")
        for usd, even in zip(got, [44.05, 28.57, 28.57, 28.57, 28.57, 28.57, 13.10]):  # to the cent, as budget() rounds
            self.assertAlmostEqual(usd, even, delta=0.011)
        self.assertAlmostEqual(sum(got), 200, delta=0.02)

    def test_the_first_run_of_a_period_gets_the_days_part_whatever_was_spent(self):
        caps = {**self.config["limits"]["paced_run"], "usd_per_run": 50, "usd_per_day": 50}
        qdir, now = self.root / "queue", calendar.timegm(time.strptime("2026-12-28T03:00", "%Y-%m-%dT%H:%M"))
        for name, at, spent, per_run, second, want in (
                ("the day's cap already spent", "2026-12-27T20:00:00Z", 50.62, 50, False, 28.57),
                ("the week ahead of its pace", "2026-12-25T20:00:00Z", 165, 50, False, 28.57),
                ("the week behind", "2026-12-25T20:00:00Z", 150, 50, False, 36.9),
                ("$10 left of the week", "2026-12-25T20:00:00Z", 190, 50, False, 10),
                ("nothing left of the week", "2026-12-25T20:00:00Z", 201, 50, False, 0),
                ("a run's own cap under it", "2026-12-27T20:00:00Z", 50.62, 20, False, 20),
                ("a second run in the period", "2026-12-27T20:00:00Z", 50.62, 50, True, 0)):
            with self.subTest(name):
                (qdir / "runs.jsonl").write_text(json.dumps({"ts": at, "entry": "x", "usd": spent}) + "\n")
                (qdir / pr.LEDGER).write_text("".join(json.dumps(
                    {"ts": f"2026-12-27T{t}:00Z", "run": "a", "event": e, "budget": 1, "other_usd": 0}) + "\n"
                    for t, e in (("19:00", "start"), ("20:30", "end"))) if second else "")
                _, usd, _, _ = pr.allowance(qdir, 200, {**caps, "usd_per_run": per_run}, "Tuesday 14:00 UTC", now)
                self.assertAlmostEqual(usd, want, delta=0.011)

    def test_a_second_run_in_one_period_shares_the_day_cap(self):
        caps = {**self.config["limits"]["paced_run"], "usd_per_run": 50, "usd_per_day": 50}
        qdir, now = self.root / "queue", calendar.timegm(time.strptime("2027-01-08T03:00", "%Y-%m-%dT%H:%M"))
        stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
        with open(qdir / pr.LEDGER, "a") as f:
            f.write(json.dumps({"ts": stamp(now - 3600), "run": "a", "event": "start", "budget": 40}) + "\n")
            f.write(json.dumps({"ts": stamp(now - 1800), "run": "a", "event": "end", "other_usd": 40}) + "\n")
        _, usd, _, _ = pr.allowance(qdir, 2000, caps, "Tuesday 14:00 UTC", now)
        self.assertEqual(usd, 10)

    def test_with_no_list_of_private_names_nothing_is_spent(self):
        for text in (None, "\n"):
            path = self.root / "queue" / pr.NAMES
            path.unlink(missing_ok=True) if text is None else path.write_text(text)
            code, out = self.run_()
            self.assertEqual((code, self.claude_calls()), (1, []))
            self.assertIn("what must stay private cannot be read", out)


if __name__ == "__main__":
    unittest.main()
