#!/usr/bin/env python3
"""Tests for state-push. Run: python3 bin/state-push.test.py
Level with origin: exits 0, prints nothing, no network. Ahead: pushes, also
past an untracked file the incoming commits carry. A hung push ends with the
run's budget; a held lock is left after a third of it. Three failed pushes in
a row are one needs-a-hand item. No state repo: exit 2."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

SP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state-push")
fails = 0


def check(cond, msg, out=""):
    global fails
    if not cond:
        fails += 1
        print(f"FAIL: {msg}")
        if out:
            print("    " + out.replace("\n", "\n    "))


S = tempfile.mkdtemp()
HOME = os.path.join(S, "home")
os.makedirs(HOME)
ENV = dict(os.environ, HOME=HOME, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
           GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
           STOP_PUSH_BACKOFF_SECS="0")
ENV.pop("CLAUDE_STATE_REPO", None)


def git(repo, *a):
    return subprocess.run(["git", "-C", repo, "-c", "commit.gpgsign=false", *a],
                          env=ENV, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, path, text, msg):
    os.makedirs(os.path.dirname(os.path.join(repo, path)), exist_ok=True)
    with open(os.path.join(repo, path), "w") as f:
        f.write(text)
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", msg)


def run(repo):
    env = dict(ENV, CLAUDE_STATE_REPO=repo) if repo else ENV
    r = subprocess.run([sys.executable, SP], env=env, capture_output=True, text=True, cwd=S)
    return r.returncode, r.stdout + r.stderr


def landed():
    """The subject of the clone's commit the last push landed on origin's main:
    the tip, or its second parent where the push merged onto a moved tip."""
    tip = "main^2" if git(ORIGIN, "log", "-1", "--format=%s", "main").startswith("State: merge ") else "main"
    return git(ORIGIN, "log", "-1", "--format=%s", tip)


ORIGIN = os.path.join(S, "origin.git")
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", ORIGIN], env=ENV, check=True)
SR = os.path.join(S, "state")
OTHER = os.path.join(S, "other")
subprocess.run(["git", "init", "-q", "-b", "main", SR], env=ENV, check=True)
git(SR, "remote", "add", "origin", ORIGIN)
commit(SR, "state/global/a.txt", "a\n", "base")
git(SR, "push", "-q", "-u", "origin", "main")
subprocess.run(["git", "clone", "-q", ORIGIN, OTHER], env=ENV, check=True)

# Level with origin: nothing to do, nothing said.
rc, out = run(SR)
check(rc == 0 and out == "", "level: exit 0, silent", out)

# Ahead, and the other clone pushed a file this clone holds untracked.
commit(SR, "state/global/b.txt", "b\n", "local-ahead")
commit(OTHER, "state/global/live.json", "theirs\n", "other-adds-live")
git(OTHER, "push", "-q", "origin", "main")
with open(os.path.join(SR, "state/global/live.json"), "w") as f:
    f.write("ours\n")
rc, out = run(SR)
check(rc == 0 and "pushed" in out, "ahead: exit 0, says pushed", out)
check(git(SR, "rev-list", "--left-right", "--count", "HEAD...origin/main") == "0\t0",
      "ahead: level with origin afterwards")
check(landed() == "local-ahead", "ahead: the local commit landed")
with open(os.path.join(SR, "state/global/live.json")) as f:
    check(f.read() == "ours\n", "collision: the local bytes are back")

# A conflicted pull the hook's own run left stopped (killed before its
# --abort) is aborted and pushed; one a person stopped by hand is left alone.
def stopped_rebase(own):
    git(OTHER, "pull", "-q", "--rebase")
    commit(OTHER, "state/global/a.txt", "theirs\n", "other-edits-a")
    git(OTHER, "push", "-q", "origin", "main")
    commit(SR, "state/global/a.txt", "ours\n", "local-edits-a")
    subprocess.run(["git", "-C", SR, "pull", "-q", "--rebase", "--autostash"], env=ENV, capture_output=True)
    gd = git(SR, "rev-parse", "--absolute-git-dir")
    check(os.path.isfile(os.path.join(gd, "rebase-merge", "head-name")), "setup: the pull stopped on its conflict")
    if own:
        open(os.path.join(gd, "claude-pull-running"), "w").close()
    git(OTHER, "revert", "--no-edit", "HEAD")  # the conflict is gone upstream now
    git(OTHER, "push", "-q", "origin", "main")
    return gd


gd = stopped_rebase(own=False)
rc, out = run(SR)
check(rc == 1 and "not pushed (" in out, "a person's rebase: not pushed, says why", out)
check(os.path.isdir(os.path.join(gd, "rebase-merge")), "a person's rebase: left in place")
for a in (("rebase", "--abort"), ("fetch", "-q"), ("reset", "-q", "--hard", "origin/main")):
    subprocess.run(["git", "-C", SR, *a], env=ENV, capture_output=True)  # a broken scenario above costs one FAIL
gd = stopped_rebase(own=True)
rc, out = run(SR)
check(rc == 0 and "pushed" in out, "the hook's own rebase: aborted, then pushed", out)
check(not os.path.exists(os.path.join(gd, "rebase-merge")), "the hook's own rebase: cleared")
check(not os.path.exists(os.path.join(gd, "claude-pull-running")), "the hook's own rebase: the mark is off")
check(landed() == "local-edits-a", "the hook's own rebase: the local commit landed")

# The job finds a detached clone before any Stop does: main's own commit is
# merged back and pushed with the detached line, no rescue branch left.
commit(SR, "state/global/stranded.txt", "s\n", "stranded-on-main")
git(SR, "checkout", "-q", "--detach", "origin/main")
commit(SR, "state/global/detached.txt", "d\n", "detached-work")
rc, out = run(SR)
check(rc == 0 and "pushed" in out, "detached: reattached and pushed", out)
check(git(ORIGIN, "ls-tree", "-r", "--name-only", "main").count("ed.txt") == 2, "detached: both lines reached origin")
check(git(SR, "branch", "--list", "rescue/*") == "", "detached: no rescue branch left")

# One deadline across the run: a push that hangs ends with the budget, not
# its own 120 s bound twice over, and says it did not push.
commit(SR, "state/global/slow.txt", "s\n", "slow-push")
shim = os.path.join(S, "slow-bin")
os.makedirs(shim)
with open(os.path.join(shim, "git"), "w") as f:
    f.write(f'#!/bin/sh\n[ "$1" = push ] && sleep 60\nexec {shutil.which("git")} "$@"\n')
os.chmod(os.path.join(shim, "git"), 0o755)
t0 = time.time()
r = subprocess.run([sys.executable, SP], capture_output=True, text=True, cwd=S,
                   env=dict(ENV, CLAUDE_STATE_REPO=SR, STATE_PUSH_SECS="4", PATH=f"{shim}:{ENV['PATH']}"))
check(time.time() - t0 < 15, f"deadline: the run ends with its budget ({time.time() - t0:.0f}s)")
check(r.returncode == 1 and "NOT pushed" in r.stdout, "deadline: says it did not push", r.stdout + r.stderr)

# Pushes that keep failing raise one needs-a-hand item, from the third on; the
# hung one above was the first. One that lands clears it, however it landed.
def alerts():
    r = subprocess.run([sys.executable, os.path.join(os.path.dirname(SP), "needs-a-hand"), "--json"],
                       env=dict(ENV, CLAUDE_STATE_REPO=SR, NEEDS_A_HAND_STATE=os.path.join(S, "hand")),
                       capture_output=True, text=True, cwd=S)
    return [i["text"] for i in json.loads(r.stdout) if "pushes in a row" in i["text"]]


git(SR, "remote", "set-url", "origin", os.path.join(S, "gone.git"))
rc, out = run(SR)
check(rc == 1 and alerts() == [], "two failed pushes: no alert", out + str(alerts()))
for n in (3, 4):
    rc, out = run(SR)
    check(rc == 1 and alerts() == [f"{n} pushes in a row failed: fetch of origin's main failed"],
          f"{n} failed pushes: one alert", out + str(alerts()))
git(SR, "remote", "set-url", "origin", ORIGIN)
git(SR, "push", "-q", "origin", "main")
rc, out = run(SR)
check(rc == 0 and out == "" and alerts() == [], "pushed by hand: the alert is gone", out + str(alerts()))
for n in range(3):
    commit(SR, "state/global/again.txt", f"{n}\n", "again")
    git(SR, "remote", "set-url", "origin", os.path.join(S, "gone.git"))
    run(SR)
check(len(alerts()) == 1, "a second outage: one alert", str(alerts()))
git(SR, "remote", "set-url", "origin", ORIGIN)
rc, out = run(SR)
check(rc == 0 and "pushed" in out and alerts() == [], "a push that lands: the alert is gone", out + str(alerts()))
commit(SR, "state/global/slow2.txt", "s\n", "left-for-the-lock")

# A Stop holding the lock pushes; the job waits a third of its budget, then leaves.
LOCKF = os.path.join(SR, ".git", "claude-state-push.lock")
holder = subprocess.Popen([sys.executable, "-c",
                           "import fcntl, os, sys, time\n"
                           "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)\n"
                           "fcntl.flock(fd, fcntl.LOCK_EX)\nprint('held', flush=True)\ntime.sleep(60)\n", LOCKF],
                          stdout=subprocess.PIPE, text=True)
check(holder.stdout.readline().strip() == "held", "setup: another process holds the lock")
t0 = time.time()
r = subprocess.run([sys.executable, SP], capture_output=True, text=True, cwd=S,
                   env=dict(ENV, CLAUDE_STATE_REPO=SR, STATE_PUSH_SECS="6"))
check(r.returncode == 0 and time.time() - t0 < 5, "held lock: exit 0 within a third of the budget",
      f"{time.time() - t0:.1f}s " + r.stdout + r.stderr)
check("1 commit(s) left; the push lock is held" in r.stderr, "held lock: says what it left", r.stderr)
holder.kill()
holder.wait()
rc, out = run(SR)
check(rc == 0 and "pushed" in out, "once free: the commit is pushed", out)

# A cloud clone on the harness's branch (the agora skill runs state-push there
# too) lands its commit on main, as the Stop's cloud path does.
git(SR, "checkout", "-q", "-b", "claude/cloud-run")
commit(SR, "state/global/cloud.txt", "c\n", "cloud-commit")
r = subprocess.run([sys.executable, SP], capture_output=True, text=True, cwd=S,
                   env=dict(ENV, CLAUDE_STATE_REPO=SR, CLAUDE_CODE_REMOTE="true"))
check(r.returncode == 0 and "pushed" in r.stdout, "cloud: pushed", r.stdout + r.stderr)
check(git(ORIGIN, "log", "-1", "--format=%s", "main") == "cloud-commit", "cloud: the commit landed on main")

# A grind-watch waits that fails is said and is exit 3; the push still lands.
stub = os.path.join(S, "stub-bin")
os.makedirs(stub)
with open(os.path.join(stub, "grind-watch"), "w") as f:
    f.write("import sys\nsys.exit('no such card')\n")
git(SR, "checkout", "-q", "main")
commit(SR, "state/global/waits.txt", "w\n", "beside-a-failed-waits")
r = subprocess.run([sys.executable, "-c",
                    "import importlib.machinery, importlib.util, sys\n"
                    "l = importlib.machinery.SourceFileLoader('sp', sys.argv[1])\n"
                    "m = importlib.util.module_from_spec(importlib.util.spec_from_loader('sp', l))\n"
                    "l.exec_module(m)\nm.HERE = sys.argv[2]\nsys.exit(m.main())\n", SP, stub],
                   env=dict(ENV, CLAUDE_STATE_REPO=SR, PYTHONDONTWRITEBYTECODE="1"), capture_output=True, text=True, cwd=S)
check(r.returncode == 3 and "no such card" in r.stderr, "failed waits: exit 3, says why", r.stdout + r.stderr)
check(landed() == "beside-a-failed-waits", "failed waits: the push landed all the same")

# No state repo.
rc, out = run(None)
check(rc == 2, "no state repo: exit 2", out)

print("state-push: OK" if not fails else f"state-push: {fails} failure(s)")
sys.exit(1 if fails else 0)
