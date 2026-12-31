#!/usr/bin/env python3
# Tests for the gh shim. Run: python3 -I bin/gh.test.py
#
# What matters: inside a Claude Code session with the agent App's secret,
# gh runs as the App; asking who the user is and merging stay the user's;
# a user's GH_TOKEN or an AGENT_BOT_OFF the session inherited changes none of
# that; outside a session, or for the one command AGENT_BOT_OFF=$$ is on, it is
# the real gh, found past any Claude layer's bin/, and running as the human says
# so in one stderr line. No App secret or token fails the call; it never falls
# back to the user.
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SHIM = Path(__file__).resolve().parent / "gh"


def script(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


class Shim(unittest.TestCase):
    def setUp(self):
        self.T = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.T)
        layer, other, sysbin = (self.T / n for n in ("layer", "worktree", "sys"))
        for d in (layer, other, sysbin):
            d.mkdir()
        shutil.copy(SHIM, layer / "gh")
        shutil.copy(SHIM, other / "gh")
        script(layer / "gh-agent", '[ -f "$CREATE_FAILS" ] && { echo "gh-agent: token mint failed" >&2; exit 1; }\n'
                                   'echo "agent $*"\n')
        script(other / "gh-agent", 'echo "wrong layer $*"\n')
        script(sysbin / "gh", 'echo "user $*"\n')
        self.secret = self.T / "agent-bot.env"
        self.secret.write_text("")
        self.env = {"PATH": f"{layer}:{other}:{sysbin}:/usr/bin:/bin", "HOME": str(self.T),
                    "AGENT_BOT_SECRETS": str(self.secret), "CLAUDECODE": "1",
                    "CREATE_FAILS": str(self.T / "create-fails")}

    def gh(self, *args, **env):
        p = subprocess.run([str(self.T / "layer" / "gh"), *args], env={**self.env, **env},
                           capture_output=True, text=True)
        return p.returncode, p.stdout.strip(), p.stderr

    def as_user(self, *args, **env):
        """The call as a shell line with AGENT_BOT_OFF=$$ on it. The trailing `:` keeps the shell from exec'ing gh."""
        p = subprocess.run(["sh", "-c", 'AGENT_BOT_OFF=$$ gh "$@"; r=$?; :; exit $r', "sh", *args],
                           env={**self.env, **env}, capture_output=True, text=True)
        return p.returncode, p.stdout.strip(), p.stderr

    def test_a_session_with_the_secret_runs_as_the_app(self):
        self.assertEqual(self.gh("pr", "comment", "1", "--body", "x")[1], "agent pr comment 1 --body x")

    def notes(self):
        return [json.loads(l) for p in sorted((self.T / ".local/state/github-limits/calls").glob("*.jsonl")) for l in p.read_text().splitlines()]

    def test_a_call_is_noted_by_tool_and_subcommand_never_its_text(self):
        tool = self.T / "prt"
        tool.write_text("import subprocess\nsubprocess.run(['gh', 'api', 'graphql', '-f', 'query=SECRET'])\n")
        subprocess.run(["python3", str(tool)], env={**self.env, "GH_TOKEN": "ghs_x"}, check=True, capture_output=True)
        self.as_user("pr", "list")
        self.as_user("api", "rate_limit")
        got = [(n["who"], n["caller"], n["call"]) for n in self.notes()]
        self.assertEqual(got[0], ("app", "prt", "api graphql"))
        self.assertEqual([(g[0], g[2]) for g in got[1:]], [("user", "pr list")], "reading the limit spends nothing")
        self.assertNotIn("SECRET", json.dumps(self.notes()))

    def test_a_call_the_app_makes_is_noted_once_by_the_second_pass(self):
        self.gh("pr", "list")
        self.assertFalse((self.T / ".local").exists(), "gh-agent runs the shim again with its token")

    def test_gh_runs_when_the_note_cannot_be_written(self):
        (self.T / ".local").write_text("a file in the way")
        self.assertEqual(self.as_user("pr", "list")[1], "user pr list")

    def test_who_the_user_is_and_merging_stay_the_users(self):
        self.assertEqual(self.gh("api", "user", "--jq", ".login")[1], "user api user --jq .login")
        self.assertEqual(self.gh("api", "/user")[1], "user api /user")
        self.assertEqual(self.gh("pr", "merge", "3")[1], "user pr merge 3")
        self.assertEqual(self.gh("auth", "git-credential")[1], "user auth git-credential")
        self.assertEqual(self.gh("api", "users/x")[1], "agent api users/x")

    def test_the_real_gh_otherwise(self):
        self.assertEqual(self.gh("pr", "list", CLAUDECODE="")[1], "user pr list", "outside a session")
        self.assertEqual(self.as_user("pr", "list")[1], "user pr list", "this command alone")

    def test_agent_bot_off_covers_one_command_in_every_shell_form(self):
        # The trailing `:` keeps a shell from exec'ing its last command, which would keep its pid.
        for line, who in (("AGENT_BOT_OFF=$$ gh pr list", "user"), ("AGENT_BOT_OFF=$$ gh pr list | cat", "user"),
                          ("x=$(AGENT_BOT_OFF=$$ gh pr list); echo \"$x\"", "user"),
                          ("export AGENT_BOT_OFF=$$; sh -c 'gh pr list; :'; :", "agent"),
                          ("AGENT_BOT_OFF=$$ sh -c 'gh pr list; :'; :", "agent"),
                          ("AGENT_BOT_OFF=$$ true; gh pr list; :", "agent")):
            for shell in ("sh", "bash"):
                p = subprocess.run([shell, "-c", line], env=self.env, capture_output=True, text=True)
                self.assertEqual(p.stdout.strip(), f"{who} pr list", f"{shell}: {line}")
        self.assertEqual({n.get("asked") for n in self.notes()}, {True}, "the user was asked about each of theirs")

    def test_a_sessions_fallback_to_the_human_says_why_in_one_line(self):
        for env in ({}, {"GH_TOKEN": "gho_t"}):
            err = self.as_user("pr", "list", **env)[2]
            self.assertEqual(len(err.splitlines()), 1, f"{env}: {err!r}")
            self.assertIn("as the human", err, env)

    def test_an_inherited_agent_bot_off_is_ignored_and_said_once(self):
        for env in ({"AGENT_BOT_OFF": "1"}, {"AGENT_BOT_OFF": "1", "GH_TOKEN": "gho_t"}):
            _, out, err = self.gh("pr", "list", **env)
            self.assertEqual(out, "agent pr list", env)
            self.assertEqual(len(err.splitlines()), 1, f"{env}: {err!r}")

    def test_no_fallback_line_where_the_human_is_the_point_or_the_app_runs(self):
        self.assertEqual(self.gh("pr", "list", CLAUDECODE="", AGENT_BOT_OFF="1")[2], "", "outside a session")
        self.assertEqual(self.gh("pr", "merge", "3", AGENT_BOT_OFF="1")[2], "", "merging is the user's")
        self.assertEqual(self.gh("api", "user", GH_TOKEN="gho_t")[2], "", "asking who the user is")
        self.assertEqual(self.gh("pr", "list")[2], "", "as the App")

    def test_an_inherited_user_token_does_not_make_an_agent_the_user(self):
        for token in ("github_pat_t", "ghp_t", "gho_t"):
            code, out, err = self.gh("pr", "create", GH_TOKEN=token)
            self.assertEqual((code, out), (0, "agent pr create"), token)
            self.assertEqual(len(err.splitlines()), 1, f"the replaced token is said once: {err!r}")
            self.assertIn("AGENT_BOT_OFF=$$", err, "the way to ask")
            self.assertNotIn(token, err)
        self.assertEqual(self.gh("pr", "merge", "3", GH_TOKEN="gho_t")[1], "user pr merge 3", "merging is the user's")
        self.assertEqual(self.gh("pr", "list", GH_TOKEN="gho_t", CLAUDECODE="")[1], "user pr list", "outside a session")

    def test_an_app_token_run_back_through_the_shim_is_not_a_fallback(self):
        self.assertEqual(self.gh("pr", "list", GH_TOKEN="ghs_app")[1:], ("user pr list", ""))

    def test_agent_bot_off_0_is_the_escape_unset(self):
        self.assertEqual(self.gh("pr", "list", AGENT_BOT_OFF="0")[1], "agent pr list")

    def test_a_link_to_the_shim_is_not_the_real_gh(self):
        link = self.T / "link"
        link.mkdir()
        (link / "gh").symlink_to(self.T / "layer" / "gh")
        p = subprocess.run([str(link / "gh"), "pr", "list"], env={**self.env, "CLAUDECODE": "",
                           "PATH": f"{link}:{self.T / 'sys'}:/usr/bin:/bin"}, capture_output=True, text=True, timeout=10)
        self.assertEqual(p.stdout.strip(), "user pr list")

    def test_bare_gh_is_the_real_gh(self):
        self.assertEqual(self.gh()[1], "user")

    def test_a_failed_token_create_fails_the_call(self):
        (self.T / "create-fails").write_text("")
        rc, out, err = self.gh("pr", "list")
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("token mint failed", err)

    def test_no_real_gh_says_so(self):
        py = self.T / "py"
        py.mkdir()
        (py / "python3").symlink_to(shutil.which("python3"))
        rc, _, err = self.gh("pr", "list", CLAUDECODE="", PATH=f"{self.T / 'layer'}:{py}")
        self.assertEqual(rc, 1)
        self.assertIn("no gh on PATH but this shim", err)


if __name__ == "__main__":
    unittest.main()
