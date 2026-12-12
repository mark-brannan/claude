#!/usr/bin/env python3
"""The agora skill's state-repo commit and push, run as its SKILL.md writes
them, never leave the clone mid-rebase. Run: python3 bin/state-push.agora.test.py
A pull that stops on a conflict (origin changed the same card) leaves the
clone on main, clean, with the ruling's commit kept for the next push; with
no conflict the commit reaches origin."""
import os
import re
import subprocess
import sys
import tempfile
import textwrap

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(ROOT, "skills", "agora", "SKILL.md")
fails = 0


def check(cond, msg, out=""):
    global fails
    if not cond:
        fails += 1
        print(f"FAIL: {msg}")
        if out:
            print("    " + out.replace("\n", "\n    "))


def step4_blocks():
    """The bash blocks of the agora procedure's commit-and-push step."""
    text = open(SKILL).read()
    m = re.search(r"Then commit and push what the ruling touched(.*?)^5\. ", text, re.S | re.M)
    if not m:
        return []
    return [textwrap.dedent(b) for b in re.findall(r"```bash\n(.*?)^\s*```", m.group(1), re.S | re.M)]


S = tempfile.mkdtemp()
HOME = os.path.join(S, "home")
os.makedirs(HOME)
os.symlink(ROOT, os.path.join(HOME, ".claude"))  # ~/.claude/... in the blocks runs this checkout
ENV = dict(os.environ, HOME=HOME, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
           GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid", TMPDIR=S)


def git(repo, *a, check=True):
    p = subprocess.run(["git", "-C", repo, "-c", "commit.gpgsign=false", *a],
                       env=ENV, check=check, capture_output=True, text=True)
    return p.stdout.strip()


def write(repo, path, text):
    os.makedirs(os.path.dirname(os.path.join(repo, path)), exist_ok=True)
    with open(os.path.join(repo, path), "w") as f:
        f.write(text)


def commit(repo, path, text, msg):
    write(repo, path, text)
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", msg)


def fixture(name):
    origin, sr, other = (os.path.join(S, f"{name}-{x}") for x in ("origin.git", "state", "other"))
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], env=ENV, check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", sr], env=ENV, check=True)
    git(sr, "remote", "add", "origin", origin)
    commit(sr, CARD, "brief\n", "base")
    git(sr, "push", "-q", "-u", "origin", "main")
    subprocess.run(["git", "clone", "-q", origin, other], env=ENV, check=True)
    return origin, sr, other


def run_step4(sr):
    out = ""
    for b in BLOCKS:
        cmd = b.replace("<paths>", CARD).replace("<sid8>", "deadbeef").replace("<date>", "2026-12-01")
        p = subprocess.run(["bash", "-c", cmd], env=dict(ENV, CLAUDE_STATE_REPO=sr),
                           capture_output=True, text=True, cwd=S, timeout=60)
        out += p.stdout + p.stderr
    return out


def landed(origin):
    """The subject of the clone's commit the last push landed on origin's main:
    the tip, or its second parent where the push merged onto a moved tip."""
    tip = "main^2" if git(origin, "log", "-1", "--format=%s", "main").startswith("State: merge ") else "main"
    return git(origin, "log", "-1", "--format=%s", tip)


def mid_rebase(sr):
    gd = git(sr, "rev-parse", "--absolute-git-dir")
    return any(os.path.exists(os.path.join(gd, d)) for d in ("rebase-merge", "rebase-apply"))


CARD = "state/global/items/x.md"
BLOCKS = step4_blocks()
check(BLOCKS, "SKILL.md: step 4 has its bash blocks")

# Another session changed the same card on origin: the pull stops on its first pick.
origin, sr, other = fixture("conflict")
commit(other, CARD, "theirs\n", "other-rules-x")
git(other, "push", "-q", "origin", "main")
write(sr, CARD, "ruled\n")
out = run_step4(sr)
check(not mid_rebase(sr), "conflict: no rebase left in progress", out)
check(git(sr, "symbolic-ref", "-q", "HEAD", check=False) == "refs/heads/main", "conflict: HEAD on main", out)
check(git(sr, "ls-files", "-u") == "", "conflict: no unmerged paths", out)
check(git(sr, "log", "-1", "--format=%s", "main").startswith("State: agora session"),
      "conflict: the ruling's commit is kept on main", out)

# Origin moved on another file: the ruling reaches origin.
origin, sr, other = fixture("clean")
commit(other, "state/global/items/y.md", "y\n", "other-y")
git(other, "push", "-q", "origin", "main")
write(sr, CARD, "ruled\n")
out = run_step4(sr)
check(not mid_rebase(sr), "clean: no rebase left in progress", out)
check(landed(origin).startswith("State: agora session"), "clean: the ruling's commit reached origin", out)

print("state-push.agora: OK" if not fails else f"state-push.agora: {fails} failure(s)")
sys.exit(1 if fails else 0)
