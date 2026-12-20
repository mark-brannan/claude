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
open(os.path.join(d, "calls"), "a").write(" ".join(a) + "\n")
if a[:2] == ["pr", "view"]:
    if a[2] != pr["branch"]:
        sys.exit(1)
    print(json.dumps({k: pr[k] for k in ("number", "state", "body", "headRefOid")}))
elif a[:2] == ["pr", "edit"]:
    open(os.path.join(d, "written"), "w").write(sys.stdin.read())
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
        self.env.update(HOME=str(self.home), FAKE_GH_DIR=str(self.gh),
                        PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                        GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
        subprocess.run(["git", "init", "-q", "-b", "feature"], cwd=self.repo, env=self.env, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                        "--allow-empty", "-m", "x"], cwd=self.repo, env=self.env, check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, body, command="git push origin feature", branch="feature", state="OPEN"):
        (self.gh / "pr.json").write_text(json.dumps(
            {"branch": branch, "number": 7, "state": state, "body": body, "headRefOid": LIVE}))
        ev = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.repo)}
        subprocess.run([sys.executable, str(HOOK)], input=json.dumps(ev), text=True,
                       env=self.env, capture_output=True, timeout=30)
        w = self.gh / "written"
        return w.read_text() if w.exists() else None

    def test_a_stale_line_is_rewritten_to_the_live_head(self):
        body = "Nothing needed.\n\n<details>\n<summary>For agents</summary>\n\nHead: 6324f84\n\n</details>\n"
        self.assertEqual(self.run_hook(body), body.replace("6324f84", "c0ec689"))

    def test_a_current_line_makes_no_edit(self):
        self.assertIsNone(self.run_hook("x\n\nHead: c0ec689\n"))
        self.assertNotIn("pr edit", (self.gh / "calls").read_text())

    def test_a_missing_line_goes_inside_the_fold(self):
        body = "x\n\n<details>\n<summary>s</summary>\n\n## Pencil: none\n\n</details>\n\nsign\n"
        out = self.run_hook(body)
        self.assertIn("## Pencil: none\n\nHead: c0ec689\n\n</details>", out)

    def test_a_missing_line_with_no_fold_goes_above_the_sign_off(self):
        out = self.run_hook("x\n\n\U0001f916 Generated with Claude Code\n")
        self.assertLess(out.index("Head: c0ec689"), out.index("Generated with"))

    def test_the_refspec_destination_names_the_branch(self):
        out = self.run_hook("Head: 6324f84\n", command="git push --force-with-lease=other:abc origin HEAD:refs/heads/other",
                            branch="other")
        self.assertEqual(out, "Head: c0ec689\n")

    def test_a_merged_pr_is_left_alone(self):
        self.assertIsNone(self.run_hook("Head: 6324f84\n", state="MERGED"))

    def test_a_command_with_no_push_never_calls_gh(self):
        self.run_hook("Head: 6324f84\n", command="git status")
        self.assertFalse((self.gh / "calls").exists())

    def test_a_branch_with_no_pr_makes_no_edit(self):
        self.assertIsNone(self.run_hook("Head: 6324f84\n", branch="someone-else"))


if __name__ == "__main__":
    unittest.main()
