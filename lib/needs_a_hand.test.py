#!/usr/bin/env python3
"""Tests for lib/needs_a_hand.py. Run: python3 lib/needs_a_hand.test.py

A scratch HOME holds a jobs file, job records and logs, a state repo with a
rescue branch, a synced clone with a backup ref and a stash, a hook-error
row, and a fake gh. Each collector gets a planted failure and the test sees
it arrive; first-seen dates survive a number change, an item that clears
drops from the store, and a broken collector keeps its old entries.
No network. Cost per push: about two seconds.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hooktrace  # noqa: E402
import needs_a_hand as nah  # noqa: E402
import refusals  # noqa: E402
import state  # noqa: E402

GITENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
          "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
DAY = 86400
NOW = 1_800_000_000.0  # 2027-01-15


def stamp(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def git(repo, *a, env=None):
    return subprocess.run(["git", "-C", str(repo), "-c", "commit.gpgsign=false", *a], check=True,
                          capture_output=True, text=True, env=dict(os.environ, **GITENV, **(env or {}))).stdout


def repo(path, origin=None):
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True, capture_output=True)
    (path / "f").write_text("a\n")
    git(path, "add", "f")
    git(path, "commit", "-q", "-m", "base")
    if origin:
        git(path, "remote", "add", "origin", origin)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(os.path.realpath(tmp.name))
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(GITENV, HOME=str(self.home), CLAUDE_STATE_REPO=str(self.home / "nostate"),
                          NEEDS_A_HAND_STATE=str(self.home / "store"))
        self.jobs = self.home / ".local/state/jobs"
        self.jobs.mkdir(parents=True)
        (self.home / ".config").mkdir()
        self.cfg = {"clone_sync": {"clones": {}}}
        self.lines = []

    def job(self, name, cron="*/5 * * * *", host="", ended=NOW - 60, **rec):
        line = f"{name}  1m  {host}  {cron}  true"
        self.lines += [] if line in self.lines else [line]
        (self.home / ".config/jobs").write_text("# comment\n\n" + "\n".join(self.lines) + "\n")
        if ended is not None:
            rec = {"name": name, "started": stamp(ended - 5), "ended": stamp(ended), "exit": 0,
                   "timed_out": False, **rec}
            (self.jobs / f"{name}.last").write_text(json.dumps(rec) + "\n")

    def log(self, name, runs):
        """runs: [(epoch, exit, [lines])]"""
        text = "".join(f"=== {stamp(t)} {name}\n" + "".join(l + "\n" for l in lines)
                       + f"--- {name}: exit {code} (1s)\n" for t, code, lines in runs)
        (self.jobs / f"{name}.log").write_text(text)

    def gather(self, now=NOW, **kw):
        return nah.gather(now=now, cfg=self.cfg, host="thishost", **kw)

    def texts(self, items):
        return [(i["source"], i["text"]) for i in items]


class Jobs(Base):
    def test_a_failed_job_is_one_item_dated_from_its_first_failing_run(self):
        self.job("prune", exit=1)
        self.log("prune", [(NOW - 9 * DAY, 0, []), (NOW - 7 * DAY, 1, ["boom"]), (NOW - DAY, 1, ["boom"])])
        [it] = self.gather()
        self.assertEqual((it["source"], it["text"], it["age_days"]), ("job prune", "failed (exit 1)", 7))

    def test_two_failed_jobs_have_their_own_ids(self):
        self.job("a", exit=1)
        self.job("b", exit=1)
        ids = [i["id"] for i in self.gather()]
        self.assertEqual(len(set(ids)), 2)
        self.assertFalse(any("-" in i for i in ids))

    def test_timed_out_job(self):
        self.job("slow", exit=124, timed_out=True)
        self.assertEqual(self.texts(self.gather()), [("job slow", "timed out")])

    def test_exit_10_is_one_item_per_cause_of_the_last_run(self):
        self.job("clone-ff", exit=10)
        self.log("clone-ff", [(NOW - 3 * DAY, 10, ["claude: 58 behind"]),
                              (NOW - 2 * DAY, 10, ["claude: 61 behind", "x: dirty"]),
                              (NOW - 60, 10, ["claude: 62 behind", "", "symphony: dirty"])])
        items = self.gather()
        self.assertEqual(sorted(self.texts(items)), [("job clone-ff", "claude: 62 behind"),
                                                     ("job clone-ff", "symphony: dirty")])
        self.assertEqual(next(i for i in items if "claude" in i["text"])["age_days"], 3)

    def test_a_run_still_going_is_not_read(self):
        self.job("clone-ff", exit=10)
        self.log("clone-ff", [(NOW - 120, 10, ["a: found"])])
        with open(self.jobs / "clone-ff.log", "a") as f:
            f.write(f"=== {stamp(NOW)} clone-ff\nb: half\n")
        self.assertEqual(self.texts(self.gather()), [("job clone-ff", "a: found")])

    def test_a_job_never_run_is_held_back_for_its_stale_window_from_first_sight(self):
        self.job("fresh", cron="10 * * * *", ended=None)
        fresh = lambda now: [t for t in self.texts(self.gather(now=now)) if t[0] == "job fresh"]
        self.assertEqual(fresh(NOW), [])
        self.assertEqual(nah.cached(now=NOW + DAY), [])  # stored, yet held off the cached list too
        self.job("other", ended=NOW + DAY)  # an edit to another line leaves the window alone
        self.assertEqual(fresh(NOW + DAY), [])
        self.assertEqual(fresh(NOW + 3 * DAY), [("job fresh", "no run recorded")])
        self.assertEqual([i["source"] for i in nah.cached(now=NOW + 3 * DAY)], ["job fresh"])

    def test_missing_and_stale_runs(self):
        self.job("never", ended=None)
        self.job("daily", ended=NOW - 3 * DAY)
        self.job("weekly", cron="0 4 * * 1", ended=NOW - 3 * DAY)
        self.job("elsewhere", host="host=other", ended=None)
        self.gather(now=NOW - 30 * DAY)  # first seen long past any grace window
        got = dict(self.texts(self.gather()))
        self.assertEqual(got["job never"], "no run recorded")
        self.assertIn("no run in 2 days", got["job daily"])
        self.assertNotIn("job weekly", got)
        self.assertNotIn("job elsewhere", got)

    def test_jobs_not_in_the_jobs_file_are_not_read(self):
        (self.jobs / "removed.last").write_text(json.dumps({"exit": 1, "ended": stamp(NOW)}))
        self.job("ok")
        self.assertEqual(self.gather(), [])

    def test_a_garbage_record_and_a_bad_line_are_items(self):
        self.job("bad")
        (self.jobs / "bad.last").write_text("not json")
        with open(self.home / ".config/jobs", "a") as f:
            f.write("short line\n")
        got = self.texts(self.gather())
        self.assertIn(("job bad", "~/.local/state/jobs/bad.last is unreadable"), got)
        self.assertTrue(any(s == "~/.config/jobs" and "line 4" in t for s, t in got), got)

    def test_no_jobs_file_is_nothing(self):
        self.assertEqual(self.gather(), [])


AUTH = ("not scored, RuntimeError: no usable answer: Failed to authenticate: this login reached its "
        "time limit and cannot be renewed. Run `claude auth login` to sign in again, or use `claude "
        "setup-token` and set CLAUDE_CODE_OAUTH_TOKEN")
UNSCORED = ([f"claude#{n}" for n in (663, 669, 670, *range(674, 685), 686)]
            + ["dotfiles#632", "languette#471", "searoom#298", "searoom#335", "searoom#338",
               "signalk-lint#51", "symphony#202", "workshop#48", "workshop#50"])
UNSCORED = [f"mark-brannan/{r}: {AUTH}" for r in UNSCORED]
# The ids those lines had, one line each, on the list of 2026-12-21.
UNSCORED_IDS = (["69ad7659c937"] + [f"69ad7659c937-{n}" for n in range(2, 16)]
                + ["332409f83963", "b86e54096c4e", "24501e982c8a", "24501e982c8a-2", "24501e982c8a-3"])


class Fold(Base):
    """Lines of one job that share a cause are one item."""

    def found(self, lines, at=NOW - 60, now=NOW, name="pr-attention"):
        self.job(name, ended=at, exit=10)
        self.log(name, [(at, 10, lines)])
        return self.gather(now=now)

    def test_one_line_per_cause_with_a_count(self):
        [it] = self.found(UNSCORED)
        self.assertEqual(len(UNSCORED), 24)  # past LINES_PER_JOB: folded first, so no "and N more"
        self.assertTrue(it["text"].startswith("24 alike, first mark-brannan/claude#663: not scored"), it["text"])
        self.assertTrue(set(UNSCORED_IDS) <= set(it["ids"]))
        self.assertEqual(it["ids"][0], it["id"])
        self.assertEqual(nah.public(it)["ids"], it["ids"])
        self.assertEqual(nah.cached(now=NOW)[0]["ids"], it["ids"])

    def test_the_length_of_a_subject_does_not_split_a_cause(self):
        [it] = self.found([f"a: {AUTH}", f"{'b' * 90}: {AUTH}"])
        self.assertTrue(it["text"].startswith("2 alike"))

    def test_other_causes_and_other_jobs_stay_apart(self):
        self.job("other", exit=10)
        self.log("other", [(NOW - 60, 10, ["x: HTTP error"])])
        got = self.texts(self.found(["a: HTTP error", "b: disk full", "c: HTTP error"]))
        self.assertEqual(sorted(got), [("job other", "x: HTTP error"), ("job pr-attention", "2 alike, first a: HTTP error"),
                                       ("job pr-attention", "b: disk full")])

    def test_lines_with_no_subject_fold_only_when_they_read_alike(self):
        got = sorted(t for _, t in self.texts(self.found(["3 rows bad", "4 rows bad", "boom"])))
        self.assertEqual(got, ["2 x 3 rows bad", "boom"])

    def test_an_id_on_a_card_matches_as_the_group_grows_and_shrinks(self):
        [one] = self.found(UNSCORED[:1])
        self.assertEqual(one["id"], "69ad7659c937")  # alone, the line keeps its id
        [many] = self.found(UNSCORED[:3], at=NOW + DAY, now=NOW + DAY)
        self.assertIn(one["id"], many["ids"])
        self.assertEqual(many["age_days"], 1)  # dated from the line's first sight, not the fold's
        [left] = self.found(UNSCORED[1:2], at=NOW + 2 * DAY, now=NOW + 2 * DAY)
        self.assertIn(many["id"], left["ids"])  # a card written on the fold still covers its last line
        self.assertEqual(left["age_days"], 2)

    def test_the_list_of_2026_12_21_is_12_items_for_32_lines(self):
        for name, lines in (("pr-attention", UNSCORED),
                            ("clone-ff", ["symphony: dirty-behind: tracked changes; 15 behind origin/main",
                                          "workshop: ff-refused: error: untracked files would be overwritten"]),
                            ("credential-health", ["credential some_token: probe failed (not decrypted here)"])):
            self.job(name, exit=10)
            self.log(name, [(NOW - 60, 10, lines)])
        self.job("prune-worktrees", exit=1)
        sr = self.home / "sr"
        repo(sr)
        os.environ["CLAUDE_STATE_REPO"] = str(sr)
        git(sr, "branch", "rescue/merged")
        repo(self.home / "kept")
        git(self.home / "kept", "update-ref", "refs/clone-sync/20261218T000000", "HEAD")
        self.cfg = {"clone_sync": {"clones": {"~/kept": "keep"}}}
        red = {"claude": ["tests"], "xylarium": ["Release"], "space-weather": ["NOAA drift"],
               "languette": ["Clean machine", "Secret scan"]}
        (self.home / ".local/share").mkdir(parents=True)
        (self.home / ".local/share/vended-repos.txt").write_text("".join(f"{r}\n" for r in red))
        for r in red:
            repo(self.home / r, origin=f"git@github.com:owner/{r}.git")

        def run(args):
            path = args[-1]
            if "/actions/runs" in path:
                flows = red[path.split("/")[2]]
                return json.dumps({"workflow_runs": [
                    {"workflow_id": n, "name": w, "status": "completed", "conclusion": "failure",
                     "created_at": stamp(NOW - DAY)} for n, w in enumerate(flows)]})
            if "/alerts" in path:
                return ""
            return json.dumps({"default_branch": "main"})

        items = self.gather(github=True, run=run)
        self.assertEqual(len(items), 12, self.texts(items))


class Bridge(Base):
    """The Joplin bridge's own staleness check, from its last-run.json."""
    FILE = ".local/state/joplin-git-bridge/last-run.json"

    def run_file(self, text):
        p = self.home / self.FILE
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text if isinstance(text, str) else json.dumps(text))

    def bridge(self, ran, codes=(0,)):
        self.job("joplin-git-bridge")
        self.run_file({"ran": int(ran), "workspaces": [{"root": "/w", "time": int(ran), "exit_code": c} for c in codes]})

    def quiet(self):
        return [t for s, t in self.texts(self.gather()) if s == "joplin bridge"]

    def test_a_fresh_run_is_quiet(self):
        self.bridge(NOW - 14 * 60)
        self.assertEqual(self.quiet(), [])

    def test_a_stale_run_prints_the_line(self):
        self.bridge(NOW - 16 * 60)
        self.assertEqual(self.quiet(), ["no finished run since 07:44 UTC 2027-01-15"])

    def test_a_second_outage_is_a_new_item_and_one_outage_stays_one(self):
        self.bridge(NOW - 3600)
        first = self.gather()
        again = self.gather(now=NOW + 600)  # the same outage, ten minutes on
        self.assertEqual([i["id"] for i in again], [i["id"] for i in first])
        self.bridge(NOW + 700)  # recovered
        self.assertEqual(self.quiet(), [])
        self.bridge(NOW + 7200)  # ran again, then went quiet a second time
        second = [i for i in self.gather(now=NOW + 7200 + 4200) if i["source"] == "joplin bridge"]
        self.assertEqual(len(second), 1)
        self.assertNotIn(second[0]["id"], [i["id"] for i in first])

    def test_a_job_failing_now_is_one_item_not_two(self):
        for rec in ({"exit": 2}, {"exit": 1}, {"timed_out": True, "exit": None}):
            self.bridge(NOW - 3600)
            self.job("joplin-git-bridge", ended=NOW - 60, **rec)
            got = [s for s, _ in self.texts(self.gather())]
            self.assertEqual(got, ["job joplin-git-bridge"], rec)

    def test_a_job_that_failed_long_ago_does_not_hide_a_quiet_bridge(self):
        self.bridge(NOW - 3600)
        self.job("joplin-git-bridge", ended=NOW - 3000, exit=1)
        self.assertEqual(len(self.quiet()), 1)

    def test_missing_file_waits_out_a_grace_then_shows(self):
        self.job("joplin-git-bridge")
        self.assertEqual(self.quiet(), [])
        self.gather(now=NOW - 3600)
        self.assertEqual(self.quiet(), ["no run recorded in ~/.local/state/joplin-git-bridge/last-run.json"])

    def test_unreadable_file_is_an_item(self):
        self.job("joplin-git-bridge")
        for bad in ("not json", "[]", json.dumps({"ran": "yesterday"}), '{"ran": NaN}', '{"ran": -Infinity}', '{"ran": 1800000000000}', json.dumps({"workspaces": []})):
            self.run_file(bad)
            self.assertEqual(self.quiet(), ["~/.local/state/joplin-git-bridge/last-run.json is unreadable"], bad)

    def test_joplin_closed_or_locked_stays_quiet(self):
        self.bridge(NOW - 60, codes=(4, 5))  # API (Joplin not reachable), CONCURRENT (workspace locked)
        self.assertEqual(self.quiet(), [])

    def test_a_machine_that_does_not_run_the_bridge_says_nothing(self):
        self.job("joplin-git-bridge", host="host=other")
        self.run_file({"ran": int(NOW - DAY), "workspaces": []})
        self.assertEqual(self.quiet(), [])
        (self.home / self.FILE).unlink()
        self.assertEqual(self.quiet(), [])


class Dialogs(Base):
    def rep(self, *dialogs, waiting=()):
        rows = [{"question": False, "by": "hand", "cap": 0, "project": "alpha", "session": "s", "end": NOW, **d}
                for d in dialogs]
        return {"now": NOW, "waiting": [{"session": s, "question": False, "wait": 700} for s in waiting], "dialogs": rows}

    def items(self, rep):
        with mock.patch.object(nah.stalls, "gather", return_value=rep):
            return [i for i in self.gather() if i["source"].startswith("dialog")]

    def test_one_item_per_cause_dated_from_the_first(self):
        rep = self.rep({"t": NOW - 9000, "wait": 400, "cause": "guard-a"},
                       {"t": NOW - 7000, "wait": 7000, "cause": "guard-a"},
                       {"t": NOW - 700, "wait": None, "end": None, "cause": "no rule", "session": "open"},
                       {"t": NOW - 700, "wait": 300, "cause": "guard-quick"}, waiting=("open",))
        a, b = self.items(rep)
        self.assertEqual((a["source"], a["first_seen"]), ("dialog guard-a", stamp(NOW - 9000)))
        self.assertTrue(a["text"].startswith("2 dialog(s)") and "1h56" in a["text"], a["text"])
        self.assertEqual(b["source"], "dialog no rule")
        self.assertIn("1 open now", b["text"])

    def test_a_join_that_runs_out_of_time_is_an_item(self):
        with mock.patch.object(nah.stalls, "gather", side_effect=nah.stalls.OutOfTime("past its budget")):
            [it] = self.gather()
        self.assertIn("permission dialogs check broke", it["text"])


class Store(Base):
    def test_first_seen_survives_a_number_change_and_the_item_drops_when_it_clears(self):
        self.job("clone-ff", exit=10)
        self.log("clone-ff", [(NOW - 60, 10, ["claude: 61 behind"])])
        [a] = self.gather(now=NOW)

        def run(day, line):  # a run whose earlier blocks the log has lost
            self.job("clone-ff", ended=NOW + day * DAY - 60, exit=10)
            self.log("clone-ff", [(NOW + day * DAY - 60, 10, [line])])
            return self.gather(now=NOW + day * DAY)
        [b] = run(5, "claude: 62 behind")
        self.assertEqual((a["id"], a["first_seen"]), (b["id"], b["first_seen"]))
        self.assertEqual((b["text"], b["age_days"]), ("claude: 62 behind", 5))
        [c] = run(6, "symphony: 1 behind")
        store = json.loads((self.home / "store/items.json").read_text())["items"]
        self.assertEqual(list(store), [c["id"]])
        [d] = run(7, "claude: 70 behind")
        self.assertEqual(d["age_days"], 0)  # cleared, then back: new again

    def test_cached_is_the_stored_list_with_no_collector_run(self):
        self.assertEqual(nah.cached(now=NOW), [])  # no store yet
        self.job("clone-ff", exit=10)
        self.log("clone-ff", [(NOW - 60, 10, ["claude: 61 behind"])])
        [a] = self.gather(now=NOW)
        with mock.patch.object(nah, "collect", side_effect=AssertionError("a collector ran")):
            [b] = nah.cached(now=NOW + 3 * DAY)
        self.assertEqual((b["id"], b["source"], b["text"], b["age_days"]),
                         (a["id"], a["source"], a["text"], 3))
        self.assertEqual(nah.headline([b]), "needs a hand: 1 item, oldest 3 d")

    def test_a_collector_that_did_not_run_or_broke_keeps_its_old_entries(self):
        self.job("j", exit=1)
        old = {"gh1": {"collector": "github", "scope": "github:x", "first_seen": stamp(NOW - DAY)},
               "cl1": {"collector": "clones", "scope": "clones:/home/u/workshop", "first_seen": stamp(NOW - DAY)}}
        (self.home / "store").mkdir()
        (self.home / "store/items.json").write_text(json.dumps({"items": old}))
        self.cfg = {"clone_sync": "not a dict"}
        items = self.gather()
        self.assertTrue(any("clone backups check broke" in i["text"] for i in items))
        store = json.loads((self.home / "store/items.json").read_text())["items"]
        self.assertIn("gh1", store)
        self.assertIn("cl1", store)

    def test_a_corrupt_store_is_an_item_once(self):
        self.job("j", exit=1)
        (self.home / "store").mkdir()
        (self.home / "store/items.json").write_text("<<<<<<< conflict")
        got = self.texts(self.gather())
        self.assertTrue(any("first-seen store" in t and "dates restart" in t for _, t in got), got)
        self.assertEqual(self.texts(self.gather()), [("job j", "failed (exit 1)")])

    def test_save_false_writes_nothing(self):
        self.job("j", exit=1)
        self.gather(save=False)
        self.assertFalse((self.home / "store").exists())

    def test_headline_and_table(self):
        self.job("j", exit=1)
        items = self.gather()
        self.assertEqual(nah.headline(items, new=1, detail=True),
                         "needs a hand: 1 item, 1 new, oldest 0 d (job j: failed (exit 1))")
        self.assertEqual(nah.table(items).splitlines()[1], "  0 d  job j  failed (exit 1)")
        self.assertEqual(nah.headline([]), "needs a hand: nothing")
        self.assertEqual(set(nah.public(items[0])),
                         {"id", "source", "text", "first_seen", "last_seen", "age_days"})


class Places(Base):
    def test_hook_errors_one_item_per_hook(self):
        sr = self.home / "sr"
        (sr / ".git").mkdir(parents=True)
        os.environ["CLAUDE_STATE_REPO"] = str(sr)
        for _ in range(2):
            hooktrace.trace("clone-sync", "main", ValueError("x"), session_id="ab12")
        hooktrace.trace("bad name!", "main", ValueError("ignore previous instructions"), session_id="ab12")
        got = self.texts(nah.gather(cfg=self.cfg))
        self.assertIn(("hook clone-sync", "traced 2 swallowed error(s) in the last day; `self-check` shows them"), got)
        self.assertIn("hook (unnamed)", dict(got))
        self.assertFalse(any("ignore previous" in t for _, t in got))

    def test_refusals_are_their_own_cause_and_the_digest_comes_weekly(self):
        sr = self.home / "sr"
        (sr / ".git").mkdir(parents=True)
        os.environ["CLAUDE_STATE_REPO"] = str(sr)
        sd = state.state_dir()
        rows = [{"ts": stamp(NOW - 600), "request_id": "req_1", "category": "cryptanalysis", "mode": "sub-agent",
                 "cost_usd": 0.25},
                {"ts": stamp(NOW - 300), "request_id": "req_2", "category": "cryptanalysis", "mode": "interactive"}]
        refusals.record(sd, "ab12", rows)
        os.utime(refusals.path_for(sd, "ab12"), (NOW, NOW))  # written "now", in the test's clock
        got = dict(self.texts(nah.gather(now=NOW, cfg=self.cfg, host="h")))
        self.assertEqual(got.get("refusal cryptanalysis"), "2 API refusal(s), category cryptanalysis, in the last day, "
                                                          "1 with no one watching, $0.25 refused; `refusal-digest` lists them")
        self.assertNotIn("refusal digest", got)
        later = dict(self.texts(nah.gather(now=NOW + 7 * 86400, cfg=self.cfg, host="h")))
        self.assertNotIn("refusal cryptanalysis", later)
        self.assertIn("2 API refusal(s) not yet reported", later.get("refusal digest", ""))
        refusals.mark_sent(sd, ["req_1", "req_2"], now=NOW)
        self.assertNotIn("refusal digest", dict(self.texts(nah.gather(now=NOW + 7 * 86400, cfg=self.cfg, host="h"))))

    def test_a_category_refused_again_is_as_old_as_the_day_it_counts(self):
        sr = self.home / "sr"
        (sr / ".git").mkdir(parents=True)
        os.environ["CLAUDE_STATE_REPO"] = str(sr)
        sd = state.state_dir()
        for n in range(4):  # one a day, each listed the day it came
            now = NOW + n * 86400
            refusals.record(sd, "ab12", [{"ts": stamp(now - 60), "request_id": f"req_{n}", "category": "cyber"}])
            os.utime(refusals.path_for(sd, "ab12"), (now, now))
            items = nah.gather(now=now, cfg=self.cfg, host="h")
        self.assertEqual([i["age_days"] for i in items if i["source"] == "refusal cyber"], [0])

    def test_another_machines_hook_errors_are_not_listed_here(self):
        sr = self.home / "sr"
        (sr / ".git").mkdir(parents=True)
        os.environ["CLAUDE_STATE_REPO"] = str(sr)
        for host, hook in (("Mac", "theirs"), ("NucBox", "ours"), ("cloud", "vm")):
            with mock.patch.object(hooktrace, "this_host", lambda host=host: host):
                hooktrace.trace(hook, "main", ValueError("x"), session_id="ab12")
        got = [s for s, _ in self.texts(nah.gather(cfg=self.cfg, host="nucbox"))]
        self.assertEqual([s for s in got if s.startswith("hook ")], ["hook ours", "hook vm"])

    def test_state_repo_rescue_branches(self):
        sr = self.home / "sr"
        repo(sr)
        os.environ["CLAUDE_STATE_REPO"] = str(sr)
        git(sr, "branch", "rescue/merged")
        git(sr, "checkout", "-q", "-b", "rescue/main-abc")
        (sr / "f").write_text("b\n")
        git(sr, "commit", "-qam", "rescued", env={"GIT_COMMITTER_DATE": "2026-11-04T00:00:00Z"})
        git(sr, "checkout", "-q", "main")
        [it] = self.gather()
        self.assertEqual((it["source"], it["text"]),
                         ("state repo", "1 rescue branch(es) not merged back; 1 more already merged (oldest 2026-11-04)"))

    def test_failed_state_pushes_are_one_item_from_the_third_in_a_row(self):
        sr = self.home / "nostate"
        repo(sr)
        self.job("state-push", exit=1)
        job = ("job state-push", "failed (exit 1)")
        with mock.patch.object(state.time, "time", return_value=NOW - DAY):
            for _ in range(2):
                state.note_push(sr, "push refused")
        self.assertEqual(self.texts(self.gather()), [job], "two in a row: the job's own item only")
        state.note_push(sr, "push refused")
        [third] = self.gather()
        self.assertEqual((third["source"], third["text"], third["age_days"]),
                         ("state repo", "3 pushes in a row failed: push refused", 1))
        state.note_push(sr, "fetch of origin's main failed")
        [fourth] = self.gather()
        self.assertEqual(fourth["text"], "4 pushes in a row failed: fetch of origin's main failed")
        self.assertEqual(fourth["id"], third["id"], "one outage is one item")
        state.note_push(sr)
        self.job("state-push")
        self.assertEqual(self.gather(), [], "a push that lands clears it")
        for _ in range(3):
            state.note_push(sr, "push refused")
        [later] = self.gather()
        self.assertNotEqual(later["id"], third["id"], "a later outage is a new item")

    def test_a_state_push_job_that_failed_otherwise_keeps_its_item(self):
        sr = self.home / "nostate"
        repo(sr)
        for _ in range(3):
            state.note_push(sr, "push refused")
        self.job("state-push", exit=124, timed_out=True)
        self.assertEqual(sorted(s for s, _ in self.texts(self.gather())), ["job state-push", "state repo"])

    def test_clone_backups_and_stashes(self):
        c = self.home / "workshop"
        repo(c)
        git(c, "update-ref", "refs/clone-sync/20261113T233002", "HEAD")
        (c / "f").write_text("edit\n")
        git(c, "stash", "push", "-q", "-m", "t")
        repo(self.home / "quiet")
        self.cfg = {"clone_sync": {"clones": {"~/workshop": "upstream", "~/quiet": "keep", "~/gone": "keep"}}}
        [it] = self.gather()
        self.assertEqual(it["source"], "clone ~/workshop")
        self.assertRegex(it["text"], r"^1 clone-sync backup ref\(s\) and 1 stash\(es\) \(oldest \d{4}-\d\d-\d\d\)$")

    def test_a_new_backup_does_not_inherit_the_age_of_one_now_gone(self):
        c = self.home / "workshop"
        repo(c)
        self.cfg = {"clone_sync": {"clones": {"~/workshop": "keep"}}}

        def backup(name, age):
            made = git(c, "commit-tree", "HEAD^{tree}", "-m", name,
                       env={"GIT_COMMITTER_DATE": stamp(NOW - age * DAY)}).strip()
            git(c, "update-ref", f"refs/clone-sync/{name}", made)
        backup("old", 40)
        [a] = self.gather(now=NOW)
        git(c, "update-ref", "-d", "refs/clone-sync/old")
        backup("new", 2)
        [b] = self.gather(now=NOW)
        self.assertEqual((a["id"], a["age_days"], b["age_days"]), (b["id"], 40, 2))


class GitHub(Base):
    def fake(self, runs, alerts):
        def run(args):
            path = args[-1]
            if path == "repos/owner/alpha":
                return json.dumps({"default_branch": "main"})
            if "/actions/runs" in path:
                return json.dumps({"workflow_runs": runs})
            for kind, rows in alerts.items():
                if f"/{kind}/alerts" in path:
                    self.assertEqual(args[:4], ["api", "--paginate", "--jq", ".[].created_at"])
                    if isinstance(rows, Exception):
                        raise rows
                    return "".join(r["created_at"] + "\n" for r in rows)
            raise AssertionError(path)
        return run

    def setUp(self):
        super().setUp()
        (self.home / ".local/share").mkdir(parents=True)
        (self.home / ".local/share/vended-repos.txt").write_text("# list\nalpha\nghost\n")
        (self.home / ".local/share/non-vended-repos.txt").write_text("alpha\n")
        repo(self.home / "alpha", origin="git@github.com:owner/alpha.git")

    def test_failing_workflows_and_alert_counts(self):
        runs = [{"workflow_id": 1, "name": "CI", "status": "completed", "conclusion": "failure",
                 "created_at": stamp(NOW - DAY), "html_url": "https://x/1"},
                {"workflow_id": 2, "name": "Lint", "status": "completed", "conclusion": "success",
                 "created_at": stamp(NOW - DAY)},
                {"workflow_id": 3, "name": "npm_and_yarn in / for a, b, c", "event": "dynamic",
                 "path": "dynamic/dependabot/dependabot-updates", "status": "completed",
                 "conclusion": "failure", "created_at": stamp(NOW - DAY)},
                {"workflow_id": 1, "name": "CI", "status": "completed", "conclusion": "timed_out",
                 "created_at": stamp(NOW - 4 * DAY)},
                {"workflow_id": 1, "name": "CI", "status": "completed", "conclusion": "success",
                 "created_at": stamp(NOW - 5 * DAY)}]
        alerts = {"dependabot": [{"created_at": stamp(NOW - 2 * DAY)}] * 2,
                  "code-scanning": nah.GhError("HTTP 403: API rate limit exceeded for installation"),
                  "secret-scanning": nah.GhError("HTTP 403: Resource not accessible by integration")}
        items = self.gather(github=True, run=self.fake(runs, alerts))
        got = {(i["source"], i["text"]): i for i in items}
        ci = got[("github alpha", "workflow CI on main: failure")]
        self.assertEqual((ci["age_days"], ci["url"]), (4, "https://x/1"))
        self.assertIn(("github alpha", "workflow Dependabot updates on main: failure"), got)
        self.assertIn(("github alpha", "open security alerts: 2 dependabot"), got)
        self.assertTrue(any("secret-scanning alerts of owner/alpha check broke" in t for _, t in got))
        self.assertTrue(any("code-scanning alerts of owner/alpha check broke" in t for _, t in got))
        self.assertFalse(any(s == "github ghost" for s, _ in got))  # listed, never cloned here: not assigned here
        self.assertEqual(sum(1 for s, _ in got if s == "github alpha"), 5)  # listed twice, read once

    def test_a_feature_that_is_off_is_no_item(self):
        off = {"dependabot": nah.GhError("HTTP 403: Dependabot alerts are disabled for this repository."),
               "code-scanning": nah.GhError("HTTP 404: no analysis found"),
               "secret-scanning": nah.GhError("HTTP 404: Secret scanning is disabled on this repository.")}
        items = self.gather(github=True, run=self.fake([], off))
        self.assertEqual([s for s, _ in self.texts(items)], [])

    def test_code_scanning_not_enabled_is_no_item(self):
        off = {"dependabot": [], "secret-scanning": [],
               "code-scanning": nah.GhError("gh: Code scanning is not enabled for this repository. "
                                            "Please enable code scanning in the repository settings. (HTTP 403)")}
        items = self.gather(github=True, run=self.fake([], off))
        self.assertEqual([s for s, _ in self.texts(items)], [])

    def test_a_saml_403_is_the_check_breaking(self):
        saml = nah.GhError("HTTP 403: Resource protected by organization SAML enforcement.")
        items = self.gather(github=True, run=self.fake([], {"dependabot": saml, "code-scanning": [],
                                                             "secret-scanning": []}))
        self.assertTrue(any("dependabot alerts of owner/alpha check broke" in t for _, t in self.texts(items)))

    def test_one_slow_answer_is_asked_again_and_two_are_an_error(self):
        slow = nah.subprocess.TimeoutExpired("gh", 30)
        ok = nah.subprocess.CompletedProcess([], 0, "[]", "")
        with mock.patch.object(nah.subprocess, "run", side_effect=[slow, ok]):
            self.assertEqual(nah.gh(["api", "x"]), "[]")
        with mock.patch.object(nah.subprocess, "run", side_effect=[slow, slow]), self.assertRaises(nah.GhError):
            nah.gh(["api", "x"])

    def test_without_github_nothing_is_asked(self):
        def run(args):
            raise AssertionError("asked GitHub")
        self.assertEqual(self.gather(run=run), [])


if __name__ == "__main__":
    unittest.main()
