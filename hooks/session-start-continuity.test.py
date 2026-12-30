#!/usr/bin/env python3
"""Tests for session-start-continuity.py. Run: python3 hooks/session-start-continuity.test.py

What matters: the board comes from `worklist --brief` and nowhere else; a
hung worklist costs at most 6 s and never loses the rest of the brief; a
missing worklist is named, not papered over; the state-repo-missing message
is unchanged; the decision-load and sitting-rung lines read both flat and
sharded per-session files. HOME and the state repo are fakes under a scratch
dir; `git` is a no-op shim so the courtesy pull never reaches the network.

Ported from session-start-continuity.test.sh, which was first run against
the .py (46 of 47 cases; the 47th, "no jq", has no meaning once jq is not
needed). Cost per push: about 13 s: the 6 s hung worklist, a 3 s hung
stall-report.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "session-start-continuity.py"
sys.path.insert(0, str(HOOK.parent.parent / "lib"))
import lock  # noqa: E402

CHECKPOINT = ("- session abc — worked on the thing\n- next: more thing\n\n"
              "## Uncommitted at Stop\n M foo.sh\n\n## Other\n")


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def jl(*rows):
    return "".join(json.dumps(r) + "\n" for r in rows)


class Brief(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.home = t / "home"
        (self.home / ".claude/bin").mkdir(parents=True)
        (t / "bin").mkdir()
        shim = t / "bin/git"
        shim.write_text("#!/bin/sh\nexit 0\n")
        shim.chmod(0o755)
        self.state = t / "state"
        self.sd = self.state / "state/global"
        self.env = {"PATH": f"{t / 'bin'}:{os.environ['PATH']}", "HOME": str(self.home),
                    "CLAUDE_STATE_REPO": str(self.state), "TMPDIR": str(t)}
        self.reset_state()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, text):
        p = self.sd / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def reset_state(self):
        subprocess.run(["rm", "-rf", str(self.state)], check=True)
        (self.state / ".git").mkdir(parents=True)
        self.put("log/auto/2026-01-01-1200-abc.md", CHECKPOINT)
        self.put("metrics/decisions/x.jsonl", jl({"ts": now(), "type": "gate"}, {"ts": now(), "type": "scoping"}))

    def worklist(self, body):
        p = self.home / ".claude/bin/worklist"
        p.write_text(f"#!/bin/sh\n{body}\n")
        p.chmod(0o755)

    def run_hook(self, env=None):
        t0 = time.time()
        r = subprocess.run([sys.executable, str(HOOK)], input='{"session_id":"t","hook_event_name":"SessionStart"}',
                           capture_output=True, text=True, env={**self.env, **(env or {})})
        self.elapsed = time.time() - t0
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        out = json.loads(r.stdout)
        self.assertEqual(list(out), ["hookSpecificOutput"])
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.ctx = out["hookSpecificOutput"]["additionalContext"]
        return self.ctx

    # --- the stall line ---

    def stall_report(self, body):
        (self.home / ".claude/bin/stall-report").write_text(f"import sys, time\n{body}\n")

    def traced(self):
        return [json.loads(x) for f in (self.sd / "metrics/hook-errors").rglob("*.jsonl")
                for x in f.read_text().splitlines()]

    def test_the_stall_line_leads_the_brief_only_when_there_is_one(self):
        self.worklist("echo BOARD")
        self.stall_report("print('Stalls: ' + sys.argv[1])")
        c = self.run_hook()
        self.assertLess(c.index("Stalls: --brief"), c.index("BOARD"))
        self.stall_report("")
        self.assertNotIn("stall-report", self.run_hook())
        self.assertEqual(self.traced(), [])

    def test_a_stall_report_that_breaks_or_hangs_is_traced_and_costs_the_rest_nothing(self):
        self.worklist("echo BOARD")
        for body, error in (("print('Stalls: half'); sys.exit(2)", "RuntimeError"), ("time.sleep(30)", "TimeoutExpired")):
            self.stall_report(body)
            c = self.run_hook()
            self.assertIn("BOARD", c)
            self.assertNotIn("Stalls", c)
            self.assertLess(self.elapsed, 6)
            last = self.traced()[-1]
            self.assertEqual((last["stage"], last["error"].split(":")[0]), ("stall-report", error))

    # --- worklist present and fast ---

    def test_worklist_output_is_the_board(self):
        self.put("kanban.md", "# Board\n\n## Claude's\n\n- [x] TICKED-CARD-TEXT\n\n## Yours\n\n- [ ] LEGACY-SECTION-CARD\n")
        self.worklist('echo "as of 12:00Z (cached 3 min)"; echo "## Board"; echo "- WORKLIST-BOARD-LINE https://example.invalid/9"')
        c = self.run_hook()
        for want in ("as of 12:00Z (cached 3 min)", "WORKLIST-BOARD-LINE", "Where recent sessions left off",
                     "session abc", "Decision load, last 7 days", f"State repo: `{self.state}`"):
            self.assertIn(want, c)
        for gone in ("TICKED-CARD-TEXT", "LEGACY-SECTION-CARD", "Open board items", "worklist not installed"):
            self.assertNotIn(gone, c)
        self.assertLessEqual(self.elapsed, 3)

    def test_brief_order_and_text(self):
        self.worklist('echo BOARD')
        c = self.run_hook()
        self.assertEqual(c, (
            f"## Continuity brief\n\nState repo: `{self.state}` (board, checkpoints and metrics live here; the Stop\n"
            "hook commits and pushes to it automatically -- no need to be asked).\n\nBOARD\n"
            "\n### Where recent sessions left off\n\n**2026-01-01-1200-abc**\n"
            "- session abc — worked on the thing\n- next: more thing\n\n     M foo.sh\n\n"
            "\n### Decision load, last 7 days\n\n1 gate, 1 scoping\n"
            "\n`scoping` is cheap (asked before work exists),\n"
            "`gate` is expensive (open-ended, mid-flight, needs the user to reload\n"
            "context). Prefer front-loading questions; board the rest.\n"))

    def test_the_hosts_reference_is_pointed_at_only_when_it_exists(self):
        self.worklist("echo BOARD")
        self.assertNotIn("Before any ssh", self.run_hook())
        self.put("reference/fleet-hosts.md", "HOST-TABLE\n")
        c = self.run_hook()
        self.assertIn(f"Before any ssh, read `{self.sd / 'reference/fleet-hosts.md'}`", c)
        self.assertNotIn("HOST-TABLE", c)

    # --- worklist missing, hung, failing, oversize ---

    def test_missing_worklist_is_named(self):
        c = self.run_hook()
        self.assertIn("worklist not installed -- live board view unavailable; this is not a clean state "
                      "(run dotsync / cloud-session-setup.sh)", c)
        self.assertIn("Decision load, last 7 days", c)

    def test_non_executable_worklist_is_missing(self):
        self.worklist("echo hi")
        (self.home / ".claude/bin/worklist").chmod(0o644)
        self.assertIn("worklist not installed", self.run_hook())

    def test_hung_worklist_is_cut_at_six_seconds(self):
        self.worklist('echo "as of 12:00Z"; sleep 30; echo "NEVER-PRINTED"')
        c = self.run_hook()
        self.assertLessEqual(self.elapsed, 8)
        self.assertIn("did not return in 6 s", c)
        self.assertIn("as of 12:00Z", c)
        self.assertNotIn("NEVER-PRINTED", c)
        self.assertIn("Where recent sessions left off", c)
        self.assertIn("Decision load, last 7 days", c)

    def test_failing_worklist_exit_is_named(self):
        self.worklist('echo "no gh"; exit 2')
        c = self.run_hook()
        self.assertIn("worklist --brief exited 2", c)
        self.assertIn("no gh", c)

    def test_broken_store_is_named_as_one(self):
        self.worklist('echo "Board: BROKEN STORE -- python3 not found"; echo "Pickup: open item"; exit 3')
        c = self.run_hook()
        self.assertIn("exited 3 -- the work-item store cannot be read", c)
        self.assertIn("Board: BROKEN STORE -- python3 not found", c)
        self.assertIn("Pickup: open item", c)

    def test_oversize_worklist_is_clipped(self):
        self.worklist('echo "as of 12:00Z"; yes xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx | head -400')
        c = self.run_hook()
        self.assertLess(len(c.encode()), 6000)
        self.assertIn("as of 12:00Z", c)

    # --- state repo missing, config line ---

    def test_state_repo_missing(self):
        subprocess.run(["rm", "-rf", str(self.state)], check=True)
        self.worklist('echo "as of 12:00Z"')
        c = self.run_hook({"CLAUDE_STATE_REPO": ""})
        self.assertTrue(c.startswith("## Continuity: state repo NOT available\n"))
        self.assertIn("mcp__Claude_Code_Remote__add_repo", c)
        self.assertNotIn("as of 12:00Z", c)

    def sync_file(self, text):
        (self.home / ".claude/.sync-status.json").write_text(text)

    def test_config_line_only_in_the_cloud(self):
        self.sync_file('{"complete":false}')
        self.assertTrue(self.run_hook().startswith("## Continuity brief"))

    def test_config_line_ok_degraded_and_absent(self):
        env = {"CLAUDE_CODE_REMOTE": "true"}
        self.assertTrue(self.run_hook(env).startswith(
            "config: DEGRADED — no .sync-status.json (installer never ran, or predates P1)\n\n## Continuity brief"))
        self.sync_file('{"complete":true,"sha":"0123456789abcdef","channel":"main","installed_at":"2026-01-01T00:00:00Z"}')
        self.assertTrue(self.run_hook(env).startswith(
            "config: main@0123456 (installed 2026-01-01T00:00:00Z)\n\n## Continuity brief"))
        self.sync_file('{"complete":false,"sha":"0123456789abcdef","channel":"main","installed_at":"t"}')
        self.assertTrue(self.run_hook(env).startswith("config: DEGRADED — incomplete install (main@0123456, t)\n\n"))
        self.sync_file('{"complete":true}')
        self.assertTrue(self.run_hook(env).startswith("config: null@null (installed null)\n\n"))
        self.sync_file("not json")
        self.assertTrue(self.run_hook(env).startswith("config: DEGRADED — incomplete install (@, )\n\n"))

    def test_config_line_leads_the_missing_state_message(self):
        subprocess.run(["rm", "-rf", str(self.state)], check=True)
        self.sync_file('{"complete":true,"sha":"abc","channel":"main","installed_at":"t"}')
        c = self.run_hook({"CLAUDE_CODE_REMOTE": "true", "CLAUDE_STATE_REPO": ""})
        self.assertTrue(c.startswith("config: main@abc (installed t)\n\n## Continuity: state repo NOT available"))

    # --- decisions per session-hour ---

    def test_week_ratio_and_last_session(self):
        self.worklist("echo 'as of 12:00Z'")
        self.put("metrics/sessions/a.json", jl({"ts": now(), "decisions": {"total": 3}, "friction": {"total": 2},
                                                  "prompt_span_seconds": 4200}))
        self.put("metrics/sessions/old.json", jl({"ts": "2000-01-01T00:00:00Z", "decisions": {"total": 99},
                                                    "friction": {"total": 0}, "prompt_span_seconds": 3600}))
        c = self.run_hook()
        self.assertIn("1 gate, 1 scoping · 2.6 decisions per session-hour", c)
        self.assertIn("last session: 3 decisions in 1h10 (2.6/h) · friction 2", c)
        subprocess.run(["rm", "-rf", str(self.sd / "metrics/sessions")], check=True)
        c = self.run_hook()
        self.assertNotIn("per session-hour", c)
        self.assertIn("Decision load, last 7 days", c)

    def test_unparseable_session_file_costs_only_the_ratio(self):
        self.put("metrics/sessions/a.json", "{not json")
        c = self.run_hook()
        self.assertNotIn("per session-hour", c)
        self.assertIn("1 gate, 1 scoping\n", c)

    def test_flat_and_sharded_files_are_read_together(self):
        self.put("metrics/decisions/ab/ab12.jsonl", jl({"ts": now(), "type": "gate"}))
        self.put("metrics/sessions/ab/ab12.json", jl({"ts": now(), "decisions": {"total": 4}, "friction": {"total": 0},
                                                       "prompt_span_seconds": 3600}))
        self.put("log/auto/ab/2026-01-02-repo-ab12.md", "- session ab12 — a sharded checkpoint\n\n")
        c = self.run_hook()
        self.assertIn("2 gate, 1 scoping", c)
        self.assertIn("last session: 4 decisions in 1h00", c)
        self.assertIn("2026-01-02-repo-ab12", c)
        self.assertIn("2026-01-01-1200-abc", c)

    def test_only_the_three_newest_checkpoints(self):
        for i in range(5):
            p = self.sd / f"log/auto/cp{i}.md"
            self.put(f"log/auto/cp{i}.md", f"- session s{i}\n\n")
            os.utime(p, (1_700_000_000 + i, 1_700_000_000 + i))
        os.utime(self.sd / "log/auto/2026-01-01-1200-abc.md", (1_600_000_000, 1_600_000_000))
        c = self.run_hook()
        self.assertEqual([x for x in c.split("\n") if x.startswith("**")], ["**cp4**", "**cp3**", "**cp2**"])

    def test_old_decisions_do_not_count(self):
        self.put("metrics/decisions/x.jsonl", jl({"ts": "2000-01-01T00:00:00Z", "type": "gate"}))
        self.assertNotIn("Decision load", self.run_hook())

    # --- sitting rungs ---

    def test_rungs_median_and_stays_old_stamps_dropped(self):
        n = now()
        self.put("metrics/crossings/a.jsonl", jl(
            *[{"ts": n, "kind": "time_after", "at": 60, "min": m, "stay": m == 2} for m in (2, 5, 30)]))
        self.put("metrics/crossings/b.jsonl", jl(
            {"ts": n, "kind": "time_after", "at": 120, "min": 10, "stay": True},
            {"ts": n, "kind": "time_after", "at": 120, "min": 20, "stay": True},
            {"ts": "2020-01-01T00:00:00Z", "kind": "time_after", "at": 120, "min": 999, "stay": False},
            {"ts": n, "kind": "time", "at": 60}))
        self.assertIn("Sitting rungs, last 28 days: 60m: median 5m to next prompt, 1/3 stay · "
                      "120m: median 15m to next prompt, 2/2 stay", self.run_hook())

    def test_sitting_ends_latest_reading_stay_and_overrun(self):
        n = now()

        def last(c, m, o):
            return {"session_id": "s", "ts": n, "kind": "time_last", "at": 60, "crossing_ts": c, "min_to_last": m, "overrun": o}

        def after(c, m):
            return {"session_id": "s", "ts": n, "kind": "time_after", "at": 60, "crossing_ts": c, "stay_min": m}
        self.put("metrics/crossings/c.jsonl", jl(after("c1", 30), after("c4", 20), last("c1", 3, False), last("c1", 45, True),
                                                   last("c2", 8, None), last("c3", 60, None), last("c4", 25, False)))
        c = self.run_hook()
        self.assertIn("Sitting ends, last 28 days: 60m: median 35m to sitting end, 1/4 ended it, "
                      "stay median 25m, 1/2 overrun", c)

    def test_a_zero_minute_stay_counts(self):
        n = now()
        self.put("metrics/crossings/c.jsonl", jl(
            {"session_id": "s", "ts": n, "kind": "time_after", "at": 60, "crossing_ts": "c1", "stay_min": 0},
            {"session_id": "s", "ts": n, "kind": "time_last", "at": 60, "crossing_ts": "c1", "min_to_last": 5,
             "overrun": True}))
        self.assertIn("60m: median 5m to sitting end, 1/1 ended it, stay median 0m, 1/1 overrun", self.run_hook())

    def test_no_stamps_no_lines(self):
        c = self.run_hook()
        self.assertNotIn("Sitting rungs", c)
        self.assertNotIn("Sitting ends", c)

    def test_unparseable_crossings_print_nothing(self):
        self.put("metrics/crossings/a.jsonl", "{broken\n")
        c = self.run_hook()
        self.assertNotIn("Sitting", c)
        self.assertIn("Decision load", c)

    # --- held back from the state commit (12.7) ---

    def held(self, clone):
        """A checkpoint naming two held-back files on clone; git reports one still untracked."""
        self.put("log/auto/2026-01-02-held.md", CHECKPOINT + "\n## Held back from the state commit\n\n"
                 f"Clone: `{clone}`\n\n- `drafts/big.bin` — over 5 MB\n"
                 "- `drafts/gone.md` — the second commit refused\n")
        shim = Path(self.tmp.name) / "bin/git"
        shim.write_text("#!/bin/sh\ncase \"$*\" in *status*) printf '?? drafts/big.bin\\0' ;; esac\nexit 0\n")
        self.worklist("echo BOARD")

    def test_this_clone_is_asked_to_offer_a_resolution(self):
        self.held(f"{socket.gethostname()}:{self.state}")
        c = self.run_hook()
        self.assertIn("- `drafts/big.bin` — over 5 MB", c, "12.7: the brief names the file and why")
        self.assertNotIn("drafts/gone.md", c, "a file resolved since is not raised")
        line = next(x for x in c.split("\n") if "offer the user" in x)
        for way in ("commit", "scrub", "move", "gitignore"):
            self.assertIn(way, line, "12.7: and asks for a resolution")
        self.assertLess(c.index("drafts/big.bin"), c.index("Where recent sessions left off"))

    def test_another_clone_is_asked_nothing(self):
        self.held(f"elsewhere:{self.state}")
        self.assertNotIn("Held back", self.run_hook(), "12.7: another host's clone")
        self.held(f"{socket.gethostname()}:/some/other/clone")
        self.assertNotIn("Held back", self.run_hook(), "12.7: another path on this host")

    def test_nothing_held_back_says_nothing(self):
        self.worklist("echo BOARD")
        self.assertNotIn("Held back", self.run_hook())


def load_hook():
    import importlib.util
    sys.path.insert(0, str(HOOK.parent))
    spec = importlib.util.spec_from_file_location("ssc_under_test", HOOK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Freshen(unittest.TestCase):
    """The courtesy freshen: a fetch and a fast-forward under the clone's push
    lock, never a rebase, so a kill can never leave rebase-merge/ behind."""

    GIT = shutil.which("git")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        T = self.T = Path(self.tmp.name)
        self.saved = dict(os.environ)
        os.environ.update({"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
                           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
                           "HOME": str(T / "home"), "TMPDIR": str(T)})
        self.g("init", "-q", "--bare", "-b", "main", str(T / "origin.git"))
        self.g("clone", "-q", str(T / "origin.git"), str(T / "up"))
        (T / "up" / "a.md").write_text("one\n")
        (T / "up" / "b.md").write_text("shard\n")
        self.g("-C", str(T / "up"), "add", "a.md", "b.md")
        self.g("-C", str(T / "up"), "commit", "-qm", "one")
        self.g("-C", str(T / "up"), "push", "-q", "origin", "HEAD:main")
        self.g("clone", "-q", str(T / "origin.git"), str(T / "sr"))
        self.sr = T / "sr"
        os.environ["CLAUDE_STATE_REPO"] = str(self.sr)
        self.lock = self.sr / ".git" / "claude-state-push.lock"
        self.hook = load_hook()

    def tearDown(self):
        self.hook.state.state_unlock()
        os.environ.clear()
        os.environ.update(self.saved)
        self.tmp.cleanup()

    def g(self, *args):
        return subprocess.run([self.GIT, *args], check=True, capture_output=True, text=True).stdout.strip()

    def upstream_moves(self):
        (self.T / "up" / "a.md").write_text("two\n")
        self.g("-C", str(self.T / "up"), "commit", "-qam", "two")
        self.g("-C", str(self.T / "up"), "push", "-q", "origin", "HEAD:main")
        return self.g("-C", str(self.T / "up"), "rev-parse", "HEAD")

    def shim(self, body):
        """A git on PATH that runs body before handing over to the real one."""
        (self.T / "bin").mkdir(exist_ok=True)
        p = self.T / "bin" / "git"
        p.write_text(f"#!/bin/sh\n{body}\nexec {self.GIT} \"$@\"\n")
        p.chmod(0o755)
        os.environ["PATH"] = f"{self.T / 'bin'}:{self.saved['PATH']}"

    def head(self):
        return self.g("-C", str(self.sr), "rev-parse", "HEAD")

    def assert_unwedged(self):
        gd = self.sr / ".git"
        self.assertFalse((gd / "rebase-merge").exists(), "no rebase-merge/ left behind")
        self.assertFalse((gd / "rebase-apply").exists(), "no rebase-apply/ left behind")
        self.assertEqual(self.g("-C", str(self.sr), "stash", "list"), "", "nothing stranded in a stash")
        self.assertTrue(self.lock_free(), "the push lock is released")

    def lock_free(self):
        return not lock.held(self.lock)

    def test_fast_forwards_around_a_dirty_tree(self):
        want = self.upstream_moves()
        (self.sr / "dirty.md").write_text("hook write\n")
        self.hook.pull(str(self.sr))
        self.assertEqual(self.head(), want, "a clean fast-forward lands")
        self.assertEqual((self.sr / "dirty.md").read_text(), "hook write\n", "the dirty file is untouched")
        self.assert_unwedged()

    def test_fast_forwards_around_a_tracked_edit_upstream_did_not_touch(self):
        # The clone's real dirt: a tracked shard a hook appended to.
        want = self.upstream_moves()
        (self.sr / "b.md").write_text("shard\nappended\n")
        self.hook.pull(str(self.sr))
        self.assertEqual(self.head(), want, "the fast-forward carries the edit")
        self.assertEqual((self.sr / "b.md").read_text(), "shard\nappended\n", "the edit survives")
        self.assert_unwedged()

    def test_a_tracked_edit_upstream_also_touched_refuses_the_fast_forward(self):
        self.upstream_moves()
        (self.sr / "a.md").write_text("local\n")
        before = self.head()
        self.hook.pull(str(self.sr))
        self.assertEqual(self.head(), before, "the fast-forward is refused, never forced")
        self.assertEqual((self.sr / "a.md").read_text(), "local\n", "the local edit is intact")
        self.assert_unwedged()

    def test_diverged_clone_is_left_for_the_stop_hook(self):
        self.upstream_moves()
        self.g("-C", str(self.sr), "commit", "-q", "--allow-empty", "-m", "local")
        before = self.head()
        self.hook.pull(str(self.sr))
        self.assertEqual(self.head(), before, "a refused fast-forward is skipped, never rebased")
        self.assert_unwedged()

    def test_a_killed_fetch_leaves_no_wedge(self):
        self.upstream_moves()
        (self.sr / "dirty.md").write_text("hook write\n")
        before = self.head()
        self.shim('case "$1 $2 $3" in *fetch*) sleep 30 ;; esac')
        self.hook.PULL_CAP = 1
        t0 = time.time()
        self.hook.pull(str(self.sr))
        self.assertLess(time.time() - t0, 5, "the cap bounds the freshen")
        self.assertEqual(self.head(), before)
        self.assertEqual((self.sr / "dirty.md").read_text(), "hook write\n")
        self.assert_unwedged()

    def test_a_held_lock_skips_the_freshen(self):
        self.upstream_moves()
        before = self.head()
        holder = os.open(self.lock, os.O_RDWR | os.O_CREAT)  # another open file: flock tells it from the hook's own
        self.addCleanup(os.close, holder)
        lock.acquire(holder)
        calls = self.T / "calls"
        self.shim(f'echo "$@" >> {calls}')
        self.hook.LOCK_WAIT = 0
        self.hook.pull(str(self.sr))
        self.assertFalse(calls.exists(), "no git runs while another actor holds the lock")
        self.assertEqual(self.head(), before)
        self.assertFalse(self.lock_free(), "the other holder's lock is left alone")


if __name__ == "__main__":
    unittest.main()
