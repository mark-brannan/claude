#!/usr/bin/env python3
"""Label each prompt the user typed for friction with Haiku, beside the regex
in session-metrics.jq and never in place of it. No readout or nag reads this.

  friction-shadow.py --session ID --transcript FILE   label what has no label yet
  friction-shadow.py --report [DAYS]                  regex against shadow, 7 days by default

stop-sequence.py starts the first form detached, after the Stop's own work is
done. One run labels at most CAP prompts, and the machine has one run at a
time: a run that finds another at work, or the memory under config.json's
memory.floor_gb, leaves its prompts to the session's next Stop. Records are
one JSON line per prompt in the state repo's metrics/friction-shadow/, sharded
as metrics/friction/ is. The labels and their rules are lib/friction_shadow.md;
`guide` in a record is that file's hash, so a change of wording shows in the
data.

Off: a file named `off` in ~/.local/state/friction-shadow/, at once and for
this machine; friction_shadow.enabled in config.json, for every machine; for
one process tree, FRICTION_SHADOW=off. The model call carries that variable
and loads no settings, so the headless session it starts runs no hook and
could not start another if it did.

A failed or malformed answer writes no record. It is traced to
metrics/hook-errors/ (lib/hooktrace.py) and tried again at a later Stop,
TRIES times in all. A claude that will not start costs the prompt no try. What each call cost goes to metrics/headless-runs/
(docs/headless-run-costs.md). Always exits 0 on the Stop path.
"""
import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
sys.path[:0] = [os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"),
                os.path.expanduser("~/.claude/lib")]  # lib/libpath.py
import config  # noqa: E402
import hooktrace  # noqa: E402
import jsonl  # noqa: E402
import lock  # noqa: E402
import memfloor  # noqa: E402
import state  # noqa: E402
import when  # noqa: E402
from redaction import Unavailable, redact  # noqa: E402

NAME = "friction-shadow"
SWITCH = "FRICTION_SHADOW"
GUIDE = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib", "friction_shadow.md")
MODEL = "haiku"
CALL_SECS = 14  # the slowest of 240 measured calls took 13.1 s
CAP = 5    # model calls in one run
TRIES = 3  # calls one prompt may cost before it is left unlabelled
PROMPT_CHARS, PRIOR_CHARS, NEXT_CHARS, EXCERPT_CHARS = 4000, 1500, 400, 300

# What is not the user typing. The first line is session-metrics.jq's
# user_prompt, the second its automated_re, the third what only a user record
# (never an enqueue) can hold.
MACHINE = re.compile(
    r"\s*(?:<(?:task-notification|agent-message|cross-session-message|system-reminder)\b"
    r"|Another Claude session sent a message:|Base directory for this skill:|\[Subagent hand-back\]"
    r"|Review this change for security|You previously flagged these candidate|This item is a card from the agent|##\s|\(copy paste"
    r"|<(?:local-command|command-name|command-message|bash-|teammate-message)|Caveat: The messages below"
    r"|This session is being continued|\[Request interrupted)")
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
DECLINED = ("The user doesn't want to proceed", "The user declined")


class CallFailed(Exception):
    """The model could not be asked: the next prompt would fare no better."""


class NotStarted(CallFailed):
    """No claude to ask with: this machine's lack, so no try is counted."""


class BadAnswer(Exception):
    """It answered, and the answer is not a label."""


def local_dir():
    """This machine's own state: the off file, the locks, the failed-call counts."""
    return os.environ.get("FRICTION_SHADOW_DIR") or os.path.expanduser("~/.local/state/friction-shadow")


def enabled():
    """The switch in config.json; absent or unreadable is off, since on spends."""
    if os.environ.get(SWITCH) == "off" or os.path.exists(os.path.join(local_dir(), "off")):
        return False
    try:
        return config.get("friction_shadow.enabled") is True
    except config.ConfigError:
        return False


# ------------------------------------------------------------------ the prompts
def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def unpasted(text, paste="", code=""):
    """text without its paste blocks and code fences, each replaced as told; one
    that never closes goes to the end. Always before redact: "password:" ahead of
    a block makes redact take the block's opening mark for the value, and then
    nothing finds the block."""
    # A block is closed by the mark that carries its own attributes, where there
    # is one: a paste can hold another paste.
    for close in (r"</pasted_content\1>", r"(?:</pasted_content[^>]*>|\Z)"):
        text = re.sub(r"<pasted_content([^>]*)>.*?" + close, paste, text, flags=re.S)
    return re.sub(r"(`{3,}|~{3,}).*?(?:\1|\Z)", code, text, flags=re.S)


def for_model(text):
    return redact(unpasted(text, "[a paste, left out]", "[a code block, left out]"))


def typed(rec):
    """The text a human typed in this record, or ""."""
    if rec.get("type") == "attachment":
        a = rec.get("attachment") or {}
        if a.get("type") != "queued_command" or a.get("isMeta") or a.get("commandMode") != "prompt":
            return ""
        origin, text = a.get("origin"), text_of(a.get("prompt"))
        human = not isinstance(origin, dict) or origin.get("kind") == "human"
    else:
        if rec.get("type") != "user" or rec.get("isMeta") or rec.get("isCompactSummary"):
            return ""
        origin, text = rec.get("origin"), text_of((rec.get("message") or {}).get("content"))
        if isinstance(origin, dict):
            human = origin.get("kind") == "human"
        elif rec.get("turnOrigin"):
            human = rec["turnOrigin"] == "human"
        else:  # a script-driven session's prompts are `sdk` with no origin
            human = rec.get("promptSource") not in ("sdk", "system")
    # The harness puts its reminders ahead of what a human typed in the same
    # record, so they come off before the text is asked whose it is.
    text = REMINDER.sub("", text).strip()
    return text if human and not MACHINE.match(text) else ""


def flat(text):
    return " ".join(REMINDER.sub("", text).split())


def was_declined(rec):
    if rec.get("toolDenialKind") == "user-rejected":
        return True
    content = (rec.get("message") or {}).get("content")
    return any(isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error")
               and text_of(b.get("content")).startswith(DECLINED) for b in (content if isinstance(content, list) else ()))


def prompts(path):
    """Every prompt the human typed in the transcript, in order, each with what
    it is judged by. turn_index is its enqueue's place among the records, the
    number session-metrics.jq keys a friction event by; None without an enqueue."""
    found, said, enqueued, marks = [], [], [], []
    i = -1
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip():
                continue
            i += 1
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or rec.get("isSidechain"):
                continue
            kind = rec.get("type")
            if kind == "queue-operation":
                if rec.get("operation") == "enqueue" and isinstance(rec.get("content"), str) and rec["content"]:
                    enqueued.append((i, flat(rec["content"])))
            elif kind == "assistant":
                text = text_of((rec.get("message") or {}).get("content")).strip()
                if text:
                    said.append((i, text))
            elif kind in ("user", "attachment"):
                if kind == "user":
                    if text_of((rec.get("message") or {}).get("content")).startswith("[Request interrupted by user"):
                        marks.append((i, "interrupt"))
                    if was_declined(rec):
                        marks.append((i, "declined"))
                text = typed(rec)
                if text and rec.get("uuid"):
                    found.append({"uuid": rec["uuid"], "ts": rec.get("timestamp"), "at": i, "prompt": text})
    # An enqueue is a prompt's own only between the prompt before it (that one's
    # enqueue, where it has one: several can wait at once) and its own record; the
    # latest there, since a prompt taken back out of the queue is enqueued again,
    # less one for each later repeat of it that was waiting too.
    last, floor = -1, -1
    for n, p in enumerate(found):
        want, at = flat(p["prompt"]), p["at"]

        def same(t):
            return t == want or (len(want) >= 40 and t[:120] == want[:120])

        own = [j for j, t in enqueued if floor < j < at and same(t)]
        waiting = sum(1 for q in found[n + 1:] if same(flat(q["prompt"]))
                      and not any(at < j < q["at"] and same(t) for j, t in enqueued)) if own else 0
        enq = own[max(0, len(own) - 1 - waiting)] if own else None
        until = found[n + 1]["at"] if n + 1 < len(found) else i + 1
        came = at if enq is None else enq
        between = {m for j, m in marks if last < j < at}
        p.update(turn_index=enq, has_enqueue=enq is not None,
                 prior=for_model(next((t for j, t in reversed(said) if j < came), ""))[-PRIOR_CHARS:],
                 next=for_model(next((t for j, t in said if at < j < until), ""))[:NEXT_CHARS],
                 interrupt="interrupt" in between, declined="declined" in between)
        last, floor = at, came
    return found


def excerpt(text):
    """What is kept of a prompt: the user's own words, without what they pasted."""
    # Twice: a quoted key is known by its first line, so before a line goes, and
    # a dropped line can bring a label and its value together, so after.
    lines = redact(unpasted(text)).split("\n")
    kept = "\n".join(ln.strip() for ln in lines if not re.match(r"\s*>|\s*Stop says:", ln))
    return redact(kept.strip())[:EXCERPT_CHARS]


# ------------------------------------------------------------------ the model
def guide():
    with open(GUIDE, encoding="utf-8") as fh:
        return fh.read()


def version(text):
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def message(p):
    prompt = for_model(p["prompt"])
    if len(prompt) > PROMPT_CHARS:
        prompt = f"{prompt[:PROMPT_CHARS]} [...cut, {len(prompt) - PROMPT_CHARS} more chars]"
    yes = {True: "yes", False: "no"}
    return (f"<prior>\n{redact(p['prior'])}\n</prior>\n<prompt>\n{prompt}\n</prompt>\n<next>\n{redact(p['next'])}\n</next>\n"
            f"<facts>\ninterrupted the agent: {yes[bool(p['interrupt'])]}\n"
            f"declined a tool call: {yes[bool(p['declined'])]}\n</facts>")


def parse(answer):
    """The model's reply as labels; BadAnswer unless every measure is one the guide names."""
    m = re.search(r"\{.*\}", answer if isinstance(answer, str) else "", re.S)
    try:
        got = json.loads(m[0]) if m else None
    except ValueError:
        got = None
    if not isinstance(got, dict):
        raise BadAnswer("the reply holds no JSON object")
    f = got.get("frustration")
    if (got.get("steer") not in ("none", "correction", "override", "rebuke") or type(f) is not int or f not in (0, 1, 2)
            or got.get("target") not in ("agent", "other", "none")):
        raise BadAnswer("the reply has a label the guide does not name")
    flags = {k: got.get(k, False) for k in ("meta", "jest", "machine", "unsure")}
    if any(type(v) is not bool for v in flags.values()):
        raise BadAnswer("a flag in the reply is not true or false")
    return {"steer": got["steer"], "frustration": f, "target": got["target"], **flags,
            "note": redact(str(got.get("note") or ""))[:160]}


def claude():
    """The CLI to run. The desktop app starts its sessions without the login
    shell's PATH, and hooks inherit that one (session-start-path.py mends only
    the Bash tool's), so the installer's own place is tried after PATH."""
    return (os.environ.get("FRICTION_SHADOW_CLAUDE") or shutil.which("claude")
            or os.path.expanduser("~/.local/bin/claude"))


def ask(p, system):
    """(the CLI's result object, wall seconds) for one prompt. CallFailed says why not.
    A fresh session with no tools, settings or hooks, in an empty folder."""
    cmd = [claude(), "-p", "--model", MODEL, "--setting-sources", "",
           "--strict-mcp-config", "--no-session-persistence", "--tools", "", "--max-turns", "1",
           "--output-format", "json", "--system-prompt", system]
    body = message(p)  # before the CLI starts: with no filter it raises
    started, pipe = time.monotonic(), subprocess.PIPE
    try:
        with tempfile.TemporaryDirectory() as d, subprocess.Popen(
                cmd, stdin=pipe, stdout=pipe, stderr=pipe, text=True, cwd=d, env={**os.environ, SWITCH: "off"},
                start_new_session=True) as r:
            try:
                stdout, stderr = r.communicate(body, timeout=CALL_SECS)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.killpg(r.pid, signal.SIGKILL)  # what it started too, which r.kill() would leave running
                raise
        out = json.loads(stdout)
    except subprocess.TimeoutExpired:
        raise CallFailed(f"no answer in {CALL_SECS}s") from None
    except OSError as e:
        raise NotStarted(f"claude did not start: {e}") from None
    except ValueError:
        raise CallFailed(f"claude exit {r.returncode}, no JSON: {redact(stderr.strip())[-200:]}") from None
    if not isinstance(out, dict) or out.get("is_error"):
        raise CallFailed(f"claude exit {r.returncode}: {redact(str(out.get('result') if isinstance(out, dict) else out))[:200]}")
    return out, round(time.monotonic() - started, 2)


def model_of(out):
    return ",".join(out.get("modelUsage") or [MODEL])


def label(p, system, spent):
    """One prompt's record. spent(row) is told what the call cost, whatever it answered."""
    out, seconds = ask(p, system)
    row = {"ts": when.stamp(), "what": NAME, "model": model_of(out), "total_cost_usd": out.get("total_cost_usd"),
           "usage": out.get("usage"), "seconds": seconds, "outcome": "malformed"}
    try:
        labels = parse(out.get("result"))
        row["outcome"] = "success"
    finally:
        spent(row)
    return {**labels, "model": row["model"], "guide": version(system)}


# ------------------------------------------------------------------ one run
@contextlib.contextmanager
def session_lock(sid):
    """The session's failed-call counts, held by one run at a time; None when
    another run has them. The file goes once no count is owed, so a holder
    checks that the file it locked is still the one at the path."""
    d = local_dir()
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{sid}.json")
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            mine = lock.acquire(fd, 0) and os.fstat(fd).st_ino == os.stat(path).st_ino
        except FileNotFoundError:
            mine = False
        if not mine:
            yield None
            return
        try:
            failed = json.loads(os.read(fd, 1 << 20) or b"{}")
        except ValueError:
            failed = {}
        try:
            yield failed
        finally:
            if failed:
                os.ftruncate(fd, 0)
                os.pwrite(fd, json.dumps(failed).encode(), 0)
            else:
                os.unlink(path)
    finally:
        os.close(fd)


@contextlib.contextmanager
def machine_lock():
    """True for the one run on this machine that may call the model, never waited for."""
    fd = os.open(os.path.join(local_dir(), "machine.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        yield lock.acquire(fd, 0)
    finally:
        os.close(fd)


def shards(sd):
    """(session id, its records) for every session with a shadow file."""
    for d, _, names in os.walk(f"{sd}/metrics/{NAME}"):
        for name in names:
            if name.endswith(".jsonl"):
                yield name[:-len(".jsonl")], [r for r in jsonl.read(f"{d}/{name}") if isinstance(r, dict)]


def run(sid, transcript):
    """Label the session's unlabelled prompts, oldest first; how many it labelled."""
    sd = state.state_dir_or_none()
    if not enabled() or sd is None or not re.fullmatch(r"[A-Za-z0-9-]+", sid) or not os.path.isfile(transcript):
        return 0
    path = state.state_shard_path(f"{sd}/metrics/{NAME}", f"{sid}.jsonl", sid)
    with session_lock(sid) as failed:
        if failed is None:
            return 0
        done = {r.get("uuid") for r in jsonl.read(path) if isinstance(r, dict)} if os.path.exists(path) else set()

        def unlabelled(skip):
            return next((p for p in prompts(transcript) if p["uuid"] not in skip
                         and failed.get(p["uuid"], 0) < TRIES), None)

        if unlabelled(done) is None:  # most Stops: nothing to hold the machine's one run for
            return 0
        with machine_lock() as mine:
            if not mine:
                return 0
            # A resumed or forked session's transcript repeats the earlier one's prompts, uuids and all.
            done |= {r.get("uuid") for _, rows in shards(sd) for r in rows}
            return label_some(sid, sd, path, failed, lambda tried: unlabelled(done | tried))


def label_some(sid, sd, path, failed, pick):
    """Ask about what pick(tried) names, up to CAP prompts; how many got a label."""
    system, tried, written = guide(), set(), 0
    while len(tried) < CAP:
        p = pick(tried)  # read again each time: a Stop during a call found the lock held
        if p is None or not enabled() or memfloor.refusal(room=False):
            break
        tried.add(p["uuid"])
        try:
            got = label(p, system, lambda row: jsonl.append(f"{sd}/metrics/headless-runs/{NAME}.jsonl",
                                                            {**row, "session_id": sid}))
        except Unavailable as e:  # this machine's lack, not the prompt's: no try is counted
            hooktrace.trace(NAME, "redact", e, sid, "Stop", once=True)
            break
        except NotStarted as e:
            hooktrace.trace(NAME, "model call", e, sid, "Stop", once=True)
            break
        except Exception as e:
            failed[p["uuid"]] = failed.get(p["uuid"], 0) + 1
            hooktrace.trace(NAME, "model call", e, sid, "Stop", once=True)
            if isinstance(e, CallFailed):
                break
            continue
        jsonl.append(path, {"uuid": p["uuid"], "ts": p["ts"], "session_id": sid, "turn_index": p["turn_index"],
                            "has_enqueue": p["has_enqueue"], **got, "excerpt": excerpt(p["prompt"])})
        failed.pop(p["uuid"], None)
        written += 1
    return written


# ------------------------------------------------------------------ the report
KINDS = ("correction", "override", "rebuke")
COLUMNS = (("session", 10), ("prompts", 7), ("no-enq", 6), ("regex c/o/r", 12), ("shadow c/o/r", 12),
           ("frus 1", 6), ("frus 2", 6), ("only shadow", 11), ("only regex", 10))


def compare(records, events):
    """Counts for one session: its shadow records, and its regex events by turn_index."""
    n = dict.fromkeys(("prompts", "no_enqueue", "f1", "f2", "only_shadow", "only_regex", *("r_" + k for k in KINDS),
                       *("s_" + k for k in KINDS)), 0)
    for r in records:
        if r.get("machine"):
            continue
        kind = events.get(r.get("turn_index"))
        steer, f = r.get("steer"), r.get("frustration")
        flagged = steer in KINDS or f in (1, 2)
        n["prompts"] += 1
        n["no_enqueue"] += not r.get("has_enqueue")
        n["f1"] += f == 1
        n["f2"] += f == 2
        if steer in KINDS:
            n["s_" + steer] += 1
        if kind in KINDS:
            n["r_" + kind] += 1
        n["only_shadow"] += flagged and kind is None
        n["only_regex"] += kind is not None and not flagged
    return n


def report(days, now=None):
    """The table, as text."""
    sd = state.state_dir_or_none()
    if sd is None:
        return "friction-shadow: no state repo here"
    since = when.stamp((time.time() if now is None else now) - days * 86400)
    sessions, seen = {}, set()
    for sid, rows in sorted(shards(sd)):
        # A prompt two sessions both labelled counts once.
        rows = [r for r in rows if str(r.get("ts") or "") >= since and r.get("uuid") not in seen]
        seen |= {r.get("uuid") for r in rows}
        if rows:
            sessions[sid] = rows
    off = os.path.join(local_dir(), "off")
    off = [f"Off on this machine: {off} exists."] if os.path.exists(off) else []
    if not sessions:
        return "\n".join([f"friction-shadow: no prompt labelled in the last {days} days", *off])

    def line(cells):
        return "  ".join(f"{c:<{w}}" if i == 0 else f"{c:>{w}}" for i, (c, (_, w)) in enumerate(zip(cells, COLUMNS)))

    def cells(name, n):
        return (name, n["prompts"], n["no_enqueue"], "/".join(str(n["r_" + k]) for k in KINDS),
                "/".join(str(n["s_" + k]) for k in KINDS), n["f1"], n["f2"], n["only_shadow"], n["only_regex"])

    out, total, unmatched = [line([c for c, _ in COLUMNS])], {}, 0
    for sid, rows in sorted(sessions.items(), key=lambda kv: min(str(r["ts"]) for r in kv[1])):
        path = state.state_shard_path(f"{sd}/metrics/friction", f"{sid}.jsonl", sid)
        events = {e.get("turn_index"): e.get("type") for e in (jsonl.read(path) if os.path.exists(path) else ())
                  if isinstance(e, dict) and e.get("type") in KINDS}
        n = compare(rows, events)
        unmatched += len(set(events) - {r.get("turn_index") for r in rows if not r.get("machine")})
        total = {k: total.get(k, 0) + v for k, v in n.items()}
        out.append(line(cells(sid[:8], n)))
    out.append(line(cells("total", total)))
    out += ["", "c/o/r: corrections/overrides/rebukes. frus 1, frus 2: mild and strong frustration, shadow only.",
            "only shadow: a contradiction or frustration the regex has no event for; only regex: the reverse.",
            "Labelled prompts only, without those the shadow says no human typed.",
            f"In no column: {unmatched} regex events in these sessions, on a prompt with no such label in the window",
            "or one labelled under the session it was resumed or forked from.", *off]
    return "\n".join(out)


def main(argv):
    ap = argparse.ArgumentParser(prog=NAME)
    ap.add_argument("--session")
    ap.add_argument("--transcript")
    ap.add_argument("--report", nargs="?", type=int, const=7, metavar="DAYS")
    a = ap.parse_args(argv)
    if a.report is not None:
        print(report(a.report))
    elif a.session and a.transcript:
        try:
            run(a.session, a.transcript)
        except Exception as e:  # noqa: BLE001 -- detached: the trace is the only way it is seen
            hooktrace.trace(NAME, "run", e, a.session, "Stop", once=True)
    else:
        ap.error("--session and --transcript, or --report")
    return 0


if __name__ == "__main__":
    import ghwho
    ghwho.route()  # gh acts as the agent App, not the user
    sys.exit(main(sys.argv[1:]))
