#!/usr/bin/env python3
"""Stop hook: record the session, then commit and push it. Every time.

Chats are ephemeral and durable state lives in files, so this runs on every
Stop and needs nothing from the conversation: a session that ends any way at
all is recorded. stop-continuity-requirements.md, beside this file, says what
it must do. It writes, under the state dir (each <id>.* in a folder named for
the id's first two characters; state_shard_path in lib/state.py):
  metrics/sessions/<id>.json    cost and shape of the session, and its verdict
  metrics/decisions/<id>.jsonl  each decision pushed to the user
  metrics/friction/<id>.jsonl   each friction event
  metrics/blocked/<id>.jsonl    each tool call the permission layer refused
  metrics/critical-review/<id>.jsonl  each /critical-review, by lib/critical_review.py
  log/auto/<date>-<repo>-<id>.md  a checkpoint the next session reads
  items/<id>.md                 the session's work item, by stop-item.py
One file per session: parallel sessions never write the same file, so they
never conflict on push.

It runs top to bottom: the record, the checkpoint, the salvage of uncommitted
work, the verdict, the hand-off and item, then the state repo's commit and
push. Always exits 0: a metrics hook that can fail a session is worse than no
metrics hook. Stdlib only.
"""
import contextlib
import glob
import itertools
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import urllib.parse

HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"),
                os.path.expanduser("~/.claude/lib")]  # lib/libpath.py

HELD_BACK_BYTES = 5 * 1024 * 1024  # the state commit's limit on a file outside state/
HELD_HEADING = "## Held back from the state commit"  # session-start-continuity.py reads this section


# ------------------------------------------------------------ files and settings
def read(path):
    """The file's text, every byte kept; "" when it cannot be read."""
    try:
        with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
            return f.read()
    except OSError:
        return ""


def write(path, text, mode="w"):
    """Best effort: a write that fails never costs the steps after it."""
    with contextlib.suppress(OSError), \
            open(path, mode, encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(text)


def remove(path):
    with contextlib.suppress(OSError):
        os.remove(path)


def bullets(text):
    return "".join(f"- {ln}\n" for ln in text.rstrip("\n").split("\n"))


def temp_file(kind, sid):
    """A per-session file under TMPDIR, named as branch-home-gate.py names its own."""
    return f"{os.environ.get('TMPDIR') or '/tmp'}/claude-{kind}.{re.sub('[^A-Za-z0-9_-]', '_', sid)}"


def env_number(name, default):
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


def is_cloud():
    return os.environ.get("CLAUDE_CODE_REMOTE") == "true"


def inside(path, root):
    p, r = os.path.realpath(path), os.path.realpath(root)
    return p == r or p.startswith(r.rstrip("/") + "/")


# ------------------------------------------------------------ bounded commands
# The child bounded() is waiting on, if any. It runs in a session of its
# own, so a signal to this hook's group never reaches it: _bye must stop it
# before the push lock comes off, or a `git push` would outlive the lock and
# race the next Stop's in the same clone.
_child = None
# time.monotonic() past which no bounded() step runs; None, no deadline.
_deadline = None
DEADLINE_MARGIN = 15  # seconds a caller keeps after the deadline, to clean up
MIN_STEP_SECS = 5  # a git step started with less is killed mid-write: skip it


def set_deadline(secs):
    """One deadline across every bounded step from here on, so together they
    end before the caller's cap kills one half-done."""
    global _deadline
    _deadline = time.monotonic() + secs


def left(secs):
    """secs, or what is left before the deadline when that is less."""
    return secs if _deadline is None else min(secs, _deadline - time.monotonic())


def stop_group(p, grace=5, collect=True):
    """TERM p's whole process group, KILL it after grace seconds; its output
    when collect. A signal handler passes collect=False: the communicate()
    it interrupted still owns the pipes, so it only waits."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        with contextlib.suppress(OSError):
            os.killpg(p.pid, sig)
        with contextlib.suppress(subprocess.TimeoutExpired):
            if collect:
                return p.communicate(timeout=grace)[0]
            p.wait(timeout=grace)
            break
    return b""


def bounded(argv, secs, capture=False):
    """argv in its own process group, killed whole after secs or at the
    deadline: (rc, stdout when capture), rc 124 on a timeout, 127 unstarted."""
    global _child
    allowed = left(secs)
    if allowed < min(secs, MIN_STEP_SECS):
        return 124, ""
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return 127, ""
    _child = p
    try:
        out, rc = p.communicate(timeout=allowed)[0], p.returncode
    except subprocess.TimeoutExpired:
        out, rc = stop_group(p), 124
    finally:
        _child = None
    return rc, (out or b"").decode("utf-8", "surrogateescape").rstrip("\n")


class Git:
    """git in the repo at root, or in the current directory."""

    def __init__(self, root=""):
        self.at = ["-C", root] if root else []

    def run(self, *args, **kw):
        return gitrun.exact(*self.at, *args, **kw)

    def ok(self, *args):
        return self.run(*args).returncode == 0

    def out(self, *args):
        return self.run(*args).stdout.rstrip("\n")

    def timed(self, secs, *args):
        """True when git exits 0 within secs."""
        return bounded(["git", *self.at, *args], secs)[0] == 0

    def names(self, command, *args):
        """The paths a listing command prints, read NUL-separated so that any name survives."""
        p = self.run(command, "-z", *args)
        return [f for f in p.stdout.split("\0") if f] if p.returncode == 0 else []

    def commit_id(self, rev):
        """rev's commit, or "" when it names none."""
        return self.out("rev-parse", "-q", "--verify", f"{rev}^{{commit}}")

    def contains(self, older, newer="HEAD"):
        return self.ok("merge-base", "--is-ancestor", older, newer)

    def on_paths(self, paths, *verb):
        """git <verb> over paths, literally; one at a time when the batch
        fails, as it does over a path gone since."""
        def run(some):
            return self.run("--literal-pathspecs", *verb, "--pathspec-from-file=-", "--pathspec-file-nul",
                            input="\0".join(some).encode("utf-8", "surrogateescape")).returncode == 0
        if paths and not run(paths):
            for path in paths:
                run([path])


git = Git()  # the current directory: the state clone, from commit_state() on


class Place:
    """A directory's repo: its toplevel ("" outside one), name and branch."""

    def __init__(self, cwd):
        self.git = Git(cwd)
        self.root = self.git.out("rev-parse", "--show-toplevel")
        if self.root:
            self.git = Git(self.root)
        self.repo = os.path.basename(os.path.normpath(self.root or cwd))
        self.read_branch()

    def read_branch(self):
        self.branch = self.git.out("rev-parse", "--abbrev-ref", "HEAD")


# ------------------------------------------------------------ the transcript
TAIL_BYTES = 2 * 1024 * 1024
# A hand-off given in chat rather than through /handoff: a bare fence in the
# session's last reply, under a line that names it.
HANDOFF_LEAD = re.compile(r"(?i)hand-?off|next[- ](session|sitting)|(new|fresh) session|\bpick[- ]?(it )?up\W*$")
# A fence closes on a run of backticks at least as long as its opener's, or never.
FENCE = re.compile(r"^[^\S\n]*(`{3,})(?!`)(?P<info>[^\n]*)\n(?P<body>.*?)"
                   r"(?:^[^\S\n]*(?P<close>\1`*)[^\S\n]*$|\Z)", re.M | re.S)
FENCE_MAX = 8000


def read_metrics(stop, cwd):
    """What session-metrics.jq derives from the transcript and its
    sub-agents' (cost, tokens, the blocked count); None when it cannot."""
    subs = glob.glob(os.path.splitext(stop.tp)[0] + "/subagents/**/agent-*.jsonl", recursive=True)
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", encoding="utf-8", errors="surrogateescape",
                                     newline="") as tf:
        tf.writelines(read(f) + "\n" for f in sorted(subs))
        tf.flush()
        p = subprocess.run(["jq", "-s", "--slurpfile", "subs", tf.name, "--arg", "sid", stop.sid,
                            "--arg", "repo", stop.work.repo, "--arg", "branch", stop.work.branch,
                            "--arg", "cwd", cwd, "--arg", "now", when.stamp(stop.at), "--arg", "slug", stop.slug,
                            "-f", f"{HOOK_DIR}/session-metrics.jq", stop.tp],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip() else None


def main_thread(records):
    """The records that are not a sub-agent's."""
    return (e for e in records if isinstance(e, dict) and not e.get("isSidechain"))


def newest_records(tp):
    """The main thread's records in the transcript's tail, newest first."""
    try:
        with open(tp, "rb") as fh:
            fh.seek(max(0, os.path.getsize(tp) - TAIL_BYTES))
            lines = fh.read().split(b"\n")
    except OSError:
        return iter(())
    return main_thread(jsonl.rows(reversed(lines)))


def last_reply(tp):
    """The newest assistant text of the session's last turn; "" when that
    turn has none, rather than an earlier turn's."""
    for e in newest_records(tp):
        content = (e.get("message") or {}).get("content")
        parts = [c for c in content if isinstance(c, dict)] if isinstance(content, list) else []
        if e.get("type") == "user":
            typed = content.strip() if isinstance(content, str) else any(c.get("type") != "tool_result" for c in parts)
            if typed:
                return ""
        elif e.get("type") == "assistant":
            text = "\n".join(c["text"] for c in parts if c.get("type") == "text" and isinstance(c.get("text"), str))
            if text.strip():
                return text
    return ""


def handoff_fence(text):
    """The last bare fence in text whose lead-in line names a hand-off, its
    content dedented; "" when there is none."""
    found, end = "", 0
    for m in FENCE.finditer(text):
        lead = text[end:m.start()].strip().rpartition("\n")[2]
        end = m.end()
        body = textwrap.dedent(m["body"]).strip("\n")
        if m["close"] and not m["info"].strip() and body.strip() and HANDOFF_LEAD.search(lead):
            found = redact(body)[:FENCE_MAX]
    return found


def last_place_outside(tp, root):
    """The newest repo outside root that the session worked in, or None. Git
    runs in it, so only a folder at or under the session's first is taken."""
    def cwds(records):
        return (e["cwd"] for e in records if e.get("cwd") and isinstance(e["cwd"], str))
    try:
        with open(tp, "rb") as fh:
            start = next(cwds(main_thread(jsonl.rows(fh))), "")
    except OSError:
        return None
    for d in dict.fromkeys(cwds(newest_records(tp))):
        if os.path.isdir(d) and inside(d, start) and not inside(d, root):
            place = Place(d)
            if place.root and not inside(place.root, root):
                return place
    return None


# ------------------------------------------------------------ the record
class Stop:
    """One Stop of one session: where it worked, and the two files that carry
    its verdict, the checkpoint and the session's metrics record."""

    def __init__(self, sid, tp, cwd):
        self.sid, self.tp, self.at = sid, tp, time.time()
        self.work = Place(cwd)
        self.today = time.strftime("%Y-%m-%d", time.gmtime(self.at))
        self.slug = f"{self.today}-{self.work.repo}-{sid[:8]}"
        self.dir = state.state_dir()
        self.checkpoint = self.shard("log/auto", f"{self.slug}.md")
        self.session_file = self.shard("metrics/sessions", f"{sid}.json")
        self.session = {}
        self.reasons = None  # the work repo's reasons not to archive, once asked
        self.home = None     # and the home line that answer read, for the PR lookup

    def shard(self, folder, name):
        return state.state_shard_path(f"{self.dir}/{folder}", name, self.sid)

    def note(self, text):
        write(self.checkpoint, f"\n{text}\n", "a")

    def set_verdict(self, extra=""):
        """Write the archive verdict, the work repo's reasons and then extra,
        over the one both files hold. Could not verify is never a pass.
        metrics-live.py reads it back, so there is one answer."""
        # Asked once: nothing about the work repo changes between the salvage
        # and the push, and the home check costs a GitHub round trip.
        if self.reasons is None:
            if self.work.root:
                self.reasons, self.home = state.archivable(self.work.root, self.work.branch, self.sid, HOOK_DIR)
            else:
                self.reasons = "not a git repo"
        reasons = ", ".join(filter(None, (self.reasons, extra)))
        verdict = f"not archivable: {reasons}" if reasons else "archivable"
        text = re.sub(r"(?m)^\*\*Verdict:\*\* .*$", lambda _: f"**Verdict:** {verdict}", read(self.checkpoint), count=1)
        self.session.update(verdict=verdict, verdict_at=int(time.time()))
        for path, new in ((self.checkpoint, text), (self.session_file, jsonl.dumps(self.session) + "\n")):
            if os.path.isfile(path):
                with contextlib.suppress(OSError):
                    atomic.write(path, new, errors="surrogateescape")


def write_metrics(stop, metrics, cwd):
    # From git, never from the transcript's text: a heredoc that writes a
    # script containing "git commit" looks the same as running it.
    commits = stop.work.root and stop.work.git.out("rev-list", "--count", since(stop), "HEAD")
    stop.session["commits"] = int(commits) if commits.isdigit() else 0
    rows = {stop.session_file: [stop.session]}
    for kind in ("decisions", "friction", "blocked"):
        rows[stop.shard(f"metrics/{kind}", f"{stop.sid}.jsonl")] = metrics.get(kind) or []
    for path, found in rows.items():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write(path, "".join(jsonl.dumps(r) + "\n" for r in found))
    with contextlib.suppress(Exception):  # a failure there never costs the rest
        import critical_review
        critical_review.record_session(stop.sid, stop.tp, cwd)


def since(stop):
    return f"--since={stop.session.get('started_at') or '1 day ago'}"


def drop_live_snapshot(stop, lock):
    """The finished record supersedes the live one. Under the lock
    metrics-live.py writes it under; without it the delete still goes ahead,
    since a stale file is the worse failure."""
    state.state_lock(lock)
    remove(stop.shard("metrics/live", f"{stop.sid}.json"))
    state.state_unlock()
    subprocess.run([sys.executable, f"{HOOK_DIR}/metrics-rollup.py"], stderr=subprocess.DEVNULL)


def checkpoint_text(stop, decisions):
    s, work = stop.session, stop.work

    def n(group, key):
        return (s.get(group) or {}).get(key) or 0
    guards = ", ".join(f"{k} x{v}" for k, v in sorted((n("blocked", "guards") or {}).items()))
    rate = state.decision_rate(n("decisions", "total"), s.get("prompt_span_seconds") or 0)
    # The verdict comes first, as the one line a reader needs. It starts as a
    # refusal, which is the truth if the hook dies before set_verdict().
    text = f"""# Auto-checkpoint — {work.repo} @ `{work.branch}`

**Verdict:** not archivable: the Stop hook did not finish

Machine-written by `stop-continuity.py`; rewritten on every Stop, so
this is the session's current state, not a history. Narrative entries
belong in `log/` proper.

"""
    if work.root:
        text += f"- worktree `{work.root}`\n"
    text += f"""\
- session `{s.get('session_id')}` · {s.get('model') or '?'} · started {s.get('started_at') or '?'}
- {s.get('user_turns')} prompts, {s.get('assistant_turns')} turns, {s.get('tool_calls')} tool calls
- {s.get('output_tokens')} output tokens, context peak {s.get('context_peak')}
- decisions: {n('decisions', 'total')} total ({n('decisions', 'scoping')} scoping, \
{n('decisions', 'inline')} inline, {n('decisions', 'gate')} gate)
- friction: {n('friction', 'total')} total ({n('friction', 'correction')} correction, \
{n('friction', 'override')} override, {n('friction', 'rebuke')} rebuke, {n('friction', 'pushback')} pushback)
- blocked: {n('blocked', 'total')} tool calls refused ({n('blocked', 'guard')} languette guard\
{f' ({guards})' if guards else ''}, {n('blocked', 'rule')} settings rule or other hook, \
{n('blocked', 'classifier')} classifier, {n('blocked', 'user')} user-declined)
"""
    if rate:
        text += f"- decision rate: {rate}\n"
    if work.root:
        commits = work.git.out("log", "--oneline", since(stop), "-20")
        dirty = "\n".join(state.dirty_paths(work.root).rstrip("\n").split("\n")[:40])
        ahead = work.git.out("rev-list", "--count", "@{u}..HEAD")
        text += f"\n## Commits this session\n\n{bullets(commits or 'none')}"
        text += "\n## Uncommitted at Stop\n\n" + (f"```\n{dirty}\n```\n" if dirty else "clean\n")
        if ahead not in ("", "0"):
            text += f"\n**{ahead} commit(s) not pushed.**\n"
    # The gate's outcomes, one a line, become durable here: this file is
    # rewritten every Stop, so the gate cannot append to it.
    gate_lines = read(temp_file("branch-home", stop.sid))
    if gate_lines:
        text += f"\n## Branch home\n\n{bullets(gate_lines)}"
    if decisions:
        text += "\n## Decisions pushed to the user\n\n"
        text += "".join(f"- ({d.get('type')}) {d.get('question')}\n" for d in decisions)
    return text


# ------------------------------------------------------------ the salvage
class Refused(Exception):
    """Why the salvage left the files where they were."""


def salvage(stop):
    """Commit what the session left uncommitted to its own wip/<session-id>
    ref and push that, never the branch it works on. Silent when there is
    nothing to do; any other outcome is named in the checkpoint.

    The refusals are conservative and fixed here: the only outside inputs
    (CLAUDE_STOP_COMMIT=off, CI) make it do less, never more."""
    work = stop.work
    if (not work.root or work.root == state.state_repo() or os.environ.get("CLAUDE_STOP_COMMIT") == "off"
            or not work.git.out("status", "--porcelain")):
        return
    work.read_branch()  # HEAD may have been detached since the hook started
    held = []
    try:
        refuse_checkout(work)
        refuse_behind(work)
        base = fetch_base(work.git)
        if base:
            refuse_revert(work.git, base)
            refuse_leftovers(work, base)
        held = stage_all(work.git)
        said = commit_to_wip(stop, held)
    except Refused as e:
        said = f"refused: {e}"
    if held:
        said += ("; held back as secret-shaped, on disk only and never committed: "
                 + ", ".join(f"`{f}`" for f in held))
    stop.note(f"## Stop-commit\n\n{said}")


def refuse_checkout(work):
    root, branch = work.root, work.branch
    for refused, why in (
            (root == os.environ.get("HOME"), "checkout is $HOME (yadm gate); not committing"),
            (branch in ("main", "master", "HEAD", ""), f"on `{branch}`; uncommitted work left in place"),
            ("/.claude/worktrees/" not in root and not branch.startswith("claude/"),
             f"`{root}` on `{branch}` does not look Claude-made"),
            (not work.git.ok("remote", "get-url", "origin"), "no origin remote"),
            # The PR reviewer runs in Actions with a token that can push, on a
            # checkout whose .claude/ paths its action put back to base's.
            (os.environ.get("GITHUB_ACTIONS") or os.environ.get("CI"),
             "running under CI (GITHUB_ACTIONS/CI set); a bot's checkout is not a session's work")):
        if refused:
            raise Refused(why)


def refuse_behind(work):
    """On a stale base, the note's "push by hand" would be a force-push over newer work."""
    upstream = f"origin/{work.branch}"
    if work.git.timed(60, "fetch", "-q", "origin", work.branch) and work.git.commit_id(f"refs/remotes/{upstream}"):
        behind = work.git.out("rev-list", "--count", f"HEAD..{upstream}")
        if behind not in ("", "0"):
            raise Refused(f"`{work.branch}` is {behind} commit(s) behind `{upstream}`; not committing on a stale base")


def fetch_base(git):
    """The remote's default branch as origin/<name>, fetched; "" when there is none."""
    base = git.out("symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD") or "origin/main"
    if not git.commit_id(base):
        base = "origin/master"
    git.timed(60, "fetch", "-q", "origin", base.removeprefix("origin/"))
    return base if git.commit_id(base) else ""


def refuse_revert(git, base):
    """A tool that put base's version back over a file the branch changed
    leaves a dirty tree too, and pushing that reversion is a fast-forward
    nothing else would catch."""
    def differ(*revs):
        return set(git.names("diff", "--name-only", "--no-renames", *revs))
    reverted = differ("HEAD") & differ(base, "HEAD") - differ(base)
    if reverted:
        raise Refused(f"the working tree puts `{base}`'s version back over this branch's changes to: "
                      f"{' '.join(sorted(reverted))} -- that is a revert, not new work; not committing")


def refuse_leftovers(work, base):
    """A file deleted upstream after this checkout was made is still on disk,
    untracked. It is a leftover, not new work, when base lacks it and its
    bytes are the last ones HEAD's history tracked at that path."""
    git = work.git
    if (git.out("rev-parse", "--is-shallow-repository") == "true"
            and not git.timed(60, "fetch", "-q", "--unshallow", "origin")):
        raise Refused("repo is shallow and could not be unshallowed -- can't tell a real stale leftover "
                      "from new work; not committing")

    def is_leftover(path):
        last_kept = git.out("log", "-1", "--diff-filter=d", "--format=%H", "HEAD", "--", path)
        return (last_kept and not git.ok("cat-file", "-e", f"{base}:{path}")
                and os.path.isfile(f"{work.root}/{path}")
                and read(f"{work.root}/{path}") == git.run("show", f"{last_kept}:{path}").stdout)
    stale = [f for f in git.names("ls-files", "--others", "--exclude-standard") if is_leftover(f)]
    if stale:
        raise Refused("untracked path(s) were tracked in this branch's history, are "
                      f"gone from `{base}` now, and still match their last tracked content -- "
                      "stale leftovers from before this checkout last synced, not new work; "
                      f"not committing: {' '.join(stale)}")


def unstage(git, why):
    git.ok("reset", "-q")
    raise Refused(why)


def stage_all(git):
    """Stage everything; the new files among it shaped like a credential. The
    wip ref is pushed, and .gitignore is the only other filter on `add -A`."""
    if not git.ok("add", "-A"):
        unstage(git, "could not stage the files — files left as they were")
    added = git.run("diff", "--cached", "-z", "--name-only", "--no-renames", "--diff-filter=A", "HEAD")
    if added.returncode:
        unstage(git, "could not list the staged files — nothing committed, files left as they were")
    return [f for f in added.stdout.split("\0") if f and secret_shaped(f)]


def commit_to_wip(stop, held):
    """Commit what is staged, less held, to the wip ref and push it. Made on
    the branch, as only there do the repo's own hooks run over it, then moved
    straight off, which leaves the files as the session left them."""
    git, branch, wip = stop.work.git, stop.work.branch, f"wip/{stop.sid}"
    before = git.out("rev-parse", "HEAD")
    if held and not git.ok("--literal-pathspecs", "reset", "-q", "--", *held):
        unstage(git, "could not unstage the secret-shaped files — nothing committed, files left as they were")
    if git.ok("diff", "--cached", "--quiet"):
        return "nothing salvaged: " + ("every uncommitted file is secret-shaped" if held
                                       else "`git add -A` staged nothing")
    # Signed or refused, whatever this machine's setting: unsigned salvage
    # commits are how open pull requests came to hold them.
    if not git.timed(30, "-c", "commit.gpgsign=true", "commit", "-q",
                     "-m", f"wip: session {stop.sid[:8]} at Stop ({stop.today})",
                     "-m", "Co-Authored-By: Claude <noreply@anthropic.com>"):
        unstage(git, "commit failed (hook or signing) — files left as they were")
    made = git.out("rev-parse", "HEAD")
    wrote_ref = git.ok("update-ref", f"refs/heads/{wip}", made)
    # Before the ref write is judged: the branch must not keep the commit.
    if not git.ok("reset", "-q", before):
        return (f"committed `{made}` but could not put `{branch}` back at `{before}` — that commit is "
                "sitting on the branch; move or drop it before pushing")
    if not wrote_ref:
        raise Refused(f"could not write `refs/heads/{wip}` — nothing committed, files left as they were")
    # --force, and only ever this ref: it has one writer, and each Stop's
    # snapshot is a sibling of the last, never a fast-forward.
    if git.timed(120, "push", "-q", "--force", "origin", "--", f"refs/heads/{wip}:refs/heads/{wip}"):
        return (f"salvaged to `{wip}` and pushed it (`{made}`); `{branch}` is "
                "untouched and the files are still in the working tree")
    return (f"salvaged to `{wip}` (`{made}`) but the push failed — the commit is "
            f"local only; `{branch}` is untouched")


# ------------------------------------------------------------ the PR, the hand-off, the item
def last_worked(stop):
    """Where the session's item and hand-off belong: a session that ends in
    the state repo, having worked elsewhere, is recorded where it last worked."""
    repo = state.state_repo()
    if stop.work.root and repo and inside(stop.work.root, repo):
        return last_place_outside(stop.tp, repo) or stop.work
    return stop.work


def find_pr(stop, place, known):
    """The session's PR, or "none". Looked up only while unknown and once the
    branch is on origin; a miss is not asked again for ten minutes."""
    if known or not place.root:
        return known or "none"
    gate, miss = f"{HOOK_DIR}/branch-home-gate.py", temp_file("pr-miss", stop.sid)
    missed = os.path.isfile(miss) and time.time() - os.path.getmtime(miss) < 600
    if missed or not os.access(gate, os.X_OK) or state.unpushed_state(place.root, place.branch) != "ahead 0":
        return "none"
    home = stop.home if place is stop.work else ""  # the verdict's own check, when it got that far
    if not home:
        home = subprocess.run([sys.executable, gate, "--check", place.root], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, encoding="utf-8", errors="surrogateescape").stdout
    if home.startswith("home: https://"):
        return "\n".join(re.findall(r"(?m)^(?:home: )?(https://[^ \n]+)", home))
    write(miss, "")
    return "none"


def hand_off(stop, place, pr, last_stop):
    """What the Stop does about a hand-off, in a line, or "". A command writes
    one (lib/handoff.py); two cases are left to the Stop:
      - one the last reply gave only as a fence is written. It never rewrites
        an item the session holds: a fence is often a prompt for other work.
      - a session that does its own hand-off's work claims the item, or a
        second session picks the same work up."""
    import handoff
    items = f"{stop.dir}/items"
    sid8 = handoff.sid8_of(stop.sid)
    if not sid8:
        return ""
    last = handoff.handed(items, sid8)
    fence = handoff_fence(last_reply(stop.tp))
    if fence and not (last and (last["by"] != "reply" or handoff.brief_lines(fence) in last["brief"])):
        item = handoff.write(stop.sid, items, fence, held=False, by="reply", root=place.root,
                             repo=place.repo, model=stop.session.get("model") or "")
        return f"{item}: written from the last reply"
    if last and last["status"] == "ready" and last["at"] <= last_stop \
            and committed_under(place, pr, last["brief"], last_stop):
        handoff.work_item(handoff.env_for(stop.sid, items), "claim", last["id"])
        return f"{last['id']} claimed: this session committed under its own hand-off's link"
    return ""


def note_hand_off(stop, *args):
    try:
        said = hand_off(stop, *args)
    except Exception as e:  # noqa: BLE001 -- a crash here never fails the Stop
        said = f"failed: {e}" if type(e).__name__ == "Failed" else f"failed: {type(e).__name__}: {e}"
        if isinstance(e, Unavailable):  # true of every session here, so said beyond this one's checkpoint
            import hooktrace
            hooktrace.trace("stop-continuity", "hand-off", e, stop.sid, "Stop", once=True)
    if said:
        stop.note(f"## Hand-off\n\n{said}")


def committed_under(place, pr, brief, last_stop):
    """True when this checkout has committed, since the stamp last_stop, under
    the brief's link: its PR, its branch or a path in it. Read from HEAD's
    reflog, so a pull brings in nobody's commits as this session's."""
    repo = state.state_repo()
    link = re.search(r"(?m)^link:[ \t]*(\S+)", brief)
    if not link or not place.root or place.branch in ("", "HEAD") or (repo and inside(place.root, repo)):
        return False
    scope = link_scope(link[1].strip("<>"), place, pr)
    if scope is None:
        return False
    began = when.unstamp(last_stop)
    log = place.git.out("reflog", "show", "-n", "200", "--date=unix", "--format=%H%x09%gd%x09%gs", "HEAD")
    for sha, at, subject in re.findall(r"(?m)^(\w+)\t.*@\{(\d+)\}\t(.*)$", log):
        if int(at) <= began:
            break
        # A merge, even one resolved by hand, brings base in rather than doing
        # the work; a commit amended away or on another branch is not here.
        if (subject.startswith("commit") and not subject.startswith("commit (merge)") and place.git.contains(sha)
                and (not scope or place.git.out("diff-tree", "--no-commit-id", "--name-only", "-r", "--root",
                                                sha, "--", scope))):
            return True
    return False


def pr_ref(url):
    """A PR's URL as owner/repo#n, in lower case; "" for anything else."""
    m = re.match(r"https://github\.com/([^/]+/[^/]+)/pull/([0-9]+)", url)
    return f"{m[1]}#{m[2]}".lower() if m else ""


def link_scope(link, place, pr):
    """The path in this checkout a hand-off's link names, "" for the whole
    branch, or None when it names no work here."""
    mine = {pr_ref(u) for u in pr.split()} - {""}
    if link == place.branch or mine & {link.lower(), pr_ref(link)}:
        return ""
    # A path: anything that is not a URL or an owner/repo#n.
    if not re.match(r"[A-Za-z][A-Za-z0-9+.-]*:|[^/#]+/[^/#]+#[0-9]+$", link):
        path = os.path.join(place.root, link)
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(place.root))
        return None if not inside(path, place.root) else "" if rel == "." else rel
    m = re.match(r"https://github\.com/([^/]+/[^/]+)/(?:tree|blob)/([^?#]+)", link)
    if not m or m[1].lower() != gitrun.slug(place.git.out("config", "--get", "remote.origin.url")).lower():
        return None
    ref = urllib.parse.unquote(m[2]).rstrip("/")
    if ref == place.branch:
        return ""
    if ref.startswith(place.branch + "/"):
        return ref.removeprefix(place.branch + "/")
    return ref.partition("/")[2] or None  # another ref: only a path in it names work this branch can do


def write_item(stop, place, pr):
    """The session as one work item, by stop-item.py, before the state commit
    so that this Stop commits it. --name=value, never two words: a prompt of
    one dash-led word would be read as a flag."""
    prompt = str(stop.session.get("last_prompt") or "").replace("\0", "").rstrip("\n")
    said = bounded(["python3", f"{HOOK_DIR}/stop-item.py", f"--session={stop.sid}", f"--items={stop.dir}/items",
                    f"--pr={pr}", f"--checkpoint={stop.checkpoint}", f"--work-root={place.root}",
                    f"--repo={place.repo}", f"--prompt={prompt}", f"--model={stop.session.get('model') or ''}"],
                   60, capture=True)[1]
    stop.note(f"## Session item\n\n{said or 'failed: stop-item.py did not run'}")


# ------------------------------------------------------------ the state repo's commit
def as_claude(verb, *args):
    """git commit or commit-tree in the state clone under the hook's name,
    signed exactly when the clone has a key, as no-unsigned-push.py asks: (rc,
    stdout). Bounded, as a locked signing agent must not hang the Stop."""
    sign = "-S" if git.ok("config", "user.signingkey") else "--no-gpg-sign"
    return bounded(["git", "-c", f"user.name={os.environ.get('GIT_AUTHOR_NAME') or 'Claude'}",
                    "-c", f"user.email={os.environ.get('GIT_AUTHOR_EMAIL') or 'noreply@anthropic.com'}",
                    verb, sign, *args], 30, capture=True)


def commit_state(stop):
    """Commit the state clone (the current directory from here on); True when
    it has something new to push."""
    blocked = unconfigured_filter(stop)
    if not blocked:
        clear_killed_git()
        blocked = clone_wedge()
    if blocked:
        stop.set_verdict(f"state repo not committed ({blocked})")
        return False
    held, files = sort_other_paths()
    note_held(stop, held)  # before the first commit, which carries the checkpoint
    try:
        committed = commit_state_dir(stop)
    except Refused as e:
        stop.set_verdict(str(e))
        return False
    if files:
        committed |= commit_other_paths(stop, files, heading=not held)
        drop_state_dirt(stop)
    return rejoin_stranded(stop) or committed


def unconfigured_filter(stop):
    """A fresh cloud clone lacks the clean filters .gitattributes names, and
    `git add` through a missing one writes mangled content without a word."""
    for f in sorted(set(re.findall(r"[ \t]filter=([A-Za-z0-9_.-]+)", read(".gitattributes")))):
        if not git.ok("config", "--get", f"filter.{f}.clean"):
            stop.note(f"**NOT COMMITTED** — git filter `{f}` is declared in .gitattributes\n"
                      "but not configured in this clone, so committing would mangle content.\n"
                      "Run the repo's filter setup, or commit by hand from a real machine.")
            return f"git filter `{f}` unconfigured"
    return ""


def sort_other_paths():
    """Every changed or untracked path outside state/, as (held back with the
    reason, to commit). A nested repo is neither: git would add a gitlink."""
    held, files = [], []
    for f in sorted(set(git.names("ls-files", "--modified", "--deleted", "--others", "--exclude-standard",
                                  "--", ".", ":(exclude)state/"))):
        if not f.endswith("/"):
            big = os.path.lexists(f) and os.lstat(f).st_size > HELD_BACK_BYTES
            (held if big else files).append(f)
    held = [(f, "over 5 MB") for f in held]
    if files and not has_gate():
        held, files = held + [(f, "no pre-commit gate in this clone") for f in files], []
    return held, files


def has_gate():
    """True when this clone says its pre-commit hook refuses a leak, which
    nothing in a hook's file shows, and the hook is there to run. Without
    one, a leak outside state/ would be pushed before anything scanned it."""
    return (git.out("config", "--bool", "stopContinuity.preCommitGate") == "true"
            and os.access(git.out("rev-parse", "--git-path", "hooks/pre-commit"), os.X_OK))


def note_held(stop, held, heading=True):
    """Name each held-back path and the clone that holds it, for the next
    session there."""
    if held:
        head = f"{HELD_HEADING}\n\nClone: `{socket.gethostname()}:{os.getcwd()}`\n\n" if heading else ""
        write(stop.checkpoint, ("\n" if heading else "") + head + "".join(f"- `{f}` — {why}\n" for f, why in held), "a")


def commit_state_dir(stop):
    """Commit state/, the board's items included; False when nothing changed.
    A failed signature is never retried unsigned: the state stays staged for
    the next Stop."""
    if not git.ok("add", "state/"):
        raise Refused("state repo not committed (git add failed)")
    if git.ok("diff", "--cached", "--quiet"):
        return False
    marked = staged_markers()
    if marked:
        git.ok("reset", "-q", "--", *marked)
        raise Refused(f"state repo not committed (conflict markers in {', '.join(marked[:3])})")
    if as_claude("commit", "-q", "-m", f"State: {stop.work.repo} session {stop.sid[:8]} ({stop.today})")[0]:
        raise Refused("state-repo commit failed")
    return True


def commit_other_paths(stop, files, heading):
    """Commit files through the clone's own pre-commit hook, its secret scan;
    refused, they are unstaged and named, and the first commit stands."""
    git.on_paths(files, "add")
    if git.ok("diff", "--cached", "--quiet"):
        return False
    if as_claude("commit", "-q", "-m", f"State: {stop.work.repo} session {stop.sid[:8]} files ({stop.today})")[0] == 0:
        return True
    git.on_paths(files, "reset", "-q")
    note_held(stop, [(f, "the second commit refused") for f in files], heading)
    return False


def drop_state_dirt(stop):
    """In the cloud the verdict named the state repo's dirt before the second
    commit took it. Were it the only reason, the home check never ran, so the
    verdict is asked again."""
    reasons = (stop.reasons or "").split(", ")
    if "state repo dirty" in reasons and not state.dirty_paths(state.state_repo()).strip():
        reasons.remove("state repo dirty")
        stop.reasons = ", ".join(reasons) or None
        stop.set_verdict()


def rejoin_stranded(stop):
    """merge_stranded() on a local clone, what it kept said where a person
    reads it; True when HEAD moved."""
    if is_cloud():
        return False
    before = git.commit_id("HEAD")
    kept = merge_stranded()
    if kept:
        stop.note("**NOT MERGED** — main's own commits from a detached-HEAD spell would not\n"
                  f"merge cleanly and are kept on {', '.join(f'`{k}`' for k in kept)}.\n"
                  "Merge by hand in the state clone; the Stop retries every time.")
        stop.set_verdict(f"state repo: main's commits kept on {', '.join(kept)}")
    return git.commit_id("HEAD") != before


def staged_markers():
    """Staged paths whose added lines open or close a conflict. Not `diff
    --check`, which also flags a markdown heading's underline of seven `=`."""
    diff = git.run("-c", "core.quotePath=false", "diff", "--cached", "-U0", "--no-color", "--no-ext-diff",
                   "--no-textconv").stdout
    marked, path = set(), None
    for ln in diff.split("\n"):
        if ln.startswith("diff --git "):
            path = None
        elif ln.startswith("+++ b/"):
            path = ln[6:].rstrip("\t")
        elif path and re.match(r"\+(<{7}|>{7})( |\r?$)", ln):
            marked.add(path)
    return sorted(marked)


# ------------------------------------------------------------ the clone's health
RESCUE = "rescue/main-"
STALE_LOCK_SECS = 600  # past every bounded git step here, and the Stop's own cap
REBASING = ("rebase-merge", "rebase-apply")


def git_path(name):
    return git.out("rev-parse", "--git-path", name)


def stopped(names):
    """The first of these git-dir markers the clone holds: an operation stopped part-way."""
    return next((n for n in names if os.path.exists(git_path(n))), None)


def clear_killed_git():
    """Clear what a killed git left in this clone, and put a local clone back
    on main. Under the push lock only."""
    lock, rebase, mark = git_path("index.lock"), git_path("rebase-merge"), git_path("claude-pull-running")
    if os.path.exists(lock) and time.time() - os.path.getmtime(lock) > STALE_LOCK_SECS:
        remove(lock)
    # An older hook marked its own pull, so a rebase under the mark is that
    # pull's, killed before its --abort; a person's carries none and is kept.
    if not is_cloud() and os.path.exists(mark):
        if stopped(REBASING):
            git.ok("rebase", "--abort")
        remove(mark)
    # Killed before it began, a rebase holds only its autostash and --abort
    # refuses; --quit keeps HEAD and the tree and saves the autostash.
    if os.path.isdir(rebase) and not os.path.exists(f"{rebase}/head-name"):
        git.ok("rebase", "--quit")
    if not is_cloud():  # a cloud clone sits on the harness's branch
        reattach()


def reattach():
    """Put a detached HEAD back on main: its commits become main, and what
    only the old main held is parked on a rescue/ branch for
    merge_stranded(). Never during a rebase."""
    if git.ok("symbolic-ref", "-q", "HEAD") or stopped(REBASING):
        return
    old = git.commit_id("refs/heads/main")
    # Named by the commit, so a second run parks the same tip the same way.
    if old and not git.contains(old) and not git.ok("branch", "-f", f"{RESCUE}{old[:12]}", old):
        return
    # -B with no start point keeps HEAD's commit and the working tree as they are.
    if git.ok("checkout", "-q", "-B", "main") and not git.ok("rev-parse", "-q", "--verify", "@{u}"):
        git.ok("branch", "-q", "--set-upstream-to=origin/main", "main")


def merge_stranded():
    """Merge back what reattach() parked; the rescue branches that would not
    merge, kept for a person. Built off the tree, so no merge is ever left in
    progress, and --ff-only refuses before it touches a local change."""
    kept = []
    for ref in git.out("for-each-ref", "--format=%(refname:short)", f"refs/heads/{RESCUE}*").split():
        merged = git.contains(ref)
        if not merged:
            head = git.commit_id("HEAD")
            tree, conflicts = merge_tree(head, ref)
            commit = commit_merge(tree, (head, ref), "Merge main's commits stranded while HEAD was detached") \
                if tree and not conflicts else ""
            with state.items_lock(".", left(10)) as held:
                merged = bool(held and commit) and git.timed(60, "merge", "-q", "--ff-only", commit)
        if merged:
            git.ok("branch", "-q", "-D", ref)
        else:
            kept.append(ref)
    return kept


def clone_wedge():
    """Why this clone must not take a commit or a push now, or None."""
    if git.out("ls-files", "-u"):
        return "unresolved conflict in the clone"
    marker = stopped(m for m, _ in gitrun.IN_PROGRESS)
    if marker:
        return f"{marker} in progress in the clone"
    if not is_cloud():
        branch = git.out("symbolic-ref", "-q", "--short", "HEAD")
        if branch != "main":
            return f"clone on {branch}, not main" if branch else "HEAD detached in the clone"
    return None


# ------------------------------------------------------------ the merge, off the tree
# Append-only logs: where both sides added lines, the merge keeps both's.
UNION_SUFFIX = ".jsonl"
# An old pickup file was rewritten whole by its session's every Stop, so two
# clones can each have committed it.
PICKUP_ITEM = re.compile(r"(^|/)state/[^/]+/pickup/[^/]+\.md$")
PICKUP_RANK = {"open": 0, "taken": 1, "done": 2}
# A session's live snapshot is disposable: deleted in one clone and written in
# another, it stays deleted.
LIVE_FILE = re.compile(r"^state/[^/]+/metrics/live/")


class ScratchIndex:
    """A throwaway index a merge is settled in, path by path. Any git failure
    in it raises CalledProcessError."""

    def __init__(self, folder):
        self.folder = folder
        self.env = {**os.environ, "GIT_INDEX_FILE": f"{folder}/index"}

    def git(self, *args, **kw):
        return gitrun.run(*args, env=self.env, check=True, binary=True, **kw).stdout

    def sides(self, stages):
        """(base, ours, theirs) as bytes; an add/add has no base."""
        return [self.git("cat-file", "blob", stages[s][1]) if s in stages else b"" for s in "123"]

    def merge_file(self, sides, *flags):
        """The three sides merged line by line, or None when they conflict."""
        base, ours, theirs = (f"{self.folder}/{name}" for name in ("base", "ours", "theirs"))
        for path, data in zip((base, ours, theirs), sides):
            with open(path, "wb") as fh:
                fh.write(data)
        p = gitrun.run("merge-file", "-p", *flags, ours, base, theirs, binary=True)
        return None if p.returncode else p.stdout

    def put(self, path, data):
        blob = self.git("hash-object", "-w", "--stdin", input=data).decode().strip()
        self.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")

    def drop(self, path):
        self.git("update-index", "--force-remove", "--", path)

    def tree(self):
        return self.git("write-tree").decode().strip()


def conflicts_in(listing):
    """{path: {stage: (mode, blob)}} from a NUL-separated list of unmerged
    entries, which ends at its first empty one."""
    found = {}
    for entry in itertools.takewhile(bool, listing):
        meta, _, path = entry.partition("\t")
        mode, blob, stage = meta.split()
        found.setdefault(path, {})[stage] = (mode, blob)
    return found


def regular(stages):
    return all(mode == "100644" for mode, _ in stages.values())


def merge_tree(tip, head):
    """(tree, conflicts) of merging head into tip, conflicts as
    conflicts_in() gives them; ("", {}) when git cannot: one before 2.38."""
    p = git.run("merge-tree", "--write-tree", "-z", tip, head, timeout=max(1, left(60)))
    tree, *listing = p.stdout.split("\0")
    conflicts = conflicts_in(listing) if p.returncode == 1 else {}
    # A conflict with no path listed is not one to settle.
    return (tree.strip(), conflicts) if p.returncode == 0 or conflicts else ("", {})


def merge_paths(tip, head):
    """merge_tree() with rename detection off: each path is merged with the
    same path on the other side. (`merge-tree -X no-renames` is missing from
    the git Apple ships.) The tree leaves out the paths still in conflict."""
    bases = git.out("merge-base", "--all", tip, head).split()
    if len(bases) != 1:
        return "", {}
    with tempfile.TemporaryDirectory() as folder, contextlib.suppress(subprocess.CalledProcessError):
        index = ScratchIndex(folder)
        index.git("read-tree", "-i", "-m", "--aggressive", bases[0], tip, head, timeout=max(1, left(60)))
        listing = index.git("ls-files", "-u", "-z").decode("utf-8", "surrogateescape")
        conflicts = {}
        for path, stages in conflicts_in(listing.split("\0")).items():
            index.drop(path)
            merged = None
            if {"2", "3"} <= stages.keys() and regular(stages):
                union = git.out("check-attr", "merge", "--", path).endswith(": merge: union")
                merged = index.merge_file(index.sides(stages), *(["--union"] if union else []))
            if merged is None:
                conflicts[path] = stages
            else:
                index.put(path, merged)
        return index.tree(), conflicts
    return "", {}


def settle(tree, conflicts):
    """tree with each conflicted path settled: a log as a union of its lines,
    a pickup item as the side pickup_side() picks, a live file one side
    deleted as deleted. "" when any conflict is none of these. A live file's
    must come from merge_paths(), where a missing stage is a deletion."""
    with tempfile.TemporaryDirectory() as folder, contextlib.suppress(subprocess.CalledProcessError):
        index = ScratchIndex(folder)
        index.git("read-tree", tree)
        for path, stages in conflicts.items():
            if not regular(stages):
                return ""
            if LIVE_FILE.search(path) and stages.keys() in ({"1", "2"}, {"1", "3"}):
                index.drop(path)
                continue
            merged = None
            if {"2", "3"} <= stages.keys():
                if PICKUP_ITEM.search(path):
                    merged = pickup_side(*index.sides(stages))
                elif path.endswith(UNION_SUFFIX):
                    merged = index.merge_file(index.sides(stages), "--union")
            if merged is None:
                return ""
            index.put(path, merged)
        return index.tree()
    return ""


def pickup_fields(data):
    """A pickup item's header as a dict, its body under "---"."""
    head, _, body = data.decode("utf-8", "replace").partition("\n---\n")
    fields = dict(ln.split(": ", 1) for ln in head.splitlines() if ": " in ln)
    return {k: v.strip() for k, v in {**fields, "---": body}.items()}


def pickup_side(base, origin, local):
    """The bytes that stand of origin's and local's, or None when either has
    no `updated:`. A status change stands over a write that only carried the
    old status, and a new prompt since then reopens the item unless it was
    handed off. A hand-off only the other side wrote moves under the header
    that stands. base is b"" when there was none."""
    was, o, n = (pickup_fields(d) for d in (base, origin, local))
    if not (o.get("updated") and n.get("updated")):
        return None
    later = n if n["updated"] > o["updated"] else o
    if o.get("status") == n.get("status"):
        keep = later
    else:
        if was.get("status") in (o.get("status"), n.get("status")):
            keep = n if o.get("status") == was.get("status") else o
        else:  # both changed it, or there is no base
            keep = max(o, n, key=lambda f: PICKUP_RANK.get(f.get("status"), 0))
        handed_off = keep.get("status") == "taken" and keep["---"] != keep.get("prompt", "")
        if later.get("status") == "open" and later.get("prompt") != keep.get("prompt") and not handed_off:
            keep = later
    kept, other, lost = (local, origin, o) if keep is n else (origin, local, n)

    def own_body(f):
        return f["---"] not in (was["---"], f.get("prompt", ""))
    if own_body(lost) and not own_body(keep):
        return kept.partition(b"\n---\n")[0] + b"\n---\n" + other.partition(b"\n---\n")[2]
    return kept


def commit_merge(tree, parents, msg):
    """A commit of tree on parents; its id, or "" when it could not be made."""
    rc, commit = as_claude("commit-tree", tree, *(x for p in parents for x in ("-p", p)), "-m", msg)
    return commit if rc == 0 else ""


def onto(tip):
    """The commit to push as origin's main, given origin's tip: whichever of
    tip and HEAD holds the other, else a merge of the two with tip as first
    parent, so the clone fast-forwards to it. "" when they conflict."""
    head = git.commit_id("HEAD")
    if not head or not tip:
        return ""
    if git.contains(head, tip):
        return tip
    if git.contains(tip, head):
        return head
    tree, conflicts = merge_tree(tip, head)
    others = {p: s for p, s in conflicts.items() if not LIVE_FILE.search(p)}
    if len(others) < len(conflicts):
        # Live files look alike, so git pairs a deleted one with another
        # session's new one as a rename. Merge again path by path, but only
        # once every other conflict is one settle() takes: without renames, a
        # record's real conflict could pass for a clean merge.
        if others and not settle(tree, others):
            return ""
        tree, conflicts = merge_paths(tip, head)
    if conflicts:
        tree = settle(tree, conflicts)
    return commit_merge(tree, (tip, head), f"State: merge {socket.gethostname()} onto main") if tree else ""


# ------------------------------------------------------------ the push
def set_aside_collisions(SR, target):
    """Move each untracked file target would check out over into the git dir,
    since git refuses to overwrite one (a live metrics file is often in the
    way); [(path, aside, only_if_absent)]. A killed run's leftover is the
    oldest copy: dropped where the disk has one, else put back only where the
    path is still absent after the catch-up."""
    root, moved = f"{SR}/.git/claude-pull-aside", []
    for d, _, names in os.walk(root):
        for src in (os.path.join(d, n) for n in names):
            rel = os.path.relpath(src, root).partition(os.sep)[2]
            if os.path.lexists(f"{SR}/{rel}"):
                remove(src)
            else:
                moved.append((rel, src, True))
    incoming = git.names("diff", "--name-only", "--no-renames", "--diff-filter=A", "HEAD", target)
    for f in sorted({*incoming} & {*git.names("ls-files", "--others", "--exclude-standard")}):
        aside = f"{root}/{os.getpid()}/{f}"
        if move(f"{SR}/{f}", aside):
            moved.append((f, aside, False))
    return moved


def move(src, dst):
    try:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)
    except OSError:
        return False
    return True


def restore_aside(SR, moved):
    """Put each file back, over the incoming copy as a local change the next
    Stop commits. One that cannot go back stays aside for the next run."""
    for f, aside, only_if_absent in moved:
        if only_if_absent and os.path.lexists(f"{SR}/{f}"):
            remove(aside)
        else:
            move(aside, f"{SR}/{f}")
    for d, _, _ in os.walk(f"{SR}/.git/claude-pull-aside", topdown=False):
        with contextlib.suppress(OSError):
            os.rmdir(d)  # empty ones only


def catch_up(SR, new, cloud):
    """Fast-forward the clone to new, the commit just pushed. Why it stays
    behind, its commits safe on origin, or "" when it is there."""
    with state.items_lock(SR, left(10)) as held:
        if not held:
            return "a work item was being written"
        aside = set_aside_collisions(SR, new)
        try:
            # A cloud clone is parked on main, so the harness's own stop check
            # sees nothing unpushed.
            there = git.ok("checkout", "-q", "-B", "main", new) if cloud \
                else git.timed(60, "merge", "-q", "--ff-only", new)
        finally:
            restore_aside(SR, aside)
    return "" if there else "a local change in the way"


def push_state(SR, cloud):
    """Push the state clone's commits as origin's main, then bring the clone
    up to what was pushed; True once pushed. Run under the push lock with cwd
    at SR. bin/state-push calls it too.

    No pull, rebase or stash: other sessions write in that tree, so the
    commit is built on origin's tip off the tree (onto()), and only a
    fast-forward touches the clone, after the push lands."""
    # A killed catch-up's leftover comes back on every push, not only where a
    # catch-up follows: with HEAD as the target this only sweeps.
    restore_aside(SR, set_aside_collisions(SR, "HEAD"))
    for attempt in (1, 2):
        # state-push comes straight here: a local clone is cleared and checked
        # as it is before a commit.
        if not cloud:
            clear_killed_git()
            why = clone_wedge()
            if why:
                break
            for ref in merge_stranded():
                print(f"state repo: main's commits kept on {ref}", file=sys.stderr)
        # main by name: a cloud clone is on the harness's branch, and a
        # single-branch clone's refspec never maps it.
        why = "fetch of origin's main failed"
        if git.timed(60, "fetch", "-q", "origin", "main"):
            tip = git.commit_id("FETCH_HEAD")
            new = onto(tip)
            why = ("push refused" if new else
                   "no commit to push: a conflict beyond two appends to a log or two writes of a pickup item "
                   "or a deleted live metrics file, a failed signature, or git before 2.38")
            if new and (new == tip or git.timed(120, "push", "-q", "origin", f"{new}:refs/heads/main")):
                git.ok("update-ref", "refs/remotes/origin/main", new)
                state.note_push(SR)
                behind = catch_up(SR, new, cloud) if cloud or git.commit_id("HEAD") != new else ""
                if behind:
                    print(f"state repo: pushed; the clone stays behind origin ({behind})", file=sys.stderr)
                return True
        # Once more, on a fresh fetch: the tip may have moved.
        time.sleep(max(0, left(attempt * env_number("STOP_PUSH_BACKOFF_SECS", 3))))
    # The Stop's own stderr goes nowhere, so the failure is counted too, and
    # needs-a-hand lists a run of them.
    print(f"state repo: not pushed ({why})", file=sys.stderr)
    state.note_push(SR, why)
    return False


PUSH_WINDOW_SECS = 300


def push_due(SR):
    """True when this clone has not tried to push within the window, or in
    the cloud, where the VM may be reaped. Stamps the attempt, not the
    success, in the git dir: a tracked stamp would be rewritten by other
    machines' commits."""
    stamp = f"{SR}/.git/claude-last-state-push"
    last = read(stamp).strip()
    if not is_cloud() and last.isdigit() and time.time() - int(last) < PUSH_WINDOW_SECS:
        return False
    write(stamp, f"{int(time.time())}\n")
    return True


def note_behind(stop):
    """Say so when the push landed but a local change kept the clone from
    catching up: until a person clears it, the tree never gets other
    machines' state."""
    if git.out("rev-list", "--count", "HEAD..refs/remotes/origin/main") in ("", "0"):
        return
    incoming = git.names("diff", "--name-only", "HEAD", "refs/remotes/origin/main")
    blocking = sorted({*incoming} & {*git.names("diff", "--name-only", "HEAD")})
    if not blocking:  # a work item being written, or out of time
        stop.set_verdict("state repo: clone behind origin; the next push catches it up")
        return
    stop.note("**BEHIND ORIGIN** — the push landed, but this clone could not fast-forward to it:\n"
              f"origin also changed {', '.join(f'`{f}`' for f in blocking)},"
              " which this clone holds uncommitted.\nCommit or drop that change in the state clone;"
              " the next Stop catches up.")
    stop.set_verdict(f"state repo: clone behind origin, a local change in the way ({', '.join(blocking[:3])})")


# ------------------------------------------------------------ the run
def record(stop, cwd):
    """The metrics and the checkpoint; False when there is nothing to record
    or nowhere to record it."""
    metrics = read_metrics(stop, cwd)
    if not metrics:
        return False
    stop.session = metrics["session"]
    live = f"{stop.dir}/metrics/live"
    try:
        os.makedirs(live, exist_ok=True)
        os.makedirs(os.path.dirname(stop.checkpoint), exist_ok=True)
        write_metrics(stop, metrics, cwd)
    except OSError:
        return False
    lock = f"{live}/{stop.sid}.lock"
    drop_live_snapshot(stop, lock)
    text = checkpoint_text(stop, metrics.get("decisions"))
    state.state_lock(lock)  # a reader must not land inside the truncate
    write(stop.checkpoint, text)
    state.state_unlock()
    return True


def settle_work(stop):
    """The salvage, the verdict on the tree it leaves, and the session's item."""
    salvage(stop)
    stop.set_verdict()
    place = last_worked(stop)
    last_path = temp_file("stop-last", stop.sid)  # what this session's last Stop left: its time and PR
    try:
        last = dict(json.loads(read(last_path)))
    except (TypeError, ValueError):
        last = {}
    known = str(last.get("pr") or "none")
    pr = find_pr(stop, place, "" if known == "none" else known)
    note_hand_off(stop, place, pr, str(last.get("at") or ""))
    # The time now, not the Stop's: a hand-off written above stood at this Stop.
    write(last_path, json.dumps({"at": when.stamp(), "pr": pr}))
    write_item(stop, place, pr)


def main():
    if shutil.which("jq") is None:
        return
    event = hookio.read()
    tp, sid, cwd = (str(event.get(k) or "") for k in ("transcript_path", "session_id", "cwd"))
    if not sid or not os.path.isfile(tp):
        return
    # stop-sequence kills this hook at its cap; the git steps end first, with
    # time left to put set-aside files back and come off the lock.
    set_deadline(env_number("STOP_CONTINUITY_SECS", 290) - DEADLINE_MARGIN)
    cwd = cwd or os.getcwd()
    stop = Stop(sid, tp, cwd)
    # One pusher at a time in the state clone; the exit below releases it.
    if not record(stop, cwd) or not state.push_lock_take(left(state.PUSH_LOCK_SECS)):
        return
    settle_work(stop)
    SR = state.state_repo()
    if SR is None:
        return
    os.chdir(SR)
    if commit_state(stop) and push_due(SR):
        if not push_state(SR, is_cloud()):
            if is_cloud():  # locally the commit is the promise, and it held
                stop.set_verdict("state-repo push failed")
        elif not is_cloud():
            note_behind(stop)


def _bye(signum, frame):
    # The child first, then the lock (the exit below): see _child.
    if _child is not None:
        with contextlib.suppress(Exception):
            stop_group(_child, grace=2, collect=False)
    raise SystemExit(0)


if __name__ == "__main__":
    # One exit path: any lock still held comes off however the hook ends, and
    # every ending is 0.
    signal.signal(signal.SIGTERM, _bye)
    signal.signal(signal.SIGINT, _bye)
    try:
        import ghwho
        ghwho.route()  # gh acts as the agent App, not the user
        import atomic
        import gitrun
        import hookio
        import jsonl
        import state
        import when
        from redaction import Unavailable, redact
        from secret_names import secret_shaped
        main()
    except SystemExit:
        pass
    except BaseException as e:
        with contextlib.suppress(BaseException):
            import lib_state  # beside this file
            lib_state.trace_failure("stop-continuity", "Stop", e)
    finally:
        with contextlib.suppress(Exception):
            state.state_unlock()
            state.push_lock_release()
    sys.exit(0)
