#!/usr/bin/env python3
"""Tests for pr-ownership-context.py. Run: python3 hooks/pr-ownership-context.test.py

What matters: it fires on calls that do PR work and nothing else, never on a
read, exactly once per agent, emits valid JSON whatever the rules file contains, records the
checkout each agent's call worked in, in that agent's own record, for the gate
at its finish, and says so
out loud when the rules file or the heading is missing instead of going quiet.

The hook reads commands through the languette plugin's scanner: the user-scope
install this machine's installed_plugins.json records (ci.yml clones languette
and records it). The scratch HOME's installed_plugins.json points there.

Cost per push: about 130 hook runs of ~100 ms each, a few seconds.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "pr-ownership-context.py"

REAL_PLUGINS = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "plugins" / "installed_plugins.json"


def real_languette():
    try:
        for key, installs in json.loads(REAL_PLUGINS.read_text())["plugins"].items():
            if key.startswith("languette@"):
                for i in installs:
                    if i.get("scope") == "user":
                        return i["installPath"]
    except (OSError, ValueError, KeyError):
        pass
    return ""


ROOT = real_languette()
RULES = (
    "# Code\n\n## Git\n\n- git stuff, not wanted\n\n"
    "## PR ownership: never red\n\n"
    '- **Green before it is handed over.** Quoted "text", a `backtick`, a\ttab and a \\backslash.\n'
    '- **"Resolve conversation" is mine to do.**\n\n'
    "### A board-only PR merges itself\n\nSub-heading stays inside the section.\n"
    "CRLF\r\n\fformfeed\n"  # real control bytes, before the next ## heading
    "\n## Provisional until decided\n\n- must not be injected\n"
)


def bash(sid, cmd, **extra):
    return {"session_id": sid, "tool_name": "Bash", "tool_input": {"command": cmd}, **extra}


def mcp(sid, tool, tool_input=None):
    return {"session_id": sid, "tool_name": tool, "tool_input": tool_input or {}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.home, self.tmpdir = root / "home", root / "tmp"
        for d in (self.home / ".claude/rules", self.home / ".claude/plugins", self.tmpdir):
            d.mkdir(parents=True)
        self.rules = self.home / ".claude/rules/code.md"
        self.rules.write_bytes(RULES.encode())
        self.plugins = self.home / ".claude/plugins/installed_plugins.json"
        self.plugin_at(ROOT)
        self.env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
        self.env.update(HOME=str(self.home), TMPDIR=str(self.tmpdir))

    def plugin_at(self, path):
        self.plugins.write_text(json.dumps(
            {"version": 2, "plugins": {"languette@languette": [{"scope": "user", "installPath": str(path)}]}}))

    def run_hook(self, payload):
        """The hook's stdout for a payload (a dict, or raw text); stderr must be empty."""
        data = payload if isinstance(payload, str) else json.dumps(payload)
        r = subprocess.run([sys.executable, str(HOOK)], input=data, capture_output=True, text=True, env=self.env)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout

    def context(self, payload):
        """The injected text, or None when the hook was silent."""
        out = self.run_hook(payload)
        if not out:
            return None
        return json.loads(out)["hookSpecificOutput"]["additionalContext"]

    def inject(self, payload, desc=""):
        text = self.context(payload)
        self.assertIsNotNone(text, f"want inject: {desc}")
        return text

    def silent(self, payload, desc=""):
        self.assertIsNone(self.context(payload), f"want silent: {desc}")

    def record(self, sid, agent=None):
        p = self.tmpdir / (f"claude-pr-threads.{sid}" + (f".{agent}" if agent else ""))
        return p.read_text().splitlines() if p.exists() else []


def setUpModule():
    r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "languette", "__main__.py"), "scan"],
                       input="x", capture_output=True, text=True) if ROOT else None
    if not r or r.returncode:
        raise SystemExit(f"FAIL: no languette with `scan` at '{ROOT}' (install the languette plugin)")


class ScannerStart(Base):
    def test_only_a_command_that_could_match_starts_the_scanner(self):
        fake = self.home / "fake"
        (fake / "languette").mkdir(parents=True)
        (fake / "languette/__main__.py").write_text(
            f"open({str(self.home / 'started')!r}, 'w').close()\nprint('{{\"segments\": []}}')\n")
        self.plugin_at(fake)
        for cmd, starts in (("ls -la", False), ("python3 x.py | sort", False), ("git status", True),
                            ("g''h pr merge 5", True), ("$'\\x67h' pr merge 5", True), ("g\\h pr merge 5", True), ("g\\\nh pr merge 5", True),
                            ("# note\\\ngh pr merge 5", True), ("bash -c $'ls\\ngh pr merge 5'", True)):
            with self.subTest(cmd=cmd):
                (self.home / "started").unlink(missing_ok=True)
                self.silent(bash("s1", cmd))
                self.assertEqual((self.home / "started").exists(), starts)


class Fires(Base):
    def test_output_shape_and_section(self):
        out = json.loads(self.run_hook(bash("s1", "gh pr comment 12 --body ok")))
        h = out["hookSpecificOutput"]
        self.assertEqual((h["hookEventName"], h["permissionDecision"]), ("PreToolUse", "allow"))
        text = h["additionalContext"]
        self.assertIn("\n## PR ownership", "\n" + text)
        self.assertIn('Quoted "text", a `backtick`, a\ttab and a \\backslash', text)
        self.assertIn("\n### A board-only PR", text)  # a sub-heading stays in the section
        self.assertIn("\nCRLF\r\n", text)  # a CR survives, as JSON
        self.assertIn("formfeed", text)
        self.assertNotIn("must not be injected", text)  # the next ## section
        self.assertNotIn("git stuff", text)  # the earlier section
        self.assertIn("injected once per agent by pr-ownership-context.py", text)

    def test_fires_on(self):
        cases = [
            ("graphql mutation", "gh api graphql -f query='mutation($id:ID!){resolveReviewThread(input:{threadId:$id}){thread{id}}}'"),
            ("graphql mutation on a new line", "gh api graphql -f query='\n  mutation {x}'"),
            ("graphql query from a file", "gh api graphql -F query=@q.graphql"),
            ("graphql query in a variable", 'gh api graphql -f query="$q"'),
            ("graphql request from a file", "gh api graphql --input q.json"),
            ("gh api pulls, a field", "gh api repos/o/r/pulls/4/comments -f body=ok"),
            ("gh api pulls, a joined field", "gh api repos/o/r/pulls/4/comments -fbody=ok"),
            ("gh api pulls, -X", "gh api -X PATCH repos/o/r/pulls/4"),
            ("gh api pulls, -X joined", "gh api -XPUT repos/o/r/pulls/4/merge"),
            ("gh api pulls, --method=", "gh api --method=DELETE repos/o/r/pulls/comments/4"),
            ("gh pr after &&", "git fetch && gh pr edit 4 --title t"),
            ("a read, then work", "gh pr view 4 && gh pr merge 4"),
            ("gh pr checkout", "gh pr checkout 4"),
            ("a gh pr verb not known here", "gh pr frobnicate 4"),
            ("gh pr -R before the verb", "gh pr -R o/r comment 4 --body ok"),
            ("gh-agent pr comment", "gh-agent pr comment 12 --body ok"),
            ("gh-agent api graphql", "~/.claude/bin/gh-agent api graphql -f query='mutation{x}'"),
            ("gh-resolve-thread", "gh-resolve-thread PRRT_abc"),
            ("mergify queue add", "mergify queue add"),
            ("mergify merge", "mergify merge 12"),
            ("git push", "git push origin HEAD"),
            ("git push -u after &&", "git fetch origin && git push -u origin HEAD"),
            ("yadm push", "yadm push"),
            ("mergify after pipe", "echo x | mergify queue add"),
            ("gh pr inside sh -c", "sh -c 'gh pr close 5 -R o/r'"),
            ("real call beside prose", "cat <<EOF\ngh pr view 9 -R x/y\nEOF\ngh pr comment 7 -R o/r --body ok"),
        ]
        for i, (desc, cmd) in enumerate(cases):
            with self.subTest(desc):
                self.inject(bash(f"f{i}", cmd), desc)

    def test_fires_on_mcp(self):
        self.inject(mcp("m1", "mcp__plugin_github_github__pull_request_review_write"), "review_write")
        self.inject(mcp("m2", "mcp__github__create_pending_pull_request_review"), "review tool")


class Reads(Base):
    """A read is recorded for the gate and never carries the text, nor uses it up."""

    def test_silent_on_a_read_then_fires_on_work(self):
        cases = [
            ("gh pr view", "gh pr view 12 --comments"),
            ("gh pr list", "gh pr list"),
            ("gh pr diff", "gh pr diff 12"),
            ("gh pr checks", "gh pr checks 12 --watch"),
            ("gh pr status", "gh pr status"),
            ("gh pr -R before the verb", "gh pr -R o/r view 12"),
            ("gh-agent pr view", "~/.claude/bin/gh-agent pr view 12"),
            ("two reads", "gh pr view 1; gh pr view 2 | head"),
            ("gh api pulls", "gh api repos/o/r/pulls/4/comments --paginate"),
            ("gh api pulls, GET with a field", "gh api -X GET repos/o/r/pulls -f state=open"),
            ("graphql query", "gh api graphql -f query='{repository{pullRequest{reviewThreads}}}' -F n=4"),
            ("graphql named query", "gh api graphql -f query='query($n:Int!){x}' -F n=4"),
            ("mergify queue status", "mergify queue status"),
            ("gh pr --help", "gh pr --help"),
            ("gh pr verb --help", "gh pr merge --help"),
            ("mergify queue --help", "mergify queue --help | head"),
            ("mergify queue show", "mergify queue show 4"),
        ]
        for i, (desc, cmd) in enumerate(cases):
            with self.subTest(desc):
                self.silent(bash(f"r{i}", cmd, cwd="/w"), desc)
                self.assertIn("cwd\t/w", self.record(f"r{i}"))
        self.inject(bash("r0", "gh pr comment 12 --body ok"), "work after a read")

    def test_silent_on_an_mcp_read(self):
        for tool in ("pull_request_read", "list_pull_requests", "search_pull_requests", "get_pull_request_reviews"):
            with self.subTest(tool):
                self.silent(mcp("r20", f"mcp__github-pat__{tool}"), tool)
        self.inject(mcp("r20", "mcp__github-pat__update_pull_request"), "work after a read")

    def test_silent_on_a_read_without_the_scanner(self):
        self.plugins.unlink()
        self.silent(bash("r30", "gh pr view 5 && gh pr checks 5"), "raw reads")
        self.silent(bash("r30", "gh api graphql -f query='{x}'"), "raw query")
        self.inject(bash("r30", "gh pr view 5\ngit push"), "raw read, then work")
        self.inject(bash("r31", "gh api graphql -f query='\nmutation{x}'"), "raw mutation")


class Silent(Base):
    def test_silent_on(self):
        cases = [
            ("gh issue", "gh issue view 3"),
            ("git status", "git status"),
            ("git commit msg names git push", 'git commit -m "fix: say why git push is blocked"'),
            ("heredoc names git push", "cat > note.md <<EOF\nrun git push origin HEAD\nEOF"),
            ("echo git push", "echo git push"),
            ("gh api unrelated", "gh api user"),
            ("gh-agent auth", "gh-agent auth token"),
            ("word ending in gh", "high pr"),
            ("mergify config command", "mergify config validate"),
            ("mergify events command", "mergify events list"),
            ("word containing mergify", "echo unmergifyable"),
            ("mergify named, not run (echo)", "echo mergify merge"),
            ("mergify named, not run (comment)", "true # mergify merge"),
            ("gh pr in a heredoc body", "cat > card.md <<EOF\nrun gh pr view 5 -R o/r first\nEOF"),
            ("gh pr in a commit message", 'git commit -m "fix the gh pr view 5 -R o/r call"'),
            ("gh pr echoed", "echo gh pr view 5"),
        ]
        for i, (desc, cmd) in enumerate(cases):
            with self.subTest(desc):
                self.silent(bash(f"q{i}", cmd), desc)
        # Prose names a command without running it: no record either.
        self.assertEqual([self.record(f"q{i}") for i in (13, 14, 15)], [[], [], []])

    def test_silent_on_tools(self):
        self.silent(mcp("t1", "mcp__github__search_repositories"), "MCP non-PR github")
        self.silent(mcp("t2", "mcp__Trello__pull_request_read"), "MCP other server")
        self.silent({"session_id": "t3", "tool_name": "Read", "tool_input": {"file_path": "gh pr"}}, "other tool")
        self.silent("", "empty payload")
        self.silent("not json", "malformed payload")
        self.silent({"session_id": "t4"}, "no tool name")


class Records(Base):
    def test_each_call_records_its_checkout(self):
        cases = [
            ("gh pr view", "gh pr view 25 -R o/r --comments"),
            ("gh-agent pr view", "gh-agent pr view 25 -R o/r"),
            ("gh pr comment", "gh pr comment 25 -R o/r --body hi"),
            ("gh pr create", "gh pr create --fill"),
            ("gh pr checkout", "gh pr checkout 25"),
            ("gh api pulls", "gh api repos/o/r/pulls/25/comments"),
            ("gh-resolve-thread", "gh-resolve-thread PRRT_abc"),
            ("git push", "git push -u origin HEAD"),
        ]
        for i, (desc, cmd) in enumerate(cases):
            with self.subTest(desc):
                self.run_hook(bash(f"c{i}", cmd, cwd="/w"))
                self.assertEqual(self.record(f"c{i}"), ["cwd\t/w"])

    def test_git_push_records_the_dir_it_pushed_from(self):
        w = Path(self.tmp.name) / "w"
        for d in ("wt/b2", "sub", "a/b", "wt/a b", "b"):
            (w / d).mkdir(parents=True, exist_ok=True)
        (self.home / "wt").mkdir()
        cases = [
            ("-C absolute", f"git -C {w}/wt/b2 push -u origin HEAD", [f"cwd\t{w}/wt/b2"]),
            ("-C relative to cwd", "git -C sub push", [f"cwd\t{w}/sub"]),
            ("-C twice, each relative to the last", "git -C a -C b push", [f"cwd\t{w}/a/b"]),
            ("-C quoted with a space", f'git -C "{w}/wt/a b" push', [f"cwd\t{w}/wt/a b"]),
            ("-C ~ is the home dir", "git -C ~/wt push", [f"cwd\t{self.home}/wt"]),
            ("-c is not -C", "git -c push.default=current push", [f"cwd\t{w}"]),
            ("two pushes, two dirs", f"git -C {w}/a push; git -C {w}/b push", [f"cwd\t{w}/a", f"cwd\t{w}/b"]),
            ("a repeat is one line", f"git -C {w}/a push; git -C {w}/a push --tags", [f"cwd\t{w}/a"]),
            # The scanner sees the word, not the shell's value: over-match on the cwd, never silence.
            ("-C an unexpanded variable", 'git -C "$wt" push', [f"cwd\t{w}"]),
            ("-C a dir that is not there", "git -C /nowhere push", [f"cwd\t{w}"]),
        ]
        for i, (desc, cmd, want) in enumerate(cases):
            with self.subTest(desc):
                self.inject(bash(f"g{i}", cmd, cwd=str(w)))
                self.assertEqual(self.record(f"g{i}"), want)

    def test_git_without_push_is_silent(self):
        self.silent(bash("g9", "git -C /wt/b2 log --oneline", cwd="/w"))
        self.silent(bash("g10", 'git -C /wt commit -m "then push"', cwd="/w"))
        self.assertEqual(self.record("g9") + self.record("g10"), [])

    def test_naming_a_pr_is_not_ownership(self):
        # No checkout to record: the call names a PR and holds nothing.
        self.inject(bash("n1", "gh pr comment 7 -R o/r --body ok"))
        self.silent(bash("n2", "gh pr list"))
        self.assertEqual(self.record("n1") + self.record("n2"), [])

    def test_mcp_records_nothing(self):
        self.inject(mcp("m3", "mcp__github__merge_pull_request", {"owner": "o", "repo": "r", "pullNumber": 10}))
        self.assertEqual(list(self.tmpdir.glob("claude-pr-threads.*")), [])

    def test_one_record_per_agent(self):
        # Real-shaped PreToolUse payloads: a sub-agent's carries agent_id and
        # agent_type beside the parent's session_id; cwd is its own worktree
        # when the Agent tool made one, else the parent's checkout.
        sid = "a4ab7805-1111-2222-3333-444455556666"
        aid = "a5a60ec458a120a81"
        common = {"hook_event_name": "PreToolUse", "permission_mode": "auto",
                  "transcript_path": f"/home/u/.claude/projects/-home-u-claude/{sid}.jsonl"}
        sub = {**common, "agent_id": aid, "agent_type": "general-purpose", "tool_use_id": "toolu_sub"}
        wt = f"/home/u/claude/.claude/worktrees/agent-{aid}"
        for cmd in ("gh pr view 188 -R mark-brannan/claude", "gh-resolve-thread PRRT_abc"):
            self.run_hook(bash(sid, cmd, cwd=wt, **sub))
        self.run_hook(bash(sid, "git push", cwd="/home/u/claude", tool_use_id="toolu_main", **common))
        self.assertEqual(self.record(sid, aid), [f"cwd\t{wt}"] * 2)
        self.assertEqual(self.record(sid), ["cwd\t/home/u/claude"])

    def test_sub_agent_in_the_parents_checkout_owns_only_what_it_pushes(self):
        # An Explore or review sub-agent shares the parent's cwd: reading the
        # parent's PR from there is not holding it.
        parent = Path(self.tmp.name) / "parent"
        own = Path(self.tmp.name) / "wt"
        own.mkdir()
        sub = {"agent_id": "b1", "agent_type": "Explore"}
        for cmd in ("gh pr diff 498", "gh pr view 498 --comments", "gh-resolve-thread PRRT_x",
                    "mergify queue add", "git -C /nowhere/b2 log"):
            self.run_hook(bash("sp", cmd, cwd=str(parent), **sub))
        self.assertEqual(self.record("sp", "b1"), [])
        # An unexpanded "$wt" is no dir to see; falling back to the parent's checkout would gate on its PR.
        self.run_hook(bash("sp", 'git -C "$wt" push', cwd=str(parent), **sub))
        self.assertEqual(self.record("sp", "b1"), [])
        self.run_hook(bash("sp", f"git -C {own} push", cwd=str(parent), **sub))
        self.run_hook(bash("sp", "git push", cwd=str(parent), **sub))
        self.assertEqual(self.record("sp", "b1"), [f"cwd\t{own}", f"cwd\t{parent}"])
        self.assertEqual(self.record("sp"), [])  # and nothing lands on the parent

    def test_ids_become_safe_file_names(self):
        self.inject(bash("a/b c", "git push", cwd="/w", agent_id="x/../y"))
        self.assertEqual(self.record("a_b_c", "x____y"), ["cwd\t/w"])


class NoScanner(Base):
    """No scanner: the raw command, over-matched, never silence."""

    def check(self, sid, cmd):
        self.inject(bash(sid, cmd), cmd)

    def test_no_plugin_file(self):
        self.plugins.unlink()
        self.check("nf1", "echo gh pr close 5")  # over-matches
        self.check("nf7", "~/.claude/bin/gh-agent pr close 5")
        wt = Path(self.tmp.name)
        self.inject(bash("nf2", f"echo x; git -C {wt} push", cwd="/w"))
        self.assertEqual(self.record("nf2"), [f"cwd\t{wt}", "cwd\t/w"])  # the pushed dir, and cwd (over-match)

    def test_gone_install_path(self):
        self.plugin_at(Path(self.tmp.name) / "nowhere")
        self.check("nf3", "echo gh pr close 5")

    def test_plugin_without_scan(self):
        old = Path(self.tmp.name) / "old"
        (old / "languette").mkdir(parents=True)
        (old / "languette/__main__.py").write_text("import sys\nsys.exit(2)\n")
        self.plugin_at(old)
        self.check("nf4", "echo gh pr close 5")

    def test_only_project_scope_install(self):
        self.plugins.write_text(json.dumps({"version": 2, "plugins": {
            "languette@languette": [{"scope": "project", "installPath": str(ROOT)}]}}))
        self.check("nf5", "echo gh pr close 5")

    def test_config_dir_is_honoured(self):
        cfg = Path(self.tmp.name) / "cfg"
        (cfg / "plugins").mkdir(parents=True)
        self.plugins.rename(cfg / "plugins/installed_plugins.json")
        self.env["CLAUDE_CONFIG_DIR"] = str(cfg)
        self.silent(bash("nf6", "echo gh pr close 5"), "scanner found through CLAUDE_CONFIG_DIR")


class OncePerAgent(Base):
    def test_once_per_session(self):
        self.inject(bash("s8", "gh pr ready"))
        self.silent(bash("s8", "gh pr merge"))
        self.inject(bash("s9", "gh pr ready"))

    def test_sub_agent_gets_the_text_once_after_its_parent_did(self):
        self.inject(bash("s20", "gh pr ready"))
        self.inject(bash("s20", "gh pr ready", agent_id="a1", agent_type="Explore"))
        self.silent(bash("s20", "gh pr merge", agent_id="a1", agent_type="Explore"))
        self.inject(bash("s20", "gh pr ready", agent_id="a2", agent_type="Explore"))
        self.silent(bash("s20", "gh pr merge"))

    def test_the_record_keeps_growing_after_the_text_stops(self):
        self.inject(bash("s12", "gh pr ready 1 -R o/r", cwd="/a"))
        self.silent(bash("s12", "git push", cwd="/b"))
        self.assertEqual(self.record("s12"), ["cwd\t/a", "cwd\t/b"])

    def test_no_session_id_always_fires(self):
        self.silent({"tool_name": "Bash", "tool_input": {"command": "gh pr list"}})
        payload = {"tool_name": "Bash", "tool_input": {"command": "gh pr ready"}}
        self.inject(payload)
        self.inject(payload)
        self.assertEqual(list(self.tmpdir.iterdir()), [])  # no record, no marker


class FailureIsLoud(Base):
    def test_heading_missing(self):
        self.rules.write_text(RULES.replace("## PR ownership", "## Something else"))
        self.assertIn("no '## PR ownership' heading", self.inject(bash("s10", "gh pr ready")))

    def test_file_missing(self):
        self.rules.unlink()
        self.assertIn("code.md is missing", self.inject(bash("s11", "gh pr ready")))

    def test_section_at_end_of_file(self):
        self.rules.write_text("## PR ownership\n- last\n\n\n")
        self.assertTrue(self.inject(bash("s13", "gh pr ready")).endswith("\n\n## PR ownership\n- last"))

    def test_unwritable_tmp_still_injects(self):
        self.env["TMPDIR"] = str(self.tmpdir / "gone")
        self.assertIn("## PR ownership", self.inject(bash("s14", "gh pr ready 1 -R o/r")))

    def test_invalid_utf8_in_rules_is_still_valid_json(self):
        self.rules.write_bytes(b"## PR ownership\n- bad \xff byte\n")
        self.assertIn("bad \ufffd byte", self.inject(bash("s15", "gh pr ready")))


class CrashIsTraced(Base):
    def test_a_crash_is_traced_not_sent_to_stderr(self):
        state = Path(self.tmp.name) / "state"
        (state / ".git").mkdir(parents=True)
        self.env["CLAUDE_STATE_REPO"] = str(state)
        self.rules.chmod(0)
        self.addCleanup(self.rules.chmod, 0o644)
        self.assertEqual(self.run_hook(bash("ab2", "gh pr ready")), "")
        (path,) = state.glob("state/global/metrics/hook-errors/ab/ab2.jsonl")
        row = json.loads(path.read_text())
        self.assertEqual((row["hook"], row["event"], row["stage"]), ("pr-ownership-context", "PreToolUse", "main"))
        self.assertIn("PermissionError", row["error"])


if __name__ == "__main__":
    unittest.main()
