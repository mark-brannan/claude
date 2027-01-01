#!/usr/bin/env python3
# Tests for work-item. Run: python3 bin/work-item.test.py
#
# What matters: an item is created in open and never twice; the six statuses
# move only along the pen transitions; a claim is refused while another live
# session holds the item and allowed once the holder has gone quiet; cost
# lines fold to a per-item total; points live on the brief. The steps share
# one store and run in order, so they are numbered.
import calendar
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "work-item"
sys.path.insert(0, str(SCRIPT.parent.parent / "tests"))
import compile_once  # noqa: E402

WI = compile_once.stand_in(SCRIPT)  # WordingTest runs the script itself
LINK = "https://github.com/mark-brannan/dotfiles/issues/510"
A = "077c62eb-2979-4277-b798-0d0fd9e9bb8d"
B = "9a1b2c3d-0000-0000-0000-000000000000"


def run(sid, *args, stdin=None):
    env = {**os.environ, "CLAUDE_CODE_SESSION_ID": sid}
    return subprocess.run([sys.executable, str(WI), *args], env=env, input=stdin,
                          capture_output=True, text=True)


def ok(sid, *args, stdin=None):
    p = run(sid, *args, stdin=stdin)
    assert p.returncode == 0, f"work-item {' '.join(args)}: {p.returncode} {p.stderr}"
    return p.stdout.strip()


def facts(item):
    return dict(l.split("=", 1) for l in ok(A, "fold", item).splitlines())


def fact(item, key):
    return facts(item)[key]


def minute_before(stamp):
    t = calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t - 60))


def aged(path):
    """Date every log line of an item a minute earlier, as if that minute had
    passed since: a test of what the clock does, with no sleep."""
    was = path.read_text()
    now = re.sub(r"(?m)^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ(?= )", lambda m: minute_before(m[0]), was)
    assert now != was, f"{path} has no log line to date earlier"
    path.write_text(now)


class WorkItemTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        T = Path(cls.tmp.name)
        cls.dir = T / "items"
        quiet = T / "quiet-stamp.py"  # offline by default: no stamp read reaches gh
        quiet.write_text("#!/usr/bin/env python3\n")
        cls.reg, cls.proc = T / "sessions", T / "proc"  # a fixture registry and /proc
        cls.reg.mkdir()
        cls.proc.mkdir()
        cls.notices = T / "state" / "claude" / "takeover"  # where a parked holder is told
        os.environ.update(WORK_ITEM_DIR=str(cls.dir), TMPDIR=str(T), WORK_ITEM_CLAIM_STAMP=str(quiet),
                          CLAUDE_SESSIONS_DIR=str(cls.reg), CLAUDE_PROC_ROOT=str(cls.proc),
                          XDG_STATE_HOME=str(T / "state"), CLAUDE_JOBS_DIR=str(T / "jobs"))
        cls.id = ok(A, "create", "--id", "1690000000077c62eb", "--repo", "mark-brannan/dotfiles", "--model", "sonnet",
                    "--effort", "medium", "--points", "3",
                    "--brief", f"Measure growth per day. {LINK}", "Size the store")
        cls.f = cls.dir / f"{cls.id}.md"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def lines(self):
        return self.f.read_text().splitlines()

    def seed(self, item, line):
        """Append a hand-written log line as the newest: the item's earlier
        lines are backdated, since fold orders the log by timestamp."""
        p = self.dir / f"{item}.md"
        old = re.sub(r"(?m)^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ(?= [0-9a-f]{8} )", "2000-01-01T00:00:00Z", p.read_text())
        p.write_text(old + line + "\n")

    def test_01_create(self):
        self.assertRegex(self.id, r"^[0-9]{10}077c62eb$", "the id is epoch seconds then the session hex")
        self.assertTrue(self.f.is_file(), "the file is named by the id")
        self.assertEqual(self.lines()[0], "# Size the store", "the title heads the file")
        log = self.lines()[self.lines().index("## Log") + 1]
        self.assertEqual(log.split(" ", 1)[1],
                         "077c62eb status=open owner=agent repo=mark-brannan/dotfiles "
                         "parent=- model=sonnet effort=medium",
                         "the first log line is status=open with the facts")
        f = facts(self.id)
        self.assertEqual(f["status"], "open", "created in open")
        self.assertEqual(f["points"], "3", "points come from the brief")
        self.assertEqual(f["briefed"], "1", "a brief at create logs briefed")
        brief = self.lines()[self.lines().index("## Brief"):]
        self.assertEqual(brief[2], f"Measure growth per day. {LINK}", "the brief text is in the Brief section")

    def test_02_create_refusals(self):
        self.assertEqual(run(A, "create", "--id", self.id, "--brief", LINK, "Again").returncode, 1,
                         "a second create of one id is refused")
        self.assertEqual(self.lines()[0], "# Size the store", "the refused create left the file alone")
        self.assertEqual(run(A, "create", "--id", "1690000001077c62eb", "--points", "4", "--brief", LINK, "Bad points").returncode, 2,
                         "points outside fibonacci refuse")
        self.assertEqual(run(A, "create", "--id", "1690000001077c62eb", "--owner", "boss", "--brief", LINK, "Bad owner").returncode, 2,
                         "an unknown owner refuses")
        self.assertEqual(run("", "create", "--id", "1690000001077c62eb", "--brief", LINK, "No session").returncode, 2, "no session id refuses")

    def test_02b_a_replayed_create_is_idempotent(self):
        # A create is a conditional PUT of its id: the same create again is the
        # one write landing twice, and prints the same id. A different create
        # with that id is refused and leaves the file alone.
        args = ("create", "--id", "1700000300077c62eb", "--points", "2",
                "--brief", f"Replay me. {LINK}", "Replay")
        first = ok(A, *args)
        aged(self.dir / f"{first}.md")  # the replay's clock has moved on; the id and content have not
        text = (self.dir / f"{first}.md").read_text()
        self.assertEqual(ok(A, *args), first, "a replayed create prints the same id")
        self.assertEqual((self.dir / f"{first}.md").read_text(), text, "a replay writes nothing")
        self.assertEqual(run(A, "create", "--id", first, "--brief", LINK, "Replay").returncode, 1,
                         "the same id with other content is refused")
        self.assertEqual(run(B, *args).returncode, 1, "the same create from another session is refused")
        self.assertEqual((self.dir / f"{first}.md").read_text(), text, "a refused create writes nothing")

    def test_02c_the_store_never_picks_an_id(self):
        # The caller makes the id (card-id new); a create with none is a usage
        # error and writes nothing, whatever the clock says.
        n = len(list(self.dir.glob("*.md")))
        p = run(B, "create", "--brief", LINK, "No id of my own")
        self.assertEqual(p.returncode, 2, "a create without --id is refused")
        self.assertIn("card-id new", p.stderr, "the refusal names the generator")
        self.assertEqual(len(list(self.dir.glob("*.md"))), n, "and wrote no file")
        self.assertEqual(run(B, "create", "--id", "nope", "--brief", LINK, "Bad id").returncode, 2,
                         "an id of the wrong shape is refused")

    def test_02d_a_22_character_id_goes_through_the_whole_life_of_an_item(self):
        i = "1700000400077c62eb7a62"
        with tempfile.TemporaryDirectory() as d:
            def wi(*args, code=0):
                p = subprocess.run([sys.executable, str(WI), *args], capture_output=True, text=True,
                                   env={**os.environ, "CLAUDE_CODE_SESSION_ID": A, "WORK_ITEM_DIR": d})
                self.assertEqual(p.returncode, code, p.stderr)
                return p.stdout.strip()

            def row(*args):
                return [r.split("\t")[:3] for r in wi("list", *args).splitlines()]
            self.assertEqual(wi("create", "--id", i, "--brief", LINK, "Long"), i)
            self.assertEqual([p.name for p in Path(d).iterdir()], [f"{i}.md"])
            wi("log", i, "status=ready")
            wi("claim", i)
            wi("log", i, "a", "note")
            self.assertEqual(row(), [[i, "agent", "claimed"]])
            wi("create", "--id", "1700000401077c62eb7a62", "--parent", i, "--brief", LINK, "Child")
            wi("log", i, "status=done", "evidence=o/r#1")
            self.assertIn("status=done", wi("fold", i).splitlines())
            self.assertNotIn(i, [r[0] for r in row()], "a done item leaves the live list")
            self.assertIn(i, [r[0] for r in row("--all")])
            wi("create", "--id", "1700000402077c62eb7a", "--brief", LINK, "Twenty", code=2)
            wi("show", "1700000402077c62eb7a", code=2)
            self.assertEqual(len(list(Path(d).glob("*.md"))), 2, "a refused id writes nothing")

    def test_03_open_to_ready(self):
        self.assertEqual(run(A, "log", self.id, "status=done").returncode, 1,
                         "open -> done is not a transition")
        ok(A, "claim", self.id)
        self.assertEqual(fact(self.id, "status"), "claimed", "a claim is valid from open")
        ok(A, "release", self.id)
        self.assertEqual(fact(self.id, "status"), "ready", "release hands it back ready")
        n = len(self.lines())
        self.assertEqual(run("", "claim", self.id).returncode, 2, "a claim with no session id refuses")
        self.assertEqual(len(self.lines()), n, "the refused claim wrote no line")

    def test_04_claim_is_held(self):
        ok(B, "claim", self.id)
        f = facts(self.id)
        self.assertEqual(f["status"], "claimed", "a ready item is claimed")
        self.assertEqual(f["holder"], "9a1b2c3d", "the claimer holds it")
        p = run(A, "claim", self.id)
        self.assertEqual(p.returncode, 1, "a claim is refused while held")
        self.assertIn("held by 9a1b2c3d", p.stderr, "the refusal names the holder")
        self.assertEqual(run(A, "log", self.id, "status=done").returncode, 1,
                         "a non-holder cannot move a held item")
        self.assertEqual(run(A, "release", self.id).returncode, 1, "a non-holder cannot release")
        ok(A, "log", self.id, "note=looked")
        self.assertEqual(fact(self.id, "status"), "claimed", "a line without a status changes nothing")

    def test_05_blocked_and_release(self):
        ok(B, "log", self.id, "status=blocked", "until=dotfiles#1")
        f = facts(self.id)
        self.assertEqual(f["holder"], "9a1b2c3d", "claimed -> blocked keeps the holder")
        self.assertEqual(f["until"], "dotfiles#1", "until is a fact")
        self.assertEqual(run(A, "claim", self.id).returncode, 1, "a blocked item is still held")
        ok(B, "release", self.id)
        f = facts(self.id)
        self.assertEqual(f["status"], "ready", "release hands it back ready")
        self.assertEqual(f["holder"], "", "release clears the holder")

    def test_06_cost_and_close(self):
        ok(A, "claim", self.id)
        ok(A, "log", self.id, "cost", "tokens=812340", "usd=1.42", "by=grind")
        ok(A, "log", self.id, "status=done", "evidence=" + LINK, "home=mark-brannan/dotfiles#481")
        ok(B, "claim", self.id)
        self.assertEqual(fact(self.id, "holder"), "9a1b2c3d",
                         "done -> claimed when acceptance finds it wanting")
        ok(B, "log", self.id, "cost", "tokens=100000", "usd=0.58", "by=pickup")
        ok(B, "log", self.id, "status=done", "evidence=" + LINK)
        # closed is the future sweep's; a work-item write refuses it, so the
        # state is seeded the way that sweep will leave it.
        self.seed(self.id, "2026-10-03T00:00:00Z 9a1b2c3d status=closed")
        f = facts(self.id)
        self.assertEqual(f["status"], "closed", "done -> closed")
        self.assertEqual(f["cost_tokens"], "912340", "cost lines fold to a token total")
        self.assertEqual(f["cost_usd"], "2", "cost lines fold to a dollar total")
        self.assertEqual(f["costs"], "2", "every cost line counts")
        self.assertEqual(f["home"], "mark-brannan/dotfiles#481", "home is a fact")
        self.assertEqual(run(A, "log", self.id, "status=ready").returncode, 1,
                         "closed -> ready is not a transition")
        ok(A, "claim", self.id)
        self.assertEqual(fact(self.id, "holder"), "077c62eb", "closed -> claimed")

    def test_07_stale_claim(self):
        # A holder that wrote nothing on the item for an hour has let go.
        # Its own id, far from the fixed ids the other tests use.
        old = ok(A, "create", "--id", "1700000000077c62eb", "--brief", LINK, "Stale one")
        ok(A, "log", old, "status=ready")
        self.seed(old, "2020-01-01T00:00:00Z 9a1b2c3d status=claimed")
        self.assertEqual(fact(old, "holder_stale"), "yes", "an old claim folds stale")
        ok(A, "claim", old)
        f = facts(old)
        self.assertEqual(f["holder"], "077c62eb", "a stale claim can be taken")
        self.assertEqual(f["holder_stale"], "no", "a fresh claim is not stale")

    def test_07e_the_log_folds_by_timestamp_not_file_order(self):
        # A union merge puts the other machine's lines after ours, older or not.
        it = ok(A, "create", "--id", "1700000050077c62eb", "--brief", LINK, "Merged")
        p = self.dir / f"{it}.md"
        head = p.read_text().split("## Log\n")[0]
        p.write_text(head + "## Log\n"
                     "2026-01-01T00:00:00Z 077c62eb status=open owner=agent\n"
                     "2026-01-03T00:00:00Z 077c62eb status=done evidence=x\n"
                     "2026-01-03T00:00:00Z 077c62eb model=opus\n"
                     "2026-01-02T00:00:00Z 9a1b2c3d status=claimed\n"
                     "2026-01-02T00:00:00Z 9a1b2c3d model=sonnet\n")
        f = facts(it)
        self.assertEqual(f["status"], "done", "the newest status wins, wherever it sits")
        self.assertEqual(f["holder"], "", "an older claim is not a holder")
        self.assertEqual(f["model"], "opus", "facts fold by time too")
        self.assertEqual(f["created"], "2026-01-01T00:00:00Z")
        self.assertEqual(f["updated"], "2026-01-03T00:00:00Z", "updated is the newest line")
        with open(p, "a") as fh:
            fh.write("2026-01-03T00:00:00Z 9a1b2c3d status=ready\n")
        self.assertEqual(fact(it, "status"), "ready", "a tie keeps file order")

    def session(self, sid, status="idle", alive=True, newer=False):
        """A registry entry and (when alive) a fake /proc entry for the session."""
        for f in self.reg.glob("*.json"):
            f.unlink()
        shutil.rmtree(self.proc, True)
        self.proc.mkdir()
        pid = 5000
        now = int(time.time()) * 1000
        (self.reg / f"{pid}.json").write_text(json.dumps({
            "pid": pid, "sessionId": sid, "cwd": "/x", "procStart": "777", "status": status,
            "statusUpdatedAt": now - 600_000, "updatedAt": now - 600_000}))
        if alive:
            (self.proc / str(pid)).mkdir()
            (self.proc / str(pid) / "stat").write_text(
                f"{pid} (claude) " + " ".join(["S"] + ["0"] * 18 + ["777"] + ["0"] * 10) + "\n")
        if newer:  # the user has since prompted another session
            (self.reg / "9999.json").write_text(json.dumps({"pid": 9999, "sessionId": "other", "updatedAt": now}))

    def test_07b_a_local_holder_is_read_by_the_process_test(self):
        def held(n, line_ts, **kw):
            it = ok(A, "create", "--id", f"17000001{n}077c62eb", "--brief", LINK, f"Local {n}")
            ok(A, "log", it, "status=ready")
            self.seed(it, f"{line_ts} 9a1b2c3d status=claimed")
            return it
        old, fresh = "2020-01-01T00:00:00Z", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        # alive and busy: held, though its last line on the item is years old
        self.session(B + "x", status="busy")
        it = held("10", old)
        self.assertEqual(fact(it, "holder_stale"), "no", "a live local holder holds")
        self.assertEqual(run(A, "claim", it).returncode, 1)
        # waiting on a permission prompt: held
        self.session(B + "x", status="waiting")
        self.assertEqual(fact(it, "holder_stale"), "no")
        # process gone: free at once, with a line a second old
        self.session(B + "x", alive=False)
        it = held("11", fresh)
        self.assertEqual(fact(it, "holder_stale"), "yes", "a dead local holder is free at once")
        ok(A, "claim", it)
        self.assertEqual(fact(it, "holder"), "077c62eb")
        self.assertFalse(self.notices.exists(), "a dead holder is not told")
        # idle, and the user has since prompted another session: parked, free
        self.session(B + "x", newer=True)
        it = held("12", fresh)
        self.assertEqual(fact(it, "holder_stale"), "yes", "a parked local holder is free")
        ok(A, "claim", it)
        rows = [json.loads(l) for l in (self.notices / f"{B}x.jsonl").read_text().splitlines()]
        self.assertEqual([(r["what"], r["by"]) for r in rows], [(f"work item {it}", A)],
                         "a parked holder is told the claim took its item")
        # idle, nothing newer: live, however long since its last line
        self.session(B + "x")
        it = held("13", old)
        self.assertEqual(fact(it, "holder_stale"), "no", "an idle live holder is not timed out")
        for f in self.reg.glob("*.json"):
            f.unlink()

    def test_07c_an_unseen_holder_keeps_the_old_window(self):
        # the registry here does not know 9a1b2c3d: no machine on record, so
        # no short grace; it holds for the hour
        for f in self.reg.glob("*.json"):
            f.unlink()
        it = ok(A, "create", "--id", "1700000014077c62eb", "--brief", LINK, "Unseen")
        ok(A, "log", it, "status=ready")
        ago = lambda s: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - s))
        self.seed(it, f"{ago(330)} 9a1b2c3d status=claimed")
        self.assertEqual(fact(it, "holder_stale"), "no", "5.5 minutes: still held")
        self.assertEqual(run(A, "claim", it).returncode, 1)
        it2 = ok(A, "create", "--id", "1700000015077c62eb", "--brief", LINK, "Lapsed")
        ok(A, "log", it2, "status=ready")
        self.seed(it2, f"{ago(3700)} 9a1b2c3d status=claimed")
        self.assertEqual(fact(it2, "holder_stale"), "yes", "past the hour: free")

    def test_07d_a_holder_whose_job_is_done_has_let_go(self):
        # A background session whose job reads done stays alive and idle in the
        # registry, so the process test alone reads it live; a relayed driver
        # must still close the children it claimed (claude_prompts_scratch
        # item 1796885671283ddfc0, driver 8e23f4e3).
        jobs = Path(os.environ["CLAUDE_JOBS_DIR"])

        def job(sid8, state):
            (jobs / sid8).mkdir(parents=True, exist_ok=True)
            (jobs / sid8 / "state.json").write_text(json.dumps({"state": state}))

        def held(n):
            it = ok(A, "create", "--id", f"17000004{n}077c62eb", "--brief", LINK, f"Job {n}")
            ok(A, "log", it, "status=ready")
            with open(self.dir / f"{it}.md", "a") as fh:
                fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} 9a1b2c3d status=claimed\n")
            return it

        try:
            self.session(B + "x")  # alive, idle, nothing newer: the process test reads live
            job("9a1b2c3d", "running")
            it = held("10")
            self.assertEqual(fact(it, "holder_stale"), "no", "a holder whose job runs still holds")
            self.assertIn("held by 9a1b2c3d", run(A, "log", it, "status=done", "evidence=" + LINK).stderr,
                          "and a successor's close is refused")
            job("9a1b2c3d", "done")
            self.assertEqual(fact(it, "holder_stale"), "yes", "a holder whose job is done has let go")
            ok(A, "log", it, "status=done", "evidence=" + LINK)
            self.assertEqual(fact(it, "status"), "done", "a successor closes it done")
            it = held("11")
            ok(A, "log", it, "status=ready")
            self.assertEqual(fact(it, "status"), "ready", "or hands it back ready")
            # unseen by the registry (another machine's, or its entry is gone):
            # the done job frees it at once, not after the hour
            for f in self.reg.glob("*.json"):
                f.unlink()
            it = held("12")
            self.assertEqual(fact(it, "holder_stale"), "yes", "a done job frees an unseen holder at once")
            (jobs / "9a1b2c3d" / "state.json").write_text("{torn")
            self.assertEqual(fact(it, "holder_stale"), "no", "an unreadable job state proves nothing")
        finally:
            shutil.rmtree(jobs, True)
            for f in self.reg.glob("*.json"):
                f.unlink()

    def test_08_brief(self):
        ok(A, "brief", self.id, f"Rewritten. {LINK}")
        f = facts(self.id)
        self.assertEqual(f["briefed"], "2", "a brief change logs briefed")
        self.assertEqual(f["points"], "3", "a brief change keeps the points")
        self.assertEqual(sum("status=closed" in l for l in self.lines()), 1,
                         "a brief change keeps the log")
        self.assertEqual(run(A, "brief", self.id, "-", stdin="line one\n## Log\n").returncode, 2,
                         "a brief cannot carry a section heading")

    def test_09_link_is_required(self):
        n = len(list(self.dir.glob("*.md")))
        self.assertEqual(run(A, "create", "--id", "1690000002077c62eb", "No link").returncode, 1, "a card with no brief has no link")
        self.assertEqual(run(A, "create", "--id", "1690000002077c62eb", "--brief", "no link here", "No link").returncode, 1,
                         "a brief with no link is refused")
        self.assertEqual(len(list(self.dir.glob("*.md"))), n, "a refused create wrote no file")
        for i, link in enumerate(("see mark-brannan/dotfiles#510", "[log](../log/x.md)")):
            ok(A, "create", "--id", f"170000010{i}077c62eb", "--brief", link, "Linked")
        ok(A, "brief", self.id, "an older card is re-briefed without a link")

    def test_10_done_needs_evidence_and_closed_is_refused(self):
        item = ok(A, "create", "--id", "1700000200077c62eb", "--brief", LINK, "Lifecycle")
        ok(A, "log", item, "status=ready")
        ok(A, "claim", item)
        self.assertEqual(run(A, "log", item, "status=done").returncode, 1, "done with no evidence is refused")
        self.assertEqual(run(A, "log", item, "status=done", "evidence=").returncode, 1,
                         "an empty evidence= is no evidence")
        self.assertEqual(fact(item, "status"), "claimed", "a refused done changed nothing")
        ok(A, "log", item, "status=done", "evidence=" + LINK)
        p = run(A, "log", item, "status=closed")
        self.assertEqual(p.returncode, 1, "closed is refused outside the future sweep")
        self.assertIn("sweep", p.stderr, "and the refusal says whose it is")
        self.assertEqual(fact(item, "status"), "done", "a refused closed changed nothing")

    def test_10b_one_quoted_argument_is_no_way_round(self):
        # several facts in one argument are facts, so the refusals read them all
        item = ok(A, "create", "--id", "1700000210077c62eb", "--brief", LINK, "Quoted")
        ok(A, "log", item, "status=ready")
        ok(A, "claim", item)
        for line in ("x=1 status=done", "status=done evidence=", "status=done merged by hand"):
            self.assertEqual(run(A, "log", item, line).returncode, 1,
                             f"[{line}] as one argument is done with no evidence")
        self.assertEqual(fact(item, "status"), "claimed", "no refused line changed the status")
        ok(A, "log", item, "x=1 status=done evidence=" + LINK)
        for line in ("status=closed by hand", "status=Closed", "x=1 status=closed"):
            self.assertNotEqual(run(A, "log", item, line).returncode, 0,
                                f"[{line}] as one argument is closed, which only the sweep writes")
        self.assertEqual(fact(item, "status"), "done", "no refused line changed the status")

    def test_10e_text_never_sets_a_fact(self):
        item = ok(A, "create", "--id", "1700000211077c62eb", "--brief", LINK, "Text")
        ok(A, "claim", item)
        keep = ("status", "holder", "owner", "repo", "parent", "model", "effort", "home", "until", "driver")
        def kept():
            now = facts(item)  # one fold for all the keys
            return {k: now[k] for k in keep}
        was = kept()
        for args in (
                ("child=4", "outcome=left", "pr=o/r#1", "still status=ready for the driver to close"),
                ("child=4 outcome=left pr=o/r#1 still status=ready for the driver",),
                ("child=4", "why quotes status=done evidence=" + LINK),
                ("status=claimed", "note=not yet status=done"),
                ("note=still status=ready",),
                ("why=still status=ready for the driver",),
                ("the sweep writes status=closed",),
                ("its card is owner=human-ruling, or owner=nobody",),
                ("to release: log x parent=1700000000077c62eb driver=workflow",),
                ("left; it runs model=opus effort=high repo=o/r home=o/r#9 until=2027-01-01",),
                ("it reads (status=done), `status=done` and \"status=done\"",)):
            p = run(A, "log", item, *args)
            self.assertEqual(p.returncode, 0, f"{args}: {p.stderr}")
            self.assertTrue(p.stderr, f"{args}: the caller is told")
            self.assertEqual(kept(), was, args)
            # bin/metrics-db, lib/agent_est.py and lib/handoff.py read the line with patterns
            self.assertNotRegex((self.dir / f"{item}.md").read_text(), r"\bstatus=(done|ready)\b", args)
        self.assertEqual(run(A, "log", item, "status=done", "no evidence=link yet").returncode, 1,
                         "evidence= in text is no evidence")
        url = "see https://example.com/?a=1&status=open and /x?status=open"
        self.assertEqual(run(A, "log", item, url).stderr, "", "a URL's query is no fact word")
        self.assertIn(url, (self.dir / f"{item}.md").read_text())

    def test_10f_facts_passed_any_way_still_count(self):
        item = ok(A, "create", "--id", "1700000212077c62eb", "--brief", LINK, "Facts")
        for args, want in (
                (("status=ready released the stale claim",), {"status": "ready"}),
                (("stop", "made=stop", "home=o/r#1", "driver=workflow"), {"home": "o/r#1", "driver": "workflow"}),
                (("pr=o/r#2 driver=-",), {"driver": "-"}),
                (("owner=human-click", "needs evidence: a photo"), {"owner": "human-click"}),
                (("text first", "owner=agent"), {"owner": "agent"}),
                (("status=claimed",), {"status": "claimed"}),
                (("status=done", "evidence=" + LINK, "note=merged; the card said status=ready"), {"status": "done"}),
                (("status=ready",), {"status": "ready"}),
                (("status=claimed",), {"status": "claimed"}),
                (("status=done evidence=a/walk.md; ready: 1700000000077c62eb",), {"status": "done"})):
            ok(A, "log", item, *args)
            f = facts(item)
            self.assertEqual({k: f[k] for k in want}, want, args)

    def test_10g_a_line_already_in_a_log_folds_as_it_did(self):
        item = ok(A, "create", "--id", "1700000213077c62eb", "--brief", LINK, "Old line")
        with open(self.dir / f"{item}.md", "a") as fh:
            fh.write("2099-01-01T00:00:00Z 077c62eb deferred: to the end of the line status=blocked\n")
        self.assertEqual(fact(item, "status"), "blocked")

    def test_10c_any_line_break_is_no_way_round(self):
        # the fold reads with splitlines(), which breaks on more than "\n"
        item = ok(A, "create", "--id", "1700000210077c62ec", "--brief", LINK, "Breaks")
        ok(A, "log", item, "status=ready")
        ok(A, "claim", item)
        for brk in ("\r", "\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\u2029"):
            line = "evidence=x" + brk + "2026-10-03T00:00:00Z 077c62eb status=done"
            self.assertEqual(run(A, "log", item, line).returncode, 2, f"[{brk!r}] is a line break")
        self.assertEqual(fact(item, "status"), "claimed", "no refused line changed the status")

    def test_10d_word_brief_and_title_see_every_line_break(self):
        for brk in ("\x0b", "\x0c", "\x85", "\u2028"):
            self.assertEqual(run(A, "create", "--repo", "a" + brk + "b", "--brief", LINK,
                                 "Word").returncode, 2, f"[{brk!r}] in a word")
            self.assertEqual(run(A, "create", "--brief", LINK, "Ti" + brk + "tle").returncode, 2,
                             f"[{brk!r}] in a title")
            self.assertEqual(run(A, "brief", self.id, f"{LINK} x{brk}## Log").returncode, 2,
                             f"[{brk!r}] in a brief")
            self.assertEqual(run(A, "brief", self.id, "-", stdin=f"{LINK}{brk}## Log\n").returncode, 2,
                             f"[{brk!r}] in a stdin brief")
        for sp in ("\u00a0", "\u2003", "\x1f"):  # str.split() splits on these too
            self.assertEqual(run(A, "create", "--repo", "a" + sp + "b", "--brief", LINK,
                                 "Word").returncode, 2, f"[{sp!r}] is space to the fold")
        self.assertEqual(self.lines()[0], "# Size the store", "no refused call touched the item")
        ok(A, "brief", self.id, "-", stdin=f"{LINK}\r\nsecond line\r\n")
        self.assertIn("second line", run(A, "show", self.id).stdout, "a CRLF brief is one break per line")

    def test_10e_listing_scrub_covers_every_splitlines_break(self):
        from importlib.machinery import SourceFileLoader
        from importlib.util import module_from_spec, spec_from_loader
        loader = SourceFileLoader("work_item", str(SCRIPT))
        wi = module_from_spec(spec_from_loader("work_item", loader))
        loader.exec_module(wi)
        for n in range(sys.maxunicode + 1):
            c = chr(n)
            if not wi.one_line("a" + c + "b"):
                self.assertTrue(re.fullmatch(wi.LINE_BREAK, c), f"[{c!r}] breaks a line")

    def test_14_second_card_for_one_home_is_refused(self):
        first = ok(A, "create", "--id", "1700000001077c62eb", "--home", "o/r#5", "--brief", LINK, "First card")
        p = run(A, "create", "--id", "1700000002077c62eb", "--home", "o/r#5", "--brief", LINK, "Second card")
        self.assertEqual(p.returncode, 1, "a second open card for one home is refused")
        self.assertIn(first, p.stderr, "the refusal names the item")
        self.assertEqual(ok(A, "by-home", "o/r#5").split("\t")[0], first)
        ok(A, "log", first, "status=ready")
        ok(A, "claim", first)
        ok(A, "log", first, "status=done", "evidence=" + LINK)
        self.assertEqual(ok(A, "by-home", "o/r#5"), "", "a done item is not open")
        self.assertEqual(ok(A, "by-home", "--all", "o/r#5").split("\t")[:2], [first, "done"], "--all keeps it")
        ok(A, "create", "--id", "1700000003077c62eb", "--home", "o/r#5", "--brief", LINK, "After done")

    def stamp_stub(self, out):
        stub = Path(self.tmp.name) / "cs.py"
        stub.write_text(f"#!/usr/bin/env python3\nprint({out!r}, end='')\n")
        prior = os.environ["WORK_ITEM_CLAIM_STAMP"]
        os.environ["WORK_ITEM_CLAIM_STAMP"] = str(stub)
        self.addCleanup(os.environ.__setitem__, "WORK_ITEM_CLAIM_STAMP", prior)

    def test_15_card_claim_reads_the_stamp_on_its_home(self):
        # one session through the issue (a stamp), one through the card
        it = ok(A, "create", "--id", "1700000004077c62eb", "--home", "o/r#6", "--brief", LINK, "Stamped")
        self.stamp_stub("live\t9a1b2c3d\thost-1\t3m\thttps://github.com/o/r/issues/6\n")
        p = run(A, "claim", it)
        self.assertEqual(p.returncode, 1, "another session's live stamp refuses the claim")
        self.assertIn("9a1b2c3d", p.stderr)
        self.assertEqual(run(B, "claim", it).returncode, 0, "the stamp's own session may claim")

    def test_16_dead_worker_stamp_does_not_block(self):
        it = ok(A, "create", "--id", "1700000005077c62eb", "--home", "o/r#7", "--brief", LINK, "Dead worker")
        self.stamp_stub("stale\t9a1b2c3d\thost-1\t900m\thttps://github.com/o/r/issues/7\n")
        ok(A, "claim", it)
        self.assertEqual(fact(it, "holder"), "077c62eb", "a stale stamp is let go")

    def test_17_orchestrate_sees_a_card_holder(self):
        it = ok(A, "create", "--id", "1700000006077c62eb", "--home", "o/r#8", "--brief", LINK, "Held card")
        self.stamp_stub("")
        ok(A, "claim", it)
        self.assertEqual(ok(B, "by-home", "o/r#8").split("\t"), [it, "claimed", "077c62eb"])

    def test_18_ensure_makes_one_item_per_home(self):
        def items():
            return {p.name for p in self.dir.glob("*.md")}
        before = items()
        made = ok(A, "ensure", "--id", "1700000007077c62eb", "--home", "o/r#9", "--model", "opus",
                  "--effort", "high", "--brief", LINK, "Ensured")
        self.assertEqual(made, "1700000007077c62eb", "none homed there: it is made with the caller's id")
        self.assertEqual(fact(made, "home"), "o/r#9", "the made item carries the home")
        again = ok(B, "ensure", "--id", "1700000008077c62eb", "--home", "o/r#9", "--brief", LINK, "Again")
        self.assertEqual(again, made, "a second ensure on the home finds the first")
        self.assertEqual(items(), before | {f"{made}.md"}, "two ensures on one home make one item")
        ok(A, "log", made, "status=ready")
        ok(A, "claim", made)
        ok(A, "log", made, "status=done", "evidence=" + LINK)
        self.assertEqual(ok(B, "ensure", "--id", "1700000009077c62eb", "--home", "o/r#9", "--brief", LINK, "Done"),
                         made, "a done item is still the home's one item")
        self.assertEqual(run(A, "ensure", "--id", "1700000010077c62eb", "--brief", LINK, "No home").returncode, 2,
                         "ensure needs a home")
        self.assertEqual(run(A, "ensure", "--home", "o/r#10", "--brief", LINK, "No id").returncode, 2,
                         "ensure needs the caller's id, found or not")

    def test_18b_ensures_at_once_make_one_item(self):
        procs = [subprocess.Popen([sys.executable, str(WI), "ensure", "--id", f"17000009{n:02d}077c62eb",
                                   "--home", "o/r#12", "--brief", LINK, f"Racer {n}"],
                                  env={**os.environ, "CLAUDE_CODE_SESSION_ID": A},
                                  stdout=subprocess.PIPE, text=True) for n in range(6)]
        ids = {p.communicate()[0].strip() for p in procs}
        self.assertEqual(len(ids), 1, "six ensures at once on one home print one id")
        self.assertEqual(ok(A, "by-home", "o/r#12").split("\t")[0], ids.pop(), "and that is the one item there")
        self.assertEqual(len(ok(A, "by-home", "o/r#12").splitlines()), 1, "and only one was made")

    def test_18c_creates_and_ensures_at_once_make_one_item(self):
        procs = [subprocess.Popen([sys.executable, str(WI), "ensure" if n % 2 else "create",
                                   "--id", f"17000009{n:02d}077c62eb", "--home", "o/r#13", "--brief", LINK,
                                   f"Racer {n}"], env={**os.environ, "CLAUDE_CODE_SESSION_ID": A},
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for n in range(10, 16)]
        for p in procs:
            p.communicate()
        self.assertEqual(len(ok(A, "by-home", "o/r#13").splitlines()), 1,
                         "creates and ensures at once on one home make one item")

    def test_11_lookup(self):
        self.assertEqual(run(A, "show", "1790000000ffffffff").returncode, 1, "an unknown id is not found")
        self.assertEqual(run(A, "fold", "179000").returncode, 2, "a malformed id is refused")

    def test_12_dir(self):
        r = run(A, "dir")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, str(self.dir)),
                         "dir names the items directory, so callers need not hard-code it")

    def test_13_dir_comes_from_lib_state(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / ".git").mkdir()
            env = {k: v for k, v in os.environ.items() if k != "WORK_ITEM_DIR"}
            r = subprocess.run([sys.executable, str(WI), "dir"], env={**env, "CLAUDE_STATE_REPO": t},
                               capture_output=True, text=True)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, f"{t}/state/global/items"),
                             "without WORK_ITEM_DIR the store is lib/state.py's state_dir")


class ChildLeaseTest(unittest.TestCase):
    """A grind child's claim is a lease on origin (docs/distributed-grind.md
    §3). Two machines, each its own state clone and items folder, share one
    origin: what matters is that the second machine's claim is refused while
    the first holds the lease, whatever its own log says, and that a lapsed
    lease is taken over. The steps share one origin and run in order."""
    CHILD, PARENT, OTHER = "1700000100077c62eb", "1700000099077c62eb", "1700000101077c62eb"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        T = cls.T = Path(cls.tmp.name)
        quiet = T / "quiet-stamp.py"
        quiet.write_text("#!/usr/bin/env python3\n")
        for d in ("sessions", "proc", "home"):
            (T / d).mkdir()
        base = {"HOME": str(T / "home"), "TMPDIR": str(T), "WORK_ITEM_CLAIM_STAMP": str(quiet),
                "CLAUDE_SESSIONS_DIR": str(T / "sessions"), "CLAUDE_PROC_ROOT": str(T / "proc"),
                "XDG_STATE_HOME": str(T / "state"), "CLAUDE_JOBS_DIR": str(T / "jobs"),
                "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        g = lambda *a, cwd=T: subprocess.run(["git", *a], cwd=cwd, env={**os.environ, **base},
                                             check=True, capture_output=True)
        g("init", "-q", "--bare", "-b", "main", "origin.git")
        g("clone", "-q", "origin.git", "one")
        (T / "one" / "README").write_text("state\n")
        for args in (["add", "."], ["commit", "-qm", "init"], ["push", "-q", "origin", "HEAD:main"]):
            g(*args, cwd=T / "one")
        g("clone", "-q", "origin.git", "two")
        cls.env = {m: {**os.environ, **base, "CLAUDE_STATE_REPO": str(T / m), "WORK_ITEM_DIR": str(T / f"items-{m}")}
                   for m in ("one", "two")}
        for n in (cls.CHILD, cls.OTHER):
            cls.wi("one", A, "create", "--id", n, "--parent", cls.PARENT, "--brief", LINK, f"Child {n}")
        cls.wi("one", A, "create", "--id", cls.PARENT, "--brief", LINK, "Parent")
        # machine two has the same cards, synced before any claim
        shutil.copytree(T / "items-one", T / "items-two")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def wi(cls, machine, sid, *args, **extra):
        return subprocess.run([sys.executable, str(WI), *args], capture_output=True, text=True,
                              env={**cls.env[machine], "CLAUDE_CODE_SESSION_ID": sid, **extra})

    def on_origin(self, item):
        r = subprocess.run(["git", "--git-dir", str(self.T / "origin.git"), "show",
                            f"main:state/global/grind/queue/{item}/LEASE"], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None

    def age_lease(self, item):
        """Date the item's lease on origin a minute earlier, and fetch it into
        machine one: a minute gone since it was taken, with no sleep."""
        holder, at = self.on_origin(item).split()
        line = f"{holder} {minute_before(at)}\n"
        subprocess.run(["git", "--git-dir", str(self.T / "origin.git"), "fast-import", "--quiet"], check=True,
                       text=True, env=self.env["one"], input=(
            "commit refs/heads/main\ncommitter t <t@t> 1700000000 +0000\ndata 4\nage\n\nfrom refs/heads/main^0\n"
            f"M 100644 inline state/global/grind/queue/{item}/LEASE\ndata {len(line)}\n{line}\n"))
        subprocess.run(["git", "fetch", "-q", "origin"], cwd=self.T / "one", env=self.env["one"], check=True)
        self.assertEqual(line, self.on_origin(item))

    def test_01_claim_takes_the_lease(self):
        r = self.wi("one", A, "claim", self.CHILD)
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertRegex(self.on_origin(self.CHILD), r"^077c62eb \S+Z\n$", "held by the sid8 alone, no machine")
        self.assertRegex(self.wi("one", A, "lease", self.CHILD).stdout, r"^live 077c62eb \S+ 0m\n$")

    def test_02_the_other_machine_is_refused(self):
        r = self.wi("two", B, "claim", self.CHILD)
        self.assertEqual(1, r.returncode, "its own log shows no claim; the lease on origin refuses")
        self.assertIn("leased on origin by 077c62eb", r.stderr)
        self.assertNotIn("status=claimed", (self.T / "items-two" / f"{self.CHILD}.md").read_text(),
                         "and nothing is logged there")
        self.assertEqual(1, self.wi("two", B, "renew", self.CHILD).returncode, "nor may it renew")

    def test_03_renew(self):
        self.assertIn("fresh:", self.wi("one", A, "renew", self.CHILD).stdout, "not due: nothing pushed")
        self.age_lease(self.CHILD)
        before = self.on_origin(self.CHILD)
        r = self.wi("one", A, "renew", self.CHILD, WORK_ITEM_RENEW_SECS="1")
        self.assertIn("renewed:", r.stdout, r.stderr)
        self.assertNotEqual(before, self.on_origin(self.CHILD), "the time moved")
        self.age_lease(self.CHILD)
        before = self.on_origin(self.CHILD)
        self.assertEqual(0, self.wi("one", A, "log", self.CHILD, "pr=o/r#1", WORK_ITEM_RENEW_SECS="1").returncode)
        self.assertNotEqual(before, self.on_origin(self.CHILD), "the holder's log renews a due lease")

    def test_04_a_lapsed_lease_is_taken_over(self):
        r = self.wi("two", B, "claim", self.CHILD, WORK_ITEM_LEASE_SECS="0")
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn("took over", r.stderr)
        self.assertIn("from 077c62eb", r.stderr, "and says whose it was")
        self.assertTrue(self.on_origin(self.CHILD).startswith("9a1b2c3d "))
        r = self.wi("one", A, "renew", self.CHILD, WORK_ITEM_RENEW_SECS="0")
        self.assertEqual(1, r.returncode)
        self.assertIn("lease lost: 9a1b2c3d holds it", r.stderr)

    def test_05_done_drops_the_lease(self):
        r = self.wi("two", B, "log", self.CHILD, "status=done", "evidence=o/r#1")
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIsNone(self.on_origin(self.CHILD))
        self.assertEqual("free\n", self.wi("two", B, "lease", self.CHILD).stdout)

    def test_06_release_drops_the_lease(self):
        self.assertEqual(0, self.wi("one", A, "claim", self.OTHER).returncode)
        self.assertIsNotNone(self.on_origin(self.OTHER))
        r = self.wi("one", A, "release", self.OTHER)
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIsNone(self.on_origin(self.OTHER))

    def test_07_a_card_with_no_parent_has_no_lease(self):
        self.assertEqual(0, self.wi("one", A, "claim", self.PARENT).returncode)
        self.assertIsNone(self.on_origin(self.PARENT), "only a child's claim is a lease")
        self.assertEqual(1, self.wi("one", A, "renew", self.PARENT).returncode)

    def test_07b_liveness_is_the_lease_never_the_registry(self):
        # docs/distributed-grind.md §5. A batch parent (driver=) is leased too.
        batch, plain = "1700000102077c62eb", "1700000103077c62eb"
        self.wi("one", A, "create", "--id", batch, "--brief", LINK, "Batch")
        self.wi("one", A, "log", batch, "driver=workflow")
        self.wi("one", A, "create", "--id", plain, "--brief", LINK, "Plain")
        for it in (batch, plain):
            self.assertEqual(0, self.wi("one", A, "claim", it).returncode)
        self.assertRegex(self.on_origin(batch), r"^077c62eb ", "the driver's claim is a lease")
        # this machine's registry reads A dead: its process is gone
        (self.T / "sessions" / "4242.json").write_text(json.dumps(
            {"pid": 4242, "sessionId": A, "cwd": "/x", "procStart": "777", "status": "idle"}))
        try:
            fold = lambda it, **e: dict(l.split("=", 1) for l in self.wi("one", B, "fold", it, **e).stdout.splitlines())
            self.assertEqual("yes", fold(plain)["holder_stale"], "the fixture reads A dead")
            self.assertEqual("no", fold(batch)["holder_stale"], "a live lease holds, whatever the registry says")
            self.assertEqual(1, self.wi("one", B, "claim", batch).returncode)
            self.assertEqual("yes", fold(batch, WORK_ITEM_LEASE_SECS="0")["holder_stale"], "lapsed, it has let go")
        finally:
            (self.T / "sessions" / "4242.json").unlink()
        shutil.copy(self.T / "items-one" / f"{batch}.md", self.T / "items-two")
        self.assertEqual("free\n", self.wi("two", B, "lease", batch).stdout, "two's copy trails origin")
        r = self.wi("two", B, "lease", "--fetch", batch)
        self.assertRegex(r.stdout, r"^live 077c62eb ", "--fetch reads origin's tip: " + r.stderr)

    def test_07f_a_childs_end_never_drops_the_parents_lease(self):
        # the line that moved a batch parent to ready while its driver ran
        batch = "1700000105077c62eb"
        self.wi("one", A, "create", "--id", batch, "--brief", LINK, "Batch")
        self.wi("one", A, "log", batch, "driver=workflow")
        self.assertEqual(0, self.wi("one", A, "claim", batch).returncode)
        r = self.wi("one", A, "log", batch, "child=3", "outcome=left", "pr=o/r#1",
                    "the carried card, which is still status=ready for the driver to close")
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertRegex(self.on_origin(batch) or "", r"^077c62eb ", "the lease stays")
        f = dict(l.split("=", 1) for l in self.wi("one", A, "fold", batch).stdout.splitlines())
        self.assertEqual(("claimed", "077c62eb"), (f["status"], f["holder"]))
        self.wi("one", A, "release", batch)

    def test_07c_a_batch_parent_with_no_lease_file_has_not_let_go(self):
        # claimed before parents were leased: driver= but no LEASE, a minute-old log
        item = "1700000104077c62eb"
        self.wi("one", A, "create", "--id", item, "--brief", LINK, "Old batch")
        self.wi("one", A, "log", item, "driver=workflow")
        self.wi("one", A, "claim", item)
        self.wi("one", A, "release", item)  # drops its lease; the claim below is by hand
        self.wi("one", A, "log", item, "status=claimed")
        self.assertIsNone(self.on_origin(item))
        r = self.wi("one", B, "fold", item)
        self.assertEqual("no", dict(l.split("=", 1) for l in r.stdout.splitlines())["holder_stale"], r.stdout)

    def test_07e_a_logged_wait_is_no_sign_of_life(self):
        fold = lambda: dict(l.split("=", 1) for l in self.wi("one", A, "fold", self.OTHER).stdout.splitlines())  # noqa: E731
        self.assertEqual(0, self.wi("one", A, "claim", self.OTHER).returncode)
        self.age_lease(self.OTHER)
        aged(self.T / "items-one" / f"{self.OTHER}.md")
        lease, last = self.on_origin(self.OTHER), fold()["holder_last"]
        r = self.wi("one", A, "log", "--origin", self.OTHER, "waits=WAITING since=2026-12-04T10:00:00Z",
                    WORK_ITEM_RENEW_SECS="0")
        self.assertIn("logged here only", r.stderr, "no such card on origin: the local line is the one a lease could ride")
        self.assertEqual((lease, last), (self.on_origin(self.OTHER), fold()["holder_last"]))
        self.wi("one", A, "release", self.OTHER)

    def test_07d_log_origin_lands_on_origins_copy_alone(self):
        path = f"state/global/items/{self.CHILD}.md"
        items = {m: self.T / m / "state/global/items" for m in ("one", "two")}
        env = {m: {"WORK_ITEM_DIR": str(items[m])} for m in items}
        for m in items:
            items[m].mkdir(parents=True)
            (items[m] / f"{self.CHILD}.md").write_text(f"# C\n\n## Brief\n{LINK}\n\n## Log\n"
                                                       "2026-12-04T10:00:00Z 077c62eb status=open owner=agent\n")
        log = lambda m, sid, *a: self.wi(m, sid, "log", "--origin", self.CHILD, *a, **env[m])  # noqa: E731
        r = log("one", A, "spent=1.00usd")
        self.assertEqual(0, r.returncode)
        self.assertIn("logged here only", r.stderr, "origin has no such card yet")
        self.assertIn("spent=1.00usd", (items["one"] / f"{self.CHILD}.md").read_text())
        g = lambda *a: subprocess.run(["git", *a], cwd=self.T / "one", env=self.env["one"], check=True,  # noqa: E731
                                      capture_output=True, text=True).stdout
        for args in (("add", "state"), ("commit", "-qm", "card"), ("pull", "-q", "--no-rebase", "origin", "main"),
                     ("push", "-q", "origin", "HEAD:main")):
            g(*args)
        r = log("two", B, "spent=2.00usd")
        self.assertEqual((0, ""), (r.returncode, r.stderr))
        self.assertNotIn("spent=2.00usd", (items["two"] / f"{self.CHILD}.md").read_text())
        g("fetch", "-q", "origin")
        lines = g("show", f"origin/main:{path}").splitlines()
        self.assertRegex(lines[-2], r" 077c62eb spent=1\.00usd$")
        self.assertRegex(lines[-1], r" 9a1b2c3d spent=2\.00usd$")
        self.assertEqual(2, log("one", A, "status=ready").returncode, "a status moves under the lock")

    def test_08_unreachable_origin_fails_the_claim(self):
        subprocess.run(["git", "remote", "set-url", "origin", str(self.T / "gone.git")],
                       cwd=self.T / "two", check=True)
        r = self.wi("two", B, "claim", self.OTHER)
        self.assertEqual(2, r.returncode, r.stderr)
        self.assertNotIn("status=claimed", (self.T / "items-two" / f"{self.OTHER}.md").read_text())

    def test_09_list_reads_the_leases_in_one_go(self):
        # A listing runs git a fixed few times, never once or more per leased
        # item; the claim a listing sees is the same one `lease` reports.
        kids = [f"17000002{n:02d}077c62eb" for n in range(6)]
        for k in kids:
            self.wi("one", A, "create", "--id", k, "--parent", self.PARENT, "--brief", LINK, f"Kid {k}")
            self.assertEqual(0, self.wi("one", A, "claim", k).returncode)
        shim = self.T / "shim"
        shim.mkdir()
        log = self.T / "git.log"
        real = shutil.which("git")
        (shim / "git").write_text(f'#!/bin/sh\necho "$1" >> {log}\nexec {real} "$@"\n')
        (shim / "git").chmod(0o755)
        env = {"PATH": f"{shim}:{os.environ['PATH']}"}
        r = self.wi("one", B, "list", **env)
        rows = {l.split("\t")[0]: l.split("\t") for l in r.stdout.splitlines()}
        for k in kids:
            self.assertEqual(["claimed", "077c62eb"], rows[k][2:4], "a live lease holds")
        runs = log.read_text().split() if log.exists() else []
        self.assertLessEqual(len(runs), 4, f"git ran per item: {runs}")



class FieldsTest(unittest.TestCase):
    """What a request lacks is named after the write, and never refuses it."""
    ID = "1700000950077c62eb"
    FULL = f"Which? {LINK} default: a undo: b until: 2027-01-01 risk: c evidence: e judgment: risk est: 2 min"

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.T = Path(t.name)

    def wi(self, *args):
        p = subprocess.run([sys.executable, str(WI), *args], capture_output=True, text=True,
                           env={**os.environ, "HOME": str(self.T), "CLAUDE_CODE_SESSION_ID": A,
                                "WORK_ITEM_DIR": str(self.T / "items")})
        self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def said(self, brief, owner="human-ruling"):
        p = self.wi("create", "--id", self.ID, "--owner", owner, "--brief", brief, "Ask")
        self.assertEqual(p.stdout, self.ID + "\n", "stdout is the id alone")
        self.assertIn(brief, (self.T / f"items/{self.ID}.md").read_text(), "written whatever it lacks")
        return p.stderr

    def test_a_full_decision_card_is_quiet(self):
        self.assertNotIn("lacks", self.said(self.FULL))

    def test_a_decision_card_that_passes_the_gate_is_told_the_rest(self):
        said = self.said(f"Which? {LINK} until: a risk: b evidence: c")
        self.assertIn("lacks default:, undo:, judgment:, est: <n> min|h (", said)

    def test_a_click_card_needs_only_an_estimate_with_a_unit(self):
        self.assertIn("lacks est: <n> min|h (", self.said(f"Click it {LINK} why you: learn est: 18", "human-click"))

    def test_an_agent_card_is_not_read(self):
        self.assertEqual(self.said(f"Do it {LINK}", "agent"), "")

    def test_a_rewrite_that_drops_the_link_is_named(self):
        self.said(self.FULL)
        self.assertIn("lacks a link (", self.wi("brief", self.ID, self.FULL.replace(LINK, "x")).stderr)

    def test_a_logged_until_counts(self):
        self.said(self.FULL)
        self.wi("log", self.ID, "until=2027-02-01")
        self.assertNotIn("lacks", self.wi("brief", self.ID, self.FULL.replace("until: 2027-01-01 ", "")).stderr)

    def test_a_tentative_adr_is_read_by_its_own_fields(self):
        said = self.said(f"Adopt? {LINK} kind: tentative ADR until: 2027-01-01 judgment: direction est: 5 min")
        self.assertIn("lacks settle:, repos: (", said)


class DecisionGateTest(unittest.TestCase):
    """A decision card new to the user is refused, and not written, while it
    lacks a field or says a fact is not checked."""
    ID = FieldsTest.ID
    FULL = FieldsTest.FULL
    setUp = FieldsTest.setUp

    def wi(self, *args):
        return subprocess.run([sys.executable, str(WI), *args], capture_output=True, text=True,
                              env={**os.environ, "HOME": str(self.T), "CLAUDE_CODE_SESSION_ID": A,
                                   "WORK_ITEM_DIR": str(self.T / "items")})

    def create(self, brief, owner="human-ruling"):
        return self.wi("create", "--id", self.ID, "--owner", owner, "--brief", brief, "Ask")

    def refused(self, p, *words):
        self.assertEqual((p.returncode, p.stdout), (1, ""), p.stderr)
        self.assertEqual(p.stderr.count("\n"), 1, "one line: prt relays only the last")
        for w in words:
            self.assertIn(w, p.stderr)

    def test_a_missing_field_is_refused_and_named(self):
        self.refused(self.create(f"Which? {LINK} default: a undo: b"), "lacks until:, risk:, evidence: (")
        self.assertFalse((self.T / f"items/{self.ID}.md").exists())

    def test_an_unchecked_fact_is_refused(self):
        for said in ("NOT tested", "not been checked", "not yet verified", "wasn't reproduced", "wasn’t verified", "unverified",
                     "not checked in CI", "never checked in production", "could not be verified", "can't be confirmed",
                     "cannot be tested"):
            with self.subTest(said):
                self.refused(self.create(f"{self.FULL} The claim: {said}."), f'"{said.split(" in ")[0]}"', "`unchecked: ")

    def test_an_unchecked_fact_with_its_cost_passes(self):
        p = self.create(f"{self.FULL} The claim was not tested. unchecked: whether it holds, one bench day")
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_a_checked_fact_passes(self):
        for i, said in enumerate(("Tested and checked; no test is needed.", "[map](https://x.y/untested-paths.md)",
                                  "The label is `not verified`.", "The file was never checked in.",
                                  "It was not checked in to git.", "The crash could not be reproduced.")):
            with self.subTest(said):
                p = self.wi("create", "--id", f"{self.ID[:-1]}{i}", "--owner", "human-ruling", "--brief",
                            f"{self.FULL} {said}", "Ask")
                self.assertEqual(p.returncode, 0, p.stderr)

    def test_a_tentative_adr_needs_only_its_date(self):
        brief = f"Adopt? {LINK} kind: tentative ADR settle: a repos: b judgment: direction"
        self.refused(self.create(brief), "lacks until: (")
        self.assertEqual(self.create(f"{brief} until: 2027-01-01").returncode, 0)

    def test_other_owners_are_not_gated(self):
        self.assertEqual(self.create(f"Do it {LINK} not tested", "agent").returncode, 0)

    def test_handing_an_agent_card_to_the_user_is_gated_the_first_time_only(self):
        bare = f"Which? {LINK} risk: a evidence: b"
        self.assertEqual(self.create(bare, "agent").returncode, 0)
        self.refused(self.wi("log", self.ID, "owner=human-ruling"), "lacks until: (")
        self.assertEqual(self.wi("log", self.ID, "owner=human-ruling until=2027-02-01").returncode, 0)
        self.assertEqual(self.wi("log", self.ID, "owner=agent").returncode, 0)
        self.assertEqual(self.wi("brief", self.ID, f"Which? {LINK}").returncode, 0, "a rewrite is never refused")
        self.assertEqual(self.wi("log", self.ID, "owner=human-ruling").returncode, 0, "it was the user's before")

    def test_a_handover_logged_after_text_counts_and_the_title_is_not_read(self):
        p = self.wi("create", "--id", self.ID, "--owner", "agent", "--brief", self.FULL, "Drop the unverified rows?")
        self.assertEqual(p.returncode, 0, p.stderr)
        p = self.wi("log", self.ID, "sent for an answer", "owner=human-ruling")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.wi("brief", self.ID, f"Which? {LINK}").returncode, 0)
        self.assertEqual(self.wi("log", self.ID, "owner=human-ruling").returncode, 0, "it was the user's before")


class WordingTest(unittest.TestCase):
    """The report on a request's wording: printed after the item is written,
    and never a reason the item is not. Vale is a stub that matches one word."""
    ID = "1700000900077c62eb"
    ASKED = f"{LINK} default: a undo: b until: c risk: d evidence: e judgment: risk est: 1 min"
    STUB = """#!/usr/bin/env python3
import json, sys
text = sys.stdin.read()
at = text.find("likely")
hit = {"Check": "Wording.HedgeAndStackedHedge", "Line": 1, "Span": [at + 1, at + 6], "Match": "likely", "Message": ""}
print(json.dumps({"stdin.md": [hit] if at >= 0 else []}))
"""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.T = Path(t.name)
        self.tool = SCRIPT
        self.vale = self.T / "home/.local/bin/vale"
        self.vale.parent.mkdir(parents=True)
        self.stub(self.STUB)

    def stub(self, text):
        self.vale.write_text(text)
        self.vale.chmod(0o755)

    def wi(self, *args, code=0):
        p = subprocess.run([sys.executable, str(self.tool), *args], capture_output=True, text=True,
                           env={**os.environ, "HOME": str(self.T / "home"), "TMPDIR": str(self.T),
                                "CLAUDE_CODE_SESSION_ID": A, "WORK_ITEM_DIR": str(self.T / "items")})
        self.assertEqual(p.returncode, code, p.stderr)
        return p

    def request(self, brief, owner="human-ruling"):
        return self.wi("create", "--id", self.ID, "--owner", owner, "--brief", brief, "Ask")

    def rows(self):
        return [json.loads(ln) for f in (self.T / "metrics/wording").rglob("*.jsonl") for ln in f.read_text().splitlines()]

    def copy(self):
        """The tool with its own lib/ and config.json, to change."""
        root = SCRIPT.parent.parent
        shutil.copytree(root / "lib", self.T / "layer/lib", ignore=shutil.ignore_patterns("*.test.py", "__pycache__"))
        (self.T / "layer/bin").mkdir()
        shutil.copy(root / "config.json", self.T / "layer")
        self.tool = Path(shutil.copy(SCRIPT, self.T / "layer/bin"))
        return self.T / "layer"

    def test_a_match_is_printed_and_the_item_is_written(self):
        p = self.request(f"It is likely off. {self.ASKED}")
        self.assertEqual(p.stdout, self.ID + "\n", "stdout is the id alone")
        self.assertIn('"likely"', p.stderr)
        self.assertIn(f"It is likely off. {self.ASKED}", (self.T / f"items/{self.ID}.md").read_text())

    def test_a_rewrite_logs_both_versions(self):
        self.request(f"It is likely off.\n\nSecond part. {self.ASKED}")
        p = self.wi("brief", self.ID, "--points", "3", f"It is off. {self.ASKED}")
        self.assertEqual(p.stderr, "", "nothing matched, nothing said")
        self.wi("brief", self.ID, f"It is on. {self.ASKED}")
        one, two, three = self.rows()
        self.assertEqual([m["text"] for m in one["matches"]], ["likely"])
        self.assertIsNone(one["before"])
        self.assertEqual((two["before"], two["after"], two["matches"]), (one["after"], f"It is off. {self.ASKED}", []))
        self.assertEqual(three["before"], two["after"], "the points line is no part of the text")
        self.assertEqual({(r["ref"], r["session_id"]) for r in self.rows()}, {(self.ID, A)})

    def test_only_a_request_is_checked(self):
        self.assertEqual(self.request(f"It is likely off. {self.ASKED}", owner="agent").stderr, "")
        self.wi("brief", self.ID, f"It is likely on. {self.ASKED}")
        self.wi("log", self.ID, "owner=human-ruling")
        self.assertEqual(self.rows(), [])
        self.assertIn("likely", self.wi("brief", self.ID, f"It is likely on. {self.ASKED}").stderr, "now it is one")

    def test_a_replayed_create_is_logged_once(self):
        self.request(f"It is likely off. {self.ASKED}")
        self.request(f"It is likely off. {self.ASKED}")
        self.assertEqual(len(self.rows()), 1)

    def test_a_vale_that_fails_is_quiet_and_in_the_log(self):
        self.stub("#!/bin/sh\nexit 2\n")
        p = self.request(f"It is likely off. {self.ASKED}")
        self.assertEqual((p.stdout, p.stderr), (self.ID + "\n", ""))
        self.assertIn("exited 2", self.rows()[0]["error"])
        self.assertTrue((self.T / f"items/{self.ID}.md").is_file())

    def test_a_check_that_cannot_run_never_fails_the_write(self):
        (self.copy() / "lib/wording.py").write_text("raise RuntimeError('broken')\n")
        self.assertIn("broken", self.request(f"It is likely off. {self.ASKED}").stderr)
        self.assertTrue((self.T / f"items/{self.ID}.md").is_file())

    def test_config_turns_it_off(self):
        f = self.copy() / "config.json"
        cfg = json.loads(f.read_text())
        cfg["wording"]["requests"] = False
        f.write_text(json.dumps(cfg))
        self.assertEqual(self.request(f"It is likely off. {self.ASKED}").stderr, "")
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
