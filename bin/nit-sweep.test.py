#!/usr/bin/env python3
# Tests for nit-sweep. Run: python3 bin/nit-sweep.test.py
# Offline: GitHub, the clone, the agent and the pull request are injected; git is real.
import importlib.machinery
import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
TOOL = Path(__file__).resolve().parent / "nit-sweep"
spec = importlib.util.spec_from_loader("nit_sweep", importlib.machinery.SourceFileLoader("nit_sweep", str(TOOL)))
ns = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ns)

REPO = "mark-brannan/widgets"
SIG = "\n\n🤖 claude-opus-5-6 · low · 9d77b1be"
CAPS = {"usd_per_repo": 1, "seconds_per_repo": 1, "nits_per_repo": 40}


def comment(i, body, pr=1, to=None, path="a.py", login="claude[bot]", assoc="NONE"):
    return {"id": i, "in_reply_to_id": to, "body": body, "path": path, "line": 3, "created_at": f"2026-12-01T00:{i % 60:02}:00Z",
            "html_url": f"https://github.com/{REPO}/pull/{pr}#discussion_r{i}", "diff_hunk": "@@\n+x",
            "pull_request_url": f"https://api.github.com/repos/{REPO}/pulls/{pr}", "user": {"login": login}, "author_association": assoc}


class FakeGitHub:
    rest = points = 0

    def __init__(self, comments, states=None, resolved=(), own=()):
        self.c, self.states, self.resolved, self.own = comments, states or {1: "MERGED"}, resolved, own

    def comments(self, repo):
        return self.c

    def pulls(self, repo, numbers):
        return {n: {"state": self.states[n], "title": "t", "resolved": {c["id"]: c["id"] in self.resolved for c in self.c}} for n in numbers}

    def own_pulls(self, repo):
        return list(self.own)


class Cases(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"NIT_SWEEP_DIR": f"{self.tmp.name}/rows", "CLAUDE_STATE_REPO": f"{self.tmp.name}/none",
                                           # git as on a machine with no settings of its own
                                           "GIT_CONFIG_GLOBAL": os.devnull, "XDG_STATE_HOME": f"{self.tmp.name}/state",
                                           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                                           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"})
        env.start()
        self.addCleanup(env.stop)

    def run_tool(self, gh, *argv, fix=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ns.main([*argv, REPO], gh=gh, fix=fix or (lambda *a: self.fail("no fix run")), no_room=lambda: "")
        return code, out.getvalue(), err.getvalue()

    def case(self, reply=None, finding="🤖 [nit] [easy] A typo.", state="MERGED", resolved=True, **kw):
        rows = [comment(1, finding, **kw)] + ([comment(2, reply, to=1, login="mark-brannan-agent[bot]")] if reply else [])
        code, out, _ = self.run_tool(FakeGitHub(rows, {1: state}, {1} if resolved else ()), "--list", "--json")
        self.assertEqual(code, 0)
        return [n["case"] for n in json.loads(out)["nits"]]

    def test_deferred_with_or_without_the_robot(self):
        for reply in ("🤖 Deferred: not in this PR" + SIG, "Deferred: later"):
            with self.subTest(reply):
                self.assertEqual(self.case(reply), ["deferred"])

    def test_resolved_by_hand_with_no_reply_or_none_that_names_a_fix(self):
        for reply in (None, "meh", "🤖 Left for the author: the branch moved after abc1234" + SIG, "🤖 Done: the row is gone" + SIG,
                      "🤖 Not landed yet: the branch changed at abc1234" + SIG,
                      "🤖 Applied: the row moved. 🤖 sonnet-5-5 · medium · edfb4ff8"):
            with self.subTest(reply):
                self.assertEqual(self.case(reply), ["by-hand"])

    def test_still_open_on_a_merged_pull_request(self):
        self.assertEqual(self.case(resolved=False), ["open"])

    def test_answered_nits_are_skipped(self):
        for reply, why in (("🤖 Dropped: line length only" + SIG, "declined"),
                           ("🤖 Rejected by the fixer: already gone. No change made.\n\n🤖 claude-fixer · x · low · run 17890123456", "declined"),
                           ("🤖 Not changed: asked for in these words" + SIG, "declined"),
                           ("🤖 Fixed in 1304bce5d04f2a80a3340979a41a4a955deceb3d (agent edit)." + SIG, "fixed"),
                           ("🤖 Fixed in the pull request's body (the body-old text replaced)." + SIG, "fixed")):
            with self.subTest(reply):
                self.assertEqual(self.case(reply), [why])

    def test_the_ci_fixers_own_openings(self):
        sig = "\n\n🤖 claude-fixer · claude-sonnet-5-5 · low · run 52170598749"
        for reply, resolved, want in (
                ("🤖 Deferred: the fix is in 1304bce5, which was fixed in the body.", True, "deferred"),
                ("🤖 Deferred: the resolve failed.", False, "deferred"),
                ("🤖 Left for the author: rejected while 1304bce5 landed.", False, "open"),
                ("🤖 Not taken by the fixer: posted on 1304bce5.", True, "by-hand"),
                ("🤖 Not landed yet: the branch changed at 1304bce5.", True, "by-hand"),
                ("🤖 Some later opening that names 1304bce5.", True, "by-hand"),
                ("🤖 Rejected by the fixer: the branch already has it. No change made.", True, "declined"),
                ("🤖 Fixed in 1304bce5 (suggestion applied).", True, "fixed"),
                ("🤖 Fixed in the pull request's body (the body-old text replaced by the body-new text).", True, "fixed")):
            with self.subTest(reply):
                rows = [comment(1, "[nit] x"), comment(2, reply + sig, to=1, login="github-actions[bot]")]
                _, out, _ = self.run_tool(FakeGitHub(rows, resolved={1} if resolved else ()), "--list", "--json")
                self.assertEqual(json.loads(out)["nits"][0]["case"], want)

    def test_the_newest_deciding_reply_stands(self):
        rows = [comment(1, "[nit] x"), comment(2, "🤖 Left for the author: moved", to=1), comment(3, "🤖 Fixed in abc1234", to=1),
                comment(4, "thanks", to=1, login="mark-brannan", assoc="OWNER")]
        self.assertEqual(ns.nits_of(REPO, rows)[0]["ended"], "fixed")

    def test_the_pull_request_decides_whether_it_is_time(self):
        self.assertEqual(self.case("Deferred: later", state="OPEN"), ["waiting"])
        self.assertEqual(self.case("Deferred: later", state="CLOSED"), ["closed"])

    def test_a_nit_on_the_pull_requests_own_text_is_moot_once_merged(self):
        finding = "🤖 [nit] [easy] Stale head.\n\n```body-old\na\n```\n```body-new\nb\n```"
        self.assertEqual(self.case(finding=finding, resolved=False), ["moot"])
        self.run_tool(FakeGitHub([comment(1, finding)]))
        self.assertEqual(ns.recorded()[REPO][1]["outcome"], "moot")

    def test_only_nits_and_only_from_a_trusted_source(self):
        self.assertEqual(self.case(finding="🤖 [should] Not a nit, though [nit] is quoted"), ["should"])
        self.assertEqual(self.case(finding="🤖 Not a nit, though [nit] is quoted"), [])
        self.assertEqual(self.case(login="stranger"), [])
        self.assertEqual(self.case(login="stranger", assoc="CONTRIBUTOR"), [])
        self.assertEqual(self.case(login="github-actions[bot]"), [])  # a workflow's token: it answers nits, it opens none
        self.assertEqual(self.case(login="stranger", assoc="COLLABORATOR"), ["by-hand"])
        rows = [comment(1, "[nit] x"), comment(2, "Dropped: ha", to=1, login="stranger")]
        self.assertIsNone(ns.nits_of(REPO, rows)[0]["ended"])

    def test_a_long_hostile_comment_is_read_in_a_moment(self):
        def late(*_):
            raise AssertionError("still matching after 5 s")
        self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, late))
        self.addCleanup(signal.setitimer, signal.ITIMER_REAL, 0)
        for unit in ("[ ]", "[", "[a] ", "🤖 a · ", "🤖 ", "a · ", "```\n", "`", "<!-- nit-sweep: 1 ", "<!-- nit-sweep: " + "1 " * 9, "fixed ", "abc123"):
            for text in (unit * 20000, "🤖 " + unit * 20000 + "!", "Fixed " + unit * 20000):
                with self.subTest(unit):
                    signal.setitimer(signal.ITIMER_REAL, 5)
                    ns.NIT.match(text), ns.ended([{"by": "x", "body": text}]), ns.BODY_EDIT.search(text), ns.MARKER.search(text)
                    signal.setitimer(signal.ITIMER_REAL, 0)

    def test_the_tags_before_nit(self):
        for text, want in (("🤖 **[nit]** x", True), ("🤖 `[nit]` x", True), ("[easy] [nit] x", True), ("🤖 [NIT] x", True),
                           ("🤖 [should] x [nit]", False), ("see [nit]", False)):
            self.assertEqual(bool(ns.NIT.match(text)), want, text)

    def test_list_writes_nothing(self):
        self.case()
        self.assertFalse(Path(os.environ["NIT_SWEEP_DIR"]).exists())

    def test_one_with_a_row_is_never_taken_again(self):
        gh = FakeGitHub([comment(1, "[nit] x")])
        took = []

        def fix(repo, nits, *_):
            took.extend(n["id"] for n in nits)
            ns.record(nits[0], "left", "why")
        self.run_tool(gh, fix=fix)
        self.run_tool(gh, fix=fix)
        self.assertEqual(took, [1])

    def test_a_run_that_died_before_its_row_is_made_whole_from_the_pull_request(self):
        pull = {"head": {"ref": ns.BRANCH + "x", "repo": {"full_name": REPO}}, "body": "<!-- nit-sweep: 1 -->", "html_url": "https://pr"}
        self.run_tool(FakeGitHub([comment(1, "[nit] x")], own=[pull]))  # fails on a fix run
        self.assertEqual(ns.recorded()[REPO][1]["sweep_pr"], "https://pr")

    def test_a_should_is_swept_only_when_deferred(self):
        self.assertEqual(self.case("🤖 Deferred: its own PR" + SIG, finding="🤖 [should] It breaks."), ["deferred"])
        self.assertEqual(self.case("meh", finding="🤖 [should] It breaks."), ["should"])

    def watch(self, rows, merged="2026-12-01T00:00:00Z", code=0):
        gh, fixed = FakeGitHub(rows), []
        real = gh.pulls
        gh.pulls = lambda *a: {n: {**p, "merged_at": merged} for n, p in real(*a).items()}
        gh.repos = lambda owner: [REPO]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), mock.patch.object(ns.config, "state_repo_github", return_value="mark-brannan/s"):
            self.assertEqual(ns.main(["--watch"], gh=gh, fix=lambda repo, nits, *a: fixed.append(len(nits)), no_room=lambda: ""), code, err.getvalue())
        return fixed

    def test_watch_starts_at_the_count_and_then_rests(self):
        at = ns.config.get("limits.nit_sweep")["start_at"]
        rows = [comment(i, "[nit] x") for i in range(1, at + 1)]
        self.assertEqual(self.watch(rows[:-1]), [])
        self.assertEqual(self.watch(rows), [at])
        self.assertEqual(self.watch(rows), [])  # started within rest_hours
        begun = Path(self.tmp.name) / "state/nit-sweep/started" / REPO.replace("/", "__")
        os.utime(begun, (0, 0))
        self.assertEqual(self.watch(rows), [at])

    def test_a_watch_run_that_finds_another_going_is_no_failure(self):
        with mock.patch.object(ns.fcntl, "flock", side_effect=BlockingIOError):
            self.assertEqual(self.watch([comment(1, "[nit] x")]), [])
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(ns.main([], gh=FakeGitHub([]), fix=None, no_room=lambda: ""), 1)

    def test_watch_starts_for_one_deferred_nit_a_day_after_its_merge(self):
        rows = [comment(1, "[nit] x"), comment(2, "Deferred: later", to=1)]
        self.assertEqual(self.watch(rows, merged=ns.when.stamp()), [])
        self.assertEqual(self.watch(rows), [1])

    def test_watch_leaves_the_dashboard_each_end_and_the_count_waiting(self):
        self.watch([comment(1, "[nit] x"), comment(2, "Deferred: its rounds for this pull request are spent (3 of 3)", to=1), comment(3, "[nit] y")],
                   merged=ns.when.stamp())
        row = next(ns.jsonl.read(f"{self.tmp.name}/state/nit-sweep/nits.jsonl"))
        self.assertEqual((row["case"], row["why"], row["deferred_at"]), ("deferred", "fixer out of rounds", "2026-12-01T00:02:00Z"))
        (counts,) = Path(f"{self.tmp.name}/rows/counts").glob("*/*.jsonl")
        self.assertEqual(next(ns.jsonl.read(counts))["waiting"], {REPO: {"deferred": 1, "open": 1}})
        self.assertEqual(ns.recorded(), {})  # the counts are no nit's record

    def test_a_repo_that_could_not_be_read_keeps_its_last_count(self):
        rows = [comment(1, "[nit] x"), comment(2, "[nit] y")]
        self.watch(rows, merged=ns.when.stamp())
        with mock.patch.object(ns, "read_repo", side_effect=ns.Failed("no budget")):
            self.watch(rows, code=1)
        (counts,) = Path(f"{self.tmp.name}/rows/counts").glob("*/*.jsonl")
        self.assertEqual([r["waiting"] for r in ns.jsonl.read(counts)], [{REPO: {"open": 2}}] * 2)

    def test_a_second_read_asks_only_for_what_changed_and_keeps_the_rest(self):
        gh, asked = ns.GitHub(), []
        gh.kept = Path(self.tmp.name) / "kept"
        one = {**comment(1, "[nit] x"), "updated_at": "2026-12-01T00:01:00Z"}
        pages = [[one, {**comment(5, "chat"), "updated_at": "2026-12-01T00:00:00Z"}],
                 [{**comment(2, "Deferred: later", to=1), "updated_at": "2026-12-02T00:00:00Z"}], [one]]
        gh.run = lambda *a: asked.append(a[-1]) or json.dumps([pages[len(asked) - 1]])
        self.assertEqual([c["id"] for c in gh.comments(REPO)], [1])
        self.assertEqual([c["id"] for c in gh.comments(REPO)], [1, 2])
        self.assertIn("since=2026-12-01T00:01:00Z", asked[1])
        gh.whole = True
        self.assertEqual([c["id"] for c in gh.comments(REPO)], [1])  # a whole read drops what is gone
        self.assertNotIn("since", asked[2])

    def test_a_forks_pull_request_cannot_mark_a_nit_handled(self):
        pull = lambda name, ref: {"head": {"ref": ref, "repo": name and {"full_name": name}}, "body": "", "html_url": ""}
        gh = ns.GitHub()
        gh.run = lambda *a: json.dumps([pull("x/widgets", ns.BRANCH + "a"), pull(None, ns.BRANCH + "b"), pull(REPO, "other"), pull(REPO, ns.BRANCH + "c")])
        self.assertEqual([p["head"]["ref"] for p in gh.own_pulls(REPO)], [ns.BRANCH + "c"])

    def test_a_skipped_file_waits_with_no_row(self):
        gh = FakeGitHub([comment(1, "[nit] x"), comment(2, "[nit] see `a.py`", path="b.py"), comment(3, "[nit] x", path="b.py")])
        took = []
        self.run_tool(gh, "--skip", "a.py", fix=lambda repo, nits, *_: took.extend(n["id"] for n in nits))
        self.assertEqual((took, ns.recorded()), ([3], {}))

    def test_a_failed_repo_is_an_exit_1_that_names_it(self):
        def fix(*_):
            raise ns.Failed("no report from the agent")
        code, _, err = self.run_tool(FakeGitHub([comment(1, "[nit] x")]), fix=fix)
        self.assertEqual(code, 1)
        self.assertIn(REPO, err)
        self.assertEqual(ns.recorded(), {})

    # ------------------------------------------------ one fix run, in a real clone
    def fix(self, nits, edits, report, fail_on=None):
        """Run fix_repo over a small repo; the pull requests it would open."""
        src = Path(self.tmp.name) / "src"
        if not src.exists():
            for f, text in {"a.py": "teh\n", "b.py": "b\n", "rules/r.md": "teh rule\n"}.items():
                (src / f).parent.mkdir(parents=True, exist_ok=True)
                (src / f).write_text(text)
            for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "x"]):
                subprocess.run(["git", "-C", str(src), *args], check=True)
        pulls = []

        def ask(asked, where, *_):
            self.assertFalse((where / ".git").exists())  # a hook or setting planted there would run on our next git call
            for f, text in edits.items():
                (where / f).write_text(text)
            return report, 0.25

        def open_pull(repo, where, branch, title, body):
            if len(pulls) == fail_on:
                raise ns.Failed("died")
            pulls.append({"branch": branch, "files": ns.git(where, "diff", "--name-only", "HEAD~1", "HEAD").split(), "body": body,
                          "commits": ns.git(where, "rev-list", "--count", "HEAD").strip()})
            return f"https://pr/{len(pulls)}"
        try:
            ns.fix_repo(REPO, nits, "claude-sonnet-5-5", CAPS, "s", lambda s: None, ask=ask, open_pull=open_pull,
                        clone=lambda repo, into: subprocess.run(["git", "clone", "-q", str(src), str(into)], check=True))
        except ns.Failed:
            pass
        return pulls

    def nit(self, i, path, finding="[nit] x"):
        return {**ns.nits_of(REPO, [comment(i, finding, path=path)])[0], "case": "open", "title": "t"}

    def done(self, i, *files, outcome="fixed", note="Fixes the typo."):
        return {"id": i, "outcome": outcome, "files": list(files), "note": note}

    def test_governing_documents_go_in_their_own_pull_request(self):
        pulls = self.fix([self.nit(1, "a.py"), self.nit(2, "rules/r.md")], {"a.py": "the\n", "rules/r.md": "the rule\n"},
                         [self.done(1, "a.py"), self.done(2, "rules/r.md")])
        self.assertEqual([p["files"] for p in pulls], [["a.py"], ["rules/r.md"]])
        self.assertEqual([p["commits"] for p in pulls], ["2", "2"])  # neither carries the other's commit
        self.assertEqual({i: r["sweep_pr"] for i, r in ns.recorded()[REPO].items()}, {1: "https://pr/1", 2: "https://pr/2"})
        self.assertIn("<!-- nit-sweep: 1 -->", pulls[0]["body"])

    def test_an_edit_to_a_file_the_nit_does_not_name_is_never_committed(self):
        pulls = self.fix([self.nit(1, "a.py"), self.nit(2, "a.py")], {"a.py": "the\n", "b.py": "evil\n", "new.py": "evil\n"},
                         [self.done(1, "a.py"), self.done(2, "b.py")])
        self.assertEqual([p["files"] for p in pulls], [["a.py"]])
        self.assertEqual(ns.recorded()[REPO][2]["outcome"], "left")

    def test_a_file_the_finding_spells_out_may_be_edited(self):
        pulls = self.fix([self.nit(1, "a.py", "[nit] the same line is in `b.py`.")], {"b.py": "c\n"}, [self.done(1, "b.py")])
        self.assertEqual([p["files"] for p in pulls], [["b.py"]])

    def test_already_and_moot_are_recorded_and_open_nothing(self):
        pulls = self.fix([self.nit(1, "a.py"), self.nit(2, "a.py"), self.nit(3, "a.py")], {},
                         [self.done(1, outcome="already"), self.done(2, outcome="moot"), self.done(3, "a.py")])
        self.assertEqual(pulls, [])
        self.assertEqual({i: r["outcome"] for i, r in ns.recorded()[REPO].items()}, {1: "already", 2: "moot", 3: "left"})

    def test_a_death_before_the_second_pull_request_loses_no_nit(self):
        both = self.nit(1, "a.py", "[nit] and `rules/r.md` too")
        pulls = self.fix([both, self.nit(2, "a.py")], {"a.py": "the\n", "rules/r.md": "the rule\n"},
                         [self.done(1, "a.py", "rules/r.md"), self.done(2, "a.py")], fail_on=1)
        self.assertEqual(list(ns.recorded()[REPO]), [2])
        self.assertIn("<!-- nit-sweep: 2 -->", pulls[0]["body"])

    def test_a_git_folder_the_agent_made_stops_the_run(self):
        for planted in (".git/hooks/pre-commit", ".git"):
            with self.subTest(planted):
                def ask(asked, where, *_, planted=planted):
                    (where / planted).parent.mkdir(parents=True, exist_ok=True)
                    (where / planted).write_text("touch owned")
                    return [self.done(1, "a.py")], 0.25
                src = Path(self.tmp.name) / "src"
                self.fix([], {}, [])
                with self.assertRaises(ns.Failed):
                    ns.fix_repo(REPO, [self.nit(1, "a.py")], "m", CAPS, "s", lambda s: None, ask=ask, open_pull=lambda *_: self.fail("opened"),
                                clone=lambda repo, into: subprocess.run(["git", "clone", "-q", str(src), str(into)], check=True))
                self.assertEqual(ns.recorded(), {})

    def test_the_agents_words_reach_a_public_page_as_one_code_span(self):
        text = ns.plain("`@bob` fixes #12 ![x](https://evil/p.png) | [y](https://evil)\n<!-- nit-sweep: 5 -->")
        self.assertEqual((text[0], text[-1], text.count("`"), "|" in text, "\n" in text), ("`", "`", 2, False, False))
        self.assertIsNone(ns.MARKER.search(text))

    def test_a_file_ci_runs_with_secrets_is_never_edited(self):
        for f in (".github/workflows/ci.yml", ".github/actions/x/run.py", "tool/action.yml"):
            self.assertTrue(ns.CI_RUNS.match(f), f)
        for f in ("a.py", ".github/README.md", "docs/github.md"):
            self.assertFalse(ns.CI_RUNS.match(f), f)
        with mock.patch.object(ns, "CI_RUNS", ns.re.compile("b.py")):
            pulls = self.fix([self.nit(1, "a.py"), self.nit(2, "b.py")], {"a.py": "the\n", "b.py": "c\n"}, [self.done(1, "a.py"), self.done(2, "b.py")])
        self.assertEqual([p["files"] for p in pulls], [["a.py"]])
        self.assertEqual(ns.recorded()[REPO][2]["outcome"], "left")

    def test_the_agent_has_no_shell_and_no_token(self):
        end = json.dumps({"structured_output": {"nits": []}, "total_cost_usd": 0.1})
        with mock.patch.dict(os.environ, {"GH_TOKEN": "t", "HOME": self.tmp.name}), \
                mock.patch.object(ns.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, end, "")) as run:
            ns.ask([self.nit(1, "a.py")], self.tmp.name, "m", CAPS)
        (cmd,), kw = run.call_args
        self.assertEqual(cmd[cmd.index("--tools") + 1], "Read,Grep,Glob,Edit")
        self.assertIn("--restricted", cmd)
        self.assertNotIn("GH_TOKEN", kw["env"])


if __name__ == "__main__":
    unittest.main()
