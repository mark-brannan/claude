#!/usr/bin/env python3
# docs/agent-identity-spec.md, requirements 1 to 5: whatever a session inherited,
# an agent's gh call runs as the agent App. Run: python3 -I bin/gh.identity.test.py
#
# Every combination of the settings below is run through the real bin/gh, with a
# stand-in for gh-agent and for the real gh. A failure here is a call that would
# post as the user: fix the shim. An exception is the user's to add, on that page.
import concurrent.futures
import itertools
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parent
ROOT = BIN.parent

CALLS = ("pr create", "pr edit 1", "pr comment 1", "pr review 1", "-R o/r issue create",
         "api -X POST repos/o/r/issues", "api graphql")
SETTINGS = {
    "GH_TOKEN": (None, "", "github_pat_x", "ghp_x", "gho_x"),
    "GITHUB_TOKEN": (None, "ghp_x"),
    "AGENT_BOT_OFF": (None, "0", "1"),
    "GH_CONFIG_DIR": (None, "/var/empty/no-github-login"),
}
# Read by bin/gh, and no choice of identity within a session.
OTHER = {"PATH", "CLAUDECODE"}
# The tools that ask to run as the user, for the page's Mergify exception.
AS_USER = {"pr-label-audit"}


def asks_to_run_as_the_user(source):
    """Whether a file that runs gh has a line, not a comment, that sets AGENT_BOT_OFF to other than 0."""
    return bool(re.search(r"^(?!\s*#).*AGENT_BOT_OFF[\"']?[\s=:,\]]+[\"']?(?:[1-9$]|f[\"']|str\()", source, re.M)
                and re.search(r"\bgh\b", source))


def script(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


class Identity(unittest.TestCase):
    def setUp(self):
        self.T = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.T)
        self.layer, sysbin = self.T / "layer", self.T / "sys"
        self.layer.mkdir()
        sysbin.mkdir()
        shutil.copy(BIN / "gh", self.layer / "gh")
        script(self.layer / "gh-agent", "echo app\n")
        script(sysbin / "gh", "echo user\n")
        self.env = {"PATH": f"{self.layer}:{sysbin}:/usr/bin:/bin", "HOME": str(self.T), "CLAUDECODE": "1"}

    def gh(self, call, given):
        env = {**self.env, **{k: v for k, v in given.items() if v is not None}}
        p = subprocess.run([str(self.layer / "gh"), *call.split()], env=env, capture_output=True, text=True, timeout=30)
        return p.returncode, p.stdout.strip()

    def test_1_2_every_environment_runs_as_the_app(self):
        cases = [(call, dict(zip(SETTINGS, values)))
                 for call in CALLS for values in itertools.product(*SETTINGS.values())]
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            ran = list(pool.map(lambda c: self.gh(*c), cases))
        for (call, given), (code, who) in zip(cases, ran):
            self.assertEqual((code, who), (0, "app"), f"gh {call} with {given}")

    def test_3_no_app_token_or_secret_fails_the_call(self):
        def fails(why):
            for token, off in itertools.product(SETTINGS["GH_TOKEN"], SETTINGS["AGENT_BOT_OFF"]):
                code, who = self.gh("pr create", {"GH_TOKEN": token, "AGENT_BOT_OFF": off})
                self.assertEqual((code != 0, who), (True, ""), f"{why}, {token}, {off}")
        script(self.layer / "gh-agent", "exit 1\n")
        fails("no token")
        shutil.copy(BIN / "gh-agent", self.layer / "gh-agent")  # the real one; HOME holds no secret
        fails("no secret")

    def test_4_every_variable_the_shim_reads_is_tried(self):
        read = set(re.findall(r"environ(?:\.get\(|\[)\s*[\"'](\w+)", (BIN / "gh").read_text()))
        self.assertIn("GH_TOKEN", read, "the pattern no longer finds the shim's variables")
        self.assertEqual(read - set(SETTINGS) - OTHER, set(), "add it to SETTINGS")

    def test_5_only_listed_tools_ask_to_run_as_the_user(self):
        for form in ("AGENT_BOT_OFF=1 gh pr list", 'env = {**os.environ, "AGENT_BOT_OFF": "1"}\nrun(["gh"], env=env)',
                     'env["AGENT_BOT_OFF"] = "1"\nrun(["gh"], env=env)', "export AGENT_BOT_OFF=1\ngh pr list"):
            self.assertTrue(asks_to_run_as_the_user(form), form)
        self.assertFalse(asks_to_run_as_the_user("# AGENT_BOT_OFF=1\ngh pr list"), "a comment")
        # The router and gh-agent only name the switch, in what they print.
        found = {p.name for d in ("bin", "hooks", "lib") for p in (ROOT / d).rglob("*")
                 if p.is_file() and ".test." not in p.name and p.name not in ("gh", "gh-agent")
                 and asks_to_run_as_the_user(p.read_text(encoding="utf-8", errors="ignore"))}
        self.assertEqual(found, AS_USER)
        page = (ROOT / "docs/agent-identity-spec.md").read_text().split("## Exceptions")[1].split("##")[0]
        for tool in AS_USER:
            self.assertIn(f"`{tool}`", page, "listed under Exceptions")

    def test_a_gh_that_is_not_the_shim_finds_no_login(self):
        env = json.loads((ROOT / "settings.json").read_text())["env"]
        self.assertIn(f'NO_LOGIN = "{env["GH_CONFIG_DIR"]}"', (BIN / "gh").read_text())
        self.assertFalse(Path(env["GH_CONFIG_DIR"]).exists())
        script(self.T / "sys/gh", 'echo "${GH_CONFIG_DIR-their own}"\n')
        for call in ("pr merge 1", "api user", "auth status"):  # the user's: the shim gives the login back
            self.assertEqual(self.gh(call, {"GH_CONFIG_DIR": env["GH_CONFIG_DIR"]}), (0, "their own"), call)
        self.assertEqual(self.gh("pr merge 1", {"GH_CONFIG_DIR": "/elsewhere"}), (0, "/elsewhere"), "set by a launcher")

    def test_git_push_still_gets_the_users_login(self):
        env = json.loads((ROOT / "settings.json").read_text())["env"]
        script(self.T / "sys/gh", '[ -z "$GH_CONFIG_DIR" ] && printf "username=u\\npassword=p\\n"\n')
        given = {k: v for k, v in env.items() if k.startswith(("GH_", "GIT_"))}
        p = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n", text=True, capture_output=True,
                           env={**self.env, **given, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"}, timeout=30)
        self.assertIn("password=p", p.stdout, p.stderr)

    def test_7_a_command_that_would_run_as_the_user_asks_first(self):
        ask = json.loads((ROOT / "settings.json").read_text())["permissions"]["ask"]
        self.assertIn("Bash(*AGENT_BOT_OFF=*)", ask)  # wherever the switch is: after env, another variable, $( or ;


if __name__ == "__main__":
    unittest.main()
