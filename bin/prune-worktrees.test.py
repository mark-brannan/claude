#!/usr/bin/env python3
"""Tests for prune-worktrees. Run: python3 bin/prune-worktrees.test.py
One worktree per keep rule, each failing exactly one leg; a dry run changes
nothing; --delete removes only the landed clean one, prints a working undo,
and prunes plugin entries for gone directories only."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time

PW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prune-worktrees")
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
ENV = dict({k: v for k, v in os.environ.items() if k != "XDG_STATE_HOME"}, HOME=HOME, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
           GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")


def git(repo, *a):
    subprocess.run(["git", "-C", repo, "-c", "commit.gpgsign=false", *a],
                   env=ENV, check=True, capture_output=True)


def age(wt):
    """Backdate a worktree's HEAD and reflog by two days."""
    gd = subprocess.run(["git", "-C", wt, "rev-parse", "--path-format=absolute", "--git-dir"],
                        env=ENV, capture_output=True, text=True).stdout.strip()
    old = time.time() - 2 * 86400
    for f in ("HEAD", "logs/HEAD"):
        if os.path.exists(os.path.join(gd, f)):
            os.utime(os.path.join(gd, f), (old, old))


def run(*a, fetch=False):
    r = subprocess.run([sys.executable, PW, *([] if fetch else ["--no-fetch"]), "--repo", R, *a],
                       env=ENV, capture_output=True, text=True, cwd=S)
    return r.returncode, r.stdout + r.stderr


REMOTE = os.path.join(S, "remote.git")
subprocess.run(["git", "init", "-q", "--bare", REMOTE], env=ENV, check=True)
R = os.path.join(HOME, "work")
subprocess.run(["git", "init", "-q", "-b", "main", R], env=ENV, check=True)
git(R, "remote", "add", "origin", REMOTE)
git(R, "commit", "-q", "--allow-empty", "-m", "base")
git(R, "push", "-q", "-u", "origin", "main")
git(R, "remote", "set-head", "origin", "main")

W = os.path.join(R, ".claude", "worktrees")
wts = {}
for name in ("landed", "dirty", "unlanded", "recent", "locked"):
    wts[name] = os.path.join(W, name)
    git(R, "worktree", "add", "-q", "-b", name, wts[name], "main")
git(wts["landed"], "commit", "-q", "--allow-empty", "-m", "pushed")
git(wts["landed"], "push", "-q", "-u", "origin", "landed")
with open(os.path.join(wts["dirty"], "f"), "w") as f:
    f.write("edit\n")
with open(os.path.join(wts["unlanded"], "g"), "w") as f:
    f.write("work\n")
git(wts["unlanded"], "add", "g")
git(wts["unlanded"], "commit", "-q", "-m", "local only")
git(R, "worktree", "lock", wts["locked"])
for name in ("landed", "dirty", "unlanded", "locked"):
    age(wts[name])
gone = os.path.join(W, "vanished")
git(R, "worktree", "add", "-q", "-b", "vanished", gone, "main")
subprocess.run(["rm", "-rf", gone], check=True)
unmounted = os.path.join(S, "mnt", "disk", "wt")
git(R, "worktree", "add", "-q", "-b", "unmounted", unmounted, "main")
subprocess.run(["rm", "-rf", os.path.join(S, "mnt")], check=True)

PL = os.path.join(HOME, ".claude", "plugins", "installed_plugins.json")
os.makedirs(os.path.dirname(PL))
plugins = {"version": 2, "plugins": {"x@y": [
    {"scope": "user", "installPath": "/c"},
    {"scope": "project", "projectPath": wts["recent"], "installPath": "/c"},
    {"scope": "project", "projectPath": os.path.join(S, "nowhere"), "installPath": "/c"},
]}}
with open(PL, "w") as f:
    json.dump(plugins, f)

# --- dry run ----------------------------------------------------------------
rc, out = run("-v")
check(rc == 0, "dry run exits 0", out)
check("would remove .claude/worktrees/landed (on origin/landed)" in out, "landed is a candidate", out)
for name, why in (("dirty", "dirty"), ("unlanded", "unlanded: 1 commit"),
                  ("recent", "touched in the last 24h"), ("locked", "locked")):
    check(f"keep .claude/worktrees/{name} -- {why}" in out, f"{name} kept for {why}", out)
check("would clear metadata" in out and "vanished" in out, "missing dir's metadata named", out)
check("keep metadata for " + unmounted in out, "unmounted parent's metadata kept", out)
check("would drop 1 project entry" in out, "one plugin entry named", out)
check(all(os.path.isdir(p) for n, p in wts.items()), "dry run removes nothing")
check(len(json.load(open(PL))["plugins"]["x@y"]) == 3, "dry run leaves plugins alone")
idx = os.path.join(R, ".git", "worktrees", "dirty", "index")
before = os.path.getmtime(idx)
run()
check(os.path.getmtime(idx) == before, "a run does not rewrite a worktree's index")

# --- delete -----------------------------------------------------------------
rc, out = run("--delete")
check(rc == 0, "--delete exits 0", out)
check(not os.path.exists(wts["landed"]), "landed worktree removed", out)
check(all(os.path.isdir(wts[n]) for n in ("dirty", "unlanded", "recent", "locked")),
      "every keeper survives", out)
check(subprocess.run(["git", "-C", R, "rev-parse", "--verify", "-q", "refs/heads/landed"],
                     env=ENV, capture_output=True).returncode == 0, "branch is left for prune-branches")
wl = subprocess.run(["git", "-C", R, "worktree", "list", "--porcelain"], env=ENV,
                    capture_output=True, text=True).stdout
check("vanished" not in wl, "metadata pruned", wl)
check(unmounted in wl and "locked" not in wl.split(unmounted, 1)[1].split("\n\n")[0],
      "unmounted metadata survives, unlocked", wl)
entries = json.load(open(PL))["plugins"]["x@y"]
check([e.get("projectPath") for e in entries] == [None, wts["recent"]], "only the gone entry dropped",
      json.dumps(entries))
undo = [l.split("undo: ", 1)[1] for l in out.splitlines() if "removed .claude/worktrees/landed" in l]
check(bool(undo), "undo printed", out)
if undo:
    subprocess.run(shlex.split(undo[0]), env=ENV, cwd="/", capture_output=True)
    check(os.path.isdir(wts["landed"]), "undo restores the worktree", undo[0])

# --- git status fails: kept, named without -v, and the run exits 1 --------
broken = os.path.join(W, "broken")
git(R, "worktree", "add", "-q", "-b", "broken", broken, "main")
age(broken)
with open(os.path.join(R, ".git", "worktrees", "broken", "index"), "wb") as f:
    f.write(b"not an index")
rc, out = run("--delete", "--no-plugins")
check(rc == 1 and os.path.isdir(broken) and "keep .claude/worktrees/broken -- git status failed:" in out,
      "unreadable worktree kept, named, exit 1", out)
subprocess.run(["rm", "-rf", broken], check=True)
git(R, "worktree", "prune", "--expire=now")

# --- fetch fails: a remote ref the remote dropped no longer counts ---------
dropped = os.path.join(W, "dropped")
git(R, "worktree", "add", "-q", "-b", "dropped", dropped, "main")
git(dropped, "commit", "-q", "--allow-empty", "-m", "pushed then dropped")
git(dropped, "push", "-q", "-u", "origin", "dropped")
git(REMOTE, "branch", "-D", "dropped")
age(dropped)
rc, out = run("-v", "--no-plugins")
check("would remove .claude/worktrees/dropped (on origin/dropped)" in out, "fresh refs: dropped is a candidate", out)
git(R, "remote", "set-url", "origin", os.path.join(S, "no-such-remote"))
rc, out = run("-v", "--no-plugins", fetch=True)
check("fetch failed" in out and "keep .claude/worktrees/dropped -- unlanded" in out,
      "fetch failed: a stale remote ref is not trusted", out)
git(R, "remote", "set-url", "origin", REMOTE)

# --- submodules: removed only when their commits are on a remote ----------
SUB = os.path.join(S, "sub.git")
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", SUB], env=ENV, check=True)
seed = os.path.join(S, "seed")
subprocess.run(["git", "clone", "-q", SUB, seed], env=ENV, check=True, capture_output=True)
git(seed, "commit", "-q", "--allow-empty", "-m", "sub base")
git(seed, "push", "-q", "origin", "HEAD:main")
withsub = os.path.join(W, "withsub")
git(R, "worktree", "add", "-q", "-b", "withsub", withsub, "main")
git(withsub, "-c", "protocol.file.allow=always", "submodule", "add", "-q", SUB, "sub")
git(withsub, "commit", "-q", "-m", "add sub")
git(withsub, "push", "-q", "-u", "origin", "withsub")
mod = os.path.join(withsub, "sub")
git(mod, "checkout", "-q", "-b", "side")
git(mod, "commit", "-q", "--allow-empty", "-m", "local only in the submodule")
git(mod, "checkout", "-q", "-")
age(withsub)
rc, out = run("--delete", "--no-plugins")
check(os.path.isdir(withsub) and "keep .claude/worktrees/withsub -- unlanded: 1 commit(s) in a submodule" in out,
      "submodule with a local-only commit kept", out)
git(mod, "branch", "-q", "-D", "side")
rc, out = run("--delete", "--no-plugins")
check(not os.path.exists(withsub), "submodule worktree with nothing local removed", out)

# --- squash-merged: two local commits, landed on main as one -------------
# The diff carries a byte that is not UTF-8, through patch-id's stdin.
sq = os.path.join(W, "squashed")
git(R, "worktree", "add", "-q", "-b", "squashed", sq, "main")
for d in (sq, R):
    for n in ("s1", "s2"):
        with open(os.path.join(d, n), "wb") as f:
            f.write(b"caf\xe9 " + n.encode() + b"\n")
    if d == sq:
        git(sq, "add", "s1"); git(sq, "commit", "-q", "-m", "s1")
        git(sq, "add", "s2"); git(sq, "commit", "-q", "-m", "s2")
git(R, "add", "s1", "s2")
git(R, "commit", "-q", "-m", "squashed (#1)")
git(R, "push", "-q", "origin", "main")
age(sq)
rc, out = run("-v", "--no-plugins")
check("would remove .claude/worktrees/squashed (squash-merged into origin/main)" in out,
      "squash-merged branch is a candidate", out)

# --- the patch-id cache: a squash landed after a warm run is still seen ---
cache = os.path.join(HOME, ".local", "state", "prune-worktrees", "patch-ids")
check(os.path.isdir(cache) and os.listdir(cache), "patch-id cache written under HOME", cache)
sq2 = os.path.join(W, "squashed2")
git(R, "worktree", "add", "-q", "-b", "squashed2", sq2, "main")
for d in (sq2, R):
    for n in ("s3", "s4"):
        with open(os.path.join(d, n), "w") as f:
            f.write(n + "\n")
        if d == sq2:
            git(sq2, "add", n); git(sq2, "commit", "-q", "-m", n)
git(R, "add", "s3", "s4"); git(R, "commit", "-q", "-m", "s3+s4 squashed (#2)")
git(R, "push", "-q", "origin", "main")
age(sq2)
rc, out = run("-v", "--no-plugins")
check("would remove .claude/worktrees/squashed2 (squash-merged into origin/main)" in out,
      "squash landed after the cache was warm is a candidate", out)

# --- two repos swept side by side: each prints whole, in repo order ------
R2 = os.path.join(HOME, "zwork")
subprocess.run(["git", "init", "-q", "-b", "main", R2], env=ENV, check=True)
git(R2, "remote", "add", "origin", REMOTE)
git(R2, "fetch", "-q", "origin")
git(R2, "worktree", "add", "-q", "-b", "z-landed", os.path.join(R2, "wt"), "origin/main")
age(os.path.join(R2, "wt"))
r = subprocess.run([sys.executable, PW, "--no-fetch", "--no-plugins", "-v", "--repo", R2, "--repo", R],
                   env=ENV, capture_output=True, text=True, cwd=S)
lines = [l.split(":", 1)[0] for l in r.stdout.splitlines() if l.startswith(("work:", "zwork:"))]
check(lines and lines == sorted(lines, key=lambda l: l != "zwork"),
      "repo lines grouped, in --repo order", r.stdout)
check("zwork: would remove wt (on origin/main)" in r.stdout and "across 2 repo(s)" in r.stdout,
      "second repo swept and counted", r.stdout)

# --- lib/gitrun.py missing: exit 3 and say so, before touching anything --
lone = os.path.join(S, "lone")
os.makedirs(os.path.join(lone, "bin"))
subprocess.run(["cp", PW, os.path.join(lone, "bin", "prune-worktrees")], check=True)
r = subprocess.run([sys.executable, os.path.join(lone, "bin", "prune-worktrees"), "--no-plugins"],
                   capture_output=True, text=True, env=dict(ENV, HOME=lone))
check(r.returncode == 3 and "lib/gitrun.py not found" in r.stderr, "missing lib exits 3", r.stderr)

subprocess.run(["rm", "-rf", S])
print(f"prune-worktrees: {'FAIL' if fails else 'ok'} ({fails} failure(s))")
sys.exit(1 if fails else 0)
