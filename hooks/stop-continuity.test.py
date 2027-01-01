#!/usr/bin/env python3
"""Tests for stop-continuity.py, the Stop hook. Run: python3 hooks/stop-continuity.test.py [Class[.test]]

Black-box: a test runs the hook as Claude Code does, a subprocess fed a Stop
payload on stdin, in a scratch HOME and TMPDIR with a fake gh first on PATH.
Each test builds its own world, so they run side by side.

A label that starts with a row's id (`7.1: ...`) is the test of that row of
stop-continuity-requirements.md; tests/test_acceptance_ids.py checks the join,
and tests/conftest.py runs its scenarios in this file's World.
"""
import concurrent.futures
import fcntl
import functools
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HOOKS = Path(__file__).resolve().parent
ROOT = HOOKS.parent
HOOK = HOOKS / "stop-continuity.py"
WORK_ITEM = ROOT / "bin" / "work-item"
sys.path.insert(0, str(ROOT / "lib"))
import lock  # noqa: E402
import testkit  # noqa: E402

GIT = shutil.which("git")  # the real one, past any stand-in a test puts on PATH
TP = str(HOOKS / "fixtures" / "friction-calm.jsonl")
SID = "stopcont-0000-1111-2222"
OTHER = "99990000-aaaa"  # a session that is never the one under test
CLOUD = {"CLAUDE_CODE_REMOTE": "true"}
CLOUD_CLONES = ("/home/user/claude_prompts_scratch", "/workspace/claude_prompts_scratch")
SIGNED = re.compile(r"^gpgsig", re.M)

# $GH_PRS is what `gh pr list` answers. $GH_LOG records each call with its
# parent's and grandparent's argv: the script that wanted the answer.
FAKE_GH = r'''#!/bin/sh
[ "${GH_FAIL:-0}" = 1 ] && { echo "gh: not logged in" >&2; exit 1; }
if [ -n "${GH_LOG:-}" ]; then
  gp=$(ps -o ppid= -p $PPID 2>/dev/null | tr -d ' ')
  echo "$* <- $(ps -o args= -p $PPID 2>/dev/null) <- $(ps -o args= -p "$gp" 2>/dev/null)" >> "$GH_LOG"
fi
case "$1 ${2:-}" in
  "pr list")    printf '%s\n' "${GH_PRS:-[]}" ;;
  "issue list") printf '%s\n' "[]" ;;
  *) exit 1 ;;
esac
'''


def read(path):
    try:
        return Path(path).read_text()
    except OSError:
        return ""


def pr_url(n):
    return f"https://github.com/o/r/pull/{n}"


def wait_for(ready, secs=60):
    """Whether ready() came true within secs."""
    deadline = time.time() + secs
    while not ready() and time.time() < deadline:
        time.sleep(0.05)
    return ready()


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------ transcript lines
def record(kind, content, **more):
    return json.dumps({"type": kind, "timestamp": "2026-09-26T12:00:00.000Z",
                       "message": {"role": kind, "model": "m", "content": content}, **more})


def typed(text, cwd):
    """An opening prompt as the desktop app records it."""
    return record("user", [{"type": "text", "text": "<system-reminder>\nWorktree path: x\n</system-reminder>\n"},
                           {"type": "text", "text": text}], origin={"kind": "human"}, cwd=str(cwd))


def reply(text, cwd):
    return record("assistant", [{"type": "text", "text": text}], uuid="a-reply", requestId="r-reply", cwd=str(cwd))


def tool_call(name, **given):
    return record("assistant", [{"type": "tool_use", "id": "t1", "name": name, "input": given}], uuid="a-tool")


def queued(text):
    return json.dumps({"type": "queue-operation", "operation": "enqueue", "content": text,
                       "timestamp": "2026-09-26T12:00:00.000Z"})


def fenced(text):
    return f"Hand-off:\n\n```\n{text}\n```"


# ------------------------------------------------------------ the scratch world
class Repo(os.PathLike):
    """A git repo under test. The identity these commands commit with is theirs
    alone: the hook finds none in the clone, as on a fresh machine."""

    def __init__(self, path, env, origin=None):
        self.path, self.env, self.origin = Path(path), env, origin
        self.git_dir = self.path / ".git"

    def __fspath__(self):
        return str(self.path)

    __str__ = __fspath__

    def __truediv__(self, rel):
        return self.path / rel

    def run(self, *args, **env):
        return subprocess.run([GIT, "-C", str(self), *args], env={**testkit.GITENV, **self.env, **env},
                              capture_output=True, text=True)

    def git(self, *args, **env):
        """What git prints; "" when it fails."""
        return self.run(*args, **env).stdout.rstrip("\n")

    def write(self, files):
        """Write {path: text}; None deletes."""
        for rel, text in files.items():
            if text is None:
                (self / rel).unlink()
            else:
                (self / rel).parent.mkdir(parents=True, exist_ok=True)
                (self / rel).write_text(text)

    def append(self, rel, text):
        with open(self / rel, "a") as fh:
            fh.write(text + "\n")

    def commit(self, msg, files, **env):
        self.write(files)
        self.git("add", "-A", "--", *files)
        self.git("commit", "-q", "-m", msg, **env)

    def push(self, *refs):
        self.git("push", "-q", "-u", "origin", *(refs or ("HEAD",)))

    def checkout(self, *args):
        self.git("checkout", "-q", *args)

    def head(self, rev="HEAD"):
        return self.git("rev-parse", "-q", "--verify", rev)

    def holds(self, rel, rev="HEAD"):
        return self.run("cat-file", "-e", f"{rev}:{rel}").returncode == 0

    def show(self, rel, rev="main"):
        """The file's text at rev; None when it is not there."""
        p = self.run("show", f"{rev}:{rel}")
        return None if p.returncode else p.stdout

    def subjects(self, n=1, rev="HEAD"):
        """The last n commits' subjects, less the date the hook puts in its own."""
        return [re.sub(r" \(.*", "", s) for s in self.git("log", f"-{n}", "--format=%s", rev).split("\n")]

    def count(self, commits):
        return int(self.git("rev-list", "--count", commits))

    def status(self):
        return self.git("status", "--porcelain")

    def refs(self, under):
        return self.git("for-each-ref", "--format=%(refname:short)", f"refs/heads/{under}").split()

    def signs_with(self, key):
        for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("gpg.format", "ssh"),
                     ("user.signingkey", key)):
            self.git("config", k, v)


class Stopped:
    """What one Stop left: its exit status, checkpoint and metrics record."""

    def __init__(self, rc, store, sid):
        self.rc, self.store, self.sid = rc, store, sid

    @property
    def checkpoint(self):
        return next(iter(sorted(self.store.glob(f"log/auto/*/*{self.sid[:8]}.md"))), None)

    @property
    def text(self):
        return read(self.checkpoint) if self.checkpoint else ""

    @property
    def verdict(self):
        m = re.search(r"^\*\*Verdict:\*\* (.*)$", self.text, re.M)
        return m[1] if m else ""

    @property
    def record(self):
        return json.loads(read(self.store / "metrics/sessions" / self.sid[:2] / f"{self.sid}.json") or "{}")

    def rows(self, kind):
        return [json.loads(ln) for ln in
                read(self.store / "metrics" / kind / self.sid[:2] / f"{self.sid}.jsonl").splitlines()]


class Items:
    """The work items in a store, each by its id."""

    def __init__(self, world, folder):
        self.world, self.folder = world, Path(folder)

    def run(self, sid, *args, **env):
        """One work-item command as session sid; its stdout."""
        return subprocess.run([sys.executable, str(WORK_ITEM), *args], capture_output=True, text=True,
                              env=self.world.env(CLAUDE_CODE_SESSION_ID=sid, WORK_ITEM_DIR=self.folder, **env)
                              ).stdout.rstrip("\n")

    def hand_off(self, sid, text, cwd):
        """Write a hand-off by command, as a session in cwd does; its item's id."""
        p = subprocess.run([sys.executable, str(ROOT / "lib/handoff.py"), "write"], input=text, cwd=cwd,
                           env=self.world.env(CLAUDE_CODE_SESSION_ID=sid, WORK_ITEM_DIR=self.folder),
                           capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
        return p.stdout.strip()

    def card(self, n, *home, by=None, done=False):
        """The n-th card another session wrote, ready or done, or claimed by session by; a later n is a newer card."""
        home = [a for h in home for a in ("--home", h)]
        item = self.run(OTHER, "create", "--id", f"17855784{n:02}99990000", *home, "--brief",
                        f"see https://example.invalid/{n}", "a card")
        for line in ("status=ready", *(("status=claimed", f"status=done evidence=https://example.invalid/{n}")
                                       if done else ())):
            self.run(OTHER, "log", item, *line.split())
        if by:
            self.run(by, "claim", item)
        return item

    def all(self):
        return sorted(p.stem for p in self.folder.glob("*.md"))

    def text(self, item):
        return read(self.folder / f"{item}.md")

    def brief(self, item):
        m = re.search(r"^## Brief[ \t]*\n(.*?)(?=^## |\Z)", self.text(item), re.M | re.S)
        return m[1].rstrip("\n") if m else ""

    def log(self, item):
        return [ln for ln in self.text(item).partition("\n## Log\n")[2].split("\n") if ln.strip()]

    def made_by(self, sid):
        """The items whose first log line is this session's. An id is never read for who made it (lib/ids.py)."""
        return [i for i in self.all() if self.log(i) and self.log(i)[0].split()[1] == sid[:8]]

    def facts(self, item, *names, **env):
        fold = dict(ln.split("=", 1) for ln in self.run(OTHER, "fold", item, **env).split("\n") if "=" in ln)
        return [fold[n] for n in names]


class World:
    """One scratch HOME and TMPDIR, the fake gh on PATH, the salvage commit
    off, and a state dir outside any git repo unless a Stop is given one."""

    def __init__(self, root):
        self.S = Path(root)
        self.HOME, self.TMPDIR, self.BIN = self.S / "home", self.S / "tmp", self.S / "bin"
        for d in (self.HOME, self.TMPDIR, self.BIN):
            d.mkdir(parents=True)
        self.GS = self.HOME / ".claude" / "state" / "global"
        self.base = dict(os.environ, HOME=str(self.HOME), TMPDIR=str(self.TMPDIR),
                         GIT_CONFIG_GLOBAL=str(self.S / "gitconfig"), GIT_CONFIG_NOSYSTEM="1",
                         CLAUDE_STOP_COMMIT="off",
                         FRICTION_SHADOW="off",  # stop-sequence.py would start a real model call
                         CLAUDE_STATE_REPO="", STOP_PUSH_BACKOFF_SECS="0",
                         PATH=f"{self.BIN}{os.pathsep}{os.environ.get('PATH', '')}")
        for k in ("GH_PRS", "GH_FAIL", "GH_LOG", "CLAUDE_CODE_REMOTE", "STOP_VERDICT_SINCE", "CI", "GITHUB_ACTIONS"):
            self.base.pop(k, None)
        # No scratch repo outlives its test, so git need not sync it to disk or tend it.
        (self.S / "gitconfig").write_text("[core]\nfsync = none\n[maintenance]\nauto = false\n[gc]\nauto = 0\n")
        self.program("gh", FAKE_GH)
        self.items = Items(self, self.GS / "items")

    def env(self, **more):
        return {**self.base, **{k: str(v) for k, v in more.items()}}

    def program(self, name, text):
        """Put a program of this name first on the hook's PATH."""
        (self.BIN / name).write_text(text)
        (self.BIN / name).chmod(0o755)

    def git_that(self, script):
        """Put a git on the hook's PATH that runs script first."""
        self.program("git", f'#!/bin/sh\n{script}\nexec {GIT} "$@"\n')

    def repo(self, name):
        """A new repo whose origin is a bare one beside it."""
        origin = Repo(self.S / f"{name}-origin.git", self.base)
        testkit.origin_and_work(origin, self.S / name)
        return Repo(self.S / name, self.base, origin)

    def clone(self, origin, name, *args):
        subprocess.run([GIT, "clone", "-q", *(args or ("-b", "main")), f"file://{origin}", str(self.S / name)],
                       env=self.base, check=True)
        return Repo(self.S / name, self.base, origin)

    def make_work(self):
        """(origin, the repo the session worked): main pushed, and claude/work one commit ahead of it, pushed too."""
        work = self.repo("work")
        work.commit("base", {"f": "one\n", "g": "one\n"})
        work.push()
        work.checkout("-b", "claude/work")
        work.commit("work", {"f": "one\ntwo\n"})
        work.push()
        return work.origin, work

    def make_state(self, name="state"):
        """A state clone, its first commit pushed."""
        repo = self.repo(name)
        repo.commit("seed", {"state/global/.seed": "seed\n",
                             ".gitignore": "state/global/metrics/metrics.json\n"})  # derived, never a record
        repo.push()
        return repo

    def key(self):
        """An ssh key that a commit can be signed with: no gpg agent needed."""
        key = self.S / "sign"
        if not key.exists():
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "t", "-f", str(key)], check=True)
        return f"{key}.pub"

    def transcript(self, *lines):
        """The fixture's first three records, then lines: a new last prompt."""
        fd, path = tempfile.mkstemp(".jsonl", dir=self.S)
        with open(fd, "w") as fh:
            fh.write("\n".join(read(TP).split("\n")[:3] + list(lines)) + "\n")
        return path

    def start(self, sid, cwd, tp=TP, pr=7, state=None, in_window=False, hook=HOOK, **env):
        """A Stop of session sid in cwd, started. pr is the branch's open one, if any. A state clone is past
        its push window, so the Stop pushes, unless in_window."""
        if pr:
            env.setdefault("GH_PRS", json.dumps([{"url": pr_url(pr)}]))
        if state:
            env.setdefault("CLAUDE_STATE_REPO", state)
            if not in_window:
                (state.git_dir / "claude-last-state-push").unlink(missing_ok=True)
        p = subprocess.Popen([sys.executable, str(hook)], env=self.env(**env), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        p.stdin.write(json.dumps({"transcript_path": str(tp), "session_id": sid, "cwd": str(cwd),
                                  "hook_event_name": "Stop"}))
        p.stdin.close()
        p.stdin = None  # communicate() would flush it
        return p

    def stop(self, sid, cwd, state=None, timeout=120, **kw):
        p = self.start(sid, cwd, state=state, **kw)
        try:
            p.communicate(timeout=timeout)
        finally:
            p.kill()
        return Stopped(p.returncode, state / "state/global" if state else self.GS, sid)


class StopTest(unittest.TestCase):
    waits = False

    def setUp(self):
        if any(os.path.isdir(d + "/.git") for d in CLOUD_CLONES):
            self.skipTest("a cloud path holds a state repo here; the hook would commit to it")
        self.w = World(testkit.tmpdir(self) / "w")
        self.origin, self.work = self.w.make_work()
        self.items = self.w.items

    def stop(self, sid=SID, cwd=None, **kw):
        return self.w.stop(sid, cwd or self.work, **kw)

    def has(self, label, pattern, text):
        self.assertRegex(text, re.compile(pattern, re.M), label)

    def hasnt(self, label, pattern, text):
        self.assertNotRegex(text, re.compile(pattern, re.M), label)


# ------------------------------------------------------------ the verdict
class Verdict(StopTest):
    def test_clean_pushed_and_homed(self):
        log = self.w.S / "gh.log"
        s = self.stop("a0b0c0d0-1111-2222-3333", GH_LOG=log)
        self.assertEqual(s.verdict, "archivable", "4.1, 6.1: clean, pushed, an open PR")
        self.assertEqual(s.record["verdict"], "archivable", "6.1: the metrics record says the same")
        self.assertGreaterEqual(s.record["verdict_at"], int(time.time()) - 60, "6.1: and when, in epoch seconds")
        self.has("the worktree is recorded for resume-list", rf"^- worktree .{re.escape(str(self.work))}.$", s.text)
        # The verdict hands the home it read to the PR lookup. claim-stamp.py's `--card` lookup is its own.
        self.assertEqual(len(re.findall(r"(?m)^pr list --head.*branch-home-gate\.py --check", read(log))), 1,
                         "6.10: gh is asked for the head once per Stop")
        item, = self.items.made_by("a0b0c0d0")
        self.assertEqual(self.items.facts(item, "home"), ["o/r#7"], "and the item still learns the PR")

        s = self.stop(pr=None)
        self.has("6.3: no home is named", r"^\*\*Verdict:\*\* not archivable: no PR and no pointer", s.text)
        self.assertRegex(self.stop(pr=None, GH_FAIL=1).verdict, "^not archivable: branch home unverified",
                         "6.8: cannot verify is never a pass")
        self.work.commit("unpushed", {"f": "three\n"})
        self.work.append("f", "four")
        self.assertEqual(self.stop().verdict, "not archivable: worktree dirty, 1 commit(s) unpushed",
                         "6.2: dirty, then unpushed")

    def test_outside_a_repo_and_a_workflow_worker(self):
        # A worker's transcript sits one level below the flat agent files.
        tp = self.w.transcript()
        worker = Path(tp).with_suffix("") / "subagents/workflows/wf_x/agent-w1.jsonl"
        worker.parent.mkdir(parents=True)
        worker.write_text(record("assistant", [{"type": "text", "text": "ok"}], requestId="wf-r1", isSidechain=True))
        nogit = self.w.S / "nogit"
        nogit.mkdir()
        s = self.stop(cwd=nogit, tp=tp, pr=None)
        self.assertEqual(s.record["verdict"], "not archivable: not a git repo", "no branch to name")
        self.assertEqual(s.record["subagent_turns"], 1, "a worker under subagents/workflows/ is counted")

    def test_where_the_commits_are(self):
        work = self.work

        def verdict():
            return self.stop().verdict
        work.checkout("-b", "claude/never-pushed")
        work.commit("local only", {"f": "five\n"})
        self.assertEqual(verdict(), "not archivable: `claude/never-pushed` has no upstream (never pushed)",
                         "6.4: never pushed is a reason")
        work.checkout("-b", "claude/fresh", "main")
        self.assertEqual(verdict(), "archivable", "6.5: no upstream, but nothing ahead: nothing to strand")
        work.checkout("--detach", "origin/claude/work")
        self.assertEqual(verdict(), "archivable", "6.6: detached on a remote branch")
        work.commit("detached only", {"f": "six\n"})
        self.assertEqual(verdict(), "not archivable: detached HEAD, no upstream to compare against",
                         "6.6: detached off any remote branch")
        # As `mergify stack push` leaves it: @{u} is main, the commit on a stack/ branch.
        work.checkout("-b", "claude/stacked", "main")
        work.git("branch", "-u", "origin/main")
        work.commit("stacked", {"f": "seven\n"})
        self.assertEqual(verdict(), "not archivable: 1 commit(s) unpushed", "on no remote branch")
        work.git("push", "origin", "claude/stacked:refs/heads/stack/claude-stacked")
        self.assertEqual(verdict(), "archivable", "6.7: pushed to stack/, though @{u} is main")

    def test_a_live_claim_on_the_branchs_card(self):
        mine = "6a6a6a6a-0000-1111-2222"
        self.items.card(1, "o/r#7", by=mine)
        self.assertEqual(self.stop(mine).verdict, "archivable", "6.11: the session's own claim is no reason")
        self.items.card(2, "o/r#8", by="6b6b6b6b-0000")
        (self.w.TMPDIR / f"claude-stop-last.{mine}").unlink()
        self.assertEqual(self.stop(mine, pr=8).verdict, "not archivable: session live", "6.11: another session's is")

    def test_a_pr_lookup_that_just_missed(self):
        self.work.append("f", "unsaved")  # so the verdict never asks for the home: a gh call is the lookup's
        sid, log = "9a9a9a9a-0000-1111-2222", self.w.S / "gh.log"

        def calls():
            log.write_text("")
            self.stop(sid, pr=None, GH_LOG=log)
            return read(log)
        self.assertIn("pr list --head", calls(), "with nothing known, the lookup asks")
        self.assertEqual(calls(), "", "9.6: a miss under ten minutes old: no gh call of any kind")
        os.utime(self.w.TMPDIR / f"claude-pr-miss.{sid}", (0, 0))
        self.assertIn("pr list --head", calls(), "past ten minutes it asks again")


# ------------------------------------------------------------ hand-offs
class HandOff(StopTest):
    def last_stop_was(self, sid, secs):
        """Put the stamp of sid's last Stop secs further back: what follows is read against it, to the second."""
        path = self.w.TMPDIR / f"claude-stop-last.{sid}"
        last = json.loads(path.read_text())
        ago = time.gmtime(time.time() - secs)
        path.write_text(json.dumps({**last, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", ago)}))

    def commit_later(self, name):
        """A commit the reflog dates a second from now: after the last Stop, whose stamp is to the second."""
        self.work.commit(name, {name: f"{name}\n"}, GIT_COMMITTER_DATE=f"{int(time.time()) + 1} +0000")

    def test_written_by_command(self):
        a, b = "a1a2a3a4-0000-1111-2222", "b1b2b3b4-0000-1111-2222"
        for case, sid, link, pr in (("no PR", "c1c2c3c4-0000-1111-2222", "https://example.invalid/card", None),
                                    ("its PR linked", a, pr_url(7), 7)):
            had = self.items.all()
            item = self.items.hand_off(sid, f"Finish it.\nlink: {link}\nmodel: sonnet\nuntil: a line in it", self.work)
            before = self.items.text(item)
            for nth in ("first", "second"):
                self.stop(sid, pr=pr)
                self.assertEqual(self.items.text(item), before, f"9.12: {case}: the {nth} Stop leaves it as written")
                self.assertEqual(self.items.all(), sorted([*had, item]), f"9.12: {case}: and makes none beside it")
        self.assertEqual(self.items.hand_off(a, f"Finish the lexer.\nlink: {pr_url(7)}", self.work), item,
                         "a later hand-off goes to the same item")
        self.stop(a)
        self.assertEqual(self.items.brief(item).split("\n")[0], "Finish the lexer.", "and the newer one stands")
        self.assertEqual(self.items.facts(item, "status"), ["ready"])

        # The next session holds it: nothing the old one does touches it.
        self.items.run(b, "claim", item)
        before, had = self.items.text(item), self.items.all()
        self.commit_later("late")
        self.stop(a)
        self.assertEqual(self.items.text(item), before, "14.15: a held hand-off stands, though the old session commits")
        self.assertEqual(self.items.all(), had, "14.15: and nothing is minted beside it")
        self.stop(a, tp=self.w.transcript(typed("go", self.work), reply(fenced("Again.\nlink: o/r#7"), self.work)))
        self.assertEqual(self.items.text(item), before, "nor by a fence in the old session's last reply")
        self.assertFalse((self.w.GS / "pickup").exists(), "9.11: a Stop makes no pickup file")

    # A session that hands off and then does the work itself claims the item, or a second session picks it up too.
    SELF = "e1e2e3e4-0000-1111-2222"

    def handed(self, link):
        """A hand-off that stood at this session's last Stop."""
        item = self.items.hand_off(self.SELF, f"Finish it.\nlink: {link}\nmodel: sonnet", self.work)
        self.stop(self.SELF)
        self.assertEqual(self.items.facts(item, "status"), ["ready"], "handed off, no commit since: ready")
        return item

    def test_own_work_under_the_pr(self):
        item = self.handed(pr_url(7))
        brief = self.items.brief(item)
        self.commit_later("parser")
        s = self.stop(self.SELF, GH_FAIL=1)  # the PR an earlier Stop found is still this branch's
        self.assertEqual(self.items.facts(item, "status", "holder"), ["claimed", self.SELF[:8]],
                         "9.15: a commit on the hand-off's PR branch claims the item")
        self.assertEqual(self.items.brief(item), brief, "the hand-off's text is kept")
        self.has("9.15: the checkpoint says why",
                 rf"^{item} claimed: this session committed under its own hand-off's link$", s.text)
        self.stop(self.SELF, tp=self.w.transcript(typed("and now the lexer", self.work)))
        self.assertEqual(self.items.facts(item, "status"), ["claimed"], "a new prompt does not hand it back")
        self.assertEqual(self.items.hand_off(self.SELF, "Write the lexer.\nlink: lexer", self.work), item,
                         "9.16: a new hand-off over the claimed one is the same item")
        self.stop(self.SELF)
        self.assertEqual(self.items.facts(item, "status"), ["ready"], "9.16: there to pick up")
        self.assertEqual(self.items.brief(item).split("\n")[0], "Write the lexer.")

    def test_what_counts_as_own_work(self):
        # Each case: the link, a commit that is not its work, one that is.
        self.work.commit("lexer dir", {"lexer/.keep": ""})
        for link, beside, under in (("lexer", "unrelated", "lexer/a"), ("claude/work", None, "branchwork"),
                                    ("https://github.com/o/r/issues/9", "triage", None)):
            item = self.handed(link)
            for path, want in ((beside, "ready"), (under, "claimed")):
                if path:
                    self.commit_later(path)
                    self.stop(self.SELF)
                    self.assertEqual(self.items.facts(item, "status"), [want], f"link {link}, a commit of {path}")
        self.assertEqual(self.items.all(), [item], "one item through all of it")

    def test_work_that_is_not_the_hand_offs(self):
        self.work.checkout("-b", "base", "main")
        self.work.commit("base side", {"f": "base side\n"})
        self.work.checkout("claude/work")
        self.stop(self.SELF)
        minted, = self.items.made_by(self.SELF)
        self.last_stop_was(self.SELF, 5)
        self.work.commit("before", {"before": "x\n"})
        item = self.items.hand_off(self.SELF, f"Finish it.\nlink: {pr_url(7)}", self.work)
        self.assertEqual(item, minted, "the hand-off goes to the item the session's Stop minted")
        self.stop(self.SELF)
        self.assertEqual(self.items.facts(item, "status"), ["ready"], "a commit before the hand-off is what it hands off")
        self.work.git("merge", "-q", "base")
        later = f"{int(time.time()) + 1} +0000"
        self.work.write({"f": "resolved\n"})
        self.work.git("add", "f")
        self.work.git("commit", "-q", "--no-edit", GIT_COMMITTER_DATE=later)
        self.assertIn("commit (merge)", self.work.git("reflog", "-n1", "--format=%gs"))
        self.stop(self.SELF)
        self.assertEqual(self.items.facts(item, "status"), ["ready"], "nor is a conflict with base, cleared by hand")

    def test_own_work_under_a_fence_the_stop_wrote(self):
        # gh takes a second, as it may: the hand-off is written that long after the Stop began.
        self.w.program("gh", FAKE_GH.replace("\n", "\nsleep 1.1\n", 1))
        self.stop(self.SELF, tp=self.w.transcript(
            typed("go", self.work), reply(fenced("Finish it.\nlink: claude/work"), self.work)))
        item, = self.items.all()
        self.assertEqual(self.items.facts(item, "status"), ["ready"])
        self.commit_later("more")
        self.stop(self.SELF, tp=self.w.transcript(typed("do it here", self.work), reply("Done.", self.work)))
        self.assertEqual(self.items.facts(item, "holder"), [self.SELF[:8]], "its own commit since claims it")

    # A hand-off given only in the chat, as a bare fence in the last reply.
    FENCE = "Finish the parser.\nlink: o/r#3\nmodel: sonnet\neffort: low"

    def made(self, sid, *lines, pr=None):
        """The items made by a Stop after these transcript lines."""
        had = self.items.all()
        self.said = self.stop(sid, tp=self.w.transcript(*lines), pr=pr)
        return [i for i in self.items.all() if i not in had]

    def test_given_as_a_fence(self):
        sid, work = "bb22bb22-0000-1111-2222", self.work
        self.assertEqual(self.made(sid, typed("build the parser\nthen test it", work),
                                   reply("Done. Try it:\n\n```\nmake\n```", work)), [], "a fence that is no hand-off")
        self.assertEqual(self.said.record["last_prompt"], "build the parser", "the prompt, its reminder dropped")
        last = reply(f"Past the rung.\n\n**Hand-off** (Sonnet):\n\n```\n{self.FENCE}\n```\n", work)
        item, = self.made(sid, queued("```\nPick up o/r#5.\nlink: o/r#5\n```"), last)
        self.assertEqual(self.said.record["last_prompt"], "Pick up o/r#5.", "a prompt all fence keeps its first line")
        self.assertTrue(self.items.brief(item).startswith(self.FENCE), "9.13: the fence is the item's brief")
        self.assertEqual(self.items.facts(item, "status", "holder", "owner", "model", "effort"),
                         ["ready", "", "agent", "sonnet", "low"], "9.13: ready, with the model and effort it names")
        self.has("9.13: the checkpoint names the item", rf"^{item}: written from the last reply$", self.said.text)

        before = self.items.text(item)
        for case, lines in (("the same reply again", [last]),
                            ("a reply with no fence", [last, typed("now the lexer", work), reply("Done.", work)]),
                            ("a turn with no reply", [last, typed("now the lexer", work), tool_call("Bash")])):
            self.assertEqual(self.made(sid, *lines), [], f"{case}: no second item")
            self.assertEqual(self.items.text(item), before, f"{case}: the first is left as it is")
        self.assertEqual(self.made("af99af99-0000", last, typed("now", work), tool_call("Bash")), [],
                         "an earlier turn's fence is not this turn's")
        nested = "Run this:\n```bash\nmake test\n```\nlink: o/r#4"
        self.assertEqual(self.made(sid, typed("go", work), reply(f"Hand-off:\n\n````\n{nested}\n````\n", work)), [],
                         "a newer fence goes to the session's one hand-off")
        self.assertTrue(self.items.brief(item).startswith(nested), "and keeps the fence inside it whole")

    def test_a_fence_never_replaces_a_written_or_held_one(self):
        last = reply(fenced(self.FENCE), self.work)
        own = self.items.hand_off("ad88ad88-0000", "The model's own.\nlink: https://example.invalid/1", self.work)
        before = self.items.text(own)
        self.assertEqual(self.made("ad88ad88-0000", last), [], "a hand-off written by command: no item beside it")
        self.assertEqual(self.items.text(own), before, "and it stands")

        holder = "dd44dd44-0000-1111-2222"
        card = self.items.card(1, by=holder)
        item, = self.made(holder, last)
        self.assertTrue(self.items.brief(item).startswith(self.FENCE), "9.14: a holder's fence is an item of its own")
        self.assertEqual(self.items.brief(card), "see https://example.invalid/1", "9.14: the held one keeps its brief")
        self.assertEqual(self.items.facts(card, "status", "holder"), ["claimed", holder[:8]], "9.14: and its claim")
        self.assertEqual(self.made(holder, last), [], "and a second Stop makes no third")

    def test_a_fence_linking_the_held_prs_item(self):
        holder = "dd44dd44-0000-1111-2222"
        held = self.items.card(1, "o/r#7", by=holder)
        for nth, text in enumerate(("Merge it.", "Tag it.")):  # the second while it holds its own first
            before = self.items.brief(held)
            item, = self.made(holder, reply(fenced(f"{text}\nlink: {pr_url(7)}"), self.work), pr=7)
            self.assertEqual(self.items.brief(item).split("\n")[0], text, f"{nth}: the fence is an item of its own")
            self.assertEqual(self.items.brief(held), before, f"{nth}: the held item keeps its brief")
            self.assertEqual(self.items.facts(held, "holder"), [holder[:8]], f"{nth}: and its claim")
            self.items.run(holder, "claim", item)
            held = item

    def test_a_fence_is_redacted_and_capped(self):
        secrets = ("abcdef" + "123456789", "abcdefghijklmnop" + "1234", "keybody" + "line1")
        text = "\n".join(["Do it:", "export api_" + f"key={secrets[0]}",
                          f"curl -H 'Authorization: Bearer {secrets[1]}'",
                          "-----BEGIN RSA " + "PRIVATE KEY-----", f"MIIEpAIBAAKCAQEA{secrets[2]}",
                          "-----END RSA " + "PRIVATE KEY-----", "x" * 9000])
        item, = self.made("ba11ba11-0000", reply(fenced(text), self.work))
        for secret in secrets:
            self.assertNotIn(secret, self.items.text(item), "redacted like a prompt")
        text, link = self.items.brief(item).split("\nCheckpoint: ")
        self.assertLessEqual(len(text), 8100, "capped")
        self.assertTrue((self.items.folder / re.fullmatch(r"\[checkpoint\]\((.*)\)", link)[1]).is_file(),
                        "with no link of its own, it gets its session's checkpoint")

    def test_redaction_on_an_older_python(self):
        # Before 3.11 there is no tomllib: faked by one that will not import.
        old, newer, value = self.w.S / "old", self.w.S / "newer", "abcdef" + "123456789"
        old.mkdir()
        newer.mkdir()
        (old / "tomllib.py").write_text("raise ModuleNotFoundError('tomllib')\n")
        (newer / "python3.99").symlink_to(sys.executable)
        tp = self.w.transcript(reply(fenced(f"Finish it.\npassword: {value}\nlink: o/r#3"), self.work))
        errors = self.w.GS / "metrics/hook-errors"

        def stop(sid, dirs):
            s = self.stop(sid, tp=tp, pr=None, PYTHONPATH=old, REDACTION_PYTHON_DIRS=dirs)
            self.assertTrue(s.record and s.text, "the record and the checkpoint are written")
            return s.text
        stop("0a11da11-0000", newer)
        item, = self.items.all()
        self.assertIn("password: [redacted]", self.items.brief(item), "a newer Python takes the secret out")
        self.assertFalse(errors.exists(), "and nothing is traced")
        self.has("with none, the checkpoint says why", r"^failed: Unavailable: text left out: .*3\.11",
                 stop("0b22db22-0000", self.w.S / "none"))
        self.assertEqual(self.items.all(), [item], "the text is not kept")
        row = json.loads(read(errors / "0b/0b22db22-0000.jsonl"))
        self.assertEqual((row["hook"], row["stage"]), ("stop-continuity", "hand-off"), "the next session's start is told")
        for f in self.w.GS.rglob("*"):
            self.assertNotIn(value, read(f), f"no secret in {f}")

    def test_the_repo_an_item_names(self):
        # A session that ends in the state repo is named for where it worked.
        state, work = self.w.make_state(), self.work
        last = reply(fenced("Tidy the board.\nlink: https://example.invalid/1"), state)
        for sid, lines, repo, why in (
                ("cc33cc33", [typed("tidy", work), last], "work", "having worked in another repo"),
                ("dd44dd44", [typed("tidy", state), last], "state", "having worked only there"),
                ("ee55ee55", [typed("tidy", state), reply("Looked.", work), last], "state",
                 "a repo outside the folder it started in is not taken: git would run there")):
            self.stop(sid, cwd=state, tp=self.w.transcript(*lines), pr=None, state=state)
            items = Items(self.w, state / "state/global/items")
            item, = items.made_by(sid)
            self.assertRegex(items.text(item).split("\n")[0], rf"\b{repo}: Tidy the board\.", why)


# ------------------------------------------------------------ the session's item
class SessionItem(StopTest):
    """Requirements section 14. Session ids start with eight hex, as real ones do."""
    A, B = "a1b2c3d4-0000-1111-2222", "d1d2d3d4-0000-1111-2222"

    def test_minted_on_a_pr(self):
        items = self.items
        s = self.stop(self.A)
        item, = items.made_by(self.A)
        self.assertEqual(items.log(item)[0].split()[1:4], [self.A[:8], "status=open", "owner=agent"],
                         "14.1: one item, its first log line status=open from this session")
        self.assertEqual(items.facts(item, "home"), ["o/r#7"], "14.5: the PR is its home")
        self.assertEqual(items.brief(item), f"{s.record['last_prompt']}\n\nPR: {pr_url(7)}",
                         "14.6: the brief is the last prompt's first line, then the PR")
        self.has("14.1: the checkpoint names it", rf"^{item}: minted, home=o/r#7$", s.text)
        self.hasnt("14.4: the hook writes no status=ready", "status=ready", items.text(item))

        before = items.text(item)
        self.stop(self.A)
        self.stop(self.A, tp=self.w.transcript(queued("pick up the fixture work and finish it")))
        self.assertEqual(items.all(), [item], "14.2: later Stops mint no second item")
        self.assertEqual(items.text(item), before, "14.2, 14.6: nor write it, though the prompt is new")

        s = self.stop(self.B)
        self.assertEqual(items.all(), [item], "14.10: a second session on the PR mints nothing")
        self.has("14.10: the PR's item gets its stop line", r" d1d2d3d4 stop$", items.text(item))
        self.has("14.10: the checkpoint names it", rf"^{item} \(homed\): stop$", s.text)
        before = items.text(item)
        self.stop(self.B)
        self.assertEqual(items.text(item), before, "14.10: once, while nothing changes")

        card = items.card(1, by=self.A)
        self.stop(self.A)
        self.has("mint, then claim: the claimed item gets the line", r" a1b2c3d4 stop home=o/r#7$", items.text(card))
        self.assertEqual(items.text(item), before, "mint, then claim: the minted one is not written")
        self.assertEqual(items.made_by(self.A), [item], "mint, then claim: still one minted")

    def test_no_pr_then_a_hand_off_then_a_pr(self):
        items, sid = self.items, "c9c8c7c6-0000-1111-2222"
        s = self.stop(sid, pr=None)
        self.assertEqual(items.all(), [], "14.11: no PR and no hand-off: no item")
        self.has("14.11: the checkpoint says why", r"^no item: no PR, and the session wrote no hand-off$", s.text)
        text = "Finish it.\nlink: https://example.invalid/card\nmodel: sonnet\neffort: low"
        item = items.hand_off(sid, text, self.work)
        before = items.text(item)
        self.stop(sid, pr=None)
        self.assertEqual((items.all(), items.text(item)), ([item], before), "9.12: the hand-off is the one item, as written")
        self.assertEqual(items.brief(item), text, "14.6: its brief is the whole hand-off, not the prompt")
        self.assertEqual(items.facts(item, "status", "home", "model", "effort", "until"),
                         ["ready", "", "sonnet", "low", ""], "14.6: with the model and effort it names")
        os.utime(self.w.TMPDIR / f"claude-pr-miss.{sid}", (0, 0))  # the lookup's miss is kept ten minutes
        for _ in range(2):
            self.stop(sid, pr=12)
            self.assertEqual(items.facts(item, "status", "home"), ["ready", "o/r#12"], "14.5: a later PR is its home")
            self.assertEqual(len(items.log(item)), before.count("\n20") + 1, "14.2: logged once")
        self.assertEqual(items.brief(item), text, "14.6: its brief is unchanged")

        beside = items.hand_off("c5c6c7c8-0000", text, self.work)
        before = items.text(beside)
        self.stop("c5c6c7c8-0000", pr=12)
        self.assertEqual(items.text(beside), before, "14.10: a hand-off whose PR has an item takes no home")
        self.assertEqual(items.all(), sorted([item, beside]), "14.10: and nothing is minted beside it")

    def test_a_hand_offs_headers_and_holder(self):
        items = self.items
        taken = items.hand_off("f1f2f3f4-0000", "Finish it.\nlink: https://example.invalid/c\nuntil: 2026-12-31", self.work)
        items.run(OTHER, "claim", taken)
        before = items.text(taken)
        self.stop("f1f2f3f4-0000", pr=None)
        self.assertEqual((items.all(), items.text(taken)), ([taken], before),
                         "14.15: taken before the first Stop: left to its holder, and no second item")
        self.assertEqual(items.facts(taken, "until"), ["2026-12-31"], "14.6: a one-word until: is the item's until")
        text = "Ship it.\nlink: https://example.invalid/c\nModel: opus · Effort: high\nuntil: the lexer lands"
        event = items.hand_off("f5f6f7f8-0000", text, self.work)
        self.stop("f5f6f7f8-0000", pr=None)
        self.assertEqual(items.brief(event), text, "14.6: an until: that is an event stays in the brief")
        self.assertEqual(items.facts(event, "model", "effort", "until"), ["opus", "high", ""], "14.6: and is no fact")

        homed = items.card(1, "o/r#7")
        self.assertEqual(items.hand_off("c1c2c3c4-0000", f"Merge it.\nlink: {pr_url(7)}", self.work), homed,
                         "14.16: a hand-off linking a PR goes onto that PR's item")
        self.stop("c1c2c3c4-0000", pr=None)
        self.assertEqual(items.made_by("c1c2c3c4"), [], "14.16: and makes none of its own")
        self.assertEqual(items.brief(homed).split("\n")[0], "Merge it.", "14.16: the PR's item carries it")

    def test_a_pr_whose_item_is_done(self):
        items = self.items
        done = items.card(1, "o/r#9", done=True)
        before = items.text(done)
        s = self.stop(self.A, pr=9)
        self.assertEqual((items.all(), items.text(done)), ([done], before), "14.13: nothing minted, nothing written")
        self.has("14.13: the checkpoint says so", rf"^{done} \(homed, done\): unchanged$", s.text)

        # An older open item beside a newer done one. The store refuses a second create at a home with an open
        # item, so the older takes its home in a later line, as a claimed item does.
        older, newer = items.card(2), items.card(3, "o/r#11", done=True)
        items.run(OTHER, "log", older, "home=o/r#11")
        before = items.text(newer)
        s = self.stop(self.B, pr=11)
        self.assertEqual(items.made_by(self.B), [], "14.10: an open item beside a done one: nothing minted")
        self.has("14.10: the open one gets the stop line", r" d1d2d3d4 stop$", items.text(older))
        self.has("14.10: the checkpoint names it", rf"^{older} \(homed\): stop$", s.text)
        self.assertEqual(items.text(newer), before, "14.10: the done one is untouched")

    def test_a_claimed_item(self):
        items, sid = self.items, "b5b6b7b8-0000-1111-2222"
        card = items.card(1, by=sid)
        for nth in ("first", "second"):
            self.stop(sid)
            self.assertEqual(items.all(), [card], f"14.3: the {nth} Stop mints nothing")
            self.assertEqual([ln.partition(" ")[2] for ln in items.log(card)].count("b5b6b7b8 stop home=o/r#7"), 1,
                             f"14.3: after the {nth}, one line of this session's, the PR its home")
        self.assertEqual(items.brief(card), "see https://example.invalid/1", "14.3: its brief is left alone")

        # Quiet for a quarter of the lapse, a Stop writes again: a reader on another machine sees only these lines.
        def lapsed():
            return items.facts(card, "holder_stale", WORK_ITEM_STALE_SECS=600)
        path, n = items.folder / f"{card}.md", len(items.log(card))
        past = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 20 * 60))
        path.write_text(re.sub(r"^\d{4}-\d\d-\d\dT\S+(?= [0-9a-f]{8} )", past, read(path), flags=re.M))
        self.assertEqual(lapsed(), ["yes"], "14.3: twenty minutes quiet reads as lapsed")
        for _ in range(2):
            self.stop(sid)
            self.assertEqual(len(items.log(card)), n + 1, "14.3: the next Stop refreshes it, once")
        self.assertEqual(lapsed(), ["no"], "14.3: and it reads held")

    def test_what_is_no_reason_to_mint_or_write(self):
        s = self.stop("e5e6e7e8-0000", tp=self.w.transcript(queued("-h")), pr=8)
        self.has("a last prompt that is one dash-led word is a value, not a flag", r"^\d{10}e5e6e7e8\w{4}: minted, home=o/r#8$", s.text)
        own = self.items.run("a5a6a7a8-0000", "create", "--brief", "see https://example.invalid/4", "its own card")
        before = self.items.text(own)
        self.has("a card the session wrote is not its mint", r"^no item: ", self.stop("a5a6a7a8-0000", pr=None).text)
        self.assertEqual(self.items.text(own), before, "and nothing is written onto it")
        self.has("a session id that is not hex is skipped, and said", r"^skipped: session id ", self.stop().text)

    def test_in_the_state_commit_or_fails_open(self):
        state = self.w.make_state()
        items = Items(self.w, state / "state/global/items")
        self.stop(self.A, state=state)
        item, = items.made_by(self.A)
        self.assertTrue(state.holds(f"state/global/items/{item}.md"), "14.8: the item is in this Stop's state commit")

        # The store refuses the write: items/ is a file.
        shutil.rmtree(items.folder)
        items.folder.write_text("not a directory\n")
        s = self.stop("e1e2e3e4-0000", state=state, tp=self.w.transcript(reply(fenced("Finish it."), self.work)))
        self.assertEqual(s.rc, 0, "14.7: refused: exit 0")
        self.assertEqual(state.origin.subjects(rev="main"), ["State: work session e1e2e3e4"], "14.7: refused: committed, pushed")
        for part in ("Hand-off", "Session item"):
            self.has(f"14.7: refused: the checkpoint says why under {part}",
                     rf"^## {part}\n\nfailed: work-item create refused: ", s.text)
        # The step itself crashes: a python3 that dies on it, and only on it.
        self.w.program("python3", '#!/bin/sh\ncase "$1" in *stop-item.py) exit 139 ;; esac\n'
                                  f'exec {shutil.which("python3")} "$@"\n')
        s = self.stop("f1f2f3f4-0000", state=state)
        self.assertEqual(s.rc, 0, "14.7: crashed: exit 0")
        self.assertEqual(state.origin.subjects(rev="main"), ["State: work session f1f2f3f4"], "14.7: crashed: committed, pushed")
        self.has("14.7: crashed: the checkpoint says it did not run", r"^failed: stop-item.py did not run$", s.text)

    def test_the_records_it_replaced(self):
        """No claim stamp is touched, no floor block written to a curia, no Resume block carried, no pickup file."""
        sid, w = "8a8a8a8a-0000-1111-2222", self.w
        w.program("gh", load("claim_stamp_suite", HOOKS / "claim-stamp.test.py").STUB)  # comments in a store on disk
        store = w.S / "store"
        (store / "comments").mkdir(parents=True)
        env = {"CLAIM_STORE": store, "CLAIM_REFRESH_SECS": 0}
        subprocess.run([sys.executable, str(HOOKS / "claim-stamp.py"), "claim", "-C", str(self.work), sid],
                       env=w.env(GH_PRS=json.dumps([{"url": pr_url(7)}]), **env), capture_output=True)
        stamp, = (store / "comments").glob("*.json")
        stamp.write_text(re.sub(r"epoch=[0-9]+", "epoch=1", read(stamp)))
        kept = {stamp: read(stamp)}
        for name in ("new-question/digest.md", "old-question/thread.md"):
            path = w.GS / "curia" / name
            path.parent.mkdir(parents=True)
            kept[path] = "# Curia: a question\n\n## Where this stands\n\nModel text.\n"
            path.write_text(kept[path])
        tp = w.transcript(queued("confer new-question, then confer old-question, then confer no-such-question"))
        item = self.items.hand_off(sid, f"Finish it.\nlink: {pr_url(7)}", self.work)

        for text, want in (("unsaved\n", "not archivable: worktree dirty"), ("one\ntwo\n", "archivable")):
            self.work.write({"f": text})
            s = self.stop(sid, tp=tp, **env)
            self.assertEqual(re.findall(r"(?m)^\*\*Verdict:\*\* (.*)$", s.text), [want], "4.1: exactly one verdict line")
            there = [*(store / "comments").glob("*.json"), *(w.GS / "curia").glob("*/*")]
            self.assertEqual({p: read(p) for p in there}, kept, f"14.9: {want}: the stamp and the curiae are untouched")
            self.hasnt(f"14.9: {want}: no Resume block is carried", r"^## Resume", s.text)
            self.assertFalse((w.GS / "pickup").exists(), f"14.9: {want}: no pickup file")
            self.assertEqual(self.items.facts(item, "status"), ["ready"], "the hand-off waits in the session's item")
            with open(s.checkpoint, "a") as fh:  # as an older hook's session left one
                fh.write("\n## Resume\n\n- next: Finish it\n- link: o/r#7\n")
        listed = subprocess.run([str(ROOT / "bin/pickup-list")], capture_output=True, text=True,
                                env=w.env(HOOK_DIR=HOOKS, WORK_ITEM_DIR=self.items.folder)).stdout
        self.assertIn(item, listed, "and pickup-list, which /pickup reads, lists it")


# ------------------------------------------------------------ the salvage
class Salvage(StopTest):
    """What a session left uncommitted goes to its own wip/ ref, never the branch its pull request is on."""
    WIP = f"wip/{SID}"

    def setUp(self):
        super().setUp()
        self.work.signs_with(self.w.key())  # so that only a refusal stops the commit

    def tips(self):
        return self.work.head(), self.origin.head("claude/work"), self.origin.head(self.WIP)

    def salvage(self, **env):
        return self.stop(CLAUDE_STOP_COMMIT="on", **env).text

    def refused(self, status, **env):
        """The checkpoint of a Stop that committed and pushed nothing, and left the files as they were."""
        before = self.tips()
        text = self.salvage(**env)
        self.assertEqual((self.tips(), self.work.status()), (before, status), "nothing moved")
        return text

    def salvaged(self, status):
        """The checkpoint of a Stop that moved the wip ref, and nothing else."""
        head, branch, wip = self.tips()
        text = self.salvage()
        self.assertEqual(self.tips()[:2], (head, branch), "the branch is where it was, here and on origin")
        self.assertNotIn(self.origin.head(self.WIP), ("", wip), "origin has a new wip commit")
        self.assertEqual(self.work.head(f"{self.WIP}^"), head, "which sits on the branch's head")
        self.assertEqual(self.work.status(), status, "the files are still uncommitted in the tree")
        return text

    def undo(self):
        self.work.checkout("--", ".")

    def test_to_the_wip_ref(self):
        work, said = self.work, f"salvaged to `{self.WIP}` and pushed it"
        work.append("f", "dirty")
        self.assertIn(said, self.salvaged(" M f"), "7.1: a dirty tree is salvaged")
        self.assertEqual(self.origin.show("f", self.WIP), "one\ntwo\ndirty\n", "7.1: with the uncommitted content")
        self.assertRegex(work.git("cat-file", "-p", self.WIP), SIGNED, "7.1: signed")
        work.append("f", "dirtier")
        self.assertIn(said, self.salvaged(" M f"), "7.2: a second Stop moves the ref")
        self.assertEqual(self.origin.show("f", self.WIP), "one\ntwo\ndirty\ndirtier\n", "7.2: to what is there now")

        work.git("config", "--unset", "user.signingkey")
        work.git("config", "--unset", "gpg.format")
        self.assertIn("refused: commit failed (hook or signing)", self.refused(" M f"), "7.3: no key: never unsigned")
        for name in ("GITHUB_ACTIONS", "CI"):  # a bot's checkout is dirty by construction
            self.assertIn("refused: running under CI", self.refused(" M f", **{name: "true"}), f"7.4: {name}")

    def test_a_revert_of_the_branchs_own_work(self):
        # A tool writing from a stale copy puts base's version back over what the branch changed.
        self.work.write({"f": "one\n"})
        self.assertIn("refused: the working tree puts `origin/main`'s version back over this branch's changes to: f ",
                      self.refused(" M f"), "7.5: put back to base: refused, the file named")
        self.work.append("g", "a real edit")
        self.assertIn("that is a revert, not new work", self.refused(" M f\n M g"), "7.5: beside a real edit: still")
        self.undo()
        self.work.write({"f": "one\ntwo, differently\n"})
        self.assertIn("salvaged to", self.salvaged(" M f"), "7.6: edited to neither version: new work")
        self.undo()
        self.work.checkout("main")
        self.work.commit("accented", {"café.txt": "base\n"})
        self.work.push()
        self.work.checkout("claude/work")
        self.work.git("merge", "-q", "main")
        self.work.commit("change it", {"café.txt": "branch\n"})
        self.work.push()
        self.work.write({"café.txt": "base\n"})
        self.has("7.5: a name git would quote is checked too", r"^refused: the working tree puts .* changes to: café\.txt ",
                 self.salvage())

    def test_untracked_files(self):
        # A worktree made before upstream deleted a file keeps it, untracked, for the rest of its life.
        work = self.work
        work.commit("add stale", {"stale.txt": "history\n"})
        work.commit("remove stale", {"stale.txt": None})
        work.push()
        work.write({"stale.txt": "history\n"})
        work.append("f", "dirty")
        self.has("7.7: a stale leftover: refused, the path named",
                 r"^refused: untracked path\(s\) were tracked .* stale\.txt$", self.refused(" M f\n?? stale.txt"))
        self.undo()
        work.write({"stale.txt": "new content\n"})
        self.assertIn("salvaged to", self.salvaged("?? stale.txt"), "7.8: the same path with new bytes is new work")
        self.assertEqual(self.origin.show("stale.txt", self.WIP), "new content\n", "7.8: and on the wip ref")

        # The remote moves on without this checkout.
        other = self.w.clone(self.origin, "other", "-b", "claude/work")
        other.commit("newer", {"g": "newer\n"})
        other.push()
        self.assertIn("refused: `claude/work` is 1 commit(s) behind `origin/claude/work`", self.refused("?? stale.txt"),
                      "7.9: behind origin: refused")

    def test_secret_shaped_files(self):
        # The ref is pushed. A credential new since HEAD stays on disk and is named, and the rest is salvaged.
        work = self.work
        secrets = [".env", ".env.local", "id_ed25519", "x.pem", "x.key", "ID_RSA", "sub/secrets/token",
                   "sub/secrets/id_rsa.pub", ".aws/credentials", ".docker/config.json"]
        ordinary = ["id_ed25519.pub", ".env.example", "new-work.txt"]
        work.write(dict.fromkeys(secrets + ordinary, "hunter2\n"))
        work.git("add", ".env")  # staged by the session, it is no less new
        work.git("add", "-N", "x.key")
        untracked = {f"?? {p.split('/')[0]}{'/' * ('/' in p)}" for p in secrets}
        text = self.salvaged("\n".join(sorted(untracked | {f"?? {p}" for p in ordinary}, key=str.encode)))
        on_wip = self.origin.git("ls-tree", "-r", "--name-only", self.WIP).split("\n")
        self.assertEqual(sorted(on_wip), sorted(["f", "g", *ordinary]), "only the ordinary files are on the wip ref")
        for p in secrets:
            self.has(f"{p} is named as held back", rf"held back as secret-shaped.*`{re.escape(p)}`", text)
        work.write(dict.fromkeys(ordinary))
        text = self.refused("\n".join(sorted(untracked, key=str.encode)))
        self.has("nothing else dirty: nothing salvaged, and they are still named",
                 r"^nothing salvaged: every uncommitted file is secret-shaped; held back .*`x\.pem`", text)
        self.assertEqual(work.git("diff", "--cached", "--name-only"), "", "and nothing is left staged")

    def test_checkouts_it_never_touches(self):
        work = self.work
        work.append("f", "unsaved")
        self.hasnt("7.15: switched off: no commit and no note", r"^## Stop-commit$",
                   self.stop(CLAUDE_STOP_COMMIT="off").text)
        self.assertEqual(self.tips()[2], "", "7.15: and no wip ref")
        self.salvage(HOME=work)
        self.has("7.10: the checkout is $HOME: refused", r"^refused: checkout is \$HOME \(yadm gate\)",
                 Stopped(0, work / ".claude/state/global", SID).text)
        shutil.rmtree(work / ".claude")
        work.checkout("-b", "feature")
        self.has("7.12: neither a claude/ branch nor under .claude/worktrees/: refused",
                 r"^refused: .* does not look Claude-made$", self.refused(" M f"))
        for branch, args in (("main", ("-f", "main")), ("master", ("-b", "master")), ("HEAD", ("--detach",))):
            work.checkout(*args)
            work.append("f", "unsaved")
            self.has(f"7.11: on {branch}: refused, the work left in place",
                     rf"^refused: on `{branch}`; uncommitted work left in place$", self.refused(" M f"))
        work.checkout("-f", "claude/work")
        work.append("f", "unsaved")
        work.git("remote", "remove", "origin")
        self.has("7.13: no origin: refused", r"^refused: no origin remote$", self.refused(" M f"))

        # Shallow, and its origin gone, so the history cannot be fetched.
        self.work = self.w.clone(self.origin, "thin", "--depth", "1", "--no-single-branch", "-b", "claude/work")
        self.work.signs_with(self.w.key())
        self.work.append("f", "unsaved")
        self.origin.path.rename(self.w.S / "gone.git")
        self.has("7.14: shallow and cannot unshallow: refused", r"^refused: repo is shallow and could not be unshallowed",
                 self.salvage())
        self.assertEqual((self.work.status(), self.work.refs("wip/")), (" M f", []), "7.14: left as it was")


# ------------------------------------------------------------ the state repo
G = "state/global/"
COMMITTED = f"State: work session {SID[:8]}"  # the subject of this session's state commit


class StateTest(StopTest):
    def setUp(self):
        super().setUp()
        self.state = self.w.make_state()

    def state_stop(self, state=None, sid=SID, **kw):
        return self.stop(sid, state=state or self.state, **kw)

    @functools.cached_property
    def other(self):
        """Another machine's clone."""
        return self.w.clone(self.state.origin, "other")

    def theirs(self, files, msg="theirs"):
        """The other machine commits files and pushes."""
        self.other.git("pull", "-q", "--rebase")
        self.other.commit(msg, files)
        self.other.push()

    def fresh(self, name):
        return self.w.clone(self.state.origin, name)

    def assert_even(self, clone, label):
        clone.git("fetch", "-q", "origin", "main")
        self.assertEqual((clone.git("symbolic-ref", "--short", "HEAD"), clone.head()),
                         ("main", clone.head("FETCH_HEAD")), f"{label}: on main and even with origin")

    def assert_quiet(self, clone, label):
        """Nothing half-done: no conflict, no stopped rebase or merge, nothing set aside."""
        self.assertEqual(clone.git("ls-files", "-u"), "", f"{label}: no conflict left")
        for name in ("rebase-merge", "rebase-apply", "MERGE_HEAD", "claude-pull-aside"):
            self.assertFalse((clone.git_dir / name).exists(), f"{label}: no {name} left")


class StateCommit(StateTest):
    def test_committed_and_pushed(self):
        # macOS ships no flock(1): the lock is lib/lock.py's, and a flock that fails like a missing one is never run.
        called = self.w.S / "flock-called"
        self.w.program("flock", f"#!/bin/sh\ntouch {called}; exit 127\n")
        self.state.write({G + "items/1790000000d654192b.md": "an item\n"})
        self.state_stop()
        self.assertEqual(self.state.origin.subjects(rev="main"), [COMMITTED], "5.2: no flock: committed and pushed")
        self.assertTrue(self.state.holds(G + "items/1790000000d654192b.md"), "12.2: a new item is in it")
        self.assertFalse(called.exists(), "flock was never run")
        held = self.state.git_dir / "claude-state-push.lock"
        self.assertTrue(held.exists() and not lock.held(held), "5.2: the push lock is the clone's own, and released")

    def test_signed_when_the_clone_has_a_key(self):
        self.state.signs_with(self.w.key())
        self.state_stop()
        self.assertEqual(self.state.subjects(), [COMMITTED])
        self.assertRegex(self.state.git("cat-file", "-p", "HEAD"), SIGNED, "12.1: a key: signed")
        plain = self.fresh("plain")
        s = self.state_stop(plain)
        self.assertEqual(plain.subjects(), [COMMITTED], "12.1: no key: committed all the same")
        self.assertNotRegex(plain.git("cat-file", "-p", "HEAD"), SIGNED, "12.1: no key: unsigned")
        self.assertEqual(s.verdict, "archivable", "12.1: and no failure")

        broken, head = self.fresh("broken"), self.state.origin.head("main")
        broken.signs_with(self.w.S / "no-such-key")
        s = self.state_stop(broken, sid="b4b4b4b4-0000")
        self.assertEqual(broken.head(), head, "12.4: signing fails: no unsigned commit")
        self.assertIn(os.path.relpath(s.checkpoint, broken), broken.git("diff", "--cached", "--name-only").split("\n"),
                      "12.4: the state stays staged")
        self.assertEqual(s.verdict, "not archivable: state-repo commit failed", "12.4: and the verdict says so")

    def test_nothing_to_commit_or_a_filter_missing(self):
        state = self.state
        state.commit("attributes", {".gitattributes": "*.enc filter=x\n"})
        head = state.head()
        s = self.state_stop()
        self.assertEqual(state.head(), head, "11.1: a filter this clone lacks: no state commit")
        self.has("11.1: the checkpoint says so", r"^\*\*NOT COMMITTED\*\*", s.text)
        self.assertEqual(s.verdict, "not archivable: state repo not committed (git filter `x` unconfigured)",
                         "11.1: and the verdict names the filter")
        state.git("config", "filter.x.clean", "cat")
        self.state_stop()
        self.assertEqual(state.subjects(), [COMMITTED], "once it is configured, the same clone commits")

        idle = self.w.make_state("idle")
        idle.commit("not yet pushed", {".gitignore": "state/global/*\n"})  # so a Stop leaves nothing to commit
        self.assertEqual(self.state_stop(idle).verdict, "archivable")
        self.assertEqual(idle.subjects(), ["not yet pushed"], "12.3: nothing changed: no commit")
        self.assertEqual(idle.origin.subjects(rev="main"), ["seed"], "12.3: and no push")

    def test_paths_outside_state(self):
        """A second commit takes them through the clone's own pre-commit scan; what it cannot take is named."""
        state = self.state
        state.commit("ignore", {".gitignore": "scratch/\n"})
        scan = state.git_dir / "hooks/pre-commit"
        scan.parent.mkdir(exist_ok=True)
        scan.write_text("#!/bin/sh\n! git diff --cached --name-only -z | xargs -0 -r grep -l FAKE-LEAK -- >/dev/null 2>&1\n")
        scan.chmod(0o755)
        state.git("config", "stopContinuity.preCommitGate", "true")
        clone = re.escape(f"Clone: `{socket.gethostname()}:{state}`")

        def staged():
            return state.git("diff", "--cached", "--name-only")
        state.write({"drafts/note.md": "a draft\n", "scratch/x": "ignored\n", "drafts/big.bin": ""})
        os.truncate(state / "drafts/big.bin", 5 * 1024 * 1024 + 1)
        s = self.state_stop()
        self.assertEqual(state.subjects(2), [f"{COMMITTED} files", COMMITTED], "12.5: two commits, state/ first")
        self.assertEqual((state.holds("drafts/note.md"), state.holds("drafts/note.md", "HEAD~1")), (True, False),
                         "12.5: a new file outside state/ is in the second only")
        self.assertFalse(state.holds("scratch/x"), ".gitignore is respected")
        self.assertEqual((state.holds("drafts/big.bin"), staged()), (False, ""), "12.6: over 5 MB: neither committed nor staged")
        first = state.show(os.path.relpath(s.checkpoint, state), "HEAD~1")
        self.has("12.6: the checkpoint names it and why", r"^- `drafts/big\.bin` — over 5 MB$", first)
        self.has("12.6: and its clone, in the first commit", f"^{clone}$", first)

        state.write({"drafts/leak.md": "token FAKE-LEAK\n", G + "later.md": "later\n"})
        s = self.state_stop()
        self.assertTrue(state.holds(G + "later.md"), "12.6: the scan refuses: the state/ commit stands")
        self.assertEqual(state.subjects(), [COMMITTED], "12.6: and is the last one")
        self.assertEqual((state.holds("drafts/leak.md"), staged()), (False, ""), "12.6: neither committed nor staged")
        for line in (r"- `drafts/leak\.md` — the second commit refused", r"- `drafts/big\.bin` — over 5 MB", clone):
            self.assertEqual(len(re.findall(f"(?m)^{line}$", s.text)), 1, f"12.6: the checkpoint says, once: {line}")
        self.assertEqual(s.text.count("## Held back"), 1, "one section for both reasons")

        # In the cloud the verdict, set before the second commit, called the state repo dirty.
        state.write({"drafts/leak.md": None, "drafts/big.bin": None, "drafts/cloud.md": "cloud\n"})
        s = self.state_stop(**CLOUD)
        self.assertTrue(state.holds("drafts/cloud.md"), "cloud: the draft is committed")
        self.assertTrue(s.verdict, "cloud: there is a verdict")
        self.assertNotIn("state repo dirty", s.text, "cloud: which no longer says so")
        self.assertNotIn("Held back", s.text, "nothing held back: no section")

        for gate in ("undeclared", "declared, with no hook"):
            if gate == "undeclared":
                state.git("config", "--unset", "stopContinuity.preCommitGate")
            else:
                state.git("config", "stopContinuity.preCommitGate", "true")
                scan.unlink()
            state.write({"drafts/ungated.md": f"{gate}\n", G + "later.md": f"{gate}\n"})
            s = self.state_stop()
            self.assertEqual(state.subjects(), [COMMITTED], f"gate {gate}: the state/ commit only")
            self.assertEqual((state.holds("drafts/ungated.md"), staged()), (False, ""), f"gate {gate}: not the file")
            self.has(f"gate {gate}: the checkpoint says why",
                     r"^- `drafts/ungated\.md` — no pre-commit gate in this clone$", s.text)

    def stopped_rebase(self, name):
        """A clone whose `pull --rebase` stopped on a conflict."""
        clone = self.fresh(name)
        self.theirs({G + f"{name}.txt": "theirs\n"})
        clone.commit("ours", {G + f"{name}.txt": "ours\n"})
        clone.git("pull", "-q", "--rebase")
        self.assertTrue((clone.git_dir / "rebase-merge/head-name").is_file(), "the setup left one stopped")
        return clone

    def test_a_clone_it_must_not_commit_to(self):
        marked, side, rebase = self.fresh("marked"), self.fresh("side"), self.stopped_rebase("rebase")
        # As an autostash pop that conflicted leaves it: `add` would mark it resolved.
        marked.write({G + "marked.txt": "<<<<<<< Updated upstream\na\n=======\nb\n>>>>>>> Stashed changes\n"})
        side.checkout("-b", "side", "--track", "origin/main")
        rebase.git("add", "state")  # its conflict resolved, the person has yet to continue
        for clone, why in ((marked, "conflict markers in state/global/marked.txt"), (side, "clone on side, not main"),
                           (rebase, "rebase-merge in progress")):
            head, main = clone.head(), self.state.origin.head("main")
            s = self.state_stop(clone)
            self.assertEqual(clone.head(), head, f"{why}: nothing committed")
            self.assertEqual(self.state.origin.head("main"), main, f"{why}: nothing pushed")
            self.assertIn(why, s.verdict, f"{why}: the verdict says so")
        self.assertEqual(self.state.origin.refs("side"), [], "nor another branch pushed")
        self.assertTrue((rebase.git_dir / "rebase-merge").is_dir(), "a person's rebase is left alone")
        # A line of seven `=` alone underlines a heading.
        self.state.write({G + "setext.md": "Summary\n=======\n\ntext\n"})
        self.state_stop()
        self.assertTrue(self.state.holds(G + "setext.md"), "a heading's underline is no conflict")

    def test_what_a_killed_git_left(self):
        locked, stale, own = self.fresh("locked"), self.fresh("stale"), self.stopped_rebase("own")
        index_lock = locked.git_dir / "index.lock"
        index_lock.write_text("")
        os.utime(index_lock, (time.time() - 3600,) * 2)
        # Killed before it began, a rebase leaves only its autostash, which no `rebase --abort` clears.
        stale.write({G + ".seed": "dirty\n"})
        stash = stale.git("stash", "create")
        stale.checkout("--", ".")
        (stale.git_dir / "rebase-merge").mkdir()
        (stale.git_dir / "rebase-merge/autostash").write_text(stash + "\n")
        stale.write({"untracked-keep.txt": "keep\n"})
        (own.git_dir / "claude-pull-running").write_text("1\n")  # an older hook's mark on its own pull
        for clone, pushes in ((locked, True), (stale, True), (own, False)):
            name = clone.path.name
            clone.write({G + f"after-{name}.txt": "x\n"})
            self.state_stop(clone, sid=f"{name}-0000-1111")
            self.assertTrue(clone.holds(G + f"after-{name}.txt"), f"{name}: cleared, and the Stop's commit made")
            self.assertEqual(clone.git("symbolic-ref", "HEAD"), "refs/heads/main", f"{name}: on main")
            self.assert_quiet(clone, name)
            if pushes:
                self.assert_even(clone, name)
        self.assertFalse(index_lock.exists(), "the stale lock is gone")
        self.assertIn(stash, stale.git("stash", "list", "--format=%H"), "the autostash is kept")
        self.assertTrue((stale / "untracked-keep.txt").is_file(), "and so are untracked files")


class StatePush(StateTest):
    def test_from_the_harnesss_branch_in_the_cloud(self):
        # Its refspec maps only the harness's branch, so main is fetched by name; its clone dies with the VM,
        # so the push window never holds a push back.
        cloud = self.w.clone(self.state.origin, "cloud", "--single-branch", "-b", "main")
        cloud.checkout("-b", "claude/harness")
        for moved in (False, True):
            if moved:
                cloud.git("config", "remote.origin.fetch", "+refs/heads/claude/harness:refs/remotes/origin/claude/harness")
                cloud.git("update-ref", "-d", "refs/remotes/origin/main")
                self.theirs({G + "moved.txt": "moved\n"})
            (cloud.git_dir / "claude-last-state-push").write_text(f"{int(time.time())}\n")
            s = self.state_stop(cloud, sid=f"cccc333{int(moved)}-0000", in_window=True, **CLOUD)
            self.assertTrue(self.state.origin.holds(os.path.relpath(s.checkpoint, cloud), "main"),
                            f"13.3: a push a moment ago, main moved {moved}: pushed to main all the same")
            self.assertEqual(self.state.origin.refs("claude/"), [], "and to no claude/ branch")
            self.assert_even(cloud, "parked, so the harness sees nothing unpushed")
            if not moved:
                self.assertEqual(s.verdict, "archivable", "13.3: and archivable")

    def test_a_conflict_with_origin(self):
        state = self.state
        self.theirs({G + "both.txt": "theirs\n"})
        state.write({G + "both.txt": "ours\n"})
        s = self.state_stop(**CLOUD)
        self.assert_quiet(state, "conflict")
        self.assertFalse((state.git_dir / "rebase-merge").exists(), "13.4: no rebase left in progress")
        for said in (s.verdict, s.record["verdict"]):
            self.assertEqual(said, "not archivable: state-repo push failed", "13.5: cloud: the failed push is a reason")
        # On a machine that keeps its clone, the commit is the promise, and it held.
        state.write({G + "twin.txt": "twin\n"})
        s = self.state_stop()
        self.assertEqual(state.origin.subjects(rev="main"), ["theirs"], "13.6: local: the push failed too")
        for said in (s.verdict, s.record["verdict"]):
            self.assertEqual(said, "archivable", "13.6: local: and the verdict stands")
        fetched = (state.git_dir / "FETCH_HEAD").stat().st_mtime_ns
        state.write({G + "more.txt": "more\n"})
        self.state_stop(in_window=True)
        self.assertTrue(state.holds(G + "more.txt"))
        self.assertEqual((state.git_dir / "FETCH_HEAD").stat().st_mtime_ns, fetched,
                         "13.6: the next Stop in the window does not try again")

    def test_an_untracked_file_where_origin_has_one(self):
        # git refuses to check a file out over an untracked one. It is set aside, and put back as a local change.
        state, aside = self.state, self.state.git_dir / "claude-pull-aside"
        for path, text in (("99999/drafts/left.md", "left\n"), ("99998/drafts/superseded.md", "stale\n")):
            (aside / path).parent.mkdir(parents=True)  # a killed run's leftovers
            (aside / path).write_text(text)
        state.write({"drafts/superseded.md": "on disk\n"})
        state.commit("adds", {"drafts/replayed.md": "first\n"})
        state.commit("deletes", {"drafts/replayed.md": None})
        state.write({"drafts/replayed.md": "again\n"})
        self.theirs({"drafts/live.json": "theirs\n"})
        state.write({"drafts/live.json": "ours\n"})
        self.state_stop()
        self.assert_even(state, "collision")
        self.assert_quiet(state, "collision")
        self.assertEqual(read(state / "drafts/live.json"), "ours\n", "13.7: the local bytes are back")
        self.assertIn(" M drafts/live.json", state.status(), "13.7: as a local change")
        self.assertEqual(read(state / "drafts/replayed.md"), "again\n", "so for a path its own commits added and deleted")
        self.assertEqual(read(state / "drafts/left.md"), "left\n", "13.8: a killed run's leftover is put back")
        self.assertEqual(read(state / "drafts/superseded.md"), "on disk\n", "13.8: never over a newer copy on disk")

        # No catch-up follows when origin has not moved, nor when the push fails: what was aside comes back anyway.
        (aside / "99997/drafts").mkdir(parents=True)
        (aside / "99997/drafts/late.md").write_text("late\n")
        self.theirs({G + "clash.txt": "theirs\n", "drafts/aside.md": "theirs\n"})
        state.write({G + "clash.txt": "ours\n", "drafts/aside.md": "ours\n"})
        self.state_stop()
        self.assertEqual(state.origin.subjects(rev="main"), ["theirs"], "a real conflict: not pushed")
        self.assertIn("?? drafts/aside.md", state.status(), "the file is still untracked")
        self.assertEqual((read(state / "drafts/aside.md"), read(state / "drafts/late.md")), ("ours\n", "late\n"),
                         "13.8: with its own bytes, the leftover back")
        self.assert_quiet(state, "real conflict")

    def test_a_detached_head(self):
        # A killed rebase left HEAD detached: every Stop committed onto no branch, while main held commits of its own.
        state, text = self.state, "{}\ntwo\nthree\nfour\n{}\n"
        state.commit("shared", {G + "shared.txt": text.format("one", "five")})
        state.push()
        state.commit("stranded on main", {G + "stranded.txt": "x\n", G + "shared.txt": text.format("ONE", "five")})
        state.checkout("--detach", "origin/main")
        state.commit("on no branch", {G + "detached.txt": "x\n"})
        self.theirs({G + "elsewhere.txt": "x\n"})
        state.write({G + "shared.txt": text.format("one", "FIVE")})  # the Stop's own, of a file main changed too
        self.state_stop()
        self.assert_even(state, "detached")
        for name in ("stranded", "detached", "elsewhere"):
            self.assertTrue(state.origin.holds(G + f"{name}.txt", "main"), f"{name}.txt reached origin")
        self.assertEqual(state.origin.show(G + "shared.txt"), text.format("ONE", "FIVE"), "and so did both edits")
        self.assertEqual(state.refs("rescue/"), [], "no rescue branch left")

        # Where the two lines conflict, main's commits stay on a rescue branch.
        state.commit("main's side", {G + "both.txt": "main's\n"})
        state.checkout("--detach", "origin/main")
        state.commit("detached side", {G + "both.txt": "detached\n"})
        s = self.state_stop()
        rescue, = state.refs("rescue/main-*")
        self.assertEqual(state.subjects(rev=rescue), ["main's side"], "it holds main's commit")
        self.assertEqual(state.git("symbolic-ref", "HEAD"), "refs/heads/main", "back on main")
        self.assert_quiet(state, "conflicted reattach")
        self.assertIn(f"main's commits kept on {rescue}", s.verdict, "the verdict names it")
        self.assertIn(f"`{rescue}`", s.text, "and the checkpoint")

    def test_the_window(self):
        """One push in five minutes from a clone, by a stamp no other machine's commits can move."""
        state, tracked = self.state, G + ".last-state-push"  # where the stamp once was
        state.commit("old stamp", {tracked: "1\n"})

        def pushed():
            return sum(s.startswith(COMMITTED) for s in state.origin.subjects(99, "main"))
        self.state_stop()
        self.assertEqual(pushed(), 1, "the first Stop pushes")
        self.assertNotIn(tracked, state.status(), "and leaves the tracked tree clean")
        self.theirs({tracked: "0\n"}, "peer stamp")
        state.git("pull", "-q", "--rebase", "--autostash")
        for n in ("two", "three"):
            state.write({G + f"{n}.txt": n})
            self.state_stop(in_window=True)
        self.assertEqual(state.origin.subjects(rev="main"), ["peer stamp"],
                         "13.1, 13.2: in the window, a pull since: nothing pushed")
        self.assertEqual(state.count("origin/main..main"), 2, "13.1: each committed")
        stamp = state.git_dir / "claude-last-state-push"
        stamp.write_text("1\n")
        self.state_stop(in_window=True)
        self.assertEqual(pushed(), 4, "past it, the next Stop carries every held commit")
        self.assertGreater(int(read(stamp)), 1, "and stamps the clone's git dir")
        # The stamp's path never comes from git, whose silence would put it at the filesystem's root.
        self.w.git_that('case "$*" in *rev-parse*--absolute-git-dir*) exit 1 ;; esac')
        state.write({G + "five.txt": "five\n"})
        self.state_stop(in_window=True)
        self.assertEqual(pushed(), 4, "with no git dir answered, the window still holds")


class RescueMerge(StateTest):
    """A merge the hook starts is never left in progress in the tree every session writes to."""
    CONFLICTS, CLEAN = "rescue/main-000000000000", "rescue/main-111111111111"

    def setUp(self):
        """main beside two rescue branches: one conflicts, one merges cleanly into a file the Stop never commits."""
        super().setUp()
        state, both = self.state, G + "both.txt"
        state.commit("base", {both: "base\n", "notes.txt": "base\n"})
        state.checkout("-b", self.CONFLICTS)
        state.commit("main-side", {both: "main's\n"})
        state.checkout("-b", self.CLEAN, "main")
        state.commit("main-side, clean", {"notes.txt": "main's\n"})
        state.checkout("main")
        state.commit("detached-side", {both: "detached\n"})
        state.push()
        self.merges = self.w.S / "merges"
        self.w.git_that(f"""[ "$1" = merge ] && echo "$*" >> {self.merges}
[ "$1" = merge-tree ] && [ -n "$OLD_GIT" ] && exit 129
[ "$1" = merge ] && [ -n "$PERSON_MERGES" ] && \
  {GIT} -c user.name=p -c user.email=p@example.invalid merge -q --no-edit "$PERSON_MERGES\"""")

    def test_what_merges_cleanly(self):
        state, tip = self.state, self.state.head(self.CLEAN)
        self.state_stop()
        merge, = read(self.merges).splitlines()
        self.assertRegex(merge, r"^merge -q --ff-only \w+$", "the one merge is a fast-forward")
        self.assertEqual(state.head(f"{merge.split()[-1]}^2"), tip, "to a merge commit built off the tree")
        self.assertIn("main-side, clean", state.subjects(9, "origin/main"), "its commit reached main")
        self.assertEqual(state.refs("rescue/"), [self.CONFLICTS], "the one that conflicts is kept")
        self.assertEqual((read(state / "notes.txt"), read(state / G / "both.txt")), ("main's\n", "detached\n"))
        self.assert_quiet(state, "clean")
        state.write({G + "next.txt": "x\n"})
        self.state_stop()
        self.assertTrue(state.holds(G + "next.txt"), "and the next Stop commits")

    def test_what_stops_it(self):
        state, both = self.state, [self.CONFLICTS, self.CLEAN]
        head = state.head()
        self.state_stop(OLD_GIT=1)
        self.assertEqual((read(self.merges), state.refs("rescue/")), ("", both), "git before 2.38: no merge started")
        self.assertEqual(state.git("rev-list", "--merges", f"{head}..HEAD"), "", "and none made")
        state.write({"notes.txt": "a session's, uncommitted\n"})
        self.state_stop()
        self.assertEqual(read(state / "notes.txt"), "a session's, uncommitted\n", "an uncommitted file keeps its bytes")
        self.assertEqual(state.refs("rescue/"), both, "and both branches are kept")
        self.assert_quiet(state, "dirty")
        state.checkout("--", "notes.txt")

        # A person's own merge, started as the hook is about to fast-forward, then found by the next Stop.
        self.state_stop(PERSON_MERGES=self.CONFLICTS)
        head = state.head()
        s = self.state_stop()
        self.assertEqual(read(state.git_dir / "MERGE_HEAD").strip(), state.head(self.CONFLICTS), "theirs is left alone")
        self.assertTrue(state.git("ls-files", "-u"), "with its conflicts")
        self.assertEqual(state.refs("rescue/"), both, "the clean branch is kept")
        self.assertEqual(state.head(), head, "nothing is committed over it")
        self.assertIn("state repo not committed", s.verdict, "and the verdict says so")


class TwoMachines(StateTest):
    """The push builds its commit on origin's tip, off the tree: no pull, no stash, every appended line kept."""
    LOG = G + "commits.jsonl"
    HERE, THERE = "aaaa1111-0000-1111-2222", "bbbb2222-0000-1111-2222"

    def setUp(self):
        super().setUp()
        self.state.commit("base", {self.LOG: '{"n":"seed"}\n', "notes.txt": "base\n"})
        self.state.push()

    def logged(self):
        return sorted(re.findall(r'"n":"(\w+)"', self.state.origin.show(self.LOG)))

    def test_appends_to_one_log(self):
        here, there = self.state, self.other
        there.signs_with(self.w.key())
        # The other machine's push lands between this Stop's fetch and its push.
        there.commit("theirs", {self.LOG: '{"n":"seed"}\n{"n":"b"}\n'})
        self.w.git_that(f'[ "$1" = push ] && mkdir {self.w.S}/once 2>/dev/null && {GIT} -C {there} push -q origin main')
        here.append(self.LOG, '{"n":"a"}')
        self.state_stop(here, self.HERE)
        self.assertEqual(self.logged(), ["a", "b", "seed"], "refused once, it merges and pushes again: each line, once")
        self.assertRegex(here.origin.subjects(rev="main")[0], "^State: merge ")
        self.assertEqual(here.origin.head("main^1"), there.head(), "a merge onto origin's tip")
        self.assert_even(here, "the one that merged")

        here.append(self.LOG, '{"n":"a2"}')
        there.append(self.LOG, '{"n":"b2"}')
        self.state_stop(here, self.HERE)
        self.state_stop(there, self.THERE)
        self.assertEqual(self.logged(), ["a", "a2", "b", "b2", "seed"], "one after the other: each line, once")
        self.assert_even(there, "the one that merged")
        self.assertEqual(read(there / self.LOG), self.state.origin.show(self.LOG), "and its tree has them all")
        self.assertRegex(self.state.origin.git("cat-file", "-p", "main"), SIGNED, "its merge is signed, as it has a key")
        for c in (here, there):
            self.assertEqual(c.git("stash", "list"), "", "nothing was ever stashed")

        # One side deletes the log: no line-wise answer, so nothing is pushed.
        self.theirs({self.LOG: None})
        here.append(self.LOG, '{"n":"a3"}')
        self.state_stop(here, self.HERE)
        self.assertEqual(self.state.origin.subjects(rev="main"), ["theirs"], "modify/delete: nothing pushed")
        self.assert_quiet(here, "modify/delete")

    def test_an_uncommitted_file_origin_changed(self):
        state = self.state
        self.theirs({"notes.txt": "theirs\n"})
        state.write({"notes.txt": "a session's, uncommitted\n", G + "new.txt": "x\n"})
        s = self.state_stop()
        self.assertEqual(read(state / "notes.txt"), "a session's, uncommitted\n", "it keeps its bytes")
        self.assertEqual(state.git("stash", "list"), "", "and is never stashed")
        self.assertTrue(state.origin.holds(G + "new.txt", "main"), "the Stop's commit still landed")
        self.assertEqual(state.origin.show("notes.txt"), "theirs\n", "origin's edit stands")
        self.assert_quiet(state, "uncommitted")
        self.has("the checkpoint says the clone is behind, and why", r"^\*\*BEHIND ORIGIN\*\*.*\n.*`notes\.txt`", s.text)
        self.assertIn("clone behind origin, a local change in the way (notes.txt)", s.verdict, "and the verdict")

    def test_a_pickup_item_both_wrote(self):
        """Which side of an old pickup file stands. Section 9's rule, asked of pickup_side() itself, then of one push."""
        def item(second, status, prompt, body=""):
            return (f"status: {status}\nupdated: 2026-01-01T00:00:{second:02}Z\nsession: cafef00d\n"
                    f"prompt: {prompt}\n---\n{body or prompt}\n")
        side = load("stop_continuity", HOOK).pickup_side
        for case, base, theirs, ours, keep in (
                ("no base, both open: the later", None, (2, "open", "p"), (1, "open", "p"), "theirs"),
                ("both open: the later", (1, "open", "p"), (2, "open", "p"), (3, "open", "p"), "ours"),
                ("a take, then a stale open rewrite", (1, "open", "p"), (3, "open", "p"), (2, "taken", "p"), "ours"),
                ("a release of a taken item", (1, "taken", "p"), (3, "taken", "p"), (2, "open", "p"), "ours"),
                ("a take, then a new prompt", (1, "open", "p"), (2, "taken", "p"), (3, "open", "new"), "ours"),
                ("a new prompt, then a take", (1, "open", "p"), (3, "taken", "p"), (2, "open", "new"), "theirs"),
                ("a release, its stamp the later", (1, "taken", "p"), (3, "open", "p"), (2, "taken", "p"), "theirs"),
                ("a hand-off taken, then a new prompt", (1, "open", "p"), (2, "taken", "p", "hand-off"),
                 (3, "open", "new"), "theirs"),
                ("done, then a stale taken rewrite", (1, "taken", "p", "hand-off"), (3, "taken", "p", "hand-off"),
                 (2, "done", "p"), "ours"),
                ("both changed a done item: taken over open", (1, "done", "p"), (3, "open", "p"), (2, "taken", "p"), "ours"),
                ("a take, the other side's hand-off kept", (1, "open", "p"), (2, "taken", "p"),
                 (3, "open", "p", "hand-off"), (2, "taken", "p", "hand-off"))):
            want = {"theirs": theirs, "ours": ours}.get(keep, keep)
            got = side(item(*base).encode() if base else b"", item(*theirs).encode(), item(*ours).encode())
            self.assertEqual(got.decode(), item(*want), case)

        path = G + "pickup/2026-01-01T00-00-cafef00d.md"
        self.theirs({path: item(3, "open", "p")})
        self.state.write({path: item(2, "taken", "p")})
        self.state_stop()
        self.assertEqual(self.state.origin.show(path), item(2, "taken", "p"), "a push settles it by that rule")
        self.assert_even(self.state, "pickup item")

    def state_push(self, clone):
        """bin/state-push, which drives the hook's own push and says how it went."""
        p = subprocess.run([sys.executable, str(ROOT / "bin/state-push")], text=True, capture_output=True,
                           env=self.w.env(CLAUDE_STATE_REPO=clone), timeout=120)
        return p.returncode, p.stdout + p.stderr

    def live_file_case(self, name, theirs, ours, want):
        """Origin's side and the local side of one push, then what origin holds of want's paths, or None when the
        push must refuse. What else each side pushed lands with it."""
        here = self.w.make_state(name)
        here.commit("base", {**self.BASE, ".gitattributes": f"{self.UNION} merge=union\n"})
        here.push()
        there = self.w.clone(here.origin, f"{name}-there")
        there.commit("theirs", {**theirs, G + "items/theirs.md": "theirs\n"})
        there.push()
        here.commit("ours", {**ours, G + "items/ours.md": "ours\n"})
        tips = here.origin.head("main"), here.head()
        rc, said = self.state_push(here)
        if want is None:
            self.assertEqual(rc, 1, f"refused: {said}")
            self.assertIn("not pushed (no commit to push: a conflict", said)
            self.assertEqual((here.origin.head("main"), here.head(), here.status()), (*tips, ""), "nothing moved")
            return
        self.assertEqual(rc, 0, f"pushed: {said}")
        want = {self.CARD: self.BASE[self.CARD], **want, G + "items/theirs.md": "theirs\n", G + "items/ours.md": "ours\n"}
        self.assertEqual({p: here.origin.show(p) for p in want}, want, "what origin holds")
        self.assert_even(here, name)
        there.commit("later", {G + "items/later.md": "later\n"})
        rc, said = self.state_push(there)
        self.assertEqual(rc, 0, f"the other clone's next sync: {said}")
        self.assertEqual({p: there.origin.show(p) for p in want}, want, "changes none of it")
        self.assertEqual((there / self.LIVE).exists(), want.get(self.LIVE) is not None, "and its tree agrees")

    LIVE, LIVE_B, LIVE_C = (f"{G}metrics/live/{x[0] * 2}/{x}.nag.json" for x in ("a1", "b1", "b2"))
    CARD, UNION = G + "items/x.md", G + "items/both.md"  # the union driver merges UNION, as it does every real card
    NAG = "".join(f'"k{i}": {i},\n' for i in range(20))  # alike, so git sees a rename
    BASE = {LIVE: NAG, CARD: "brief\n1\n2\n3\n", LOG: '{"n":"seed"}\n', UNION: "seed\n"}

    def test_a_live_metrics_file_one_clone_deleted(self):
        """It stays deleted, and a conflict on a record beside it still stops the push."""
        live, other, third, card, union, log, nag = (self.LIVE, self.LIVE_B, self.LIVE_C, self.CARD, self.UNION,
                                                     self.LOG, self.NAG)
        edit, grown, gone = nag.replace('"k1": 1', '"k1": 9'), self.BASE[card] + "4\n", {live: None}
        cases = {
            "deleted there, edited here": (gone, {live: edit}, gone),
            "edited there, deleted here": ({live: edit}, gone, gone),
            # Another session's new file, which git pairs with the deleted one.
            "deleted there, renamed here": (gone, {live: None, other: nag}, {live: None, other: nag}),
            "renamed there, deleted here": ({live: None, other: nag}, gone, {live: None, other: nag}),
            "renamed both ways": ({live: None, other: nag}, {live: None, third: edit},
                                  {live: None, other: nag, third: edit}),
            "with log appends": ({live: None, log: '{"n":"seed"}\n{"n":"a"}\n'}, {live: edit, log: '{"n":"seed"}\n{"n":"b"}\n'},
                                 {live: None, log: '{"n":"seed"}\n{"n":"a"}\n{"n":"b"}\n'}),
            "with card appends": ({live: None, union: "seed\na\n"}, {live: edit, union: "seed\nb\n"},
                                  {live: None, union: "seed\na\nb\n"}),
            # A record edited apart on both sides merges plain, with no union driver.
            "with card edits apart": ({live: None, card: grown}, {live: edit, card: "brief0\n1\n2\n3\n"},
                                      {live: None, card: "brief0\n1\n2\n3\n4\n"}),
            "a record deleted on purpose": ({live: None, card: None}, {live: edit}, {live: None, card: None}),
            "a record edited": ({card: None}, {card: grown}, None),
            "a record edited, beside it": ({live: None, card: None}, {live: edit, card: grown}, None),
            # Without renames this one merges clean: the first merge must refuse it.
            "a record renamed, beside it": ({live: None, card: None},
                                            {live: edit, card: None, G + "items/y.md": self.BASE[card]}, None),
            "edited on both sides": ({live: edit}, {live: nag.replace('"k1": 1', '"k1": 8')}, None),
        }
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            running = {name: pool.submit(self.live_file_case, name.replace(" ", "-"), *sides)
                       for name, sides in cases.items()}
        for name, ran in running.items():
            with self.subTest(case=name):
                ran.result()

class AgainstTheClock(StateTest):
    waits = True  # so these start first

    def test_while_a_card_is_being_written(self):
        # A card write that outlasts the wait leaves the clone behind: nothing for a person to clear.
        state, card = self.state, G + "items/x.md"
        state.commit("card", {card: "1\n"})
        state.push()
        self.theirs({card: "1\n2\n"})
        fd = os.open(state / G / "items", os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH)
            s = self.state_stop()
        finally:
            os.close(fd)
        self.assertEqual(state.count("origin/main..HEAD"), 0, "its commits were pushed")
        self.assertGreater(state.count("HEAD..origin/main"), 0, "the clone stays behind")
        self.hasnt("no change to commit or drop is named", r"^\*\*BEHIND ORIGIN\*\*", s.text)
        self.assertNotIn("local change", s.verdict, "nor in the verdict")
        self.state_stop()
        self.assertEqual(state.count("HEAD..origin/main"), 0, "let go: the next Stop catches up")

    def test_a_hung_push_ends_with_the_deadline(self):
        self.w.git_that('[ "$1" = push ] && sleep 60')
        began = time.time()
        s = self.state_stop(STOP_CONTINUITY_SECS=25)
        self.assertEqual(s.rc, 0, "the hook ends on its own")
        self.assertLess(time.time() - began, 25, "inside the cap")
        self.assertEqual(self.state.subjects(), [COMMITTED], "the state commit is made")
        self.assertFalse(lock.held(self.state.git_dir / "claude-state-push.lock"), "and the push lock is released")

    def test_cut_short(self):
        state, lockf = self.state, self.state.git_dir / "claude-state-push.lock"
        self.work.signs_with(self.w.key())  # all a salvage needs, so that none is made says something
        self.work.append("f", "unsaved")
        unfinished = "not archivable: the Stop hook did not finish"
        fd = os.open(lockf, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            # The wait is 90 s or what the deadline leaves; a cap of 17 s leaves it 2.
            head = state.head()
            s = self.state_stop(CLAUDE_STOP_COMMIT="on", STOP_CONTINUITY_SECS=17)
            self.assertEqual(s.rc, 0, "5.1: the lock never came free: exit 0")
            self.assertEqual(s.verdict, unfinished, "5.1: the verdict line is the placeholder")
            self.assertEqual((self.work.refs("wip/"), state.head()), ([], head), "5.1: no salvage, no state commit")

            killed = Stopped(None, state / G, "2a2a2a2a-0000")
            p = self.w.start(killed.sid, self.work, state=state)
            self.assertTrue(wait_for(lambda: killed.verdict), "the checkpoint is written before the lock is taken")
            self.assertIsNone(p.poll(), "the hook is waiting for the lock")
            p.kill()
            p.communicate()
            self.assertEqual(killed.verdict, unfinished, "0.2: a killed Stop's verdict says it did not finish")
        finally:
            os.close(fd)

        # Killed holding the lock, a push hung under it; that git outlives it.
        pushing = self.w.S / "pushing"
        self.w.git_that(f'[ "$1" = push ] && echo $$ > {pushing} && exec sleep 60')
        p = self.w.start("3a3a3a3a-0000", self.work, state=state)
        try:
            self.assertTrue(wait_for(lambda: read(pushing).strip()), "the hook reached its push")
            self.assertTrue(lock.held(lockf), "holding the lock")
            p.kill()
            (self.w.BIN / "git").unlink()
            self.state_stop(sid="3b3b3b3b-0000")
            self.assertIn("State: work session 3b3b3b3b", state.origin.subjects(9, "main"),
                          "0.3: the next Stop takes the killed one's lock, commits and pushes")
        finally:
            p.kill()
            if read(pushing).strip():
                os.kill(int(read(pushing)), 9)
            p.communicate()

    def card_line_during_a_fast_forward(self, argv, ahead):
        """git checks a file for local changes, then swaps in the new one; a card line logged between the two was
        lost. A smudge filter on a file git writes before the card logs one there, as mover argv runs."""
        item, early, state = "1797302238011c3b65", G + "a-first", self.state
        card, log = G + f"items/{item}.md", "2026-12-15T00:00:0{} {} {}\n".format
        text = "# t\n\n## Brief\nhttp://x.invalid\n\n## Log\n" + log("0Z", "seedseed", "status=ready owner=agent")
        state.commit("card", {card: text, early: "1\n"})
        state.push()
        self.theirs({card: text + log("1Z", "aaaaaaaa", "note=theirs"), early: "2\n"})
        if ahead:
            state.commit("ours", {G + "ours": "ours\n"})
        logged, smudge = self.w.S / "logged", self.w.S / "smudge"
        # In the background: the writer may have to wait for this very git.
        smudge.write_text(f"#!/bin/sh\n({sys.executable} {WORK_ITEM} log {item} note=ours; echo $? > {logged}) "
                          "</dev/null >/dev/null 2>&1 &\nsleep 1\ncat\n")
        smudge.chmod(0o755)
        (state.git_dir / "info").mkdir(exist_ok=True)
        (state.git_dir / "info/attributes").write_text(f"{early} filter=race\n")
        state.git("config", "filter.race.smudge", str(smudge))
        p = subprocess.run([sys.executable, *argv], capture_output=True, text=True, timeout=60,
                           env=self.w.env(CLAUDE_STATE_REPO=state, WORK_ITEM_DIR=state / G / "items",
                                          CLAUDE_CODE_SESSION_ID="bbbbbbbb-1"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(wait_for(lambda: read(logged).strip(), 20))
        self.assertEqual(read(logged).strip(), "0", "the append said it landed")
        self.assertEqual(read(state / early), "2\n", "the clone caught up")
        for note in ("theirs", "ours"):
            self.has("both lines are there", rf" note={note}$", read(state / card))

    def test_a_card_line_during_state_push(self):
        self.card_line_during_a_fast_forward([str(ROOT / "bin/state-push")], ahead=True)  # with nothing to push it stops

    def test_a_card_line_during_session_starts_pull(self):
        self.card_line_during_a_fast_forward(["-c", f"""
import importlib.util, os, sys
sys.path.insert(0, {str(HOOKS)!r})
spec = importlib.util.spec_from_file_location("start", {str(HOOKS / "session-start-continuity.py")!r})
start = importlib.util.module_from_spec(spec); spec.loader.exec_module(start)
start.pull(os.environ["CLAUDE_STATE_REPO"])
"""], ahead=False)


# ------------------------------------------------------------ the run itself
class Run(StateTest):
    def test_a_crash_is_traced_not_swallowed(self):
        crash = ("import os, runpy, shutil, sys\ndef boom(*a, **k): raise RuntimeError('boom')\nshutil.which = boom\n"
                 f"sys.path.insert(0, {str(HOOKS)!r}); runpy.run_path({str(HOOK)!r}, run_name='__main__')")
        r = subprocess.run([sys.executable, "-c", crash], capture_output=True, text=True,
                           input=json.dumps({"transcript_path": TP, "session_id": SID, "cwd": str(self.work)}),
                           env=self.w.env(CLAUDE_CODE_SESSION_ID="ab7"))
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        row = json.loads((self.w.GS / "metrics/hook-errors/ab/ab7.jsonl").read_text())
        self.assertEqual([row[k] for k in ("hook", "event", "stage", "error")],
                         ["stop-continuity", "Stop", "main", "RuntimeError: boom"])

    def test_term_stops_the_child_before_the_lock_comes_off(self):
        # The child runs in a session of its own, so a TERM to the hook never reaches it. Left running, a push
        # would outlive the push lock and race the next Stop's.
        held, pid = self.w.S / "push.lock.d", self.w.S / "child.pid"
        hook = subprocess.Popen([sys.executable, "-c", f"""
import importlib.util, signal, sys, threading
sys.path.insert(0, {str(ROOT / 'lib')!r})
import state
spec = importlib.util.spec_from_file_location("sc", {str(HOOK)!r})
sc = importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
signal.signal(signal.SIGTERM, sc._bye)
state.state_lock({str(held)!r})
threading.Timer(0.3, lambda: open({str(pid)!r}, "w").write(str(sc._child.pid))).start()
try:
    sc.bounded(["sh", "-c", "sleep 60 & wait"], 120)
finally:
    state.state_unlock()
"""])
        self.assertTrue(wait_for(lambda: read(pid)), "the child started")
        self.assertTrue(held.is_dir(), "the lock is held while it runs")
        hook.terminate()
        self.assertEqual(hook.wait(timeout=10), 0, "TERM still exits 0")
        with self.assertRaises(ProcessLookupError, msg="the child's whole group is gone"):
            os.killpg(int(read(pid)), 0)
        self.assertFalse(held.exists(), "and the lock is released")

    def test_a_held_live_lock_never_blocks_it(self):
        # As metrics-live.py holds it mid-write: a live process on this host, so never reclaimed.
        held = self.w.GS / "metrics/live" / f"{SID}.lock"
        held.mkdir(parents=True)
        (held / "meta").write_text(f"pid={os.getpid()}\nhostname={os.uname().nodename}\n")
        s = self.stop(timeout=10, COVERAGE_ROOT="")  # timed without coverage's start in each process
        self.assertTrue(s.text, "3.2: inside ten seconds, the checkpoint written")

    def test_the_metrics_it_writes(self):
        repo, w = self.w.repo("counted"), self.w
        bad = w.S / "bad.jsonl"
        bad.write_text('{"type": "user"\nnot json\n')
        self.assertEqual(self.stop("1c1c1c1c-0000", repo, tp=bad).rc, 0, "1.3: a transcript jq cannot parse: exit 0")
        repo.commit("old", {"old": "x"}, GIT_COMMITTER_DATE="2020-01-01T00:00:00Z")
        s = self.stop("2b2b2b2b-0000", repo, tp=w.transcript(
            typed("now git commit -m it", repo), tool_call("Bash", command="cat > s.sh <<'E'\ngit commit -m x\nE")))
        self.assertEqual(s.record["commits"], 0, "2.2: `git commit` in the transcript is not a commit")
        repo.commit("one", {"one": "x"})
        repo.commit("two", {"two": "x"})
        rec = self.stop("2a2a2a2a-0000", repo).record
        self.assertEqual(rec["commits"], 2, "2.1: the commits since the session's start, not the older one")
        self.assertEqual(str(rec["commits"]), repo.git("rev-list", "--count", f"--since={rec['started_at']}", "HEAD"),
                         "2.1: as git counts them")
        self.w.git_that('case "$*" in *"rev-list --count --since"*) echo partial; exit 1 ;; esac')
        self.assertEqual(self.stop("2d2d2d2d-0000", repo).record.get("commits"), 0,
                         "a count git cannot make is 0, and the record is still written")
        for question in ("Which parser?", "Which lexer?"):
            s = self.stop("2c2c2c2c-0000", repo, tp=w.transcript(
                typed("go", repo), tool_call("AskUserQuestion", questions=[{"question": question}])))
            self.assertEqual([r["question"] for r in s.rows("decisions") if r["mechanism"] == "AskUserQuestion"],
                             [question], "2.3: each Stop rewrites the file, never appends")

    def test_a_critical_review_is_one_row(self):
        tp = self.w.transcript(
            record("user", "<command-name>/critical-review</command-name>\n<command-args>o/r#7</command-args>",
                   uuid="cmd-1", origin={"kind": "human"}),
            record("assistant", [{"type": "text", "text": "**Fixed**\n- a `abc`\n\n**Look at**\n- None.\n\n"
                                  "**Pencil**\n\n**Decide**\n"}]))
        for _ in range(2):
            s = self.stop(tp=tp)
        row, = s.rows("critical-review")
        self.assertEqual([row[k] for k in ("pr", "by", "fixed", "look_at")], ["o/r#7", "user", 1, 0],
                         "two Stops, one review, one row")
        self.assertEqual(self.stop("noreview-1111").rows("critical-review"), [], "no review, no file")

    def notice_agrees(self, in_window):
        """The real Stop sequence, with a parallel session's unpushed commit in the clone: metrics-live's notice
        reads this hook's verdict back, and never counts that commit against this session."""
        self.state.commit("State: work session par", {G + "log/auto/other.md": "other\n"})
        (self.state.git_dir / "claude-last-state-push").write_text(f"{int(time.time())}\n")
        p = self.w.start(SID, self.work, state=self.state, in_window=in_window, hook=HOOKS / "stop-sequence.py",
                         METRICS_STOP_HOUR=24, METRICS_NIGHT_END_HOUR=0,
                         STOP_INPUT_SECS=1)  # else ten, on exporting this machine's real ActivityWatch
        said = json.loads(p.communicate(timeout=120)[0])["systemMessage"]
        self.assertEqual(Stopped(0, self.state / G, SID).verdict, "archivable")
        self.assertEqual([ln for ln in said.split("\n") if "📦" in ln], [f"📦 archivable. (claude/work {SID[:8]})"])

    def test_the_notice_agrees_in_the_push_window(self):
        self.notice_agrees(in_window=True)
        self.assertEqual(self.state.count("@{u}..HEAD"), 2, "the clone holds both sessions' commits")

    def test_the_notice_agrees_after_a_push(self):
        self.notice_agrees(in_window=False)
        self.assertEqual(self.state.origin.subjects(2, "main"), [COMMITTED, "State: work session par"],
                         "this Stop pushed both sessions' commits")


class SideBySide(unittest.TestSuite):
    """Runs every test at once, a few at a time: each has its own world, and most of its time is git's."""

    def leaves(self):
        for test in self:
            yield from test.leaves() if isinstance(test, SideBySide) else (test,)

    def run(self, result, debug=False):
        with concurrent.futures.ThreadPoolExecutor(20) as pool:
            list(pool.map(lambda test: test.run(result), sorted(self.leaves(), key=lambda test: not test.waits)))
        return result


if __name__ == "__main__":
    loader = unittest.TestLoader()
    loader.suiteClass = SideBySide
    unittest.main(testLoader=loader)
