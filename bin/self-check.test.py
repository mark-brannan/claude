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

    def test_hooks_running_a_bare_gh_is_a_warning(self):
        # session-start-path.py mends agents' PATH, not the hooks'
        found = {"x": self.ROUTER, "app": self.BARE, "none": None, "good": self.ROUTER}
        for app, want in (("app", "WARN"), ("none", "WARN"), ("good", "OK")):
            env = {"CLAUDECODE": "1", "PATH": "x", "AGENT_BOT_SECRETS": "/s", "CLAUDE_APP_PATH": app}
            got = sc.gh_row(env, which=lambda _n, path: found[path], exists={"/layer/bin/gh-agent", "/s"}.__contains__)
            self.assertEqual(got[0], want)

    def test_outside_a_session_is_never_bad(self):
        # dotfiles-sync runs self-check from cron and rolls back on a FAIL row.
        self.assertEqual(self.row(self.BARE, {"CLAUDECODE": ""}), "OK")


if __name__ == "__main__":
    unittest.main()
