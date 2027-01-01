"""Where durable state lives on this machine, and the shared answers about
it, for the Python tools and hooks. Imported, never run directly; stdlib
only.

The one home for the shared answers about state: where it lives, the
work-item store and the board read from it, work records, ruling readiness
and branch_brief. Shell tools reach it through the command line at the
bottom (`python3 lib/state.py <fn> [args]`).

The locks are taken through this module, so every hook and skill holds them
against each other: the push lock is lib/lock.py's flock, the rest a mkdir
protocol the shell once shared.

The one home for this lookup (dotfiles#517). hooks/lib_state.py re-exports
it; bin tools put this directory on sys.path and `import state`.
"""
import contextlib
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import time

import atomic
import gitrun
import ids
import jsonl
import config
import proccwd

HOOK_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks")


def _cap(argv, **kw):
    """Run argv; its stdout as $(...) would capture it: decoded byte for
    byte, trailing newlines stripped. "" when it could not run."""
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **kw)
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout.decode("utf-8", "surrogateescape").rstrip("\n")


def _git(*args):
    """git's (returncode, stdout), every byte kept."""
    p = gitrun.exact(*args)
    return p.returncode, p.stdout


# Resolve the private state repo's working tree, or None if it isn't here.
#
# Order matters: an explicit env var wins, then the paths a cloud session
# checks out a source repo to, then the paths a real machine clones to.
# No cloning is attempted -- a SessionStart hook that clones a private repo
# would need credentials it cannot count on, and would stall session start
# on a network round trip. Absence is reported, not repaired.
def state_repo():
    """The private state repo's working tree, or None if it isn't here."""
    try:
        search = config.state_repo_dirs(os.environ.get("HOME", ""))
    except config.ConfigError:
        search = []
    for d in [os.environ.get("CLAUDE_STATE_REPO", "")] + search:
        if d and os.path.isdir(f"{d}/.git"):
            return d
    return None


def state_dir():
    """Directory that state files are written under, always. Falls back to a
    local, gitignored directory so a machine without the repo still keeps
    its own copy rather than silently dropping every line."""
    repo = state_repo()
    if repo is not None:
        return f"{repo}/state/global"
    return f"{os.environ.get('HOME', '')}/.claude/state/global"


def state_dir_or_none():
    """state_dir when the state repo is here, else None: for a tool that
    would rather do nothing than write under ~/.claude."""
    repo = state_repo()
    return f"{repo}/state/global" if repo else None


def state_is_repo():
    """True when state_dir is inside the git repo, i.e. worth committing."""
    return state_repo() is not None


def state_shard_path(d, name, sid):
    """The path of a per-session file. A directory that gains a file per
    session splits into subdirectories named by the id's first two
    characters (hex, so 256 at most), so no one directory grows without
    bound and a listing stays quick. Keyed by id, not date: a session that
    runs past midnight keeps one file. A file still at the flat path,
    written before the split, is used where it is until it is moved.
    Readers that list a whole directory glob both: dir/*.json dir/*/*.json."""
    if os.path.exists(f"{d}/{name}"):
        return f"{d}/{name}"
    return f"{d}/{sid[:2] or '_'}/{name}"


def append_row(d, sid, row):
    """One JSON row on the end of session sid's file under d, placed as
    state_shard_path says; the path written."""
    path = state_shard_path(d, f"{sid}.jsonl", sid)
    jsonl.append(path, row)
    return path


# Answer "does this branch hold commits that exist nowhere but here?" for a
# repo root and the branch name (`HEAD` or empty when detached).
#
# It lives here because two hooks have to agree on the answer: metrics-live.py
# draws the ⎇ nag and the archival verdict from it, stop-continuity.py's
# set_verdict decides from it whether the session is safe to kill. When each
# had its own copy they drifted -- #148 had to port two carve-outs back into
# metrics-live that the Stop hook had grown in #126 and #128/#143.
#
# One word, plus a count for the first:
#   ahead <n>     an upstream exists; n commits are on no origin branch (n may be 0)
#   unknown       the count could not be taken
#   never-pushed  no upstream, and there are commits on no origin branch
#   safe          no upstream, but every commit already lives on an origin branch
#
# The count is `HEAD --not --remotes=origin`, never `@{u}..HEAD`: `mergify
# stack push` leaves @{u} at origin/main while the commits go to a differently
# named stack/ branch, so the upstream diff called pushed work unpushed. A
# detached HEAD or a fresh branch with no upstream falls out of the same test.
# `origin/wip/*` is excluded: those are the Stop hook's salvage refs, pushed
# before this verdict is taken, and salvage is not publication -- counting
# them read every salvaged branch as pushed. No origin refs at all reads safe.
def unpushed_state(root, branch=""):
    # No origin refs at all (no remote, never fetched): nothing to be ahead of.
    if not _git("-C", root, "for-each-ref", "--count=1", "refs/remotes/origin")[1].rstrip("\n"):
        return "safe"
    n = _git("-C", root, "rev-list", "--count", "HEAD", "--not",
             "--exclude=origin/wip/*", "--remotes=origin")[1].rstrip("\n")
    if not n:
        return "unknown"
    if _git("-C", root, "rev-parse", "--verify", "-q", "--symbolic-full-name", "@{u}")[0] == 0:
        return f"ahead {n}"
    if re.fullmatch(r"[0-9]+", n.strip()) and int(n) > 0:
        return "never-pushed"
    return "safe"


def _pwd_p(p):
    """`cd p && pwd -P`, or "" when the cd fails."""
    p = p or os.getcwd()
    return os.path.realpath(p) if os.path.isdir(p) else ""


# dirty_paths -- `git status --porcelain` for the tree, less what the hooks
# themselves own. In the state repo that is all of state/: the hooks write
# metrics there on every event, this session's and every other live one's,
# and stop-continuity.py commits them with `git add state/`. A session run
# from the state repo was "worktree dirty" on every Stop, 82 of 82 recorded,
# over files no one but a hook could commit.
def is_state_repo(root):
    """root is the state repo's own clone (a worktree of it is not)."""
    sr = state_repo()
    return bool(root and sr) and _pwd_p(root) == _pwd_p(sr)


def is_cloud():
    """A cloud VM, whose clones die with it."""
    return os.environ.get("CLAUDE_CODE_REMOTE") == "true"


def dirty_paths(root):
    """git's porcelain lines as it printed them, trailing newline and all."""
    if is_state_repo(root):
        return _git("-C", root, "-c", "core.quotePath=off", "status", "--porcelain",
                    "--", ".", ":(exclude)state/")[1]
    return _git("-C", root, "-c", "core.quotePath=off", "status", "--porcelain")[1]


def card_names(url):
    """The card's two spellings in an item's line: its URL, and the
    owner/repo#n a home= fact is drawn as."""
    names = [url]
    m = re.match(r"^https?://[^/]+/([^/]+/[^/]+)/(pull|issues)/([0-9]+)", url)
    if m:
        names.append(f"{m.group(1)}#{m.group(3)}")
    return names


def _names(line, t):
    """line names t, and t does not run on into more digits: pull/1 must not
    match pull/12."""
    return re.search(re.escape(t) + r"(?![0-9])", line) is not None


_TOKEN = re.compile(r"[A-Za-z0-9._/+@-]+")


def names_branch(text, branch):
    """text names branch as a whole token, not merely as a substring:
    every maximal run of branch-name characters
    is a token, and one must equal the branch. claude/homed-extra does not
    name claude/homed. The charset strips prose punctuation such as a
    trailing comma or backquote; a period is a branch character, so a
    branch that ends a sentence is not named."""
    # Found as a substring, then held to whole-token edges: the board is
    # megabytes, and splitting it for every branch took seconds.
    if not branch or not text or not _TOKEN.fullmatch(branch):
        return False
    i = text.find(branch)
    while i >= 0:
        end = i + len(branch)
        if not (i and _TOKEN.match(text[i - 1])) and not _TOKEN.match(text[end:end + 1]):
            return True
        i = text.find(branch, i + 1)
    return False


def items_dir():
    """The work-item store's directory: $WORK_ITEM_DIR, else items/ in the
    state dir."""
    return os.environ.get("WORK_ITEM_DIR") or f"{state_dir()}/items"


def board_union(hook_dir=HOOK_DIR):
    """The store as one board text: every
    item as a `- [ ] ` card under `## Needs ruling` (owner human-ruling,
    `### <repo name>` as the group, else `### global`), `## Human's`
    (human-click) or `## Claude's` (agent). "" when the store is empty."""
    return _board(_item_rows(hook_dir))


def _board(rows):
    """board_union's text for these item rows."""
    r, h, a = [], [], []
    for f in rows:
        f = f + [""] * (7 - len(f))
        g = re.sub(r"^.*/", "", f[5])
        if g in ("", "-"):
            g = "global"
        if f[1] == "human-ruling":
            r.append(f"### {g}\n- [ ] {f[6]}")
        elif f[1] == "human-click":
            h.append(f"- [ ] {f[6]}")
        else:
            a.append(f"- [ ] {f[6]}")
    out = []
    for head, cards in (("## Needs ruling", r), ("## Human's", h), ("## Claude's", a)):
        if cards:
            out += [head, *cards, ""]
    return "\n".join(out) + "\n" if out else ""


def _work_item_bin(hook_dir):
    env_hooks = os.environ.get("HOOK_DIR", "")
    for wi in (os.environ.get("WORK_ITEM_BIN", ""), f"{hook_dir}/../bin/work-item",
               env_hooks and f"{env_hooks}/../bin/work-item",
               f"{os.environ.get('HOME', '')}/.claude/bin/work-item"):
        if wi and os.path.isfile(wi):
            return wi
    return None


def _work_item(d, *args, hook_dir=HOOK_DIR):
    """work-item args over the store d: (stdout, None), or ("", the cause)."""
    wi = _work_item_bin(hook_dir)
    if wi is None:
        return "", "work-item not found"
    try:
        p = subprocess.run([sys.executable, wi, *args], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=dict(os.environ, WORK_ITEM_DIR=d))
    except (OSError, subprocess.SubprocessError) as e:
        return "", f"work-item {args[0]} failed: {e}"
    if p.returncode:
        err = p.stderr.decode("utf-8", "replace").rstrip("\n").split("\n")[-1]
        return "", f"work-item {args[0]} failed (exit {p.returncode}): {err}"
    return p.stdout.decode("utf-8", "surrogateescape").rstrip("\n"), None


def _primed(env):
    """The rows in the file $<env> names, or None when there is none to read."""
    try:
        with open(os.environ.get(env) or "", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            return [ln.split("\t") for ln in fh.read().split("\n") if ln]
    except OSError:
        return None


def item_rows(hook_dir=HOOK_DIR):
    """(rows, err): work-item list's rows for the store (`id owner status
    holder updated repo line`, split on tabs). No items/ is ([], None); a
    store that cannot be read is ([], the cause), which a reader that must
    not pass a broken board off as an empty one checks. $ITEM_ROWS_FILE,
    when set, holds rows a caller already listed: a shell tool asking
    several questions pays for one listing, not one each."""
    d = items_dir()
    if not os.path.isdir(d):
        return [], None
    primed = _primed("ITEM_ROWS_FILE")
    if primed is not None:
        return primed, None
    out, err = _work_item(d, "list", hook_dir=hook_dir)
    return [ln.split("\t") for ln in out.split("\n") if ln], err


def _item_rows(hook_dir):
    return item_rows(hook_dir)[0]


def _live_claim_names(names, self8, hook_dir):
    """Another session holds a live claim on an item whose line names the
    card. work-item decides live vs stale; an unclaimed item has no holder."""
    for f in _item_rows(hook_dir):
        if len(f) > 6 and f[3] and f[3] != self8 and any(_names(f[6], t) for t in names):
            return True
    return False


# archivable_reasons -- the reasons a session on this branch is not yet
# archivable, comma-joined; empty when it is. Order: worktree dirty,
# unpushed commits, branch home, session live.
#
# Lives here for the same reason unpushed_state does: metrics-live.py's live
# nag and stop-continuity.py's Stop-hook verdict must never disagree about
# what "archivable" means (dotfiles#149). Before this they didn't even
# agree on what a "home" is -- metrics-live re-checked PR-or-card
# inline and never looked for a pointer issue, the one branch-home-gate.py
# already finds.
#
# branch-home-gate.py lives in hook_dir and is shelled out to, not sourced,
# so its own state (the once-per-session gate) never leaks into this
# read-only check.
#
# Home is checked before session-live, and both only when dirty/unpushed are
# already clean: both can shell out to `gh` (branch-home-gate.py up to five
# 9s calls per mode, and session-live asks for its --card after the home
# check has), so a dirty mid-work tree -- the common
# case, and the one Stop fires on every turn -- never pays that cost.
#
# session live (dotfiles#167): git state alone is how a live session's
# worktree got archived out from under it (PR #162, the scar the languette
# plugin's guard-worktrees names). The signal is the item store's claim: a
# live claim by another session on an item that names the branch's card
# (its URL, or the owner/repo#n it is drawn as). work-item decides live vs
# stale (WORK_ITEM_STALE_SECS). self_sid is the caller's own: its own
# claim is never a reason, or a session could never become archivable by
# watching its own claim. Omit it (a sweep, a human) and every live claim
# on the card counts.
#
# Not this function's job: "not a git repo" (there is no branch here to
# judge) and anything that only becomes true after a push is attempted --
# both are the caller's own facts to add.
def archivable(work_root, work_branch, self_sid="", hook_dir=HOOK_DIR):
    """(reasons, home): archivable_reasons, plus the branch-home-gate.py
    line it read, or None when it never got that far. The Stop hook's
    pickup item wants the same home line and must not pay
    branch-home-gate.py's gh round trip a second time in one Stop."""
    reasons = []
    home = None
    # The state repo's own clone is not a worktree archiving deletes: on a
    # machine that keeps it, its dirt is a note (buffered_state), not a
    # reason. A cloud VM's clone dies with the VM, so there the state repo's
    # dirt is a reason whichever repo the session worked in, named after the
    # work area's own.
    if not is_state_repo(work_root) and dirty_paths(work_root).rstrip("\n"):
        reasons.append("worktree dirty")
    if is_cloud() and state_repo() and dirty_paths(state_repo()).rstrip("\n"):
        reasons.append("state repo dirty")

    ust = unpushed_state(work_root, work_branch)
    if ust == "ahead 0":
        pass
    elif ust.startswith("ahead "):
        reasons.append(f"{ust[len('ahead '):]} commit(s) unpushed")
    elif ust == "unknown":
        reasons.append("could not count unpushed commits")
    elif ust == "never-pushed":
        if work_branch in ("HEAD", ""):
            reasons.append("detached HEAD, no upstream to compare against")
        else:
            reasons.append(f"`{work_branch}` has no upstream (never pushed)")

    if not reasons:
        home = _cap([sys.executable, f"{hook_dir}/branch-home-gate.py", "--check", work_root])
        if home.startswith("home:"):
            pass
        elif home.startswith("unverified:"):
            why = home[len("unverified: "):] if home.startswith("unverified: ") else home
            reasons.append(f"branch home unverified ({why})")
        else:
            reasons.append(f"no PR and no pointer for `{work_branch}`")

    gate = f"{hook_dir}/branch-home-gate.py"
    if not reasons and os.access(gate, os.X_OK):
        card = _cap([sys.executable, gate, "--card", work_root])
        if card.startswith(("pr ", "issue ")):
            url = card.split(" ", 1)[1]
            if _live_claim_names(card_names(url), self_sid[:8], hook_dir):
                reasons.append("session live")

    return ", ".join(reasons), home


def archivable_reasons(work_root, work_branch, self_sid="", hook_dir=HOOK_DIR):
    return archivable(work_root, work_branch, self_sid, hook_dir)[0]


# state_lock / state_unlock -- mkdir atomic test-and-set (no flock: macOS
# has none). meta carries pid+host; a same-host
# dead pid is reclaimed via rename-then-rm. A dir with no meta at all (a
# kill between mkdir and the meta write) has no pid to check; one older
# than STATE_LOCK_STALE_SECS (default 5) is reclaimed regardless. One lock
# at a time: the caller releases it on every exit path.
_held = None


def _meta_field(text, key):
    """awk -F= '$1 == key { print $2 }', as $(...) captures it: every
    matching line's second field."""
    vals = []
    for ln in text.split("\n"):
        f = ln.split("=")
        if f[0] == key:
            vals.append(f[1] if len(f) > 1 else "")
    return "\n".join(vals).rstrip("\n")


def _alive(pid):
    """`kill -0 pid` succeeds: a number naming a process we may signal."""
    if not re.fullmatch(r"[0-9]+", pid):
        return False
    try:
        os.kill(int(pid), 0)
    except (OSError, OverflowError):
        return False  # EPERM included: kill -0 fails on it too
    return True


def state_lock(d):
    """Take the lock directory d; True when held."""
    global _held
    if not d:
        return False
    meta = f"{d}/meta"
    try:
        host = os.uname().nodename
    except OSError:
        host = "unknown"
    try:
        os.mkdir(d)
    except OSError:
        if os.path.isfile(meta):
            try:
                with open(meta, encoding="utf-8", errors="surrogateescape", newline="") as fh:
                    text = fh.read()
            except OSError:
                text = ""
            pid = _meta_field(text, "pid")
            if not (_meta_field(text, "hostname") == host and pid and not _alive(pid)):
                return False
        else:
            try:
                stale = int(os.environ.get("STATE_LOCK_STALE_SECS") or 5)
            except ValueError:
                stale = 5
            cutoff = int(time.time()) - stale
            try:
                if os.stat(d).st_mtime_ns >= cutoff * 1_000_000_000:
                    return False
            except OSError:
                pass  # gone already: the rename below fails
        moved = f"{d}.stale.{os.getpid()}"
        try:
            os.rename(d, moved)
            shutil.rmtree(moved)
            os.mkdir(d)
        except OSError:
            return False
    try:
        with open(meta, "w", encoding="utf-8") as fh:
            fh.write(f"pid={os.getpid()}\nhostname={host}\n")
    except OSError:
        pass
    _held = d
    return True


def state_unlock():
    """Release whatever state_lock holds; a no-op when nothing is held."""
    global _held
    if _held:
        shutil.rmtree(_held, ignore_errors=True)
    _held = None


# The push lock is flock(2) on a file in the clone's git dir (lib/lock.py):
# the kernel drops it when its holder dies, so a killed or rebooted holder
# never leaves it stuck and no reclaim can race.
PUSH_LOCK_NAME = "claude-state-push.lock"


PUSH_LOCK_SECS = 90  # how long an actor waits for the push lock by default
_push_fd = None


def state_push_lock(repo=None):
    """The push lock every actor that runs git in the state repo's clone
    shares: the Stop hook, abandon-branch, session start's freshen,
    scoping-lock, state-push and the agora skill. It lives in the clone's own
    git dir, so one clone has one lock whatever TMPDIR each caller runs under;
    with no state repo here, it falls back to TMPDIR. A caller that already
    holds the clone's path passes it, so the lock and the git it guards name
    one clone."""
    if repo is None:
        repo = state_repo()
    if repo is not None:
        return f"{repo}/.git/{PUSH_LOCK_NAME}"
    return f"{os.environ.get('TMPDIR') or '/tmp'}/{PUSH_LOCK_NAME}"


def push_lock_take(secs=PUSH_LOCK_SECS, repo=None):
    """Take the push lock within secs; True when held. False when this
    process holds it already, as when another process does."""
    global _push_fd
    if _push_fd is not None:
        return False
    try:
        fd = os.open(state_push_lock(repo), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return False
    try:
        import lock  # here, not at the top: what imports this file for anything else never needs it
        held = lock.acquire(fd, max(0, secs))
    except (ImportError, OSError):
        held = False
    if held:
        _push_fd = fd
        try:  # a note for whoever reads the file; the flock is the lock
            os.ftruncate(fd, 0)
            os.write(fd, f"pid={os.getpid()}\nhostname={os.uname().nodename}\n".encode())
        except OSError:
            pass
    else:
        os.close(fd)
    return held


def push_lock_release():
    """Release the push lock this process holds; a no-op when it holds none.
    The file stays: removing it would let a waiter lock an unlinked inode."""
    global _push_fd
    if _push_fd is not None:
        try:
            os.close(_push_fd)
        except OSError:
            pass
    _push_fd = None


@contextlib.contextmanager
def push_lock(secs=PUSH_LOCK_SECS, repo=None):
    """`with push_lock() as held:` -- the push lock for the block, taken
    within secs; held is False when it was not. Released on the way out,
    an exception or sys.exit included."""
    held = push_lock_take(secs, repo)
    try:
        yield held
    finally:
        if held:
            push_lock_release()


PUSH_FAILS_NAME = "claude-state-push-failures.json"


def push_failures(repo):
    """The state pushes that failed in a row, up to the last one, from this
    clone: {"count", "since" (epoch of the first), "why" (the last's reason)};
    None when the last one landed. lib/needs_a_hand.py lists a long run."""
    try:
        with open(f"{repo}/.git/{PUSH_FAILS_NAME}", encoding="utf-8") as f:
            rec = json.load(f)
        return {"count": int(rec["count"]), "since": float(rec["since"]), "why": str(rec["why"])}
    except (OSError, ValueError, TypeError, KeyError):
        return None


def note_push(repo, failed=None):
    """Record how a push of the state clone ended: failed is why it did not
    land, None that it did or that nothing was left to push. In the git dir,
    like the push stamp: another machine's failures are not this one's. Never
    raises: the push matters more than its record."""
    path = f"{repo}/.git/{PUSH_FAILS_NAME}"
    try:
        if failed is None:
            if os.path.exists(path):
                os.remove(path)
            return
        was = push_failures(repo) or {"count": 0, "since": time.time()}
        atomic.write(path, json.dumps({"count": was["count"] + 1, "since": was["since"], "why": failed}) + "\n")
    except OSError:
        pass


@contextlib.contextmanager
def items_lock(repo, secs):
    """`with items_lock(repo, secs) as held:` -- no work item in repo's clone
    is written during the block; held is False when a writer kept it past
    secs. For a git step that replaces files in the clone: git checks a file
    for local changes, then swaps in the new one, and a line appended between
    the two is gone. The lock is flock on the store's directory, which
    bin/work-item holds shared for each write, so the two meet whatever
    TMPDIR each runs under."""
    try:
        fd = os.open(f"{repo}/state/global/items", os.O_RDONLY)
    except OSError:
        yield True  # no store, so no writer
        return
    try:
        import lock
        yield lock.acquire(fd, max(0, secs))
    finally:
        os.close(fd)


def push_locked(command):
    """(exit status, "") of `sh -c command` run under the push lock; 1 when
    the lock is still held after PUSH_LOCK_SECS."""
    with push_lock() as held:
        if not held:
            return 1, "state.py push_locked: the push lock is held\n"
        return subprocess.call(["sh", "-c", command]), ""


_NUM = re.compile(r"[ \t\n]*[-+]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][-+]?[0-9]+)?")


def _awk_num(s):
    """A string as awk reads it as a number: its leading numeric part, or 0."""
    m = _NUM.match(str(s))
    return float(m.group(0)) if m else 0.0


# decision_rate -- "<n> decisions in 1h10 (2.6/h)", or "" when the session
# clock (first prompt to last) is under a minute. Measured, never alarmed
# (one-entry-point §5, 2026-09-30): the two places that call it are the
# session-start brief and the Stop checkpoint, nothing else. No trailing
# newline.
def decision_rate(decisions=0, span=0):
    d, s = _awk_num(decisions), _awk_num(span)
    if s < 60:
        return ""
    m = int(s / 60 + 0.5)
    one = re.fullmatch(r"[ \t\n]*" + _NUM.pattern + r"[ \t\n]*", str(decisions)) and d == 1
    return "%d decision%s in %dh%02d (%.1f/h)" % (d, "" if one else "s", m // 60, m % 60,
                                                   d * 3600 / s)


# The tool calls that change git state: a shell command (Bash
# tool_input.command) or a bare tool name (an MCP tool that writes a repo,
# branch or PR). The line is drawn at "did the repo's history, refs or
# worktree move": `git add`, `fetch`, `clone`, `remote` and the reads are out.
GIT_EVENT_RE = (r"\bgit\s+(commit|push|pull|merge|rebase|cherry-pick|revert|checkout|switch|branch"
                r"|worktree|tag|stash|reset|restore|rm|mv|apply|am)\b|\bgh\s+(pr|release)\b"
                r"|\b(yadm|dotsync)\b|create_pull_request|merge_pull_request|update_pull_request"
                r"|update_pull_request_branch|push_files|create_or_update_file|delete_file"
                r"|create_branch|create_repository|fork_repository")


def _porcelain_paths(text):
    """The paths in `git status --porcelain` lines: a rename's new name, a
    quoted name unquoted."""
    paths = []
    for ln in text.split("\n"):
        if not ln:
            continue
        p = ln[3:]
        if " -> " in p:
            p = p.rsplit(" -> ", 1)[1]
        if len(p) >= 2 and p.startswith('"') and p.endswith('"'):
            p = p[1:-1]
        paths.append(p)
    return paths


# buffered_state -- in the state repo only, what the verdict leaves out.
# First, the uncommitted files under state/. stop-continuity.py has already
# committed this Stop's by the time the readout runs, so what is left was
# written since, or its commit failed; the next Stop commits it. Leaving them
# out of the verdict is right; leaving them unsaid is not: a hand-off or card
# still on disk is worth knowing about. Metrics are counted, everything else
# is named. Then, off the cloud, the files outside state/ (a draft, a README
# edit) the Stop hook's second commit did not take: over 5 MB, refused by the
# clone's pre-commit scan, or written since. Archiving leaves the clone and
# them in place. In the cloud those are the verdict's "state repo dirty"
# instead.
# "" elsewhere, and when nothing is buffered.
def buffered_state(root):
    if not is_state_repo(root):
        return ""
    lines = []
    stray = [] if is_cloud() else _porcelain_paths(dirty_paths(root))
    if stray:
        lines.append(f"→ state repo: {_shown(stray)} outside state/. "
                     "Safe to archive: the clone keeps them. The Stop hook held them back or they came "
                     "after it; the checkpoint names why.")
    text = _git("-C", root, "-c", "core.quotePath=off", "status", "--porcelain",
                "--untracked-files=all", "--", "state/")[1]
    paths = []
    for p in _porcelain_paths(text):
        p = p[len("state/global/"):] if p.startswith("state/global/") else p
        p = p[len("state/"):] if p.startswith("state/") else p
        paths.append(p)
    if paths:
        named = ", ".join(p for p in paths if not p.startswith("metrics/"))
        nm = sum(1 for p in paths if p.startswith("metrics/"))
        if nm:
            named = f"{named + ', ' if named else ''}+ {nm} metrics file{'' if nm == 1 else 's'}"
        lines.insert(0, f"→ buffered in the state repo, not committed yet (the next Stop commits it): {named}")
    return "\n".join(lines)


# verdict_explain -- one line per reason the verdict names: what is at risk,
# then what to do. Matched by pattern, not split on commas: a reason's own
# text can hold one. A reason with no line here is still printed in the
# verdict itself. Given the tree, the dirty line names the files.
_EXPLAIN = (
    (("not a git repo",),
     "→ not a git repo: the session ran outside any repo, so there was no branch to check."),
    (("worktree dirty",), None),
    (("state repo dirty",), None),
    ((" commit(s) unpushed",),
     "→ commits unpushed: they exist on this machine only. Push the branch."),
    (("has no upstream (never pushed)",),
     "→ never pushed: the branch exists on this machine only. Push it with -u."),
    (("detached HEAD",),
     "→ detached HEAD: the commits are on no branch. Check out or create one."),
    (("could not count unpushed commits",),
     "→ git could not compare the branch with its upstream. Run git status there."),
    (("no PR and no pointer",),
     "→ no PR and no pointer: nothing tells a future session this branch exists. Open a PR, or card it."),
    (("branch home unverified",),
     "→ home unverified: gh could not check for a PR or card (network or auth). The next Stop retries."),
    (("session live",),
     "→ session live: another session holds this branch. Closing this chat is safe; archiving the worktree is not."),
    (("state repo not committed", "state-repo commit failed"),
     "→ state not committed: this session's checkpoint and item edits are not saved, even locally. Run git status in the state repo."),
    (("state-repo push failed",),
     "→ state not pushed: this cloud VM's state commit is not on GitHub and dies with the VM."),
    (("did not finish",),
     "→ no verdict this turn: the Stop hook stopped before deciding. The next Stop retries."),
)
_DIRTY_TAIL = "Archive the worktree only after the agent commits them."
_DIRTY_TAIL_CLOUD = ("This cloud VM's clone dies with the VM, and the Stop hook has not committed these "
                     "(held back, or written since): commit these and push them to main, or they are lost.")


def _shown(paths):
    """`N uncommitted file(s) (a, b, c, +M more)`."""
    more = f", +{len(paths) - 3} more" if len(paths) > 3 else ""
    return f"{len(paths)} uncommitted file(s) ({', '.join(paths[:3])}{more})"


def verdict_explain(verdict, root=""):
    """The explanation lines, newline-joined; "" when no reason has one."""
    lines = []
    for needles, line in _EXPLAIN:
        if not any(n in verdict for n in needles):
            continue
        if line is not None:
            lines.append(line)
        elif needles[0] == "state repo dirty":
            paths = _porcelain_paths(dirty_paths(state_repo())) if state_repo() else []
            what = _shown(paths) if paths else "uncommitted files in the state repo"
            lines.append(f"→ state repo dirty: {what}. {_DIRTY_TAIL_CLOUD}")
        else:
            paths = _porcelain_paths(dirty_paths(root)) if root else []
            what = _shown(paths) if paths else "uncommitted files in this worktree"
            lines.append(f"→ worktree dirty: {what}. {_DIRTY_TAIL}")
    return "\n".join(lines)


def _day_count(v):
    return v is None or (isinstance(v, (int, float)) and not isinstance(v, bool))


def _day_load(f):
    """The day store, keeping only what day_decisions can add up; {} when it is
    missing or not a JSON object."""
    try:
        with open(f, encoding="utf-8") as fh:
            day = json.load(fh)
    except (FileNotFoundError, ValueError):
        return {}
    if not isinstance(day, dict):
        return {}
    if not _day_count(day.get("last_prompt")):
        del day["last_prompt"]
    sessions = day.get("sessions")
    day["sessions"] = {k: v for k, v in (sessions.items() if isinstance(sessions, dict) else ())
                       if isinstance(v, dict) and _day_count(v.get("total")) and _day_count(v.get("junk"))}
    return day


# day_decisions -- fold this session's decision counts into the machine-wide
# store beside sitting.json and answer the day's totals as (total, junk).
# Decision load is spent across a day, not per chat (#99); a prompt gap past
# gap seconds anywhere on the machine starts a fresh day. Keyed by session
# id, holding each session's own running counts rather than a delta, so a
# replayed hook cannot double-count. junk rides beside the total, never
# subtracted. A lock held elsewhere skips the write and answers the store as
# it stands. A store that is not a JSON object (a torn write, git conflict
# markers) reads as an empty day, and the next locked write replaces it; a
# wrong-typed value in one is dropped the same way.
def day_decisions(sid, total, junk, now, gap):
    f = f"{state_dir()}/metrics/day-decisions.json"
    os.makedirs(os.path.dirname(f), exist_ok=True)
    if state_lock(f"{f}.lock"):
        try:
            # Read inside the lock: a read before it is the race the lock closes.
            day = _day_load(f)
            if (day.get("last_prompt") or 0) > 0 and now - day["last_prompt"] > gap:
                day = {"day_start": now, "sessions": {}}
            day["last_prompt"] = now
            if day.get("day_start") in (None, False):
                day["day_start"] = now
            day.setdefault("sessions", {})[sid] = {"total": total, "junk": junk}
            atomic.write(f, json.dumps(day, indent=2, ensure_ascii=False) + "\n")
        finally:
            state_unlock()
    sessions = _day_load(f).get("sessions", {}).values()
    return (sum(s.get("total") or 0 for s in sessions),
            sum(s.get("junk") or 0 for s in sessions))


# ------------------------------------------------------------- units of work
# An agent-owned work item, a hand-off among them, is the unit of work; an old
# pickup file reads into the same record. Every view that lists work reads it
# through work_records, so pickup-list, worklist's resume section and /pickup
# cannot disagree about what an item is.
US = "\x1f"


class StoreError(Exception):
    """The work-item store could not be read."""


def is_card_id(word=""):
    """A work item's identifier, of either length (lib/ids.py)."""
    return ids.is_item_id(word)


def work_claims_load(hook_dir=None):
    """Every card claim on record, one `live|stale <sid8> <machine> <age>m
    <url>` line each (claim-stamp.py owns the ledger), then each item's live
    holder with the item's id for <url>. "" when neither has one."""
    hook_dir = hook_dir or os.environ.get("HOOK_DIR") or f"{os.environ.get('HOME', '')}/.claude/hooks"
    claims = ""
    cs = f"{hook_dir}/claim-stamp.py"
    if os.path.isfile(cs):
        claims = _cap([sys.executable, cs, "card-claims"])
    held = "\n".join(f"live\t{f[3]}\t-\t-\t{f[0]}" for f in item_rows()[0] if len(f) > 3 and f[3])
    return "\n".join(x for x in (claims, held) if x)


def _trim(v):
    return re.sub(r"[ \t\r]+$", "", re.sub(r"^[ \t]+", "", v))


def _mshort(m):
    m = m.lower()
    for name in ("fable", "opus", "sonnet", "haiku"):
        if name in m:
            return name
    return "" if m in ("none", "?", "-") else m


def _cfield(b, k):
    """A card field: the value after " <name>:" up to ";", ")", the next
    field or the end."""
    b = " " + b
    p = b.find(f" {k}:")
    if p < 0:
        p = b.find(f"({k}:")
    if p < 0:
        return ""
    v = b[p + len(k) + 2:].lstrip(" \t")
    m = re.search(r"[;)]", v)
    if m:
        v = v[:m.start()]
    m = re.search(r" [a-z][a-z ]*:", v)
    if m:
        v = v[:m.start()]
    return _trim(v)


def _record(kind, title, st, until, claim, model, effort, link, id_, up):
    return US.join((kind, title, st, until, claim, _mshort(model), _trim(effort), link, id_, up))


def _card_record(up, b, held, item=""):
    b = re.sub(r"^[ \t]*(- \[[ xX]\] |- |[0-9]+\. )", "", b, count=1)
    if b.startswith("**"):
        t = b[2:]
        p = t.find("**")
        title = t[:p] if p >= 0 else t
    else:
        title = re.sub(r"\]\([^)]*\)", "", b).replace("[", "")
    link = ""
    m = re.search(r"\]\((https?://[^) ]+|(?:\.\./)*log/[^) ]+)\)", b)
    named = re.search(r"(?:^| )link:[ \t]*<?(?:(https?://[^ )>]+)|([\w.-]+/[\w.-]+)#(\d+))", b)
    if named:  # a hand-off names the link it acts on
        link = named.group(1) or f"https://github.com/{named.group(2)}/issues/{named.group(3)}"
    elif m:
        link = m.group(1)
    else:
        m = re.search(r"https?://[^ )>]+", b)
        if m:
            link = m.group(0)
    id_ = item or link
    claim = held[link] if link in held else held.get(id_, "")
    return _record("card", _trim(title), "taken" if claim else "open", _cfield(b, "until"), claim,
                   _cfield(b, "model"), _cfield(b, "effort"), link, id_, up)


def _pickup_record(path):
    try:
        with open(path, encoding="utf-8", errors="surrogateescape", newline="") as fh:
            lines = fh.read().split("\n")
    except OSError:
        return None
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        return None
    hf, bf, title, body = {}, {}, "", False
    for ln in lines:
        if not body:
            if ln == "---":
                body = True
                continue
            p = ln.find(": ")
            if p >= 0:
                hf.setdefault(ln[:p], _trim(ln[p + 2:]))
            continue
        if not title and re.search(r"[^ \t\r]", ln):
            title = _trim(ln)
            continue
        m = re.match(r"(until|effort|link|model):", ln)
        if m:
            bf.setdefault(m.group(1), _trim(ln[m.end():]))
    id_ = re.sub(r"\.md$", "", path.rsplit("/", 1)[-1])
    link = bf.get("link", "")
    if not link and hf.get("pr", "") != "none":
        link = hf.get("pr", "")
    return _record("pickup", title, hf.get("status") or "open", bf.get("until", ""), "",
                   bf.get("model") or hf.get("model", ""), bf.get("effort", ""), link, id_,
                   hf.get("updated", ""))


def _live_holders(claims):
    held = {}
    for ln in (claims or "").split("\n"):
        c = ln.split("\t")
        if c[0] == "live" and len(c) > 4 and c[4]:
            held.setdefault(c[4], c[1])
    return held


def work_records(paths=(), cards_text=None, claims=None):
    """Units of work, one line each, fields joined by \\037:

        kind title status until claim model effort link id updated

    kind is `pickup` or `card`; an absent field is empty. A pickup item's
    model, effort, until and link come from its hand-off body (the header's
    model stands in only when the body names none). A card's come from its
    own `model:`, `effort:`, `until:` fields and its `link:`, else its first
    link. Its id is its
    item's filename, as claude_cards passes it, never anything the card text
    says; a card given without one has its link for an id. A live claim on
    either makes it `taken`, claim being the holder's short session id.
    cards_text is `<updated>\\t<item id>\\t<card text>` lines (claude_cards'
    output; the id column may be left out), read first. claims is
    work_claims_load's text; when None, $WORK_CLAIMS if set (even empty),
    else read here."""
    if not paths and cards_text is None:
        return ""
    if claims is None:
        claims = os.environ.get("WORK_CLAIMS")
    held = _live_holders(work_claims_load() if claims is None else claims)
    out = []
    for ln in (cards_text or "").split("\n"):
        if ln:
            up, _, b = ln.partition("\t") if "\t" in ln else ("", "", ln)
            item, tab, rest = b.partition("\t")
            if tab and ids.is_item_id(item):
                out.append(_card_record(up, rest, held, item))
            else:
                out.append(_card_record(up, b, held))
    for pth in paths:
        r = _pickup_record(pth)
        if r is not None:
            out.append(r)
    return "".join(r + "\n" for r in out)


def work_record(item, updated=""):
    """One unit of work: a pickup file's path or a card's text, as one line."""
    if os.path.isfile(item):
        return work_records([item])
    return work_records(cards_text=f"{updated}\t{item}")


def item_rows_text():
    """item_rows as work-item printed them; a store that cannot be read
    raises StoreError, never reads as empty."""
    rows, err = item_rows()
    if err:
        raise StoreError(err)
    return "".join("\t".join(r) + "\n" for r in rows)


def done_rows(hook_dir=HOOK_DIR):
    """(rows, err): the rows of every item at `done`, in item_rows' shape:
    the agent finished and logged evidence; only the user's acceptance
    remains. $DONE_ROWS_FILE, when set, holds them already."""
    d = items_dir()
    if not os.path.isdir(d):
        return [], None
    primed = _primed("DONE_ROWS_FILE")
    if primed is not None:
        return primed, None
    rows, err = _all_rows(d, hook_dir)
    return [r for r in rows if len(r) > 2 and r[2] == "done"], err


def _all_rows(d, hook_dir):
    out, err = _work_item(d, "list", "--all", hook_dir=hook_dir)
    return [ln.split("\t") for ln in out.split("\n") if ln], err


def prime_rows(items_file, done_file):
    """One listing of the store, written as the two files $ITEM_ROWS_FILE and
    $DONE_ROWS_FILE name; StoreError when it cannot be read."""
    d = items_dir()
    rows, err = _all_rows(d, HOOK_DIR) if os.path.isdir(d) else ([], None)
    if err:
        raise StoreError(err)
    for path, keep in ((items_file, lambda s: s not in ("done", "closed")), (done_file, lambda s: s == "done")):
        with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
            fh.writelines("\t".join(r) + "\n" for r in rows if keep(r[2] if len(r) > 2 else ""))
    return ""


def done_board(rows=None):
    """The done rows as one more board section, `## Done`."""
    rows = done_rows()[0] if rows is None else rows
    if not rows:
        return ""
    return "## Done\n" + "".join(f"- [ ] {(r + [''] * 7)[6]}\n" for r in rows) + "\n"


def board_card(card_id):
    """The item whose filename is card_id, as a `<section>\\t<group>\\t<folded
    card>` line, the done queue included; None when there is none. Another
    item whose text names that id is not it."""
    if not os.path.isdir(items_dir()):
        return None
    hits, txt, sec, grp = [], "", "", ""

    def flush():
        nonlocal txt
        if txt:
            hits.append(f"{sec}\t{grp}\t{txt}")
        txt = ""

    def own(rows):
        return [r for r in rows if r[0] == card_id]
    for ln in (_board(own(item_rows()[0])) + done_board(own(done_rows()[0]))).split("\n"):
        if ln.startswith("## "):
            flush()
            sec, grp = ln[3:], ""
        elif ln.startswith("### "):
            flush()
            grp = ln[4:]
        elif ln.startswith("#") or not ln.strip(" \t"):
            flush()
        elif re.match(r"(- |[0-9]+\. )", ln):
            flush()
            txt = ln.rstrip(" \t")
        elif txt:
            txt += " " + ln.strip(" \t")
    flush()
    return "\n".join(hits) + "\n" if hits else None


def claude_cards():
    """The pickup candidates: every agent-owned item that is ready or
    claimed, one `<updated>\\t<item id>\\t<card text>` per card, the id from
    the item's filename. A ruling waits for the user and click work is
    theirs; open and blocked items cannot be taken."""
    out = []
    for f in item_rows()[0]:
        f = f + [""] * (7 - len(f))
        if f[1] == "agent" and f[2] in ("ready", "claimed"):
            out.append(f"{f[4]}\t{f[0]}\t{f[6]}\n")
    return "".join(out)


# --- Ruling-card readiness -------------------------------------------------
# A ruling card is ready when its `until:` date has arrived or the PR or
# issue it links is in flight, otherwise waiting. `until:` holds a date, a
# PR/issue link, or an event in words; an event in words waits until a human
# says otherwise. Every date and link in the value is read, and any one of
# them makes the card ready. In flight: a PR in any state, a closed issue,
# or an open issue an open PR closes. No `until:` (a legacy card) is ready,
# and so is a link gh cannot answer for: showing a waiting card costs a
# line, hiding a ready one costs the ruling.
#
# Link state is cached under $XDG_CACHE_HOME/ruling-refs for RULING_REF_TTL
# seconds (900). RULING_REF_CACHE_ONLY=1 never calls gh and takes a stale
# entry over none (worklist --brief). RULING_TODAY overrides today's date.
_UNTIL_END = re.compile(r"[ (;,.*](default|undo|risk|judgment|settle|repos|repo|kind|why you|why this|id):")


def ruling_until(card):
    """The value of a card's `until:` field, or None when it has none."""
    line = next((ln for ln in card.split("\n") if "until:" in ln.lower()), None)
    if line is None:
        return None
    v = line[line.lower().find("until:") + 6:]
    m = _UNTIL_END.search(v.lower())
    if m:
        v = v[:m.start()]
    return re.sub(r"[ \t*.;,]+$", "", re.sub(r"^[ \t*]+", "", v))


_GRAPHQL = """query($owner:String!,$name:String!,$n:Int!){repository(owner:$owner,name:$name){issueOrPullRequest(number:$n){
       __typename ... on PullRequest{state}
       ... on Issue{state closedByPullRequestsReferences(first:10,includeClosedPrs:false){nodes{state}}}}}}"""
_JQ = """
    .data.repository.issueOrPullRequest
    | if . == null then "unknown"
      elif .__typename == "PullRequest" then "pr-" + (.state | ascii_downcase)
      elif .state == "CLOSED" then "issue-closed"
      elif ([.closedByPullRequestsReferences.nodes[] | select(.state == "OPEN")] | length) > 0 then "issue-inflight"
      else "issue-open" end"""
_REF_STATES = ("pr-open", "pr-merged", "pr-closed", "issue-open", "issue-inflight", "issue-closed")


def ruling_ref_state(owner, repo, number):
    """pr-open | pr-merged | pr-closed | issue-open | issue-inflight |
    issue-closed, or unknown when neither the cache nor gh can say."""
    cache_only = os.environ.get("RULING_REF_CACHE_ONLY", "0") == "1"
    home = os.environ.get("HOME", "")
    cdir = f"{os.environ.get('XDG_CACHE_HOME') or home + '/.cache'}/ruling-refs"
    f = f"{cdir}/{owner}_{repo}_{number}"
    now = int(time.time())
    try:
        with open(f, encoding="utf-8") as fh:
            line = fh.read().split("\n")[0]
    except OSError:
        line = ""
    at, _, st = line.partition(" ")
    ttl = int(os.environ.get("RULING_REF_TTL") or 900)
    if line and (cache_only or (at.isdigit() and now - int(at) < ttl)):
        return st
    if cache_only or not shutil.which("gh"):
        return "unknown"
    argv = ["gh", "api", "graphql", "-F", f"owner={owner}", "-F", f"name={repo}", "-F", f"n={number}",
            "-f", f"query={_GRAPHQL}", "--jq", _JQ]
    st = "unknown"
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
        if p.returncode == 0:
            st = p.stdout.decode("utf-8", "replace").rstrip("\n")
    except (OSError, subprocess.SubprocessError):
        pass
    if st not in _REF_STATES:
        return "unknown"
    try:
        os.makedirs(cdir, exist_ok=True)
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(f"{now} {st}\n")
    except OSError:
        pass
    return st


_REF = re.compile(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/(?:pull|issues)/([0-9]+)"
                  r"|([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)#([0-9]+)")


def ruling_readiness(card):
    """`ready` or `waiting` for one `## Needs ruling` card, its continuation
    lines already folded onto one line."""
    v = ruling_until(card)
    if v is None:
        return "ready"
    today = os.environ.get("RULING_TODAY") or time.strftime("%Y-%m-%d")
    for d in re.findall(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v):
        if d <= today:
            return "ready"
    # A bare #n names no repo and reads as words.
    for m in _REF.finditer(v):
        o, r, n = m.group(1, 2, 3) if m.group(1) else m.group(4, 5, 6)
        if ruling_ref_state(o, r, n) != "issue-open":
            return "ready"
    return "waiting"


def rulings_ready():
    """Stdin lines `<group>\\t<card>` out as `<readiness>\\t<group>\\t<card>`:
    ruling_readiness for many cards in one process."""
    return "".join(f"{ruling_readiness(ln.partition(chr(9))[2])}\t{ln}\n"
                   for ln in sys.stdin.read().split("\n") if ln)


# ------------------------------------------------------------- branch facts
def pr_base_refs(root, branch, remote="origin"):
    """Base branch names of the open PRs whose head is branch, one per line.
    "" is "no open PR"; None is "the lookup could not be made at all" (no gh,
    no such remote, gh failed). Different answers: flattening one into the
    other is how a stacked PR gets silently rebased onto main. Policy on
    0/1/many stays with the caller."""
    if not shutil.which("gh"):
        return None
    rc, url = _git("-C", root, "remote", "get-url", remote)
    if rc:
        return None
    try:
        p = subprocess.run(["gh", "pr", "list", "-R", url.rstrip("\n"), "--head", branch, "--state", "open",
                            "--json", "baseRefName", "--jq", ".[].baseRefName"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode:
        return None
    return p.stdout.decode("utf-8", "replace").rstrip("\n")


def default_branch(root, remote="origin"):
    """The remote's default branch, short name, or None when this clone has
    never recorded one. Read-only: it never runs `git remote set-head`."""
    rc, ref = _git("-C", root, "symbolic-ref", "-q", "--short", f"refs/remotes/{remote}/HEAD")
    if rc:
        return None
    ref = ref.rstrip("\n")
    return ref[len(remote) + 1:] if ref.startswith(remote + "/") else ref


def _merges_all_clean(g, rng):
    """True when every merge in rng is what re-merging its parents gives:
    no tree edit lives only in a merge. Octopus or unreadable is not clean."""
    rc, ms = g("rev-list", "--merges", rng)
    if rc:
        return False
    for m in (s for s in ms.split("\n") if s):
        ps = g("rev-parse", f"{m}^@")[1].split()
        rc, t = g("merge-tree", "--write-tree", *ps) if len(ps) == 2 else (1, "")
        if rc or t.split("\n")[0].strip() != g("rev-parse", f"{m}^{{tree}}")[1].strip():
            return False
    return True


LIVENESS = ("dead", "live", "parked", "waiting")
_LIVENESS_RANK = {"dead": 0, "parked": 1, "live": 2, "waiting": 3}


def sessions_dir():
    """This machine's session registry: one <pid>.json per session the
    client started, written by the client, never by us."""
    return os.path.join(os.path.expanduser("~"), ".claude", "sessions")


def _registry(d):
    """Every readable registry entry in d, as dicts; a torn or foreign file
    is skipped, not fatal."""
    rows = []
    try:
        names = os.listdir(d)
    except OSError:
        return rows
    for n in names:
        if not n.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, n), encoding="utf-8") as f:
                e = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(e, dict) and isinstance(e.get("pid"), int) and not isinstance(e["pid"], bool):
            rows.append(e)
    return rows


def _proc_start(pid, proc_root):
    """Field 22 of /proc/<pid>/stat (start time in clock ticks since boot),
    as the string the registry's procStart holds; None when no such pid."""
    try:
        with open(os.path.join(proc_root, str(int(pid)), "stat"), encoding="utf-8") as f:
            st = f.read()
    except (OSError, ValueError):
        return None
    fields = st[st.rfind(")") + 2:].split()  # comm may hold spaces and parens
    return fields[19] if len(fields) > 19 else None


def _ms(e, *keys):
    for k in keys:
        v = e.get(k)
        if isinstance(v, (int, float)):
            return v
    return 0


def _worktree_of(cwd, t):
    """The worktree cwd sits in, as far as it matters for t: the nearest
    ancestor holding a .git entry, so a session in a worktree nested under
    t (t/.claude/worktrees/x) is that worktree's holder, not t's. None when
    cwd is not t or below it."""
    p = os.path.realpath(cwd)
    if p != t and not p.startswith(t.rstrip(os.sep) + os.sep):
        return None
    while p != t and not os.path.exists(os.path.join(p, ".git")):
        p = os.path.dirname(p)
    return p


def _pid_gone(pid):
    """True only when the kernel says no such process (ESRCH); EPERM means it
    exists, and any other doubt is not gone."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return True
    except (OSError, ValueError, OverflowError):
        return False
    return False


def _entry_liveness(e, others, grace, proc_root, now_ms):
    if not os.path.isdir(proc_root):
        # No /proc (macOS): the start time cannot be compared, so only a pid
        # the kernel says is gone reads dead; anything else is not dead.
        if _pid_gone(e["pid"]):
            return "dead"
    elif not e.get("procStart") or _proc_start(e["pid"], proc_root) != str(e["procStart"]):
        return "dead"  # gone, or its pid now names another process
    status = e.get("status")
    if status == "waiting":
        return "waiting"
    if status == "busy":
        return "live"
    since = _ms(e, "statusUpdatedAt", "updatedAt", "startedAt")
    if any(_ms(o, "updatedAt") > since for o in others):
        return "parked"
    if grace > 0 and now_ms - since >= grace * 1000:
        return "parked"
    return "live"


def _ppid(pid, proc_root):
    """Field 4 of /proc/<pid>/stat; 0 when unreadable."""
    try:
        with open(os.path.join(proc_root, str(pid), "stat"), encoding="utf-8") as f:
            st = f.read()
        return int(st[st.rfind(")") + 2:].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


def _unregistered_in(t, rows, proc_root):
    """True when a running process with its cwd in worktree t is neither a
    registry entry's pid nor below one (its shells and tools): those are the
    registry's to judge, so a parked session stays parked. Linux /proc only."""
    pids = proccwd.cwd_pids(proc_root)
    if not pids:
        return False
    reg = {e["pid"] for e in rows}
    for pid, cwd in pids.items():
        if _worktree_of(cwd, t) != t:
            continue
        p, seen = pid, set()
        while p > 1 and p not in reg and p not in seen:
            seen.add(p)
            p = _ppid(p, proc_root)
        if p not in reg:
            return True
    return False


def _most_held(mine, rows, grace, proc_root, now_ms, floor="dead"):
    """The most held verdict among floor and those of the entries in mine,
    each set against the registry's other sessions in rows."""
    held = [floor]
    for e in mine:
        others = [o for o in rows if o.get("pid") != e.get("pid") and o.get("sessionId") != e.get("sessionId")]
        held.append(_entry_liveness(e, others, grace, proc_root, now_ms))
    return max(held, key=_LIVENESS_RANK.get)


def holder_liveness(target, grace=0, registry=None, proc_root="/proc", now=None):
    """dead | live | parked | waiting for the session holding `target`: a
    worktree path (any session whose cwd is it or below it, short of a
    worktree nested inside it) or a session id.

    This function sees only this machine. A worktree path is always local,
    so it is safe to pass. A session id from another machine must not be
    passed: it has no entry here and reads `dead`, which means free. Callers
    holding such an id read the claim stamp instead (item 3).

    - live also: for a worktree target on Linux, a running process whose cwd
      is in the worktree (short of a nested worktree) that is not a registry
      entry's pid or a descendant of one: a sub-agent has no entry. A
      registered session's own processes leave its verdict to the registry.
    - dead: no registry entry (and, for a worktree, no such process in it),
      or its pid is gone from /proc, or the pid's start time is not the entry's
      procStart (the pid was reused). A dead holder is free at once.
    - waiting: alive, status `waiting` (a permission prompt). Never idle and
      never parked, whatever the grace timer: the caller surfaces it to the
      user.
    - live: alive and `busy`; or alive and idle with nothing below making it
      parked.
    - parked: alive and idle, and either another registry entry on this
      machine has an updatedAt newer than the holder's statusUpdatedAt (the
      user has since prompted another session), or the grace timer has run
      out. Parked is free to take over.

    `grace` is seconds, and applies only to an idle holder with no newer
    prompt anywhere: such a holder idle for `grace` seconds or more is
    parked. 0 turns the timer off, so that holder stays live: interactive
    callers pass 0, a headless picker passes 120 to 300. The newer-prompt
    test never waits on the timer. A holder on another machine has no entry
    here and reads dead; this function cannot see it.

    Several entries for one target (a resumed session, two sessions in one
    worktree) give the most held verdict, waiting > live > parked > dead.
    `registry` (default sessions_dir()), `proc_root` and `now` (epoch
    seconds) are for tests."""
    rows = _registry(registry or sessions_dir())
    now_ms = (time.time() if now is None else now) * 1000
    if os.sep in target:
        t = os.path.realpath(target)
        mine = [e for e in rows if isinstance(e.get("cwd"), str) and _worktree_of(e["cwd"], t) == t]
    else:
        mine = [e for e in rows if e.get("sessionId") == target]
    best = "dead"
    if os.sep in target:
        # A running process in the worktree that the registry cannot see (a
        # sub-agent has no file) holds it. The registry, below, only raises this.
        if _unregistered_in(t, rows, proc_root):
            best = "live"
    return _most_held(mine, rows, grace, proc_root, now_ms, best)


def liveness(target, grace="0"):
    """holder_liveness from the command line: the verdict and a newline; a
    grace that is not a number is a usage error (exit 2, cause on stderr)."""
    try:
        g = float(grace)
    except ValueError:
        print("state.py liveness: grace must be a number of seconds, got %r" % grace, file=sys.stderr)
        return (2, "")
    return holder_liveness(target, g) + "\n"


def branch_brief(root, br, registry=None, proc_root="/proc", base=None):
    """(status, text): the facts a session starting on an existing branch
    keeps getting wrong, one per line, ending in exactly one recommended
    command. Read-only: it never fetches, commits or pushes.

    Lines: worktrees, base, ahead, behind, conflicts, unsigned, merges,
    recommend. A fact that cannot be taken is `unknown`, never a guess:
    without a fetch a base ref this machine has never seen is not known, and
    "0 behind" would lie in the direction that loses work. `unsigned` is the
    presence of a `gpgsig` header (what no-unsigned-push tests), not `%G?`,
    which calls every signed commit unverified on a machine with no
    allowed-signers file. The recommendation ladder is ordered by what is
    unrecoverable: hand-resolved merge commits outrank everything (a rebase drops what
    lives only in a hand-resolved merge's tree), then conflicts, then
    signing; a branch merely behind is left to the queue.

    `base` names the base outright, for a caller that already holds the PR
    (sign-commits on a PR briefs a scratch branch no PR names)."""
    def g(*a):
        return _git("-C", root, *a)

    if g("rev-parse", "--verify", "-q", f"refs/heads/{br}")[0]:
        return 1, f"error: no branch {br} in {root}\n"
    out = []
    wts, cur = "", ""
    for ln in g("worktree", "list", "--porcelain")[1].split("\n"):
        if ln.startswith("worktree "):
            cur = ln[9:]
        elif ln == f"branch refs/heads/{br}":
            wts += f"{cur} ({holder_liveness(cur, 0, registry, proc_root)}) "
    out.append(f"worktrees: {wts or 'none'}")

    named, base = base, ""
    bases = named or pr_base_refs(root, br)
    nb = "unknown" if bases is None else str(len([x for x in bases.split("\n") if x]))
    if named:
        base = named
        out.append(f"base: {base} (the PR's)")
    elif nb == "1":
        base = bases
        out.append(f"base: {base} (open PR)")
    elif nb == "0":
        base = default_branch(root) or ""
        out.append(f"base: {base or 'unknown'} (default branch, no open PR)")
    elif nb == "unknown":
        base = default_branch(root) or ""
        out.append(f"base: {base or 'unknown'} (assumed: the open-PR lookup failed, so a stacked base would not show)")
    else:
        out.append(f"base: ambiguous -- {nb} open PRs, bases: {bases.replace(chr(10), ' ')}")

    if not base or g("rev-parse", "--verify", "-q", f"origin/{base}")[0]:
        out += ["ahead: unknown", "behind: unknown", "conflicts: unknown", "unsigned: unknown", "merges: unknown",
                "recommend: no base to compare against here -- `git fetch origin` and re-run, or name the base by hand"]
        return 0, "\n".join(out) + "\n"

    rc, lr = g("rev-list", "--left-right", "--count", f"origin/{base}...{br}")
    m = re.match(r"([0-9]+)\s+([0-9]+)", lr) if rc == 0 else None
    behind, ahead = m.groups() if m else ("unknown", "unknown")
    out += [f"ahead: {ahead}", f"behind: {behind}"]

    # merge-tree: 0 clean, 1 conflicted, anything else (a git too old for
    # --write-tree included) is unknown, never "conflicted".
    rc = g("merge-tree", "--write-tree", f"origin/{base}", br)[0]
    conf = "no" if rc == 0 else "yes" if rc == 1 else "unknown"

    rc, revs = g("rev-list", f"origin/{base}..{br}")
    if rc == 0:
        uns = sum(1 for s in revs.split("\n") if s and not re.search(r"^gpgsig", g("cat-file", "-p", s)[1], re.M))
    else:
        uns = "unknown"
    rc, mg = g("rev-list", "--count", "--merges", f"origin/{base}..{br}")
    mg = mg.strip() if rc == 0 else "unknown"
    out += [f"conflicts: {conf}", f"unsigned: {uns}", f"merges: {mg}"]

    rc, mb = g("merge-base", f"origin/{base}", br)
    mb = mb.strip() if rc == 0 else f"origin/{base}"
    if mg == "unknown":
        rec = f"count the merge commits by hand before touching history -- git could not count them between {br} and origin/{base}"
    elif int(mg) > 0 and conf == "no" and uns not in ("unknown", 0) and _merges_all_clean(g, f"origin/{base}..{br}"):
        # No merge holds a hand-resolution, so linearizing drops nothing; base's commits are skipped.
        cmd = f"git rebase -S --force-rebase {mb}"
        if g("config", "user.signingkey")[0] == 0:
            rec = f"{cmd}   # {mg} clean merge commit(s), nothing hand-resolved; push it with git push --force-with-lease"
        else:
            rec = (f"cannot sign on this machine (no user.signingkey) -- {mg} clean merge commit(s); "
                   f"hand over saying `{cmd}` then `git push --force-with-lease` has to run where the key is")
    elif int(mg) > 0 and uns not in ("unknown", 0):
        # Commits above the last merge replay alone; the merge and its tree stay as they are.
        rc, lm = g("rev-list", "--merges", "--topo-order", "-1", f"origin/{base}..{br}")
        lm = lm.strip() if rc == 0 else ""
        rc, below = g("rev-list", f"origin/{base}..{lm}") if lm else (1, "")
        rc2, above = g("rev-list", "--merges", f"{lm}..{br}") if lm else (1, "x")
        if rc == 0 and rc2 == 0 and not above.strip() and not any(
                s and not re.search(r"^gpgsig", g("cat-file", "-p", s)[1], re.M) for s in below.split("\n")):
            cmd = f"git rebase -S --force-rebase {lm[:12]}"
            if g("config", "user.signingkey")[0] == 0:
                rec = f"{cmd}   # {uns} unsigned commit(s) above the last merge; push it with git push --force-with-lease"
            else:
                rec = (f"cannot sign on this machine (no user.signingkey) -- {uns} unsigned commit(s) above the last merge; "
                       f"hand over saying `{cmd}` then `git push --force-with-lease` has to run where the key is")
        elif (rc == 0 and rc2 == 0 and not above.strip() and uns == 1 and lm == g("rev-parse", br)[1].strip()
              and not re.search(r"^gpgsig", g("cat-file", "-p", lm)[1], re.M)):
            # The one unsigned commit is the merge itself, at the tip: an amend re-signs it, tree and parents intact.
            cmd = "git commit --amend -S --no-edit"
            if g("config", "user.signingkey")[0] == 0:
                rec = f"{cmd}   # the unsigned commit is the merge itself, at the tip; push it with git push --force-with-lease"
            else:
                rec = (f"cannot sign on this machine (no user.signingkey) -- the unsigned commit is the merge itself, at the tip; "
                       f"hand over saying `{cmd}` on {br} then `git push --force-with-lease` has to run where the key is")
        else:
            rec = (f"do not rebase and do not re-sign -- an unsigned commit sits at or below one of the {mg} merge commit(s), "
                   "so the branch cannot be re-signed without losing the merge; hand it over saying so")
    elif int(mg) > 0 and conf != "no":
        rec = (f"do not rebase and do not re-sign -- {mg} merge commit(s) on the branch; `git merge origin/{base}`, "
               "resolve, commit signed, push as a fast-forward")
    elif conf == "yes":
        rec = f"git merge origin/{base}   # conflicts against the base; resolve, commit, and never linearize the branch afterwards"
    elif conf == "unknown":
        rec = f"check the merge by hand before touching history -- git merge-tree could not answer whether {br} conflicts with origin/{base}"
    elif uns == "unknown":
        rec = f"check the signatures by hand before pushing -- git could not list the commits between origin/{base} and {br}"
    elif uns > 0 and g("config", "user.signingkey")[0] == 0:
        rec = (f"git rebase -S --force-rebase {mb}   # {uns} unsigned commit(s); push it with "
               "git push --force-with-lease")
    elif uns > 0:
        rec = (f"cannot sign on this machine (no user.signingkey) -- {uns} unsigned commit(s) will block the PR; "
               f"hand over saying `git rebase -S --force-rebase {mb}` then `git push --force-with-lease` has to run where the key is")
    else:
        rec = (f"nothing on the base -- signed, no conflict; a branch merely behind origin/{base} is left as is, "
               "the queue updates it (fixup contract, pickup skill section 6)")
    out.append(f"recommend: {rec}")
    return 0, "\n".join(out) + "\n"


# The command line, for the shell tools that need an answer from here:
# `state.py <fn> [args]`. To expose another function, add it
# to CLI. A str result is printed, exit 0; None is "no answer" (exit 1); a
# bool is a predicate, no output, exit 0 for True and 1 for False; a tuple is
# (exit status, text). A store that cannot be read exits 3 with the cause on
# stderr. Argument counts are checked against the signature
# before the call, so an error raised inside a function is never mistaken
# for a usage error.
CLI = {f.__name__: f for f in (
    state_repo, state_dir, state_is_repo, state_shard_path, items_dir, board_union, is_card_id,
    work_claims_load, work_record, board_card, claude_cards, done_board, prime_rows,
    ruling_until, ruling_ref_state, ruling_readiness, rulings_ready,
    pr_base_refs, default_branch, branch_brief, push_locked, liveness)}
CLI["item_rows"] = item_rows_text


def done_rows_text():
    """done_rows as work-item printed them; StoreError when unreadable."""
    rows, err = done_rows()
    if err:
        raise StoreError(err)
    return "".join("\t".join(r) + "\n" for r in rows)


CLI["done_rows"] = done_rows_text


def _done_board_cli():
    rows, err = done_rows()
    if err:
        raise StoreError(err)
    return done_board(rows)


CLI["done_board"] = _done_board_cli
CLI["work_records"] = lambda *a: work_records(
    [x for x in a if x != "--cards"], sys.stdin.read() if "--cards" in a else None)


def main(argv):
    if not argv or argv[0] not in CLI:
        print("usage: state.py <%s> [args]" % "|".join(CLI), file=sys.stderr)
        return 2
    fn, args = CLI[argv[0]], argv[1:]
    try:
        inspect.signature(fn).bind(*args)
    except TypeError:
        print("state.py %s: wrong number of arguments" % argv[0], file=sys.stderr)
        return 2
    try:
        out = fn(*args)
    except StoreError as e:
        print(f"BROKEN STORE -- {e}", file=sys.stderr)
        return 3
    if isinstance(out, tuple):  # (exit status, text)
        sys.stdout.write(out[1])
        return out[0]
    if out is None or out is False:
        return 1
    if out is not True:
        sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
