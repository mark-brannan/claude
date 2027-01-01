#!/usr/bin/env python3
# Tests for self-check. Run: python3 bin/self-check.test.py
# Offline only: the live clone is a throwaway clone of a throwaway origin.
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "self-check"
spec = importlib.util.spec_from_loader("self_check", importlib.machinery.SourceFileLoader("self_check", str(ENGINE)))
sc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sc)


def sh(cwd, *args):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_AUTHOR_NAME="t",
                            GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))


BUDDY = ("Node 0, zone    DMA32   5349   5724   5263   5496   3757   2356   1301    619    319    108     21\n"
         "Node 0, zone   Normal  21059  14249   9781   4128   4515   3663   2044    %s    267     26      0\n")


class WslRowTest(unittest.TestCase):
    def test_few_relays_and_free_blocks_is_ok(self):
        self.assertEqual(sc.wsl_row(["Relay"] * 3 + ["bash"], BUDDY % 902), ("OK", "3 Relay, 902 free order-7 blocks"))

    def test_leaked_relays_warn_and_name_the_fix(self):
        status, value = sc.wsl_row(["Relay"] * 124, BUDDY % 902)
        self.assertEqual(status, "WARN")
        self.assertIn("124 Relay", value)
        self.assertIn("wsl.exe --shutdown", value)

    def test_no_order7_blocks_in_normal_warns_despite_dma32(self):
        status, value = sc.wsl_row([], BUDDY % 0)
        self.assertEqual(status, "WARN")
        self.assertIn("sudo sysctl vm.compact_memory=1", value)

    def test_both_exhausted_names_both_fixes(self):
        status, value = sc.wsl_row(["Relay"] * 124, BUDDY % 0)
        self.assertEqual(status, "WARN")
        self.assertIn("sudo sysctl vm.compact_memory=1", value)
        self.assertIn("wsl.exe --shutdown", value)

    def test_relay_with_pid_suffix_counts(self):
        self.assertIn("2 Relay", sc.wsl_row(["Relay", "Relay(478)"], BUDDY % 902)[1])


class LiveCloneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        origin, live = os.path.join(self.tmp.name, "origin"), os.path.join(self.tmp.name, "live")
        sh(self.tmp.name, "git", "init", "-q", "-b", "main", origin)
        sh(origin, "git", "commit", "-q", "--allow-empty", "-m", "one")
        sh(self.tmp.name, "git", "clone", "-q", origin, live)
        self.origin, sc.LIVE = origin, live

    def tearDown(self):
        self.tmp.cleanup()

    def test_on_main_and_current_is_ok(self):
        status, value = sc.live_row(fetch=True)
        self.assertEqual(status, "OK", value)
        self.assertIn("0 behind", value)

    def test_stranded_on_a_deleted_branch_is_bad(self):
        # The 2026-10-21 shape: a branch in the live clone, merged and deleted upstream, main moved on.
        sh(self.origin, "git", "checkout", "-q", "-b", "orders/x")
        sh(sc.LIVE, "git", "fetch", "-q")
        sh(sc.LIVE, "git", "checkout", "-q", "-t", "origin/orders/x")
        sh(self.origin, "git", "checkout", "-q", "main")
        sh(self.origin, "git", "branch", "-q", "-D", "orders/x")
        sh(self.origin, "git", "commit", "-q", "--allow-empty", "-m", "two")
        sh(sc.LIVE, "git", "fetch", "-q", "--prune")
        status, value = sc.live_row(fetch=False)
        self.assertEqual(status, "FAIL")
        self.assertIn("orders/x", value)
        self.assertIn("1 behind", value)
        self.assertIn("upstream deleted", value)

    def test_unfetched_or_failed_fetch_is_never_ok(self):
        self.assertEqual(sc.live_row(fetch=False)[0], "WARN")
        sh(sc.LIVE, "git", "remote", "set-url", "origin", "/nonexistent")
        status, value = sc.live_row(fetch=True)
        self.assertEqual(status, "WARN")
        self.assertIn("fetch failed", value)

    def test_the_bake_opens_at_the_last_move_not_at_a_stash(self):
        sh(self.origin, "git", "commit", "-q", "--allow-empty", "-m", "two")
        sh(sc.LIVE, "git", "pull", "-q", "--ff-only")
        opened = sc.bake_opened()
        self.assertEqual(opened[0], sc.git("rev-parse", "HEAD")[:7])
        env = {"GIT_COMMITTER_DATE": "@%d +0000" % (opened[1] + 9999)}
        with mock.patch.dict(os.environ, env):
            sh(sc.LIVE, "git", "reset", "-q", "--hard", "HEAD")
        self.assertEqual(sc.bake_opened(), opened)

    def test_no_clone_has_no_bake(self):
        sc.LIVE = "/nonexistent"
        self.assertIsNone(sc.bake_opened())
        self.assertEqual(sc.merge_bake_row("/unused", 0)[0], "WARN")

    def test_dirty_paths_keep_their_first_letter(self):
        Path(sc.LIVE, "settings.json").write_text("{}")
        self.assertEqual(sc.dirty_row(), ("WARN", "1: settings.json"))


NOW = sc.when("2026-10-21T22:00:00Z")


class HookRecordsTest(unittest.TestCase):
    def test_counts_by_event_and_names_the_last(self):
        lines = [{"type": "user"},
                 {"type": "attachment", "timestamp": "2026-10-21T21:59:00Z",
                  "attachment": {"type": "hook_success", "hookEvent": "SessionStart", "hookName": "SessionStart:startup", "exitCode": 0}},
                 {"type": "attachment", "timestamp": "t2", "attachment": {"type": "date"}},
                 {"type": "attachment", "timestamp": "2026-10-21T21:59:30.500Z",
                  "attachment": {"type": "hook_success", "hookEvent": "PostToolUse", "hookName": "PostToolUse:Bash", "exitCode": 1}}]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as fh:
            fh.write("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
        try:
            counts, last = sc.hook_rows(sc.hook_records(fh.name), NOW)
        finally:
            os.unlink(fh.name)
        self.assertEqual(counts, ("WARN", "PostToolUse 1, SessionStart 1; 1 non-zero exits"))
        self.assertEqual(last[0], "OK")
        self.assertIn("PostToolUse:Bash", last[1])

    def test_an_old_last_record_is_not_bad(self):
        # Away from the keyboard for two hours: the record is old and nothing is wrong.
        rec = {"ts": "2026-10-21T20:00:00Z", "event": "PostToolUse", "name": "PostToolUse:Bash", "type": "hook_success", "exit": 0}
        self.assertEqual(sc.hook_rows([rec], NOW)[1][0], "OK")

    def test_no_records_is_bad(self):
        self.assertEqual(sc.hook_rows([], NOW)[0][0], "FAIL")


class CacheTest(unittest.TestCase):
    def cache(self, updated_at):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "metrics", "live", "ab"))
        with open(os.path.join(d, "metrics", "live", "ab", "abcd.json"), "w") as fh:
            json.dump({"last_event": "posttooluse", "updated_at": updated_at}, fh)
        return d

    def test_cache_written_with_the_last_hook_is_ok(self):
        d = self.cache("2026-10-21T21:59:30Z")
        self.assertEqual(sc.cache_row(d, "abcd", "2026-10-21T21:59:30.500Z", "2026-10-21T21:59:31Z", NOW)[0], "OK")

    def test_cache_left_behind_by_the_hooks_is_bad(self):
        # Hooks still fire, the cache stopped moving: the "notices stopped" shape.
        d = self.cache("2026-10-21T19:00:00Z")
        self.assertEqual(sc.cache_row(d, "abcd", "2026-10-21T21:59:30Z", None, NOW)[0], "FAIL")

    def test_a_tool_result_after_the_cache_is_bad(self):
        # The hook stopped: tool calls go on landing with no write behind them.
        d = self.cache("2026-10-21T21:50:00Z")
        status, value = sc.cache_row(d, "abcd", "2026-10-21T21:50:00Z", "2026-10-21T21:59:00Z", NOW)
        self.assertEqual(status, "FAIL")
        self.assertIn("540s behind", value)

    def test_a_long_break_after_the_last_event_is_ok(self):
        d = self.cache("2026-10-21T18:00:00Z")
        self.assertEqual(sc.cache_row(d, "abcd", "2026-10-21T18:00:00Z", "2026-10-21T18:00:00.400Z", NOW)[0], "OK")


class LastEventTest(unittest.TestCase):
    def test_counts_results_and_typed_prompts_not_denials_errors_or_notifications(self):
        def result(ts, **kw):
            return dict({"type": "user", "timestamp": ts,
                         "message": {"content": [dict({"type": "tool_result"}, **kw.pop("c", {}))]}}, **kw)
        lines = [{"type": "user", "timestamp": "t-prompt", "origin": {"kind": "human"}, "message": {"content": "hi"}},
                 result("t-result"),
                 result("t-denied", toolDenialKind="hook"),
                 result("t-error", c={"is_error": True}),
                 {"type": "user", "timestamp": "t-note", "origin": {"kind": "task-notification"}, "message": {"content": "x"}},
                 {"type": "assistant", "timestamp": "t-asst", "message": {"content": []}}]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as fh:
            fh.write("\n".join(json.dumps(x) for x in lines) + "\n")
        try:
            self.assertEqual(sc.last_event(fh.name), "t-result")
        finally:
            os.unlink(fh.name)


class FindTranscriptTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "projects", "p"))
        for name, mtime, body in (("aaaa1111-old", 1, '{"hookEvent":"x"}'), ("bbbb2222-new", 2, '{"hookEvent":"x"}'),
                                  ("cccc3333-headless", 3, "{}")):
            path = os.path.join(self.d, "projects", "p", name + ".jsonl")
            Path(path).write_text(body)
            os.utime(path, (mtime, mtime))
        self.live, sc.LIVE = sc.LIVE, self.d
        self.env = os.environ.pop("CLAUDE_CODE_SESSION_ID", None)

    def tearDown(self):
        sc.LIVE = self.live
        if self.env is not None:
            os.environ["CLAUDE_CODE_SESSION_ID"] = self.env

    def test_outside_a_session_guesses_nothing(self):
        self.assertEqual(sc.find_transcript(None), (None, ""))

    def test_a_prefix_finds_the_session(self):
        self.assertEqual(sc.find_transcript("bbbb2222")[1], "bbbb2222-new")

    def test_the_list_is_newest_first_and_skips_sessions_without_hooks(self):
        listed = sc.recent_sessions(NOW)
        self.assertEqual([s.split()[0] for s in listed], ["bbbb2222", "aaaa1111"])


class HookErrorsRowTest(unittest.TestCase):
    def test_none_is_ok(self):
        self.assertEqual(sc.hook_errors_row("/unused", rows=[])[0], "OK")

    def test_a_traced_hook_is_named(self):
        status, value = sc.hook_errors_row("/unused", rows=[{"hook": "log-commit", "stage": "main", "error": "E: x"}])
        self.assertEqual(status, "WARN")
        self.assertIn("log-commit x1", value)


OPENED = 1794900000


class MergeBakeTest(unittest.TestCase):
    def at(self, hours):
        return sc.when_.stamp(OPENED + hours * 3600)

    def err(self, hours, hook="metrics-live", stage="nag_lock"):
        return {"ts": self.at(hours), "hook": hook, "stage": stage}

    def day(self, hours, calls, turns=0, refused=0, friction=0):
        return (self.at(hours), calls, turns, refused, friction)

    def row(self, hours, errors=(), runs=None, sessions=()):
        return sc.bake_row("abc1234", OPENED, OPENED + hours * 3600, list(errors), runs or {}, list(sessions))

    def test_a_quiet_open_bake_is_ok(self):
        self.assertEqual(self.row(3, sessions=[self.day(1, 412)]), ("OK", "abc1234 live 3h, 412 of 1500 calls"))

    def test_an_error_kind_first_seen_since_the_move_fails(self):
        status, value = self.row(3, [self.err(1, stage="hook"), self.err(-5)])
        self.assertEqual(status, "FAIL")
        self.assertIn("metrics-live, stage hook", value)

    def test_a_kind_seen_in_the_two_weeks_before_does_not(self):
        self.assertEqual(self.row(3, [self.err(-13 * 24), self.err(1)])[0], "OK")
        self.assertEqual(self.row(3, [self.err(-15 * 24), self.err(1)])[0], "FAIL")

    def test_another_path_in_the_stage_is_the_same_kind(self):
        # metrics-rollup traces `skip-file PATH`, a new path nearly every time.
        errors = [self.err(-5, "metrics-rollup", "skip-file /a.json"), self.err(1, "metrics-rollup", "skip-file /b.json")]
        self.assertEqual(self.row(3, errors)[0], "OK")

    def test_a_burst_of_a_known_kind_fails(self):
        # The 2026-11-14 shape: the kind was two days old, a hundred rows landed.
        old = [self.err(-48)]
        self.assertEqual(self.row(3, old + [self.err(1)] * 9)[0], "OK")
        self.assertEqual(self.row(3, old + [self.err(1)] * 10)[0], "FAIL")

    def test_two_failed_runs_in_a_row_fail_and_one_does_not(self):
        def runs(*failed):
            return {"dotfiles-sync": [(self.at(i / 12), f) for i, f in enumerate(failed)]}
        self.assertEqual(self.row(3, runs=runs(True, False, True))[0], "OK")
        status, value = self.row(3, runs=runs(False, True, True))
        self.assertEqual(status, "FAIL")
        self.assertIn("dotfiles-sync", value)

    def test_runs_that_failed_before_the_move_are_not_its_fault(self):
        self.assertEqual(self.row(3, runs={"dotfiles-sync": [(self.at(-2), True), (self.at(-1), True)]})[0], "OK")

    def test_it_closes_at_a_day_and_the_calls_whichever_is_later(self):
        early = [self.day(2, 1500)]
        self.assertEqual(self.row(30, [self.err(25)], sessions=early)[0], "OK", "after the close at a day")
        self.assertEqual(self.row(23, [self.err(22)], sessions=early)[0], "FAIL", "enough calls, not yet a day")
        self.assertEqual(self.row(40, [self.err(35)], sessions=[self.day(36, 1500)])[0], "FAIL", "a day, calls not in yet")

    def test_an_error_row_with_a_numeric_time_is_skipped(self):
        self.assertEqual(self.row(3, [dict(self.err(1), ts=5), self.err(-5), self.err(1)])[0], "OK")

    def test_a_crash_is_a_warning_never_a_failure(self):
        # dotfiles-sync undoes a pull when self-check exits 1, which a traceback does too.
        with mock.patch.object(sc, "bake_opened", return_value=("abc1234", OPENED)), \
                mock.patch.object(sc, "bake_sessions", side_effect=TypeError("odd")):
            status, value = sc.merge_bake_row("/unused", OPENED + 60)
        self.assertEqual(status, "WARN")
        self.assertIn("TypeError: odd", value)

    def test_at_five_days_without_the_calls_it_is_thin_evidence(self):
        status, value = self.row(24 * 9, [self.err(24 * 6)], sessions=[self.day(2, 100)])
        self.assertEqual(status, "OK")
        self.assertIn("baked 5d, 100 calls: thin evidence", value)

    def test_a_rough_day_is_a_note_never_a_failure(self):
        status, value = self.row(30, sessions=[self.day(20, 1600, turns=200, refused=160, friction=60)])
        self.assertEqual(status, "WARN")
        self.assertIn("10.0 refused per 100 calls", value)
        self.assertIn("30.0 friction per 100 turns", value)

    def test_no_note_on_too_little_use(self):
        self.assertEqual(self.row(30, sessions=[self.day(20, 100, turns=20, refused=50, friction=20)])[0], "OK")


class BakeInputsTest(unittest.TestCase):
    def test_a_timeout_failed_ten_did_not_and_an_unreachable_origin_is_the_networks(self):
        with tempfile.TemporaryDirectory() as home:
            d = Path(home, ".local", "state", "jobs")
            d.mkdir(parents=True)
            foots = ["exit 0 (1s)", "timed out after 120s (124s)", "exit 10 (1s)", "exit 1 (2s)"]
            Path(d, "dotfiles-sync.log").write_text("".join(
                "=== 2026-11-17T10:%02d:01Z dotfiles-sync\n--- dotfiles-sync: %s\n" % (i, f) for i, f in enumerate(foots)))
            Path(d, "state-push.log").write_text("".join(
                "=== 2026-11-17T10:%02d:01Z state-push\nstate repo: not pushed (%s)\n--- state-push: exit 1 (2s)\n" % (i, why)
                for i, why in enumerate(["fetch of origin's main failed", "push refused"])))
            runs = sc.bake_runs(home)
        self.assertEqual([failed for _, failed in runs["dotfiles-sync"]], [False, True, False, True])
        self.assertEqual([failed for _, failed in runs["state-push"]], [False, True])

    def test_only_this_machines_sessions_started_since_count(self):
        def session(sd, name, cwd, started, calls):
            path = Path(sd, "metrics", "sessions", "ab", name + ".json")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"cwd": cwd, "started_at": started, "ended_at": started, "tool_calls": calls, "user_turns": 2,
                                        "blocked": {"rule": 1, "classifier": 2, "user": 3, "guard": 90}, "friction": {"total": 4}}))
        after, before = sc.when_.stamp(OPENED + 60), sc.when_.stamp(OPENED - 60)
        with tempfile.TemporaryDirectory() as sd:
            session(sd, "mine", "/home/u/repo", after, 7)
            session(sd, "earlier", "/home/u/repo", before, 100)
            session(sd, "elsewhere", "/Users/u/repo", after, 1000)
            for name, body in (("torn", "{"), ("odd", json.dumps({"cwd": "/home/u/repo", "started_at": after, "blocked": [1]})),
                               ("words", json.dumps({"cwd": "/home/u/repo", "started_at": after, "tool_calls": "many"}))):
                Path(sd, "metrics", "sessions", "ab", name + ".json").write_text(body)
            self.assertEqual(sc.bake_sessions(sd, OPENED, "/home/u"), [(after, 7, 2, 6, 4)])


class NeedsAHandRowTest(unittest.TestCase):
    def test_empty_is_ok(self):
        self.assertEqual(sc.needs_a_hand_row([]), ("OK", "nothing"))

    def test_items_warn_with_count_and_oldest_age(self):
        self.assertEqual(sc.needs_a_hand_row([{"age_days": 35}, {"age_days": 1}]),
                         ("WARN", "2 items, oldest 35 d; run `needs-a-hand`"))

    def test_a_list_that_cannot_be_read_is_bad(self):
        with mock.patch.object(sc.needs_a_hand, "gather", side_effect=OSError("x")):
            self.assertEqual(sc.needs_a_hand_row()[0], "FAIL")


class MemoryRowTest(unittest.TestCase):
    def test_the_row_prints_in_the_table(self):
        with tempfile.TemporaryDirectory() as proc:
            os.mkdir(os.path.join(proc, "pressure"))
            Path(proc, "meminfo").write_text("MemTotal: 14680064 kB\nMemAvailable: 1468006 kB\n"
                                             "SwapTotal: 4194304 kB\nSwapFree: 209715 kB\n")
            Path(proc, "pressure", "memory").write_text("some avg10=12.00 avg60=8.10 avg300=3.02 total=9\n"
                                                        "full avg10=6.50 avg60=4.00 avg300=1.10 total=4\n")
            row = ("memory", *sc.memfloor.row(proc, 3.0))
        self.assertEqual(sc.table([row]), "WARN  memory  1.6 GB free of 18 GB (RAM+swap) · pressure 12% avg10")


class StaleUntrackedRowTest(unittest.TestCase):
    def test_only_files_untracked_over_a_day_warn(self):
        with tempfile.TemporaryDirectory() as sr:
            sh(sr, "git", "init", "-q")
            Path(sr, ".gitignore").write_text("ignored\n")
            for name in ("old.md", "new.md", "ignored"):
                Path(sr, name).touch()
            for name in ("old.md", "ignored"):
                t = os.path.getmtime(os.path.join(sr, name)) - 2 * 86400
                os.utime(os.path.join(sr, name), (t, t))
            now = os.path.getmtime(os.path.join(sr, "new.md"))
            self.assertEqual(sc.stale_untracked_row(sr, now), ("WARN", "1: old.md"))
            os.unlink(os.path.join(sr, "old.md"))
            self.assertEqual(sc.stale_untracked_row(sr, now)[0], "OK")

    def test_no_state_repo_is_ok(self):
        self.assertEqual(sc.stale_untracked_row(None, 0)[0], "OK")


class GhRowTest(unittest.TestCase):
    ROUTER, BARE = "/layer/bin/gh", "/brew/bin/gh"

    def row(self, first, env=None, secret=True):
        env = {"CLAUDECODE": "1", "PATH": "x", "AGENT_BOT_SECRETS": "/s", **(env or {})}
        files = {"/layer/bin/gh-agent"} | ({"/s"} if secret else set())
        return sc.gh_row(env, which=lambda *_a, **_k: first, exists=files.__contains__)[0]

    def test_router_first_with_the_secret_is_the_app(self):
        self.assertEqual(self.row(self.ROUTER), "OK")

    def test_a_bare_gh_first_in_a_session_is_bad(self):
        self.assertEqual(self.row(self.BARE), "FAIL")
        self.assertEqual(self.row(None), "FAIL", "no gh at all")

    def test_the_router_needs_the_secret_and_nothing_inherited_moves_it(self):
        self.assertEqual(self.row(self.ROUTER, secret=False), "FAIL", "every call fails")
        self.assertEqual(self.row(self.ROUTER, {"AGENT_BOT_OFF": "1"}), "OK", "the router ignores it")
        self.assertEqual(self.row(self.ROUTER, {"GH_TOKEN": "gho_t"}), "OK", "the router replaces it")
        self.assertEqual(self.row(self.ROUTER, {"GH_TOKEN": "ghs_app"}), "OK", "the App's own token")

    def test_outside_a_session_is_never_bad(self):
        # dotfiles-sync runs self-check from cron and rolls back on a FAIL row.
        self.assertEqual(self.row(self.BARE, {"CLAUDECODE": ""}), "OK")


if __name__ == "__main__":
    unittest.main()
