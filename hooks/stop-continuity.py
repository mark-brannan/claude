#!/usr/bin/env python3
"""Stop hook: record the session, then commit and push it. Every time.

This is the load-bearing half of continuity. The standing orders say chats
are ephemeral executors and durable state lives in files -- but a rule that
only fires when someone says "wrap up" loses every session that ends any
other way, which on an ephemeral cloud container is most of them. So this
runs unconditionally on Stop and needs nothing from the conversation.

It writes eight things, all derived from the transcript and from git:
(each <dir>/<id>.* below sits in <dir>/<first two of id>/; lib/state.py
state_shard_path)
  metrics/sessions/<id>.json    cost and shape of the session
  metrics/decisions/<id>.jsonl  each decision pushed to the user, typed by cost
  metrics/friction/<id>.jsonl   each friction event, typed by cost -- see
                                 <state repo>/state/global/log/
                                 2026-08-21-friction-metric-spec.md
  metrics/blocked/<id>.jsonl    each tool call the permission layer refused
  metrics/critical-review/<id>.jsonl  each /critical-review typed, its cost
                                 and outcome, via lib/critical_review.py
  log/auto/<date>-<repo>-<id>.md  a resumable checkpoint the next session reads
  pickup/<start>-<id>.md        this session's pickup item, which /pickup reads
  items/<id>.md                 this session's work item, via stop-item.py
  curia/<id>/digest.md          a floor stamped on any curia digest the
                                 session touched

One file per session, not one shared append-only log: parallel sessions are
normal here, and per-session paths mean two of them never touch the same
file and so never conflict on push.

A port of stop-continuity.sh (dotfiles#517), byte for byte in what it
writes. The transcript is still read by session-metrics.jq, through jq;
everything after that is plain Python, and the shared answers --
archivable, the locks, where state lives -- are lib/state.py's.

Always exits 0. A metrics hook that can fail a session is worse than no
metrics hook. Stdlib only.
"""
import fnmatch
import glob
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

# The whitespace [[:space:]] matches under gawk and GNU grep in a UTF-8
# locale (glibc's iswspace), and the ASCII subset tr's byte-wise class takes.
WS = " \t\n\v\f\r              　"
WS_ASCII = " \t\n\v\f\r"
# The state commit's limit on a file outside state/, and the checkpoint
# section that names what it held back; session-start-continuity.py reads it.
HELD_BACK_BYTES = 5 * 1024 * 1024
HELD_HEADING = "## Held back from the state commit"
# The work-repo salvage pushes to a remote, so a new file shaped like a
# secret stays on disk instead and the note names it. Basename globs, any
# case, then directories whose whole content is secret by convention. The
# shapes are grind's held-back set (agent_decisions.md, #51 and #55).
SECRET_NAMES = (
    ".env", ".env.*", ".envrc", "*.pem", "*.key", "*.p12", "*.pfx", "*.p8", "*.jks",
    "*.keystore", "*.ppk", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".netrc",
    ".npmrc", ".pypirc", ".git-credentials", ".pgpass", ".htpasswd", "credentials",
    "credentials.json", "kubeconfig", "*secret*.json", "service-account*.json", "*.tfvars",
    "terraform.tfstate*",
)
SECRET_DIRS = ("secrets", ".aws")


# ------------------------------------------------------------ jq, by hand
# The transcript's metrics come back from jq as one JSON document; every
# later jq step of the shell hook is done here. Numbers keep the literal
# text jq printed (jq preserves a literal it did not compute on), so a
# re-serialized record is jq -c's byte for byte.
class Num:
    __slots__ = ("text",)

    def __init__(self, text):
        self.text = text


def parse(text):
    return json.loads(text, parse_int=Num, parse_float=Num)


def parse_stream(text):
    """Every JSON value in text, as jq reads a file of them."""
    dec = json.JSONDecoder(parse_int=Num, parse_float=Num)
    vals, i = [], 0
    while True:
        while i < len(text) and text[i] in " \t\n\r":
            i += 1
        if i == len(text):
            return vals
        v, i = dec.raw_decode(text, i)
        vals.append(v)


def jq_c(v):
    """jq -c's rendering of one value."""
    if isinstance(v, Num):
        return v.text
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False).replace("\x7f", "\\u007f")
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, list):
        return "[" + ",".join(jq_c(x) for x in v) + "]"
    return "{" + ",".join(jq_c(k) + ":" + jq_c(x) for k, x in v.items()) + "}"


def jq_pretty(v, ind=0):
    """jq's default (indented) rendering, which jq -r uses for containers."""
    pad = "  " * (ind + 1)
    if isinstance(v, list) and v:
        return "[\n" + ",\n".join(pad + jq_pretty(x, ind + 1) for x in v) + "\n" + "  " * ind + "]"
    if isinstance(v, dict) and v:
        return ("{\n" + ",\n".join(pad + jq_c(k) + ": " + jq_pretty(x, ind + 1) for k, x in v.items())
                + "\n" + "  " * ind + "}")
    return jq_c(v)


def tostr(v):
    """A value interpolated into a jq string, \\(v)."""
    return v if isinstance(v, str) else jq_c(v)


def raw(v):
    """A value as jq -r prints it, less the newline."""
    return v if isinstance(v, str) else jq_pretty(v)


def get(v, *keys):
    for k in keys:
        v = v.get(k) if isinstance(v, dict) else None
    return v


def alt(v, default):
    """v // default"""
    return default if v is None or v is False else v


def each(v):
    """.[]: an array's elements, an object's values; nothing for the rest."""
    if isinstance(v, list):
        return v
    if isinstance(v, dict):
        return list(v.values())
    return []


def jq_add(a, b):
    """a + b for the object cases the hook uses, or None when jq would err."""
    if a is None:
        return b
    if isinstance(a, dict):
        return {**a, **b}
    return None


# ------------------------------------------------------------ shell, by hand
def sub(s):
    """Text as $(...) captures it: NUL bytes dropped, trailing newlines cut."""
    return s.replace("\0", "").rstrip("\n")


def basename(p):
    s = p.rstrip("/")
    if not s:
        return "/" if p else ""
    return s.rsplit("/", 1)[-1]


def records(text):
    """The lines awk and sed read: split on \\n, no empty last one for a
    trailing newline."""
    if text == "":
        return []
    lines = text.split("\n")
    return lines[:-1] if text.endswith("\n") else lines


def prefix_lines(text, pre):
    """sed 's/^/pre/' over text, keeping a missing final newline missing."""
    lines = records(text)
    out = "\n".join(pre + ln for ln in lines)
    return out + "\n" if text.endswith("\n") else out


_AWK_ESC = {"\\": "\\", '"': '"', "/": "/", "a": "\a", "b": "\b", "f": "\f",
            "n": "\n", "r": "\r", "t": "\t", "v": "\v"}


def awk_v(s):
    """A value as gawk's -v assignment sees it, escape sequences processed."""
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c != "\\" or i + 1 == len(s):
            out.append(c)
            i += 1
            continue
        n = s[i + 1]
        if n in _AWK_ESC:
            out.append(_AWK_ESC[n])
            i += 2
        elif n in "01234567":
            m = re.match(r"[0-7]{1,3}", s[i + 1:]).group(0)
            out.append(chr(int(m, 8) & 0xFF))
            i += 1 + len(m)
        elif n == "x" and re.match(r"[0-9A-Fa-f]", s[i + 2:i + 3]):
            m = re.match(r"[0-9A-Fa-f]{1,2}", s[i + 2:]).group(0)
            out.append(chr(int(m, 16)))
            i += 2 + len(m)
        else:
            out.append(n)
            i += 2
    return "".join(out)


def read(path):
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


def write(path, text, mode="w"):
    with open(path, mode, encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(text)


def append(path, text):
    try:
        write(path, text, "a")
    except OSError:
        pass


def rm_f(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def tr_name(s):
    """tr -c 'A-Za-z0-9_-' '_', byte by byte."""
    return "".join(chr(b) if (chr(b).isascii() and (chr(b).isalnum() or chr(b) in "_-")) else "_"
                   for b in s.encode("utf-8", "surrogateescape"))


def tmpdir():
    return os.environ.get("TMPDIR") or "/tmp"


def cap(argv, **kw):
    """$(argv 2>/dev/null): its stdout, byte for byte, as $(...) keeps it."""
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **kw)
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return p.returncode, sub(p.stdout.decode("utf-8", "surrogateescape"))


def quiet(argv, **kw):
    """argv >/dev/null 2>&1; its exit status."""
    try:
        return subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw).returncode
    except (OSError, subprocess.SubprocessError):
        return 127


# The child bounded() is waiting on, if any. It runs in a session of its
# own, so a signal to this hook's group never reaches it: _bye must stop it
# before the push lock comes off, or a `git push` or `git fetch` would
# outlive the lock and race the next Stop's in the same clone.
_child = None
# time.monotonic() past which no bounded() step runs; None, no deadline.
_deadline = None
DEADLINE_MARGIN = 15  # seconds a caller keeps after the deadline, to clean up


def set_deadline(secs):
    """One deadline across every bounded step from here on: each gets what is
    left of secs, never its own full bound, so together they end before the
    caller's cap kills one mid-pull."""
    global _deadline
    _deadline = time.monotonic() + secs


MIN_STEP_SECS = 5  # a git step started with less is killed mid-write: skip it


def left(secs):
    """secs, or what is left before the deadline when that is less."""
    return secs if _deadline is None else min(secs, _deadline - time.monotonic())


def stop_group(p, grace=5, collect=True):
    """TERM p's whole process group, KILL it after grace seconds; its output
    when collect. A signal handler passes collect=False: the communicate()
    it interrupted still owns the pipes, so it only waits."""
    out = b""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, sig)
        except OSError:
            pass
        try:
            if collect:
                out, _ = p.communicate(timeout=grace)
            else:
                p.wait(timeout=grace)
            break
        except subprocess.TimeoutExpired:
            out = b""
    return out


def bounded(argv, secs, capture=False):
    """timeout <secs> argv, as timeout(1) runs it: its own process group,
    signalled whole on expiry, 124 then. (rc, stdout) -- stdout as $(...)
    keeps it, partial on a timeout, when capture."""
    global _child
    want, secs = secs, left(secs)
    if secs < min(want, MIN_STEP_SECS):
        return 124, ""
    try:
        p = subprocess.Popen(argv, stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return 127, ""
    _child = p
    try:
        out, _ = p.communicate(timeout=secs)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        out = stop_group(p)
        rc = 124
    finally:
        _child = None
    return rc, sub((out or b"").decode("utf-8", "surrogateescape"))


def git(*args):
    """git's (returncode, stdout as $(...) keeps it), every byte kept."""
    p = gitrun.exact(*args)
    return p.returncode, sub(p.stdout)


def git_ok(*args):
    return gitrun.run(*args, binary=True).returncode == 0


def git_bounded(secs, *args):
    return bounded(["git", *args], secs)[0]


# ------------------------------------------------- the work's home, the hand-off
# A hand-off given in chat rather than through /handoff: a bare fence in the
# session's last reply, under a line that names it.
HANDOFF_LEAD = re.compile(r"(?i)hand-?off|next[- ](session|sitting)|(new|fresh) session|\bpick[- ]?(it )?up\W*$")
REPLY_TAIL_BYTES = 2 * 1024 * 1024


def inside(path, root):
    p, r = os.path.realpath(path), os.path.realpath(root)
    return p == r or p.startswith(r.rstrip("/") + "/")


def secret_shaped(path):
    """Whether a repo-relative path looks like a credential (SECRET_NAMES)."""
    parts = path.lower().split("/")
    name = parts[-1]
    if any(d in SECRET_DIRS for d in parts[:-1]) or parts[-2:] == [".docker", "config.json"]:
        return True
    if name.startswith("id_") and name.endswith(".pub"):
        return False  # the public half of an ssh key pair; the name globs only
    if name in (".env.example", ".env.sample", ".env.template"):
        return False  # a committed placeholder, not the values
    return any(fnmatch.fnmatchcase(name, pat) for pat in SECRET_NAMES)


def _loads(ln):
    try:
        return json.loads(ln)
    except ValueError:
        return None


def _human_turn(e):
    """True when a user record is something a person sent, not a tool result."""
    content = (e.get("message") or {}).get("content")
    if isinstance(content, str):
        return bool(content.strip())
    return isinstance(content, list) and any(
        isinstance(c, dict) and c.get("type") != "tool_result" for c in content)


def last_reply(tp):
    """The text of the last assistant record that has any in the session's
    last turn, read from the transcript's tail; '' when the turn has none:
    the scan stops at the last human record rather than reading an earlier
    turn's reply."""
    try:
        with open(tp, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - REPLY_TAIL_BYTES))
            data = fh.read()
    except OSError:
        return ""
    for ln in reversed(data.split(b"\n")):
        try:
            e = json.loads(ln) if b'"assistant"' in ln else None
        except ValueError:
            e = None
        if b'"user"' in ln and isinstance(e := _loads(ln), dict) and e.get("type") == "user" \
                and not e.get("isSidechain") and _human_turn(e):
            return ""
        if isinstance(e, dict) and e.get("type") == "assistant" and not e.get("isSidechain"):
            content = (e.get("message") or {}).get("content")
            text = "\n".join(c["text"] for c in content if isinstance(c, dict) and c.get("type") == "text"
                             and isinstance(c.get("text"), str)) if isinstance(content, list) else ""
            if text.strip():
                return text
    return ""


FENCE_MAX = 8000
SECRET_RES = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), "[redacted]"),
    (re.compile(r"(?i)(?P<k>(api|access|auth|oauth|bearer|client|secret|private|refresh|session)[_-]?(key|token|secret)"
                r"|_authtoken|passwo?r?d|passphrase|credential)(?P<s>\s*[:=]\s*)[^\s'\"]{6,}"), r"\g<k>\g<s>[redacted]"),
    (re.compile(r"(?i)\b(?P<b>bearer)\s+[A-Za-z0-9._~+/=-]{16,}"), r"\g<b> [redacted]"),
    (re.compile(r"npm_[A-Za-z0-9]{30,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}"
                r"|sk-[A-Za-z0-9-]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|BEGIN [A-Z ]*PRIVATE KEY"), "[redacted]"),
)


def redact(text):
    """The same secret filter session-metrics.jq's `redact` applies to a prompt."""
    for rx, rep in SECRET_RES:
        text = rx.sub(rep, text)
    return text


def handoff_fence(text):
    """The last bare fence in text whose lead-in line names a hand-off, its
    content dedented; '' when there is none. A fence closes on a bare run of
    backticks at least as long as the one that opened it."""
    found, lead, close, keep, block = "", "", 0, False, []
    for ln in text.split("\n"):
        s = ln.strip()
        if not close:
            m = re.match(r"(`{3,})(.*)", s)
            if m:
                close, block = len(m[1]), []
                keep = not m[2].strip() and bool(HANDOFF_LEAD.search(lead))
            elif s:
                lead = s
        elif re.fullmatch(f"`{{{close},}}", s):
            close, lead = 0, ""
            got = textwrap.dedent("\n".join(block)).strip("\n")
            if keep and got.strip():
                found = redact(got)[:FENCE_MAX]
        else:
            block.append(ln)
    return found


def last_cwd_outside(tp, root):
    """The toplevel of the newest record cwd outside root that is still a
    git work tree; '' when there is none. Git runs in it, so only a folder at
    or under the one the session started in is taken."""
    def cwd_of(ln):
        try:
            e = json.loads(ln) if b'"cwd"' in ln else None
        except ValueError:
            return None
        d = e.get("cwd") if isinstance(e, dict) and not e.get("isSidechain") else None
        return d if isinstance(d, str) else None

    try:
        with open(tp, "rb") as fh:
            start = next((d for d in map(cwd_of, fh) if d), "")
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - REPLY_TAIL_BYTES))
            cwds = [d for d in map(cwd_of, fh.read().split(b"\n")) if d]
    except OSError:
        return ""
    for d in dict.fromkeys(reversed(cwds)):
        if not os.path.isdir(d) or inside(d, root) or not inside(d, start):
            continue
        rc, top = git("-C", d, "rev-parse", "--show-toplevel")
        if rc == 0 and top and not inside(top, root):
            return top
    return ""


# ------------------------------------------------------------ the Stop
class Stop:
    def __init__(self, sid, tp, cwd):
        self.sid, self.tp, self.cwd = sid, tp, cwd
        t = time.time()
        self.now = when.stamp(t)
        self.today = time.strftime("%Y-%m-%d", time.gmtime(t))
        self.verdict = ""
        self.held_noted = False
        self.reasons = None  # archivable's answer, cached across set_verdict calls
        self.home = None     # and the home line it read, for the pickup item
        self.pi_branch_line = "none"
        self.pi_pr = "none"
        self.handoff = ""    # the hand-off a model wrote into the pickup item
        self.until = ""      # and the until: its header carries

    def s(self, *keys, default=""):
        """$(printf '%s' "$metrics" | jq -r '.session.<keys> // <default>')"""
        return sub(raw(alt(get(self.metrics, "session", *keys), default)))

    def run(self):
        sid, cwd = self.sid, self.cwd
        jqprog = f"{HOOK_DIR}/session-metrics.jq"
        if not os.path.isfile(jqprog):
            return

        # Working repo (the one being worked on), distinct from the state repo.
        self.work_root = git("-C", cwd, "rev-parse", "--show-toplevel")[1]
        self.work_repo = basename(self.work_root) if self.work_root else basename(cwd)
        self.work_branch = git("-C", cwd, "rev-parse", "--abbrev-ref", "HEAD")[1]
        work_root, work_repo = self.work_root, self.work_repo

        # Sub-agent transcripts feed cost, tokens and the blocked count (session-metrics.jq).
        subs = sorted(glob.glob(os.path.splitext(self.tp)[0] + "/subagents/**/agent-*.jsonl",
                               recursive=True))
        subargs = []
        if subs:
            with tempfile.NamedTemporaryFile("wb", suffix=".jsonl", delete=False) as tf:
                for f in subs:
                    try:
                        with open(f, "rb") as fh:
                            tf.write(fh.read() + b"\n")
                    except OSError:
                        continue  # vanished or unreadable: skip that file
            subargs = ["--slurpfile", "subs", tf.name]
        rc, out = cap(["jq", "-s", *subargs, "--arg", "sid", sid, "--arg", "repo", work_repo,
                       "--arg", "branch", self.work_branch, "--arg", "cwd", cwd,
                       "--arg", "now", self.now,
                       "--arg", "slug", f"{self.today}-{work_repo}-{sid[:8]}",
                       "-f", jqprog, self.tp])
        if subargs:
            try:
                os.unlink(subargs[2])
            except OSError:
                pass
        if rc != 0 or not out:
            return
        self.metrics = metrics = parse(out)

        self.SD = SD = state.state_dir()
        LIVE = f"{SD}/metrics/live"
        self.SESSF = state.state_shard_path(f"{SD}/metrics/sessions", f"{sid}.json", sid)
        DECF = state.state_shard_path(f"{SD}/metrics/decisions", f"{sid}.jsonl", sid)
        FRICF = state.state_shard_path(f"{SD}/metrics/friction", f"{sid}.jsonl", sid)
        BLKF = state.state_shard_path(f"{SD}/metrics/blocked", f"{sid}.jsonl", sid)
        self.ckpt = ckpt = state.state_shard_path(f"{SD}/log/auto",
                                                  f"{self.today}-{work_repo}-{sid[:8]}.md", sid)
        try:
            for d in (self.SESSF, DECF, FRICF, BLKF, ckpt):
                os.makedirs(os.path.dirname(d), exist_ok=True)
            os.makedirs(LIVE, exist_ok=True)
        except OSError:
            return

        # The per-session lock metrics-live.py's nag read-modify-write also
        # takes (dotfiles#161). main() releases whatever is held on every way
        # out; a failed acquisition degrades to running unlocked rather than
        # skipping the write -- a metrics hook never blocks Stop.

        # Commit count comes from git, never from grepping the transcript for
        # "git commit": a heredoc that writes a script containing that string
        # is indistinguishable from actually running it.
        self.started = started = self.s("started_at")
        ncommits = "0"
        if work_root:
            rc, ncommits = git("-C", work_root, "rev-list", "--count",
                               f"--since={started or '1 day ago'}", "HEAD")
            if rc != 0:  # `|| echo 0`, after whatever git did print
                ncommits = ncommits + "\n0" if ncommits else "0"
        try:
            session = jq_add(get(metrics, "session"), {"commits": parse(ncommits or "0")})
            write(self.SESSF, "" if session is None else jq_c(session) + "\n")
        except (ValueError, OSError):
            try:
                write(self.SESSF, "")
            except OSError:
                pass
        for path, key in ((DECF, "decisions"), (FRICF, "friction"), (BLKF, "blocked")):
            try:
                write(path, "".join(jq_c(x) + "\n" for x in each(get(metrics, key))))
            except OSError:
                pass
        # One row per /critical-review the user typed, to
        # metrics/critical-review/<id>.jsonl; a failure there never costs the rest.
        try:
            import critical_review
            critical_review.record_session(sid, self.tp, cwd)
        except Exception:
            pass

        # The live snapshot has served its purpose; the finished session file
        # supersedes it, so drop it rather than leaving two records of one
        # session. Locked against a concurrent metrics-live.py writing the
        # same path (#161 finding 4); a lock that could not be taken still
        # gets the delete, just unprotected -- deleting nothing is not a safer
        # failure than a stale file.
        state.state_lock(f"{LIVE}/{sid}.lock")
        rm_f(state.state_shard_path(LIVE, f"{sid}.json", sid))
        state.state_unlock()
        try:
            subprocess.run([sys.executable, f"{HOOK_DIR}/metrics-rollup.py"], stderr=subprocess.DEVNULL)
        except OSError:
            pass

        self.checkpoint(LIVE)

        # One pusher at a time. Parallel sessions are the norm, and two
        # concurrent rebase-and-push loops in the same worktree corrupt each
        # other's index. main()'s finally releases it.
        if not state.push_lock_take(left(state.PUSH_LOCK_SECS)):
            return

        self.sc_salvage()
        # After the salvage, not before: the verdict has to describe the tree
        # the salvage leaves behind. It leaves it dirty on purpose -- the work
        # is safe on the wip ref, not landed on the branch -- so "worktree
        # dirty" stays the truth and the session is not archivable until a
        # human lands it.
        self.set_verdict()

        # The session claim stamp on the branch's card (dotfiles#287).
        # Archivable means this session is done with the branch, so the claim
        # comes off; anything else means it is still holding it, so the
        # timestamp is bumped -- which is what makes another machine able to
        # tell a live session from a dead one.
        #
        # Free when this session never claimed anything: both paths read a
        # per-session record under TMPDIR first and return without a network
        # call when there is none, and the refresh is debounced besides. Stop
        # fires on every turn, so that has to stay true.
        cs = f"{HOOK_DIR}/claim-stamp.py"
        if self.work_root and os.access(cs, os.X_OK):
            verb = "release" if self.verdict == "archivable" else "refresh"
            quiet([sys.executable, cs, verb, "-C", self.work_root, sid])

        self.work_home()
        self.pickup_item()
        self.session_item()
        self.curia_digests()
        self.state_repo_commit()

    # ---------------------------------------------------------- checkpoint
    def checkpoint(self, LIVE):
        m, sid, ckpt, work_root = self.metrics, self.sid, self.ckpt, self.work_root
        # The resume block (dotfiles#110) is the one part of this file a
        # *model* writes, and this hook rewrites the whole file on every Stop
        # -- so it has to be lifted out of the old copy and put back, or the
        # next Stop silently eats the hand-off the model was told to write.
        # Everything from the `## Resume` heading to the next `## ` heading is
        # carried verbatim, including the `- consumed:` marker a resuming
        # session appends. Locked (#161 finding 2): metrics-live.py's
        # resume_ckpt() greps this same file, and the truncate below must not
        # land mid-read.
        state.state_lock(f"{LIVE}/{sid}.lock")
        resume_block = ""
        if os.path.isfile(ckpt):
            block, f = [], False
            try:
                old = read(ckpt)
            except OSError:
                old = ""
            for ln in records(old):
                if re.fullmatch("## Resume[" + WS + "]*", ln):
                    f = True
                    block.append(ln)
                    continue
                if f and ln.startswith("## "):
                    break
                if f:
                    block.append(ln)
            resume_block = sub("".join(ln + "\n" for ln in block))

        s = get(m, "session")
        o = [f"# Auto-checkpoint — {self.work_repo} @ `{self.work_branch}`", ""]
        # The verdict is the first thing in the file because it is the one
        # line a reader needs: archivable means archive, no wrap-up. It cannot
        # be computed yet -- the salvage commit and the state-repo push have
        # not happened -- so it starts as a refusal and set_verdict()
        # substitutes it below. A Stop that dies in between leaves this line,
        # which is the truth: nothing was decided.
        o += ["**Verdict:** not archivable: the Stop hook did not finish", "",
              "Machine-written by `stop-continuity.py`; rewritten on every Stop, so",
              "this is the session's current state, not a history. Narrative entries",
              "belong in `log/` proper.", ""]
        if work_root:
            o.append(f"- worktree `{work_root}`")

        def v(*keys, default=None):
            x = get(s, *keys)
            return tostr(x if default is None else alt(x, default))
        gmap = get(s, "blocked", "guards")
        guard_names = (" (" + ", ".join(f"{k} x{tostr(n)}" for k, n in sorted(gmap.items())) + ")"
                       if isinstance(gmap, dict) and gmap else "")
        o += [f"- session `{v('session_id')}` · {v('model', default='?')} · started {v('started_at', default='?')}",
              f"- {v('user_turns')} prompts, {v('assistant_turns')} turns, {v('tool_calls')} tool calls",
              f"- {v('output_tokens')} output tokens, context peak {v('context_peak')}",
              f"- decisions: {v('decisions', 'total')} total ({v('decisions', 'scoping')} scoping, "
              f"{v('decisions', 'inline')} inline, {v('decisions', 'gate')} gate)",
              f"- friction: {v('friction', 'total')} total ({v('friction', 'correction')} correction, "
              f"{v('friction', 'override')} override, {v('friction', 'rebuke')} rebuke, "
              f"{v('friction', 'pushback')} pushback)",
              f"- blocked: {v('blocked', 'total', default=Num('0'))} tool calls refused "
              f"({v('blocked', 'guard', default=Num('0'))} languette guard{guard_names}, "
              f"{v('blocked', 'rule', default=Num('0'))} settings rule or other hook, "
              f"{v('blocked', 'classifier', default=Num('0'))} classifier, "
              f"{v('blocked', 'user', default=Num('0'))} user-declined)"]

        rate = state.decision_rate(self.s("decisions", "total", default=Num("0")),
                                   self.s("prompt_span_seconds", default=Num("0")))
        if rate:
            o.append(f"- decision rate: {rate}")

        if resume_block:
            o += ["", resume_block]

        if work_root:
            o += ["", "## Commits this session", ""]
            c = git("-C", work_root, "log", "--oneline",
                    f"--since={self.started or '1 day ago'}", "-20")[1]
            o.append(prefix_lines(c + "\n", "- ").rstrip("\n") if c else "- none")

            o += ["", "## Uncommitted at Stop", ""]
            u = sub("".join(ln + "\n" for ln in records(state.dirty_paths(work_root))[:40]))
            o.append(f"```\n{u}\n```" if u else "clean")

            up = git("-C", work_root, "rev-list", "--count", "@{u}..HEAD")[1]
            if up and up != "0":
                o += ["", f"**{up} commit(s) not pushed.**"]

        text = "\n".join(o) + "\n"

        # branch-home-gate.py writes one line per outcome to a per-session
        # file under TMPDIR; this is where it becomes durable. The checkpoint
        # is rewritten on every Stop, so the gate cannot append to it directly.
        bh = f"{tmpdir()}/claude-branch-home.{tr_name(sid)}"
        try:
            bh_text = read(bh) if os.path.getsize(bh) > 0 else ""
        except OSError:
            bh_text = ""
        if bh_text:
            text += "\n## Branch home\n\n" + prefix_lines(bh_text, "- ")

        dq = sub("".join(f"- ({tostr(get(d, 'type'))}) {tostr(get(d, 'question'))}\n"
                         for d in each(get(m, "decisions"))))
        if dq:
            text += "\n## Decisions pushed to the user\n\n" + dq + "\n"

        try:
            write(ckpt, text)
        except OSError:
            pass
        state.state_unlock()

    # ------------------------------------------------------------ work repo
    # Salvage whatever the session left uncommitted in the repo it worked on:
    # commit it to this session's own `wip/<session-id>` ref and push that,
    # never the branch the session is working on. Silent when there is
    # nothing to do; every refusal after that is named in the checkpoint so
    # it can carry whatever detail turns out to be useful.
    def sc_note(self, msg):
        append(self.ckpt, f"\n## Stop-commit\n\n{msg}\n")

    # Whether a commit made here should be signed: yes exactly when this
    # machine has a signing key, the same test no-unsigned-push.py uses (`git
    # config user.signingkey`) so the two can never disagree. A commit made
    # unsigned on a machine with a key is what that guard then refuses to
    # push, forcing every other session here to re-sign it; a cloud VM has no
    # key and stays unsigned. The value for `-c commit.gpgsign=`. (The
    # work-repo salvage commit below does not use this: it is fail-closed and
    # forces `true`, keyless or not.)
    @staticmethod
    def sign_if_key(d):
        return "true" if git_ok("-C", d, "config", "user.signingkey") else "false"

    # ------------------------------------------------------------ the verdict
    # set_verdict [extra reason] -- computes the archive verdict (dotfiles#110)
    # and writes it into the checkpoint's placeholder line and into the
    # session's metrics record. Idempotent: it rewrites whatever verdict line
    # is already there, so it can be called again once the state-repo push
    # has been tried.
    #
    # "wrap up" is expensive and was being paid every session, including
    # sessions whose work already had a home. Archivable means archive; wrap
    # up only when the session holds something no issue, PR or card carries.
    # Four conditions, reasons named in this order:
    #   1. the branch has a home -- an open PR, or a pointer card/issue (#108).
    #      branch-home-gate.py --check answers it, so this verdict and that
    #      gate can never disagree about what counts as a home;
    #   2. the worktree is clean;
    #   3. nothing is unpushed;
    #   4. this session's state is committed to the state repo -- locally is
    #      enough on a machine that keeps its clone, and the push batches. A
    #      cloud VM's clone dies with the VM, so there the push must also
    #      succeed. Other sessions' unpushed commits in the same clone are
    #      theirs, never a reason here. Passed in by the caller: not known
    #      until the bottom.
    # "Could not verify" is never a pass, here as in the gate.
    #
    # This is the one verdict. metrics-live.py's 📦 notice runs after this
    # hook (stop-sequence.py) and reads it back from the metrics record,
    # verdict_at included, rather than computing its own (dotfiles#149's
    # second answer).
    def set_verdict(self, extra=""):
        # Cached across calls: nothing about work_root changes between the
        # salvage and the state-repo push below, and the home check costs a
        # `gh` round trip. archivable() is lib/state.py's -- the
        # home/dirty/unpushed check shared with metrics-live.py's live nag, so
        # the two can never disagree about what "archivable" means (#149).
        if self.reasons is None:
            if self.work_root:
                self.reasons, self.home = state.archivable(self.work_root, self.work_branch,
                                                           self.sid, HOOK_DIR)
            else:
                # The label metrics-live.py's notice used before it read this
                # verdict back; "no PR and no pointer for ``" named a branch
                # that isn't there.
                self.reasons = "not a git repo"
        reasons = ", ".join(r for r in (self.reasons, extra) if r)
        self.verdict = f"not archivable: {reasons}" if reasons else "archivable"

        # Substitute rather than append: the line is at a known place and a
        # second verdict line would be a second answer.
        line = awk_v(f"**Verdict:** {self.verdict}")
        try:
            lines = records(read(self.ckpt))
        except OSError:
            lines = None
        if lines is not None:
            for i, ln in enumerate(lines):
                if ln.startswith("**Verdict:** "):
                    lines[i] = line
                    break
            tmpc = f"{self.ckpt}.verdict.{os.getpid()}"
            try:
                write(tmpc, "".join(ln + "\n" for ln in lines))
                os.replace(tmpc, self.ckpt)
            except OSError:
                rm_f(tmpc)

        sf = self.SESSF
        if os.path.isfile(sf):
            tmpj = f"{sf}.{os.getpid()}"
            try:
                add = {"verdict": self.verdict, "verdict_at": int(time.time())}
                vals = [jq_add(x, add) for x in parse_stream(read(sf))]
                if any(x is None for x in vals):
                    raise ValueError("not an object")
                write(tmpj, "".join(jq_c(x) + "\n" for x in vals))
                os.replace(tmpj, sf)
            except (ValueError, OSError):
                rm_f(tmpj)

    def sc_salvage(self):
        work_root, sid = self.work_root, self.sid
        # --- silent exits: the normal case for most sessions -----------------
        # Not inside a git repo at all.
        if not work_root:
            return
        # The state repo is committed by its own section below.
        if work_root == (state.state_repo() or ""):
            return
        # Deliberately switched off.
        if (os.environ.get("CLAUDE_STOP_COMMIT") or "on") == "off":
            return
        # Nothing uncommitted (tracked or untracked).
        if not git("-C", work_root, "status", "--porcelain")[1]:
            return

        # Re-read the branch: the value captured at hook start can be stale by
        # now if anything detached HEAD since (e.g. a hand-run
        # abandon-branch.py), and pushing the name it used to have would put
        # an abandoned branch straight back on the remote.
        self.work_branch = work_branch = git("-C", work_root, "rev-parse", "--abbrev-ref", "HEAD")[1]

        # --- named refusals: something is dirty but we will not touch it -----
        # Policy, 2026-09-22, issue #61: there is
        # no policy table and none is coming. The conservative default lives
        # here, in this public repo, reviewable beside the code it governs;
        # the only inputs from outside are reduce-only (CLAUDE_STOP_COMMIT=off,
        # the CI refusal), so nothing outside this file can grant the hook
        # privilege it does not have. Only the private state repo goes direct
        # to main -- its own code path at the bottom of this script, not a
        # policy entry -- and the fallback for everything else is the
        # `wip/<session>` ref below, never the session's own branch. These
        # refusals fail closed on purpose: the files stay on disk, with the
        # reason in the checkpoint.
        # dotfiles: the worktree is $HOME and only yadm's pre_commit gate may
        # commit there.
        if work_root == os.environ.get("HOME", ""):
            return self.sc_note("refused: checkout is $HOME (yadm gate); not committing")
        # The default branch is never committed to unattended.
        if work_branch in ("main", "master", "HEAD", ""):
            return self.sc_note(f"refused: on `{work_branch}`; uncommitted work left in place")
        # Only a checkout Claude Code created: a .claude/worktrees path or a
        # claude/ branch. A human's checkout on a human branch is not ours to
        # commit into.
        claude_made = "/.claude/worktrees/" in work_root or work_branch.startswith("claude/")
        if not claude_made:
            return self.sc_note(f"refused: `{work_root}` on `{work_branch}` does not look Claude-made")
        # Nowhere to push.
        if not git_ok("-C", work_root, "remote", "get-url", "origin"):
            return self.sc_note("refused: no origin remote")
        # Never from CI. The shared PR reviewer runs Claude Code inside GitHub
        # Actions with this hook seeded from main, on a checkout whose .claude/
        # paths claude-code-action has restored to the base branch's versions,
        # with an app token that can push. Its Stop has nothing to salvage,
        # and what it did salvage were the "wip: session ... at Stop" reverts
        # of dotfiles#196.
        if os.environ.get("GITHUB_ACTIONS") or os.environ.get("CI"):
            return self.sc_note("refused: running under CI (GITHUB_ACTIONS/CI set); a bot's checkout is not a session's work")
        # Never on top of a stale base. If the remote has moved since this
        # checkout last synced (a re-push by hand, another session, anything),
        # the push below would be rejected as non-fast-forward and the note
        # would tell a reader to "push by hand" -- and the obvious hand push
        # of a stale base is a force-push over the newer work. Fetch and
        # check first.
        if (git_bounded(60, "-C", work_root, "fetch", "-q", "origin", work_branch) == 0
                and git_ok("-C", work_root, "rev-parse", "-q", "--verify",
                           f"refs/remotes/origin/{work_branch}")):
            behind = git("-C", work_root, "rev-list", "--count", f"HEAD..origin/{work_branch}")[1]
            if re.fullmatch(r"[ \t]*[0-9]+[ \t]*", behind) and int(behind) > 0:
                return self.sc_note(f"refused: `{work_branch}` is {behind} commit(s) behind "
                                    f"`origin/{work_branch}`; not committing on a stale base")
        # Never a revert of the branch's own work. The tree can be "dirty"
        # because something put the base branch's version of a file back over
        # the branch's -- claude-code-action's restore above, a tool writing
        # from a stale copy -- and committing that publishes a reversion the
        # push cannot detect: it is a fast-forward. So fetch base (a stale
        # tracking ref would compare against content nobody restored) and,
        # for every modified tracked file the branch had changed, refuse if
        # the working copy now matches base byte for byte, naming the files.
        # A session that really wants base's content back commits it by hand.
        base = git("-C", work_root, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD")[1]
        base = base or "origin/main"
        if not git_ok("-C", work_root, "rev-parse", "-q", "--verify", base):
            base = "origin/master"
        git_bounded(60, "-C", work_root, "fetch", "-q", "origin", base[len("origin/"):]
                    if base.startswith("origin/") else base)
        if git_ok("-C", work_root, "rev-parse", "-q", "--verify", base):
            reverted = ""
            for f in git("-C", work_root, "diff", "--name-only", "HEAD", "--", ".")[1].split("\n"):
                if not f:
                    continue
                # The branch changed this file, and the working copy is base's again.
                if git_ok("-C", work_root, "diff", "--quiet", base, "HEAD", "--", f):
                    continue
                if git_ok("-C", work_root, "diff", "--quiet", base, "--", f):
                    reverted += f" {f}"
            if reverted:
                return self.sc_note(f"refused: the working tree puts `{base}`'s version back over this "
                                    f"branch's changes to:{reverted} -- that is a revert, not new work; "
                                    "not committing")

        # dotfiles#280: a worktree checked out before some upstream commit
        # deleted a file still carries that file on disk, untracked, and `git
        # add -A` cannot tell it from real new work. Path history alone
        # doesn't settle it either -- a branch that itself added, deleted and
        # is now legitimately recreating the same path leaves an identical
        # trail. What distinguishes the two is content: only when the
        # untracked file was tracked at some commit in HEAD's own history, is
        # missing from `$base`, *and* the working copy still matches that
        # commit's content byte for byte is it the old leftover rather than
        # new work -- a session's freshly written file essentially never
        # matches old bytes by chance. A shallow checkout can hide the commit
        # that first added a long-lived path, so unshallow first; unable to,
        # refuse rather than guess. Paths are read NUL-delimited so control
        # characters and non-ASCII names survive intact.
        if git_ok("-C", work_root, "rev-parse", "-q", "--verify", base):
            if (git("-C", work_root, "rev-parse", "--is-shallow-repository")[1] == "true"
                    and git_bounded(60, "-C", work_root, "fetch", "-q", "--unshallow", "origin") != 0):
                return self.sc_note("refused: repo is shallow and could not be unshallowed -- can't tell "
                                    "a real stale leftover from new work; not committing")
            stale = ""
            untracked = gitrun.exact("-C", work_root, "ls-files", "-z", "--others",
                                     "--exclude-standard").stdout
            for f in untracked.split("\0"):
                if not f:
                    continue
                ever_tracked = git("-C", work_root, "log", "-1", "--format=%H", "HEAD", "--", f)[1]
                if not ever_tracked:
                    continue
                if git_ok("-C", work_root, "cat-file", "-e", f"{base}:{f}"):
                    continue
                # The last commit to touch the path may be the one that
                # deleted it, so there is no blob there to compare -- fall
                # back to its parent, the last commit where the path actually
                # existed.
                last_live = ever_tracked
                if not git_ok("-C", work_root, "cat-file", "-e", f"{last_live}:{f}"):
                    last_live = f"{last_live}^"
                blob = gitrun.run("-C", work_root, "show", f"{last_live}:{f}", binary=True).stdout
                try:
                    with open(f"{work_root}/{f}", "rb") as fh:
                        if fh.read() != blob:
                            continue
                except OSError:
                    continue
                stale += f" {f}"
            if stale:
                return self.sc_note("refused: untracked path(s) were tracked in this branch's history, are "
                                    f"gone from `{base}` now, and still match their last tracked content -- "
                                    "stale leftovers from before this checkout last synced, not new work; "
                                    f"not committing:{stale}")

        # --- the commit: repo hooks run as configured, signing is required ---
        # `commit.gpgsign=true` rather than the machine's setting: a cloud
        # session has no signing key, so "as configured" meant unsigned, and
        # the salvage commit is how unsigned commits kept reaching open pull
        # requests. Fail closed -- the commit is refused and the files are
        # left for a machine that can sign.
        #
        # The commit is made on the current branch because that is the only
        # way the repo's own hooks and signing config run over it -- and it is
        # moved straight off again, below, before anything is pushed. The
        # branch never keeps it.
        #
        # A file new since HEAD and shaped like a credential (secret_shaped)
        # is unstaged again before the commit, however it came to be staged
        # (untracked, or a session's own `git add`): the wip ref is pushed, and
        # `.gitignore` is the only other filter on `add -A`. It stays on disk,
        # and every note from here on names it; the rest of the salvage goes
        # ahead. A file HEAD already has is in history and salvages as before.
        wip_ref = f"wip/{sid}"
        head_before = git("-C", work_root, "rev-parse", "HEAD")[1]
        if not head_before or not git_ok("-C", work_root, "add", "-A"):
            git_ok("-C", work_root, "reset", "-q")
            return self.sc_note("refused: could not stage the files — files left as they were")
        # Fails closed like the commit: an unread list would hold nothing back.
        staged = gitrun.exact("-C", work_root, "diff", "--cached", "-z", "--name-only",
                              "--no-renames", "--diff-filter=A", "HEAD")
        if staged.returncode != 0:
            git_ok("-C", work_root, "reset", "-q")
            return self.sc_note("refused: could not list the staged files — nothing committed, "
                                "files left as they were")
        held = [f for f in staged.stdout.split("\0") if f and secret_shaped(f)]
        held_tail = ("; held back as secret-shaped, on disk only and never committed: "
                     + ", ".join(f"`{f}`" for f in held)) if held else ""

        def note(msg):
            return self.sc_note(msg + held_tail)

        if held and not git_ok("--literal-pathspecs", "-C", work_root, "reset", "-q", "--", *held):
            git_ok("-C", work_root, "reset", "-q")
            return note("refused: could not unstage the secret-shaped files — nothing committed, "
                        "files left as they were")
        if git_ok("-C", work_root, "diff", "--cached", "--quiet"):
            return note("nothing salvaged: every uncommitted file is secret-shaped" if held
                        else "nothing salvaged: `git add -A` staged nothing")
        if git_bounded(30, "-C", work_root, "-c", "commit.gpgsign=true", "commit", "-q",
                       "-m", f"wip: session {sid[:8]} at Stop ({self.today})",
                       "-m", "Co-Authored-By: Claude <noreply@anthropic.com>") != 0:
            git_ok("-C", work_root, "reset", "-q")
            return note("refused: commit failed (hook or signing) — files left as they were")

        # --- and off the branch again: the destination is this session's wip ref
        # dotfiles#285, and the #61 ruling behind it. The session's branch is
        # the head of an open PR; a machine commit pushed there is what #177,
        # #196 and #280 have in common, and no reader can tell it from work a
        # human meant to publish. So the commit lands on
        # `refs/heads/wip/<session-id>` -- a ref no PR points at, named for
        # the one session that writes it -- and the branch is put back where
        # it was with a mixed reset, which leaves the files in the working
        # tree exactly as the session left them. Salvage, not publication:
        # the next session picks the ref up from the checkpoint.
        salvaged = git("-C", work_root, "rev-parse", "HEAD")[1]
        wrote_ref = git_ok("-C", work_root, "update-ref", f"refs/heads/{wip_ref}", salvaged)
        # Unconditional, and before the ref write is judged: whatever else
        # happened, the work branch must not be left carrying the commit.
        if not git_ok("-C", work_root, "reset", "-q", head_before):
            return note(f"committed `{salvaged or '?'}` but could not put `{work_branch}` back at "
                        f"`{head_before}` — that commit is sitting on the branch; move or drop it "
                        "before pushing")
        if not wrote_ref:
            return note(f"refused: could not write `refs/heads/{wip_ref}` — nothing committed, "
                        "files left as they were")

        # --force, and only ever this ref: `wip/<session-id>` has exactly one
        # writer, and each Stop's snapshot is a sibling of the last (same
        # parent, supersetting content), so a fast-forward push would fail
        # from the second Stop of every session onwards.
        if git_bounded(120, "-C", work_root, "push", "-q", "--force", "origin", "--",
                       f"refs/heads/{wip_ref}:refs/heads/{wip_ref}") == 0:
            note(f"salvaged to `{wip_ref}` and pushed it (`{salvaged}`); `{work_branch}` is "
                 "untouched and the files are still in the working tree")
        else:
            note(f"salvaged to `{wip_ref}` (`{salvaged}`) but the push failed — the commit is "
                 f"local only; `{work_branch}` is untouched")

    # ------------------------------------------------------- the work's home
    # The repo the pickup item and the session's item name: a session that
    # ends in the state repo, having worked elsewhere, is recorded where it
    # last worked.
    def work_home(self):
        self.pick_root, self.pick_repo, self.pick_branch = self.work_root, self.work_repo, self.work_branch
        SR = state.state_repo()
        if self.work_root and SR and inside(self.work_root, SR):
            top = last_cwd_outside(self.tp, SR)
            if top:
                self.pick_root, self.pick_repo = top, basename(top)
                self.pick_branch = git("-C", top, "rev-parse", "--abbrev-ref", "HEAD")[1]

    # ------------------------------------------------------- the pickup item
    # One item per session in pickup/, which /pickup reads in place of the
    # old checkpoint resume block (dotfiles#110). The resume block depended
    # on a model remembering to write it, and a session that ends any other
    # way -- context ceiling, a closed laptop, a reaped container -- hands
    # off to nobody. This needs nothing from the model: status, branch
    # state, PR, model and the first line of the last user prompt are all
    # machine facts, and `pickup-list` shows them newest first. The body is
    # the hand-off a model may write over the hook's default (the prompt
    # line); on later Stops the hook only replaces a body that still reads
    # exactly as it last set it, so an edited body survives every rewrite and
    # the model never has to flag that it edited.
    #
    # The id is the session's start minute plus its short id, so every Stop
    # of a session finds the same file and two sessions never share one.
    # `pr:` is looked up only while empty and only once the branch is on
    # origin (a PR cannot exist before that), and a miss is cached ten
    # minutes so a pushed branch with no PR does not pay a gh call every turn.
    def pickup_item(self):
        sid, work_root, SR = self.sid, self.pick_root, state.state_repo()
        d = f"{self.SD}/pickup"
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            return
        start = self.s("started_at") or self.now
        stamp = re.sub(r"^([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}):([0-9]{2}).*", r"\1T\2-\3",
                       start, flags=re.M)
        f = f"{d}/{sub(stamp)}-{sid[:8]}.md"
        prompt = self.s("last_prompt")

        old_prompt = old_body = old_status = old_pr = old_until = old_updated = ""
        if os.path.isfile(f):
            try:
                lines = records(read(f))
            except OSError:
                lines = []

            def first(key):
                return next((ln[len(key):] for ln in lines if ln.startswith(key)), "")
            old_prompt, old_status, old_pr = first("prompt: "), first("status: "), first("pr: ")
            old_updated = first("updated: ")
            # Header only: a hand-off body may well hold a line starting "until: ".
            for ln in lines:
                if ln == "---":
                    break
                if ln.startswith("until: "):
                    old_until = ln[len("until: "):]
                    break
            if "---" in lines:
                old_body = sub("".join(ln + "\n" for ln in lines[lines.index("---") + 1:]))

        # What the last Stop wrote, kept beside the item: whether the item is
        # still as the hook left it, and whether its taken status is the
        # hook's own mark (below) rather than a session's take.
        last = f"{tmpdir()}/claude-pickup-last.{tr_name(sid)}"
        try:
            was = json.loads(read(last))
            was = was if isinstance(was, dict) else {}
        except (OSError, ValueError):
            was = {}
        untouched = bool(old_updated) and was.get("updated") == old_updated
        stood = untouched and str(was.get("body", "")).strip() == old_body.strip()
        worked = old_status == "taken" and untouched and was.get("worked") is True

        # A hand-off the last reply gave as a fence is the body while the body
        # is still the hook's own write: the prompt, or the fence it last took.
        took = f"{tmpdir()}/claude-pickup-fence.{tr_name(sid)}"
        live = old_status != "taken" or worked
        try:
            mine = live and old_body.strip() and read(took).strip() == old_body.strip()
        except OSError:
            mine = False
        body = old_body
        if not body.translate({ord(c): None for c in WS_ASCII}) or body == old_prompt or mine:
            body = prompt
        fence = handoff_fence(last_reply(self.tp)) if live and body == prompt else ""
        if fence:
            body = fence
            try:
                write(took, fence)
            except OSError:
                pass
        status = old_status
        # A new prompt reopens a session's item: the last thing talked about
        # is what the next session picks up, whatever the item said before.
        # A taken hand-off stays taken: its next session already runs, and the
        # turn that launched it is itself a new prompt.
        handed_off = old_status == "taken" and old_body.strip() != old_prompt.strip()
        if not status or (prompt != old_prompt and not handed_off):
            status = "open"
        # A hand-off written over one the hook marked taken (below) is a new
        # one, and opens the item again.
        if worked and body.strip() != str(was.get("body", "")).strip():
            status, worked = "open", False
        # A session states that work continues by writing a hand-off over the
        # hook's default body (the handoff skill); the session's item reads it
        # (requirements section 14).
        self.handoff = body if status in ("open", "taken") and body.strip() != prompt.strip() else ""

        self.pi_pr = old_pr or "none"
        if work_root:
            ust = state.unpushed_state(work_root, self.pick_branch)
            if ust.startswith("ahead "):
                ust_desc = f"{ust[len('ahead '):]} ahead"
            else:
                ust_desc = {"never-pushed": "never pushed", "safe": "nothing ahead"}.get(ust, "ahead unknown")
            dirty = "dirty" if state.dirty_paths(work_root).rstrip("\n") else "clean"
            self.pi_branch_line = f"{self.pick_repo} {self.pick_branch} ({ust_desc}, {dirty})"
            miss = f"{tmpdir()}/claude-pickup-pr-miss.{tr_name(sid)}"
            gate = f"{HOOK_DIR}/branch-home-gate.py"
            try:
                fresh_miss = time.time() - os.stat(miss).st_mtime < 600
            except OSError:
                fresh_miss = False
            if self.pi_pr == "none" and ust == "ahead 0" and os.access(gate, os.X_OK) and not fresh_miss:
                # The verdict's own home check (archivable, lib/state.py) kept
                # its line; reuse it rather than paying the gh round trip
                # twice in one Stop.
                home = (self.home if work_root == self.work_root else "") \
                    or cap([sys.executable, gate, "--check", work_root])[1]
                if home.startswith("home: https://"):
                    found = []
                    for ln in home.split("\n"):
                        mt = re.match(r"https://[^ ]+", ln[len("home: "):] if ln.startswith("home: ") else ln)
                        if mt:
                            found.append(mt.group(0))
                    self.pi_pr = "\n".join(found)
                else:
                    try:
                        write(miss, "")
                    except OSError:
                        pass
                self.pi_pr = self.pi_pr or "none"

        # A session that does its own hand-off's work takes the item, or a
        # second session picks the same work up (card 179093046079e60170):
        # the hand-off stood unchanged since the last Stop, and since then
        # this checkout committed under its link. After the PR lookup, so a
        # link to the branch's PR is known as this branch's.
        if status == "open" and stood and body == old_body and body.strip() != prompt.strip() \
                and self.committed_under(body, old_updated):
            status, worked = "taken", True
            append(self.ckpt, "\n## Pickup item\n\ntaken: this session committed under its own hand-off's link\n")

        # From the state repo's root, so the path resolves in it as written.
        base = (SR or self.SD).rstrip("/") + "/"
        where = self.ckpt[len(base):] if self.ckpt.startswith(base) else self.ckpt
        text = (f"status: {status}\nupdated: {self.now}\nsession: {sid}\nmodel: {self.s('model', default='?')}\n"
                f"branch: {self.pi_branch_line}\npr: {self.pi_pr}\nwhere: {where}\n")
        # until: is written by a model or the user (a date, an event or a
        # PR/issue link); the hook only carries it across rewrites, and writes
        # no empty line for an item that has none.
        if old_until:
            text += f"until: {old_until}\n"
        self.until = old_until
        text += f"prompt: {prompt}\n---\n{body}\n"
        tmp = f"{f}.{os.getpid()}"
        try:
            write(tmp, text)
            os.replace(tmp, f)
        except OSError:
            rm_f(tmp)
            return
        try:
            write(last, json.dumps({"updated": self.now, "body": body, "worked": worked and status == "taken"}))
        except OSError:
            pass

    # The hand-off's link names work in this checkout -- its PR, its branch,
    # or a path in it -- and since `since` (the last Stop's stamp) this
    # checkout made a commit under it, still on the branch. Commits are read
    # from HEAD's reflog, so a pull, a fetch or a fast-forward brings in
    # nobody's commits as this session's. A link that names nothing here, or anything this hook
    # cannot read, is no commit: the item stays open.
    def committed_under(self, body, since):
        root, branch = self.pick_root, self.pick_branch
        SR = state.state_repo()
        if not root or not branch or branch == "HEAD" or (SR and inside(root, SR)):
            return False
        try:
            t0 = when.unstamp(since)
        except ValueError:
            return False
        link = next((m.group(1) for m in (re.match(r"link:[ \t]*(\S+)", ln) for ln in body.split("\n")) if m), "")
        scope = self.link_scope(link.strip("<>"), root, branch)
        if scope is None:
            return False
        rc, out = git("-C", root, "reflog", "show", "-n", "200", "--date=unix", "--format=%H%x09%gd%x09%gs", "HEAD")
        if rc != 0:
            return False
        for ln in out.split("\n"):
            sha, _, rest = ln.partition("\t")
            stamp, _, subject = rest.partition("\t")
            m = re.search(r"@\{([0-9]+)\}$", stamp)
            if not m or int(m.group(1)) <= t0:
                break
            # A merge, even one resolved by hand and committed (`commit
            # (merge)`), brings the base in rather than doing the hand-off; a
            # commit on another branch, or one amended away, is not this
            # branch's work.
            if not subject.startswith("commit") or subject.startswith("commit (merge)") \
                    or not git_ok("-C", root, "merge-base", "--is-ancestor", sha, "HEAD"):
                continue
            if not scope:
                return True
            rc, files = git("-C", root, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha,
                            "--", scope)
            if rc == 0 and files.strip():
                return True
        return False

    def link_scope(self, link, root, branch):
        """The path in root a hand-off's link names ('' for the whole branch),
        or None when it names no work in this checkout."""
        if not link:
            return None
        pr = re.match(r"https://github\.com/([^/]+/[^/]+)/pull/([0-9]+)", link)
        for u in self.pi_pr.split("\n"):
            mine = re.match(r"https://github\.com/([^/]+/[^/]+)/pull/([0-9]+)$", u.strip())
            if mine and (link == f"{mine.group(1)}#{mine.group(2)}"
                         or (pr and (pr.group(1).lower(), pr.group(2)) == (mine.group(1).lower(), mine.group(2)))):
                return ""
        if link == branch:
            return ""
        # A path, absolute or relative to the checkout's top: anything that is not a URL or an owner/repo#n.
        if link.startswith("/") or not re.match(r"[A-Za-z][A-Za-z0-9+.-]*:|[^/#]+/[^/#]+#[0-9]+$", link):
            p, r = os.path.realpath(os.path.join(root, link)), os.path.realpath(root)
            return "" if p == r else (p[len(r) + 1:] if p.startswith(r + "/") else None)
        m = re.match(r"https://github\.com/([^/]+/[^/]+)/(?:tree|blob)/([^?#]+)", link)
        url = git("-C", root, "config", "--get", "remote.origin.url")[1]
        slug = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?/?$", url)
        if not m or not slug or m.group(1).lower() != slug.group(1).lower():
            return None
        rest = urllib.parse.unquote(m.group(2)).rstrip("/")
        if rest == branch:
            return ""
        if rest.startswith(branch + "/"):
            return rest[len(branch) + 1:]
        # Another ref: only a path in it names work this branch can do.
        return rest.partition("/")[2] or None

    # ------------------------------------------------------- the session's item
    # The session's record as one work item in items/ (requirements section
    # 14): written onto the item it claimed, or its PR's one item, or minted
    # once the session states that work continues; a session with neither
    # gets no item. Before the state commit below, so this Stop commits it. The deciding is
    # stop-item.py's; every write goes through bin/work-item. It fails open:
    # its one outcome line, or why it did not run, goes in the checkpoint,
    # and the pickup item above stands either way.
    # --name=value, not --name value: a prompt of one dash-led word ("-h")
    # would otherwise be read as a flag, and argparse refuses the whole call.
    def session_item(self):
        si_out = bounded(["python3", f"{HOOK_DIR}/stop-item.py", f"--session={self.sid}",
                          f"--items={self.SD}/items", f"--pr={self.pi_pr}", f"--checkpoint={self.ckpt}",
                          f"--work-root={self.pick_root}", f"--repo={self.pick_repo}",
                          f"--prompt={self.s('last_prompt')}",
                          f"--model={self.s('model')}", f"--handoff={self.handoff}",
                          f"--until={self.until}"], 60, capture=True)[1]
        append(self.ckpt, f"\n## Session item\n\n{si_out or 'failed: stop-item.py did not run'}\n")

    # ------------------------------------------------------- curia digests
    # A session that touched a curia -- a state/global/curia/<id> path, a
    # `/curia <id>` or `confer <id>` in the transcript -- leaves the machine
    # floor on that curia's digest.md, so a sitting that dies any way at all
    # still hands off. One write per Stop, under the pickup item's
    # body-ownership protocol: a floor block at the end of the file (last
    # touched, branch, PR), hook-owned by its markers, model text above it
    # untouched. The user's words are not written here: curia-roll.py
    # appends them to the curia's roll.md, and digest.md refers to them by
    # stamp.
    def curia_floor(self, t, model):
        tmp = f"{t}.{os.getpid()}"
        try:
            lines, drop = [], False
            for ln in records(read(t)):
                if ln.startswith("<!-- floor"):
                    drop = True
                    continue
                if ln == "<!-- /floor -->":
                    drop = False
                    continue
                if not drop:
                    lines.append(ln)
            while lines and not lines[-1].strip(WS):
                lines.pop()
            out = "".join(ln + "\n" for ln in lines) + ("\n" if lines else "")
            out += ("<!-- floor: stop-continuity.py; text above survives, this block does not -->\n"
                    f"- last touched: {awk_v(self.now)} · session {awk_v(self.sid[:8])} · {awk_v(model)}\n"
                    f"- branch: {awk_v(self.pi_branch_line)} · pr: {awk_v(self.pi_pr)}\n"
                    "<!-- /floor -->\n")
            write(tmp, out)
            os.replace(tmp, t)
        except OSError:
            rm_f(tmp)

    def curia_digests(self):
        model = self.s("model", default="?")
        refs = sub("".join(raw(x) + "\n" for x in each(get(self.metrics, "session", "curia_refs"))
                           if x is not None and x is not False))
        for ref in re.split(r"[ \t\n]+", refs):
            if not ref:
                continue
            thread = f"{self.SD}/curia/{ref}/digest.md"
            # thread.md is the name before digest.md; read it until every
            # curia is moved. roll.md is the words log, written only by its
            # hook: never touched here.
            if not os.path.isfile(thread):
                thread = f"{self.SD}/curia/{ref}/thread.md"
            if not os.path.isfile(thread):
                continue
            self.curia_floor(thread, model)

    # ------------------------------------------------------------ state repo
    def commit(self, msg):
        return git_bounded(30, "-c", f"user.name={os.environ.get('GIT_AUTHOR_NAME') or 'Claude'}",
                           "-c", f"user.email={os.environ.get('GIT_AUTHOR_EMAIL') or 'noreply@anthropic.com'}",
                           "-c", f"commit.gpgsign={self.sign_if_key('.')}",
                           "commit", "-q", "-m", msg)

    @staticmethod
    def stage(paths, *verb):
        """git <verb> over paths, literally, fed NUL-separated on stdin; one at
        a time when the batch fails, as it does over a path gone since."""
        def run(ps):
            return gitrun.run("--literal-pathspecs", *verb, "--pathspec-from-file=-", "--pathspec-file-nul",
                              input=b"\0".join(x.encode("utf-8", "surrogateescape") for x in ps),
                              binary=True).returncode == 0
        if paths and not run(paths):
            for x in paths:
                run([x])

    @staticmethod
    def other_paths():
        """(paths, over 5 MB): every changed, deleted or untracked path outside
        state/, .gitignore respected, split by size. A nested repo is left out:
        git would add it as an embedded gitlink."""
        p = gitrun.run("ls-files", "-z", "--modified", "--deleted", "--others", "--exclude-standard",
                       "--", ".", ":(exclude)state/", binary=True)
        files, big = [], []
        for x in sorted({x.decode("utf-8", "surrogateescape")
                         for x in (p.stdout if p.returncode == 0 else b"").split(b"\0") if x}):
            if x.endswith("/"):
                continue
            try:
                large = os.lstat(x).st_size > HELD_BACK_BYTES
            except OSError:
                large = False  # a deletion
            (big if large else files).append(x)
        return files, big

    @staticmethod
    def has_gate():
        """True when this clone declares a pre-commit hook that refuses a
        finding (`git config stopContinuity.preCommitGate true`) and that hook
        is there to run. Nothing in a hook's file says whether it can refuse,
        so the clone says it."""
        if gitrun.run("config", "--bool", "stopContinuity.preCommitGate").stdout.strip() != "true":
            return False
        p = gitrun.run("rev-parse", "--git-path", "hooks/pre-commit")
        hook = p.stdout.strip() if p.returncode == 0 else ""
        return bool(hook) and os.access(hook, os.X_OK)

    def note_held(self, SR, rows):
        """Name each held-back path in the checkpoint, with the clone that
        holds it: the next session there reads it (session-start-continuity.py)."""
        if not rows:
            return
        head = "" if self.held_noted else (f"\n{HELD_HEADING}\n\nClone: `{socket.gethostname()}:{SR}`\n\n")
        self.held_noted = True
        append(self.ckpt, head + "".join(f"- `{x}` — {why}\n" for x, why in rows))

    # The verdict was set before the second commit. In the cloud, where the
    # state repo's dirt outside state/ is a reason, the reason goes once that
    # commit took all of it, so a clean clone is not called dirty. Were it
    # the only reason, archivable() stopped before the home check, so the
    # verdict is recomputed instead; any error there errs toward "not
    # archivable". The checkpoint's copy rides the next Stop's commit.
    def drop_state_dirt(self):
        if not re.search(r"(^|, )state repo dirty(, |$)", self.reasons or ""):
            return
        if state.dirty_paths(state.state_repo()).rstrip("\n"):
            return
        self.reasons = re.sub(r"(^|, )state repo dirty(?=, |$)", "", self.reasons).lstrip(", ") or None
        self.set_verdict()

    def note_behind(self):
        """Say so when the push landed but the clone could not catch up to it:
        a local change in a file origin also changed blocks the fast-forward,
        and every later push merges from behind while the tree never gets
        other machines' state. The checkpoint and the verdict are what a
        person reads; stderr goes nowhere under stop-sequence."""
        p = gitrun.exact("rev-list", "--count", "HEAD..refs/remotes/origin/main")
        if p.returncode or not p.stdout.strip().isdigit() or int(p.stdout) == 0:
            return
        incoming = set(gitrun.exact("diff", "--name-only", "-z", "HEAD", "refs/remotes/origin/main").stdout.split("\0"))
        dirty = set(gitrun.exact("diff", "--name-only", "-z", "HEAD").stdout.split("\0"))
        blocking = sorted((incoming & dirty) - {""})
        try:
            noted = "**BEHIND ORIGIN**" in read(self.ckpt)
        except OSError:
            noted = False
        if not noted:
            append(self.ckpt,
                   "\n**BEHIND ORIGIN** — the push landed, but this clone could not fast-forward to it:\n"
                   f"origin also changed {', '.join(f'`{x}`' for x in blocking) or 'a file changed here'},"
                   " which this clone holds uncommitted.\nCommit or drop that change in the state clone;"
                   " the next Stop catches up.\n")
        self.set_verdict(f"state repo: clone behind origin, a local change in the way"
                         f"{' (' + ', '.join(blocking[:3]) + ')' if blocking else ''}")

    def state_repo_commit(self):
        SR = state.state_repo()
        if SR is None:
            return
        try:
            os.chdir(SR)
        except OSError:
            return

        # A fresh cloud clone has no git filters wired: the clean/smudge
        # programs (sops and friends) are not on PATH, so `git add` through an
        # unconfigured filter writes mangled content and the damage is only
        # visible later. Refuse instead, and say so in the checkpoint rather
        # than skipping quietly.
        try:
            attrs = records(read(".gitattributes")) if os.path.isfile(".gitattributes") else []
        except OSError:
            attrs = []
        if any(re.search(f"(^|[{WS}])filter=", ln) for ln in attrs):
            names = set()
            for ln in attrs:
                mt = re.fullmatch(f".*[{WS}]filter=([A-Za-z0-9_.-]+).*", ln)
                if mt:
                    names.add(mt.group(1))
            for f in sorted(names):
                if not git_ok("config", "--get", f"filter.{f}.clean"):
                    append(self.ckpt,
                           f"\n**NOT COMMITTED** — git filter `{f}` is declared in .gitattributes\n"
                           "but not configured in this clone, so committing would mangle content.\n"
                           "Run the repo's filter setup, or commit by hand from a real machine.\n")
                    self.set_verdict(f"state repo not committed (git filter `{f}` unconfigured)")
                    return

        # A clone that cannot take a commit safely says so, every Stop, until
        # a person clears it; committing anyway wrote conflict markers to main
        # and lost commits made inside a stopped rebase.
        cloud = os.environ.get("CLAUDE_CODE_REMOTE") == "true"
        clear_killed_git(cloud)
        why = clone_wedge(cloud)
        if why:
            self.set_verdict(f"state repo not committed ({why})")
            return

        # The second commit's paths, listed first: a file over 5 MB is held
        # back now, so the checkpoint names it in the first commit.
        files, big = self.other_paths()
        self.note_held(SR, [(x, "over 5 MB") for x in big])
        # The second commit's only check is that hook. Without one that can
        # refuse, nothing outside state/ is committed: a leak would be pushed
        # before anything scanned it.
        if files and not self.has_gate():
            self.note_held(SR, [(x, "no pre-commit gate in this clone") for x in files])
            files = []

        # Everything under state/ goes in, the board's items/ included. The
        # commit takes the index as it stands, so a path staged by hand rides
        # it as staged; the second commit then takes the rest of that file.
        if not git_ok("add", "state/"):
            # Read as "nothing staged", a failed add (index.lock held) stopped
            # this clone without a word.
            self.set_verdict("state repo not committed (git add failed)")
            return
        committed = False
        if not git_ok("diff", "--cached", "--quiet"):
            marked = staged_markers()
            if marked:
                git_ok("reset", "-q", "--", *marked)
                self.set_verdict(f"state repo not committed (conflict markers in {', '.join(marked[:3])})")
                return
            # Bounded like the salvage commit: signing calls out to gpg or
            # ssh-agent, and a locked agent must not hang the Stop. A failed
            # signature is not retried unsigned -- that is the commit the push
            # guard refuses; the state stays staged for the next Stop and the
            # verdict says why.
            if self.commit(f"State: {self.work_repo} session {self.sid[:8]} ({self.today})") != 0:
                self.set_verdict("state-repo commit failed")
                return
            committed = True

        # Then every other changed or untracked path, staged by path and
        # committed through the clone's own pre-commit hook, its secret scan.
        # Refused, the paths are unstaged and named; the first commit stands.
        if files:
            self.stage(files, "add")
            if not git_ok("diff", "--cached", "--quiet"):
                if self.commit(f"State: {self.work_repo} session {self.sid[:8]} files ({self.today})") == 0:
                    committed = True
                else:
                    self.stage(files, "reset", "-q")
                    self.note_held(SR, [(x, "the second commit refused") for x in files])
            self.drop_state_dirt()
        if not cloud:
            before = gitrun.exact("rev-parse", "HEAD").stdout
            kept = merge_stranded()
            committed = committed or gitrun.exact("rev-parse", "HEAD").stdout != before
            if kept:
                # stderr is DEVNULL under stop-sequence; the verdict and the
                # checkpoint are what a person reads.
                try:
                    noted = all(k in read(self.ckpt) for k in kept)
                except OSError:
                    noted = False
                if not noted:
                    append(self.ckpt,
                           f"\n**NOT MERGED** — main's own commits from a detached-HEAD spell would not\n"
                           f"merge cleanly and are kept on {', '.join(f'`{k}`' for k in kept)}.\n"
                           "Merge by hand in the state clone; the Stop retries every time.\n")
                self.set_verdict(f"state repo: main's commits kept on {', '.join(kept)}")
        if not committed:
            return  # nothing changed

        # Debounce the push, not the commit: every Stop still commits locally
        # (cheap, never lost), but this clone pushes at most once per debounce
        # window, however many sessions stop. A cloud session pushes on every
        # Stop, never debounced, so its last commit is never left on a VM about
        # to be reaped; a local one batches, because its commit is already safe in
        # the clone and a later Stop carries it.
        #
        # The stamp lives in the clone's git dir, never in the tracked tree.
        # Under state/ it was committed by the next Stop, shared with every
        # other machine, and rewritten by any pull that brought in another
        # machine's stamp -- or left as conflict markers,
        # which read as "never pushed" and let the next Stop push at once. It
        # records the attempt, not the success: a push that keeps failing is
        # retried once per window, not on every Stop.
        cloud = os.environ.get("CLAUDE_CODE_REMOTE") == "true"
        # "$SR/.git" is the directory state_repo found, not a git query that
        # can come back empty and put the stamp at the filesystem root.
        sentinel = f"{SR}/.git/claude-last-state-push"
        debounce_secs = 300
        if not cloud and os.path.isfile(sentinel):
            try:
                last_push = sub(read(sentinel))
            except OSError:
                last_push = "0"
            if not re.fullmatch(r"[0-9]+", last_push):
                last_push = "0"
            if int(time.time()) - int(last_push) < debounce_secs:
                return  # committed locally; next push (debounced or archivable) carries it
        try:
            write(sentinel, f"{int(time.time())}\n")
        except OSError:
            pass

        # The pause between attempts; STOP_PUSH_BACKOFF_SECS exists for the
        # test suite, which fails pushes on purpose and need not wait them out.
        try:
            backoff = float(os.environ.get("STOP_PUSH_BACKOFF_SECS") or 3)
        except ValueError:
            backoff = 3
        if push_state(SR, cloud, backoff):
            if not cloud:
                self.note_behind()
            return
        # In the cloud the optimistic verdict is now known to be wrong.
        # Correcting it leaves the checkpoint one commit behind the state repo
        # -- the next Stop carries both the correction and this commit.
        # Locally the commit is the promise, and it held.
        if cloud:
            self.set_verdict("state-repo push failed")


# An untracked file at a path the clone's catch-up checks out makes git
# refuse ("untracked working tree files would be overwritten"), and the
# clone stayed behind on every later Stop. A live metrics file does this
# routinely: a Stop commits its add or its deletion, the next turn writes it
# again, and another machine's commit brings that path in.
def set_aside_collisions(SR, target):
    """Move each such file into the git dir; returns [(path, aside, only_if_absent)].
    A killed run's leftover is the oldest copy: dropped where the disk has
    one, else put back only where the path is still absent after the catch-up."""
    root = f"{SR}/.git/claude-pull-aside"
    moved = []
    for d, _, names in os.walk(root):
        for n in names:
            src = os.path.join(d, n)
            rel = os.path.relpath(src, root).split(os.sep, 1)[-1]
            if os.path.lexists(f"{SR}/{rel}"):
                try:
                    os.remove(src)
                except OSError:
                    pass
            else:
                moved.append((rel, src, True))
    incoming = gitrun.exact("diff", "--name-only", "-z", "--no-renames", "--diff-filter=A", "HEAD", target)
    others = gitrun.exact("ls-files", "-z", "--others", "--exclude-standard")
    if incoming.returncode or others.returncode:
        return moved
    base = f"{root}/{os.getpid()}"
    for f in sorted(set(incoming.stdout.split("\0")) & set(others.stdout.split("\0")) - {""}):
        dst = f"{base}/{f}"
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.replace(f"{SR}/{f}", dst)
            moved.append((f, dst, False))
        except OSError:
            pass
    return moved


def restore_aside(SR, moved):
    """Put each file back: untracked again if the catch-up failed, or over the
    incoming copy as a local change the next Stop commits. The incoming
    bytes stay in history either way; a file that cannot go back stays
    aside for the next run."""
    for f, src, only_if_absent in moved:
        try:
            if only_if_absent and os.path.lexists(f"{SR}/{f}"):
                os.remove(src)
                continue
            os.makedirs(os.path.dirname(f"{SR}/{f}"), exist_ok=True)
            os.replace(src, f"{SR}/{f}")
        except OSError:
            pass
    for d, _, _ in os.walk(f"{SR}/.git/claude-pull-aside", topdown=False):
        try:
            os.rmdir(d)  # empty ones only
        except OSError:
            pass


def git_paths(*names):
    """Where this clone keeps each git-dir file; "" for each when git cannot say."""
    rc, out = git("rev-parse", *(x for n in names for x in ("--git-path", n)))
    return out.split("\n")[:len(names)] if rc == 0 else [""] * len(names)


def stopped(names=None):
    """The first of these the clone is in the middle of, or None; by default
    each marker in gitrun.IN_PROGRESS."""
    names = names or tuple(m for m, _ in gitrun.IN_PROGRESS)
    return next((n for n, p in zip(names, git_paths(*names)) if p and os.path.exists(p)), None)


def reattach():
    """Put a detached HEAD back on main, where a `rebase --quit` leaves it
    off: its commits become main, and what only the old main held is parked
    on a rescue/ branch first, for merge_stranded(). Never during a rebase."""
    if git_ok("symbolic-ref", "-q", "HEAD") or stopped(("rebase-merge", "rebase-apply")):
        return
    rc, old = git("rev-parse", "-q", "--verify", "refs/heads/main^{commit}")
    if rc == 0 and not git_ok("merge-base", "--is-ancestor", old.strip(), "HEAD"):
        # Named by the commit, so a second run parks the same tip the same way.
        if not git_ok("branch", "-f", f"{RESCUE}{old.strip()[:12]}", old.strip()):
            return
    # -B with no start point keeps HEAD's commit and the working tree as they are.
    if git_ok("checkout", "-q", "-B", "main") and not git_ok("rev-parse", "-q", "--verify", "@{u}"):
        git_ok("branch", "-q", "--set-upstream-to=origin/main", "main")


RESCUE = "rescue/main-"


def merge_commit(tree, parents, msg):
    """A commit of tree on parents, named and signed as the Stop's own state
    commit is; its id, or "" when it could not be made. commit-tree reads no
    commit.gpgsign, so the key is asked for by flag, and a failed signature
    is never retried unsigned."""
    sign = ["-S"] if Stop.sign_if_key(".") == "true" else []
    rc, out = bounded(["git", "-c", f"user.name={os.environ.get('GIT_AUTHOR_NAME') or 'Claude'}",
                       "-c", f"user.email={os.environ.get('GIT_AUTHOR_EMAIL') or 'noreply@anthropic.com'}",
                       "commit-tree", *sign, tree, *(x for p in parents for x in ("-p", p)), "-m", msg],
                      30, capture=True)
    return out.strip() if rc == 0 else ""


def merge_stranded():
    """Merge back what reattach() parked; the rescue branches that would not
    merge, kept for a person. The merge commit is built off the tree and the
    clone fast-forwarded to it, so no merge is ever left in progress: one
    that conflicts, or that touches a file the Stop has not committed, is kept."""
    kept = []
    for ref in git("for-each-ref", "--format=%(refname:short)", f"refs/heads/{RESCUE}*")[1].split():
        if git_ok("merge-base", "--is-ancestor", ref, "HEAD"):
            git_ok("branch", "-q", "-D", ref)
            continue
        head = git("rev-parse", "-q", "--verify", "HEAD^{commit}")[1].strip()
        # 1 is a conflict; a git older than 2.38 cannot write the tree either.
        rc, tree = bounded(["git", "merge-tree", "--write-tree", head, ref], 60, capture=True)
        if not head or rc != 0 or not tree.split():
            kept.append(ref)
            continue
        commit = merge_commit(tree.split()[0], (head, ref), "Merge main's commits stranded while HEAD was detached")
        # --ff-only refuses before it touches a file a local change would lose.
        if commit and git_bounded(60, "merge", "-q", "--ff-only", commit) == 0:
            git_ok("branch", "-q", "-D", ref)
        else:
            kept.append(ref)
    return kept


STALE_LOCK_SECS = 600  # past every bounded git step here, and the Stop's own cap
PULL_MARK = "claude-pull-running"


def clear_killed_git(cloud):
    """Clear what a killed git left in this clone, and put a local clone back
    on main. Under the push lock only: a pull mark is a running pull's while
    the lock is held, and its rebase must not be backed out under it."""
    lock, rebase, mark = git_paths("index.lock", "rebase-merge", PULL_MARK)
    try:
        # A SIGKILLed git leaves index.lock, and every later `add` fails.
        if time.time() - os.path.getmtime(lock) > STALE_LOCK_SECS:
            os.remove(lock)
    except OSError:
        pass
    # The mark was written before the hook's old `pull --rebase` and taken off
    # once its failure was handled: a rebase under it is that pull's, killed
    # before its --abort. One a person stopped carries no mark and is never
    # touched. The push no longer pulls, so only a clone the old hook left
    # carries one.
    if not cloud and mark and os.path.exists(mark):
        if stopped(("rebase-merge", "rebase-apply")):
            git_ok("rebase", "--abort")
        rm_f(mark)
    # Killed before it began, a rebase holds only its autostash and --abort
    # refuses; --quit keeps HEAD and the tree and saves the autostash.
    if os.path.isdir(rebase) and not os.path.exists(f"{rebase}/head-name"):
        git_ok("rebase", "--quit")
    # A cloud clone sits on the harness's branch and pushes HEAD:main.
    if not cloud:
        reattach()


def clone_wedge(cloud):
    """Why this clone must not take a commit or a pull now, or None."""
    if gitrun.exact("ls-files", "-u").stdout.strip():
        return "unresolved conflict in the clone"
    d = stopped()
    if d:
        return f"{d} in progress in the clone"
    if not cloud:
        # On another branch a local push lands on origin/<branch> with exit
        # 0 while main never moves.
        rc, ref = git("symbolic-ref", "-q", "--short", "HEAD")
        if rc != 0:
            return "HEAD detached in the clone"
        if ref.strip() != "main":
            return f"clone on {ref.strip()}, not main"
    return None


def staged_markers():
    """Staged paths whose added lines open or close a conflict; `--check`
    also flags a bare seven-`=` line, a setext underline in any markdown
    file, so only `<<<<<<< ` and `>>>>>>> ` count."""
    out = gitrun.exact("-c", "core.quotePath=false", "diff", "--cached", "-U0",
                       "--no-color", "--no-ext-diff", "--no-textconv").stdout
    marked, path = set(), None
    for ln in out.splitlines():
        if ln.startswith("diff --git "):
            path = None
        elif ln.startswith("+++ b/"):
            path = ln[6:]
        elif path and re.match(r"\+(<{7}|>{7})( |$)", ln):
            marked.add(path)
    return sorted(marked)


# Append-only logs: where both sides added lines at the same place (two
# machines appending to commits.jsonl), the merge keeps every line of both,
# as git's own union driver does.
UNION_SUFFIXES = (".jsonl",)
# A pickup item is rewritten whole by its session's every Stop, and a /pickup
# in another clone marks it taken: two clones can each commit it. Left as a
# conflict, one such item stopped every push from the clone.
PICKUP_ITEM = re.compile(r"(^|/)state/[^/]+/pickup/[^/]+\.md$")
PICKUP_RANK = {"open": 0, "taken": 1, "done": 2}
# A session's live snapshot and nag state: disposable, deleted once the session
# is done. Deleted in one clone and written in another, it stays deleted.
LIVE_FILE = re.compile(r"^state/[^/]+/metrics/live/")


def pickup_fields(data):
    """A pickup item's header as a dict, its body under "---"."""
    head, _, body = data.decode("utf-8", "replace").partition("\n---\n")
    fields = dict(ln.split(": ", 1) for ln in head.splitlines() if ": " in ln)
    return {k: v.strip() for k, v in {**fields, "---": body}.items()}


def pickup_side(base, origin, local):
    """The bytes that stand of origin's and local's, or None when either has
    no `updated:`. The rule is the one a Stop applies in a single clone:
    a status change stands over a write that only carried the old status, and
    a new prompt since then reopens the item unless it was handed off. A
    hand-off only the other side wrote moves under the header that stands.
    base is the version both started from, b"" when there was none."""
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
        if (later is not keep and later.get("status") == "open"
                and later.get("prompt") != keep.get("prompt") and not handed_off):
            keep = later
    kept, other, lost = (local, origin, o) if keep is n else (origin, local, n)
    if (keep["---"] in (was["---"], keep.get("prompt", ""))
            and lost["---"] not in (was["---"], lost.get("prompt", ""))):
        return kept.partition(b"\n---\n")[0] + b"\n---\n" + other.partition(b"\n---\n")[2]
    return kept


def union_tree(tree, conflicts):
    """tree, with each conflicted path settled, built in a temporary index:
    an append-only log as a union of its lines, a pickup item as the side
    pickup_side() picks, a live metrics file one side deleted as deleted.
    "" when any conflict is none of these, or not a regular file. conflicts
    maps a path to its stages, {"1"|"2"|"3": (mode, blob)}, as
    `merge-tree -z` lists them; a live file's must come from a merge with
    rename detection off, where a missing stage is a deletion."""
    if not conflicts:
        return ""
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "GIT_INDEX_FILE": os.path.join(d, "index")}
        if gitrun.run("read-tree", tree, env=env).returncode:
            return ""
        for path, stages in conflicts.items():
            if (LIVE_FILE.search(path) and stages.keys() in ({"1", "2"}, {"1", "3"})
                    and all(mode == "100644" for mode, _ in stages.values())):
                if gitrun.run("update-index", "--force-remove", "--", path, env=env).returncode:
                    return ""
                continue
            pickup = bool(PICKUP_ITEM.search(path))
            if ((not path.endswith(UNION_SUFFIXES) and not pickup) or not {"2", "3"} <= stages.keys()
                    or any(mode != "100644" for mode, _ in stages.values())):
                return ""
            data = {}
            for s in ("2", "1", "3"):  # ours, base, theirs; an add/add has no base
                blob = gitrun.run("cat-file", "blob", stages[s][1], binary=True) if s in stages else None
                if blob is not None and blob.returncode:
                    return ""
                data[s] = blob.stdout if blob else b""
            if pickup:
                # Stage 2 is origin's tip (onto() passes it first).
                result = pickup_side(data["1"], data["2"], data["3"])
                if result is None:
                    return ""
            else:
                sides = []
                for s in ("2", "1", "3"):
                    sides.append(os.path.join(d, s))
                    with open(sides[-1], "wb") as fh:
                        fh.write(data[s])
                merged = gitrun.run("merge-file", "-p", "--union", *sides, binary=True)
                if merged.returncode:
                    return ""
                result = merged.stdout
            oid = gitrun.run("hash-object", "-w", "--stdin", input=result, binary=True)
            if oid.returncode or gitrun.run("update-index", "--add", "--cacheinfo",
                                            f"100644,{oid.stdout.decode().strip()},{path}",
                                            env=env).returncode:
                return ""
        out = gitrun.run("write-tree", env=env)
    return out.stdout.strip() if out.returncode == 0 else ""


def merge_tree(tip, head, *opts):
    """(tree, conflicts) of merging head into tip off the tree, conflicts as
    union_tree() takes them, {} when clean. ("", {}) when git cannot: one
    older than 2.38, or without one of opts."""
    # gitrun, not bounded(): its output keeps the NULs that `-z` separates by.
    p = gitrun.exact("merge-tree", "--write-tree", "-z", *opts, tip, head, timeout=max(1, left(60)))
    if p.returncode not in (0, 1):  # 1 is a conflict
        return "", {}
    parts = p.stdout.split("\0")
    conflicts = {}
    for entry in parts[1:] if p.returncode else ():
        if not entry:
            break  # the end of the conflicted-file list; messages follow
        meta, _, path = entry.partition("\t")
        mode, blob, stage = (meta.split() + ["", "", ""])[:3]
        conflicts.setdefault(path, {})[stage] = (mode, blob)
    # A conflict with no path listed is not one to settle.
    return ("", {}) if p.returncode and not conflicts else (parts[0].strip(), conflicts)


def onto(tip):
    """The commit to push as origin's main, given origin's tip: tip itself
    when HEAD is already in it, HEAD when it holds tip, else a merge of the
    two built off the tree -- `merge-tree` writes it, union_tree() settles
    what it can -- with tip as first parent, so HEAD stays an
    ancestor and the clone fast-forwards to it. "" when they conflict."""
    rc, head = git("rev-parse", "-q", "--verify", "HEAD^{commit}")
    head = head.strip()
    if rc or not head:
        return ""
    if git_ok("merge-base", "--is-ancestor", head, tip):
        return tip
    if git_ok("merge-base", "--is-ancestor", tip, head):
        return head
    tree, conflicts = merge_tree(tip, head)
    if any(LIVE_FILE.search(p) for p in conflicts):
        # Live files look alike, so git pairs a deleted one with another
        # session's new one as a rename. Merge again path by path, but only
        # once every other conflict is one union_tree() settles: without
        # renames, a record's real conflict could pass for a clean merge.
        others = {p: s for p, s in conflicts.items() if not LIVE_FILE.search(p)}
        if others and not union_tree(tree, others):
            return ""
        tree, conflicts = merge_tree(tip, head, "-X", "no-renames")
    if conflicts:
        tree = union_tree(tree, conflicts)
    if not tree:
        return ""
    return merge_commit(tree, (tip, head), f"State: merge {socket.gethostname()} onto main")


def catch_up(SR, new, cloud):
    """Bring the clone to new, the commit just pushed, which holds HEAD: a
    fast-forward that rewrites only what new changed, with an untracked file
    in its way set aside and put back over it. True when the clone is there.
    One a local change still blocks leaves the clone behind, its commits safe
    on origin; the next push merges from where it stands."""
    aside = set_aside_collisions(SR, new)
    try:
        if cloud:
            # Park the clone on main so the harness's own stop check sees
            # nothing unpushed.
            return git_ok("checkout", "-q", "-B", "main", new)
        return git_bounded(60, "merge", "-q", "--ff-only", new) == 0
    finally:
        restore_aside(SR, aside)


def push_state(SR, cloud, backoff=3):
    """Push the state clone's commits as origin's main, then bring the clone
    up to what was pushed; True once pushed. Run under the push lock with cwd
    at SR. bin/state-push calls it too.

    No pull, rebase or stash: the commit pushed is built on origin's tip off
    the tree (onto()), as bin/scoping-lock builds its own, so nothing touches
    the clone's tree, index or stash list before the push lands, and after
    it only a fast-forward does. Other sessions write in that tree; an
    autostash a failed pull left behind was their work orphaned, and an
    untracked file in a pull's way stopped every push."""
    # A killed catch-up's leftover comes back on every push, not only where
    # a catch-up follows: with HEAD as the target this only sweeps.
    restore_aside(SR, set_aside_collisions(SR, "HEAD"))
    for attempt in (1, 2):
        # state-push reaches here without the commit step's clearing or its
        # check: a local clone still mid-rebase or off main is never pushed.
        if not cloud:
            clear_killed_git(cloud)
            why = clone_wedge(cloud)
            if why:
                print(f"state repo: not pushed ({why})", file=sys.stderr)
                return False
            # The cron job finds a detached clone before any Stop does: the
            # push carries the merge, and what would not merge is said.
            for ref in merge_stranded():
                print(f"state repo: main's commits kept on {ref}", file=sys.stderr)
        # A cloud clone is checked out on the harness's claude/* branch;
        # ordinary state never goes by PR, so the destination is main. main
        # is fetched by name: a single-branch clone's refspec never maps it.
        why = "fetch of origin's main failed"
        if git_bounded(60, "fetch", "-q", "origin", "main") == 0:
            rc, tip = git("rev-parse", "-q", "--verify", "FETCH_HEAD^{commit}")
            new = onto(tip.strip()) if rc == 0 and tip.strip() else ""
            why = ("push refused" if new else
                   "no commit to push: a conflict beyond two appends to a log or two writes of a pickup item or a deleted live metrics file, a failed signature, git before 2.38, or a merge-tree without -X")
            # A conflict, or a push lost to a moved tip, is tried once more
            # on a fresh fetch.
            if new and (new == tip.strip() or git_bounded(120, "push", "-q", "origin", f"{new}:refs/heads/main") == 0):
                git_ok("update-ref", "refs/remotes/origin/main", new)
                if (cloud or git("rev-parse", "HEAD")[1].strip() != new) and not catch_up(SR, new, cloud):
                    print("state repo: pushed; the clone stays behind origin (a local change in the way)",
                          file=sys.stderr)
                return True
        time.sleep(max(0, left(attempt * backoff)))
    # bin/state-push's caller reads this; the Stop's own stderr goes nowhere.
    print(f"state repo: not pushed ({why})", file=sys.stderr)
    return False


def _bye(signum, frame):
    # The child first, then the lock (main's finally): see _child.
    if _child is not None:
        try:
            stop_group(_child, grace=2, collect=False)
        except Exception:
            pass
    raise SystemExit(0)


def main():
    if shutil.which("jq") is None:
        return
    try:
        ev = parse(sys.stdin.buffer.read().decode("utf-8", "surrogateescape"))
    except ValueError:
        ev = None

    def field(k):
        return sub(raw(alt(get(ev, k), "")))
    tp, sid, cwd = field("transcript_path"), field("session_id"), field("cwd")
    if not (tp and os.path.isfile(tp)) or not sid:
        return
    # stop-sequence kills this hook at its cap; the git steps end first, with
    # time left to put set-aside files back and come off the lock.
    try:
        set_deadline(int(os.environ.get("STOP_CONTINUITY_SECS") or 290) - DEADLINE_MARGIN)
    except ValueError:
        set_deadline(290 - DEADLINE_MARGIN)
    if not cwd:
        cwd = os.environ.get("PWD", "")
        try:
            if not cwd or not os.path.samefile(cwd, "."):
                cwd = os.getcwd()
        except OSError:
            cwd = os.getcwd()
    Stop(sid, tp, cwd).run()


if __name__ == "__main__":
    # One exit path, so a later step extends it rather than retyping it: any
    # lock still held comes off however the hook ends, and every ending is 0.
    signal.signal(signal.SIGTERM, _bye)
    signal.signal(signal.SIGINT, _bye)
    try:
        import gitrun
        import state
        import when
        main()
    except SystemExit:
        pass
    except BaseException as e:
        try:
            import lib_state  # beside this file
            lib_state.trace_failure("stop-continuity", "Stop", e)
        except BaseException:
            pass
    finally:
        try:
            state.state_unlock()
            state.push_lock_release()
        except Exception:
            pass
    sys.exit(0)
