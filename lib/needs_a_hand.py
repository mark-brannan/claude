"""Everything on this machine that needs a hand, as one list. Imported, never
run directly; stdlib only. bin/needs-a-hand prints it, the session-start jobs
notice counts it, bin/self-check rows it.

Errors and warnings land in places nobody reads: a job's log, a hook-error
file, a branch in the state repo, a backup ref in a clone. Each collector
below reads one of those places and turns what it finds into items:

  jobs     ~/.config/jobs and ~/.local/state/jobs/NAME.{last,log}: a failed or
           timed-out run; a run that exited 10 (ran fine, found something),
           one item per line it printed; a job with no run recorded, or none
           within its schedule
           The Joplin bridge, on a machine whose job list runs it, also has its
           own check: its last-run.json older than 15 minutes (BRIDGE_QUIET).
  hooks    hooks that traced a swallowed error in the last day (lib/hooktrace.py);
           another machine's, named by the row's host, is that machine's to list
  dialogs  permission dialogs that sat over 5 minutes (DIALOG_FLOOR) with nobody
           answering in the last day, one item per cause (lib/stalls.py)
  refusals API refusals (lib/refusals.py), a cause of their own, never a
           failure: one item per category in the last day, saying how many
           had no one watching and what the refused requests cost; and one
           when the oldest refusal no digest has reported is a week old
           (REFUSAL_DIGEST_DAYS), to paste `refusal-digest` into a report
  state    rescue/* branches in the state repo's clone; three or more state
           pushes in a row that failed (PUSH_FAILS), one item per outage
  clones   refs/clone-sync/* backups and stashes in config's clone_sync.clones
  github   (opt-in: network) failing workflows on each listed repo's default
           branch, and open security alert counts

A collector that breaks is an item of its own, never silence.

Item: {"id", "source", "text", "first_seen", "last_seen", "age_days"}, and
"url" where one helps. The lines of one job that share a cause (the text
after the first ": ") are one item with a count; its "ids" names the cause's
id and each line's own, so a card naming any of them still covers it. A line
alone carries "ids" too: its own and its cause's. The id is drawn from the collector, the scope (one
job, clone or repo) and a key that holds no number, so "61 behind" becoming
"62 behind" is the same item.
An item with a "grace" (seconds) is stored and dated like any other but
left off the list until it was first seen that long ago, so a job just added
is not a fault before it is due.
An item marked "dated" is as old as its own since, whatever the store holds:
its id outlives the refs or alerts under it, and old ones gone must not age
the new.
First-seen dates persist in the store (items.json, atomic, under a lock); an
item that stops appearing is dropped from it, unless its collector did not
run or broke, when the old entry is kept until it next runs cleanly.
"""
import hashlib
import json
import os
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import atomic
import config
import gitrun
import hooktrace
import lock
import refusals
import stalls
import state
import when

TEXT_CAP = 160            # chars per item text: these reach a session's context
LOG_TAIL = 1 << 20        # bytes of a job log read: many runs' worth
BRIDGE = "joplin-git-bridge"
BRIDGE_QUIET = 15 * 60    # seconds without a bridge run before it counts as gone quiet
LINES_PER_JOB = 20        # exit-10 causes listed per job before one "and N more"
HOOK_WINDOW = 86400
DIALOG_FLOOR = 5 * 60     # seconds a permission dialog may sit unanswered
REFUSAL_DIGEST_DAYS = 7   # days the oldest unreported refusal waits before the digest is due
PUSH_FAILS = 3            # state pushes failed in a row before they are an item
DIALOG_SECS = 3           # seconds the transcript join may take
GH_TIMEOUT = 30           # seconds per gh call
GH_WORKERS = 6
GIT_TIMEOUT = 10
FAILED = ("failure", "timed_out", "startup_failure")
HOOK_NAME = re.compile(r"[A-Za-z0-9_.-]{1,40}")
HEAD = re.compile(r"^=== (\S+) (\S+)\s*$")
FOOT = re.compile(r"^--- (\S+?): (.*)$")
EXIT = re.compile(r"exit (-?\d+)")
# Reads only: no prompt, no index refresh written back.
GIT_ENV = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")


def clean(v, cap=TEXT_CAP):
    """One short line: control characters and runs of space become one space, capped."""
    text = " ".join("".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in str(v)).split())
    return text if len(text) <= cap else text[:cap - 1] + "…"


def norm(text):
    """text with every run of digits made one placeholder: the part of an
    item that names it, apart from the counts and dates that move."""
    return re.sub(r"\d+", "#", text)


def item(collector, source, text, key=None, since=None, scope=None, url=None, broken=False,
         dated=False):
    text = clean(text)
    key = key if key is not None else norm(text)
    scope = scope or collector
    out = {"id": hashlib.sha1(f"{collector}\0{scope}\0{key}".encode()).hexdigest()[:12],
           "collector": collector, "scope": scope, "source": clean(source, 40),
           "text": text, "since": since, "broken": broken}
    if url:
        out["url"] = url
    if dated and since is not None:
        out["dated"] = True
    return out


def broke(collector, what, err, scope=None, source=None):
    """The item a collector leaves when it breaks."""
    return item(collector, source or "needs-a-hand", f"the {what} check broke: {type(err).__name__}: {err}",
                key=f"broken:{scope or collector}", scope=scope, broken=True)


def _epoch(s):
    try:
        return when.epoch(s)
    except (AttributeError, TypeError, ValueError):
        return None


def _day(t):
    return time.strftime("%Y-%m-%d", time.gmtime(t))


def git(repo, *args, gt=GIT_TIMEOUT):
    p = gitrun.run("-c", "core.fsmonitor=false", "-C", repo, *args, timeout=gt, env=GIT_ENV,
                   errors="surrogateescape")
    if p.returncode:
        raise RuntimeError(f"git {args[0]} in {repo}: {p.stderr.strip()[:120] or 'exit %d' % p.returncode}")
    return p.stdout


# ------------------------------------------------------------------- jobs
def parse_jobs(text, host):
    """(jobs, bad): [(name, cron fields)] for the jobs that run on host, and
    the numbers of the lines that could not be read. The format cron-jobs
    reads: `name timeout [host=a,b] m h dom mon dow command`, # comments."""
    jobs, bad = [], []
    for n, line in enumerate(text.splitlines(), 1):
        f = line.split()
        if not f or f[0].startswith("#"):
            continue
        i, hosts = 2, None
        if len(f) > 2 and f[2].startswith("host="):
            hosts = [h.lower() for h in f[2][5:].split(",") if h]
            i = 3
        if len(f) < i + 6:
            bad.append(n)
            continue
        if (hosts is not None and host.lower() not in hosts) or any(f[0] == j for j, _ in jobs):
            continue  # another host's, or a name already read: one name, one set of files
        jobs.append((f[0], f[i:i + 5]))
    return jobs, bad


def stale_after(cron):
    """Seconds without a run before a job counts as stale: two days for one
    that runs every day, eight for one limited by weekday, 32 otherwise."""
    _m, _h, dom, mon, dow = cron
    if dom == "*" and mon == "*":
        return (2 if dow == "*" else 8) * 86400
    return 32 * 86400


def log_blocks(path, name):
    """The finished runs in the tail of a job's log, oldest first, each
    {"ts", "lines", "exit"}; exit is None where the footer names none. A run
    still in progress (no footer yet) is left out."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - LOG_TAIL))
            raw = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    lines = raw.split("\n")
    if size > LOG_TAIL:
        lines = lines[1:]  # the first is cut part-way
    blocks, cur = [], None
    for ln in lines:
        h = HEAD.match(ln)
        if h and h.group(2) == name:
            cur = {"ts": h.group(1), "lines": [], "exit": None}
            continue
        ft = FOOT.match(ln)
        if ft and ft.group(1) == name and cur is not None:
            e = EXIT.search(ft.group(2))
            cur["exit"] = int(e.group(1)) if e else None
            blocks.append(cur)
            cur = None
            continue
        if cur is not None and ln.strip():
            cur["lines"].append(ln)
    return blocks


def job_items(home, now, host=None):
    host = host or socket.gethostname().split(".")[0]
    d = os.path.join(home, ".local", "state", "jobs")
    try:
        with open(os.path.join(home, ".config", "jobs"), encoding="utf-8", errors="replace") as f:
            jobs, bad = parse_jobs(f.read(), host)
    except FileNotFoundError:
        return []  # no scheduled jobs on this machine (a cloud session)
    out = [item("jobs", "~/.config/jobs", f"line {n} is not `name timeout [host=] m h dom mon dow command`",
                key=f"badline:{n}") for n in bad]
    for name, cron in jobs:
        src = f"job {name}"
        try:
            out += _one_job(d, name, cron, now, src)
        except Exception as e:  # noqa: BLE001 -- one job's breakage is its own item
            out.append(broke("jobs", f"job {name}", e, scope=f"jobs:{name}", source=src))
    if any(name == BRIDGE for name, _ in jobs):
        out += bridge_items(home, now)
    return out


def bridge_items(home, now):
    """The Joplin bridge's own check, read from the file it writes when a run
    finishes: {"ran": epoch, "workspaces": [{"exit_code", ...}]}. A run that
    returns early (no workspace list), crashes or is killed at its timeout
    writes nothing; the job's own record names those, so a failure or timeout
    under BRIDGE_QUIET old is left to it and this says nothing. Joplin closed
    (exit 4) or a workspace locked (exit 5) still writes a fresh "ran" and
    stays quiet. One outage is one id (it carries "ran"), a later one a new
    id. A machine just woken from sleep can show one line until its next
    run, at most five minutes."""
    src, sc = "joplin bridge", "jobs:joplin-bridge"
    path = os.path.join(home, ".local", "state", "joplin-git-bridge", "last-run.json")
    shown = "~/.local/state/joplin-git-bridge/last-run.json"
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.loads(f.read(1 << 20))
    except FileNotFoundError:
        it = item("jobs", src, f"no run recorded in {shown}", key="norun", scope=sc)
        it["grace"] = BRIDGE_QUIET  # a bridge just added has not yet run
        return [it]
    except (OSError, ValueError):
        rec = None
    ran = rec.get("ran") if isinstance(rec, dict) else None
    if isinstance(ran, bool) or not isinstance(ran, (int, float)) or not 0 < ran < 1e11:
        return [item("jobs", src, f"{shown} is unreadable", key="badrun", scope=sc)]
    if now - ran > BRIDGE_QUIET:
        if _failing_now(home, now):
            return []
        return [item("jobs", src, f"no finished run since {time.strftime('%H:%M', time.gmtime(ran))} UTC {_day(ran)}",
                     key=f"quiet:{int(ran)}", scope=sc, since=ran + BRIDGE_QUIET)]
    return []


def _failing_now(home, now):
    """True when the bridge job's own record, under BRIDGE_QUIET old, is a failure or a timeout."""
    try:
        with open(os.path.join(home, ".local", "state", "jobs", f"{BRIDGE}.last"), encoding="utf-8",
                  errors="replace") as f:
            rec = json.loads(f.read(65536))
        ended = _epoch(rec.get("ended")) or _epoch(rec.get("started"))
        return (ended is not None and now - ended < BRIDGE_QUIET
                and bool(rec.get("timed_out") or rec.get("exit") not in (0, 10, None)))
    except (OSError, ValueError, AttributeError):
        return False


def _one_job(d, name, cron, now, src):
    sc = f"jobs:{name}"
    try:
        with open(os.path.join(d, f"{name}.last"), encoding="utf-8", errors="replace") as f:
            rec = json.loads(f.read(65536))
    except FileNotFoundError:
        it = item("jobs", src, "no run recorded", key="norun", scope=sc)
        it["grace"] = stale_after(cron)  # held back until first seen that long ago: a new job is not yet due
        return [it]
    except ValueError:
        rec = None
    if not isinstance(rec, dict):
        return [item("jobs", src, f"~/.local/state/jobs/{name}.last is unreadable", key="badlast", scope=sc)]
    out = []
    ended = _epoch(rec.get("ended")) or _epoch(rec.get("started"))
    limit = stale_after(cron)
    if ended is None or now - ended > limit:
        last = _day(ended) if ended else "an unreadable time"
        out.append(item("jobs", src, f"no run in {limit // 86400} days (last {last}); is cron running it?",
                        key="stale", scope=sc, since=(ended + limit) if ended else None))
    code = rec.get("exit")
    if rec.get("timed_out") or code not in (0, 10, None):
        since = None
        for b in reversed(log_blocks(os.path.join(d, f"{name}.log"), name)):
            if b["exit"] in (0, 10):
                break
            since = _epoch(b["ts"]) or since
        how = "timed out" if rec.get("timed_out") else f"failed (exit {code})"
        out.append(item("jobs", src, how, key="failed", scope=sc, since=since or ended))
    elif code == 10:
        out += _found_lines(d, name, src, sc, ended)
    return out


def _cause(line):
    """(subject, error, cause) of a found line `subject: error`. The cause is
    what lines share: the error, or the whole line where there is no subject
    or the error holds no word. Read uncapped, so the length of a subject
    never changes where the error is cut."""
    full = clean(line, LOG_TAIL)
    subject, _, error = full.partition(": ")
    if not re.search("[A-Za-z]", error):
        subject, error = "", full
    return subject, error, norm(error)


def _since(blocks, key, of):
    """The oldest of the runs in a row, up to the last, with a line whose of() is key."""
    since = None
    for b in reversed(blocks):
        if not any(of(x) == key for x in b["lines"]):
            break
        since = _epoch(b["ts"]) or since
    return since


def _found_lines(d, name, src, sc, ended):
    """One item per cause in the job's last run, which exited 10: each line is
    one thing it found, and lines sharing a cause are one item with a count."""
    blocks = log_blocks(os.path.join(d, f"{name}.log"), name)
    last = blocks[-1]["lines"] if blocks else []
    if not last:
        return [item("jobs", src, "exited 10 (found something) but its log names nothing", key="nolines",
                     scope=sc, since=ended)]
    rows, groups = [], {}
    for ln in last:
        k = norm(clean(ln))
        rows.append(item("jobs", src, ln, key=f"line:{k}", scope=sc))
        subject, error, cause = _cause(ln)
        groups.setdefault(cause, []).append((rows[-1], ln, k, subject, error))
    _suffix(rows)  # over every line, so each keeps the id it has when listed alone
    out = []
    for cause, members in list(groups.items())[:LINES_PER_JOB]:
        it, ln, k, subject, error = members[0]
        whole = item("jobs", src, ln, key=f"same:{cause}", scope=sc)["id"]
        if len(members) == 1:
            it["since"] = _since(blocks, k, lambda x: norm(clean(x)))
            it["ids"] = [it["id"], whole]
        else:
            text = f"{len(members)} alike, first {subject}: {error}" if subject else f"{len(members)} x {error}"
            ids = [whole] + [m[0]["id"] for m in members]
            it = item("jobs", src, text, key=f"same:{cause}", scope=sc,
                      since=_since(blocks, cause, lambda x: _cause(x)[2]))
            it["ids"] = ids
        out.append(it)
    rest = sum(len(m) for m in list(groups.values())[LINES_PER_JOB:])
    if rest:
        out.append(item("jobs", src, f"and {rest} more lines in ~/.local/state/jobs/{name}.log",
                        key="more", scope=sc))
    return out


# ------------------------------------------------------------------- hooks
def hook_items(state_dir, now, host=None):
    """One item per hook that traced on this machine. The error text stays out: it can carry anything,
    and self-check already shows it."""
    by = {}
    for r in hooktrace.recent(state_dir, HOOK_WINDOW, now=now, host=host):
        h = str(r.get("hook", ""))
        by.setdefault(h if HOOK_NAME.fullmatch(h) else "(unnamed)", []).append(r)
    return [item("hooks", f"hook {h}", f"traced {len(rs)} swallowed error(s) in the last day; `self-check` shows them",
                 key=h, since=_epoch(rs[0].get("ts")))
            for h, rs in sorted(by.items())]


# ------------------------------------------------------------------- dialogs
def dialog_items(state_dir, now):
    """One item per cause: the guard, a settings rule or no rule that raised the dialogs."""
    by = {}
    for d in stalls.overdue(stalls.gather(state_dir, days=1, now=now, budget=DIALOG_SECS), DIALOG_FLOOR):
        by.setdefault(d["cause"], []).append(d)
    out = []
    for cause, ds in sorted(by.items()):
        worst = max(ds, key=lambda d: d["wait"])
        still = sum(1 for d in ds if d["end"] is None)
        text = (f"{len(ds)} dialog(s) sat over {DIALOG_FLOOR // 60} min with nobody answering in the last day, "
                f"longest {stalls.hm(worst['wait'])} ({worst['project']})"
                + (f", {still} open now" if still else "") + "; `stall-report` lists them")
        out.append(item("dialogs", f"dialog {cause}", text, key=cause, since=min(d["t"] for d in ds)))
    return out


# ------------------------------------------------------------------- refusals
def refusal_items(state_dir, now):
    """One item per category refused in the last day, then the digest when due."""
    by = {}
    for r in refusals.recent(state_dir, HOOK_WINDOW, now=now):
        by.setdefault(str(r.get("category") or "unknown"), []).append(r)
    out = []
    for cat, rs in sorted(by.items()):
        alone = sum(1 for r in rs if r.get("mode") in refusals.UNATTENDED)
        usd = sum(r.get("cost_usd") or 0 for r in rs)
        text = (f"{len(rs)} API refusal(s), category {cat}, in the last day, {alone} with no one watching, "
                f"${usd:.2f} refused; `refusal-digest` lists them")
        out.append(item("refusals", f"refusal {cat}", text, key=cat, since=_epoch(rs[0].get("ts")),
                        dated=True))
    waiting = refusals.unsent(state_dir, now=now)
    oldest = _epoch(waiting[0].get("ts")) if waiting else None
    if oldest is not None and now - oldest >= REFUSAL_DIGEST_DAYS * 86400:
        out.append(item("refusals", "refusal digest",
                        f"{len(waiting)} API refusal(s) not yet reported, oldest {_day(oldest)}; paste "
                        f"`refusal-digest` into a report, then run `refusal-digest --sent`",
                        key="digest", since=oldest, dated=True))
    return out


# ------------------------------------------------------------------- state repo
def _refs(repo, *args, gt=GIT_TIMEOUT):
    """[(refname, commit epoch)] from for-each-ref."""
    rows = []
    for ln in git(repo, "for-each-ref", "--format=%(refname)%09%(committerdate:unix)", *args, gt=gt).splitlines():
        name, _, t = ln.partition("\t")
        rows.append((name, int(t) if t.isdigit() else None))
    return rows


def state_items(repo, gt=GIT_TIMEOUT):
    if not repo:
        return []
    every = _refs(repo, "refs/heads/rescue/", gt=gt)
    if not every:
        return []
    has_main = gitrun.ok("-C", repo, "rev-parse", "-q", "--verify", "refs/heads/main", timeout=gt, env=GIT_ENV)
    open_ = _refs(repo, f"--no-merged={'refs/heads/main' if has_main else 'HEAD'}", "refs/heads/rescue/", gt=gt)
    oldest = min((t for _, t in (open_ or every) if t), default=None)
    if open_:
        what = f"{len(open_)} rescue branch(es) not merged back"
        if len(every) > len(open_):
            what += f"; {len(every) - len(open_)} more already merged"
    else:
        what = f"{len(every)} rescue branch(es), all merged into main"
    if oldest:
        what += f" (oldest {_day(oldest)})"
    return [item("state", "state repo", what, key="rescue", since=oldest, dated=True)]


def push_items(repo):
    """One item while the last PUSH_FAILS or more state pushes, the Stop
    hook's and bin/state-push's together, all failed. One outage is one id
    (it carries its start), a later one a new id."""
    rec = state.push_failures(repo) if repo else None
    if not rec or rec["count"] < PUSH_FAILS:
        return []
    return [item("state", "state repo", f"{rec['count']} pushes in a row failed: {rec['why']}",
                 key=f"pushes:{int(rec['since'])}", scope="state:push", since=rec["since"], dated=True)]


def _one_push_alert(found):
    """found without the state-push job's own exit 1, which says only that
    its push failed, when push_items already lists the outage."""
    if not any(i["scope"] == "state:push" and not i["broken"] for i in found):
        return found
    return [i for i in found if (i["scope"], i["text"]) != ("jobs:state-push", "failed (exit 1)")]


# ------------------------------------------------------------------- clones
def clone_paths(home, cfg=None):
    if cfg is None:
        seam = os.environ.get("NEEDS_A_HAND_CONFIG")  # tests point at their own config
        cfg = config.load((seam,)) if seam else config.load()
    out = []
    for p in (cfg.get("clone_sync") or {}).get("clones") or {}:
        out.append(home + p[1:] if p == "~" or p.startswith("~/") else p)
    return out


def _short(path, home):
    return "~" + path[len(home):] if home and path.startswith(home + os.sep) else path


def clone_items(home, cfg=None, gt=GIT_TIMEOUT):
    out = []
    for path in clone_paths(home, cfg):
        src = f"clone {_short(path, home)}"
        sc = f"clones:{path}"
        if not os.path.isdir(os.path.join(path, ".git")):
            continue
        try:
            refs = _refs(path, "refs/clone-sync/", gt=gt)
            p = gitrun.run("-C", path, "reflog", "show", "--format=%ct", "refs/stash", "--",
                           timeout=gt, env=GIT_ENV)
            if p.returncode == gitrun.TIMEOUT:
                raise RuntimeError(p.stderr.strip())
            stashes = [int(t) for t in p.stdout.split() if t.isdigit()] if p.returncode == 0 else []
        except Exception as e:  # noqa: BLE001
            out.append(broke("clones", f"clone {path}", e, scope=sc, source=src))
            continue
        if not refs and not stashes:
            continue
        times = [t for _, t in refs if t] + stashes
        parts = ([f"{len(refs)} clone-sync backup ref(s)"] if refs else []) + \
                ([f"{len(stashes)} stash(es)"] if stashes else [])
        text = " and ".join(parts) + (f" (oldest {_day(min(times))})" if times else "")
        out.append(item("clones", src, text, key=path, scope=sc, since=min(times) if times else None,
                        dated=True))
    return out


# ------------------------------------------------------------------- github
class GhError(Exception):
    pass


def gh(args):
    """gh's stdout; GhError with its stderr when it fails or runs past
    GH_TIMEOUT twice: one slow answer is no fault. Every call is a read."""
    for last in (False, True):
        try:
            p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=GH_TIMEOUT,
                               stdin=subprocess.DEVNULL)
            break
        except subprocess.TimeoutExpired:
            if last:
                raise GhError(f"gh {' '.join(args[:2])} timed out after {GH_TIMEOUT}s, twice")
        except OSError as e:
            raise GhError(f"gh could not run: {e}")
    if p.returncode:
        raise GhError(p.stderr.strip()[:200] or f"gh exit {p.returncode}")
    return p.stdout


def _created(run, path):
    """created_at of every row of a REST list, every page: gh follows the
    Link header, so it serves the cursor-paged lists (Dependabot's) too."""
    out = run(["api", "--paginate", "--jq", ".[].created_at", f"{path}&per_page=100"])
    return [ln for ln in out.splitlines() if ln.strip()]


def _workflow(r):
    """A run's workflow as a short name: a Dependabot update run's own name
    lists every package it bumps."""
    if r.get("event") == "dynamic" and "dependabot" in str(r.get("path", "")):
        return "Dependabot updates"
    return clean(r.get("name") or r.get("workflow_id"), 60)


def repo_names(home):
    names = []
    for f in ("vended-repos.txt", "non-vended-repos.txt"):
        try:
            with open(os.path.join(home, ".local", "share", f), encoding="utf-8") as fh:
                names += [ln.split("#")[0].strip() for ln in fh]
        except FileNotFoundError:
            continue
    seen = set()
    return [n for n in names if n and not (n in seen or seen.add(n))]


def slug_of(clone):
    url = gitrun.out("config", "--get", "remote.origin.url", cwd=clone)
    m = re.search(r"[:/]([^/:]+/[^/]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else None


ALERTS = (("dependabot", "dependabot/alerts?state=open"),
          ("code-scanning", "code-scanning/alerts?state=open"),
          ("secret-scanning", "secret-scanning/alerts?state=open"))


def _not_enabled(err):
    """A 404, or a 403 in GitHub's words for a feature turned off; any other
    403 (no permission, a rate limit, SAML) is the check breaking."""
    s = str(err)
    return "HTTP 404" in s or ("HTTP 403" in s and re.search(r"disabled|must be enabled|not enabled", s, re.I) is not None)


def repo_items(name, home, run=gh):
    clone = os.path.join(home, name)
    sc = f"github:{name}"
    src = f"github {name}"
    if not os.path.isdir(os.path.join(clone, ".git")):
        return []  # the lists name repos for every machine; one never cloned here is not assigned here
    slug = slug_of(clone)
    if not slug:
        return [item("github", src, f"~/{name} has no GitHub origin", key=f"noslug:{name}", scope=sc)]
    out = []
    try:
        branch = state.default_branch(clone) or json.loads(run(["api", f"repos/{slug}"]))["default_branch"]
        got = json.loads(run(["api", f"repos/{slug}/actions/runs?branch={branch}"
                                     "&exclude_pull_requests=true&per_page=100"]) or "{}")
        runs = got.get("workflow_runs") or []
    except Exception as e:  # noqa: BLE001
        return [broke("github", f"workflows of {slug}", e, scope=sc, source=src)]
    by = {}
    for r in runs:  # newest first, as the API lists them
        by.setdefault(r.get("workflow_id"), []).append(r)
    for wid, rs in by.items():
        top = rs[0]
        if top.get("status") != "completed" or top.get("conclusion") not in FAILED:
            continue
        since = None
        for r in rs:
            if r.get("status") != "completed" or r.get("conclusion") not in FAILED:
                break
            since = _epoch(r.get("created_at")) or since
        out.append(item("github", src, f"workflow {_workflow(top)} on {branch}: {top.get('conclusion')}",
                        key=f"workflow:{wid}", scope=sc, since=since, url=top.get("html_url")))
    counts, times = [], []
    for kind, path in ALERTS:
        try:
            rows = _created(run, f"repos/{slug}/{path}")
        except GhError as e:
            if not _not_enabled(e):
                out.append(broke("github", f"{kind} alerts of {slug}", e, scope=sc, source=src))
            continue
        if rows:
            counts.append(f"{len(rows)} {kind}")
            times += [t for t in map(_epoch, rows) if t]
    if counts:
        out.append(item("github", src, "open security alerts: " + ", ".join(counts), key="alerts", scope=sc,
                        since=min(times) if times else None, url=f"https://github.com/{slug}/security", dated=True))
    return out


def github_items(home, run=gh):
    def one(n):
        return _guard(lambda: repo_items(n, home, run), "github", f"repo {n}", f"github:{n}")
    with ThreadPoolExecutor(GH_WORKERS) as ex:
        return [i for r in ex.map(one, repo_names(home)) for i in r]


# ------------------------------------------------------------------- the list
def _guard(fn, collector, what, scope=None):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 -- a broken collector is an item, never silence
        return [broke(collector, what, e, scope=scope)]


def collect(home=None, now=None, github=False, run=gh, cfg=None, host=None, gt=GIT_TIMEOUT):
    """(items, ran): every item this run found, and the collectors that ran.
    gt bounds each local git call, in seconds."""
    home = home or os.path.expanduser("~")
    now = time.time() if now is None else now
    ran = {"jobs", "hooks", "dialogs", "refusals", "state", "clones"}
    found = (_guard(lambda: job_items(home, now, host), "jobs", "jobs")
             + _guard(lambda: hook_items(state.state_dir(), now, host), "hooks", "hook errors")
             + _guard(lambda: dialog_items(state.state_dir(), now), "dialogs", "permission dialogs")
             + _guard(lambda: refusal_items(state.state_dir(), now), "refusals", "API refusals")
             + _guard(lambda: state_items(state.state_repo(), gt), "state", "state repo")
             + _guard(lambda: push_items(state.state_repo()), "state", "state pushes", "state:push")
             + _guard(lambda: clone_items(home, cfg, gt), "clones", "clone backups"))
    if github:
        ran.add("github")
        found += _guard(lambda: github_items(home, run), "github", "github")
    found = _one_push_alert(found)
    _suffix(found)
    return found, ran


def _suffix(items):
    """Two items with one id: the later gets a suffix, in the order given."""
    seen = {}
    for it in items:
        n = seen.get(it["id"], 0)
        seen[it["id"]] = n + 1
        if n:
            it["id"] = f"{it['id']}-{n + 1}"


def store_dir(home=None):
    return os.environ.get("NEEDS_A_HAND_STATE") or os.path.join(
        home or os.path.expanduser("~"), ".local", "state", "needs-a-hand")


def _read_store(path, found=None):
    """The stored entries; {} when there are none. A store that is there but
    unreadable adds a broken item to found, so lost dates are never silent."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        data = e
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, dict):
        if found is not None and not any(i["scope"] == "store" for i in found):
            err = data if isinstance(data, Exception) else ValueError("no items object")
            found.append(broke("store", f"first-seen store ({path}; dates restart)", err))
        return {}
    return {k: v for k, v in items.items() if isinstance(v, dict)}


def _date(it, stored, now):
    """Dated from the oldest of: the store's entry under any of the item's
    ids (a line folded into its cause, or left alone by it, keeps its date),
    its own since, now. A "dated" item goes by its own since alone."""
    seen = [] if it.get("dated") else [_epoch(stored[k].get("first_seen")) for k in it.get("ids", [it["id"]]) if k in stored]
    t = min(x for x in (*seen, it.get("since"), now) if x is not None)
    if it.get("grace"):
        it["held_until"] = when.stamp(t + it["grace"])
    it["first_seen"] = when.stamp(t)
    it["last_seen"] = when.stamp(now)
    it["age_days"] = max(0, int((now - t) // 86400))


def merge(found, ran, now, d, save=True, wait=2):
    """Date each item from the store and, with save, write the store back:
    this run's items, plus the old entries of every collector that did not
    run or broke as a whole, and of every scope that broke. Oldest first. Without the lock within
    wait seconds, the items are dated from the store as it stands and
    nothing is written."""
    path = os.path.join(d, "items.json")
    broken = {i["scope"] for i in found if i["broken"]}
    dead = {i["collector"] for i in found if i["broken"] and i["scope"] == i["collector"]}  # broke as a whole
    ran = set(ran) | {"store"}  # the store's own item lasts one run: the next write mends it

    def apply(stored):
        for it in found:
            _date(it, stored, now)
        keep = {k: v for k, v in stored.items()
                if v.get("collector") not in ran or v.get("collector") in dead or v.get("scope") in broken}
        keep.update({i["id"]: {"collector": i["collector"], "scope": i["scope"], "source": i["source"],
                               "text": i["text"], "first_seen": i["first_seen"], "last_seen": i["last_seen"],
                               **{k: i[k] for k in ("held_until", "ids") if k in i}}
                     for i in found})
        return keep

    if not save:
        apply(_read_store(path, found))
    else:
        os.makedirs(d, exist_ok=True)
        fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT, 0o644)
        try:
            if lock.acquire(fd, wait):
                keep = apply(_read_store(path, found))
                atomic.write(path, json.dumps({"items": keep}, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
            else:
                apply(_read_store(path, found))
        finally:
            os.close(fd)
    shown = [i for i in found if not _held(i, now)]
    return sorted(shown, key=lambda i: (i["first_seen"], i["source"], i["text"]))


def _held(entry, now):
    """True while an item is inside its grace: stored, not yet listed."""
    until = _epoch(entry.get("held_until"))
    return until is not None and now < until


def gather(home=None, now=None, github=False, save=True, run=gh, cfg=None, host=None, wait=2, gt=GIT_TIMEOUT):
    """The list: collected, dated and (with save) stored. Oldest first."""
    now = time.time() if now is None else now
    found, ran = collect(home, now, github, run, cfg, host, gt)
    try:
        return merge(found, ran, now, store_dir(home), save, wait)
    except OSError as e:
        found.append(broke("store", "first-seen store", e))
        return merge(found, ran, now, store_dir(home), save=False)


def cached(home=None, now=None):
    """The list as the store last held it, oldest first, with no collector run:
    for a caller that cannot wait on git. Empty when there is no store."""
    now = time.time() if now is None else now
    out = []
    for key, v in _read_store(os.path.join(store_dir(home), "items.json")).items():
        first = _epoch(v.get("first_seen"))
        if first is None or not v.get("text") or _held(v, now):
            continue
        out.append({"id": key, "collector": v.get("collector", ""), "source": str(v.get("source") or "needs-a-hand"),
                    "text": str(v["text"]), "first_seen": v["first_seen"],
                    "age_days": max(0, int((now - first) // 86400)),
                    **({"ids": v["ids"]} if "ids" in v else {})})
    return sorted(out, key=lambda i: (i["first_seen"], i["source"], i["text"]))


def public(it):
    """An item as the list prints it."""
    return {k: it[k] for k in ("id", "ids", "source", "text", "first_seen", "last_seen", "age_days", "url") if k in it}


def headline(items, new=0, detail=False):
    """`needs a hand: 9 items, 2 new, oldest 35 d (state repo: 7 rescue branches …)`.
    items oldest first."""
    if not items:
        return "needs a hand: nothing"
    n = len(items)
    parts = [f"{n} item{'' if n == 1 else 's'}"] + ([f"{new} new"] if new else [])
    parts.append(f"oldest {items[0]['age_days']} d")
    line = "needs a hand: " + ", ".join(parts)
    if detail:
        line += f" ({items[0]['source']}: {clean(items[0]['text'], 48)})"
    return line


def table(items):
    """AGE / SOURCE / WHAT, one row per item, in the order given."""
    w = min(34, max(len(i["source"]) for i in items))
    rows = ["%-5s  %-*s  %s" % ("AGE", w, "SOURCE", "WHAT")]
    rows += ["%3d d  %-*s  %s" % (i["age_days"], w, i["source"], i["text"]) for i in items]
    return "\n".join(rows)
