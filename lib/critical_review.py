"""One metrics row per critical review: what it cost and what it produced.

Two writers, one row shape, one home:
  - the Stop hook (stop-continuity.py) finds every `/critical-review` the
    user typed in the session's transcript; the review runs from that
    command to the next human prompt, sub-agents spawned inside it included;
  - `prt spent` writes one for each review prt dispatched to a sub-agent,
    priced from that agent's transcript.

Rows land in <state>/metrics/critical-review/<xx>/<session_id>.jsonl,
sharded like sessions/ (lib/state.py state_shard_path). The Stop
hook recomputes its rows (by=user) from the transcript every time it fires;
prt's rows are keyed by agent id. Either rewrite replaces its own rows and
keeps the other's, under a lock on the file. Imported; its one direct use is
`critical_review.py reviewer <PR> [--coder <model>]`, which the skill runs to
learn the coder's families and the family an independent review would take;
the review itself runs on the session's model (the row's `model`), and the
rows read that printed line back from the transcript. Stdlib only.
"""
import collections
import datetime
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import claude_costing  # noqa: E402
import gitrun  # noqa: E402
import jsonl  # noqa: E402
import lock  # noqa: E402
import state  # noqa: E402
import when  # noqa: E402

MARK = b"<command-name>/critical-review</command-name>"
COMMAND = re.compile(r"^\s*(?:<command-message>[^<]*</command-message>\s*)?"
                     r"<command-name>/critical-review</command-name>\s*"
                     r"(?:<command-args>(.*?)</command-args>)?", re.S)
# Not the user speaking: hand-backs and injected content the harness queues.
QUEUED = re.compile(r"^\s*<(task-notification|agent-message|system-reminder|local-command)")
HEADINGS = (("fixed", "Fixed"), ("look_at", "Look at"), ("reversed", "Reversed"),
            ("pencil", "Pencil"), ("decide", "Decide"))
# `**Fixed**`, `**Fixed** (commit abc)`, `## Fixed`, `Fixed:` -- not `**Fixed now**`.
_NAMES = "Fixed|Look at|Reversed|Pencil|Decide"
HEADING = re.compile(rf"^\s{{0,3}}(?:#{{1,6}}\s*)?(?:\*\*\s*({_NAMES})\s*:?\s*\*\*(?:[\s:(—-].*)?"
                     rf"|({_NAMES})\s*:?\s*)$|^\s{{0,3}}#{{1,6}}\s+({_NAMES})\b.*$", re.I)
# A count given outright, as prt's fixer record does: `fixed: 2`, `pencil: 0`.
COUNT = re.compile(r"^\s{0,3}(fixed|look[ _]at|reversed|pencil|decide)\s*:\s*(\d+)\s*$", re.I)
ITEM = re.compile(r"^\s?(?:[-*+]|\d+[.)])\s+(.*\S)")
# `- None.`, `- None new; the PR's defaults stand.`: an empty list said in words.
NONE = re.compile(r"^[\W_]*(none|nothing|n/a)\b(?!\s+(?:of|stops|prevents)\b)", re.I)
USAGE = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


FAMILIES = ("fable", "opus", "sonnet", "haiku")
# What each tier runs on when the caller names no model (the CI workflow's
# defaults); the deep tier is also what a review typed in a session takes.
TIER_FAMILY = {"deep": "opus", "default": "sonnet"}
# `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
TRAILER = re.compile(r"^co-authored-by:\s*(.*?)\s*<[^>]*anthropic[^>]*>", re.I | re.M)
# The line `reviewer` prints, which the row reads back from the review's window.
CHOSEN = re.compile(r"^coder=(\S+) reviewer=(\w+)", re.M)


def family(name):
    """sonnet, opus, fable or haiku from a model id or trailer name; else None."""
    low = (name or "").lower()
    return next((f for f in FAMILIES if f in low), None)


def coders(text):
    """How often each family is named in the Co-Authored-By trailers of text."""
    return collections.Counter(f for f in map(family, TRAILER.findall(text or "")) if f)


def pick_reviewer(present, tier="deep", tier_family=None):
    """(reviewer, note), by the CI review's rules (mark-brannan/.github
    claude-review.yml, whose tier step this ports). The tier names a family
    (tier_family; TIER_FAMILY's when None) and a switch goes up, never down,
    and only on the deep tier: the tier's family stands while it coded none of
    the PR; else the first of (opus, fable) that coded none of it, Fable's
    tier stepping to Opus first; when both coded it, the least present. The
    default tier's family stands whoever coded the PR, except that Haiku
    reviews no PR another family coded: Sonnet stands in."""
    fam = tier_family or TIER_FAMILY[tier]
    note = "" if present else "no trailer names the coder; pass --coder"
    if tier != "deep":
        if fam == "haiku" and any(present.get(f) for f in ("fable", "opus", "sonnet")):
            return "sonnet", "Haiku reviews no PR another family coded; Sonnet stands in"
        return fam, note
    if not present.get(fam):
        return fam, note
    order = ("fable", "opus") if fam == "fable" else ("opus", "fable")
    free = [f for f in order if not present.get(f)]
    if free:
        return free[0], ""
    least = min(order, key=lambda f: present[f])
    return least, f"every family of ({', '.join(order)}) coded this PR; {least} is the least present"


def pr_text(pr):
    """Body and commit messages of the PR named by a URL, owner/repo#n, #n or n
    (repo from the cwd), via gh; None when gh cannot read it."""
    m = re.match(r"([\w.-]+/[\w.-]+)#(\d+)$", pr or "")
    args = [m[2], "-R", m[1]] if m else [(pr or "").lstrip("#")]
    try:
        p = subprocess.run(["gh", "pr", "view", *args, "--json", "body,commits"],
                           capture_output=True, text=True, timeout=15)
        d = json.loads(p.stdout) if p.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(d, dict):
        return None
    return (d.get("body") or "") + "\n" + "\n".join(
        (c.get("messageHeadline") or "") + "\n" + (c.get("messageBody") or "")
        for c in d.get("commits") or [])


def chosen(evs):
    """{coder_model, reviewer_model} from the last `reviewer` line the review
    printed: fixed when the review started, no network. Null without one."""
    found = (None, None)
    for e in evs:
        content = (e.get("message") or {}).get("content") if e.get("type") == "user" else None
        for b in content if isinstance(content, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                m = CHOSEN.search(text_of(b.get("content")))
                found = (m[1], m[2]) if m else found
    return dict(zip(("coder_model", "reviewer_model"), found))


def events(path):
    return [e for e in jsonl.read(path) if isinstance(e, dict)]


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content
                       if isinstance(b, dict) and b.get("type") == "text")
    return ""


def command_args(e):
    """The /critical-review command's args, or None when e is not that command."""
    if e.get("type") != "user" or e.get("isMeta"):
        return None
    m = COMMAND.match(text_of((e.get("message") or {}).get("content")))
    return None if m is None else (m.group(1) or "").strip()


def human_prompt(e):
    """A prompt the user typed, which ends the review before it."""
    if e.get("type") != "user" or e.get("isMeta"):
        return False
    origin = (e.get("origin") or {}).get("kind")
    if origin is not None:
        return origin == "human"
    content = (e.get("message") or {}).get("content")
    if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result"
                                         for b in content):
        return False
    text = text_of(content)
    return bool(text.strip()) and not QUEUED.match(text)


def stamp(ts):
    try:
        return when.parse(ts)
    except (AttributeError, ValueError):
        return None


def _key(word):
    word = word.lower().replace("_", " ")
    return next(k for k, name in HEADINGS if name.lower() == word)


def summary_counts(text):
    """Item counts under the summary headings, or a count given outright;
    a heading not found is None. Unindented prose ends a heading's list."""
    counts = dict.fromkeys(k for k, _ in HEADINGS)
    cur = None
    for ln in text.splitlines():
        c = COUNT.match(ln)
        if c:
            counts[_key(c[1])], cur = int(c[2]), None
            continue
        h = HEADING.match(ln)
        if h:
            cur = _key(next(g for g in h.groups() if g))
            counts[cur] = 0
            continue
        item = ITEM.match(ln)
        if item:
            if cur and not NONE.match(item.group(1)):
                counts[cur] += 1
        elif ln.strip() and not ln[:1].isspace():
            cur = None
    return counts


def last_summary(evs):
    """Counts from the last assistant message that carries a summary heading."""
    texts = collections.OrderedDict()
    for e in evs:
        if e.get("type") != "assistant":
            continue
        m = e.get("message") or {}
        mid = m.get("id") or e.get("uuid")
        texts[mid] = texts.get(mid, "") + text_of(m.get("content")) + "\n"
    for text in reversed(list(texts.values())):
        c = summary_counts(text)
        if any(v is not None for v in c.values()):
            return c
    return dict.fromkeys(k for k, _ in HEADINGS)


def most_common(values):
    values = [v for v in values if v and v != "<synthetic>"]
    return collections.Counter(values).most_common(1)[0][0] if values else None


def tool_ids(evs):
    return {b.get("id") for e in evs if e.get("type") == "assistant"
            for b in ((e.get("message") or {}).get("content") or [])
            if isinstance(b, dict) and b.get("type") == "tool_use"}


def agent_id(path):
    """The id in an `agent-<id>.jsonl` transcript's name."""
    return os.path.basename(path)[:-len(".jsonl")].removeprefix("agent-")


def unread(what):
    print(f"critical_review: {what}; the cost may read low", file=sys.stderr)


def subagents(transcript, spawned, agent=None):
    """[(path, events)] of every sub-agent transcript under the session's
    `transcript` that a tool call in `spawned` started or whose parent is
    `agent`, and the ones those started in turn, each once. A meta file names
    the call (toolUseId) or, for an agent an agent started, that agent
    (parentAgentId). What cannot be read is said on stderr."""
    base = transcript[:-len(".jsonl")] if transcript.endswith(".jsonl") else transcript
    root = os.path.join(base, "subagents")
    by_call, by_parent = {}, {}
    for d, _, files in os.walk(root):
        for f in files:
            path = os.path.join(d, f)
            if (f.startswith("agent-") and f.endswith(".jsonl") and agent_id(f) != agent
                    and f[:-len(".jsonl")] + ".meta.json" not in files):
                unread(f"no meta file for {path}, so what started it is unknown")
            if not f.endswith(".meta.json"):
                continue
            try:
                with open(path) as fh:
                    meta = json.load(fh)
                call, parent = meta.get("toolUseId"), meta.get("parentAgentId")
            except (OSError, ValueError, AttributeError):
                unread(f"unreadable meta file {path}")
                continue
            child = path[:-len(".meta.json")] + ".jsonl"
            if call:
                by_call.setdefault(call, []).append(child)
            if parent:
                by_parent.setdefault(parent, []).append(child)
    found, seen, todo = [], {agent}, [(spawned, agent)]
    while todo:
        calls, parent = todo.pop()
        for p in [p for c in calls for p in by_call.get(c, [])] + by_parent.get(parent, []):
            if agent_id(p) in seen:
                continue
            seen.add(agent_id(p))
            try:
                evs = events(p)
            except OSError:
                unread(f"no readable transcript {p}")
                continue
            found.append((p, evs))
            todo.append((tool_ids(evs), agent_id(p)))
    return found


def measure(main, subs):
    """The row's cost and shape fields, from the review's own events and its sub-agents'."""
    msgs, calls = {}, set()
    for evs in [main] + [s for _, s in subs]:
        for e in evs:
            claude_costing.add_usage(e, msgs)
        calls |= tool_ids(evs)
    times = [t for t in (stamp(e.get("timestamp")) for e in main) if t]
    asst = [e for e in main if e.get("type") == "assistant"]
    row = {"model": most_common((e.get("message") or {}).get("model") for e in asst),
           # Claude Code stamps each assistant event with the session's effort level.
           "effort": most_common(e.get("effort") for e in asst)}
    for k in USAGE:
        row[k] = sum(u[k] for u in msgs.values())
    row.update({"usd": round(claude_costing.price(msgs), 4), "turns": len(msgs), "tool_calls": len(calls),
                "subagents": len(subs),
                "wall_s": round((max(times) - min(times)).total_seconds()) if times else None})
    return row


def origin_repo(cwd):
    p = gitrun.run("-C", cwd or ".", "remote", "get-url", "origin", timeout=10)
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", p.stdout.strip())
    return f"{m[1]}/{m[2]}" if p.returncode == 0 and m else None


def pr_of(args, cwd):
    """(owner/repo#n, guessed). A bare number is resolved against cwd's origin,
    which is a guess; anything unreadable is (None, False)."""
    m = re.search(r"github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)", args or "")
    if m:
        return f"{m[1]}/{m[2]}#{m[3]}", False
    m = re.match(r"([\w.-]+)/([\w.-]+)#(\d+)\b", args or "")
    if m:
        return f"{m[1]}/{m[2]}#{m[3]}", False
    m = re.match(r"#?(\d+)\b", args or "")
    if m:
        repo = origin_repo(cwd)
        return (f"{repo}#{m[1]}", True) if repo else (None, True)
    return None, False


def session_rows(sid, transcript, cwd):
    """One row per /critical-review the user typed in this transcript."""
    evs = events(transcript)
    rows = []
    starts = [i for i, e in enumerate(evs) if command_args(e) is not None]
    for i in starts:
        cmd = evs[i]
        end = next((j for j in range(i + 1, len(evs)) if human_prompt(evs[j])), len(evs))
        window = evs[i:end]
        pr, guessed = pr_of(command_args(cmd), cmd.get("cwd") or cwd)
        meta = {"ts": cmd.get("timestamp"), "session_id": sid, "review_id": cmd.get("uuid"),
                "pr": pr, "pr_guessed": guessed, "by": "user", "run": None}
        subs = subagents(transcript, tool_ids(window))
        rows.append({**meta, **chosen(window), **measure(window, subs), **last_summary(window)})
    return rows


def agent_row(transcript, pr, run, sid=""):
    """The row for one review prt dispatched: the agent's whole transcript,
    and those of every agent it started."""
    evs = events(transcript)
    name = os.path.basename(transcript)[:-len(".jsonl")]
    parent = transcript.split(os.sep + "subagents" + os.sep)[0]
    sid = sid or next((e.get("sessionId") for e in evs if e.get("sessionId")), "") \
        or (os.path.basename(parent) if parent != transcript else "")
    meta = {"ts": next((e.get("timestamp") for e in evs if e.get("timestamp")), None),
            "session_id": sid, "review_id": name, "pr": pr, "pr_guessed": False,
            "by": "prt", "run": run}
    subs = subagents(parent + ".jsonl", tool_ids(evs), agent_id(transcript)) if parent != transcript else []
    return {**meta, **chosen(evs), **measure(evs, subs), **last_summary(evs)}


def path_for(sid):
    sid = sid or "_"
    return state.state_shard_path(f"{state.state_dir()}/metrics/critical-review", f"{sid}.jsonl", sid)


def merge(path, rows, drop):
    """Rewrite path under its lock: existing rows drop() matches go, rows are added."""
    if not rows and not os.path.exists(path):
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with lock.locked(path) as fd:
        old = b""
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            old += chunk
        keep = []
        for ln in old.decode("utf-8", "surrogateescape").splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                r = None
            if ln.strip() and not (isinstance(r, dict) and drop(r)):
                keep.append(ln)
        data = "".join(x + "\n" for x in keep + [json.dumps(r, separators=(",", ":")) for r in rows])
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        buf = memoryview(data.encode("utf-8", "surrogateescape"))
        while buf:
            buf = buf[os.write(fd, buf):]


def record_session(sid, transcript, cwd):
    """The Stop hook's half: recompute this session's by=user rows."""
    with open(transcript, "rb") as f:
        if MARK not in f.read():
            return
    merge(path_for(sid), session_rows(sid, transcript, cwd), lambda r: r.get("by") == "user")


def save_agent(row):
    """prt's half: write (or replace) the row agent_row built for one review."""
    merge(path_for(row["session_id"]), [row],
          lambda r: r.get("by") == "prt" and r.get("review_id") == row["review_id"])


def main(argv):
    """`reviewer <PR> [--coder <model>] [--tier default|deep] [--tier-model <model>]`:
    print the coder's families and the reviewer's. The excluded set is --coder
    plus the PR's trailer families. A review typed in a session is deep."""
    usage = ("usage: critical_review.py reviewer <PR> [--coder <model>] "
             "[--tier default|deep] [--tier-model <model>]")
    if len(argv) < 2 or argv[0] != "reviewer" or len(argv) % 2:
        sys.exit(usage)
    opts = dict(zip(argv[2::2], argv[3::2]))
    if len(opts) != len(argv[2:]) // 2 or set(opts) - {"--coder", "--tier", "--tier-model"}:
        sys.exit(usage)
    tier = opts.get("--tier", "deep")
    if tier not in TIER_FAMILY:
        sys.exit(f"--tier {tier}: not a tier ({', '.join(TIER_FAMILY)})")
    for flag in ("--coder", "--tier-model"):
        if flag in opts and not family(opts[flag]):
            sys.exit(f"{flag} {opts[flag]}: not a model family ({', '.join(FAMILIES)})")
    present = collections.Counter()
    if "--coder" in opts:
        present[family(opts["--coder"])] += 1
    text = pr_text(argv[1])
    if text is None and "--coder" not in opts:
        sys.exit(f"gh could not read {argv[1]}")
    present += coders(text)
    reviewer, note = pick_reviewer(present, tier, family(opts.get("--tier-model")))
    print(f"coder={','.join(sorted(present)) or 'unknown'} reviewer={reviewer}"
          + (f" ({note})" if note else ""))


if __name__ == "__main__":
    main(sys.argv[1:])
