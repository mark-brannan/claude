#!/usr/bin/env python3
# Tests for pr-head-line.py. Run: python3 hooks/pr-head-line.test.py
#
# Cost per push: about a second, a step in CI's existing tool-tests job.
# Each case runs the hook as Claude Code does, a subprocess fed PostToolUse
# JSON on stdin, with a fake `gh` first on PATH that serves one PR and
# records the body it is asked to write.
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "pr-head-line.py"
LIVE = "c0ec689" + "0" * 33

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_GH_DIR"]
pr = json.load(open(os.path.join(d, "pr.json")))
a = sys.argv[1:]
open(os.path.join(d, "calls"), "a").write(os.getcwd() + " " + " ".join(a) + "\n")
if a[:2] == ["pr", "view"]:
    if pr["fail"]:
        sys.exit(pr["fail"])
    if a[2] not in (pr["branch"], pr["url"], "--json"):
        sys.exit(f'no pull requests found for branch "{a[2]}"')
    print(json.dumps({k: pr[k] for k in ("id", "number", "state", "body", "headRefOid", "url")}))
elif a == ["api", "graphql", "--input", "-"]:
    v = json.load(sys.stdin)["variables"]
    assert v["id"] == pr["id"]
    if pr["between"]:  # someone else's edit lands just before this write
        pr["body"] = pr["between"].pop(0)
    edits = [{"diff": v["body"]}, {"diff": None if pr["redacted"] else pr["body"]}]
    pr["body"] = v["body"]
    json.dump(pr, open(os.path.join(d, "pr.json"), "w"))
    open(os.path.join(d, "written"), "wb").write(v["body"].encode())
    print(json.dumps({"data": {"updatePullRequest": {"pullRequest": {"userContentEdits": {"nodes": edits}}}}}))
else:
    sys.exit(f"unexpected gh call: {a}")
"""


class PrHeadLineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name).resolve()
        self.home, self.bin, self.gh = root / "home", root / "bin", root / "gh"
        for p in (self.home, self.bin, self.gh):
            p.mkdir()
        (self.bin / "gh").write_text(FAKE_GH)
        (self.bin / "gh").chmod(0o755)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_", "GIT_"))}
        (self.home / "state" / ".git").mkdir(parents=True)  # a throwaway state repo, so the trace never lands in the machine's own
        self.env.update(HOME=str(self.home), FAKE_GH_DIR=str(self.gh), CLAUDE_STATE_REPO=str(self.home / "state"),
                        PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                        GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
        subprocess.run(["git", "init", "-q", "-b", "feature"], cwd=self.repo, env=self.env, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                        "--allow-empty", "-m", "x"], cwd=self.repo, env=self.env, check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, body, command="git push origin feature", branch="feature", state="OPEN", cwd=None,
                 tool="Bash", args=None, fail="", between=(), redacted=False, owner="mark-brannan", response=None):
        (self.gh / "pr.json").write_text(json.dumps(
            {"branch": branch, "id": "PR_x", "between": between, "redacted": redacted, "number": 7, "state": state, "body": body, "headRefOid": LIVE,
             "fail": fail, "url": f"https://github.com/{owner}/r/pull/7"}))
        ev = {"tool_name": tool, "tool_input": args or {"command": command}, "cwd": str(cwd or self.repo),
              "session_id": "abcd1234-0000", "tool_response": response}
        self.out = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(ev), text=True,
                       env=self.env, capture_output=True, timeout=30).stdout
        w = self.gh / "written"
        return w.read_bytes().decode() if w.exists() else None

    def said(self):
        return json.loads(self.out)["hookSpecificOutput"]["additionalContext"] if self.out else ""

    def writes(self):
        return (self.gh / "calls").read_text().count(" api graphql ")

    def traces(self):
        """Everything the hook left under its throwaway home, where the trace goes."""
        return "\n".join(p.read_text(errors="replace") for p in self.home.rglob("*") if p.is_file())

    def test_a_stale_line_is_rewritten_to_the_live_head(self):
        body = "Nothing needed.\n\n<details>\n<summary>For agents</summary>\n\nHead: 6324f84\n\n</details>\n"
        self.assertEqual(self.run_hook(body), body.replace("6324f84", "c0ec689"))

    def test_a_current_line_makes_no_edit(self):
        self.assertIsNone(self.run_hook("x\n\nHead: c0ec689\n"))
        self.assertEqual(self.writes(), 0)

    def test_an_edit_made_between_read_and_write_is_kept(self):
        out = self.run_hook("old\n\nHead: 6324f84\n", between=["old, and a person's edit\n\nHead: 6324f84\n"])
        self.assertEqual(out, "old, and a person's edit\n\nHead: c0ec689\n")
        self.assertEqual(self.writes(), 2)

    def test_a_second_edit_in_between_is_traced_not_silent(self):
        self.run_hook("a\n\nHead: 6324f84\n", between=["b\n\nHead: 6324f84\n", "c\n\nHead: 6324f84\n"])
        self.assertEqual(self.writes(), 2)
        self.assertIn("edit history", self.traces())

    def test_a_quiet_body_is_written_once(self):
        self.run_hook("x\n\nHead: 6324f84\n")
        self.assertEqual(self.writes(), 1)

    def test_a_deleted_history_entry_never_empties_the_body(self):
        self.assertEqual(self.run_hook("x\n\nHead: 6324f84\n", redacted=True), "x\n\nHead: c0ec689\n")
        self.assertEqual(self.writes(), 1)

    def test_a_quoted_line_or_fold_is_left_alone(self):
        for quoted in ("```\nHead: 6324f84\n</details>\n```", "~~~text\nHead: 6324f84\n~~~"):
            with self.subTest(quoted):
                self.assertEqual(self.run_hook(f"Head: abc1234\n\n{quoted}\n"), f"Head: c0ec689\n\n{quoted}\n")
                self.assertEqual(self.run_hook(f"{quoted}\n"), f"{quoted}\n\nHead: c0ec689\n")

    def test_a_missing_line_goes_inside_the_fold(self):
        body = "x\n\n<details>\n<summary>s</summary>\n\n## Pencil: none\n\n</details>\n\nsign\n"
        out = self.run_hook(body)
        self.assertIn("## Pencil: none\n\nHead: c0ec689\n\n</details>", out)

    def test_a_missing_line_never_joins_the_text_before_the_fold_s_end(self):
        out = self.run_hook("<details>\n<summary>s</summary>\n\n## Pencil: none</details>\n")
        self.assertEqual(out, "<details>\n<summary>s</summary>\n\n## Pencil: none\n\nHead: c0ec689\n\n</details>\n")

    def test_a_missing_line_with_no_fold_goes_above_the_sign_off(self):
        sign = "\U0001f916 Generated with Claude Code\n"
        for above, want in (("x\n\n", "x\n\n"), ("x\n", "x\n\n"), ("x\r\n\r\n", "x\n\n"), ("", "")):
            with self.subTest(above):
                self.assertEqual(self.run_hook(above + sign), f"{want}Head: c0ec689\n\n{sign}")

    def test_the_refspec_destination_names_the_branch(self):
        out = self.run_hook("Head: 6324f84\n", command="git push --force-with-lease=other:abc origin HEAD:refs/heads/other",
                            branch="other")
        self.assertEqual(out, "Head: c0ec689\n")

    def test_a_bare_refspec_names_the_branch_not_the_checkout(self):
        for command in ("git push origin other", "git push origin +other 2>&1 | tail -3"):
            with self.subTest(command):
                (self.gh / "written").unlink(missing_ok=True)
                self.assertEqual(self.run_hook("Head: 6324f84\n", command=command, branch="other"),
                                 "Head: c0ec689\n")
        self.assertNotIn("pr view feature", (self.gh / "calls").read_text())

    def test_no_refspec_or_head_means_the_current_branch(self):
        for command in ("git push", "git push origin 2>&1", "git push -u origin HEAD"):
            with self.subTest(command):
                (self.gh / "written").unlink(missing_ok=True)
                self.assertEqual(self.run_hook("Head: 6324f84\n", command=command), "Head: c0ec689\n")

    def test_the_push_directory_is_followed_not_the_session_one(self):
        for command in ("cd repo && git push origin feature", "git -C repo push", "cd repo && git push"):
            with self.subTest(command):
                (self.gh / "written").unlink(missing_ok=True)
                (self.gh / "calls").unlink(missing_ok=True)
                out = self.run_hook("Head: 6324f84\n", command=command, cwd=self.repo.parent)
                self.assertEqual(out, "Head: c0ec689\n")
                for call in (self.gh / "calls").read_text().splitlines():
                    self.assertTrue(call.startswith(f"{self.repo} "), call)

    def test_a_push_directory_held_in_a_variable_is_followed(self):
        top = self.repo.parent
        for command in (f"D={top}; cd $D/repo && git push origin feature", f'D={top}\ngit -C "${{D}}/repo" push',
                        f"A={top}; D=$A/repo; cd $D && git push"):
            with self.subTest(command):
                (self.gh / "written").unlink(missing_ok=True)
                (self.gh / "calls").unlink(missing_ok=True)
                self.assertEqual(self.run_hook("Head: 6324f84\n", command=command, cwd=top), "Head: c0ec689\n")
                for call in (self.gh / "calls").read_text().splitlines():
                    self.assertTrue(call.startswith(f"{self.repo} "), call)

    def test_a_crlf_body_is_rewritten_in_place(self):
        body = "x\r\n\r\n<details>\r\n\r\nHead: 6324f84\r\n\r\n</details>\r\n"
        self.assertEqual(self.run_hook(body), body.replace("6324f84", "c0ec689"))

    def test_a_merged_pr_is_left_alone(self):
        self.assertIsNone(self.run_hook("Head: 6324f84\n", state="MERGED"))

    def test_a_command_with_no_push_never_calls_gh(self):
        self.run_hook("Head: 6324f84\n", command="git status")
        self.assertFalse((self.gh / "calls").exists())

    def test_a_branch_with_no_pr_makes_no_edit(self):
        self.assertIsNone(self.run_hook("Head: 6324f84\n", branch="someone-else"))
        self.assertEqual(self.writes(), 0)
        self.assertNotIn("no pull requests found", self.traces())

    def test_a_failing_gh_is_traced(self):
        self.assertIsNone(self.run_hook("Head: 6324f84\n", fail="HTTP 403: API rate limit exceeded"))
        self.assertIn("API rate limit exceeded", self.traces())

    def test_a_repo_not_on_github_is_no_error(self):
        for msg in ("no git remotes found", "none of the git remotes configured for this repository point to"
                    " a known GitHub host."):
            with self.subTest(msg):
                self.assertIsNone(self.run_hook("Head: 6324f84\n", fail=msg))
                self.assertNotIn("git remotes", self.traces())

    def test_an_mcp_push_names_its_own_repo_and_branch(self):
        for name in ("push_files", "create_or_update_file", "delete_file"):
            with self.subTest(name):
                (self.gh / "written").unlink(missing_ok=True)
                (self.gh / "calls").unlink(missing_ok=True)
                out = self.run_hook("Head: 6324f84\n", branch="other", tool=f"mcp__github-pat__{name}",
                                    args={"owner": "o", "repo": "r", "branch": "other"})
                self.assertEqual(out, "Head: c0ec689\n")
                self.assertIn(" pr view other -R o/r ", (self.gh / "calls").read_text())

    def test_a_create_reports_what_the_body_lacks(self):
        url = "https://github.com/mark-brannan/r/pull/7"
        self.run_hook("## Why\n\nbecause\n", command="gh pr create --title t --body-file /tmp/b.md",
                      response={"stdout": url + "\n"})
        self.assertIn("does not say what is needed", self.said())
        self.assertIn("no `## Pencil:` list", self.said())
        self.assertIn(f"pr view {url} ", (self.gh / "calls").read_text())
        row, = [json.loads(ln) for f in (self.home / "state").rglob("metrics/wording/**/*.jsonl")
                for ln in f.read_text().splitlines()]
        self.assertEqual((row["kind"], row["ref"], row["after"]), ("pr", url, "## Why"))
        self.assertEqual([m["rule"] for m in row["matches"]], ["FirstLineSilent", "NoPencilList"])

    def test_a_push_repeats_no_report(self):
        self.run_hook("## Why\n\nHead: c0ec689\n")
        self.assertEqual(self.out, "")

    def test_an_edit_reports_only_when_it_sets_the_body(self):
        for command in ("gh pr edit --body x", "gh pr edit --body-file=/tmp/b.md", "gh pr edit -F /tmp/b.md"):
            with self.subTest(command):
                self.run_hook("x\n", command=command)
                self.assertIn("PR body check", self.said())
        (self.gh / "calls").unlink()
        self.run_hook("x\n", command="gh pr edit 7 --add-reviewer someone")
        self.assertFalse((self.gh / "calls").exists())

    def test_an_edit_named_by_a_variable_is_found_by_the_url_it_printed(self):
        url = "https://github.com/mark-brannan/r/pull/7"
        for command in ('gh pr edit 7 -R "$R" --body x', "gh pr edit $n -R mark-brannan/$r --body x"):
            with self.subTest(command):
                self.run_hook("x\n", command=command, response={"stdout": url + "\n"})
                self.assertIn("PR body check", self.said())
                self.assertIn(f"pr view {url} --json", (self.gh / "calls").read_text())
                (self.gh / "calls").unlink()
                self.run_hook("x\n", command=command, response={"stdout": ""})
                self.assertFalse((self.gh / "calls").exists())

    def test_a_whole_body_says_nothing(self):
        body = "Nothing needed.\n\n<details>\n\n## Pencil: none\n\n</details>\n"
        self.run_hook(body, command="gh pr edit --body x")
        self.assertEqual(self.out, "")

    def test_another_owner_s_pr_is_not_checked(self):
        self.run_hook("## Why\n", owner="someone-else", command="gh pr edit --body x")
        self.assertEqual(self.out, "")

    def test_a_create_that_printed_no_url_is_not_checked(self):
        self.run_hook("## Why\n", command="gh pr create --web", response={"stdout": ""})
        self.assertFalse((self.gh / "calls").exists())

    def test_the_settings_matcher_runs_the_hook_on_every_push_tool(self):
        entries = json.loads((HOOK.parent.parent / "settings.json").read_text())["hooks"]["PostToolUse"]
        mine = [e["matcher"] for e in entries if any(HOOK.name in h["command"] for h in e["hooks"])]
        self.assertEqual(len(mine), 1)
        for tool in ("Bash", "mcp__github__push_files", "mcp__github-pat__create_or_update_file",
                     "mcp__github__delete_file"):
            self.assertRegex(tool, f"^({mine[0]})$")


if __name__ == "__main__":
    unittest.main()
