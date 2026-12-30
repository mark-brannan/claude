#!/usr/bin/env python3
# Tests for clone-sync.py. Run: python3 hooks/clone-sync.test.py
#
# Cost per push: a few seconds, a step in CI's existing tool-tests job. Each
# case builds a bare remote, the user's top-level clone and an agent's second
# clone that pushes to main, then fires the hook and reads the top clone back.
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "clone-sync.py"
GITENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
          "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(cwd, *args, check=True):
    return subprocess.run(["git", "-C", str(cwd), *args], check=check, capture_output=True,
                          text=True, env=GITENV)


class CloneSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name).resolve()
        self.remote, self.top, self.agent = root / "r.git", root / "top", root / "agent"
        git(root, "init", "-q", "--bare", "-b", "main", str(self.remote))
        git(root, "clone", "-q", str(self.remote), str(self.top))
        self.write(self.top, "a.txt", "a\n")
        self.write(self.top, "b.txt", "b\n")
        git(self.top, "add", "a.txt", "b.txt")
        git(self.top, "commit", "-qm", "base")
        git(self.top, "push", "-q", "origin", "main")
        git(self.top, "remote", "set-head", "origin", "main")
        git(root, "clone", "-q", str(self.remote), str(self.agent))
        self.cfg = root / "config.json"
        (root / "state" / ".git").mkdir(parents=True)  # traces land here, not in the real state repo
        self.policy("keep")

    def tearDown(self):
        self.tmp.cleanup()

    def policy(self, p):
        self.cfg.write_text(json.dumps({"clone_sync": {"clones": {str(self.top): p}}}))

    def write(self, repo, name, text):
        (repo / name).write_text(text)

    def land(self, name="a.txt", text="upstream\n"):
        """The agent changes name and pushes it to main."""
        self.write(self.agent, name, text)
        git(self.agent, "commit", "-qam", f"change {name}")
        git(self.agent, "push", "-q", "origin", "main")

    def fire(self, event="PostToolUse", cwd=None, command="git push origin HEAD:main", **extra):
        ev = {"hook_event_name": event, "cwd": str(cwd or self.top), "tool_name": "Bash",
              "tool_input": {"command": command}, **extra}
        p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(ev), text=True,
                           capture_output=True, env={**GITENV, "CLONE_SYNC_CONFIG": str(self.cfg),
                                                 "CLAUDE_STATE_REPO": str(Path(self.tmp.name) / "state")})
        return json.loads(p.stdout) if p.stdout.strip() else None

    def head(self, repo):
        return git(repo, "rev-parse", "HEAD").stdout.strip()

    def clean_state(self):
        """No rebase or merge left half-done in the top clone."""
        gd = Path(git(self.top, "rev-parse", "--absolute-git-dir").stdout.strip())
        return not any((gd / m).exists() for m in ("rebase-merge", "rebase-apply", "MERGE_HEAD"))

    def test_clean_clone_fast_forwards_after_a_push(self):
        self.land()
        out = self.fire()
        self.assertEqual(self.head(self.top), self.head(self.agent))
        self.assertIn("fast-forward", out["systemMessage"])

    def test_merge_from_a_worktree_of_the_clone_syncs_it(self):
        wt = Path(self.tmp.name) / "wt"
        git(self.top, "worktree", "add", "-q", "-b", "feature", str(wt))
        self.land()
        self.fire(cwd=wt, command="gh pr merge 7 --squash")
        self.assertEqual(self.head(self.top), self.head(self.agent))

    def test_unrelated_command_does_nothing(self):
        self.land()
        before = self.head(self.top)
        self.assertIsNone(self.fire(command="git status"))
        self.assertEqual(self.head(self.top), before)

    def test_another_repo_does_not_touch_the_clone(self):
        other = Path(self.tmp.name) / "other"
        git(Path(self.tmp.name), "init", "-q", str(other))
        self.land()
        before = self.head(self.top)
        self.fire(cwd=other)
        self.assertEqual(self.head(self.top), before)

    def test_mcp_merge_naming_the_repo_syncs(self):
        git(self.top, "remote", "set-url", "origin", "https://github.com/o/r.git")
        git(self.top, "config", "url." + str(self.remote) + ".insteadOf", "https://github.com/o/r.git")
        self.land()
        self.fire(cwd="/", tool_name="mcp__github-pat__merge_pull_request",
                  tool_input={"owner": "o", "repo": "r", "pullNumber": 1})
        self.assertEqual(self.head(self.top), self.head(self.agent))

    def test_stop_catches_an_auto_merge_that_landed_later(self):
        self.land()
        self.fire(event="Stop")
        self.assertEqual(self.head(self.top), self.head(self.agent))

    def test_disjoint_uncommitted_edits_survive(self):
        self.write(self.top, "b.txt", "mine\n")
        self.land("a.txt")
        self.fire()
        self.assertEqual(self.head(self.top), self.head(self.agent))
        self.assertEqual((self.top / "b.txt").read_text(), "mine\n")

    def test_keep_policy_leaves_clashing_edits_alone(self):
        self.write(self.top, "a.txt", "mine\n")
        self.land("a.txt")
        before = self.head(self.top)
        out = self.fire()
        self.assertEqual(self.head(self.top), before)
        self.assertEqual((self.top / "a.txt").read_text(), "mine\n")
        self.assertIn("a.txt", out["systemMessage"])

    def test_upstream_policy_takes_upstream_and_keeps_a_backup(self):
        self.policy("upstream")
        self.write(self.top, "a.txt", "mine\n")
        self.land("a.txt")
        self.fire()
        self.assertEqual(self.head(self.top), self.head(self.agent))
        self.assertEqual((self.top / "a.txt").read_text(), "upstream\n")
        refs = git(self.top, "for-each-ref", "--format=%(refname)", "refs/clone-sync").stdout.split()
        self.assertEqual(len(refs), 1)
        self.assertEqual(git(self.top, "show", f"{refs[0]}:a.txt").stdout, "mine\n")
        git(self.top, "checkout", refs[0], "--", "a.txt")  # the command the hook's line prints
        self.assertEqual((self.top / "a.txt").read_text(), "mine\n")

    def test_local_commit_is_rebased_onto_upstream(self):
        self.write(self.top, "b.txt", "local\n")
        git(self.top, "commit", "-qam", "local")
        self.land("a.txt")
        self.fire()
        log = git(self.top, "log", "--format=%s", "-2").stdout.split("\n")[:2]
        self.assertEqual(log, ["local", "change a.txt"])

    def test_conflicting_local_commit_aborts_and_leaves_the_clone_as_it_was(self):
        self.write(self.top, "a.txt", "local\n")
        git(self.top, "commit", "-qam", "local")
        before = self.head(self.top)
        self.land("a.txt")
        out = self.fire()
        self.assertEqual(self.head(self.top), before)
        self.assertTrue(self.clean_state())
        self.assertIn("aborted", out["systemMessage"])

    def test_clone_on_another_branch_is_left_alone(self):
        git(self.top, "switch", "-qc", "play")
        self.land()
        before = self.head(self.top)
        self.assertIsNone(self.fire())
        self.assertEqual(self.head(self.top), before)

    def test_half_done_merge_is_reported_not_touched(self):
        self.write(self.top, "a.txt", "local\n")
        git(self.top, "commit", "-qam", "local")
        self.land("a.txt")
        git(self.top, "fetch", "-q")
        git(self.top, "merge", "-q", "origin/main", check=False)
        out = self.fire()
        self.assertIn("half-done", out["systemMessage"])
        gd = Path(git(self.top, "rev-parse", "--absolute-git-dir").stdout.strip())
        self.assertTrue((gd / "MERGE_HEAD").exists())

    def test_autostash_that_will_not_reapply_is_reported(self):
        self.write(self.top, "b.txt", "mine\n")
        hook = Path(git(self.top, "rev-parse", "--absolute-git-dir").stdout.strip()) / "hooks" / "post-merge"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho racer > b.txt\n")  # a live writer between merge and pop
        hook.chmod(0o755)
        self.land("a.txt")
        out = self.fire()
        self.assertEqual(self.head(self.top), self.head(self.agent))
        self.assertIn("WARNING", out["systemMessage"])
        self.assertIn("stash pop", out["systemMessage"])
        traced = list((Path(self.tmp.name) / "state").rglob("*.jsonl"))
        self.assertTrue(traced and "did not reapply" in traced[0].read_text())

    def test_upstream_policy_backs_up_an_untracked_file_upstream_adds(self):
        # ~/workshop sat 61 commits behind for a day: a print archive written in the
        # clone was later committed, and every sync refused on the untracked copy.
        self.policy("upstream")
        self.write(self.top, "a.txt", "mine\n")
        self.write(self.top, "c.txt", "mine\n")
        self.write(self.agent, "c.txt", "upstream\n")
        git(self.agent, "add", "c.txt")
        git(self.agent, "commit", "-qm", "add c.txt")
        git(self.agent, "push", "-q", "origin", "main")
        self.land("a.txt")
        out = self.fire()
        self.assertEqual(self.head(self.top), self.head(self.agent))
        self.assertEqual((self.top / "c.txt").read_text(), "upstream\n")
        self.assertEqual(git(self.top, "status", "--porcelain").stdout, "")
        ref = git(self.top, "for-each-ref", "--format=%(refname)", "refs/clone-sync").stdout.split()[0]
        self.assertEqual(git(self.top, "show", f"{ref}:c.txt").stdout, "mine\n")
        self.assertEqual(git(self.top, "show", f"{ref}:a.txt").stdout, "mine\n")
        self.assertIn(ref, out["systemMessage"])

    def test_keep_and_mine_policies_name_an_untracked_file_upstream_adds(self):
        for p in ("keep", "mine"):
            with self.subTest(policy=p):
                self.policy(p)
                self.write(self.top, "c.txt", "mine\n")
                if not (self.agent / "c.txt").exists():
                    self.write(self.agent, "c.txt", "upstream\n")
                    git(self.agent, "add", "c.txt")
                    git(self.agent, "commit", "-qm", "add c.txt")
                    git(self.agent, "push", "-q", "origin", "main")
                before = self.head(self.top)
                out = self.fire()
                self.assertEqual(self.head(self.top), before)
                self.assertIn("c.txt", out["systemMessage"])
                self.assertEqual((self.top / "c.txt").read_text(), "mine\n")

    def push_files(self, files):
        for name, text in files.items():
            (self.agent / name).parent.mkdir(parents=True, exist_ok=True)
            self.write(self.agent, name, text)
            git(self.agent, "add", name)
        git(self.agent, "commit", "-qm", "push files")
        git(self.agent, "push", "-q", "origin", "main")

    def test_mine_policy_never_touches_the_users_edit(self):
        self.policy("mine")
        self.write(self.top, "a.txt", "mine\n")
        before = self.head(self.top)
        self.land("a.txt")
        out = self.fire()
        self.assertEqual(self.head(self.top), before)
        self.assertEqual((self.top / "a.txt").read_text(), "mine\n")
        self.assertIn("a.txt", out["systemMessage"])
        self.assertEqual(git(self.top, "for-each-ref", "refs/clone-sync").stdout, "")

    def test_mine_policy_replaces_a_rebuilt_output_of_unchanged_sources(self):
        # ~/workshop sat 61 commits behind for a day on rebuilt and archived outputs
        self.policy("mine")
        self.push_files({".gitattributes": "**/out/** linguist-generated\n",
                         "p/model.scad": "m1\n", "p/out/p.3mf": "build1\n"})
        self.fire()
        self.write(self.top, "p/out/p.3mf", "local rebuild\n")
        (self.top / "p/out/printed").mkdir()
        self.write(self.top, "p/out/printed/x.3mf", "archived\n")
        self.write(self.top, "b.txt", "my unrelated edit\n")
        self.push_files({"p/model.scad": "m2\n", "p/out/p.3mf": "build2\n",
                         "p/out/printed/x.3mf": "archived upstream\n"})
        self.fire()
        self.assertEqual(self.head(self.top), self.head(self.agent))
        self.assertEqual((self.top / "p/out/p.3mf").read_text(), "build2\n")
        self.assertEqual((self.top / "b.txt").read_text(), "my unrelated edit\n")
        ref = git(self.top, "for-each-ref", "--format=%(refname)", "refs/clone-sync").stdout.split()[0]
        self.assertEqual(git(self.top, "show", f"{ref}:p/out/printed/x.3mf").stdout, "archived\n")

    def test_mine_policy_keeps_an_output_built_from_edited_sources(self):
        self.policy("mine")
        self.push_files({".gitattributes": "**/out/** linguist-generated\n",
                         "p/model.scad": "m1\n", "p/out/p.3mf": "build1\n"})
        self.fire()
        self.write(self.top, "p/model.scad", "my edit\n")
        self.write(self.top, "p/out/p.3mf", "my build\n")
        before = self.head(self.top)
        self.push_files({"p/out/p.3mf": "build2\n"})
        out = self.fire()
        self.assertEqual(self.head(self.top), before)
        self.assertEqual((self.top / "p/out/p.3mf").read_text(), "my build\n")
        self.assertIn("p/out/p.3mf", out["systemMessage"])

    def test_mine_policy_keeps_a_file_the_repo_does_not_mark_generated(self):
        # no folder name means "generated" here: only the repo's own attributes do
        self.policy("mine")
        self.push_files({"p/model.scad": "m1\n", "p/out/p.3mf": "build1\n"})
        self.fire()
        self.write(self.top, "p/out/p.3mf", "hand work\n")
        before = self.head(self.top)
        self.push_files({"p/out/p.3mf": "build2\n"})
        out = self.fire()
        self.assertEqual(self.head(self.top), before)
        self.assertEqual((self.top / "p/out/p.3mf").read_text(), "hand work\n")
        self.assertEqual(git(self.top, "for-each-ref", "refs/clone-sync").stdout, "")
        self.assertIn("p/out/p.3mf", out["systemMessage"])

    def test_mine_policy_replaces_a_marked_output_whatever_its_folder_is_called(self):
        self.policy("mine")
        self.push_files({".gitattributes": "*.gbr linguist-generated\n",
                         "q/board.kicad_pcb": "b1\n", "q/fab/gerbers/top.gbr": "g1\n"})
        self.fire()
        self.write(self.top, "q/fab/gerbers/top.gbr", "local rebuild\n")
        self.push_files({"q/board.kicad_pcb": "b2\n", "q/fab/gerbers/top.gbr": "g2\n"})
        self.fire()
        self.assertEqual(self.head(self.top), self.head(self.agent))
        self.assertEqual((self.top / "q/fab/gerbers/top.gbr").read_text(), "g2\n")
        ref = git(self.top, "for-each-ref", "--format=%(refname)", "refs/clone-sync").stdout.split()[0]
        self.assertEqual(git(self.top, "show", f"{ref}:q/fab/gerbers/top.gbr").stdout, "local rebuild\n")

    def test_mine_policy_keeps_a_build_of_edited_sources_when_a_plain_file_sits_beside_it(self):
        self.policy("mine")
        self.push_files({".gitattributes": "*.gbr linguist-generated\n", "q/board.kicad_pcb": "b1\n",
                         "q/fab/gerbers/top.gbr": "g1\n", "q/fab/gerbers/README.md": "notes\n"})
        self.fire()
        self.write(self.top, "q/board.kicad_pcb", "my edit\n")
        self.write(self.top, "q/fab/gerbers/top.gbr", "my build\n")
        before = self.head(self.top)
        self.push_files({"q/fab/gerbers/top.gbr": "g2\n"})
        out = self.fire()
        self.assertEqual(self.head(self.top), before)
        self.assertEqual((self.top / "q/fab/gerbers/top.gbr").read_text(), "my build\n")
        self.assertIn("q/fab/gerbers/top.gbr", out["systemMessage"])

    def test_stop_is_silent_when_offline(self):
        git(self.top, "remote", "set-url", "origin", str(Path(self.tmp.name) / "gone.git"))
        self.assertIsNone(self.fire(event="Stop"))
        self.assertIn("fetch failed", self.fire()["systemMessage"])

    def test_upstream_policy_replaces_a_staged_new_file(self):
        self.policy("upstream")
        self.write(self.top, "c.txt", "mine\n")
        git(self.top, "add", "c.txt")
        self.write(self.agent, "c.txt", "upstream\n")
        git(self.agent, "add", "c.txt")
        git(self.agent, "commit", "-qm", "add c.txt")
        git(self.agent, "push", "-q", "origin", "main")
        self.fire()
        self.assertEqual(self.head(self.top), self.head(self.agent))
        self.assertEqual((self.top / "c.txt").read_text(), "upstream\n")
        ref = git(self.top, "for-each-ref", "--format=%(refname)", "refs/clone-sync").stdout.split()[0]
        self.assertEqual(git(self.top, "show", f"{ref}:c.txt").stdout, "mine\n")

    def test_upstream_policy_puts_edits_back_when_the_rebase_aborts(self):
        self.policy("upstream")
        self.write(self.top, "a.txt", "local\n")
        git(self.top, "commit", "-qm", "local", "a.txt")
        self.write(self.top, "a.txt", "mine\n")
        before = self.head(self.top)
        self.land("a.txt")
        out = self.fire()
        self.assertEqual(self.head(self.top), before)
        self.assertEqual((self.top / "a.txt").read_text(), "mine\n")
        self.assertIn("as it was", out["systemMessage"])

    def test_upstream_policy_leaves_the_index_as_it_was_when_the_rebase_aborts(self):
        self.policy("upstream")
        self.write(self.top, "a.txt", "local\n")
        git(self.top, "commit", "-qm", "local", "a.txt")
        self.write(self.top, "a.txt", "mine\n")
        self.write(self.top, "c.txt", "mine\n")
        self.write(self.agent, "c.txt", "upstream\n")
        git(self.agent, "add", "c.txt")
        git(self.agent, "commit", "-qm", "add c.txt")
        git(self.agent, "push", "-q", "origin", "main")
        before = git(self.top, "status", "--porcelain").stdout
        self.land("a.txt")
        out = self.fire()
        self.assertIn("as it was", out["systemMessage"])
        self.assertEqual((self.top / "c.txt").read_text(), "mine\n")
        self.assertEqual(git(self.top, "status", "--porcelain").stdout, before)
        self.assertEqual(before, " M a.txt\n?? c.txt\n")

    def test_already_current_says_nothing(self):
        self.assertIsNone(self.fire())


if __name__ == "__main__":
    unittest.main()
