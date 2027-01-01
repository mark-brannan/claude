"""Scaffolding the test suites share. Imported by *.test.py only; stdlib only."""
import os
import subprocess
import tempfile
from pathlib import Path

# git as a fixture wants it: no config from this machine, one fixed identity.
GITENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
          "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def git(repo, *args, check=True):
    """git -C repo args under GITENV; its stdout, final newlines off."""
    return subprocess.run(["git", "-C", str(repo), *args], env={**os.environ, **GITENV},
                          check=check, capture_output=True, text=True).stdout.rstrip("\n")


def origin_and_work(origin, work):
    """A bare remote at origin and an empty repo at work, on main, pointed at it."""
    for extra, path in ((["--bare"], origin), ([], work)):
        git(".", "init", "-q", "-b", "main", *extra, str(path))
    git(work, "remote", "add", "origin", str(origin))


def tmpdir(case):
    """A temporary directory, resolved, removed when the TestCase ends."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name).resolve()
