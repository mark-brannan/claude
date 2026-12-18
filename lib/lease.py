"""A lease on origin: one holder per key at a time, for any path in the state
repo (docs/distributed-grind.md §3). Imported, never run; stdlib only.

The lease is one line in a file on origin's branch:

  <holder> <ISO-8601 UTC> [<rest>]

<holder> is a session id and nothing else: machine identifiers are the
user's to add (docs/distributed-grind.md, "Not here"). The time is when the
lease runs from; it lapses <secs> after, and the lapse is the release, so
nothing has to run when it does. <rest> is the caller's: bin/scoping-lock
records the commit its run read.

  take     free or lapsed: taken, and a lapsed one taken over says whose
           it was. Ours and live: kept at its time, so a re-take never
           extends a lease, unless renew=True.
  renew    ours, live or lapsed but not yet taken over: the time is now.
           Anyone else's, or none: lost.
  release  ours: removed. Anyone else's is left in place.
  read     the remote-tracking copy, local, no fetch.
  fresh    origin's tip, after a fetch.

Liveness is the lease alone (docs/distributed-grind.md §5): only the lapse
frees one, never what this machine knows of the holder's session, so no
caller can pass a verdict of its own.

Take, renew and release fetch, read the line on origin's tip, and push one
commit built on that tip from a temporary index. A push that loses the race
is refused and the call decides again on the new tip, so exactly one session
holds a key. No checkout, stash, reset or rebase touches the clone's tree,
branch or stash list: other sessions write there. The tree's copy of the
file arrives with the next ordinary pull.

Every git call runs under lib/state.py's push lock, the one every actor
that runs git in the state clone shares; locked() lets a caller widen the
hold over its own git calls. Origin that cannot be read or written, or a
push lock not taken in time, raises Unreachable: a lease another machine
cannot see is no lease, so a caller fails closed.
"""
import contextlib
import os
import tempfile
import time
from collections import namedtuple

import gitrun
import when

BRANCH = "main"  # the branch every machine reads, unless origin/HEAD names another
TRIES = 3

# One lease line, read: its age in seconds at the read.
Holding = namedtuple("Holding", "holder at rest age")
# What a take, renew or release did. rc 0 done, 1 refused (another holds it,
# or it is not ours); done says which; was is the line found, or None.
Outcome = namedtuple("Outcome", "rc done was")


class Unreachable(Exception):
    """Origin cannot be read or written, or the push lock was not taken."""


_depth = 0


@contextlib.contextmanager
def locked(repo, wait=None):
    """The state clone's push lock for the block, re-entrant within this
    process, so a caller's own git calls and the lease's share one hold.
    wait is seconds to wait for it; None is state.PUSH_LOCK_SECS."""
    global _depth
    if _depth:
        _depth += 1
        try:
            yield
        finally:
            _depth -= 1
        return
    import state
    with state.push_lock(*(() if wait is None else (wait,)), repo=str(repo)) as held:
        if not held:
            raise Unreachable("the state clone's push lock is held; try again once the Stop hook has pushed")
        _depth = 1
        try:
            yield
        finally:
            _depth = 0


def _out(repo, *args):
    return gitrun.out(*args, cwd=str(repo))


def branch(repo):
    head = _out(repo, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD")
    return head.split("/", 1)[1] if head.startswith("origin/") else BRANCH


def tracking(repo):
    return f"refs/remotes/origin/{branch(repo)}"


def line_at(repo, ref, path):
    """The file's text on ref, or None when there is none."""
    r = gitrun.run("show", f"{ref}:{path}", cwd=str(repo))
    return r.stdout if r.returncode == 0 else None


def parse(line, now=None):
    """A Holding for one lease line; an unreadable time reads as the epoch,
    so a line nobody can date reads lapsed."""
    f = (line or "").split(None, 2)
    if not f:
        return Holding("?", "?", "", int(now or time.time()))
    try:
        at = when.unstamp(f[1]) if len(f) > 1 else 0
    except ValueError:
        at = 0
    rest = f[2].strip() if len(f) > 2 else ""
    return Holding(f[0], f[1] if len(f) > 1 else "?", rest, int((now or time.time()) - at))


def lapsed(h, secs):
    """True when the lease is free to take: not renewed for secs."""
    return h.age >= secs


def read(repo, path):
    """The lease as the remote-tracking copy has it, local and with no
    fetch; None when there is none."""
    line = line_at(repo, tracking(repo), path)
    return parse(line) if line is not None else None


def fresh(repo, path, wait=None):
    """The lease as origin's tip has it, after a fetch; None when there is
    none. wait is locked's; raises Unreachable."""
    with locked(repo, wait):
        tip = _fetch_tip(repo)
        if not tip:
            raise Unreachable("origin cannot be read")
        line = line_at(repo, tip, path)
    return parse(line) if line is not None else None


def _fetch_tip(repo):
    """origin's tip after a fetch; None when origin cannot be read. A fetch
    moves only remote-tracking refs, never the tree."""
    if not gitrun.ok("fetch", "-q", "origin", cwd=str(repo), timeout=60):
        return None
    return _out(repo, "rev-parse", "-q", "--verify", f"{tracking(repo)}^{{commit}}") or None


def _commit_on(repo, tip, path, text, message):
    """A commit on tip that writes path (text) or removes it (None), built in
    a temporary index."""
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": os.path.join(d, "index")}
        steps = [("read-tree", tip)]
        if text is None:
            steps.append(("update-index", "--force-remove", "--", str(path)))
        else:
            blob = gitrun.run("hash-object", "-w", "--stdin", cwd=str(repo), input=text)
            if blob.returncode:
                return None
            steps.append(("update-index", "--add", "--cacheinfo", f"100644,{blob.stdout.strip()},{path}"))
        for step in steps:
            if gitrun.run(*step, cwd=str(repo), env=env).returncode:
                return None
        tree = gitrun.run("write-tree", cwd=str(repo), env=env)
    if tree.returncode:
        return None
    return _out(repo, "-c", f"user.name={os.environ.get('GIT_AUTHOR_NAME', 'Claude')}",
                "-c", f"user.email={os.environ.get('GIT_AUTHOR_EMAIL', 'noreply@anthropic.com')}",
                "commit-tree", tree.stdout.strip(), "-p", tip, "-m", message) or None


def publish(repo, path, decide, wait=None):
    """Read path on origin's tip, let decide(line) say what to write, and push
    that one commit as origin's branch. decide returns (outcome, text,
    message): outcome not None stops there with nothing pushed; text None
    removes the file. A push lost to a moved tip decides again on the new
    tip. wait is locked's. Returns decide's outcome, or raises Unreachable."""
    with locked(repo, wait):
        tip = _fetch_tip(repo)
        for _ in range(TRIES):
            if not tip:
                raise Unreachable("origin cannot be read")
            outcome, text, message = decide(line_at(repo, tip, path))
            if outcome.rc != 0 or message is None:
                return outcome
            new = _commit_on(repo, tip, path, text, message)
            if not new:
                raise Unreachable(f"cannot build the commit for {path}")
            if gitrun.ok("push", "-q", "origin", f"{new}:refs/heads/{branch(repo)}", cwd=str(repo), timeout=120):
                gitrun.ok("update-ref", tracking(repo), new, cwd=str(repo))
                return outcome
            moved = _fetch_tip(repo)
            if moved == tip:  # not a race: auth, a hook or the network
                raise Unreachable("origin refused the push")
            tip = moved
        raise Unreachable(f"origin kept moving; {TRIES} tries lost the race")


def _line(holder, at, rest):
    return f"{holder} {at}" + (f" {rest}" if rest else "") + "\n"


def take(repo, path, holder, secs, rest="", renew=False, label="lease"):
    """Take the lease at path for holder. done is taken, taken over (was
    names whose), kept (ours and live, time unchanged), renewed (ours and
    live, renew=True) or retaken (ours, lapsed); rc 1 with done held when
    another holds it live."""
    def decide(line):
        now = when.stamp()
        if line is None:
            return Outcome(0, "taken", None), _line(holder, now, rest), f"{label}: take {path} ({holder[:8]})"
        h = parse(line)
        if h.holder != holder:
            if not lapsed(h, secs):
                return Outcome(1, "held", h), None, None
            return Outcome(0, "taken over", h), _line(holder, now, rest), f"{label}: take over {path} ({holder[:8]})"
        if h.age >= secs:
            return Outcome(0, "retaken", h), _line(holder, now, rest), f"{label}: retake {path} ({holder[:8]})"
        done, at = ("renewed", now) if renew else ("kept", h.at)
        text = _line(holder, at, rest)
        if text == line:  # nothing new to say: nothing to push
            return Outcome(0, done, h), None, None
        return Outcome(0, done, h), text, f"{label}: {'renew' if renew else 'take'} {path} ({holder[:8]})"

    return publish(repo, path, decide)


def renew(repo, path, holder, rest=None, label="lease", wait=None):
    """Renew holder's own lease: the time is now. rc 1 when none is there
    (done free) or another holds it (done lost, was names whose). rest None
    keeps the line's own; wait is publish's."""
    def decide(line):
        if line is None:
            return Outcome(1, "free", None), None, None
        h = parse(line)
        if h.holder != holder:
            return Outcome(1, "lost", h), None, None
        keep = h.rest if rest is None else rest
        return Outcome(0, "renewed", h), _line(holder, when.stamp(), keep), f"{label}: renew {path} ({holder[:8]})"

    return publish(repo, path, decide, wait)


def release(repo, path, holder, label="lease"):
    """Remove holder's own lease. done free when none was there; rc 1 with
    done not ours when another holds it, left in place."""
    def decide(line):
        if line is None:
            return Outcome(0, "free", None), None, None
        h = parse(line)
        if h.holder != holder:
            return Outcome(1, "not ours", h), None, None
        return Outcome(0, "released", h), None, f"{label}: release {path} ({holder[:8]})"

    return publish(repo, path, decide)
