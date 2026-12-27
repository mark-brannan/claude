#!/usr/bin/env python3
# Tests for stop-continuity.py, the Stop hook. Run: python3 hooks/stop-continuity.test.py
#
# Black-box: every case runs the hook as Claude Code does, a subprocess fed
# a Stop payload on stdin, in a scratch HOME and TMPDIR with a fake gh first
# on PATH. A straight translation of the shell suite it replaced: every case
# and every assertion is kept, in the same order within each section.
#
# What matters: `archivable` is said only when every condition holds; each
# reason is named, in the contract's order; a resume block survives a Stop,
# because the hook rewrites the whole checkpoint and eating the hand-off the
# model was told to write would be silent and total.
#
# A label that starts with a row's id (`7.1: ...`) is the test of that row of
# stop-continuity-requirements.md; tests/test_acceptance_ids.py checks the join.
#
# The salvage commit's destination (dotfiles#285: a `wip/<session>` ref, never
# the branch the session's PR is on) and its refusals (dotfiles#196: CI, stale
# base, revert of the branch's own work; dotfiles#280: a stale untracked
# leftover from before the checkout synced) have a throwaway repo of their
# own. The metrics shape is not covered here.
#
# Cost per push: under ten seconds on a laptop, a step in CI's existing
# tool-tests job, so no new job and nothing drawn from the account's
# concurrent-job cap. The sections share nothing -- each builds its own
# scratch world -- so they run side by side, one thread each; a section
# stops at its first failed assertion and the others carry on.
import concurrent.futures
import fcntl
import glob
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
HOOK = HOOKS / "stop-continuity.py"
WI = HOOKS.parent / "bin" / "work-item"
HANDOFF = HOOKS.parent / "lib" / "handoff.py"
TP = str(HOOKS / "fixtures" / "friction-calm.jsonl")
SID = "stopcont-0000-1111-2222"
PR7 = '[{"url":"https://github.com/o/r/pull/7"}]'


def push_lock_free(clone):
    """No process holds the clone's push lock (a flock on a file that stays)."""
    sys.path.insert(0, str(HOOKS.parent / "lib"))
    import lock
    return not lock.held(Path(clone) / ".git" / "claude-state-push.lock")

# --- a fake gh: GH_PRS is what `gh pr list` answers ---------------------------
FAKE_GH = r'''#!/bin/sh
[ "${GH_FAIL:-0}" = 1 ] && { echo "gh: not logged in" >&2; exit 1; }
# GH_LOG, when set, records each call with its parent's and grandparent's
# argv -- the script that wanted the answer (branch-home-gate.py --check vs
# --card), which runs gh itself or through a subshell.
if [ -n "${GH_LOG:-}" ]; then
  gp=$(ps -o ppid= -p $PPID 2>/dev/null | tr -d ' ')
  echo "$* <- $(ps -o args= -p $PPID 2>/dev/null) <- $(ps -o args= -p "$gp" 2>/dev/null)" >> "$GH_LOG"
fi
case "$1 ${2:-}" in
  "pr list")    printf '%s\n' "${GH_PRS:-[]}" ;;
  "issue list") printf '%s\n' "${GH_ISSUES:-[]}" ;;
  *) exit 1 ;;
esac
'''


def sh(*argv, env=None, cwd=None, input=None):
    """Run argv; its stdout, stripped of trailing newlines, as $(...) would."""
    p = subprocess.run(argv, env=env, cwd=cwd, input=input, capture_output=True, text=True)
    return p.stdout.rstrip("\n")


class World:
    """One scratch HOME/TMPDIR with the fake gh on PATH."""

    def __init__(self, root):
        self.S = Path(root)
        self.HOME = self.S / "home"
        self.TMPDIR = self.S / "tmp"
        self.BIN = self.S / "bin"
        for d in (self.HOME, self.TMPDIR, self.BIN):
            d.mkdir(parents=True)
        (self.BIN / "gh").write_text(FAKE_GH)
        (self.BIN / "gh").chmod(0o755)
        self.base = dict(os.environ, HOME=str(self.HOME), TMPDIR=str(self.TMPDIR),
                         GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
                         CLAUDE_STOP_COMMIT="off",  # the salvage commit is not under test
                         FRICTION_SHADOW="off",  # stop-sequence.py would start a real model call
                         # A state dir that is deliberately NOT a git repo:
                         # state_is_repo is false, so the hook stops before the
                         # commit-and-push section and the verdict written by the
                         # salvage step is the one under test.
                         CLAUDE_STATE_REPO="", STOP_PUSH_BACKOFF_SECS="0",
                         PATH=f"{self.BIN}{os.pathsep}{os.environ.get('PATH', '')}")
        for k in ("GH_PRS", "GH_FAIL", "GH_LOG", "CLAUDE_CODE_REMOTE", "STOP_VERDICT_SINCE"):
            self.base.pop(k, None)
        self.GS = self.HOME / ".claude" / "state" / "global"
        self.AUTO = self.GS / "log" / "auto"
        self.PICKD = self.GS / "pickup"
        self.ITEMS = self.GS / "items"

    def env(self, **kw):
        e = dict(self.base)
        for k, v in kw.items():
            if v is None:
                e.pop(k, None)
            else:
                e[k] = str(v)
        return e

    def git(self, d, *args):
        return sh("git", "-C", str(d), *args, env=self.base)

    def gitq(self, d, *args):
        subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", *args], env=self.base,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def payload(self, sid, cwd, tp=TP, extra=""):
        return '{"transcript_path":"%s","session_id":"%s","cwd":"%s"%s}' % (tp, sid, cwd, extra)

    def run_hook(self, sid, cwd, tp=TP, timeout=None, **env):
        """The hook's exit status (124 past timeout)."""
        try:
            return subprocess.run([sys.executable, str(HOOK)], input=self.payload(sid, cwd, tp).encode(),
                                  env=self.env(**env), stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            return 124

    def ckpt(self, sid, auto=None):
        """The checkpoint a Stop of sid wrote, as `ls ... | head -1` finds it."""
        found = sorted(glob.glob(f"{auto or self.AUTO}/*/*{sid[:8]}.md"))
        return found[0] if found else ""

    def wi(self, sid, *args):
        """One work-item command as session sid; its stdout."""
        return sh(sys.executable, str(WI), *args, env=self.env(CLAUDE_CODE_SESSION_ID=sid, WORK_ITEM_DIR=self.ITEMS))

    def hand_off(self, sid, text, cwd, *args):
        """Write a hand-off by command, as a session in cwd does; its item id."""
        p = subprocess.run([sys.executable, str(HANDOFF), "write", *args], input=text, cwd=cwd,
                           env=self.env(CLAUDE_CODE_SESSION_ID=sid, WORK_ITEM_DIR=self.ITEMS),
                           capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
        return p.stdout.strip()

    def item(self, item):
        return self.ITEMS / f"{item}.md"

    def items(self):
        return sorted(p.stem for p in self.ITEMS.glob("*.md"))

    def fold(self, item):
        return dict(ln.split("=", 1) for ln in self.wi("99990000-aaaa", "fold", item).split("\n") if "=" in ln)

    def make_work(self, name="work"):
        """The repo the session worked: main pushed, claude/work one commit
        ahead of it and pushed too. Returns (origin, work)."""
        origin, work = self.S / f"{name}-origin.git", self.S / name
        sh("git", "init", "-q", "--bare", str(origin), env=self.base)
        sh("git", "init", "-q", "-b", "main", str(work), env=self.base)
        self.gitq(work, "remote", "add", "origin", str(origin))
        (work / "f").write_text("one\n")
        self.gitq(work, "add", "f")
        self.gitq(work, "commit", "-m", "base")
        self.gitq(work, "push", "-u", "origin", "main")
        self.gitq(work, "checkout", "-b", "claude/work")
        with open(work / "f", "a") as fh:
            fh.write("two\n")
        self.gitq(work, "add", "f")
        self.gitq(work, "commit", "-m", "work")
        self.gitq(work, "push", "-u", "origin", "claude/work")
        return origin, work

    def make_state(self, name):
        """A state clone with a seed commit, pushed to its own bare origin."""
        origin, repo = self.S / f"{name}-origin.git", self.S / name
        sh("git", "init", "-q", "--bare", str(origin), env=self.base)
        sh("git", "init", "-q", "-b", "main", str(repo), env=self.base)
        self.gitq(repo, "remote", "add", "origin", str(origin))
        (repo / "state" / "global").mkdir(parents=True)
        (repo / "state" / "global" / ".seed").write_text("seed\n")
        self.gitq(repo, "add", "state")
        self.gitq(repo, "commit", "-m", "seed")
        self.gitq(repo, "push", "-u", "origin", "main")
        return origin, repo

    def transcript(self, name, *lines):
        """The fixture's first three records, then lines: a new last prompt."""
        head = sh("jq", "-c", ".", TP, env=self.base).split("\n")[:3]
        p = self.S / name
        p.write_text("\n".join(head + list(lines)) + "\n")
        return str(p)

    def signing_key(self):
        """An ssh key a commit can actually be signed with; no gpg agent."""
        key = self.S / "sign"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "t", "-f", str(key)],
                       stdin=subprocess.DEVNULL, check=True)
        return f"{key}.pub"


def read(p):
    try:
        return Path(p).read_text()
    except OSError:
        return ""


def made_by(items, id8):
    """The items in <items> whose first log line, the create, is session id8's.
    An item's id is opaque, never read for who made it (lib/ids.py)."""
    out = []
    for f in sorted(glob.glob(f"{items}/*.md")):
        log = read(f).split("\n## Log\n", 1)
        first = next((ln.split() for ln in log[-1].split("\n") if ln.strip()), []) if len(log) == 2 else []
        if first[1:2] == [id8]:
            out.append(f)
    return out


def verdict(ckpt):
    m = re.search(r"^\*\*Verdict:\*\* (.*)$", read(ckpt), re.M)
    return m.group(1) if m else ""


def jfield(path, key):
    try:
        v = json.loads(Path(path).read_text()).get(key)
    except (OSError, ValueError):
        return ""
    return "" if v is None else str(v)


def nlog(path):
    """How many log lines an item has."""
    t = read(path).split("\n")
    i = next((n for n, ln in enumerate(t) if ln.startswith("## Log")), len(t))
    return sum(1 for ln in t[i + 1:] if ln.split())


def brief_of(path):
    m = re.search(r"^## Brief[ \t]*\n(.*?)(?=^## |\Z)", read(path), re.M | re.S)
    return m[1].rstrip("\n") if m else ""


def typed(text, cwd):
    """An opening prompt as the desktop app records it."""
    return json.dumps({"type": "user", "origin": {"kind": "human"}, "cwd": str(cwd),
                       "timestamp": "2026-09-26T12:00:00.000Z",
                       "message": {"role": "user", "content": [
                           {"type": "text", "text": "<system-reminder>\nWorktree path: x\n</system-reminder>\n"},
                           {"type": "text", "text": text}]}})


def reply(text, cwd):
    return json.dumps({"type": "assistant", "uuid": "a-reply", "requestId": "r-reply", "cwd": str(cwd),
                       "timestamp": "2026-09-26T12:00:05.000Z",
                       "message": {"role": "assistant", "model": "m", "content": [{"type": "text", "text": text}]}})


CLOUD = ("/home/user/claude_prompts_scratch", "/workspace/claude_prompts_scratch")


# Runs the hook named by argv[1] as Claude Code would, after the patch in
# argv[2], so a test can make it crash where no input could.
# The patch can name boom, which raises RuntimeError("boom").
WRAP = """import os, runpy, sys
def boom(*a, **k):
    raise RuntimeError("boom")
hook, patch = sys.argv.pop(1), sys.argv.pop(1)
sys.path.insert(0, os.path.dirname(hook))
exec(patch)
runpy.run_path(hook, run_name="__main__")
"""


class StopContinuityTest(unittest.TestCase):
    def test_a_crash_is_traced_not_swallowed(self):
        w = self.world("crash")
        _, work = w.make_work()
        r = subprocess.run([sys.executable, "-c", WRAP, str(HOOK), "import shutil; shutil.which = boom"],
                           input=w.payload(SID, work).encode(), env=w.env(CLAUDE_CODE_SESSION_ID="ab7"),
                           capture_output=True)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""), r.stderr.decode())
        row = json.loads((w.GS / "metrics/hook-errors/ab/ab7.jsonl").read_text())
        self.assertEqual((row["hook"], row["event"], row["stage"], row["error"]),
                         ("stop-continuity", "Stop", "main", "RuntimeError: boom"))

    def setUp(self):
        if any(os.path.isdir(d + "/.git") for d in CLOUD):
            self.skipTest("a cloud path holds a state repo here; the hook would commit to it")
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def world(self, name):
        return World(Path(self.tmp) / name)

    def has(self, label, pattern, path):
        self.assertRegex(read(path), re.compile(pattern, re.M), label)

    def hasnt(self, label, pattern, path):
        self.assertNotRegex(read(path), re.compile(pattern, re.M), label)

    # ------------------------------------------------------------- verdict
    def verdict_basics(self):
        w = self.world("verdict1")
        _, WORK = w.make_work()
        sessions = w.GS / "metrics" / "sessions"

        # --- everything in order: archivable --------------------------------
        w.run_hook(SID, WORK, GH_PRS=PR7)
        CKPT = w.ckpt(SID)
        self.assertTrue(CKPT, "a checkpoint was written")
        self.assertEqual(verdict(CKPT), "archivable", "4.1, 6.1: clean, pushed, PR: archivable")
        rec = sessions / SID[:2] / f"{SID}.json"
        self.assertEqual(jfield(rec, "verdict"), "archivable", "6.1: the metrics record says the same")
        # metrics-live.py refuses a verdict older than its Stop sequence's
        # start, so the record has to say when this one was reached.
        at = jfield(rec, "verdict_at")
        self.assertGreaterEqual(int(at or 0), int(time.time()) - 60,
                                f"6.1: the metrics record stamps verdict_at in epoch seconds, got [{at}]")
        self.has("the worktree is recorded for resume-list", rf"^- worktree .{re.escape(str(WORK))}.$", CKPT)

        # --- outside any repo -------------------------------------------------
        # The 📦 notice now shows this verdict, so its reason has to read as
        # one: there is no branch to name.
        NOGIT = w.S / "nogit"
        NOGIT.mkdir()
        NGSID = "nogit000-1111-2222-3333"
        w.run_hook(NGSID, NOGIT)
        self.assertEqual(jfield(sessions / NGSID[:2] / f"{NGSID}.json", "verdict"),
                         "not archivable: not a git repo", "not a git repo: the verdict says so")

        # --- a Workflow worker's transcript reaches jq (claude#363) ------------
        # It sits under subagents/workflows/<run>/, one level below the flat
        # agent files; a `*` where the `**` is would miss it.
        WFSID = "wfsub000-1111-2222-3333"
        TPW = w.transcript("wf-transcript.jsonl")
        worker = w.S / "wf-transcript" / "subagents" / "workflows" / "wf_x" / "agent-w1.jsonl"
        worker.parent.mkdir(parents=True)
        worker.write_text(json.dumps({"type": "assistant", "requestId": "wf-r1", "isSidechain": True,
                                      "timestamp": "2026-09-22T00:00:01.000Z",
                                      "message": {"model": "claude-opus-5", "role": "assistant",
                                                  "content": [{"type": "text", "text": "ok"}],
                                                  "usage": {"input_tokens": 10, "output_tokens": 10,
                                                            "cache_read_input_tokens": 0,
                                                            "cache_creation_input_tokens": 0}}}) + "\n")
        w.run_hook(WFSID, NOGIT, tp=TPW)
        self.assertEqual(jfield(sessions / WFSID[:2] / f"{WFSID}.json", "subagent_turns"), "1",
                         "a worker under subagents/workflows/ is counted as a sub-agent turn")

        # --- one gh round trip per Stop ---------------------------------------
        # The verdict's home check and the session item's PR lookup ask the
        # same question. The verdict's answer is handed to the PR lookup
        # (lib/state.py's archivable returns the home line it read); in the
        # shell hook a variable set inside `$(archivable_reasons ...)` died
        # with the subshell, which is how the reuse silently never fired once
        # (PR #388, design pass).
        GH_LOG = w.S / "gh.log"
        GH_LOG.write_text("")
        w.run_hook("a0b0c0d0-1111-2222-3333", WORK, GH_LOG=GH_LOG, GH_PRS=PR7)
        # claim-stamp.py's own `--card` lookup is a separate, deliberate call
        # and is not counted here; the verdict's `--check` is what must run once.
        n = sum(1 for ln in read(GH_LOG).splitlines()
                if re.match(r"pr list --head.*branch-home-gate\.py --check", ln))
        self.assertEqual(n, 1, "6.10: the verdict asks gh for the head once per Stop")
        item, = made_by(w.ITEMS, "a0b0c0d0")
        self.assertEqual(w.fold(Path(item).stem)["home"], "o/r#7", "and the session's item still learns the PR")
        self.assertFalse(glob.glob(f"{w.TMPDIR}/claude-stop-home.*"), "the home file does not outlive the Stop")

        # --- no PR and no pointer ---------------------------------------------
        w.run_hook(SID, WORK)
        self.has("6.3: no home is named", r"^\*\*Verdict:\*\* not archivable: no PR and no pointer", w.ckpt(SID))

        # --- a dirty worktree, and unpushed commits, named in the contract's order
        with open(WORK / "f", "a") as fh:
            fh.write("three\n")
        w.gitq(WORK, "add", "f")
        w.gitq(WORK, "commit", "-m", "unpushed")
        with open(WORK / "f", "a") as fh:
            fh.write("four\n")
        w.run_hook(SID, WORK, GH_PRS=PR7)
        self.assertEqual(verdict(w.ckpt(SID)), "not archivable: worktree dirty, 1 commit(s) unpushed",
                         "6.2: dirty before unpushed")

    def verdict_branches(self):
        w = self.world("verdict2")
        _, WORK = w.make_work()

        def v():
            w.run_hook(SID, WORK, GH_PRS=PR7)
            return verdict(w.ckpt(SID))

        def commit(text, msg):
            with open(WORK / "f", "a") as fh:
                fh.write(text + "\n")
            w.gitq(WORK, "add", "f")
            w.gitq(WORK, "commit", "-m", msg)

        # --- a branch that was never pushed at all ----------------------------
        # No upstream means `rev-list @{u}..HEAD` fails rather than answering
        # 0, so a fallback of 0 would call a clean, home-having branch
        # archivable while every commit still lives only on local disk.
        w.gitq(WORK, "checkout", "-b", "claude/never-pushed")
        commit("five", "local-only")
        self.assertEqual(v(), "not archivable: `claude/never-pushed` has no upstream (never pushed)",
                         "6.4: never pushed is not archivable")
        w.gitq(WORK, "checkout", "claude/work")

        # --- a fresh branch, no upstream, zero commits ahead of main ----------
        # branch-home-gate.py already treats this as "nothing to strand"; the
        # verdict should agree instead of flagging the same branch as
        # never-pushed.
        w.gitq(WORK, "checkout", "-b", "claude/fresh-review", "main")
        self.assertEqual(v(), "archivable", "6.5: zero commits ahead, no upstream: archivable")
        w.gitq(WORK, "checkout", "claude/work")

        # --- a detached HEAD, on and off a remote branch (#128/#143) ----------
        # The carve-out lib/state.py's unpushed_state owns: a commit that
        # already lives on some remote branch is not stranded by being checked
        # out detached, but one that lives nowhere else is exactly the case
        # the verdict exists for.
        w.gitq(WORK, "checkout", "--detach", "origin/claude/work")
        self.assertEqual(v(), "archivable", "6.6: detached on a remote branch: archivable")
        commit("six", "detached-only")
        self.assertEqual(v(), "not archivable: detached HEAD, no upstream to compare against",
                         "6.6: detached off any remote branch: not archivable")
        w.gitq(WORK, "checkout", "claude/work")

        # --- @{u} is main, the commit lives on a stack/ branch (mergify stack push)
        w.gitq(WORK, "checkout", "-b", "claude/stacked", "main")
        w.gitq(WORK, "branch", "-u", "origin/main")
        commit("seven", "stacked")
        self.assertEqual(v(), "not archivable: 1 commit(s) unpushed", "on no remote branch: not archivable")
        w.gitq(WORK, "push", "origin", "claude/stacked:refs/heads/stack/claude-stacked")
        self.assertEqual(v(), "archivable", "6.7: pushed to stack/, @{u}=main: archivable")
        w.gitq(WORK, "checkout", "claude/work")

        # --- "cannot verify" is never a pass -----------------------------------
        w.run_hook(SID, WORK, GH_FAIL=1)
        self.has("6.8: unverified is not archivable", r"^\*\*Verdict:\*\* not archivable: branch home unverified",
                 w.ckpt(SID))

    # -------------------------------------------------------- the resume block
    def resume_block(self):
        w = self.world("resume")
        _, WORK = w.make_work()

        def stop(**kw):
            w.run_hook(SID, WORK, **{"GH_PRS": PR7, **kw})
            return w.ckpt(SID)

        # --- a resume block survives the rewrite -------------------------------
        CKPT = stop()
        with open(CKPT, "a") as fh:
            fh.write("\n## Resume\n\n- next: Finish the resume-list fixtures\n- link: o/r#7\n"
                     "- model: opus\n- effort: high\n")
        CKPT = stop()
        self.has("4.2: the heading survives", r"^## Resume$", CKPT)
        self.has("4.2: next survives", r"^- next: Finish the resume-list fixtures$", CKPT)
        self.has("4.2: effort survives", r"^- effort: high$", CKPT)
        self.assertEqual(len(re.findall(r"^## Resume$", read(CKPT), re.M)), 1, "4.2: exactly one resume block")
        self.assertEqual(len(re.findall(r"^\*\*Verdict:\*\* ", read(CKPT), re.M)), 1, "4.1: exactly one verdict line")
        self.has("4.2: the block did not swallow the rest of the file", r"^## Commits this session$", CKPT)

        # --- and so does a consumed marker, so the record of who took it stays
        Path(CKPT).write_text(re.sub(r"^- effort: high$",
                                     "- effort: high\n- consumed: session abcd1234 at 2026-09-09T13:00:00Z",
                                     read(CKPT), flags=re.M))
        CKPT = stop()
        self.has("4.2: consumed marker survives", r"^- consumed: session abcd1234", CKPT)
        self.assertFalse(w.PICKD.exists(), "9.11: a Stop makes no pickup file")

    # ------------------------------------------- a hand-off written by command
    def hand_offs(self):
        w = self.world("handoffs")
        _, WORK = w.make_work()
        A, B = "a1a2a3a4-0000-1111-2222", "b1b2b3b4-0000-1111-2222"

        # --- written in the session's first turn, before any Stop -------------
        for case, sid, link, env in (
                ("no PR", "c1c2c3c4-0000-1111-2222", "https://example.invalid/card", {}),
                ("its PR linked", A, "https://github.com/o/r/pull/7", {"GH_PRS": PR7})):
            had = w.items()
            item = w.hand_off(sid, f"Finish the fixtures, then open the PR.\nlink: {link}\nmodel: sonnet\n"
                                   "effort: low\nuntil: a line in the body", WORK)
            self.assertEqual(w.items(), sorted(had + [item]), f"9.12: {case}: the hand-off is one new item")
            before = read(w.item(item))
            for n in ("first", "second"):
                w.run_hook(sid, WORK, **env)
                self.assertEqual(read(w.item(item)), before, f"9.12: {case}: the {n} Stop leaves the hand-off as written")
                self.assertEqual(w.items(), sorted(had + [item]), f"9.12: {case}: the {n} Stop makes no item beside it")
        PRI = item

        # --- a session's later hand-off goes to the same item -----------------
        self.assertEqual(w.hand_off(A, "Finish the lexer.\nlink: https://github.com/o/r/pull/7", WORK), PRI)
        w.run_hook(A, WORK, GH_PRS=PR7)
        self.assertEqual(brief_of(w.item(PRI)).split("\n")[0], "Finish the lexer.", "the newer hand-off stands")
        self.assertEqual(w.fold(PRI)["status"], "ready", "and is there to pick up")

        # --- the next session holds it: the old session's Stop leaves it alone
        w.wi(B, "claim", PRI)
        before, had = read(w.item(PRI)), w.items()
        self.assertEqual(w.fold(PRI)["holder"], B[:8], "the next session holds the hand-off")
        time.sleep(1.1)  # the reflog is read to the second
        (WORK / "late").write_text("late\n")
        w.gitq(WORK, "add", "late")
        w.gitq(WORK, "commit", "-m", "late")
        w.run_hook(A, WORK, GH_PRS=PR7)
        self.assertEqual(read(w.item(PRI)), before, "14.15: a held hand-off is not touched, though the old session committed")
        self.assertEqual(w.items(), had, "14.15: and nothing is minted beside it")
        w.run_hook(A, WORK, GH_PRS=PR7, tp=w.transcript(
            "late.jsonl", typed("go", WORK), reply("Hand-off:\n\n```\nDo it again.\nlink: o/r#7\n```", WORK)))
        self.assertEqual(read(w.item(PRI)), before, "nor by a fence in the old session's last reply")
        self.assertFalse(w.PICKD.exists(), "9.11: a Stop makes no pickup file")

    # ------------------------------------- a session that works its own hand-off
    # Card 179093046079e60170: a session wrote a hand-off, then did the work
    # itself, and a second session picked the open item up. A hand-off that
    # stood at the last Stop, with a commit under its link since, is claimed.
    def own_handoff(self):
        w = self.world("ownhandoff")
        _, WORK = w.make_work()
        sid8 = "e1e2e3e4"
        sid = f"{sid8}-0000-1111-2222"

        def stop(**kw):
            w.run_hook(sid, WORK, **{"GH_PRS": PR7, **kw})

        def state(item):  # its status and who holds it
            f = w.fold(item)
            return f["status"], f["holder"]

        def commit(name):
            time.sleep(1.1)  # the reflog is read to the second, after the last Stop's stamp
            (WORK / name).write_text(f"{name} {time.time()}\n")
            w.gitq(WORK, "add", name)
            w.gitq(WORK, "commit", "-m", name)
        READY, MINE = ("ready", ""), ("claimed", sid8)

        # A base that conflicts with the branch, made before any Stop.
        w.gitq(WORK, "checkout", "-q", "-b", "base", "main")
        (WORK / "f").write_text("base side\n")
        w.gitq(WORK, "commit", "-qam", "base side")
        w.gitq(WORK, "checkout", "-q", "claude/work")
        (WORK / "lexer").mkdir()
        (WORK / "lexer" / ".keep").write_text("")
        w.gitq(WORK, "add", "lexer/.keep")
        w.gitq(WORK, "commit", "-qm", "lexer dir")
        w.gitq(WORK, "push", "-q", "origin", "claude/work")

        stop()
        CREATED = Path(made_by(w.ITEMS, sid8)[0]).stem
        H1 = "Finish the parser.\nlink: https://github.com/o/r/pull/7\nmodel: sonnet"
        commit("before")
        ITEM = w.hand_off(sid, H1, WORK)
        self.assertEqual(ITEM, CREATED, "the hand-off goes to the item the session's Stop minted")
        stop()
        self.assertEqual(state(ITEM), READY,
                         "a commit made before the hand-off was written is the work it hands off, not a claim")
        stop()
        self.assertEqual(state(ITEM), READY, "no commit since the hand-off: ready")

        # Clearing a conflict with the base is a merge committed by hand: not the hand-off's work.
        time.sleep(1.1)
        w.gitq(WORK, "merge", "-q", "base")
        (WORK / "f").write_text("resolved\n")
        w.gitq(WORK, "add", "f")
        w.gitq(WORK, "commit", "-q", "--no-edit")
        self.assertIn("commit (merge)", w.git(WORK, "reflog", "show", "-n", "1", "--format=%gs", "HEAD"))
        stop()
        self.assertEqual(state(ITEM), READY, "a conflicted merge committed by hand leaves it ready")

        # gh is down here: the PR an earlier Stop found is still this branch's.
        commit("parser")
        stop(GH_FAIL=1)
        self.assertEqual(state(ITEM), MINE, "9.15: a commit on the hand-off's PR branch claims the item")
        self.assertEqual(brief_of(w.item(ITEM)), H1, "the hand-off's text is kept")
        self.has("9.15: the checkpoint says why", rf"^{ITEM} claimed: this session committed under its own hand-off's link$",
                 w.ckpt(sid))
        stop(tp=w.transcript("own.jsonl", typed("and now the lexer", WORK)))
        self.assertEqual(state(ITEM), MINE, "a new prompt does not hand it back")

        # A new hand-off over the claimed one hands the item back.
        # Its link is a path relative to the checkout's top.
        self.assertEqual(w.hand_off(sid, "Write the lexer.\nlink: lexer\nmodel: sonnet", WORK), ITEM,
                         "9.16: a new hand-off over the claimed one is the same item")
        stop()
        self.assertEqual(state(ITEM), READY, "9.16: a new hand-off is there to pick up")
        self.assertEqual(brief_of(w.item(ITEM)).split("\n")[0], "Write the lexer.")

        # A path link: only a commit touching that path claims it.
        commit("unrelated")
        stop()
        self.assertEqual(state(ITEM), READY, "a commit outside the link's path leaves it ready")
        commit("lexer/a")
        stop()
        self.assertEqual(state(ITEM), MINE, "a commit under the link's path claims it")

        # The branch's name is the whole branch, not a path that happens to share its slashes.
        w.hand_off(sid, "Finish it.\nlink: claude/work", WORK)
        stop()
        self.assertEqual(state(ITEM), READY, "a new hand-off is there to pick up")
        commit("branchwork")
        stop()
        self.assertEqual(state(ITEM), MINE, "a commit on the branch named by the link claims it")

        # A link that names no work in this checkout never claims it.
        w.hand_off(sid, "Triage it.\nlink: https://github.com/o/r/issues/9", WORK)
        stop()
        commit("triage")
        stop()
        self.assertEqual(state(ITEM), READY, "an issue link is no work in this checkout")
        self.assertEqual(w.items(), [ITEM], "one item through all of it")

    # A hand-off the Stop itself wrote stood at that Stop too: the work the
    # session does next on it is the session's.
    def own_fence(self):
        w = self.world("ownfence")
        _, WORK = w.make_work()
        sid = "e5e6e7e8-0000-1111-2222"
        # gh takes a second, as it may: the hand-off is written that long after the Stop began.
        (w.BIN / "gh").write_text(FAKE_GH.replace("\n", "\nsleep 1.1\n", 1))
        w.run_hook(sid, WORK, GH_PRS=PR7, tp=w.transcript(
            "fence.jsonl", typed("go", WORK), reply("Hand-off:\n\n```\nFinish it.\nlink: claude/work\n```", WORK)))
        ITEM, = w.items()
        self.assertEqual(w.fold(ITEM)["status"], "ready")
        time.sleep(1.1)
        (WORK / "more").write_text("more\n")
        w.gitq(WORK, "add", "more")
        w.gitq(WORK, "commit", "-m", "more")
        w.run_hook(sid, WORK, GH_PRS=PR7, tp=w.transcript("on.jsonl", typed("do it here", WORK), reply("Done.", WORK)))
        self.assertEqual(w.fold(ITEM)["holder"], sid[:8], "the session's commit under its fenced hand-off claims it")

    # ------------------------------------------------- the session's item
    def session_item(self):
        # Requirements section 14, cases 14.1 to 14.6, 14.10, 14.11, 14.13, 14.15 and 14.16. stop-item.py decides;
        # every write goes through bin/work-item. Session ids here start with
        # eight hex, as a real one does: the store names its writer by them.
        w = self.world("items")
        _, WORK = w.make_work()
        ITEMS = w.ITEMS

        wi = w.wi

        def mine(id8):  # items session id8 created
            return made_by(ITEMS, id8)

        w.run_hook("a1b2c3d4-0000-1111-2222", WORK, GH_PRS=PR7)
        self.assertEqual(len(mine("a1b2c3d4")), 1, "14.1: a session with no item mints one")
        CREATED = mine("a1b2c3d4")[0]
        CREATED_ID = Path(CREATED).stem
        log = read(CREATED).split("## Log", 1)[1].strip().split("\n")[0].split()
        self.assertEqual(" ".join(log[1:4]), "a1b2c3d4 status=open owner=agent",
                         "14.1: its first log line is status=open from this session")
        self.assertEqual(re.search(r"^home=(.*)$", wi("a1b2c3d4", "fold", CREATED_ID), re.M).group(1), "o/r#7",
                         "14.5: the PR is its home")
        said = jfield(glob.glob(f"{w.GS}/metrics/sessions/*/a1b2c3d4-*.json")[0], "last_prompt")
        self.assertTrue(said, "the fixture has a last prompt")
        self.assertEqual(brief_of(CREATED), f"{said}\n\nPR: https://github.com/o/r/pull/7",
                         "14.6: the brief is the last prompt's first line, then the PR")
        self.has("14.1: the checkpoint names the minted item", rf"^{CREATED_ID}: minted, home=o/r#7$", w.ckpt("a1b2c3d4"))

        n0 = nlog(CREATED)
        w.run_hook("a1b2c3d4-0000-1111-2222", WORK, GH_PRS=PR7)
        self.assertEqual(len(mine("a1b2c3d4")), 1, "14.2: a later Stop mints no second item")
        self.assertEqual(nlog(CREATED), n0, "14.2: nothing changed, nothing logged")

        # A new last prompt: the brief is written once and never rewritten,
        # and nothing is logged.
        TP2 = w.transcript("pickup-transcript.jsonl",
                           '{"type":"queue-operation","operation":"enqueue","content":"pick up the fixture work '
                           'and finish it","timestamp":"2026-09-26T12:00:00.000Z"}')
        b0 = brief_of(CREATED)
        w.run_hook("a1b2c3d4-0000-1111-2222", WORK, tp=TP2, GH_PRS=PR7)
        self.assertEqual(brief_of(CREATED), b0, "14.6: the brief is unchanged")
        self.assertEqual(nlog(CREATED), n0, "14.2: and no line is logged")
        self.hasnt("14.4: the hook writes no status=ready", "status=ready", CREATED)

        # 14.10: a second session on the same PR writes onto the PR's one item.
        w.run_hook("d1d2d3d4-0000-1111-2222", WORK, GH_PRS=PR7)
        self.assertEqual(mine("d1d2d3d4"), [], "14.10: a second session on the PR mints nothing")
        self.has("14.10: the PR's item gets its stop line", r" d1d2d3d4 stop$", CREATED)
        self.has("14.10: the checkpoint names the PR's item", rf"^{CREATED_ID} \(homed\): stop$", w.ckpt("d1d2d3d4"))
        n0 = nlog(CREATED)
        w.run_hook("d1d2d3d4-0000-1111-2222", WORK, GH_PRS=PR7)
        self.assertEqual(nlog(CREATED), n0, "14.10: and once while nothing changes")

        # 14.11: no PR and no hand-off: no item, and the checkpoint says so.
        w.run_hook("c9c8c7c6-0000-1111-2222", WORK)
        self.assertEqual(mine("c9c8c7c6"), [], "14.11: no PR, no hand-off, no item")
        self.has("14.11: the checkpoint says why", r"^no item: no PR, and the session wrote no hand-off$",
                 w.ckpt("c9c8c7c6"))

        # 9.12: a hand-off is the session's item: a Stop with no PR leaves it.
        H = "Finish the fixture work.\nlink: https://example.invalid/card\nmodel: sonnet\neffort: low"
        NOPR = w.hand_off("c9c8c7c6-0000", H, WORK)
        n5 = nlog(w.item(NOPR))
        w.run_hook("c9c8c7c6-0000-1111-2222", WORK)
        self.assertEqual(mine("c9c8c7c6"), [str(w.item(NOPR))], "9.12: the hand-off is the session's one item")
        self.assertEqual(nlog(w.item(NOPR)), n5, "14.2: and nothing is logged")
        self.assertEqual(brief_of(w.item(NOPR)), H, "14.6: the brief is the whole hand-off, not the prompt")
        nfold = w.fold(NOPR)
        self.assertEqual([nfold[k] for k in ("status", "home", "model", "effort", "until")],
                         ["ready", "", "sonnet", "low", ""], "14.6: with the model and effort it names, and no home")

        # 14.5: once there is a PR it is the hand-off's home, and once only;
        # a PR that has an item keeps that one. A missed PR lookup is kept
        # ten minutes, so the miss above is aged first.
        os.utime(f"{w.TMPDIR}/claude-pr-miss.c9c8c7c6-0000-1111-2222", (0, 0))
        w.run_hook("c9c8c7c6-0000-1111-2222", WORK, GH_PRS=PR7.replace("/7", "/12"))
        self.assertEqual([w.fold(NOPR)[k] for k in ("status", "home")], ["ready", "o/r#12"],
                         "14.5: a later PR is the hand-off's home, and it stays ready")
        self.assertEqual(brief_of(w.item(NOPR)), H, "14.6: its brief is unchanged")
        n5 = nlog(w.item(NOPR))
        w.run_hook("c9c8c7c6-0000-1111-2222", WORK, GH_PRS=PR7.replace("/7", "/12"))
        self.assertEqual(nlog(w.item(NOPR)), n5, "14.2: and that is logged once")
        BESIDE = w.hand_off("c5c6c7c8-0000", H, WORK)
        before = read(w.item(BESIDE))
        w.run_hook("c5c6c7c8-0000-1111-2222", WORK, GH_PRS=PR7)
        self.assertEqual(read(w.item(BESIDE)), before, "14.10: a hand-off whose PR has an item takes no home")
        self.assertEqual(mine("c5c6c7c8"), [str(w.item(BESIDE))], "14.10: and nothing is minted beside it")

        # 14.15: the next session takes the item before the first Stop sees the hand-off.
        TAKEN = w.hand_off("f1f2f3f4-0000", "Finish the taken work.\nlink: https://example.invalid/card\n"
                                            "until: 2026-12-31", WORK)
        wi("f9f8f7f6-0000", "claim", TAKEN)
        before = read(w.item(TAKEN))
        w.run_hook("f1f2f3f4-0000-1111-2222", WORK)
        self.assertEqual(mine("f1f2f3f4"), [str(w.item(TAKEN))], "14.15: a taken hand-off gets no second item")
        self.assertEqual(read(w.item(TAKEN)), before, "14.15: and is left to its holder")
        self.assertEqual(w.fold(TAKEN)["until"], "2026-12-31", "14.6: a one-word until: is the item's until")

        # An until: that is an event, with spaces, cannot be one word: it stays
        # in the brief, and the Model/Effort line of the standing orders reads as well.
        H = "Ship the parser.\nlink: https://example.invalid/card\nModel: opus · Effort: high\nuntil: the lexer lands"
        EV = w.hand_off("f5f6f7f8-0000", H, WORK)
        w.run_hook("f5f6f7f8-0000-1111-2222", WORK)
        self.assertEqual(brief_of(w.item(EV)), H, "14.6: an event until: stays in the brief")
        efold = w.fold(EV)
        self.assertEqual([efold[k] for k in ("model", "effort", "until")], ["opus", "high", ""],
                         "14.6: and is no until= fact")

        # 14.16: a hand-off whose link is a PR is written onto that PR's item.
        self.assertEqual(w.hand_off("c1c2c3c4-0000", "Merge it.\nlink: https://github.com/o/r/pull/7", WORK), CREATED_ID)
        w.run_hook("c1c2c3c4-0000-1111-2222", WORK)
        self.assertEqual(mine("c1c2c3c4"), [], "14.16: a hand-off linking the PR makes no item of its own")
        self.assertEqual(brief_of(CREATED).split("\n")[0], "Merge it.", "14.16: the PR's item carries it")

        # 14.13: the PR's item is done: nothing written, no second item.
        DONE = wi("99990000-aaaa", "create", "--id", "178557840399990000", "--home", "o/r#9",
                  "--brief", "see https://example.invalid/9", "a finished PR's card")
        for line in ("status=ready", "status=claimed", "status=done evidence=https://example.invalid/9"):
            wi("99990000-aaaa", "log", DONE, *line.split())
        n9 = nlog(ITEMS / f"{DONE}.md")
        w.run_hook("e1e2e3e4-0000-1111-2222", WORK, GH_PRS='[{"url":"https://github.com/o/r/pull/9"}]')
        self.assertEqual(mine("e1e2e3e4"), [], "14.13: a done PR item gets no second item")
        self.assertEqual(nlog(ITEMS / f"{DONE}.md"), n9, "14.13: and nothing is written onto it")
        self.has("14.13: the checkpoint says so", rf"^{DONE} \(homed, done\): unchanged$", w.ckpt("e1e2e3e4"))

        # 14.10: an older open item and a newer done one share a PR: the
        # open one gets the line, and the finished one stays as it was. The
        # store refuses a second create at a home with an open item, so the
        # older one takes its home in a later line, as a claimed item does.
        OLD = wi("99990000-aaaa", "create", "--id", "178557840588880000",
                 "--brief", "see https://example.invalid/11", "the PR's open card")
        NEW = wi("99990000-aaaa", "create", "--id", "178557840688880000", "--home", "o/r#11",
                 "--brief", "see https://example.invalid/11", "the PR's finished card")
        for line in ("status=ready", "status=claimed", "status=done evidence=https://example.invalid/11"):
            wi("99990000-aaaa", "log", NEW, *line.split())
        wi("99990000-aaaa", "log", OLD, "home=o/r#11")
        self.assertEqual(wi("99990000-aaaa", "by-home", "--all", "o/r#11").split(),
                         [OLD, "open", NEW, "done"], "the two share the home, the newer one done")
        n11 = nlog(ITEMS / f"{NEW}.md")
        w.run_hook("a7a8a9a0-0000-1111-2222", WORK, GH_PRS='[{"url":"https://github.com/o/r/pull/11"}]')
        self.assertEqual(mine("a7a8a9a0"), [], "14.10: an open item beside a done one: nothing minted")
        self.has("14.10: the older open item gets the stop line", r" a7a8a9a0 stop$", ITEMS / f"{OLD}.md")
        self.assertEqual(nlog(ITEMS / f"{NEW}.md"), n11, "14.10: the newer done item is untouched")
        self.has("14.10: the checkpoint names the open item", rf"^{OLD} \(homed\): stop$", w.ckpt("a7a8a9a0"))

        # 14.3: a session that claimed an item writes onto it and mints nothing.
        CARD = wi("99990000-aaaa", "create", "--id", "178557840199990000", "--brief",
                  "see https://example.invalid/1", "a card to claim")
        wi("99990000-aaaa", "log", CARD, "status=ready")
        wi("b5b6b7b8-0000", "claim", CARD)
        w.run_hook("b5b6b7b8-0000-1111-2222", WORK, GH_PRS=PR7)
        self.assertEqual(mine("b5b6b7b8"), [], "14.3: nothing minted")
        self.has("14.3: the claimed item gets this session's line, the PR its home",
                 r" b5b6b7b8 stop home=o/r#7$", ITEMS / f"{CARD}.md")
        self.assertEqual(brief_of(ITEMS / f"{CARD}.md"), "see https://example.invalid/1", "14.3: its brief is left alone")
        n1 = nlog(ITEMS / f"{CARD}.md")
        w.run_hook("b5b6b7b8-0000-1111-2222", WORK, GH_PRS=PR7)
        self.assertEqual(nlog(ITEMS / f"{CARD}.md"), n1, "14.3: and only once while nothing changes")
        # A quarter of the lapse on, a Stop writes again, so a reader on
        # another machine, who sees only these lines, still reads it held.
        cardf = ITEMS / f"{CARD}.md"
        past = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 20 * 60))
        # every line, not only the holder's: fold reads the log by timestamp
        cardf.write_text(re.sub(r"^\d{4}-\d\d-\d\dT\S+(?= [0-9a-f]{8} )", past, read(cardf), flags=re.M))
        def remote():  # a ten-minute lapse, so the twenty-minute-old lines read lapsed
            return sh(sys.executable, str(WI), "fold", CARD,
                      env=w.env(CLAUDE_CODE_SESSION_ID="99990000-aaaa", WORK_ITEM_DIR=ITEMS,
                                WORK_ITEM_STALE_SECS=600)).split("holder_stale=")[1].split("\n")[0]
        self.assertEqual(remote(), "yes", "14.3: before the refresh, the reader sees the claim lapsed")
        w.run_hook("b5b6b7b8-0000-1111-2222", WORK, GH_PRS=PR7)
        self.assertEqual(nlog(cardf), n1 + 1, "14.3: twenty minutes quiet, the next Stop refreshes the claim")
        self.assertEqual(remote(), "no", "14.3: after it, the same reader reads it held")
        w.run_hook("b5b6b7b8-0000-1111-2222", WORK, GH_PRS=PR7)
        self.assertEqual(nlog(cardf), n1 + 1, "14.3: and not again at once")

        # A session that minted and then claims another writes onto the claimed one.
        CARD2 = wi("99990000-aaaa", "create", "--id", "178557840299990000", "--brief",
                   "see https://example.invalid/2", "a second card")
        wi("99990000-aaaa", "log", CARD2, "status=ready")
        wi("a1b2c3d4-0000", "claim", CARD2)
        n2 = nlog(CREATED)
        w.run_hook("a1b2c3d4-0000-1111-2222", WORK, GH_PRS=PR7)
        self.has("mint, then claim: the claimed item gets the line", r" a1b2c3d4 stop home=o/r#7$",
                 ITEMS / f"{CARD2}.md")
        self.assertEqual(nlog(CREATED), n2, "mint, then claim: the minted item is not written")
        self.assertEqual(len(mine("a1b2c3d4")), 1, "mint, then claim: still one minted item")

        # A last prompt that is one dash-led word still mints: it is a value, not a flag.
        TPD = w.transcript("dash-transcript.jsonl",
                           '{"type":"queue-operation","operation":"enqueue","content":"-h",'
                           '"timestamp":"2026-09-26T12:00:00.000Z"}')
        w.run_hook("e5e6e7e8-0000-1111-2222", WORK, tp=TPD, GH_PRS=PR7.replace("/7", "/8"))
        self.has("a dash-led last prompt still mints", r"^[0-9]{10}e5e6e7e8[0-9a-f]{4}: minted, home=o/r#8$", w.ckpt("e5e6e7e8"))

        # A card the session made itself is not its mint: no `stop` line from
        # its Stop, so a later Stop with nothing continuing writes no item.
        OWN = wi("a5a6a7a8-0000", "create", "--id", "178557840499990000", "--brief",
                 "see https://example.invalid/4", "a card the session wrote")
        n4 = nlog(ITEMS / f"{OWN}.md")
        w.run_hook("a5a6a7a8-0000-1111-2222", WORK)
        self.has("a card the session made is not its mint", r"^no item: ", w.ckpt("a5a6a7a8"))
        self.assertEqual(nlog(ITEMS / f"{OWN}.md"), n4, "and nothing is written onto it")

        # A session id that is not hex: skipped, and the checkpoint says so.
        w.run_hook(SID, WORK, GH_PRS=PR7)
        self.has("a non-hex session id is skipped, and said", r"^skipped: session id ", w.ckpt(SID))
        self.assertFalse(w.PICKD.exists(), "9.11: a Stop makes no pickup file")

    # ------------------------------------------------------- curia digests
    def curia_digests(self):
        # The transcript names a curia (`confer <id>` here); the Stop hook
        # stamps a floor block at the end of the file -- model text above
        # survives -- and nothing else. Idempotent across Stops. The user's
        # words are not its to write: roll.md is the curia-roll hook's, and
        # the digest refers to it by stamp.
        w = self.world("curia")
        _, WORK = w.make_work()
        CURD = w.GS / "curia" / "test-question"
        CURD.mkdir(parents=True)
        # The "Human's words" section is what the live digests still carry
        # until the curia lint curates it out: the place the hook used to
        # append quotes.
        (CURD / "digest.md").write_text(
            "# Curia: test question\n\n- id: `test-question`\n- status: open\n\n## Where this stands\n\n"
            "Model text that must survive.\n\n## Decided\n\n## Human's words\n\nLeft from before the words log.\n")
        (CURD / "roll.md").write_text("\n### 20260926t110000z\n```\nwords\n```\n")
        ROLL_BEFORE = read(CURD / "roll.md")
        TP3 = w.transcript("curia-transcript.jsonl",
                           '{"type":"queue-operation","operation":"enqueue","content":"confer test-question '
                           'please","timestamp":"2026-09-26T12:00:00.000Z"}')
        w.run_hook(SID, WORK, tp=TP3, GH_PRS=PR7)
        TH = CURD / "digest.md"
        self.has("10.1: the floor block is written", r"^<!-- floor", TH)
        self.has("the floor carries last-touched and the session", rf"^- last touched: .* session {SID[:8]} ", TH)
        self.has("the floor carries the branch state", r"^- branch: work claude/work \(0 ahead, clean\)", TH)
        self.has("10.1: model text above the floor survives", r"^Model text that must survive\.$", TH)
        self.assertEqual(read(TH).rstrip("\n").split("\n")[-1], "<!-- /floor -->",
                         "10.1: the floor is the last thing in the digest")
        self.assertTrue("confer test-question please" not in read(TH) and "(hook)" not in read(TH),
                        "the user's words are not copied into the digest")

        BLANKS1 = read(TH).split("\n").count("")
        # A second Stop rewrites, never duplicates.
        w.run_hook(SID, WORK, tp=TP3, GH_PRS=PR7)
        self.assertEqual(len(re.findall(r"^<!-- floor", read(TH), re.M)), 1, "10.2: one floor block after two Stops")
        self.assertEqual(read(TH).split("\n").count(""), BLANKS1, "the blank lines do not grow across Stops")

        # Reading a digest is not sitting on it: a session whose tool calls
        # cat or ls the digest file, with no prompt naming the curia, leaves
        # it untouched. Once bare `/curia` lists every curia (#403), every
        # sitting would otherwise stamp every curia with its own floor.
        cat = {"type": "assistant", "uuid": "a-cat", "timestamp": "2026-09-26T14:00:01.000Z",
               "message": {"role": "assistant", "model": "m", "content": [
                   {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": f"cat {TH}; ls {CURD}"}},
                   {"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": str(TH)}}]}}
        TP5 = w.transcript("curia-transcript-cat.jsonl",
                           '{"type":"queue-operation","operation":"enqueue","content":"what is open on the '
                           'board?","timestamp":"2026-09-26T14:00:00.000Z"}', json.dumps(cat))
        SID2 = "catsess0-1111-2222-3333"
        before = read(TH)
        w.run_hook(SID2, WORK, tp=TP5, GH_PRS=PR7)
        self.assertEqual(read(TH), before, "10.4: a cat/ls of the digest does not stamp it")
        self.assertNotIn(f"session {SID2[:8]}", read(TH), "no floor for the reading session")

        # A curia not yet moved to digest.md still gets its floor on thread.md.
        OLDD = w.GS / "curia" / "old-question"
        OLDD.mkdir(parents=True)
        (OLDD / "thread.md").write_text("# Curia: old question\n\n## Where this stands\n\nOld text.\n")
        TP6 = w.transcript("curia-transcript-old.jsonl",
                           '{"type":"queue-operation","operation":"enqueue","content":"confer old-question, then confer no-such-question",'
                           '"timestamp":"2026-09-26T15:00:00.000Z"}')
        w.run_hook(SID, WORK, tp=TP6, GH_PRS=PR7)
        self.has("10.5: a thread.md-only curia still gets the floor", r"^<!-- floor", OLDD / "thread.md")
        self.assertFalse((OLDD / "digest.md").exists(), "and no digest.md is invented beside it")
        self.assertEqual(read(CURD / "roll.md"), ROLL_BEFORE, "the words log roll.md is never written by the Stop hook")

        # A named curia whose digest does not exist is skipped without a write.
        self.assertEqual(sorted(os.listdir(w.GS / "curia")), ["old-question", "test-question"],
                         "10.5: no digest is invented for an unknown id")

    # ------------------------------------------- sc_salvage (dotfiles#196)
    def salvage(self):
        # Everything else runs with CLAUDE_STOP_COMMIT=off. These use a
        # throwaway repo of their own, pushed to a bare origin, so a commit
        # made here can't leak into the verdict fixtures. `hookpath` is the
        # branch's own work: base has it one way, the branch changed it, and
        # the failure mode under test is the base version coming back over it.
        w = self.world("salvage")
        SORIGIN, SWORK = w.S / "salvage-origin.git", w.S / "salvage-work"
        sh("git", "init", "-q", "--bare", str(SORIGIN), env=w.base)
        sh("git", "init", "-q", "-b", "main", str(SWORK), env=w.base)
        w.git(SWORK, "config", "user.name", "t")
        w.git(SWORK, "config", "user.email", "t@example.invalid")
        # The salvage commit forces commit.gpgsign=true, so the fixture needs
        # a key it can actually sign with; ssh signing needs no gpg agent.
        pub = w.signing_key()
        w.git(SWORK, "config", "gpg.format", "ssh")
        w.git(SWORK, "config", "user.signingkey", pub)
        w.gitq(SWORK, "remote", "add", "origin", str(SORIGIN))
        (SWORK / "f").write_text("base\n")
        (SWORK / "hookpath").write_text("guard: no\n")
        w.gitq(SWORK, "add", "f", "hookpath")
        w.gitq(SWORK, "commit", "-m", "base")
        w.gitq(SWORK, "push", "-u", "origin", "main")
        w.gitq(SWORK, "remote", "set-head", "origin", "main")
        w.gitq(SWORK, "checkout", "-b", "claude/salvage")
        with open(SWORK / "f", "a") as fh:
            fh.write("work\n")
        (SWORK / "hookpath").write_text("guard: yes\n")
        w.gitq(SWORK, "add", "f", "hookpath")
        w.gitq(SWORK, "commit", "-m", "work")
        w.gitq(SWORK, "push", "-u", "origin", "claude/salvage")
        WIP = f"wip/{SID}"
        snap = {}

        def stop_salvage(**kw):
            # GITHUB_ACTIONS and CI are unset first: this suite runs under
            # Actions, and the hook's CI refusal would otherwise win every case
            # below. The CI case sets them back on purpose.
            w.run_hook(SID, SWORK, **{"GITHUB_ACTIONS": None, "CI": None, "CLAUDE_STOP_COMMIT": "on",
                                      "GH_PRS": PR7, **kw})
            return w.ckpt(SID)

        def rev(repo, ref):
            p = subprocess.run(["git", "-C", str(repo), "rev-parse", ref], env=w.base, capture_output=True, text=True)
            return p.stdout.strip() if p.returncode == 0 else "none"

        def porcelain():
            return w.git(SWORK, "status", "--porcelain")

        def snapshot():
            snap.update(local=rev(SWORK, "HEAD"), origin=rev(SORIGIN, "claude/salvage"), wip=rev(SORIGIN, WIP))

        def untouched(label, want):  # nothing committed or pushed
            self.assertEqual(rev(SWORK, "HEAD"), snap["local"], f"{label}: local HEAD untouched")
            self.assertEqual(rev(SORIGIN, "claude/salvage"), snap["origin"], f"{label}: origin untouched")
            self.assertEqual(rev(SORIGIN, WIP), snap["wip"], f"{label}: the wip ref untouched")
            self.assertEqual(porcelain(), want, f"{label}: the edit is still sitting there, uncommitted")

        def salvaged(label, want):
            # The commit went to the wip ref and nowhere near the branch the
            # session (and its PR) is on (dotfiles#285).
            self.assertEqual(rev(SWORK, "HEAD"), snap["local"], f"{label}: the branch head is unchanged locally")
            self.assertEqual(rev(SORIGIN, "claude/salvage"), snap["origin"],
                             f"{label}: the branch head is unchanged on origin")
            self.assertNotEqual(rev(SORIGIN, WIP), "none", f"{label}: origin has the wip ref")
            self.assertEqual(rev(SWORK, f"{WIP}^"), snap["local"], f"{label}: the wip commit sits on the branch head")
            self.assertEqual(porcelain(), want, f"{label}: the files are still in the working tree")
            self.assertEqual(w.git(SORIGIN, "log", "--oneline", "--grep=^wip: session", "claude/salvage"), "",
                             f"{label}: no wip: commit reached the branch")

        def append(name, text):
            with open(SWORK / name, "a") as fh:
                fh.write(text + "\n")

        # --- happy path: dirty tree, HEAD even with @{u} -> salvaged to the wip ref
        # The failure this replaces: the same commit went onto the session's
        # branch and was pushed to the open PR (dotfiles#177, #196, #280).
        snapshot()
        append("f", "dirty")
        CKPT = stop_salvage()
        self.has("7.1: salvage happy path: salvaged to the wip ref and pushed", rf"salvaged to .{WIP}. and pushed it", CKPT)
        salvaged("7.1: salvage happy path", " M f")
        self.assertEqual(w.git(SORIGIN, "show", f"{WIP}:f").split("\n")[-1], "dirty",
                         "7.1: the wip commit carries the uncommitted content")
        # The signature itself, not %G?: verifying an ssh signature would need
        # an allowedSignersFile this fixture has no reason to carry.
        self.assertRegex(w.git(SWORK, "cat-file", "-p", WIP), re.compile(r"^gpgsig", re.M),
                         "7.1: the salvage commit is signed")
        # A second Stop in the same session: the ref moves on, still off the branch.
        snapshot()
        append("f", "dirtier")
        stop_salvage()
        salvaged("7.2: a second Stop", " M f")
        self.assertEqual(w.git(SORIGIN, "show", f"{WIP}:f").split("\n")[-1], "dirtier",
                         "7.2: the second Stop superseded the first on the wip ref")
        w.gitq(SWORK, "checkout", "--", "f")

        # --- no signing key: refused rather than pushed unsigned (dotfiles#183)
        # A cloud session has no key. Unsigned is how the salvage commit kept
        # landing unsigned commits on open pull requests, so the commit must
        # fail instead.
        snapshot()
        w.git(SWORK, "config", "--unset", "gpg.format")
        w.git(SWORK, "config", "--unset", "user.signingkey")
        append("f", "unsigned-edit")
        CKPT = stop_salvage()
        self.has("7.3: no signing key: refused", r"refused: commit failed .hook or signing.", CKPT)
        untouched("7.3: no signing key", " M f")
        w.git(SWORK, "config", "gpg.format", "ssh")
        w.git(SWORK, "config", "user.signingkey", pub)
        w.git(SWORK, "checkout", "-q", "--", "f")

        # --- under CI: refused before anything else is looked at ---------------
        # The shared PR reviewer is Claude Code inside GitHub Actions with
        # these hooks seeded; its checkout is dirty by construction. Nothing a
        # bot has is ours.
        snapshot()
        append("f", "ci-edit")
        CKPT = stop_salvage(GITHUB_ACTIONS="true")
        self.has("7.4: GITHUB_ACTIONS: refused", r"refused: running under CI", CKPT)
        untouched("7.4: GITHUB_ACTIONS", " M f")
        CKPT = stop_salvage(CI="1")
        self.has("7.4: CI: refused", r"refused: running under CI", CKPT)
        untouched("7.4: CI", " M f")
        w.gitq(SWORK, "checkout", "--", "f")

        # --- a revert of the branch's own work: refused, files named -----------
        # claude-code-action's restore, or a tool writing from a stale copy:
        # the branch changed hookpath, and now base's version is back over it.
        snapshot()
        (SWORK / "hookpath").write_text(w.git(SWORK, "show", "origin/main:hookpath") + "\n")
        CKPT = stop_salvage()
        self.has("7.5: revert to base: refused and the file is named",
                 r"refused: the working tree puts .origin/main..s version back over this branch.s changes to: hookpath",
                 CKPT)
        untouched("7.5: revert to base", " M hookpath")
        # ... even when a real edit rides along with it: the revert still wins.
        append("f", "more")
        CKPT = stop_salvage()
        self.has("7.5: revert plus a real edit: still refused", r"that is a revert, not new work", CKPT)
        untouched("7.5: revert plus a real edit", " M f\n M hookpath")
        w.gitq(SWORK, "checkout", "--", "f", "hookpath")
        # A file the branch never changed, put back to base's content, is not
        # a revert of anything -- it is simply unchanged, and the tree is not
        # dirty. A file the branch changed, edited to something that is
        # neither version, is new work and commits.
        snapshot()
        (SWORK / "hookpath").write_text("guard: yes, differently\n")
        CKPT = stop_salvage()
        self.has("7.6: a real edit to a branch-changed file: salvaged", rf"salvaged to .{WIP}. and pushed it", CKPT)
        salvaged("7.6: a real edit to a branch-changed file", " M hookpath")
        w.gitq(SWORK, "checkout", "--", "hookpath")

        # --- an untracked path base once had: refused, not committed (dotfiles#280)
        # A worktree created before an upstream commit deleted a tracked file
        # carries it on disk as an untracked leftover for the rest of the
        # worktree's life. Give the branch's own history a commit that added
        # stale.txt (so HEAD's ancestry has it, same as inheriting it from old
        # main) and a later one that removed it (so HEAD's own tree is clean,
        # same as after a rebase past the upstream deletion) -- then put the
        # bytes back by hand: exactly what a stale leftover looks like on
        # disk, whatever operation actually produced it.
        w.gitq(SWORK, "checkout", "claude/salvage")
        (SWORK / "stale.txt").write_text("history\n")
        w.gitq(SWORK, "add", "stale.txt")
        w.gitq(SWORK, "commit", "-m", "add stale.txt")
        w.gitq(SWORK, "rm", "-q", "stale.txt")
        w.gitq(SWORK, "commit", "-m", "remove stale.txt")
        w.gitq(SWORK, "push", "origin", "claude/salvage")
        (SWORK / "stale.txt").write_text("history\n")  # the stale leftover: untracked, on disk

        snapshot()
        append("f", "dirty")
        CKPT = stop_salvage()
        self.has("7.7: stale untracked leftover: refused, path named",
                 r"refused: untracked path\(s\) were tracked .* stale\.txt", CKPT)
        untouched("7.7: stale untracked leftover", " M f\n?? stale.txt")

        # ... a genuinely new untracked file, never tracked anywhere, still commits.
        (SWORK / "stale.txt").unlink()
        w.gitq(SWORK, "checkout", "--", "f")
        (SWORK / "new-file.txt").write_text("brand-new\n")
        snapshot()
        CKPT = stop_salvage()
        self.has("7.8: a genuinely new untracked file: salvaged", rf"salvaged to .{WIP}. and pushed it", CKPT)
        salvaged("7.8: a genuinely new untracked file", "?? new-file.txt")
        self.assertEqual(w.git(SORIGIN, "show", f"{WIP}:new-file.txt"), "brand-new", "the new file is on the wip ref")
        (SWORK / "new-file.txt").unlink()

        # --- secret-shaped new files: held back and named, the rest salvaged
        # The wip ref is pushed, and `.gitignore` was the only filter on `add
        # -A`. A credential new since HEAD, untracked or staged by the
        # session, stays on disk and the note names it; the salvage
        # itself is never refused for it. The public half of a key pair is
        # ordinary work.
        secrets = [".env", ".env.local", "id_ed25519", "x.pem", "x.key", "ID_RSA", "sub/secrets/token",
                   "sub/secrets/id_rsa.pub", ".aws/credentials", ".docker/config.json"]
        for p in secrets:
            (SWORK / p).parent.mkdir(parents=True, exist_ok=True)
            (SWORK / p).write_text("hunter2\n")
        (SWORK / "id_ed25519.pub").write_text("ssh-ed25519 AAAA t\n")
        (SWORK / ".env.example").write_text("TOKEN=\n")  # a placeholder, committed on purpose
        (SWORK / "new-work.txt").write_text("ordinary\n")
        # Staged by the session itself is no different: new since HEAD.
        w.gitq(SWORK, "add", ".env")
        w.gitq(SWORK, "add", "-N", "x.key")
        snapshot()
        CKPT = stop_salvage()
        self.has("secret-shaped files: the rest salvaged", rf"salvaged to .{WIP}. and pushed it", CKPT)
        for p in secrets:
            self.has(f"secret-shaped files: {p} named as held back", rf"held back as secret-shaped.*`{re.escape(p)}`",
                     CKPT)
        salvaged("secret-shaped files", "?? .aws/\n?? .docker/\n?? .env\n?? .env.example\n?? .env.local\n?? ID_RSA\n?? id_ed25519\n?? id_ed25519.pub\n"
                                        "?? new-work.txt\n?? sub/\n?? x.key\n?? x.pem")
        on_wip = w.git(SORIGIN, "ls-tree", "-r", "--name-only", WIP).split("\n")
        self.assertIn("new-work.txt", on_wip, "the ordinary new file is on the wip ref")
        self.assertIn("id_ed25519.pub", on_wip, "the public key is on the wip ref")
        self.assertIn(".env.example", on_wip, "the placeholder .env.example is on the wip ref")
        for p in secrets:
            self.assertNotIn(p, on_wip, f"{p} is not on the wip ref")
            self.assertTrue((SWORK / p).exists(), f"{p} is still on disk")
        (SWORK / "new-work.txt").unlink()
        (SWORK / "id_ed25519.pub").unlink()
        (SWORK / ".env.example").unlink()

        # ... and when the secrets are all that is dirty: nothing committed,
        # nothing pushed, the paths still named.
        snapshot()
        CKPT = stop_salvage()
        self.has("only secret-shaped files: nothing salvaged", r"nothing salvaged: every uncommitted file is secret-shaped",
                 CKPT)
        self.has("only secret-shaped files: named", r"held back as secret-shaped.*`x\.pem`", CKPT)
        untouched("only secret-shaped files", "?? .aws/\n?? .docker/\n?? .env\n?? .env.local\n?? ID_RSA\n?? id_ed25519\n?? sub/\n?? x.key\n"
                                              "?? x.pem")
        self.assertEqual(w.git(SWORK, "diff", "--cached", "--name-only"), "", "nothing is left staged")
        for p in secrets:
            (SWORK / p).unlink()
        (SWORK / "sub" / "secrets").rmdir()
        (SWORK / "sub").rmdir()
        (SWORK / ".aws").rmdir()
        (SWORK / ".docker").rmdir()

        # ... the branch's own add-delete-recreate of the same path: path
        # history looks identical to the stale-leftover case above, but the
        # bytes are new -- this is the session's own work, not dotfiles#280's
        # upstream-deletion leftover, and the content check is what tells them
        # apart.
        (SWORK / "stale.txt").write_text("new content, not history\n")
        snapshot()
        CKPT = stop_salvage()
        self.has("7.8: recreate with new content: salvaged, not refused", rf"salvaged to .{WIP}. and pushed it", CKPT)
        salvaged("7.8: recreate with new content", "?? stale.txt")
        self.assertEqual(w.git(SORIGIN, "show", f"{WIP}:stale.txt"), "new content, not history",
                         "the recreated file carries the new content, not the old")
        (SWORK / "stale.txt").unlink()

        # --- HEAD behind @{u}: refused, not committed, not pushed (dotfiles#196)
        # Simulate the remote moving on without this checkout -- a hand
        # re-push, a second session, anything -- by pushing a new commit
        # straight to origin from a scratch clone.
        CLONE = w.S / "salvage-clone"
        sh("git", "clone", "-q", str(SORIGIN), str(CLONE), env=w.base)
        w.gitq(CLONE, "checkout", "claude/salvage")
        with open(CLONE / "f", "a") as fh:
            fh.write("newer\n")
        w.gitq(CLONE, "add", "f")
        w.gitq(CLONE, "commit", "-m", "newer-upstream")
        w.gitq(CLONE, "push", "origin", "claude/salvage")

        snapshot()
        append("f", "stale-edit")
        CKPT = stop_salvage()
        self.has("7.9: behind @{u}: refused", r"refused: .claude/salvage. is 1 commit\(s\) behind .origin/claude/salvage.",
                 CKPT)
        untouched("7.9: behind @{u}", " M f")

    # ------------------------------------------------- the state repo push
    def state_push(self):
        w = self.world("state")
        _, WORK = w.make_work()

        def stamp(clone):  # the push-debounce stamp: in the clone's git dir, never tracked
            return Path(clone) / ".git" / "claude-last-state-push"

        def subject(origin):
            """The subject of the clone's commit the last push landed: origin's
            tip, or its second parent where the push merged onto a moved tip."""
            tip = "main^2" if w.git(origin, "log", "-1", "--format=%s", "main").startswith("State: merge ") else "main"
            return re.sub(r" \(.*", "", w.git(origin, "log", "-1", "--format=%s", tip))

        # --- no flock: a Stop still commits and pushes the state repo ----------
        # macOS ships no flock, and a bare `flock -w 90 9 || exit 0` silently
        # skipped everything below the checkpoint write on every Mac Stop. The
        # push lock is flock(2) through lib/lock.py now. A flock that fails -- as a
        # missing one does -- shadows the real one on Linux, so this proves
        # the macOS path everywhere.
        self.assertFalse([ln for ln in HOOK.read_text().splitlines() if re.search(r"^[^#]*\bflock\b", ln)],
                         "the hook never calls flock")
        flock_called = w.S / "flock-called"
        (w.BIN / "flock").write_text('#!/bin/sh\ntouch "${FLOCK_CALLED:-/dev/null}"; exit 127\n')
        (w.BIN / "flock").chmod(0o755)
        SRORIGIN, SREPO = w.make_state("state-repo")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SREPO, FLOCK_CALLED=flock_called)
        self.assertEqual(subject(SRORIGIN), f"State: work session {SID[:8]}",
                         "5.2: no flock: the state repo got the session commit")
        self.assertFalse(flock_called.exists(), "no flock: the fake flock was never called")
        self.assertTrue(push_lock_free(SREPO), "5.2: no flock: the push lock is released after the Stop")
        self.assertTrue((SREPO / ".git" / "claude-state-push.lock").exists(),
                        "the push lock lives in the clone")
        self.assertFalse((w.TMPDIR / "claude-state-push.lock").exists(),
                         "the push lock lives in the clone, not under TMPDIR")
        (w.BIN / "flock").unlink()

        # --- cloud: a clone on the harness's claude/* branch lands on main ------
        # The state repo has no PRs; pushing HEAD would strand the commit on
        # a claude/* branch. The debounce stamp never holds a cloud push back.
        CORIGIN, CREPO = w.make_state("state-cloud")
        w.gitq(CREPO, "checkout", "-q", "-b", "claude/harness-named")
        stamp(CREPO).write_text(f"{int(time.time())}\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=CREPO, CLAUDE_CODE_REMOTE="true")
        self.assertEqual(subject(CORIGIN), f"State: work session {SID[:8]}", "13.3: cloud, a push a moment ago: pushed all the same")
        self.assertEqual(jfield(CREPO / "state/global/metrics/sessions" / SID[:2] / f"{SID}.json", "verdict"),
                         "archivable", "13.3: and the verdict was archivable")
        self.assertEqual(w.git(CORIGIN, "branch", "--list", "claude/*"), "", "cloud: no claude/* branch pushed")
        self.assertEqual(w.git(CREPO, "rev-parse", "--abbrev-ref", "HEAD"), "main",
                         "cloud: the clone is parked on main, nothing unpushed for the harness check")

        # --- a conflicting state-repo pull is backed out, never left mid-rebase
        # Upstream and this clone both add one path with different bytes: the
        # Stop's own commit conflicts on `pull --rebase`, and a rebase left in
        # place would wedge the clone for every later Stop.
        SRCLONE = w.S / "state-clone"
        sh("git", "clone", "-q", "-b", "main", str(SRORIGIN), str(SRCLONE), env=w.base)
        rel = "state/global/both.txt"
        (SRCLONE / rel).write_text("upstream\n")
        w.gitq(SRCLONE, "add", rel)
        w.gitq(SRCLONE, "commit", "-m", "upstream-conflict")
        w.gitq(SRCLONE, "push", "origin", "main")
        (SREPO / rel).write_text("local\n")
        stamp(SREPO).unlink(missing_ok=True)  # past the push debounce

        # In the cloud the clone dies with the VM, so a failed push is a reason.
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SREPO, CLAUDE_CODE_REMOTE="true")
        gd = Path(w.git(SREPO, "rev-parse", "--absolute-git-dir"))
        self.assertFalse((gd / "rebase-merge").is_dir(), "13.4: conflicting pull: no rebase left in progress")
        self.assertFalse((gd / "rebase-apply").is_dir(), "13.4: conflicting pull: no apply-backend rebase left either")
        self.assertEqual(subprocess.run(["git", "-C", str(SREPO), "symbolic-ref", "-q", "HEAD"], env=w.base,
                                        capture_output=True).returncode, 0, "conflicting pull: still on main")
        ck = sorted(glob.glob(f"{SREPO}/state/global/log/auto/*/*-work-{SID[:8]}.md"))
        self.assertTrue(ck and "state-repo push failed" in read(ck[0]),
                        "13.5: conflicting pull: the verdict says the push failed")
        rec = SREPO / "state" / "global" / "metrics" / "sessions" / SID[:2] / f"{SID}.json"
        self.assertEqual(jfield(rec, "verdict"), "not archivable: state-repo push failed",
                         "13.5: conflicting pull: and so does the metrics record")

        # The local twin: the same failed push on a machine that keeps its
        # clone. The commit is the promise there, and it held
        # (dotfiles#149). It needs a change of its own: within the same clock
        # second as the cloud Stop above, its checkpoint and metrics match
        # HEAD, so it would commit nothing and never reach the push.
        stamp(SREPO).unlink(missing_ok=True)
        (SREPO / "state" / "global" / "twin.txt").write_text("twin\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SREPO)
        self.assertEqual(w.git(SRORIGIN, "log", "-1", "--format=%s", "main"), "upstream-conflict",
                         "13.6: conflicting pull, local: the push really failed")
        self.assertEqual(verdict(ck[0]), "archivable", "13.6: conflicting pull, local: the verdict stays archivable")
        self.assertEqual(jfield(rec, "verdict"), "archivable", "conflicting pull, local: and so does the metrics record")

        # A failed push stamps the window too: the push above failed a moment
        # ago, so this Stop commits and makes no second push attempt (each
        # one fetches first, and a fetch rewrites FETCH_HEAD).
        def fetched():
            return (SREPO / ".git" / "FETCH_HEAD").stat().st_mtime_ns
        f0 = fetched()
        (SREPO / "state" / "global" / "more.txt").write_text("more\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SREPO)
        self.assertEqual(fetched(), f0, "13.6: failed push: the next Stop in the window does not try again")

        # --- a stale rebase-merge dir holding only an autostash is cleared ----
        # A rebase killed before it began leaves just `autostash` behind:
        # `pull --rebase` refuses to start and `rebase --abort` refuses too (no
        # head-name), so every later Stop committed and none pushed. The Stop
        # clears it, keeps the autostash in the stash list, and pushes.
        STALE = w.S / "state-stale"
        sh("git", "clone", "-q", "-b", "main", str(SRORIGIN), str(STALE), env=w.base)
        w.git(STALE, "config", "user.name", "t")
        w.git(STALE, "config", "user.email", "t@example.invalid")
        w.gitq(SRCLONE, "pull", "-q", "--rebase")
        (SRCLONE / "state" / "global" / "ahead.txt").write_text("ahead\n")
        w.gitq(SRCLONE, "add", "state/global/ahead.txt")
        w.gitq(SRCLONE, "commit", "-m", "origin-ahead")
        w.gitq(SRCLONE, "push", "origin", "main")
        (STALE / "untracked-keep.txt").write_text("keep\n")
        sgd = Path(w.git(STALE, "rev-parse", "--absolute-git-dir"))
        (STALE / "state" / "global" / "dirty.txt").write_text("dirty\n")
        w.gitq(STALE, "add", "state/global/dirty.txt")
        auto = w.git(STALE, "stash", "create")
        w.gitq(STALE, "reset", "-q")
        (STALE / "state" / "global" / "dirty.txt").unlink()
        (sgd / "rebase-merge").mkdir()
        (sgd / "rebase-merge" / "autostash").write_text(auto + "\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=STALE, CLAUDE_CODE_REMOTE="true")
        self.assertFalse((sgd / "rebase-merge").is_dir(), "stale rebase: the dir is cleared")
        self.assertIn(auto, w.git(STALE, "stash", "list", "--format=%H"), "stale rebase: the autostash is kept")
        self.assertEqual(w.git(STALE, "rev-list", "--left-right", "--count", "HEAD...origin/main"), "0\t0",
                         "stale rebase: the clone is even with origin")
        self.assertEqual(subject(SRORIGIN), f"State: work session {SID[:8]}", "stale rebase: the Stop's commit landed")
        self.assertTrue((STALE / "untracked-keep.txt").is_file(), "stale rebase: untracked files untouched")

        # --- an untracked file in the way of the pull is set aside, not a wedge
        # Upstream adds a path this clone holds untracked: `pull --rebase`
        # refuses to check it out, and every later Stop failed the same way.
        # The Stop pulls past it and puts the local bytes back as a change.
        w.gitq(SRCLONE, "pull", "-q", "--rebase")
        (SRCLONE / "drafts").mkdir(exist_ok=True)
        (SRCLONE / "drafts" / "collide.md").write_text("upstream\n")
        w.gitq(SRCLONE, "add", "drafts/collide.md")
        w.gitq(SRCLONE, "commit", "-m", "upstream-adds-collide")
        w.gitq(SRCLONE, "push", "origin", "main")
        (STALE / "drafts").mkdir(exist_ok=True)
        (STALE / "drafts" / "collide.md").write_text("local\n")
        (STALE / "state" / "global" / "change.txt").write_text("change\n")
        stamp(STALE).unlink(missing_ok=True)
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=STALE, CLAUDE_CODE_REMOTE="true")
        self.assertEqual(w.git(STALE, "rev-list", "--left-right", "--count", "HEAD...origin/main"), "0\t0",
                         "13.7: untracked collision: the clone is even with origin")
        self.assertEqual(subject(SRORIGIN), f"State: work session {SID[:8]}",
                         "untracked collision: the Stop's commit landed")
        self.assertEqual(read(STALE / "drafts" / "collide.md"), "local\n",
                         "13.7: untracked collision: the local bytes are back")
        self.assertIn(" M drafts/collide.md", w.git(STALE, "status", "--porcelain"),
                      "13.7: untracked collision: kept as a local change for the next Stop")
        self.assertFalse((sgd / "claude-pull-aside").exists(), "untracked collision: nothing left aside")

        # ... the same through a replayed local commit: it adds the path, a
        # later one deletes it, the file is back on disk untracked, and
        # upstream moved elsewhere. And a file a killed run left aside is
        # put back by the next one.
        (STALE / "drafts" / "replayed.md").write_text("first\n")
        w.gitq(STALE, "add", "drafts/replayed.md")
        w.gitq(STALE, "commit", "-m", "local-adds-replayed")
        w.gitq(STALE, "rm", "-q", "drafts/replayed.md")
        w.gitq(STALE, "commit", "-m", "local-deletes-replayed")
        (STALE / "drafts" / "replayed.md").write_text("again\n")
        (SRCLONE / "state" / "global" / "elsewhere.txt").write_text("elsewhere\n")
        w.gitq(SRCLONE, "add", "state/global/elsewhere.txt")
        w.gitq(SRCLONE, "commit", "-m", "upstream-elsewhere")
        w.gitq(SRCLONE, "push", "origin", "main")
        left = sgd / "claude-pull-aside" / "99999" / "drafts" / "left.md"
        left.parent.mkdir(parents=True)
        left.write_text("left\n")
        (STALE / "state" / "global" / "change.txt").write_text("change 2\n")
        stamp(STALE).unlink(missing_ok=True)
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=STALE, CLAUDE_CODE_REMOTE="true")
        self.assertEqual(w.git(STALE, "rev-list", "--left-right", "--count", "HEAD...origin/main"), "0\t0",
                         "replayed collision: the clone is even with origin")
        self.assertEqual(read(STALE / "drafts" / "replayed.md"), "again\n", "replayed collision: local bytes kept")
        self.assertEqual(read(STALE / "drafts" / "left.md"), "left\n", "13.8: killed run's leftover: put back")
        self.assertFalse((sgd / "claude-pull-aside").exists(), "killed run's leftover: nothing left aside")

        # a leftover the disk has superseded is dropped, never put over it
        old = sgd / "claude-pull-aside" / "99998" / "drafts" / "left.md"
        old.parent.mkdir(parents=True)
        old.write_text("stale\n")
        (STALE / "state" / "global" / "change.txt").write_text("change 3\n")
        stamp(STALE).unlink(missing_ok=True)
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=STALE, CLAUDE_CODE_REMOTE="true")
        self.assertEqual(read(STALE / "drafts" / "left.md"), "left\n", "13.8: superseded leftover: disk copy kept")
        self.assertFalse((sgd / "claude-pull-aside").exists(), "13.8: superseded leftover: dropped, not left aside")

        # ... and when the pull fails anyway (a real conflict), the file set
        # aside goes back untracked with its own bytes.
        for repo, text in ((SRCLONE, "upstream\n"), (STALE, "local\n")):
            (repo / "state" / "global" / "clash.txt").write_text(text)
            w.gitq(repo, "add", "state/global/clash.txt")
            w.gitq(repo, "commit", "-m", "clash")
        (SRCLONE / "drafts").mkdir(exist_ok=True)
        (SRCLONE / "drafts" / "aside.md").write_text("upstream\n")
        w.gitq(SRCLONE, "add", "drafts/aside.md")
        w.gitq(SRCLONE, "commit", "-m", "upstream-adds-aside")
        w.gitq(SRCLONE, "push", "origin", "main")
        (STALE / "drafts" / "aside.md").write_text("local\n")
        stamp(STALE).unlink(missing_ok=True)
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=STALE, CLAUDE_CODE_REMOTE="true")
        self.assertIn("?? drafts/aside.md", w.git(STALE, "status", "--porcelain"), "failed pull: set-aside file back untracked")
        self.assertEqual(read(STALE / "drafts" / "aside.md"), "local\n", "failed pull: with its own bytes")
        self.assertFalse((sgd / "claude-pull-aside").exists(), "failed pull: nothing left aside")

        # --- the board's items/ are committed like any other state ------------
        # No lint stands between an item and the commit; the push lock is
        # still released. (The failed push above holds the window, so this
        # checks the commit only.)
        it = "state/global/items/1790000000d654192b.md"
        (SREPO / "state" / "global" / "items").mkdir(parents=True, exist_ok=True)
        (SREPO / it).write_text("- [ ] an item https://example.invalid/8\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SREPO)
        self.assertEqual(subprocess.run(["git", "-C", str(SREPO), "cat-file", "-e", f"HEAD:{it}"], env=w.base,
                                        capture_output=True).returncode, 0, "12.2: items/: a new item is committed")
        self.assertTrue(push_lock_free(SREPO), "items/: the push lock is released")

        # --- a detached HEAD is put back on main, nothing stranded ----------
        # A rebase killed past its first checkout, cleared by `rebase --quit`,
        # left HEAD detached: every later Stop committed onto no branch and
        # none pushed, for four days (2026-11-12). main itself held commits
        # the detached line lacked. The Stop reattaches, merges those back,
        # and pushes all of it.
        DET = w.S / "state-detached"
        sh("git", "clone", "-q", "-b", "main", str(SRORIGIN), str(DET), env=w.base)
        w.git(DET, "config", "user.name", "t")
        w.git(DET, "config", "user.email", "t@example.invalid")
        shared = DET / "state" / "global" / "shared.txt"
        shared.write_text("one\ntwo\nthree\nfour\nfive\n")
        w.gitq(DET, "add", "state/global/shared.txt")
        w.gitq(DET, "commit", "-m", "shared-base")
        w.gitq(DET, "push", "-q", "origin", "main")
        (DET / "state" / "global" / "stranded.txt").write_text("on main only\n")
        shared.write_text("ONE\ntwo\nthree\nfour\nfive\n")
        w.gitq(DET, "add", "state/global/stranded.txt", "state/global/shared.txt")
        w.gitq(DET, "commit", "-m", "stranded-on-main")
        w.gitq(DET, "checkout", "-q", "--detach", "origin/main")
        (DET / "state" / "global" / "detached.txt").write_text("on no branch\n")
        w.gitq(DET, "add", "state/global/detached.txt")
        w.gitq(DET, "commit", "-m", "detached-work")
        OTHER = w.S / "state-other-machine"
        sh("git", "clone", "-q", "-b", "main", str(SRORIGIN), str(OTHER), env=w.base)
        w.git(OTHER, "config", "user.name", "t")
        w.git(OTHER, "config", "user.email", "t@example.invalid")
        (OTHER / "state" / "global" / "elsewhere.txt").write_text("other machine\n")
        w.gitq(OTHER, "add", "state/global/elsewhere.txt")
        w.gitq(OTHER, "commit", "-m", "other-machine")
        w.gitq(OTHER, "push", "origin", "main")
        # The Stop's own rewrite of a file a stranded commit also touched:
        # merged into that dirty tree, main's commits went to rescue/.
        shared.write_text("one\ntwo\nthree\nfour\nFIVE\n")
        stamp(DET).unlink(missing_ok=True)
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=DET)
        self.assertEqual(w.git(DET, "symbolic-ref", "HEAD"), "refs/heads/main", "detached: back on main")
        self.assertEqual(w.git(DET, "rev-list", "--left-right", "--count", "HEAD...origin/main"), "0\t0",
                         "detached: the clone is even with origin")
        for f in ("stranded.txt", "detached.txt", "elsewhere.txt"):
            self.assertEqual(subprocess.run(["git", "-C", str(SRORIGIN), "cat-file", "-e", f"main:state/global/{f}"],
                                            env=w.base).returncode, 0, f"detached: {f} reached origin")
        self.assertEqual(w.git(SRORIGIN, "show", "main:state/global/shared.txt"), "ONE\ntwo\nthree\nfour\nFIVE",
                         "detached: the stranded edit and the Stop's dirty one both reached origin")
        self.assertEqual(w.git(DET, "branch", "--list", "rescue/*"), "", "detached: no rescue branch left")

        # --- a clone that cannot take a commit safely refuses it, loudly ----
        def fresh(name):
            c = w.S / name
            sh("git", "clone", "-q", "-b", "main", str(SRORIGIN), str(c), env=w.base)
            w.git(c, "config", "user.name", "t")
            w.git(c, "config", "user.email", "t@example.invalid")
            stamp(c).unlink(missing_ok=True)
            return c

        def head_of(c):
            return w.git(c, "rev-parse", "HEAD")

        def ckpt_in(c):  # the checkpoint lives in the clone it reports on
            return sorted(glob.glob(f"{c}/state/global/log/auto/*/*-work-{SID[:8]}.md"))[0]

        # An autostash pop that conflicted left markers in a state file;
        # `add` would mark them resolved and commit them to main.
        MK = fresh("state-markers")
        h0 = head_of(MK)
        (MK / "state" / "global" / "marked.txt").write_text("<<<<<<< Updated upstream\na\n=======\nb\n>>>>>>> Stashed changes\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=MK)
        self.assertEqual(head_of(MK), h0, "markers: nothing committed")
        self.assertEqual(subprocess.run(["git", "-C", str(SRORIGIN), "cat-file", "-e", "main:state/global/marked.txt"],
                                        env=w.base, capture_output=True).returncode, 128, "markers: never reach origin")

        # A SIGKILLed git's index.lock, past any bounded step's age, is cleared.
        LK = fresh("state-lock")
        lock = Path(w.git(LK, "rev-parse", "--absolute-git-dir")) / "index.lock"
        lock.write_text("")
        os.utime(lock, (time.time() - 3600, time.time() - 3600))
        (LK / "state" / "global" / "after-lock.txt").write_text("x\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=LK)
        self.assertFalse(lock.exists(), "stale index.lock: removed")
        self.assertEqual(subprocess.run(["git", "-C", str(SRORIGIN), "cat-file", "-e", "main:state/global/after-lock.txt"],
                                        env=w.base, capture_output=True).returncode, 0, "stale index.lock: the commit landed")

        # A clone left on another branch pushed to origin/<branch> with exit 0
        # while main never moved; it now commits nothing and says why.
        OB = fresh("state-offbranch")
        w.gitq(OB, "checkout", "-q", "-b", "side", "--track", "origin/main")
        h0 = head_of(OB)
        (OB / "state" / "global" / "side.txt").write_text("x\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=OB)
        self.assertEqual(head_of(OB), h0, "off main: nothing committed")
        self.assertEqual(w.git(SRORIGIN, "branch", "--list", "side"), "", "off main: no branch pushed")
        self.assertIn("clone on side, not main", verdict(ckpt_in(OB)), "off main: the verdict says why")

        # A seven-`=` line alone is a setext underline, not a conflict.
        ST = fresh("state-setext")
        (ST / "state" / "global" / "setext.md").write_text("Summary\n=======\n\ntext\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=ST)
        self.assertEqual(subprocess.run(["git", "-C", str(SRORIGIN), "cat-file", "-e", "main:state/global/setext.md"],
                                        env=w.base, capture_output=True).returncode, 0, "setext underline: committed")

        # A commit made inside a stopped rebase was lost to the next --abort.
        RB = fresh("state-rebase")
        rbd = Path(w.git(RB, "rev-parse", "--absolute-git-dir")) / "rebase-merge"
        rbd.mkdir()
        (rbd / "head-name").write_text("refs/heads/main\n")
        (rbd / "onto").write_text(head_of(RB) + "\n")
        h0 = head_of(RB)
        (RB / "state" / "global" / "mid-rebase.txt").write_text("x\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=RB)
        self.assertEqual(head_of(RB), h0, "stopped rebase: nothing committed")
        self.assertTrue(rbd.is_dir(), "stopped rebase: a person's rebase is left alone")
        self.assertIn("rebase-merge in progress", verdict(ckpt_in(RB)), "stopped rebase: the verdict names it")

        # The hook's own pull, killed before its --abort, left a rebase under
        # its mark: the next Stop backs it out and commits.
        OWN = fresh("state-own-rebase")
        (OTHER / "state" / "global" / "own.txt").write_text("theirs\n")
        w.gitq(OTHER, "pull", "-q", "--rebase", "origin", "main")
        w.gitq(OTHER, "add", "state/global/own.txt")
        w.gitq(OTHER, "commit", "-m", "theirs")
        w.gitq(OTHER, "push", "origin", "HEAD:main")
        (OWN / "state" / "global" / "own.txt").write_text("ours\n")
        w.gitq(OWN, "add", "state/global/own.txt")
        w.gitq(OWN, "commit", "-m", "ours")
        w.gitq(OWN, "pull", "-q", "--rebase")
        ogd = Path(w.git(OWN, "rev-parse", "--absolute-git-dir"))
        self.assertTrue((ogd / "rebase-merge" / "head-name").is_file(), "own rebase: the setup left one stopped")
        (ogd / "claude-pull-running").write_text("1\n")
        (OWN / "state" / "global" / "after-rebase.txt").write_text("x\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=OWN)
        self.assertFalse((ogd / "rebase-merge").exists(), "own rebase: backed out")
        self.assertEqual(w.git(OWN, "symbolic-ref", "HEAD"), "refs/heads/main", "own rebase: back on main")
        self.assertEqual(subprocess.run(["git", "-C", str(OWN), "cat-file", "-e", "HEAD:state/global/after-rebase.txt"],
                                        env=w.base, capture_output=True).returncode, 0, "own rebase: the Stop's commit landed")

        # Detached, and main's stranded commit conflicts with the detached
        # line: main's commits stay on rescue/, and the verdict says where.
        RS = fresh("state-rescue")
        (RS / "state" / "global" / "both.txt").write_text("main's\n")
        w.gitq(RS, "add", "state/global/both.txt")
        w.gitq(RS, "commit", "-m", "main-side")
        w.gitq(RS, "checkout", "-q", "--detach", "origin/main")
        (RS / "state" / "global" / "both.txt").write_text("detached\n")
        w.gitq(RS, "add", "state/global/both.txt")
        w.gitq(RS, "commit", "-m", "detached-side")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=RS)
        rescue = w.git(RS, "for-each-ref", "--format=%(refname:short)", "refs/heads/rescue/main-*")
        self.assertRegex(rescue, r"^rescue/main-\S+$", "conflicted reattach: one rescue branch")
        self.assertEqual(w.git(RS, "log", "-1", "--format=%s", rescue), "main-side", "conflicted reattach: it holds main's commit")
        self.assertEqual(w.git(RS, "symbolic-ref", "HEAD"), "refs/heads/main", "conflicted reattach: back on main")
        self.assertFalse(w.git(RS, "ls-files", "-u"), "conflicted reattach: no merge left half-done")
        self.assertIn(f"main's commits kept on {rescue}", verdict(ckpt_in(RS)), "conflicted reattach: the verdict names it")
        self.has("conflicted reattach: the checkpoint names it", re.escape(f"`{rescue}`"), ckpt_in(RS))

    def state_card_being_written(self):
        # A card write that outlasts the catch-up's wait leaves the clone
        # behind with nothing for a person to clear, and the next push catches up.
        w = self.world("card-held")
        _, WORK = w.make_work()
        origin, A = w.make_state("held-a")
        card = A / "state/global/items/x.md"
        card.parent.mkdir()
        card.write_text("1\n")
        (A / ".gitignore").write_text("state/global/metrics/metrics.json\n")
        w.gitq(A, "add", "state", ".gitignore")
        w.gitq(A, "commit", "-m", "card")
        w.gitq(A, "push", "origin", "main")
        B = w.S / "held-b"
        sh("git", "clone", "-q", "-b", "main", str(origin), str(B), env=w.base)
        for c in (A, B):
            w.git(c, "config", "user.name", "t")
            w.git(c, "config", "user.email", "t@example.invalid")
        card.write_text("1\n2\n")
        w.gitq(A, "commit", "-am", "theirs")
        w.gitq(A, "push", "origin", "main")
        held = "cccc3333-0000-1111-2222"
        fd = os.open(B / "state/global/items", os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH)
            w.run_hook(held, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=B)
        finally:
            os.close(fd)
        ck = w.ckpt(held, B / "state/global/log/auto")
        self.assertNotEqual(w.git(B, "rev-list", "--count", "HEAD..origin/main"), "0", "held: the clone stays behind")
        self.assertEqual(w.git(B, "rev-list", "--count", "origin/main..HEAD"), "0", "held: its commits were pushed")
        self.hasnt("held: no change to commit or drop is named", r"^\*\*BEHIND ORIGIN\*\*", ck)
        self.assertNotIn("local change", verdict(ck), "held: nor in the verdict")
        (B / ".git" / "claude-last-state-push").unlink()
        w.run_hook(held, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=B)
        self.assertEqual(w.git(B, "rev-list", "--count", "HEAD..origin/main"), "0", "let go: the next Stop catches up")

    def state_merge(self):
        # --- a merge the hook starts is never left in progress ---------------
        # A rescue branch that conflicts is retried on every Stop. The merge
        # stopped on its conflicts in the tree every session writes to, the
        # back-out after it did not take, and MERGE_HEAD sat there: no commit,
        # no pull and no scoping lock for any session, for 25 minutes
        # (2026-11-17).
        w = self.world("merge")
        _, WORK = w.make_work()
        RESCUE = "rescue/main-000000000000"
        CLEAN = "rescue/main-111111111111"
        # git, with a person merging $PERSON_MERGES just before any merge.
        # $MERGE_LOG takes each merge's arguments; $OLD_GIT is a git with no
        # `merge-tree --write-tree`.
        (w.BIN / "git").write_text(f"""#!/bin/sh
[ "$1" = merge ] && [ -n "${{MERGE_LOG:-}}" ] && echo "$*" >> "$MERGE_LOG"
[ "$1" = merge-tree ] && [ -n "${{OLD_GIT:-}}" ] && exit 129
if [ "$1" = merge ] && [ -n "${{PERSON_MERGES:-}}" ]; then
  {shutil.which("git")} merge -q --no-edit "$PERSON_MERGES"
fi
exec {shutil.which("git")} "$@"
""")
        (w.BIN / "git").chmod(0o755)

        def stranded(name):
            """A clone on main beside two rescue branches: RESCUE conflicts on
            both.txt, CLEAN merges cleanly and touches notes.txt, which is no
            one's to commit."""
            _, c = w.make_state(name)
            w.git(c, "config", "user.name", "t")
            w.git(c, "config", "user.email", "t@example.invalid")
            g = c / "state" / "global"
            for f in (g / "both.txt", c / "notes.txt"):
                f.write_text("base\n")
            w.gitq(c, "add", "state/global/both.txt", "notes.txt")
            w.gitq(c, "commit", "-m", "base")
            w.gitq(c, "checkout", "-q", "-b", RESCUE)
            (g / "both.txt").write_text("main's\n")
            w.gitq(c, "commit", "-a", "-m", "main-side")
            w.gitq(c, "checkout", "-q", "-b", CLEAN, "main")
            (c / "notes.txt").write_text("main's\n")
            w.gitq(c, "commit", "-a", "-m", "main-side, clean")
            w.gitq(c, "checkout", "-q", "main")
            (g / "both.txt").write_text("detached\n")
            w.gitq(c, "commit", "-a", "-m", "detached-side")
            w.gitq(c, "push", "origin", "main")
            return c, g, Path(w.git(c, "rev-parse", "--absolute-git-dir"))

        def stop(c, **env):
            (c / ".git" / "claude-last-state-push").unlink(missing_ok=True)
            w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=c, **env)

        def committed(c, path):
            return subprocess.run(["git", "-C", str(c), "cat-file", "-e", f"HEAD:{path}"], env=w.base,
                                  capture_output=True).returncode == 0

        def ckpt_in(c):
            return sorted(glob.glob(f"{c}/state/global/log/auto/*/*-work-{SID[:8]}.md"))[0]

        def kept(c):
            return w.git(c, "for-each-ref", "--format=%(refname:short)", "refs/heads/rescue/").split()

        # A branch that conflicts never starts a merge; one that merges
        # cleanly is fast-forwarded to, as a merge commit built off the tree.
        c, g, gd = stranded("merge-clean")
        tip = w.git(c, "rev-parse", CLEAN)
        stop(c, MERGE_LOG=w.S / "merges")
        merges = read(w.S / "merges").split()
        self.assertEqual(merges[:3], ["merge", "-q", "--ff-only"], "clean: the one merge is a fast-forward")
        self.assertEqual(len(merges), 4, "clean: and there is only one")
        self.assertEqual(w.git(c, "rev-list", "--parents", "-n1", merges[3]).split()[2], tip,
                         "clean: to a merge commit, the clean branch its second parent")
        self.assertIn("main-side, clean", w.git(c, "log", "--format=%s", "origin/main"), "clean: its commit reached main")
        self.assertFalse((gd / "MERGE_HEAD").exists(), "clean: no merge left in progress")
        self.assertEqual(kept(c), [RESCUE], "clean: the conflicting branch is kept, the clean one merged")
        self.assertEqual(read(c / "notes.txt"), "main's\n", "clean: its change is in the tree")
        self.assertEqual(read(g / "both.txt"), "detached\n", "clean: the conflicted file is untouched")
        (g / "next.txt").write_text("x\n")
        stop(c)
        self.assertTrue(committed(c, "state/global/next.txt"), "clean: the next Stop commits")

        # A clean branch touching a file a session has not committed: the
        # fast-forward refuses up front and the file keeps its bytes.
        c, g, gd = stranded("merge-dirty")
        (c / "notes.txt").write_text("a session's, uncommitted\n")
        stop(c)
        self.assertFalse((gd / "MERGE_HEAD").exists(), "dirty: no merge left in progress")
        self.assertEqual(read(c / "notes.txt"), "a session's, uncommitted\n", "dirty: the uncommitted file keeps its bytes")
        self.assertEqual(kept(c), [RESCUE, CLEAN], "dirty: both branches kept")

        # A git too old to write the merged tree merges nothing.
        c, g, gd = stranded("merge-old-git")
        h0 = w.git(c, "rev-parse", "HEAD")
        stop(c, OLD_GIT=1, MERGE_LOG=w.S / "merges-old")
        self.assertEqual(read(w.S / "merges-old"), "", "old git: no merge was started")
        self.assertEqual(kept(c), [RESCUE, CLEAN], "old git: both branches kept")
        self.assertEqual(w.git(c, "rev-list", "--merges", f"{h0}..HEAD"), "", "old git: no merge commit")

        # A person's merge in progress: left alone, nothing committed.
        c, g, gd = stranded("merge-person")
        w.gitq(c, "merge", "-q", "--no-edit", "-m", "m", RESCUE)
        h0 = w.git(c, "rev-parse", "HEAD")
        stop(c)
        self.assertTrue((gd / "MERGE_HEAD").exists(), "a person's merge: left alone")
        self.assertEqual(w.git(c, "rev-parse", "HEAD"), h0, "a person's merge: nothing committed")
        self.assertIn("state repo not committed", verdict(ckpt_in(c)), "a person's merge: the verdict says so")

        # A person starts a merge while the Stop runs, just before the hook's
        # fast-forward to a clean merge: the fast-forward refuses and theirs
        # is left as it is.
        c, g, gd = stranded("merge-beside")
        stop(c, PERSON_MERGES=RESCUE)
        self.assertEqual(read(gd / "MERGE_HEAD").strip(), w.git(c, "rev-parse", RESCUE), "beside: the person's merge is still in progress")
        self.assertTrue(w.git(c, "ls-files", "-u"), "beside: with its conflicts")
        self.assertIn(CLEAN, kept(c), "beside: the clean branch is kept")

    def state_two_machines(self):
        # --- two clones push at once: no pull, no stash, every appended line kept
        # The push builds its commit on origin's tip off the tree (claude#594's
        # way), so a moved tip is merged, never rebased into: nothing stashes
        # a session's uncommitted file, and two machines' appends to one
        # append-only log both survive.
        w = self.world("two")
        _, WORK = w.make_work()
        ORIGIN, A = w.make_state("two-a")
        log = "state/global/commits.jsonl"
        (A / log).write_text('{"n":"seed"}\n')
        (A / "notes.txt").write_text("base\n")
        # As the real state repo has it: the rollup every Stop rewrites is derived, never a record.
        (A / ".gitignore").write_text("state/global/metrics/metrics.json\n")
        w.gitq(A, "add", log, "notes.txt", ".gitignore")
        w.gitq(A, "commit", "-m", "base")
        w.gitq(A, "push", "-q", "origin", "main")
        B = w.S / "two-b"
        sh("git", "clone", "-q", "-b", "main", str(ORIGIN), str(B), env=w.base)
        for c in (A, B):
            w.git(c, "config", "user.name", "t")
            w.git(c, "config", "user.email", "t@example.invalid")
        # B signs: its merge commit is signed as its state commit is.
        pub = w.signing_key()
        w.git(B, "config", "gpg.format", "ssh")
        w.git(B, "config", "user.signingkey", pub)
        SA, SB = "aaaa1111-0000-1111-2222", "bbbb2222-0000-1111-2222"

        def stashes(c):
            return w.git(c, "stash", "list", "--format=%H")

        def even(c):
            return w.git(c, "rev-list", "--left-right", "--count", "HEAD...origin/main")

        def stop(c, sid, **env):
            (c / ".git" / "claude-last-state-push").unlink(missing_ok=True)
            return subprocess.Popen([sys.executable, str(HOOK)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL,
                                    env=w.env(GH_PRS=PR7, CLAUDE_STATE_REPO=c, **env))

        def both(a, b):  # the two Stops, started together
            ps = [(stop(c, sid), sid) for c, sid in ((A, a), (B, b))]
            for p, sid in ps:
                p.communicate(w.payload(sid, WORK).encode(), timeout=120)

        # Each appends a line, then both Stop at once.
        with open(A / log, "a") as fh:
            fh.write('{"n":"a"}\n')
        with open(B / log, "a") as fh:
            fh.write('{"n":"b"}\n')
        before = (stashes(A), stashes(B))
        both(SA, SB)
        lines = w.git(ORIGIN, "show", f"main:{log}").split("\n")
        self.assertEqual(sorted(lines), ['{"n":"a"}', '{"n":"b"}', '{"n":"seed"}'],
                         "two at once: origin's log has each machine's line, once")
        merge = w.git(ORIGIN, "log", "-1", "--format=%s", "main")
        self.assertTrue(merge.startswith("State: merge "), f"two at once: the second push merged, got [{merge}]")
        self.assertEqual(len(w.git(ORIGIN, "rev-list", "--parents", "-n1", "main").split()), 3,
                         "two at once: as a merge of origin's tip and the clone")
        self.assertEqual((stashes(A), stashes(B)), before, "two at once: neither stash list moved")
        mover = B if w.git(B, "rev-parse", "HEAD") == w.git(ORIGIN, "rev-parse", "main") else A
        self.assertEqual(even(mover), "0\t0", "two at once: the clone that merged is even with origin")
        self.assertEqual(sorted(read(mover / log).split("\n")[:-1]), sorted(lines),
                         "two at once: and its tree has both lines")
        if mover == B:
            self.assertRegex(w.git(ORIGIN, "cat-file", "-p", "main"), re.compile(r"^gpgsig", re.M),
                             "two at once: B's merge commit is signed, as B has a key")

        # The same, one after the other: the second clone is behind and merges.
        for c, sid, n in ((A, SA, "a2"), (B, SB, "b2")):
            with open(c / log, "a") as fh:
                fh.write('{"n":"%s"}\n' % n)
        for c, sid in ((A, SA), (B, SB)):
            stop(c, sid).communicate(w.payload(sid, WORK).encode(), timeout=120)
        lines = w.git(ORIGIN, "show", f"main:{log}").split("\n")
        self.assertEqual(sorted(lines), sorted(['{"n":"seed"}', '{"n":"a"}', '{"n":"b"}', '{"n":"a2"}', '{"n":"b2"}']),
                         "one after the other: every line once, none twice")
        self.assertEqual(even(B), "0\t0", "one after the other: the second clone is even with origin")
        self.assertRegex(w.git(ORIGIN, "cat-file", "-p", "main"), re.compile(r"^gpgsig", re.M),
                         "one after the other: B's merge commit is signed")

        # --- a session's uncommitted file is never stashed ----------------------
        # Origin changes notes.txt while B holds an uncommitted edit of it: an
        # autostash pull would stash the edit and, its pop conflicting, leave
        # the stash and conflict markers behind. Now B's commit is pushed, the
        # edit stays in its tree untouched, and the clone waits behind origin.
        w.gitq(A, "pull", "-q", "--rebase")
        (A / "notes.txt").write_text("origin's\n")
        w.gitq(A, "commit", "-q", "-a", "-m", "origin-edits-notes")
        w.gitq(A, "push", "-q", "origin", "main")
        (B / "notes.txt").write_text("a session's, uncommitted\n")
        (B / "state" / "global" / "b3.txt").write_text("b3\n")
        before = stashes(B)
        stop(B, SB).communicate(w.payload(SB, WORK).encode(), timeout=120)
        self.assertEqual(stashes(B), before, "uncommitted file: the stash list did not move")
        self.assertEqual(read(B / "notes.txt"), "a session's, uncommitted\n", "uncommitted file: it keeps its bytes")
        self.assertEqual(subprocess.run(["git", "-C", str(ORIGIN), "cat-file", "-e", "main:state/global/b3.txt"],
                                        env=w.base).returncode, 0, "uncommitted file: B's commit still landed")
        self.assertEqual(w.git(ORIGIN, "show", "main:notes.txt"), "origin's", "uncommitted file: origin's edit stands")
        self.assertFalse(w.git(B, "ls-files", "-u"), "uncommitted file: no conflict left in the clone")
        ckb = sorted(glob.glob(f"{B}/state/global/log/auto/*/*{SB[:8]}.md"))[0]
        self.has("uncommitted file: the checkpoint says the clone is behind, and why",
                 r"^\*\*BEHIND ORIGIN\*\*.*\n.*`notes\.txt`", ckb)
        self.assertIn("clone behind origin, a local change in the way (notes.txt)", verdict(ckb),
                      "uncommitted file: the verdict names it")

        # --- an untracked file in the catch-up's way, on a local clone -----------
        # Origin adds a path A holds untracked (outside state/, with no
        # pre-commit gate, so the Stop never commits it). The push lands and
        # the clone catches up past it; the local bytes stay, as a change.
        w.gitq(B, "checkout", "-q", "--", "notes.txt")  # B's edit settled, so B catches up
        w.gitq(B, "merge", "-q", "--ff-only", "origin/main")
        (B / "drafts").mkdir()
        (B / "drafts" / "live.json").write_text("theirs\n")
        w.gitq(B, "add", "drafts/live.json")
        w.gitq(B, "commit", "-q", "-m", "other-adds-live")
        w.gitq(B, "push", "-q", "origin", "main")
        (A / "drafts").mkdir(exist_ok=True)
        (A / "drafts" / "live.json").write_text("ours\n")
        (A / "state" / "global" / "a3.txt").write_text("a3\n")
        stop(A, SA).communicate(w.payload(SA, WORK).encode(), timeout=120)
        self.assertEqual(subprocess.run(["git", "-C", str(ORIGIN), "cat-file", "-e", "main:state/global/a3.txt"],
                                        env=w.base).returncode, 0, "untracked, local: A's commit landed")
        self.assertEqual(even(A), "0\t0", "untracked, local: the clone is even with origin")
        self.assertEqual(read(A / "drafts" / "live.json"), "ours\n", "untracked, local: the local bytes are back")
        self.assertFalse((A / ".git" / "claude-pull-aside").exists(), "untracked, local: nothing left aside")

        # --- a pickup item two clones both wrote: section 9's rule picks the side ---
        # A session's Stop rewrites its item whole while a /pickup elsewhere
        # marks it taken; left as a conflict, it stopped every push.
        item = "state/global/pickup/2026-01-01T00-00-cafef00d.md"

        def pickup(c, second, status, prompt, body=None):
            (c / item).parent.mkdir(parents=True, exist_ok=True)
            (c / item).write_text(f"status: {status}\nupdated: 2026-01-01T00:00:{second:02}Z\nsession: cafef00d\n"
                                  f"prompt: {prompt}\n---\n{body or prompt}\n")

        # Each case starts from the side the one before it kept.
        # (case, origin's write, the local write, which stands, its body if from the other)
        for case, theirs, ours, keep, *body in (
                ("no base, both open: the later", (2, "open", "p1"), (1, "open", "p1"), "origin"),
                ("both open: the later", (3, "open", "p1"), (4, "open", "p1"), "local"),
                ("a take, then a stale open rewrite", (6, "open", "p1"), (5, "taken", "p1"), "local"),
                ("a release of a taken item", (8, "taken", "p1"), (7, "open", "p1"), "local"),
                ("a take, then a new prompt", (9, "taken", "p1"), (10, "open", "p2"), "local"),
                ("a new prompt, then a take", (12, "taken", "p2"), (11, "open", "p3"), "origin"),
                ("a release, its stamp the later", (14, "open", "p2"), (13, "taken", "p2"), "origin"),
                ("a hand-off taken, then a new prompt", (15, "taken", "p2", "hand-off"), (16, "open", "p4"), "origin"),
                ("done, then a stale taken rewrite", (18, "taken", "p2", "hand-off"), (17, "done", "p2"), "local"),
                ("both changed a done item: taken over open", (20, "open", "p2"), (19, "taken", "p2"), "local"),
                ("a release, which the next case starts from", (22, "open", "p2"), (21, "taken", "p2"), "origin"),
                ("a take, the other side's hand-off kept", (23, "taken", "p2"), (24, "open", "p2", "new hand-off"),
                 "origin", "new hand-off")):
            w.gitq(B, "add", "-A")
            w.gitq(B, "commit", "-q", "--allow-empty", "-m", "b-state")
            w.gitq(B, "pull", "-q", "--rebase")
            pickup(B, *theirs)
            w.gitq(B, "add", item)
            w.gitq(B, "commit", "-q", "-m", "other-writes-item")
            w.gitq(B, "push", "-q", "origin", "main")
            pickup(A, *ours)
            stop(A, SA).communicate(w.payload(SA, WORK).encode(), timeout=120)
            want = theirs if keep == "origin" else ours
            self.assertIn(f"status: {want[1]}\nupdated: 2026-01-01T00:00:{want[0]:02}Z",
                          w.git(ORIGIN, "show", f"main:{item}"), f"pickup item: {case}: {keep} stands")
            if body:
                self.assertTrue(w.git(ORIGIN, "show", f"main:{item}").endswith(f"\n---\n{body[0]}"),
                                f"pickup item: {case}: the body")
            self.assertEqual(even(A), "0\t0", f"pickup item: {case}: pushed, and the clone is even with origin")
            self.assertFalse(w.git(A, "ls-files", "-u"), f"pickup item: {case}: no conflict left in the clone")

        # --- a log conflict that is not two appends is not unioned ---------------
        # One side deletes the log, the other appends: no line-wise answer, so
        # nothing is pushed and the clone is left as it was.
        w.gitq(B, "commit", "-q", "-am", "b-state")  # the checkpoint's note, uncommitted, would stop the pull
        w.gitq(B, "pull", "-q", "--rebase")
        w.gitq(B, "rm", "-q", log)
        w.gitq(B, "commit", "-q", "-m", "other-deletes-log")
        w.gitq(B, "push", "-q", "origin", "main")
        with open(A / log, "a") as fh:
            fh.write('{"n":"a4"}\n')
        h0 = w.git(ORIGIN, "rev-parse", "main")
        stop(A, SA).communicate(w.payload(SA, WORK).encode(), timeout=120)
        self.assertEqual(w.git(ORIGIN, "rev-parse", "main"), h0, "modify/delete: nothing pushed")
        self.assertFalse(w.git(A, "ls-files", "-u"), "modify/delete: no conflict left in the clone")

        # --- a cloud clone whose refspec maps only the harness's branch -------
        # A bare `fetch origin` never brings main there; main is fetched by name.
        C = w.S / "two-cloud"
        sh("git", "clone", "-q", "--single-branch", "-b", "main", str(ORIGIN), str(C), env=w.base)
        w.gitq(C, "checkout", "-q", "-b", "claude/harness-named")
        w.git(C, "config", "remote.origin.fetch", "+refs/heads/claude/harness-named:refs/remotes/origin/claude/harness-named")
        w.git(C, "update-ref", "-d", "refs/remotes/origin/main")
        w.gitq(B, "pull", "-q", "--rebase")
        (B / "state" / "global" / "b5.txt").write_text("b5\n")
        w.gitq(B, "add", "state/global/b5.txt")
        w.gitq(B, "commit", "-q", "-m", "other-moves-main")
        w.gitq(B, "push", "-q", "origin", "main")
        (C / "state" / "global" / "c1.txt").write_text("c1\n")
        stop(C, "cccc3333-0000-1111-2222", CLAUDE_CODE_REMOTE="true").communicate(
            w.payload("cccc3333-0000-1111-2222", WORK).encode(), timeout=120)
        self.assertEqual(subprocess.run(["git", "-C", str(ORIGIN), "cat-file", "-e", "main:state/global/c1.txt"],
                                        env=w.base).returncode, 0, "single-branch cloud: the commit landed on main")

        # --- a killed run's leftover comes back though no catch-up follows -----
        # Origin has not moved, so the push is HEAD as it stands and nothing
        # is fast-forwarded; the file set aside is put back all the same.
        D = w.S / "two-d"
        sh("git", "clone", "-q", "-b", "main", str(ORIGIN), str(D), env=w.base)
        left = D / ".git" / "claude-pull-aside" / "99999" / "drafts" / "left.md"
        left.parent.mkdir(parents=True)
        left.write_text("left\n")
        (D / "state" / "global" / "d1.txt").write_text("d1\n")
        stop(D, "dddd4444-0000-1111-2222").communicate(w.payload("dddd4444-0000-1111-2222", WORK).encode(), timeout=120)
        self.assertEqual(read(D / "drafts" / "left.md"), "left\n", "leftover, no catch-up: put back")
        self.assertFalse((D / ".git" / "claude-pull-aside").exists(), "leftover, no catch-up: nothing left aside")

    def state_signing(self):
        # --- the state-repo commit is signed iff this machine has a signing key
        # Same test as no-unsigned-push.py (`git config user.signingkey`): a
        # key means the guard refuses unsigned commits here, so the hook must
        # sign; no key (a cloud VM) means unsigned, and the hook must still
        # commit and not fail.
        w = self.world("signing")
        _, WORK = w.make_work()
        pub = w.signing_key()
        (w.S / "allowed-signers").write_text(f't namespaces="git" {read(pub).strip()}\n')

        def sgrepo(name):  # a fresh state clone with a seed commit
            _, r = w.make_state(f"sg-{name}")
            w.git(r, "config", "gpg.format", "ssh")
            w.git(r, "config", "gpg.ssh.allowedSignersFile", str(w.S / "allowed-signers"))
            return r

        def subject(r):
            return re.sub(r" \(.*", "", w.git(r, "log", "-1", "--format=%s"))

        SGK = sgrepo("key")
        w.git(SGK, "config", "user.signingkey", pub)
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SGK)
        self.assertEqual(subject(SGK), f"State: work session {SID[:8]}", "state commit, key configured: the hook committed")
        self.assertNotEqual(w.git(SGK, "log", "-1", "--format=%G?"), "N",
                            "state commit, key configured: the commit is signed (%G? is not N)")
        self.assertRegex(w.git(SGK, "cat-file", "-p", "HEAD"), re.compile(r"^gpgsig", re.M),
                         "12.1: state commit, key configured: and it carries a signature header")

        SGN = sgrepo("nokey")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SGN)
        self.assertEqual(subject(SGN), f"State: work session {SID[:8]}", "12.1: state commit, no key: the hook still committed")
        self.assertEqual(w.git(SGN, "log", "-1", "--format=%G?"), "N", "12.1: state commit, no key: the commit is unsigned (%G? is N)")
        self.hasnt("state commit, no key: the verdict is not a commit failure", "state-repo commit failed",
                   sorted(glob.glob(f"{SGN}/state/global/log/auto/*/*{SID[:8]}.md"))[0])

    def state_items(self):
        # --- the session's item rides this Stop's state commit, or fails open (14.7, 14.8)
        w = self.world("items14")
        _, WORK = w.make_work()
        SR14O, SR14 = w.make_state("state14")
        w.run_hook("d1d2d3d4-0000-1111-2222", WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SR14)
        it14 = made_by(f"{SR14}/state/global/items", "d1d2d3d4")
        rel = os.path.relpath(it14[0], SR14) if it14 else "state/global/items/none"
        self.assertEqual(subprocess.run(["git", "-C", str(SR14), "cat-file", "-e", f"HEAD:{rel}"], env=w.base,
                                        capture_output=True).returncode, 0,
                         "14.8: the minted item is in this Stop's state commit")

        def stop14(sid, tp=TP):  # one Stop against SR14, push window cleared; its exit status
            (SR14 / ".git" / "claude-last-state-push").unlink(missing_ok=True)
            return w.run_hook(sid, WORK, tp=tp, GH_PRS=PR7, CLAUDE_STATE_REPO=SR14)

        def ck14(id8):
            found = sorted(glob.glob(f"{SR14}/state/global/log/auto/*/*{id8}.md"))
            return found[0] if found else ""

        def subject():
            return re.sub(r" \(.*", "", w.git(SR14O, "log", "-1", "--format=%s", "main"))

        # The store refuses the mint: items/ is a file, so it cannot be written.
        shutil.rmtree(SR14 / "state" / "global" / "items")
        (SR14 / "state" / "global" / "items").write_text("not a directory\n")
        TPH = w.transcript("fenced.jsonl", typed("go", WORK), reply("Hand-off:\n\n```\nFinish it.\n```", WORK))
        self.assertEqual(stop14("e1e2e3e4-0000-1111-2222", TPH), 0, "14.7: refused: exit 0")
        self.assertEqual(subject(), "State: work session e1e2e3e4", "14.7: refused: the state commit is made and pushed")
        for part in ("Hand-off", "Session item"):
            self.has(f"14.7: refused: the checkpoint says why under {part}",
                     rf"^## {part}\n\nfailed: work-item create refused: ", ck14("e1e2e3e4"))

        # The step itself crashes: a python3 that dies on it, and only on it.
        real = shutil.which("python3")
        (w.BIN / "python3").write_text(f'#!/bin/sh\ncase "$1" in *stop-item.py) exit 139 ;; esac\nexec {real} "$@"\n')
        (w.BIN / "python3").chmod(0o755)
        rc = stop14("f1f2f3f4-0000-1111-2222")
        (w.BIN / "python3").unlink()
        self.assertEqual(rc, 0, "14.7: crashed: exit 0")
        self.assertEqual(subject(), "State: work session f1f2f3f4", "14.7: crashed: the state commit is made and pushed")
        self.has("14.7: crashed: the checkpoint says it did not run", r"^failed: stop-item.py did not run$", ck14("f1f2f3f4"))

    # --------------------------------------- a hand-off given only in the chat
    def hand_off_fences(self):
        # --- what an item is written from: the typed prompt, a hand-off given
        # in chat, and the repo the work sits in (card 1791504896f267a4fb)
        w = self.world("fences")
        _, WORK = w.make_work()

        def stop(sid8, tp, **kw):  # the items this Stop made
            had = w.items()
            w.run_hook(f"{sid8}-0000-1111-2222", WORK, tp=tp, **kw)
            return [i for i in w.items() if i not in had]

        def brief(item):
            return brief_of(w.item(item))

        def prompt(sid8):
            return jfield(glob.glob(f"{w.GS}/metrics/sessions/*/{sid8}-*.json")[0], "last_prompt")

        fence = "Finish the parser.\nlink: o/r#3\nmodel: sonnet\neffort: low"
        handoff = f"**Hand-off** (Sonnet, effort low):\n\n```\n{fence}\n```"
        TPA = w.transcript("typed.jsonl", typed("build the parser\nthen test it", WORK),
                           reply("Done. Try it:\n\n```bash\nmake\n```", WORK))
        self.assertEqual(stop("aa11aa11", TPA), [], "a fence that is not a hand-off makes no item")
        self.assertEqual(prompt("aa11aa11"), "build the parser",
                         "a prompt only a human-origin user record carries is the prompt, its reminder dropped")

        TPB = w.transcript("fenced.jsonl",
                           json.dumps({"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-09-26T12:00:00.000Z",
                                       "content": "```\nPick up o/r#5 and land it.\nlink: o/r#5\n```"}),
                           reply(f"Context is past the rung.\n\n{handoff}\n", WORK))
        B, = stop("bb22bb22", TPB)
        self.assertEqual(prompt("bb22bb22"), "Pick up o/r#5 and land it.", "a prompt that is all fence keeps its first line")
        self.assertTrue(brief(B).startswith(fence), "9.13: a hand-off the last reply gave as a bare fence is the item's brief")
        f = w.fold(B)
        self.assertEqual((f["status"], f["holder"], f["owner"], f["model"], f["effort"]),
                         ("ready", "", "agent", "sonnet", "low"), "9.13: it is ready, with the model and effort it names")
        self.has("9.13: the checkpoint names the item", rf"^{B}: written from the last reply$", w.ckpt("bb22bb22"))

        before = read(w.item(B))
        self.assertEqual(stop("bb22bb22", TPB), [], "a second Stop on the same reply writes no second item")
        self.assertEqual(read(w.item(B)), before, "and leaves the first as it is")
        TPM = w.transcript("moved-on.jsonl", *read(TPB).split("\n")[3:-1], typed("now the lexer", WORK),
                           reply("Lexer done.", WORK))
        self.assertEqual(stop("bb22bb22", TPM), [], "a reply with no fence makes no item")
        self.assertEqual(read(w.item(B)), before, "and leaves the hand-off standing")
        nested = "Run this:\n```bash\nmake test\n```\nlink: o/r#4"
        TPN = w.transcript("nested.jsonl", typed("go", WORK), reply(f"Hand-off:\n\n````\n{nested}\n````\n", WORK))
        self.assertEqual(stop("bb22bb22", TPN), [], "a newer fence goes to the session's one hand-off")
        self.assertTrue(brief(B).startswith(nested), "and a four-backtick hand-off keeps its inner fence whole")

        # Never over a hand-off the session wrote by command.
        OWN = w.hand_off("ad88ad88-0000", "The model's own hand-off.\nlink: https://example.invalid/1", WORK)
        before = read(w.item(OWN))
        self.assertEqual(stop("ad88ad88", TPB), [], "a fence beside a written hand-off makes no item")
        self.assertEqual(read(w.item(OWN)), before, "and never replaces it")

        # Nor onto an item the session merely holds: the fence gets its own.
        CARD = w.wi("99990000-aaaa", "create", "--id", "178557840199990000", "--brief",
                    "see https://example.invalid/1", "a card to claim")
        w.wi("99990000-aaaa", "log", CARD, "status=ready")
        w.wi("dd44dd44-0000", "claim", CARD)
        F, = stop("dd44dd44", TPB)
        self.assertTrue(brief(F).startswith(fence), "9.14: a holder's fence is an item of its own")
        self.assertEqual(brief(CARD), "see https://example.invalid/1", "9.14: the held item keeps its brief")
        f = w.fold(CARD)
        self.assertEqual((f["status"], f["holder"]), ("claimed", "dd44dd44"), "9.14: and its claim")
        self.assertEqual(stop("dd44dd44", TPB), [], "and a second Stop makes no third")

        # A hand-off from an earlier turn is not this turn's, and a secret in a fence is redacted and capped.
        TPS = w.transcript("stale.jsonl", typed("first", WORK), reply(f"Hand-off:\n\n{handoff}\n", WORK),
                           typed("now the lexer", WORK),
                           json.dumps({"type": "assistant", "uuid": "a-tool", "timestamp": "2026-09-26T12:00:09.000Z",
                                       "message": {"role": "assistant", "model": "m", "content": [
                                           {"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]}}))
        self.assertEqual(stop("af99af99", TPS), [], "a turn that gave no reply does not read an earlier turn's fence")
        secret = "\n".join(["Do it:", "export " + "_".join(["api", "key"]) + "=" + "".join(["abcdef", "123456789"]),
                           "curl -H 'Authorization: " + " ".join(["Bearer", "abcdefghijklmnop1234"]) + "'",
                           "-----BEGIN " + "RSA PRIVATE KEY-----", "MIIEpAIBAAKCAQEAkeybodyline1", "-----END " + "RSA PRIVATE KEY-----", "x" * 9000])
        TPK = w.transcript("secret.jsonl", typed("go", WORK), reply(f"Hand-off:\n\n```\n{secret}\n```\n", WORK))
        S, = stop("ba11ba11", TPK)
        K = read(w.item(S))
        self.assertNotIn("abcdef123456789", K, "a fence is redacted like a prompt")
        self.assertNotIn("abcdefghijklmnop1234", K, "a bearer token in a fence is redacted")
        self.assertNotIn("keybodyline1", K, "a whole private-key block in a fence is redacted")
        text, link = brief(S).split("\nCheckpoint: ")
        self.assertLessEqual(len(text), 8100, "a fence is capped")
        link = re.fullmatch(r"\[checkpoint\]\((.*)\)", link)
        self.assertTrue(link and (w.ITEMS / link[1]).is_file(), "a fence with no link gets its session's checkpoint")
        self.assertFalse(w.PICKD.exists(), "9.11: a Stop makes no pickup file")

    def older_python(self):
        # --- a Python before 3.11, faked by a tomllib that will not import
        w = self.world("olderpython")
        _, WORK = w.make_work()
        old, newer = w.S / "old", w.S / "newer"
        old.mkdir()
        newer.mkdir()
        (old / "tomllib.py").write_text("raise ModuleNotFoundError('tomllib')\n")
        (newer / "python3.99").symlink_to(sys.executable)
        value = "abcdef" + "123456789"
        TPO = w.transcript("older.jsonl", typed("go", WORK),
                           reply(f"Hand-off:\n\n```\nFinish it.\npassword: {value}\nlink: o/r#3\n```", WORK))

        def stop(sid8, dirs):
            w.run_hook(f"{sid8}-0000-1111-2222", WORK, tp=TPO, PYTHONPATH=old, REDACTION_PYTHON_DIRS=dirs)
            self.assertTrue(glob.glob(f"{w.GS}/metrics/sessions/*/{sid8}-*.json"), "the session's record is written")
            self.assertTrue(w.ckpt(sid8), "and its checkpoint")

        stop("0a11da11", newer)
        ITEM, = w.items()
        self.assertIn("password: [redacted]", brief_of(w.item(ITEM)), "a newer Python takes the secret out")
        self.assertFalse((w.GS / "metrics/hook-errors").exists(), "and nothing is traced")
        stop("0b22db22", w.S / "none")
        self.assertEqual(w.items(), [ITEM], "with none, the text is not kept")
        self.has("and the checkpoint says so", r"^failed: Unavailable: text left out: .*3\.11", w.ckpt("0b22db22"))
        row = json.loads((w.GS / "metrics/hook-errors/0b/0b22db22-0000-1111-2222.jsonl").read_text())
        self.assertEqual((row["hook"], row["stage"]), ("stop-continuity", "hand-off"), "and so does the next session's start")
        for f in w.GS.rglob("*"):
            if f.is_file():
                self.assertNotIn(value, read(f), f"no secret in {f}")

    # The item a session holds may be the PR's own, and the fence link that PR.
    def fence_on_held_pr(self):
        w = self.world("heldpr")
        _, WORK = w.make_work()
        CARD = w.wi("99990000-aaaa", "create", "--id", "178557840199990000", "--home", "o/r#7", "--brief",
                    "see https://example.invalid/1", "the PR's card")
        w.wi("99990000-aaaa", "log", CARD, "status=ready")
        w.wi("dd44dd44-0000", "claim", CARD)
        w.run_hook("dd44dd44-0000-1111-2222", WORK, GH_PRS=PR7, tp=w.transcript(
            "held.jsonl", typed("go", WORK),
            reply("Hand-off:\n\n```\nMerge it.\nlink: https://github.com/o/r/pull/7\n```", WORK)))
        self.assertEqual(brief_of(w.item(CARD)), "see https://example.invalid/1", "the held item keeps its brief")
        f = w.fold(CARD)
        self.assertEqual((f["status"], f["holder"]), ("claimed", "dd44dd44"), "and its claim")

        # Nor its own earlier hand-off, once it holds that.
        FIRST, = [i for i in w.items() if i != CARD]
        w.wi("dd44dd44-0000", "claim", FIRST)
        before = brief_of(w.item(FIRST))
        w.run_hook("dd44dd44-0000-1111-2222", WORK, GH_PRS=PR7, tp=w.transcript(
            "held2.jsonl", typed("go", WORK),
            reply("Hand-off:\n\n```\nTag it.\nlink: https://github.com/o/r/pull/7\n```", WORK)))
        self.assertEqual(brief_of(w.item(FIRST)), before, "a held hand-off keeps its brief")
        self.assertEqual(w.fold(FIRST)["holder"], "dd44dd44", "and its claim")
        NEXT, = [i for i in w.items() if i not in (CARD, FIRST)]
        self.assertEqual(brief_of(w.item(NEXT)).split("\n")[0], "Tag it.", "the newer fence is an item of its own")

    # The repo an item names: the one the work sits in.
    def work_repo(self):
        w = self.world("workrepo")
        _, WORK = w.make_work()
        _, SR = w.make_state("state")
        ho = "Hand-off:\n\n```\nTidy the board.\nlink: https://example.invalid/1\n```"

        def title(sid8, *lines):
            w.run_hook(f"{sid8}-0000-1111-2222", SR, tp=w.transcript(f"{sid8}.jsonl", *lines), CLAUDE_STATE_REPO=SR)
            item, = made_by(f"{SR}/state/global/items", sid8)
            return read(item).split("\n")[0]

        self.assertRegex(title("cc33cc33", typed("tidy the board", WORK), reply(ho, SR)), r"\bwork: Tidy the board\.",
                         "ended in the state repo, having worked in WORK: the item names WORK")
        self.assertRegex(title("dd44dd44", typed("tidy the board", SR), reply(ho, SR)), r"\bstate: Tidy the board\.",
                         "worked only in the state repo: the item names the state repo")
        # Started in the state repo: a repo visited outside it is not where git runs.
        self.assertRegex(title("ee55ee55", typed("tidy the board", SR), reply("Looked.", WORK), reply(ho, SR)),
                         r"\bstate: Tidy the board\.", "a repo outside the folder the session started in is not taken")
        self.assertFalse((SR / "state/global/pickup").exists(), "9.11: a Stop makes no pickup file")

    def state_paths(self):
        # --- the second commit: every other changed path, bar what is held back (12.5, 12.6)
        w = self.world("paths12")
        _, WORK = w.make_work()
        _, SR = w.make_state("state12")
        (SR / ".gitignore").write_text("scratch/\n")
        w.gitq(SR, "add", ".gitignore")
        w.gitq(SR, "commit", "-m", "ignore")
        # The clone's own pre-commit scan, faked: refuses a staged file holding FAKE-LEAK.
        hook = SR / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\ngit diff --cached --name-only -z | xargs -0 -r grep -l FAKE-LEAK -- "
                        ">/dev/null 2>&1 && exit 1\nexit 0\n")
        hook.chmod(0o755)
        w.gitq(SR, "config", "stopContinuity.preCommitGate", "true")
        for rel, text in (("drafts/note.md", "a draft\n"), ("scratch/x", "ignored\n")):
            (SR / rel).parent.mkdir(parents=True, exist_ok=True)
            (SR / rel).write_text(text)
        with open(SR / "drafts" / "big.bin", "wb") as fh:
            fh.truncate(5 * 1024 * 1024 + 1)

        def committed(rel, rev="HEAD"):
            return subprocess.run(["git", "-C", str(SR), "cat-file", "-e", f"{rev}:{rel}"], env=w.base,
                                  capture_output=True).returncode == 0

        def subjects():
            return [re.sub(r" \(.*", "", x) for x in w.git(SR, "log", "-2", "--format=%s").split("\n")]

        def ck():
            return sorted(glob.glob(f"{SR}/state/global/log/auto/*/*{SID[:8]}.md"))[0]

        clone = re.escape(f"Clone: `{socket.gethostname()}:{SR}`")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SR)
        self.assertEqual(subjects(), ["State: work session stopcont files", "State: work session stopcont"],
                         "12.5: two commits, state/ first")
        self.assertTrue(committed("drafts/note.md"), "12.5: a new file outside state/ is in the second commit")
        self.assertFalse(committed("drafts/note.md", "HEAD~1"), "12.5: and not in the first")
        self.assertFalse(committed("scratch/x"), ".gitignore is respected")
        self.assertFalse(committed("drafts/big.bin"), "12.6: a file over 5 MB is not committed")
        self.assertEqual(w.git(SR, "diff", "--cached", "--name-only"), "", "12.6: nor left staged")
        shown = w.git(SR, "show", f"HEAD~1:{os.path.relpath(ck(), SR)}")
        self.assertRegex(shown, r"(?m)^- `drafts/big\.bin` — over 5 MB$", "12.6: the checkpoint names it and why")
        self.assertRegex(shown, f"(?m)^{clone}$", "12.6: and its clone, in the first commit")

        # A second commit the pre-commit scan refuses: unstaged, the state/ commit stands.
        (SR / ".git" / "claude-last-state-push").unlink(missing_ok=True)
        (SR / "drafts" / "leak.md").write_text("token FAKE-LEAK\n")
        (SR / "state" / "global" / "later.md").write_text("later\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SR)
        self.assertTrue(committed("state/global/later.md"), "12.6: the state/ commit stands")
        self.assertEqual(subjects()[0], "State: work session stopcont", "12.6: and is the last commit")
        self.assertFalse(committed("drafts/leak.md"), "12.6: the refused file is not committed")
        self.assertEqual(w.git(SR, "diff", "--cached", "--name-only"), "", "12.6: and is unstaged")
        self.has("12.6: the checkpoint names it and why", r"^- `drafts/leak\.md` — the second commit refused$", ck())
        self.has("12.6: once over 5 MB, still", r"^- `drafts/big\.bin` — over 5 MB$", ck())
        self.has("12.6: and the clone, once", f"^{clone}$", ck())
        self.assertEqual(read(ck()).count("## Held back"), 1, "one section for both reasons")

        # Cloud: the verdict, set before the second commit, drops "state repo
        # dirty" once that commit took all of it.
        for rel in ("drafts/leak.md", "drafts/big.bin"):
            (SR / rel).unlink()
        (SR / "drafts" / "cloud.md").write_text("cloud\n")
        w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SR, CLAUDE_CODE_REMOTE="true")
        self.assertTrue(committed("drafts/cloud.md"), "cloud: the draft is committed")
        self.has("cloud: the checkpoint has a verdict", r"^\*\*Verdict:\*\* ", ck())
        self.assertNotIn("state repo dirty", read(ck()), "cloud: and it does not call the state repo dirty")
        self.assertNotIn("Held back", read(ck()), "nothing held back: no section")

        # No gate declared, or none to run: nothing outside state/ is committed.
        for gate in ("unset", "no hook"):
            (SR / ".git" / "claude-last-state-push").unlink(missing_ok=True)
            if gate == "unset":
                w.gitq(SR, "config", "--unset", "stopContinuity.preCommitGate")
            else:
                w.gitq(SR, "config", "stopContinuity.preCommitGate", "true")
                hook.unlink()
            (SR / "drafts" / "ungated.md").write_text(f"{gate}\n")
            (SR / "state" / "global" / "later.md").write_text(f"{gate}\n")
            w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=SR)
            self.assertEqual(subjects()[0], "State: work session stopcont", f"no gate, {gate}: the state/ commit only")
            self.assertFalse(committed("drafts/ungated.md"), f"no gate, {gate}: the file is not committed")
            self.assertEqual(w.git(SR, "diff", "--cached", "--name-only"), "", f"no gate, {gate}: nor staged")
            self.has(f"no gate, {gate}: the checkpoint names it and why",
                     r"^- `drafts/ungated\.md` — no pre-commit gate in this clone$", ck())

    def state_deadline(self):
        # --- one deadline: a hung push ends inside the Stop's cap -----------
        # Each step's own bound (push 120 s, twice) adds up past the 290 s
        # stop-sequence kills at; the Stop's steps share one deadline instead.
        w = self.world("deadline")
        _, WORK = w.make_work()
        SRORIGIN, SREPO = w.make_state("deadline-state")
        (w.BIN / "git").write_text(f'#!/bin/sh\n[ "$1" = push ] && sleep 60\nexec {shutil.which("git")} "$@"\n')
        (w.BIN / "git").chmod(0o755)
        t0 = time.time()
        rc = w.run_hook(SID, WORK, timeout=90, GH_PRS=PR7, CLAUDE_STATE_REPO=SREPO, STOP_CONTINUITY_SECS="30")
        self.assertEqual(rc, 0, "the hook ends on its own, inside the cap")
        self.assertLess(time.time() - t0, 45, "a hung push ends with the deadline")
        self.assertEqual(re.sub(r" \(.*", "", w.git(SREPO, "log", "-1", "--format=%s")),
                         f"State: work session {SID[:8]}", "the state commit is in the clone")
        self.assertTrue(push_lock_free(SREPO), "and the push lock is released")

    def state_debounce(self):
        # --- the push debounce holds across a pull, however many sessions stop
        # The stamp used to be state/global/.last-state-push, tracked like any
        # state: another machine's Stop committed its own stamp, and a pull
        # here with this clone's stamp modified left conflict markers, read as
        # "never pushed", so the next Stop pushed at once. The stamp is the
        # clone's alone now.
        w = self.world("debounce")
        _, WORK = w.make_work()
        DORIGIN, DREPO, DPEER = w.S / "debounce-origin.git", w.S / "debounce-repo", w.S / "debounce-peer"
        sh("git", "init", "-q", "--bare", str(DORIGIN), env=w.base)
        sh("git", "init", "-q", "-b", "main", str(DREPO), env=w.base)
        w.gitq(DREPO, "remote", "add", "origin", str(DORIGIN))
        (DREPO / "state" / "global").mkdir(parents=True)
        (DREPO / "state" / "global" / ".last-state-push").write_text("1\n")
        w.gitq(DREPO, "add", "state")
        w.gitq(DREPO, "commit", "-m", "seed")
        w.gitq(DREPO, "push", "-u", "origin", "main")
        stamp = DREPO / ".git" / "claude-last-state-push"

        def dstop(sid):  # a local Stop against the debounce clone
            w.run_hook(sid, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=DREPO)

        def held():
            return sum(1 for ln in w.git(DORIGIN, "log", "--format=%s", "main").split("\n")
                       if ln.startswith("State: work session debounce "))

        dstop("debounce-aaaa-0000-1111")
        self.assertEqual(re.sub(r" \(.*", "", w.git(DORIGIN, "log", "-1", "--format=%s", "main")),
                         "State: work session debounce", "debounce: the first Stop pushes")
        self.assertEqual(w.git(DREPO, "status", "--porcelain", "--", "state/global/.last-state-push"), "",
                         "debounce: the push leaves the tracked tree clean")
        sh("git", "clone", "-q", "-b", "main", str(DORIGIN), str(DPEER), env=w.base)  # another machine
        (DPEER / "state" / "global" / ".last-state-push").write_text("0\n")
        w.gitq(DPEER, "commit", "-am", "peer-stamp")
        w.gitq(DPEER, "push", "origin", "main")
        w.gitq(DREPO, "pull", "--rebase", "--autostash", "-q")
        (DREPO / "state" / "global" / "two.txt").write_text("two\n")
        dstop("debounce-bbbb-0000-1111")
        (DREPO / "state" / "global" / "three.txt").write_text("three\n")
        dstop("debounce-cccc-0000-1111")
        self.assertEqual(w.git(DORIGIN, "log", "-1", "--format=%s", "main"), "peer-stamp",
                         "13.1, 13.2: debounce: Stops in the window after a pull push nothing")
        self.assertEqual(w.git(DREPO, "rev-list", "--count", "origin/main..main"), "2",
                         "13.1: debounce: but each one committed locally")
        stamp.write_text("1\n")  # the window has passed
        dstop("debounce-dddd-0000-1111")
        self.assertEqual(held(), 4, "debounce: the next Stop past the window carries every held commit")
        self.assertTrue(stamp.stat().st_size > 0, "debounce: the stamp is in the clone's git dir")

        # A git that answers `rev-parse --absolute-git-dir` with nothing must
        # not move the stamp to the filesystem root, where it is never written
        # and every Stop pushes: the path comes from the directory state_repo
        # found, not from git.
        real = shutil.which("git", path=w.base["PATH"])
        (w.BIN / "git").write_text(f'#!/bin/sh\ncase "$*" in *rev-parse*--absolute-git-dir*) exit 1 ;; esac\n'
                                   f'exec {real} "$@"\n')
        (w.BIN / "git").chmod(0o755)
        (DREPO / "state" / "global" / "five.txt").write_text("five\n")
        dstop("debounce-eeee-0000-1111")
        (w.BIN / "git").unlink()
        self.assertEqual(held(), 4, "no git dir answer: a Stop in the window pushes nothing")

    # ------------------------------------------- a held live lock (#161)
    def live_lock(self):
        # Pre-create $LIVE/<sid>.lock with meta naming this test process's own
        # pid, so state_lock sees a live holder on this host and refuses to
        # reclaim it -- the same shape a concurrent metrics-live.py nag
        # read-modify-write would leave.
        w = self.world("livelock")
        _, WORK = w.make_work()
        lock = w.GS / "metrics" / "live" / f"{SID}.lock"
        lock.mkdir(parents=True)
        (lock / "meta").write_text(f"pid={os.getpid()}\nhostname={os.uname().nodename}\n")
        rc = w.run_hook(SID, WORK, timeout=10, GH_PRS=PR7)
        self.assertNotEqual(rc, 124, "3.2: a held live lock never blocks Stop")
        self.assertTrue(w.ckpt(SID), "3.2: the checkpoint is still written when the lock is held")
        shutil.rmtree(lock)

    # ------------------------------- a /critical-review becomes one metrics row
    def critical_review(self):
        w = self.world("review")
        _, WORK = w.make_work()
        cmd = json.dumps({"type": "user", "uuid": "cmd-1", "timestamp": "2026-08-01T10:01:00.000Z",
                          "origin": {"kind": "human"}, "message": {"role": "user", "content":
                          "<command-name>/critical-review</command-name>\n<command-args>o/r#7</command-args>"}})
        done = json.dumps({"type": "assistant", "timestamp": "2026-08-01T10:02:00.000Z", "message": {
            "id": "m-r", "model": "claude-opus-5-5", "content": [{"type": "text", "text":
                "**Fixed**\n- a `abc`\n\n**Look at**\n- None.\n\n**Pencil**\n\n**Decide**\n"}],
            "usage": {"input_tokens": 1, "output_tokens": 2}}})
        tp = w.transcript("review.jsonl", cmd, done)
        w.run_hook(SID, WORK, tp=tp)
        w.run_hook(SID, WORK, tp=tp)
        rows = read(w.GS / "metrics" / "critical-review" / SID[:2] / f"{SID}.jsonl").splitlines()
        self.assertEqual(len(rows), 1, "two Stops, one review, one row")
        row = json.loads(rows[0])
        self.assertEqual((row["pr"], row["by"], row["fixed"], row["look_at"]), ("o/r#7", "user", 1, 0))
        w.run_hook("noreview-1111-2222-3333", WORK)
        self.assertFalse(glob.glob(f"{w.GS}/metrics/critical-review/no/*"), "no review, no file")

    # -------------------- the incident: the checkpoint and the 📦 notice answer once
    def incident(self):
        # Two Stop hooks ran in parallel: the notice counted every session's
        # unpushed state-repo commits and computed its own verdict while this
        # hook was still committing, so the checkpoint said "archivable" and
        # the notice said "not: state repo N commit(s) unpushed".
        # stop-sequence.py runs them in order and the notice reads this hook's
        # verdict back. A parallel session's unpushed commit sits in the
        # clone; the work branch is clean, pushed, and has a PR.
        w = self.world("incident")
        _, WORK = w.make_work()
        SRORIGIN2, SREPO2 = w.make_state("state-repo2")
        (SREPO2 / "state" / "global" / "log" / "auto").mkdir(parents=True)
        stamp = SREPO2 / ".git" / "claude-last-state-push"
        SID3 = "incident-0000-1111-2222"

        def other(n):  # a parallel session's state commit, not pushed
            (SREPO2 / "state" / "global" / "log" / "auto" / f"2026-10-02T09-00-other-par{n}.md").write_text(f"other {n}\n")
            w.gitq(SREPO2, "add", "state")
            w.gitq(SREPO2, "commit", "-m", f"State: work session par{n}")

        def sequence():  # the real Stop sequence; metrics-live's stdout
            p = subprocess.run([sys.executable, str(HOOKS / "stop-sequence.py")],
                               input=w.payload(SID3, WORK, extra=',"hook_event_name":"Stop"').encode(),
                               env=w.env(GH_PRS=PR7, CLAUDE_STATE_REPO=SREPO2, METRICS_STOP_HOUR=24,
                                         METRICS_NIGHT_END_HOUR=0),
                               capture_output=True)
            return p.stdout.decode()

        def box(out):
            try:
                msg = json.loads(out).get("systemMessage", "")
            except ValueError:
                msg = ""
            return "\n".join(ln for ln in msg.split("\n") if "📦" in ln)

        def ck_verdict():
            return verdict(sorted(glob.glob(f"{SREPO2}/state/global/log/auto/*/*-work-{SID3[:8]}.md"))[0])

        # Debounced: a push went out a moment ago, so this Stop only commits
        # locally, and the clone ends holding the other session's commit and
        # this one's.
        other(1)
        stamp.write_text(f"{int(time.time())}\n")
        out = sequence()
        self.assertGreaterEqual(int(w.git(SREPO2, "rev-list", "--count", "@{u}..HEAD") or 0), 2,
                                "incident, debounced: the clone holds unpushed commits")
        self.assertEqual(ck_verdict(), "archivable", "incident, debounced: the checkpoint says archivable")
        self.assertEqual(box(out), f"📦 archivable. (claude/work {SID3[:8]})", "incident, debounced: and the 📦 line agrees")
        self.assertNotIn("state repo", box(out), "incident, debounced: the 📦 line never names the state repo")

        # A push in the same Stop: the sentinel is gone, so this Stop pushes
        # its own commit and the parallel session's with it, while the notice
        # waits its turn.
        other(2)
        stamp.unlink(missing_ok=True)
        out = sequence()
        self.assertEqual(re.sub(r" \(.*", "", w.git(SRORIGIN2, "log", "-1", "--format=%s", "main")),
                         f"State: work session {SID3[:8]}", "incident, pushed: origin got this Stop's commit")
        self.assertTrue(w.git(SRORIGIN2, "log", "--format=%s", "main", "--grep=session par2", "-1"),
                        "incident, pushed: and the parallel session's with it")
        self.assertEqual(ck_verdict(), "archivable", "incident, pushed: the checkpoint says archivable")
        self.assertEqual(box(out), f"📦 archivable. (claude/work {SID3[:8]})", "incident, pushed: and the 📦 line agrees")
        self.assertNotIn("state repo", box(out), "incident, pushed: the 📦 line never names the state repo")

    # ------------------- a Stop cut short, and one that cannot take the push lock
    def cut_short(self):
        w = self.world("cutshort")
        _, WORK = w.make_work()
        # All a salvage needs, so that none is made says something.
        pub = w.signing_key()
        for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("gpg.format", "ssh"),
                     ("user.signingkey", pub)):
            w.git(WORK, "config", k, v)
        (WORK / "f").write_text("unsaved\n")
        ORIGIN, SR = w.make_state("cut-state")
        lockf = SR / ".git" / "claude-state-push.lock"
        env = {"GH_PRS": PR7, "CLAUDE_STATE_REPO": SR, "CLAUDE_STOP_COMMIT": "on", "CI": None, "GITHUB_ACTIONS": None}
        unfinished = "not archivable: the Stop hook did not finish"

        def ckpt(sid):
            return w.ckpt(sid, SR / "state/global/log/auto")

        def start(sid):
            p = subprocess.Popen([sys.executable, str(HOOK)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, env=w.env(**env))
            p.stdin.write(w.payload(sid, WORK).encode())
            p.stdin.close()
            return p

        def wait_for(ready, what):
            deadline = time.time() + 60
            while not ready() and time.time() < deadline:
                time.sleep(0.05)
            self.assertTrue(ready(), what)

        fd = os.open(lockf, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            # The wait is 90 s or what the deadline leaves; a cap of 17 s leaves it 2.
            h0 = w.git(SR, "rev-parse", "HEAD")
            self.assertEqual(w.run_hook("5a5a5a5a-0000-1111-2222", WORK, STOP_CONTINUITY_SECS="17", **env), 0,
                             "5.1: the lock never came free: exit 0")
            self.assertEqual(verdict(ckpt("5a5a5a5a")), unfinished, "5.1: the verdict line is the placeholder")
            self.assertEqual(w.git(WORK, "for-each-ref", "refs/heads/wip/"), "", "5.1: no salvage")
            self.assertEqual(w.git(SR, "rev-parse", "HEAD"), h0, "5.1: no state commit")

            # Killed as stop-sequence kills it, between the checkpoint and the verdict.
            p = start("2a2a2a2a-0000-1111-2222")
            wait_for(lambda: verdict(ckpt("2a2a2a2a")), "the checkpoint is written before the lock is taken")
            self.assertIsNone(p.poll(), "the hook is still running, waiting for the lock")
            p.kill()
            p.wait()
            self.assertEqual(verdict(ckpt("2a2a2a2a")), unfinished, "0.2: a killed Stop's verdict says it did not finish")
        finally:
            os.close(fd)

        # Killed holding the lock, a push hung under it; that git outlives it.
        pushing = w.S / "pushing"
        (w.BIN / "git").write_text(f'#!/bin/sh\nif [ "$1" = push ]; then echo $$ > {pushing}; exec sleep 60; fi\n'
                                   f'exec {shutil.which("git")} "$@"\n')
        (w.BIN / "git").chmod(0o755)
        p = start("3a3a3a3a-0000-1111-2222")
        try:
            wait_for(lambda: read(pushing).strip(), "the hook reached its push")
            self.assertFalse(push_lock_free(SR), "the hook holds the lock as it is killed")
            p.kill()
            p.wait()
            (w.BIN / "git").unlink()
            (SR / ".git" / "claude-last-state-push").unlink()
            w.run_hook("3b3b3b3b-0000-1111-2222", WORK, **env)
            self.assertIn("State: work session 3b3b3b3b", w.git(ORIGIN, "log", "--format=%s", "main"),
                          "0.3: the next Stop takes the killed one's lock, commits and pushes")
        finally:
            p.kill()
            if read(pushing).strip():
                os.kill(int(read(pushing)), 9)

    # ------------------------------------------- the metrics a Stop writes
    def metrics_files(self):
        w = self.world("metrics")
        R = w.S / "counted"
        sh("git", "init", "-q", "-b", "main", str(R), env=w.base)

        def commit(name, **env):
            (R / name).write_text(name)
            w.gitq(R, "add", name)
            subprocess.run(["git", "-C", str(R), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit",
                            "-qm", name], env=w.env(**env), check=True)

        def session(sid):
            return w.GS / "metrics" / "sessions" / sid[:2] / f"{sid}.json"

        def tool(name, **inp):
            return json.dumps({"type": "assistant", "uuid": "a-tool", "timestamp": "2026-09-26T12:00:09.000Z",
                               "message": {"role": "assistant", "model": "m", "content": [
                                   {"type": "tool_use", "id": "t1", "name": name, "input": inp}]}})

        bad = w.S / "bad.jsonl"
        bad.write_text('{"type": "user"\nnot json\n')
        self.assertEqual(w.run_hook("1c1c1c1c-0000-1111-2222", R, tp=bad), 0, "1.3: a transcript jq cannot parse: exit 0")

        # One commit from long before the session, and a transcript full of the words.
        commit("old", GIT_AUTHOR_DATE="2020-01-01T00:00:00Z", GIT_COMMITTER_DATE="2020-01-01T00:00:00Z")
        SAID = "2b2b2b2b-0000-1111-2222"
        w.run_hook(SAID, R, tp=w.transcript("said.jsonl", typed("now git commit -m it", R), tool(
            "Bash", command="cat > s.sh <<'E'\ngit commit -m x\nE")))
        self.assertEqual(jfield(session(SAID), "commits"), "0", "2.2: `git commit` in the transcript is not a commit")

        commit("one")
        commit("two")
        MADE = "2a2a2a2a-0000-1111-2222"
        w.run_hook(MADE, R)
        since = jfield(session(MADE), "started_at")
        self.assertTrue(since, "the session has a start")
        self.assertEqual(jfield(session(MADE), "commits"), "2", "2.1: the commits since the session's start, not the older one")
        self.assertEqual(jfield(session(MADE), "commits"), w.git(R, "rev-list", "--count", f"--since={since}", "HEAD"),
                         "2.1: as git counts them")

        ASKED = "2c2c2c2c-0000-1111-2222"

        def asked(question):
            w.run_hook(ASKED, R, tp=w.transcript("asked.jsonl", typed("go", R), tool(
                "AskUserQuestion", questions=[{"question": question}])))
            rows = read(w.GS / "metrics" / "decisions" / ASKED[:2] / f"{ASKED}.jsonl").splitlines()
            return [json.loads(r)["question"] for r in rows if json.loads(r)["mechanism"] == "AskUserQuestion"]
        self.assertEqual(asked("Which parser?"), ["Which parser?"], "the first Stop writes the decision")
        self.assertEqual(asked("Which lexer?"), ["Which lexer?"], "2.3: a later Stop rewrites the file, never appends")

    # ------------------------------ another session's live claim on the branch's card
    def session_live(self):
        w = self.world("sessionlive")
        _, WORK = w.make_work()
        SELF = "6a6a6a6a-0000-1111-2222"

        def claimed(item, pr, by):  # an item homed at pr, held by session by; SELF's verdict then
            w.wi("99990000-aaaa", "create", "--id", item, "--home", f"o/r#{pr}", "--brief",
                 f"see https://example.invalid/{pr}", "a card")
            w.wi("99990000-aaaa", "log", item, "status=ready")
            w.wi(by, "claim", item)
            self.assertEqual(w.fold(item)["holder"], by[:8], "the claim is held")
            w.run_hook(SELF, WORK, GH_PRS=PR7.replace("/7", f"/{pr}"))
            return verdict(w.ckpt(SELF))
        self.assertEqual(claimed("178557840199990000", 7, SELF), "archivable", "6.11: the session's own claim is no reason")
        self.assertEqual(claimed("178557840299990000", 8, "6b6b6b6b-0000"), "not archivable: session live",
                         "6.11: another session's live claim on the branch's card is")

    # ------------------------------- what the salvage never commits
    def salvage_refusals(self):
        w = self.world("refusals")
        ORIGIN, WORK = w.make_work()
        # A key and a name, so that nothing but the refusal stops the commit.
        pub = w.signing_key()

        def ready(repo):
            for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("gpg.format", "ssh"),
                         ("user.signingkey", pub)):
                w.git(repo, "config", k, v)
            with open(repo / "f", "a") as fh:
                fh.write("unsaved\n")

        def stop(repo, auto=None, **env):
            """One Stop with repo dirty: its checkpoint, once nothing in repo moved."""
            before = w.git(repo, "rev-parse", "HEAD"), read(repo / "f")
            w.run_hook(SID, repo, **{"CLAUDE_STOP_COMMIT": "on", "CI": None, "GITHUB_ACTIONS": None, **env})
            self.assertEqual((w.git(repo, "rev-parse", "HEAD"), read(repo / "f")), before, "left as it was")
            self.assertEqual(w.git(repo, "for-each-ref", "refs/heads/wip/"), "", "no wip ref")
            self.assertIn(" M f", w.git(repo, "status", "--porcelain"), "still uncommitted")
            ck = sorted(glob.glob(f"{auto or w.AUTO}/*/*-{repo.name}-{SID[:8]}.md"))
            self.assertTrue(ck, "a checkpoint was written")
            return ck[0]
        ready(WORK)

        self.hasnt("7.15: switched off: no commit and no note", r"^## Stop-commit$", stop(WORK, CLAUDE_STOP_COMMIT="off"))
        self.has("7.10: the checkout is $HOME: refused", r"^refused: checkout is \$HOME \(yadm gate\)",
                 stop(WORK, WORK / ".claude/state/global/log/auto", HOME=WORK))
        shutil.rmtree(WORK / ".claude")

        w.gitq(WORK, "checkout", "-q", "-b", "feature")
        self.has("7.12: neither a claude/ branch nor under .claude/worktrees/: refused", r"^refused: .* does not look Claude-made$",
                 stop(WORK))
        for branch, args in (("main", ("-f", "main")), ("master", ("-b", "master")), ("HEAD", ("--detach",))):
            w.gitq(WORK, "checkout", "-q", *args)
            with open(WORK / "f", "a") as fh:
                fh.write("unsaved\n")
            self.has(f"7.11: on {branch}: refused, the work left in place",
                     rf"^refused: on `{branch}`; uncommitted work left in place$", stop(WORK))

        # Shallow, its origin gone, so the history cannot be fetched.
        THIN = w.S / "thin"
        sh("git", "clone", "-q", "--depth", "1", "--no-single-branch", "-b", "claude/work", f"file://{ORIGIN}", str(THIN),
           env=w.base)
        self.assertEqual(w.git(THIN, "rev-parse", "--is-shallow-repository"), "true", "the clone is shallow")
        ready(THIN)
        ORIGIN.rename(w.S / "gone.git")
        self.has("7.14: shallow and cannot unshallow: refused", r"^refused: repo is shallow and could not be unshallowed",
                 stop(THIN))

        ALONE = w.S / "alone"
        sh("git", "init", "-q", "-b", "claude/alone", str(ALONE), env=w.base)
        (ALONE / "f").write_text("one\n")
        w.gitq(ALONE, "add", "f")
        w.gitq(ALONE, "commit", "-m", "one")
        ready(ALONE)
        self.has("7.13: no origin: refused", r"^refused: no origin remote$", stop(ALONE))

    # ------------------------------- the claim stamp on the branch's card
    def claim_stamps(self):
        w = self.world("stamps")
        _, WORK = w.make_work()
        # claim-stamp's own fake gh: a comment store on disk.
        spec = importlib.util.spec_from_file_location("claim_stamp_suite", HOOKS / "claim-stamp.test.py")
        suite = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(suite)
        (w.BIN / "gh").write_text(suite.STUB)
        STORE = w.S / "store"
        (STORE / "comments").mkdir(parents=True)
        S = "8a8a8a8a-0000-1111-2222"
        env = {"GH_PRS": PR7, "CLAIM_STORE": STORE, "CLAIM_REFRESH_SECS": "0", "CI": None, "GITHUB_ACTIONS": None}

        def stamps():
            return {f.name: json.loads(f.read_text())["body"] for f in (STORE / "comments").glob("*.json")}
        sh(sys.executable, str(HOOKS / "claim-stamp.py"), "claim", "-C", str(WORK), S, env=w.env(**env))
        (name, body), = stamps().items()
        aged = re.sub(r"epoch=[0-9]+", "epoch=1", body)
        self.assertNotEqual(aged, body, "the stamp carries its time")
        (STORE / "comments" / name).write_text(json.dumps({"id": int(name.split(".")[0]), "body": aged}))

        (WORK / "f").write_text("unsaved\n")
        w.run_hook(S, WORK, **env)
        self.assertEqual(verdict(w.ckpt(S)), "not archivable: worktree dirty")
        self.assertEqual(list(stamps()), [name], "8.2: not archivable: the session's one stamp stays")
        self.assertNotIn("epoch=1 ", stamps()[name], "8.2: and its time is brought up to now")

        w.gitq(WORK, "checkout", "--", "f")
        w.run_hook(S, WORK, **env)
        self.assertEqual(verdict(w.ckpt(S)), "archivable")
        self.assertEqual(stamps(), {}, "8.1: archivable: the session's stamp is released")

    # ------------------------------------ a PR lookup that just missed
    def pr_lookup_miss(self):
        w = self.world("prmiss")
        _, WORK = w.make_work()
        # Dirty, so the verdict never asks for the home: a gh call is the lookup's.
        (WORK / "f").write_text("unsaved\n")
        S, LOG = "9a9a9a9a-0000-1111-2222", w.S / "gh.log"

        def asked():
            LOG.write_text("")
            w.run_hook(S, WORK, GH_LOG=LOG)
            return read(LOG).count("pr list --head")
        self.assertGreater(asked(), 0, "with nothing known, the lookup asks")
        self.assertEqual(asked(), 0, "9.6: a miss under ten minutes old: no gh call")
        self.assertEqual(read(LOG), "", "9.6: of any kind")
        os.utime(f"{w.TMPDIR}/claude-pr-miss.{S}", (0, 0))
        self.assertGreater(asked(), 0, "past ten minutes it asks again")

    # --------------------------------- a Stop that leaves the state repo as it is
    def state_not_committed(self):
        w = self.world("notcommitted")
        _, WORK = w.make_work()

        def stop(sr):
            """One Stop: (its checkpoint, whether HEAD stayed put)."""
            h0 = w.git(sr, "rev-parse", "HEAD")
            w.run_hook(SID, WORK, GH_PRS=PR7, CLAUDE_STATE_REPO=sr)
            return w.ckpt(SID, sr / "state/global/log/auto"), w.git(sr, "rev-parse", "HEAD") == h0

        _, SR = w.make_state("filtered")
        (SR / ".gitattributes").write_text("*.enc filter=x\n")
        w.gitq(SR, "add", ".gitattributes")
        w.gitq(SR, "commit", "-m", "attributes")
        ck, still = stop(SR)
        self.assertTrue(still, "11.1: a filter this clone lacks: no state commit")
        self.has("11.1: the checkpoint says so", r"^\*\*NOT COMMITTED\*\*", ck)
        self.assertEqual(verdict(ck), "not archivable: state repo not committed (git filter `x` unconfigured)",
                         "11.1: and the verdict names the filter")
        w.git(SR, "config", "filter.x.clean", "cat")
        self.assertFalse(stop(SR)[1], "once it is configured, the same clone commits")

        # What a Stop writes is ignored here, so it leaves nothing to commit.
        ORIGIN, SR = w.make_state("unchanged")
        (SR / ".gitignore").write_text("state/global/*\n")
        w.gitq(SR, "add", ".gitignore")
        w.gitq(SR, "commit", "-m", "not yet pushed")
        ck, still = stop(SR)
        self.assertEqual((still, verdict(ck)), (True, "archivable"), "12.3: nothing changed: no commit")
        self.assertEqual(w.git(ORIGIN, "log", "-1", "--format=%s", "main"), "seed", "12.3: and no push")

        _, SR = w.make_state("unsignable")
        w.git(SR, "config", "gpg.format", "ssh")
        w.git(SR, "config", "user.signingkey", str(w.S / "no-such-key"))
        ck, still = stop(SR)
        self.assertTrue(still, "12.4: signing fails: no unsigned commit")
        self.assertIn(os.path.relpath(ck, SR), w.git(SR, "diff", "--cached", "--name-only").split("\n"),
                      "12.4: the state stays staged")
        self.assertEqual(verdict(ck), "not archivable: state-repo commit failed", "12.4: and the verdict says so")

    SECTIONS = ("verdict_basics", "verdict_branches", "resume_block", "hand_offs", "own_handoff", "own_fence", "session_item",
                "curia_digests",
                "salvage", "state_push", "state_two_machines", "state_card_being_written", "state_merge", "state_deadline", "state_signing",
                "state_items",
                "hand_off_fences", "older_python", "fence_on_held_pr", "work_repo", "state_paths", "state_debounce",
                "live_lock", "incident", "critical_review",
                "cut_short", "metrics_files", "session_live", "salvage_refusals", "claim_stamps", "pr_lookup_miss",
                "state_not_committed")

    def test_term_stops_the_child_before_the_lock_comes_off(self):
        # A child bounded() started runs in a session of its own, so a TERM
        # to the hook never reaches it. Left running, a state-repo push or
        # pull would outlive the push lock and race the next Stop's in the
        # same clone; the hook's TERM handler stops its group first.
        T = Path(self.tmp)
        lock, pidf = T / "push.lock.d", T / "child.pid"
        code = f"""
import importlib.util, signal, sys, threading
sys.path.insert(0, {str(HOOKS.parent / 'lib')!r})
import state
spec = importlib.util.spec_from_file_location("sc", {str(HOOK)!r})
sc = importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
signal.signal(signal.SIGTERM, sc._bye)
state.state_lock({str(lock)!r})
def note():
    open({str(pidf)!r}, "w").write(str(sc._child.pid))
threading.Timer(0.3, note).start()
try:
    sc.bounded(["sh", "-c", "sleep 60 & wait"], 120)
finally:
    state.state_unlock()
"""
        hook = subprocess.Popen([sys.executable, "-c", code])
        deadline = time.time() + 10
        while not pidf.exists() and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(pidf.exists(), "the child started")
        child = int(pidf.read_text())
        self.assertTrue(lock.is_dir(), "the lock is held while the child runs")
        hook.terminate()
        self.assertEqual(hook.wait(timeout=10), 0, "TERM still exits 0")
        with self.assertRaises(ProcessLookupError, msg="the child's whole group is gone"):
            os.killpg(child, 0)
        self.assertFalse(lock.exists(), "and the lock is released")

    def test_a_live_metrics_file_one_clone_deleted(self):
        # A session's live metrics file, deleted in one clone and edited or
        # renamed in the other, stopped every push. It stays deleted; what
        # else is in the same push lands, and a conflict on a record still
        # stops it. bin/state-push drives the hook's own push, and says.
        w = self.world("live-files")
        live, card = "state/global/metrics/live/", "state/global/items/x.md"
        a1, b1, b2, log = live + "aa/a1.nag.json", live + "bb/b1.nag.json", live + "bb/b2.nag.json", "state/global/commits.jsonl"
        nag = "".join(f'"k{i}": {i},\n' for i in range(20))  # alike, so git sees a rename

        def put(c, files):
            for path, text in files.items():
                if text is None:
                    (c / path).unlink()
                else:
                    (c / path).parent.mkdir(parents=True, exist_ok=True)
                    (c / path).write_text(text)
            w.gitq(c, "add", "-A")
            w.gitq(c, "commit", "-m", "change")

        def push(c):
            p = subprocess.run([sys.executable, str(HOOKS.parent / "bin" / "state-push")], text=True,
                               capture_output=True, env=w.env(CLAUDE_STATE_REPO=c), timeout=120)
            return p.returncode, p.stdout + p.stderr

        def case(name, theirs, ours, want):
            """Origin's side and the local side of one push, then what origin
            holds of want's paths; want None when the push must refuse."""
            origin, A = w.make_state(name)
            put(A, {a1: nag, card: "brief\n1\n2\n3\n", log: '{"n":"seed"}\n'})
            w.gitq(A, "push", "origin", "main")
            B = w.S / f"{name}-b"
            sh("git", "clone", "-q", "-b", "main", str(origin), str(B), env=w.base)
            for c in (A, B):
                w.git(c, "config", "user.name", "t")
                w.git(c, "config", "user.email", "t@example.invalid")
            put(A, {**theirs, "state/global/items/theirs.md": "theirs\n"})
            w.gitq(A, "push", "origin", "main")
            put(B, {**ours, "state/global/items/ours.md": "ours\n"})
            tip, head = w.git(origin, "rev-parse", "main"), w.git(B, "rev-parse", "HEAD")
            rc, out = push(B)

            def holds(path):
                p = subprocess.run(["git", "-C", str(origin), "show", f"main:{path}"], env=w.base,
                                   capture_output=True, text=True)
                return None if p.returncode else p.stdout
            if want is None:
                self.assertEqual(rc, 1, f"{name}: refused: {out}")
                self.assertIn("not pushed (no commit to push: a conflict", out, f"{name}: and said")
                self.assertEqual(w.git(origin, "rev-parse", "main"), tip, f"{name}: origin did not move")
                self.assertEqual(w.git(B, "rev-parse", "HEAD"), head, f"{name}: nor did the clone")
                self.assertEqual(w.git(B, "status", "--porcelain"), "", f"{name}: whose tree is clean")
                return
            self.assertEqual(rc, 0, f"{name}: pushed: {out}")
            want = {card: "brief\n1\n2\n3\n", **want, "state/global/items/theirs.md": "theirs\n",
                    "state/global/items/ours.md": "ours\n"}
            self.assertEqual({p: holds(p) for p in want}, want, f"{name}: what origin holds")
            self.assertEqual(w.git(B, "rev-parse", "HEAD"), w.git(origin, "rev-parse", "main"), f"{name}: B is even")
            # The other clone syncs next: the deletion holds there too.
            put(A, {"state/global/items/later.md": "later\n"})
            rc, out = push(A)
            self.assertEqual(rc, 0, f"{name}: the next sync: {out}")
            self.assertEqual({p: holds(p) for p in want}, want, f"{name}: unchanged by the next sync")
            self.assertEqual((A / a1).exists(), want.get(a1) is not None, f"{name}: and A's tree agrees")

        edit = nag.replace('"k1": 1', '"k1": 9')
        cases = {
            "deleted-there-edited-here": ({a1: None}, {a1: edit}, {a1: None}),
            "edited-there-deleted-here": ({a1: edit}, {a1: None}, {a1: None}),
            # b1 is another session's new file, which git pairs with a1.
            "deleted-there-renamed-here": ({a1: None}, {a1: None, b1: nag}, {a1: None, b1: nag}),
            "renamed-there-deleted-here": ({a1: None, b1: nag}, {a1: None}, {a1: None, b1: nag}),
            "renamed-both-ways": ({a1: None, b1: nag}, {a1: None, b2: edit}, {a1: None, b1: nag, b2: edit}),
            "with-log-appends": ({a1: None, log: '{"n":"seed"}\n{"n":"a"}\n'},
                                 {a1: edit, log: '{"n":"seed"}\n{"n":"b"}\n'},
                                 {a1: None, log: '{"n":"seed"}\n{"n":"a"}\n{"n":"b"}\n'}),
            "record-deleted-on-purpose": ({a1: None, card: None}, {a1: edit}, {a1: None, card: None}),
            # A record's conflict refuses, alone or beside a live file's.
            "record-edited": ({card: None}, {card: "brief\n1\n2\n3\n4\n"}, None),
            "record-and-live": ({a1: None, card: None}, {a1: edit, card: "brief\n1\n2\n3\n4\n"}, None),
            # Without renames this one merges clean: the first merge must refuse it.
            "record-renamed-and-live": ({a1: None, card: None},
                                        {a1: edit, card: None, "state/global/items/y.md": "brief\n1\n2\n3\n"}, None),
            "live-edited-both": ({a1: edit}, {a1: nag.replace('"k1": 1', '"k1": 8')}, None),
        }
        with concurrent.futures.ThreadPoolExecutor(4) as ex:
            futures = {name: ex.submit(case, name, *sides) for name, sides in cases.items()}
        for name, fut in futures.items():
            with self.subTest(case=name):
                fut.result()

    def test_a_card_line_written_during_a_fast_forward_is_kept(self):
        # git checks a file for local changes, then swaps in the new one. A
        # line `work-item log` appended between the two was gone, exit 0. A
        # smudge filter on a file git writes before the card lands one there.
        item = "1797302238011c3b65"
        card, early = f"state/global/items/{item}.md", "state/global/a-first"
        start = HOOKS / "session-start-continuity.py"
        movers = {
            "state-push": [sys.executable, str(HOOKS.parent / "bin" / "state-push")],
            "session-start": [sys.executable, "-c", f"""
import importlib.util, os, sys
sys.path.insert(0, {str(HOOKS)!r})
spec = importlib.util.spec_from_file_location("start", {str(start)!r})
start = importlib.util.module_from_spec(spec); spec.loader.exec_module(start)
start.pull(os.environ["CLAUDE_STATE_REPO"])
"""],
        }
        for name, argv in movers.items():
            with self.subTest(mover=name):
                w = self.world(f"card-{name}")
                origin, A = w.make_state("a")
                (A / card).parent.mkdir()
                (A / card).write_text("# t\n\n## Brief\nhttp://x.invalid\n\n## Log\n"
                                      "2026-12-15T00:00:00Z seedseed status=ready owner=agent\n")
                (A / early).write_text("1\n")
                w.gitq(A, "add", "state")
                w.gitq(A, "commit", "-m", "card")
                w.gitq(A, "push", "origin", "main")
                B = w.S / "b"
                sh("git", "clone", "-q", "-b", "main", str(origin), str(B), env=w.base)
                (A / early).write_text("2\n")
                with open(A / card, "a") as fh:
                    fh.write("2026-12-15T00:00:01Z aaaaaaaa note=theirs\n")
                w.gitq(A, "commit", "-am", "theirs")
                w.gitq(A, "push", "origin", "main")
                if name == "state-push":  # it runs only when there is something to push
                    (B / "state" / "global" / "ours").write_text("ours\n")
                    w.gitq(B, "add", "state")
                    w.gitq(B, "commit", "-m", "ours")

                done = w.S / "logged"
                smudge = w.S / "smudge"
                # In the background: the writer may have to wait for this git.
                smudge.write_text(f"""#!/bin/sh
({sys.executable} {WI} log {item} note=ours >/dev/null 2>&1; echo $? > {done}) </dev/null >/dev/null 2>&1 &
sleep 1
cat
""")
                smudge.chmod(0o755)
                (B / ".git" / "info").mkdir(exist_ok=True)
                (B / ".git" / "info" / "attributes").write_text(f"{early} filter=race\n")
                for k, v in (("filter.race.smudge", smudge), ("user.name", "t"), ("user.email", "t@example.invalid")):
                    w.git(B, "config", k, str(v))
                p = subprocess.run(argv, capture_output=True, text=True, timeout=60,
                                   env=w.env(CLAUDE_STATE_REPO=B, WORK_ITEM_DIR=B / "state/global/items",
                                             CLAUDE_CODE_SESSION_ID="bbbbbbbb-1"))
                self.assertEqual(p.returncode, 0, p.stderr)
                deadline = time.time() + 20
                while not read(done).strip() and time.time() < deadline:
                    time.sleep(0.05)
                self.assertEqual(read(done).strip(), "0", "the append said it landed")
                self.assertEqual(read(B / early), "2\n", "the clone caught up")
                self.has("origin's line is there", r" note=theirs$", B / card)
                self.has("and so is the one written meanwhile", r" note=ours$", B / card)

    def test_sections(self):
        with concurrent.futures.ThreadPoolExecutor(len(self.SECTIONS)) as ex:
            futures = {name: ex.submit(getattr(self, name)) for name in self.SECTIONS}
        for name, fut in futures.items():
            with self.subTest(section=name):
                fut.result()


if __name__ == "__main__":
    unittest.main()
