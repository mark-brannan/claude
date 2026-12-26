"""Where sessions on this machine stalled: at a permission dialog, or at a
languette denial. Imported, never run directly; stdlib only. bin/stall-report
prints it, lib/needs_a_hand.py turns the long waits into items.

Three records, none of which says it alone:

  metrics/permission-requests/  one row per dialog opened (the state repo;
                                hooks/permission-request-log.py). Not the
                                answer, not the wait.
  the session's transcript      the call's tool_use and tool_result. The
                                result's permissionDecision.source says who
                                settled it (user_*: a person; config, hook:
                                nobody), and the PreToolUse hook's reason for
                                asking sits beside it.
  languette's decisions.jsonl   every verdict, kept about a day and a half.

The wait is the dialog's opening to the tool_result, so for an approved
command it includes the command's own run time. A dialog opened on another
machine has its row here and its transcript there: counted, not joined.
A question the agent asked (AskUserQuestion, ExitPlanMode) opens a dialog
too; it is kept apart, since asking was the point.

CLAUDE_PROJECTS points tests at a fixture transcripts root; the registry's
seams are lib/sidlive.py's."""
import glob
import json
import os
import re
import time
from collections import Counter

import jsonl
import sidlive
import state
import when

DAY = 86400
QUESTIONS = ("AskUserQuestion", "ExitPlanMode")
LOOKBACK = 14 * DAY   # how long before the window a dialog answered inside it may have opened
LEAD = 600            # seconds a call may sit before its dialog opens (the classifier runs first)
SLACK = 1.5           # the hook stamps whole seconds
COARSE = 1 << 18      # bytes: the binary search in a transcript stops here
BASH_CAP = 120        # seconds a Bash call may run when it names no timeout
STAMP = re.compile(rb'"timestamp":\s*"(20[0-9T:.\-]+Z)"')
USE_ID = re.compile(rb'"tool_use_id":\s*"([^"]+)"')
HOOK_ID = re.compile(rb'"toolUseID":\s*"([^"]+)"')
REASON = re.compile(r"([a-z][a-z0-9-]+): ")


class OutOfTime(Exception):
    pass


class Clock:
    """Raises OutOfTime once budget seconds are spent; None never does."""

    def __init__(self, budget=None):
        self.end = None if budget is None else time.monotonic() + budget

    def check(self):
        if self.end is not None and time.monotonic() > self.end:
            raise OutOfTime("the transcript join ran past its time budget")


def _epoch(s):
    try:
        return when.epoch(s)
    except (AttributeError, TypeError, ValueError):
        return None


def project(cwd):
    """The repo a session works in: its folder's name, a worktree's under its repo."""
    root = str(cwd or "").split("/.claude/worktrees/")[0].rstrip("/")
    return os.path.basename(root) or "?"


def hm(seconds):
    """45s, 41m, 6h40."""
    s = max(0, int(seconds))
    if s < 60:
        return f"{s}s"
    return f"{s // 60}m" if s < 3600 else f"{s // 3600}h{s % 3600 // 60:02d}"


# ------------------------------------------------------------ the dialog log
def opened(state_dir, since):
    """The dialogs opened since then, oldest first, each row with its epoch as `t`."""
    d = os.path.join(state_dir, "metrics", "permission-requests")
    rows = []
    for path in glob.glob(os.path.join(d, "*.jsonl")) + glob.glob(os.path.join(d, "*", "*.jsonl")):
        try:
            if os.path.getmtime(path) < since:
                continue
            for r in jsonl.read(path):
                t = _epoch(r.get("ts")) if isinstance(r, dict) else None
                if t is not None and t >= since and r.get("session_id"):
                    rows.append({**r, "t": t})
        except OSError:
            continue
    return sorted(rows, key=lambda r: r["t"])


# ------------------------------------------------------------ transcripts
def projects_root():
    return os.environ.get("CLAUDE_PROJECTS") or os.path.join(os.path.expanduser("~"), ".claude", "projects")


def index(root, sids):
    """{name: [project dir]} for the sessions' transcripts (`<sid>.jsonl`) and
    folders (`<sid>`): one listing per project, since there can be over a thousand."""
    want = {n for s in sids for n in (s, f"{s}.jsonl")}
    found = {}
    try:
        dirs = os.listdir(root)
    except OSError:
        return found
    for d in dirs:
        try:
            names = os.listdir(os.path.join(root, d))
        except OSError:
            continue
        for n in want.intersection(names):
            found.setdefault(n, []).append(os.path.join(root, d))
    return found


def transcripts(found, sid, agent):
    """The transcript files of a session, or of one of its sub-agents."""
    if not agent:
        return [os.path.join(d, f"{sid}.jsonl") for d in found.get(f"{sid}.jsonl", ())]
    return [p for d in found.get(sid, ())
            for p in glob.glob(os.path.join(glob.escape(os.path.join(d, sid, "subagents")), "**",
                                            f"agent-{glob.escape(str(agent))}.jsonl"), recursive=True)]


def _start(f, size, t):
    """An offset in the transcript before its first row at t. Rows are appended in time order."""
    want = when.stamp(t).encode()
    lo, hi = 0, size
    while hi - lo > COARSE:
        mid = (lo + hi) // 2
        f.seek(mid)
        f.readline()
        m = None
        while m is None and f.tell() < hi:
            m = STAMP.search(f.readline())
        if m is not None and m.group(1) < want:
            lo = mid
        else:
            hi = mid
    return lo


class Calls:
    """The tool calls of one transcript made since t: `uses`, and for an id
    its result row and the reason a hook gave for asking. A result can be
    megabytes, so only the ones asked for are parsed."""

    def __init__(self, path, t, tools, clock):
        self.uses, self._results, self._asks = [], {}, {}
        self.f = open(path, "rb")
        pos = _start(self.f, os.path.getsize(path), t)
        self.f.seek(pos)
        if pos:
            pos += len(self.f.readline())
        for n, line in enumerate(self.f):
            if n % 256 == 0:
                clock.check()
            if b'"tool_use"' in line:
                self._use(line, tools)
            elif b'"tool_result"' in line and b'"tool_use_id"' in line:
                for m in USE_ID.finditer(line):
                    self._results.setdefault(m.group(1).decode(), pos)
            elif b'PreToolUse' in line and b'\\"ask\\"' in line:
                m = HOOK_ID.search(line)
                if m:
                    self._asks.setdefault(m.group(1).decode(), []).append(pos)
            pos += len(line)

    def _use(self, line, tools):
        try:
            row = json.loads(line)
        except ValueError:
            return
        t = _epoch(row.get("timestamp"))
        content = (row.get("message") or {}).get("content")
        if t is None or not isinstance(content, list):
            return
        for b in content:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in tools:
                self.uses.append({"t": t, "id": b.get("id"), "tool": b["name"], "input": b.get("input")})

    def _row(self, pos):
        self.f.seek(pos)
        try:
            return json.loads(self.f.readline())
        except ValueError:
            return {}

    def result(self, call):
        """{"t", "source", "code", "denial"} for an answered call, else None."""
        pos = self._results.get(call)
        if pos is None:
            return None
        row = self._row(pos)
        d = row.get("permissionDecision")
        d = d if isinstance(d, dict) else {}
        return {"t": _epoch(row.get("timestamp")), "source": str(d.get("source") or ""),
                "code": str(d.get("reasonCode") or ""), "denial": str(row.get("toolDenialKind") or "")}

    def asked_by(self, call):
        """The hook reason's leading name (languette opens with its guard's), "a hook", or ""."""
        for pos in self._asks.get(call, ()):
            try:
                out = json.loads((self._row(pos).get("attachment") or {}).get("stdout") or "")
                out = out["hookSpecificOutput"]
                if out.get("permissionDecision") == "ask":
                    m = REASON.match(str(out.get("permissionDecisionReason") or ""))
                    return m.group(1) if m else "a hook"
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        return ""


def _alike(row, use):
    """How many of the dialog's logged input fields open as the call's do. The
    log masks secrets and cuts long strings, so whole values cannot be compared."""
    a, b = row.get("input"), use["input"]
    if not isinstance(a, dict) or not isinstance(b, dict):
        return 0
    return sum(1 for k, v in a.items() if k in b and str(v)[:40] == str(b[k])[:40])


def _match(row, calls, taken):
    """The call the dialog was opened for: same tool, made before it, unanswered at the time."""
    best = None
    for u in calls.uses:
        if u["tool"] != row.get("tool") or u["id"] in taken or u["t"] > row["t"] + SLACK:
            continue
        res = calls.result(u["id"])
        if res and res["t"] is not None and res["t"] < row["t"] - SLACK:
            continue
        rank = (_alike(row, u), u["t"])
        if best is None or rank > best[0]:
            best = (rank, u, res)
    return best[1:] if best else (None, None)


def _matched(path, rows, clock):
    """(calls, [(row, use, result)]) for one transcript's dialogs. Read from
    just before the first; from further back when a dialog has no call there:
    of several calls made at once, the second's dialog opens only when the
    first is answered, which can be a day later."""
    tools = {r.get("tool") for r in rows}
    for lead in (LEAD, LOOKBACK):
        calls, taken, out = Calls(path, rows[0]["t"] - lead, tools, clock), set(), []
        for r in rows:
            use, res = _match(r, calls, taken)
            if use:
                taken.add(use["id"])
            out.append((r, use, res))
        if lead == LOOKBACK or all(use for _, use, _ in out):
            return calls, out
        calls.f.close()


def _cause(row, call, res, calls, guards):
    """languette's guard, "a settings rule", or "no rule"."""
    by = (calls.asked_by(call) if call else "") or (guards.get(call, "") if call else "")
    if by:
        return by
    code = res["code"] if res else ""
    return "a settings rule" if "rule:" in code else "no rule"


def join(rows, guards, since, clock, root=None, live=()):
    """(dialogs, elsewhere): each row whose dialog was opened and left, or was
    settled, since then; and how many permission dialogs have no transcript on
    this machine. live: the sessions at a dialog now, whose open one is kept
    however old it is; a stopped session writes nothing, so its transcript is
    as old as its wait.

    A dialog: {"t", "call", "session", "agent", "project", "tool", "question", "cause",
    "wait" (None while unanswered), "end", "by" ("hand" | "nobody" | None),
    "cap" (seconds of the wait the call's own run may explain)}."""
    groups, out, elsewhere = {}, [], 0
    for r in rows:
        groups.setdefault((os.path.basename(str(r["session_id"])), r.get("agent_id")), []).append(r)
    found = index(root or projects_root(), {sid for sid, _ in groups}) if groups else {}
    for (sid, agent), rs in groups.items():
        clock.check()
        paths = transcripts(found, sid, agent)
        if not paths:
            elsewhere += sum(1 for r in rs if r["t"] >= since and r.get("tool") not in QUESTIONS)
            continue
        path = max(paths, key=os.path.getmtime)
        if os.path.getmtime(path) < since and sid not in live:
            continue  # nothing in it was settled since
        calls, pairs = _matched(path, rs, clock)
        with calls.f:
            for r, use, res in pairs:
                call = use["id"] if use else None
                end = res["t"] if res else None
                if (end if end is not None else r["t"]) < since and (end is not None or sid not in live):
                    continue
                nobody = res and res["source"] and not res["source"].startswith("user")
                ti = use["input"] if use and isinstance(use["input"], dict) else {}
                ms = ti.get("timeout")
                out.append({"t": r["t"], "call": call, "session": sid, "agent": agent, "project": project(r.get("cwd")),
                            "tool": r.get("tool"), "question": r.get("tool") in QUESTIONS,
                            "cause": _cause(r, call, res, calls, guards),
                            "wait": max(0, end - r["t"]) if end is not None else None, "end": end,
                            "by": ("nobody" if nobody else "hand") if end is not None else None,
                            "cap": (ms / 1000 if isinstance(ms, (int, float)) else BASH_CAP)
                            if r.get("tool") == "Bash" else 0})
    return out, elsewhere


# ------------------------------------------------------------ languette
def languette_paths():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    path = os.path.join(base, "languette", "decisions.jsonl")
    return [path + ".1", path]


def languette(paths=None):
    """({"since", "deny", "ask", "guards": {guard: Counter}, "rows"}, {call: the
    guard that asked}) over the record as it stands. rows: one (call, t,
    session, tool, verdict, guard) per guard that denied or asked."""
    out = {"since": None, "deny": 0, "ask": 0, "guards": {}, "rows": []}
    calls = {}
    for path in paths or languette_paths():
        try:
            f = open(path, "rb")
        except OSError:
            continue
        with f:
            for line in f:
                first = out["since"] is None
                if not first and b'"deny"' not in line and b'"ask"' not in line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(r, dict):
                    continue
                if first:
                    out["since"] = _epoch(r.get("t"))
                verdict = r.get("verdict")
                if verdict not in ("deny", "ask"):
                    continue
                out[verdict] += 1
                for x in r.get("findings") or []:
                    if isinstance(x, dict) and x.get("decision") == verdict:
                        g = str(x.get("guard"))
                        out["guards"].setdefault(g, Counter())[verdict] += 1
                        out["rows"].append((str(r.get("call") or f"{r.get('session')} {r.get('t')}"), r.get("t"),
                                            r.get("session"), r.get("tool"), verdict, g))
                        if verdict == "ask" and r.get("call"):
                            calls.setdefault(r["call"], g)
    return out, calls


# ------------------------------------------------------------ now
def waiting(now):
    """This machine's sessions stopped at a dialog, longest wait first, from
    the client's own registry: {"session", "project", "wait", "question"}.
    A session whose sub-agent is at a dialog reads as waiting too."""
    reg = os.environ.get("CLAUDE_SESSIONS_DIR") or state.sessions_dir()
    sidlive.reread()
    out = {}
    for e in state._registry(reg):
        sid = e.get("sessionId")
        if e.get("status") != "waiting" or not isinstance(sid, str) or sidlive.verdict(sid) != "waiting":
            continue
        ms = e.get("statusUpdatedAt")
        since = ms / 1000 if isinstance(ms, (int, float)) else now
        if sid not in out or since > out[sid]["t"]:
            out[sid] = {"session": sid, "project": project(e.get("cwd")), "t": since,
                        "wait": max(0, now - since), "question": e.get("waitingFor") == "input needed"}
    return sorted(out.values(), key=lambda w: -w["wait"])


def gather(state_dir, days=1, now=None, budget=None, root=None):
    """{"now", "waiting", "dialogs", "elsewhere", "languette"} for the last
    `days`. root is the transcripts root, projects_root() when None."""
    now = time.time() if now is None else now
    clock = Clock(budget)
    since = now - days * DAY
    lang, guards = languette()
    rows = opened(state_dir, since - LOOKBACK) if state_dir else []
    at = waiting(now)
    dialogs, elsewhere = join(rows, guards, since, clock, root, {w["session"] for w in at})
    for w in at:
        mine = [d for d in dialogs if d["session"] == w["session"] and d["wait"] is None]
        w["cause"] = max(mine, key=lambda d: d["t"])["cause"] if mine else "not on record"
    return {"now": now, "waiting": at, "dialogs": dialogs, "elsewhere": elsewhere, "languette": lang}


def by_hand(rep, days):
    """The permission dialogs a person settled in the last `days`; a question is not one."""
    return [d for d in rep["dialogs"] if d["by"] == "hand" and not d["question"]
            and d["end"] >= rep["now"] - days * DAY]


def overdue(rep, floor):
    """The permission dialogs that sat over `floor` seconds with nobody
    answering: answered late, settled by no one (less the call's own run), or
    open now. Each with its wait filled in. A waiting session whose dialog is
    not in the log still counts, on the registry's word."""
    at = {w["session"] for w in rep["waiting"]}
    logged = {d["session"] for d in rep["dialogs"] if d["wait"] is None}
    out = [{**w, "end": None} for w in rep["waiting"]
           if not w["question"] and w["session"] not in logged and w["wait"] > floor]
    for d in rep["dialogs"]:
        if d["question"]:
            continue
        wait = d["wait"]
        if wait is None:
            if d["session"] not in at:
                continue  # the session ended at the dialog: how long it stood is not on record
            wait = rep["now"] - d["t"]
        if wait - (d["cap"] if d["by"] == "nobody" else 0) > floor:
            out.append({**d, "wait": wait})
    return out


def headline(rep):
    """The one-line summary, "" when there is nothing to report."""
    parts = []
    at = [w for w in rep["waiting"] if not w["question"]]
    if at:
        names = ", ".join(f"{w['project']} {hm(w['wait'])}" for w in at[:4]) + (f", +{len(at) - 4}" if at[4:] else "")
        parts.append(f"{len(at)} session{'' if len(at) == 1 else 's'} at a dialog now ({names})")
    hand = by_hand(rep, 1)
    if hand:
        parts.append(f"24h: {len(hand)} dialog{'' if len(hand) == 1 else 's'} answered by hand, "
                     f"{hm(sum(d['wait'] for d in hand))} waited")
    lang = rep["languette"]
    if lang["deny"] or lang["ask"]:
        top = sorted(lang["guards"].items(), key=lambda g: (-sum(g[1].values()), g[0]))[:2]
        parts.append(f"languette: {lang['deny']} denied, {lang['ask']} asked ("
                     + ", ".join(f"{g.removeprefix('guard-')} {sum(c.values())}" for g, c in top) + ")")
    return "Stalls: " + " · ".join(parts) if parts else ""
