"""GitHub API quota: what each hourly budget has left, how fast it is going,
and which tool on this machine was calling. Imported by bin/github-meter
(writes readings), bin/metrics-db (loads them) and the session-start hook.

Two budgets, each shared by every machine and session: `user`, the human's own
login, and `app`, the agent App's installation. Each has a REST (`core`) and a
GraphQL (`graphql`) allowance that resets an hour after its first use.

Files, local to the machine, one per UTC day under ~/.local/state/github-limits:
  meter/<day>.jsonl  {"at":...,"who":"app","resource":"graphql","used":287,"limit":6550,"reset":1797781098}
  calls/<day>.jsonl  {"at":...,"who":"app","caller":"prt","call":"api graphql"}   (bin/gh writes these)
Stdlib only.
"""
import collections
import datetime as dt
import glob
import os

import jsonl
import when
from status import FAIL, OK, WARN

RESOURCES = ("core", "graphql")
ANON_LIMIT = 60  # GitHub's REST limit with no login; a reading at or under it is not an identity's
KEEP_DAYS = 100  # past the dashboard's 12 weekly windows
# Thresholds, a first guess to tune on real readings.
WARN_USED = 0.8     # this much gone is worth a word whatever the rate
PROJECT_FROM = 0.2  # below this a burst says little about the hour
RATE_SECS = 15 * 60
FRESH_SECS = 20 * 60
UNSEEN = "not seen on this machine"


def root():
    return os.path.join(os.path.expanduser("~"), ".local", "state", "github-limits")


def read(kind, since=""):
    """Rows of meter/ or calls/ stamped at or after since, oldest first."""
    out = []
    for p in sorted(glob.glob(os.path.join(root(), kind, "*.jsonl"))):
        if os.path.basename(p)[:10] < since[:10]:
            continue
        try:
            out += [r for r in jsonl.read(p) if isinstance(r, dict) and str(r.get("at", "")) >= since]
        except OSError:
            continue
    return sorted((r for r in out if r.get("at")), key=lambda r: r["at"])


def prune(today):
    """Drop day files older than KEEP_DAYS."""
    cut = (today - dt.timedelta(days=KEEP_DAYS)).isoformat()
    for p in glob.glob(os.path.join(root(), "*", "????-??-??.jsonl")):
        if os.path.basename(p)[:10] < cut:
            os.unlink(p)


def signed_in(resources):
    """False for GitHub's answer to a call with no login: no GraphQL at all."""
    return (resources.get("graphql") or {}).get("limit", 0) > 0


def pools(meter):
    """{(who, resource): [reading, ...]}, oldest first; a malformed row is skipped."""
    out = collections.defaultdict(list)
    for r in meter:
        if all(isinstance(r.get(k), int) for k in ("used", "limit", "reset")) and r["limit"] > ANON_LIMIT:
            out[(r.get("who"), r.get("resource"))].append(r)
    return out


def spends(rows):
    """[(from_at, to_at, points)] between neighbouring readings of one pool. Across a
    reset only the new window's use is known, so that step is a floor."""
    out = []
    for a, b in zip(rows, rows[1:]):
        same = abs(a["reset"] - b["reset"]) < 60 and b["used"] >= a["used"]
        out.append((a["at"], b["at"], b["used"] - a["used"] if same else b["used"]))
    return out


def resource_of(call):
    """Which allowance a gh call draws on. gh's own pr/issue/repo commands are mostly
    GraphQL; a few calls REST underneath, so this is the usual case, not a promise."""
    words = (call or "").split()
    if words[:2] == ["api", "graphql"]:
        return "graphql"
    return "graphql" if words[:1] and words[0] in ("pr", "issue", "repo", "project", "status") else "core"


def attribute(meter, calls):
    """[{at, who, resource, caller, calls, points}], one per caller per step between
    readings. A step's points are split evenly over the calls made in it, an
    estimate; a step with no call here is UNSEEN (another machine, CI, an MCP server)."""
    by = collections.defaultdict(list)
    for c in calls:
        by[(c.get("who"), resource_of(c.get("call")))].append((c["at"], c.get("caller") or "?"))
    out = []
    for pool, rows in pools(meter).items():
        mine, i = by.get(pool, []), 0
        for a, b, points in spends(rows):
            while i < len(mine) and mine[i][0] <= a:
                i += 1
            seen = collections.Counter()
            while i < len(mine) and mine[i][0] <= b:
                seen[mine[i][1]] += 1
                i += 1
            n = sum(seen.values())
            for caller, k in (seen or {UNSEEN: 0}).items():
                p = points * k / n if n else points
                if p or k:
                    out.append({"at": b, "who": pool[0], "resource": pool[1], "caller": caller, "calls": k, "points": p})
    return out


def outlook(rows, now):
    """One pool's state at epoch now: status, share used, and `out_at` (epoch) when the
    recent rate would empty it before the reset. None without a fresh reading."""
    last = rows[-1] if rows else None
    if not last or now - when.epoch(last["at"]) > FRESH_SECS or last["reset"] <= now:
        return None
    share = last["used"] / last["limit"]
    recent = [r for r in rows if abs(r["reset"] - last["reset"]) < 60
              and when.epoch(last["at"]) - when.epoch(r["at"]) <= RATE_SECS]
    secs = when.epoch(last["at"]) - when.epoch(recent[0]["at"])
    rate = max(last["used"] - recent[0]["used"], 0) / secs if secs else 0
    out_at = when.epoch(last["at"]) + (last["limit"] - last["used"]) / rate if rate else None
    if out_at is None or out_at >= last["reset"] or share < PROJECT_FROM:
        out_at = None
    status = FAIL if share >= 1 else WARN if share >= WARN_USED or out_at else OK
    return {"status": status, "share": share, "used": last["used"], "limit": last["limit"],
            "per_min": rate * 60, "out_at": out_at, "reset": last["reset"]}


def warning(now):
    """One line on the worst budget that is WARN or FAIL, naming its top caller; else None."""
    since = dt.datetime.fromtimestamp(now - 3600, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meter = read("meter", since)
    found = [(o, pool) for pool, rows in pools(meter).items() if (o := outlook(rows, now)) and o["status"] != OK]
    if not found:
        return None
    o, (who, resource) = max(found, key=lambda f: (f[0]["status"] == FAIL, f[0]["share"]))
    clock = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%H:%MZ")
    spent = collections.Counter()
    for a in attribute(meter, read("calls", since)):
        if (a["who"], a["resource"]) == (who, resource):
            spent[a["caller"]] += a["points"]
    top = f"; most from {spent.most_common(1)[0][0]}" if spent else ""
    when_out = f"at this rate empty by {clock(o['out_at'])}, " if o["out_at"] else ""
    return (f"GitHub API: {who} {resource} {o['used']:,} of {o['limit']:,} ({o['share']:.0%}), {o['status']}; "
            f"{when_out}resets {clock(o['reset'])}{top}")


def skipped_wrapper(since, sd):
    """[(at, verb, cloud)] of the writes hooks/log-gh-writes.py saw run as the user since then,
    but for the user's own: a merge, a push, a command the user was asked about."""
    cut, out = when.epoch(since), []
    for p in glob.glob(os.path.join(sd, "metrics", "gh-writes", "**", "*.jsonl"), recursive=True):
        try:
            if os.path.getmtime(p) < cut:
                continue
            out += [(r["ts"], str(r.get("verb")), bool(r.get("cloud"))) for r in jsonl.read(p)
                    if isinstance(r, dict) and r.get("as") == "user" and not r.get("asked")
                    and r.get("verb") not in ("pr merge", "git push") and str(r.get("ts") or "") >= since]
        except OSError:
            continue
    return out


def ran_as_user(now, sd=None):
    """One line when gh typed in a session ran as the user in the last day, else None
    (docs/agent-identity-spec.md, requirement 6). Two logs, no call in both: bin/gh's own
    notes, and, from the state dir sd, the writes that never reached bin/gh. A merge is
    the user's; in the notes a REST call is left out because `gh api user`, also the
    user's, is logged the same way."""
    since = dt.datetime.fromtimestamp(now - 86400, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = [(r["at"], str(r.get("call")), False) for r in read("calls", since)
            if (r.get("who"), r.get("caller")) == ("user", "session") and not r.get("asked")
            and r.get("call") not in ("pr merge", "api rest")]
    rows = sorted(rows + (skipped_wrapper(since, sd) if sd else []))
    if not rows:
        return None
    top = ", ".join(f"{call} {n:,}" for call, n in sorted(  # ties by name, not by which was seen first
        collections.Counter(c for _, c, _ in rows).items(), key=lambda x: (-x[1], x[0]))[:3])
    cloud = sum(c for _, _, c in rows)
    where = f", {cloud:,} in cloud sessions, which have no wrapper yet" if cloud else ""
    fix = "" if cloud == len(rows) else "; if that is recent, run `self-check`"
    return (f"GitHub identity: agents ran gh as the user, not the agent App, {len(rows):,} times in the last 24 h "
            f"({top}{where}), last at {rows[-1][0][:16]}Z{fix}")
