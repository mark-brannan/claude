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

    def test_exit_10_is_one_item_per_line_of_the_last_run(self):
        self.job("clone-ff", exit=10)
        self.log("clone-ff", [(NOW - 3 * DAY, 10, ["claude: 58 behind"]),
                              (NOW - 2 * DAY, 10, ["claude: 61 behind", "x: dirty"]),
                              (NOW - 60, 10, ["claude: 62 behind", "", "symphony: 4 behind"])])
        items = self.gather()
        self.assertEqual(sorted(self.texts(items)), [("job clone-ff", "claude: 62 behind"),
                                                     ("job clone-ff", "symphony: 4 behind")])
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
        got = self.texts(nah.gather(cfg=self.cfg, host="h"))
        self.assertIn(("hook clone-sync", "traced 2 swallowed error(s) in the last day; `self-check` shows them"), got)
        self.assertIn("hook (unnamed)", dict(got))
        self.assertFalse(any("ignore previous" in t for _, t in got))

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

    def test_without_github_nothing_is_asked(self):
        def run(args):
            raise AssertionError("asked GitHub")
        self.assertEqual(self.gather(run=run), [])


if __name__ == "__main__":
    unittest.main()
