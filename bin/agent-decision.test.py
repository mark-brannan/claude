#!/usr/bin/env python3
# Tests for agent-decision. Run: python3 bin/agent-decision.test.py
#
# What matters: an entry lands on the `decisions` branch of a bare origin (no
# network), never in the caller's working tree or index; a missing branch is
# created as an orphan seeded from main's log; a push that loses a race is
# re-applied on the new tip; every bullet carries its PR; `list` filters by
# the last read-from and by PR state. A curia copy still gets the same
# stamped entry, never roll.md. A call that says the user ruled needs --said,
# and only the user's own words pass; the judge refuses a call that
# contradicts the record, and refuses when it cannot run. `gh` is a stub
# reading JSON from $GH_STUB; `claude` is a stub whose verdict is $CLAUDE_STUB
# and which keeps what it was shown in $CLAUDE_SEEN.
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

AD = Path(__file__).resolve().parent / "agent-decision"
STAMP = re.compile(r"^### \d{8}t\d{6}z$")
GH = """#!/bin/sh
f="$GH_STUB/$(printf '%s_%s' "$1" "$2" | tr '/' '_').json"
[ -f "$f.404" ] && { echo "gh: Not Found (HTTP 404)" >&2; exit 1; }
[ -f "$f.err" ] && { cat "$f.err" >&2; exit 1; }
[ -f "$f" ] && cat "$f" && exit 0
[ "$1 $2" = "pr view" ] && echo "GraphQL is not available" >&2
exit 1
"""
CLAUDE = """#!/bin/sh
cat > "$CLAUDE_SEEN"
[ -f "$CLAUDE_STUB" ] || { echo "judge down" >&2; exit 1; }
printf '{"result": %s}' "$(python3 -c 'import json,sys; print(json.dumps(open(sys.argv[1]).read()))' "$CLAUDE_STUB")"
"""
OLD = "# Agent decisions\n\nmain's old header\n\n### 20261001t000000z\n- seeded call ([#5](https://github.com/o/r/pull/5))\n"


def fake_proc(root, avail_gb, swap_gb):
    """A faked /proc for bin/dispatch-room ($CLAUDE_PROC), so no test reads the live box."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "meminfo").write_text("MemTotal: %d kB\nMemAvailable: %d kB\nSwapTotal: %d kB\nSwapFree: %d kB\n"
                                  % (64 << 20, avail_gb << 20, 16 << 20, swap_gb << 20))
    (root / "loadavg").write_text("0.00 0.00 0.00 1/100 1\n")
    return str(root)


def git(*args, cwd=None, env=None):
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


class AgentDecisionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        t = Path(self.tmp.name)
        self.origin, self.repo, self.state = t / "origin.git", t / "repo", t / "state"
        self.stub, self.bin = t / "stub", t / "bin"
        self.stub.mkdir()
        self.bin.mkdir()
        (self.bin / "gh").write_text(GH)
        (self.bin / "gh").chmod(0o755 | stat.S_IXUSR)
        (self.bin / "claude").write_text(CLAUDE)
        (self.bin / "claude").chmod(0o755 | stat.S_IXUSR)
        self.seen = t / "seen"
        # Not a session, so lib_state leaves the stub gh first on PATH.
        self.env = {**os.environ, "CLAUDECODE": "", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                    "GIT_COMMITTER_EMAIL": "t@t", "PATH": f"{self.bin}:{os.environ['PATH']}",
                    "GH_STUB": str(self.stub), "CLAUDE_STATE_REPO": str(self.state),
                    "CLAUDE_STUB": str(t / "verdict"), "CLAUDE_SEEN": str(self.seen),
                    "CLAUDE_PROC": fake_proc(t / "proc", 32, 8),
                    # no background gc or maintenance writing into .git while the tempdir is removed
                    "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "gc.auto", "GIT_CONFIG_VALUE_0": "0",
                    "GIT_CONFIG_KEY_1": "maintenance.auto", "GIT_CONFIG_VALUE_1": "false"}
        for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            self.env.pop(k, None)
        git("init", "-q", "--bare", "-b", "main", str(self.origin), env=self.env)
        self.repo = self.clone("repo")
        (self.repo / "docs").mkdir()
        (self.repo / "docs/agent_decisions.md").write_text(OLD)
        git("add", ".", cwd=self.repo, env=self.env)
        git("commit", "-q", "-m", "init", cwd=self.repo, env=self.env)
        git("push", "-q", "origin", "main", cwd=self.repo, env=self.env)
        (self.state / ".git").mkdir(parents=True)
        self.curia = self.state / "state/global/curia/one-entry-point"
        self.curia.mkdir(parents=True)
        (self.curia / "roll.md").write_text("words\n")

    def tearDown(self):
        # A git child can still be writing under .git when the test ends ("Directory not
        # empty"); retry the removal, then let the TemporaryDirectory sweep what is left.
        for _ in range(5):
            shutil.rmtree(self.tmp.name, ignore_errors=True)
            if not os.path.exists(self.tmp.name):
                break
            time.sleep(0.2)
        self.tmp.cleanup()

    def clone(self, name):
        d = Path(self.tmp.name) / name
        git("clone", "-q", str(self.origin), str(d), env=self.env)
        git("checkout", "-q", "-B", "main", cwd=d, env=self.env)
        return d

    def pr(self, n=7, issues=(), files=(), body=""):
        view = {"number": n, "url": f"https://github.com/o/r/pull/{n}", "baseRefName": "main", "body": body,
                "closingIssuesReferences": [{"number": i} for i in issues], "files": [{"path": f} for f in files]}
        (self.stub / "pr_view.json").write_text(json.dumps(view))

    def said(self, path, login="t", body="use the awk rung", utype="User"):
        (self.stub / "api_user.json").write_text('{"login":"t"}')
        (self.stub / f"api_{path.replace('/', '_')}.json").write_text(
            json.dumps({"user": {"login": login, "type": utype}, "body": body}))

    def verdict(self, text):
        Path(self.env["CLAUDE_STUB"]).write_text(text)

    def no_decisions_branch(self):
        self.assertNotEqual(subprocess.run(["git", "rev-parse", "--verify", "-q", "decisions"], cwd=self.origin,
                                           env=self.env, capture_output=True).returncode, 0)

    def run_ad(self, *args, repo=None):
        return subprocess.run([sys.executable, str(AD), "--repo", str(repo or self.repo), *args],
                              env=self.env, capture_output=True, text=True)

    def branch_log(self):
        return git("show", "decisions:docs/agent_decisions.md", cwd=self.origin, env=self.env)

    def bullets(self, text):
        return [l for l in text.splitlines() if l.startswith("- ")]

    def test_orphan_created_from_main_with_branch_header_and_tree_untouched(self):
        self.pr()
        before = git("status", "--porcelain", "-b", cwd=self.repo, env=self.env)
        head = git("rev-parse", "HEAD", cwd=self.repo, env=self.env)
        p = self.run_ad("--undo", "revert it", "first call")
        self.assertEqual(p.returncode, 0, p.stderr)
        log = self.branch_log()
        self.assertTrue(log.startswith("# Agent decisions\n"))
        self.assertNotIn("main's old header", log)
        self.assertEqual(self.bullets(log), ["- seeded call ([#5](https://github.com/o/r/pull/5))",
                         "- first call Undo: revert it ([#7](https://github.com/o/r/pull/7))"])
        self.assertEqual(git("rev-list", "--max-parents=0", "decisions", cwd=self.origin, env=self.env).count("\n"), 1)
        self.assertEqual(git("log", "--format=%P", "-1", "decisions", cwd=self.origin, env=self.env).strip().count(" "), 0)
        self.assertEqual(git("status", "--porcelain", "-b", cwd=self.repo, env=self.env), before)
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.repo, env=self.env), head)
        self.assertEqual((self.repo / "docs/agent_decisions.md").read_text(), OLD)
        self.assertEqual(git("ls-tree", "-r", "--name-only", "decisions", cwd=self.origin, env=self.env),
                         "docs/agent_decisions.md\n")

    def test_append_and_curia_copy(self):
        self.pr()
        a = self.run_ad("--curia", "one-entry-point", "--link", "[x](u)", "first")
        b = self.run_ad("--curia", "one-entry-point", "--link", "u\n### 20990101t000000z", "second\n  call")
        self.assertEqual((a.returncode, b.returncode), (0, 0), a.stderr + b.stderr)
        log = self.branch_log()
        heads = [l for l in log.splitlines() if l.startswith("### ")]
        self.assertTrue(all(STAMP.match(h) for h in heads), heads)
        self.assertEqual(heads, sorted(heads))
        pr = "([#7](https://github.com/o/r/pull/7))"
        self.assertEqual(self.bullets(log)[1:], [f"- first ([x](u)) {pr}", f"- second call (u ### 20990101t000000z) {pr}"])
        copy = (self.curia / "agent_decisions.md").read_text()
        self.assertEqual(self.bullets(copy), self.bullets(log)[1:])
        self.assertEqual((self.curia / "roll.md").read_text(), "words\n")
        self.assertEqual(copy.count("# Agent decisions"), 1)

    def test_pr_flag_link_and_no_pr_tags(self):
        none = self.run_ad("no pr here")
        self.assertEqual(none.returncode, 0, none.stderr)
        self.assertIn("- no pr here (no PR, branch main)", self.bullets(self.branch_log())[-1])
        self.pr(9)
        self.run_ad("--pr", "9", "by flag")
        url = "https://github.com/o/r/pull/12"
        self.run_ad("--link", url, "by link")
        self.run_ad("--link", "https://github.com/o/r/issues/3", "plus issue")
        got = self.bullets(self.branch_log())[-3:]
        self.assertEqual(got[0], "- by flag ([#9](https://github.com/o/r/pull/9))")
        self.assertEqual(got[1], f"- by link ([#12]({url}))")
        self.assertEqual(got[2], "- plus issue ([#3](https://github.com/o/r/issues/3)) ([#9](https://github.com/o/r/pull/9))")

    def test_pr_flag_beats_link_and_gh_down_refuses(self):
        self.pr(9)
        url = "https://github.com/o/r/pull/12"
        self.assertEqual(self.run_ad("--pr", "9", "--link", url, "both").returncode, 0)
        self.assertEqual(self.bullets(self.branch_log())[-1],
                         f"- both ([#12]({url})) ([#9](https://github.com/o/r/pull/9))")
        (self.stub / "pr_view.json").unlink()
        p = self.run_ad("--pr", "4", "gh down")
        self.assertEqual((p.returncode, "cannot read PR #4" in p.stderr), (1, True), p.stderr)
        git("config", "remote.origin.url", "git@github.com:o/r.git", cwd=self.repo, env=self.env)
        git("config", "url." + str(self.origin) + ".insteadOf", "git@github.com:o/r.git", cwd=self.repo, env=self.env)
        p = self.run_ad("--pr", "4", "from origin")
        self.assertEqual((p.returncode, "cannot read" in p.stderr), (1, True), p.stderr)
        self.assertEqual(self.bullets(self.branch_log())[-1][:8], "- both (", "gh down logged an unjudged entry")

    def test_repo_as_owner_name_finds_the_checkout_here(self):
        git("config", "remote.origin.url", "git@github.com:o/r.git", cwd=self.repo, env=self.env)
        git("config", "url." + str(self.origin) + ".insteadOf", "git@github.com:o/r.git", cwd=self.repo, env=self.env)
        self.pr(9)
        p = subprocess.run([sys.executable, str(AD), "--repo", "o/r", "--pr", "9", "by name"],
                           env=self.env, capture_output=True, text=True, cwd=self.repo)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.bullets(self.branch_log())[-1][:9], "- by name")
        p = subprocess.run([sys.executable, str(AD), "--repo", "o/other", "--pr", "9", "elsewhere"],
                           env=self.env, capture_output=True, text=True, cwd=self.repo)
        self.assertEqual(p.returncode, 1)
        self.assertIn("is not a git checkout directory", p.stderr)

    def test_cloud_403_falls_back_to_rest_at_every_pr_view_site(self):
        """No pr_view.json: the stub gh fails like the cloud's GraphQL 403, so only REST answers."""
        pull = {"number": 7, "html_url": "https://github.com/o/r/pull/7", "state": "open", "merged_at": None,
                "body": "Closes #3", "base": {"ref": "main"}}
        (self.stub / "api_repos_o_r_pulls_7.json").write_text(json.dumps(pull))
        (self.stub / "api_repos_o_r_pulls_7_files?per_page=100&page=1.json").write_text('[{"filename": "x.py"}]')
        (self.stub / "api_repos_o_r_issues_3.json").write_text('{"title": "t", "body": "the issue"}')
        self.verdict('{"verdict":"consistent","source":"","quote":""}')
        git("config", "remote.origin.url", "git@github.com:o/r.git", cwd=self.repo, env=self.env)
        git("config", "url." + str(self.origin) + ".insteadOf", "git@github.com:o/r.git", cwd=self.repo, env=self.env)
        p = self.run_ad("--pr", "7", "cloud call")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.bullets(self.branch_log())[-1], "- cloud call ([#7](https://github.com/o/r/pull/7))")
        self.assertIn("the issue", self.seen.read_text(), "pr_record read the body's issue over REST")
        (self.stub / "api_repos_o_r_pulls_5.json").write_text(json.dumps({**pull, "number": 5, "merged_at": "x", "state": "closed"}))
        self.run_ad("--link", "https://github.com/o/r/pull/5", "seeded")
        self.assertRegex(self.run_ad("list").stdout, r"in force\s+seeded")

    def test_rest_error_and_branch_lookup(self):
        git("config", "remote.origin.url", "git@github.com:o/r.git", cwd=self.repo, env=self.env)
        git("config", "url." + str(self.origin) + ".insteadOf", "git@github.com:o/r.git", cwd=self.repo, env=self.env)
        (self.stub / "api_repos_o_r_pulls_4.json").write_text('{"message": "Not Found"}')
        (self.stub / "api_repos_o_r_pulls_4.json.err").write_text("gh: Not Found (HTTP 404)")
        p = self.run_ad("--pr", "4", "missing")
        self.assertEqual((p.returncode, "Not Found" in p.stderr), (1, True), p.stderr)
        (self.stub / "pr_view.json.err").write_text("HTTP 401")  # not the cloud refusal: no REST round
        self.assertEqual(self.run_ad("--pr", "4", "auth").returncode, 1)
        (self.stub / "pr_view.json.err").unlink()
        pull = {"number": 8, "html_url": "https://github.com/o/r/pull/8", "state": "closed", "merged_at": "x", "body": ""}
        (self.stub / "api_repos_o_r_pulls?head=o:main&state=all.json").write_text(json.dumps([pull]))
        (self.stub / "api_repos_o_r_pulls_8.json").write_text(json.dumps(pull))
        (self.stub / "api_repos_o_r_pulls_8_files?per_page=100&page=1.json").write_text("[]")
        self.verdict('{"verdict":"consistent","source":"","quote":""}')
        p = self.run_ad("on branch")  # no --pr/--link: the branch's merged PR still tags it
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self.bullets(self.branch_log())[-1].endswith("([#8](https://github.com/o/r/pull/8))"))

    def test_list_looks_up_prs_past_the_list(self):
        self.pr(2000)
        self.run_ad("old call")
        (self.stub / "pr_list.json").write_text("[]")
        (self.stub / "pr_view.json").write_text('{"state":"MERGED"}')
        self.assertRegex(self.run_ad("list").stdout, r"in force\s+old call")

    def test_race_is_reapplied_on_the_new_tip(self):
        self.pr()
        self.run_ad("one")
        other = self.clone("other")
        hook = self.repo / ".git/hooks/pre-push"
        hook.write_text(f"""#!/bin/sh
[ -e "{self.repo}/.git/raced" ] && exit 0
touch "{self.repo}/.git/raced"
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
exec {sys.executable} {AD} --repo {other} "rival"
""")
        hook.chmod(0o755)
        p = self.run_ad("mine")
        self.assertEqual(p.returncode, 0, p.stderr)
        got = [b.split(" (")[0] for b in self.bullets(self.branch_log())]
        self.assertEqual(got[-3:], ["- one", "- rival", "- mine"])

    def test_rival_every_time_gives_up_loudly(self):
        self.pr()
        self.run_ad("one")
        other = self.clone("other")
        hook = self.repo / ".git/hooks/pre-push"
        hook.write_text(f"""#!/bin/sh
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
exec {sys.executable} {AD} --repo {other} "rival $(date +%N)"
""")
        hook.chmod(0o755)
        p = self.run_ad("mine")
        self.assertEqual(p.returncode, 1)
        self.assertIn("gave up", p.stderr)
        self.assertNotIn("- mine", self.branch_log())

    def test_refused_push_is_not_retried_and_writes_no_curia_copy(self):
        self.pr()
        self.run_ad("one")
        hook = self.repo / ".git/hooks/pre-push"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        p = self.run_ad("--curia", "one-entry-point", "mine")
        self.assertEqual(p.returncode, 1)
        self.assertFalse((self.curia / "agent_decisions.md").exists())

    def test_list_filters_by_state_and_read_from(self):
        for n, call in [(1, "pending call"), (2, "merged call"), (3, "void call")]:
            self.pr(n)
            self.assertEqual(self.run_ad(call).returncode, 0)
        self.run_ad("--link", "https://github.com/o/r/pull/9", "unknown pr call")
        (self.stub / "pr_list.json").write_text(
            "[" + ",".join(f'{{"url":"https://github.com/o/r/pull/{n}","state":"{st}"}}'
                           for n, st in [(1, "OPEN"), (2, "MERGED"), (3, "CLOSED"), (5, "MERGED")]) + "]")
        out = self.run_ad("list").stdout
        self.assertRegex(out, r"pending\s+pending call")
        self.assertRegex(out, r"in force\s+merged call")
        self.assertRegex(out, r"in force\s+seeded call")
        self.assertRegex(out, r"unknown\s+unknown pr call")
        self.assertNotIn("void call", out)
        self.assertRegex(self.run_ad("list", "--all").stdout, r"void\s+void call")
        stamp = "20261231t235959z"
        self.assertEqual(self.run_ad("read-from", stamp).returncode, 0)
        self.assertEqual(self.run_ad("list").stdout, "")
        self.assertIn("void call", self.run_ad("list", "--all").stdout)
        self.pr(2)
        self.run_ad("after the read")
        self.assertEqual(len(self.run_ad("list").stdout.splitlines()), 1)

    def test_read_from_appends_under_a_heading_and_edits_nothing(self):
        self.pr()
        self.run_ad("one")
        before = self.branch_log()
        stamp = "20261231t235959z"
        self.assertEqual(self.run_ad("read-from", stamp).returncode, 0)
        after = self.branch_log()
        self.assertTrue(after.startswith(before))
        tail = after[len(before):]
        self.assertRegex(tail, rf"^(\n### \d{{8}}t\d{{6}}z\n)?- read-from {stamp}\n$")
        self.assertEqual(self.run_ad("read-from", "soon").returncode, 2)

    def test_dash_call_is_not_empty(self):
        self.pr()
        self.assertEqual(self.run_ad("--", "-").returncode, 0)
        self.assertEqual(self.run_ad("--", "  ").returncode, 2)

    def test_symlinked_curia_log_is_refused(self):
        self.pr()
        (self.curia / "agent_decisions.md").symlink_to(self.curia / "roll.md")
        self.assertEqual(self.run_ad("--curia", "one-entry-point", "a call").returncode, 1)
        self.assertEqual((self.curia / "roll.md").read_text(), "words\n")

    def test_not_a_checkout_is_refused(self):
        p = subprocess.run([sys.executable, str(AD), "--repo", self.tmp.name, "a call"],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn("is not a git checkout directory", p.stderr)
        self.assertIn(repr(self.tmp.name), p.stderr)
        # claude#376: an owner/name slug with no checkout here or at ~/<name> is named back
        p = subprocess.run([sys.executable, str(AD), "--repo", "mark-brannan/dotfiles", "a call"],
                           env=dict(self.env, HOME=self.tmp.name), capture_output=True, text=True,
                           cwd=self.tmp.name)
        self.assertEqual(p.returncode, 1)
        self.assertIn("--repo 'mark-brannan/dotfiles' is not a git checkout directory", p.stderr)
        self.assertIn("for a checkout of it here or at ~/<name>", p.stderr)
        self.assertNotIn("pass --repo", p.stderr, "told to pass the flag it was given")

    def test_unknown_curia_writes_nothing(self):
        self.pr()
        p = self.run_ad("--curia", "no-such", "a call")
        self.assertEqual(p.returncode, 1)
        self.no_decisions_branch()

    def test_user_ruled_needs_said_and_a_pr_body_is_not_it(self):
        self.pr()
        for call in ("the user chose the awk rung", "kept, as the user asked", "Ruling (the user): keep it"):
            p = self.run_ad(call)
            self.assertEqual(p.returncode, 1, call)
            self.assertIn("--said", p.stderr)
        p = self.run_ad("--said", "https://github.com/o/r/pull/7", "the user chose the awk rung")
        self.assertEqual(p.returncode, 1)
        self.assertIn("never a PR body", p.stderr)
        self.no_decisions_branch()
        self.assertFalse(self.seen.exists(), "the judge ran before the said check")

    def test_said_by_a_bot_or_signed_by_an_agent_is_refused(self):
        self.pr()
        self.said("repos/o/r/issues/comments/11", login="coderabbitai[bot]")
        p = self.run_ad("--said", "https://github.com/o/r/pull/7#issuecomment-11", "the user asked for it")
        self.assertEqual(p.returncode, 1)
        self.assertIn("coderabbitai[bot]", p.stderr)
        self.said("repos/o/r/pulls/comments/12", body="  🤖 Replacement is the intent.")
        p = self.run_ad("--said", "https://github.com/o/r/pull/7#discussion_r12", "the user asked for it")
        self.assertEqual(p.returncode, 1)
        self.assertIn("🤖", p.stderr)
        self.said("repos/o/r/issues/comments/13", login="agent[bot]", utype="Bot")
        p = self.run_ad("--said", "https://github.com/o/r/pull/7#issuecomment-13", "the user asked for it")
        self.assertEqual(p.returncode, 1)
        self.assertIn("a bot: an agent's comment", p.stderr)
        self.no_decisions_branch()

    def test_said_user_words_are_logged_and_shown_to_the_judge(self):
        self.pr(issues=[3])
        self.said("repos/o/r/issues/3", body="the issue says: deny it outright")
        self.said("repos/o/r/pulls/comments/12", body="Go with the awk rung.")
        self.verdict('{"verdict":"consistent","source":"","quote":""}')
        url = "https://github.com/o/r/pull/7#discussion_r12"
        p = self.run_ad("--said", url, "--undo", "deny instead", "the user chose the awk rung")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.bullets(self.branch_log())[-1],
                         f"- the user chose the awk rung Undo: deny instead Said: {url} ([#7](https://github.com/o/r/pull/7))")
        shown = self.seen.read_text()
        self.assertIn("Call: the user chose the awk rung", shown)
        self.assertIn("deny it outright", shown)
        self.assertIn("Go with the awk rung.", shown)
        self.assertLess(shown.index("Go with the awk rung."), shown.index("deny it outright"), "the user's words first")

    def test_contradiction_is_refused_with_the_record_quoted(self):
        (self.repo / "docs/design").mkdir()
        (self.repo / "docs/design/guard.md").write_text("The setting adds to the built-in list and never replaces it.\n")
        git("add", "docs/design/guard.md", cwd=self.repo, env=self.env)
        git("commit", "-q", "-m", "design", cwd=self.repo, env=self.env)
        git("push", "-q", "origin", "main", cwd=self.repo, env=self.env)
        (self.repo / "docs/design/guard.md").write_text("A set list replaces the defaults.\n")
        self.pr(issues=[3], files=["docs/design/guard.md", "guards/x.py"])
        self.said("repos/o/r/issues/3", body="adds, never replaces")
        self.verdict('```json\n{"verdict":"contradicts","source":"issue #3","quote":"adds, never replaces"}\n```')
        p = self.run_ad("--undo", "add instead", "A set list replaces the defaults; ssh moves into it")
        self.assertEqual(p.returncode, 1)
        self.assertIn('contradicts issue #3: "adds, never replaces"', p.stderr)
        self.assertIn("Reversed", p.stderr)
        shown = self.seen.read_text()
        self.assertIn("never replaces it.", shown, "the doc as main has it, not the branch's edit")
        self.assertNotIn("A set list replaces the defaults.\n", shown)
        self.assertNotIn("guards/x.py", shown)
        self.no_decisions_branch()

    def test_images_under_docs_are_not_handed_to_the_judge(self):
        # portolani#89: three images under docs/ filled the record with U+FFFD and spent
        # the judge's budget, so every call was refused as "could not read the record".
        (self.repo / "docs/shot.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + bytes(range(256)) * 40)
        (self.repo / "docs/photo.jpg").write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\xff\xfe" * 500)
        (self.repo / "docs/legacy.md").write_bytes("The café rule stands.\n".encode("latin-1"))
        (self.repo / "docs/guide.md").write_text("The guide keeps its rule.\n")
        git("add", "docs", cwd=self.repo, env=self.env)
        git("commit", "-q", "-m", "images", cwd=self.repo, env=self.env)
        git("push", "-q", "origin", "main", cwd=self.repo, env=self.env)
        self.pr(files=["docs/shot.png", "docs/photo.jpg", "docs/guide.md"])
        self.verdict('{"verdict":"consistent","source":"","quote":""}')
        p = self.run_ad("a call beside some screenshots")
        self.assertEqual(p.returncode, 0, p.stderr)
        shown = self.seen.read_text()
        self.assertIn("The guide keeps its rule.", shown)
        self.assertNotIn("docs/shot.png", shown)
        self.assertNotIn("docs/photo.jpg", shown)
        self.assertNotIn("�", shown)
        # a text doc in another encoding is still text: it stays, its odd byte replaced
        self.pr(files=["docs/legacy.md"])
        self.assertEqual(self.run_ad("a call beside an old doc").returncode, 0)
        self.assertIn("The caf� rule stands.", self.seen.read_text())
        # only images: nothing left to judge, so the call is logged without a judge run
        self.seen.unlink()
        self.pr(files=["docs/shot.png"])
        self.assertEqual(self.run_ad("a call beside one screenshot").returncode, 0)
        self.assertFalse(self.seen.exists(), "the judge ran on a record of images alone")

    def test_judge_down_refuses_and_no_record_skips_it(self):
        self.pr(issues=[3])
        self.said("repos/o/r/issues/3")
        Path(self.env["CLAUDE_STUB"]).unlink(missing_ok=True)
        p = self.run_ad("a call with a record")
        self.assertEqual(p.returncode, 1)
        self.assertIn("judge down", p.stderr)
        self.no_decisions_branch()
        self.pr()
        self.assertEqual(self.run_ad("a call with no record").returncode, 0)
        self.assertEqual(self.seen.read_text().count("Call:"), 1, "the judge ran again with nothing to read")

    def test_no_room_refuses_with_the_reason_and_runs_no_judge(self):
        self.pr(issues=[3])
        self.said("repos/o/r/issues/3")
        self.verdict('{"verdict":"consistent","source":"","quote":""}')
        self.env["CLAUDE_PROC"] = fake_proc(Path(self.tmp.name) / "full", 0, 0)
        p = self.run_ad("a call with a record")
        self.assertEqual(p.returncode, 1)
        self.assertIn("under the", p.stderr)
        self.assertFalse(self.seen.exists(), "the judge ran on a box with no room")
        self.no_decisions_branch()

    def stub_claude(self, script):
        (self.bin / "claude").write_text("#!/bin/sh\ncat > \"$CLAUDE_SEEN\"\n" + script)

    def test_spent_budget_is_reported_from_stdout_when_stderr_is_empty(self):
        self.pr(issues=[3])
        self.said("repos/o/r/issues/3")
        self.stub_claude("echo '{\"subtype\": \"error_max_budget_usd\", \"is_error\": true}'\nexit 1\n")
        p = self.run_ad("a call with a record")
        self.assertEqual(p.returncode, 1)
        self.assertIn("the consistency check gave no answer (error_max_budget_usd", p.stderr)
        self.assertNotIn("could not read the record", p.stderr, "a spent budget is not an unreadable record")
        self.no_decisions_branch()

    def test_a_reply_that_is_not_a_verdict_says_so(self):
        self.pr(issues=[3])
        self.said("repos/o/r/issues/3")
        self.verdict("I think it is fine.")
        p = self.run_ad("a call with a record")
        self.assertEqual(p.returncode, 1)
        self.assertIn("the consistency check's reply could not be read", p.stderr)
        self.verdict('["consistent"]')
        p = self.run_ad("a call with a record")
        self.assertEqual(p.returncode, 1)
        self.assertIn("the consistency check's reply could not be read", p.stderr)
        self.no_decisions_branch()

    def test_every_judge_run_logs_its_cost_failed_ones_too(self):
        self.pr(issues=[3])
        self.said("repos/o/r/issues/3")
        log = self.state / "state/global/metrics/headless-runs/agent-decision.jsonl"
        ok = json.dumps({"result": '{"verdict":"consistent","source":"","quote":""}', "total_cost_usd": 0.05,
                         "usage": {"input_tokens": 9, "output_tokens": 4}, "num_turns": 1})
        self.stub_claude(f"echo '{ok}'\n")
        self.assertEqual(self.run_ad("a call with a record").returncode, 0)
        self.stub_claude("echo '{\"subtype\": \"error_max_budget_usd\", \"total_cost_usd\": 0.26}'\nexit 1\n")
        self.assertEqual(self.run_ad("a second call with a record").returncode, 1)
        a, b = (json.loads(l) for l in log.read_text().splitlines())
        self.assertEqual((a["what"], a["repo"], a["total_cost_usd"], a["usage"]["input_tokens"], a["outcome"]),
                         ("agent-decision judge", "o/r", 0.05, 9, "exit 0"))
        self.assertEqual((b["total_cost_usd"], b["outcome"]), (0.26, "error_max_budget_usd"))
        self.assertIsInstance(a["pr"], int)
        self.assertEqual((a["num_turns"], a["exit"], b["exit"]), (1, 0, 1))  # the whole result message, unpicked
        self.assertIn("verdict", a["result"])

    def test_a_rejected_model_is_retried_once(self):
        self.pr(issues=[3])
        self.said("repos/o/r/issues/3")
        count = Path(self.tmp.name) / "count"
        ok = '{"verdict":"consistent","source":"","quote":""}'
        self.stub_claude(f'echo x >> "{count}"\n'
                         f'if [ "$(wc -l < "{count}")" -lt 2 ]; then echo \'{{"subtype":"unrecognized_model"}}\'; exit 1; fi\n'
                         f"echo '{json.dumps({'result': ok})}'\n")
        p = self.run_ad("a call with a record")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(count.read_text().count("x"), 2)
        self.stub_claude("echo '{\"subtype\":\"unrecognized_model\"}'; echo x >> \"%s\"; exit 1\n" % count)
        count.unlink()
        self.assertEqual(self.run_ad("another call with a record").returncode, 1)
        self.assertEqual(count.read_text().count("x"), 2, "retried more than once")

    def test_the_whole_record_is_capped_and_short_items_stay_whole(self):
        self.pr(issues=[3, 4])
        self.said("repos/o/r/issues/3", body="A" * 340_000)
        self.said("repos/o/r/issues/4", body="short item stays whole")
        self.verdict('{"verdict":"consistent","source":"","quote":""}')
        self.assertEqual(self.run_ad("a call with a big record").returncode, 0)
        shown = self.seen.read_text()
        record = shown.split("\n\nThe record:\n\n", 1)[1][:-1]
        self.assertLessEqual(len(record), 120_000)
        self.assertGreater(record.count("A"), 60_000)
        self.assertIn("short item stays whole", shown)

    def test_part_of_issues_are_read_and_a_record_that_cannot_be_read_refuses(self):
        self.pr(body="Part of #3, after #4 (a PR). Closes nothing.")
        self.said("repos/o/r/issues/3", body="the issue's rule")
        (self.stub / "api_repos_o_r_issues_4.json").write_text('{"body":"a PR body","pull_request":{}}')
        self.verdict('{"verdict":"consistent"}')
        self.assertEqual(self.run_ad("a call").returncode, 0)
        shown = self.seen.read_text()
        self.assertIn("the issue's rule", shown)
        self.assertNotIn("a PR body", shown)
        (self.stub / "api_repos_o_r_issues_3.json").unlink()
        p = self.run_ad("another call")
        self.assertEqual(p.returncode, 1)
        self.assertIn("issue #3", p.stderr)
        (self.stub / "pr_view.json").unlink()
        p = self.run_ad("--pr", "7", "a third call")
        self.assertEqual(p.returncode, 1)
        self.assertIn("cannot read", p.stderr)
        self.assertEqual(len(self.bullets(self.branch_log())), 2)

    def test_a_bare_number_that_is_nothing_in_this_repo_does_not_block_the_log_line(self):
        self.pr(body="Part of #3, mirrors dotfiles #526.")
        self.said("repos/o/r/issues/3", body="the issue's rule")
        (self.stub / "api_repos_o_r_issues_526.json.404").write_text("")
        self.verdict('{"verdict":"consistent"}')
        self.assertEqual(self.run_ad("a call").returncode, 0)
        self.assertIn("the issue's rule", self.seen.read_text())
        # a closing reference that 404s, or a bare one that fails any other way, still refuses
        self.pr(issues=[526], body="Part of #3.")
        p = self.run_ad("another call")
        self.assertEqual(p.returncode, 1)
        self.assertIn("cannot read issue #526 in o/r with gh (closing reference of https://github.com/o/r/pull/7)",
                      p.stderr)
        # claude#376: a bare #526 that gh fails on names where it came from, the repo tried and the fix
        (self.stub / "api_repos_o_r_issues_526.json.404").unlink()
        (self.stub / "api_repos_o_r_issues_526.json.err").write_text("gh: rate limited (HTTP 403)\n")
        self.pr(body="Part of #3, mirrors #526.")
        p = self.run_ad("a third call")
        self.assertEqual(p.returncode, 1)
        self.assertIn("cannot read issue #526 in o/r with gh (bare #n in the body of https://github.com/o/r/pull/7; "
                      "if it names another repo, write owner/repo#526)", p.stderr)

    CLAIMS = ["Solace chose the scale", "the human ruled the scale", "the user ruled the scale", "scale set per the user",
              "scale kept on the user's order", "the user asked for the scale", "scale kept as ordered",
              "scale kept, ruled by the user", "the owner chose the scale", "per the owner, the scale stays",
              "the owner decided the scale", "THE USER DECIDED the scale", "the user has ordered the scale",
              "scale is the user's choice", "scale kept on the user\u2019s order", "Ruling (the user): the scale stays",
              "the user explicitly chose the scale", "the user said to keep the scale", "the human chose it",
              "ids ordered by the user in review", "keys picked by the user, then kept", "per the user: id stays",
              "scale kept, requested by the user's order", "per the user's request",
              "per the user's preference", "approved by the user's reply"]

    def test_provenance_claims_are_refused_and_write_nothing(self):
        self.pr()
        for call in self.CLAIMS:
            with self.subTest(call=call):
                p = self.run_ad(call)
                self.assertEqual(p.returncode, 1, p.stderr)
                self.assertIn("--said <url>", p.stderr)
        for extra in (["--undo", "revert; the user asked for it"], ["--link", "per the user"]):
            with self.subTest(extra=extra):
                self.assertEqual(self.run_ad(*extra, "scale stays").returncode, 1)
        self.no_decisions_branch()

    def test_ordinary_pencil_calls_are_unaffected(self):
        self.pr()
        for call in ["Points on the brief are 1 2 3 5 8 13", "Sorted the user table by name",
                     "Order of the steps follows the ordered list in the doc", "Rows are ordered by time",
                     "The user's session ends with a wrap-up", "The user-facing text says Retry",
                     "Kept the default; the user decides at merge", "the user wants X at merge",
                     "Rows are ordered by the user id", "Columns are picked by the user agent",
                     "Labels are picked by the human-readable name", "Rows sorted per the owner field",
                     "Tokens are requested by the user's session"]:
            with self.subTest(call=call):
                self.assertEqual(self.run_ad(call).returncode, 0)


if __name__ == "__main__":
    unittest.main()
