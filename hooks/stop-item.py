#!/usr/bin/env python3
"""Stop hook step: write the session's work item (stop-continuity-requirements.md, 14).

Called by stop-continuity.py after the pickup item is written and before the
state commit, so the same Stop commits what this writes. Every write goes
through bin/work-item; this step only decides which item and what changed.

Which item, in order:
  1. one this session holds a live claim on (`work-item list`, holder column);
     the newest if several. A session that mints and then claims another
     writes onto the claimed one (pencil).
  2. the one this session minted, found by its log lines: its first line is
     this session's and so is a `stop` line, which every mint writes. Its
     id is `card-id new`'s (lib/ids.py), so nothing else names it.
  3. one this session's Stop already wrote onto (a `stop` line from it): a
     claim since released, or its PR's item, so the session still has one id
     per life.
  4. its PR's one item: the newest item whose `home=` is the session's PR,
     or the PR its hand-off links (`work-item by-home --all`). Open, it gets
     this session's `stop` line; done or closed, nothing is written; none
     there, mint it with that home.
  5. no PR: mint only when the session states that work continues, which is
     a hand-off it wrote over its pickup item's default body (`--handoff`).
     Otherwise no item: a session record is not a work item.
A mint is `open`, owner `agent`. Never `ready`, no status line ever.

What it writes (pencil):
  - a minted item's brief is written once, at the mint: the whole hand-off
    when the session wrote one, else the first line of the prompt that Stop
    sees, with one link line: the PR when there is one, else the session's
    checkpoint log in the state repo. Never rewritten. Its model and effort
    are the hand-off's `model:` and `effort:` (the session's model without
    one), and its `until` the pickup item's `until:`, else the hand-off's:
    one word is logged as `until=`, an event with spaces goes in the brief.
    Later Stops log only `stop`, with `home=` when the PR changed.
  - a claimed item keeps its brief; it gets a `stop` line on its first
    Stop and again on a later Stop once its last is a quarter of the lapse
    old, so a reader on another machine sees the claim live, and `home=`
    the PR only while it has no home of its own.

Fails open: prints one outcome line for the checkpoint and exits 0, whatever
happens. A refused mint is never retried under another id. lib/ is found
the way lib_state finds it.
"""
import argparse
import os
import re
import subprocess
import sys
import time

import lib_state  # noqa: F401  (puts lib/ on sys.path)
import gitrun
import ids
import when

HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
WORK_ITEM = os.path.join(os.path.dirname(HOOK_DIR), "bin", "work-item")
CALL_SECS = 20  # work-item waits up to 10 s for an item's lock


class Failed(Exception):
    pass


def work_item(env, *args, stdin=None):
    """Run one work-item command; its stdout, or Failed with its complaint."""
    try:
        p = subprocess.run([sys.executable, WORK_ITEM, *args], input=stdin, env=env,
                           capture_output=True, text=True, timeout=CALL_SECS)
    except (OSError, subprocess.SubprocessError) as e:
        raise Failed(f"work-item {args[0]}: {e}")
    if p.returncode != 0:
        why = (p.stderr.strip().splitlines() or [f"exit {p.returncode}"])[-1]
        raise Failed(f"work-item {args[0]} refused: {why}")
    return p.stdout


def git(path, *args):
    p = gitrun.run("-C", path, *args, timeout=10)
    return p.stdout.strip() if p.returncode == 0 else ""


def github_repo(path):
    """owner/repo of the clone at path when its origin is on GitHub, else ''."""
    url = git(path, "remote", "get-url", "origin") if path else ""
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(\.git)?/?$", url)
    return f"{m[1]}/{m[2]}" if m else ""


def pr_home(url):
    """https://github.com/o/r/pull/7 -> o/r#7; anything else -> ''."""
    m = re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)/?", url or "")
    return f"{m[1]}/{m[2]}#{m[3]}" if m else ""


def home_url(home):
    """o/r#7 -> https://github.com/o/r/pull/7; the inverse of pr_home."""
    return "https://github.com/{}/{}/pull/{}".format(*re.split(r"[/#]", home))


def first_line(text):
    return next((l.strip() for l in (text or "").splitlines() if l.strip()), "")


def checkpoint_link(ckpt, items):
    """The checkpoint's URL in the state repo on GitHub, else a link relative
    to the item, which the store's link check accepts all the same."""
    top = git(os.path.dirname(ckpt), "rev-parse", "--show-toplevel")
    repo = github_repo(top) if top else ""
    if repo:
        rel = os.path.relpath(ckpt, top)
        return f"https://github.com/{repo}/blob/HEAD/{rel}"
    return f"[checkpoint]({os.path.relpath(ckpt, items)})"


def brief_for(text, pr, ckpt_link):
    """The minted item's brief: the hand-off, then one link line. A line the
    store would read as a section or a points line gets one leading space."""
    lines = [" " + l if l.startswith(("## ", "points:")) else l for l in text.splitlines()]
    body = "\n".join(lines).strip("\n")
    link = f"PR: {pr}" if pr else f"Checkpoint: {ckpt_link}"
    return f"{body}\n\n{link}" if body else link


def continues(handoff):
    """Whether the session states that work continues. The one place to widen
    the gate (a branch with unpushed commits, say)."""
    return bool(handoff.strip())


EFFORTS = ("low", "medium", "high", "xhigh", "max")


def handoff_fact(handoff, key):
    """The first word after `<key>:` in the hand-off, lowercased, else '': the
    handoff skill's `model: sonnet` line, or `Model: opus · Effort: high`."""
    m = re.search(rf"(?i)(?<![\w-]){key}:[ \t]*([\w.-]+)", handoff or "")
    return m[1].lower() if m else ""


def effort_of(handoff):
    e = handoff_fact(handoff, "effort")
    e = {"med": "medium"}.get(e, e)
    return e if e in EFFORTS else "-"


def handoff_until(handoff):
    """The rest of the hand-off's `until:` line, else ''."""
    m = re.search(r"(?im)^[ \t]*until:[ \t]*(.*?)[ \t]*$", handoff or "")
    return m[1] if m else ""


def handoff_home(handoff):
    """The PR a hand-off's `link:` line names, as o/r#n, else ''."""
    m = re.search(r"^link:\s*(\S+)", handoff or "", re.M)
    return pr_home(m[1]) if m else ""


FINISHED = ("done", "closed")


def homed_item(env, home):
    """(id, status) of the item homed at <home> that a Stop writes onto, or
    None: the newest one still live, else the newest of the finished ones, so
    a later done item never hides an earlier one that is still open."""
    rows = [r.split("\t")[:2] for r in work_item(env, "by-home", "--all", home).splitlines() if r.strip()]
    live = [r for r in rows if r[1] not in FINISHED]
    return max(live or rows) if rows else None


def stop_lines(path, sid8):
    """Whether this session's Stop already wrote a line onto the item."""
    pat = re.compile(r"^\S+ " + sid8 + r" stop(\s|$)", re.M)
    try:
        return bool(pat.search(open(path).read()))
    except OSError:
        return False


def epoch(iso):
    try:
        return when.unstamp(iso[:19] + "Z")
    except (ValueError, TypeError):
        return None


def short_model(m):
    m = (m or "").lower()
    return next((w for w in ("opus", "sonnet", "haiku", "fable") if w in m), "-")


def made_by(path, sid8):
    """Whether the item's first log line, its create, is this session's."""
    try:
        log = re.split(r"^## Log[ \t]*$", open(path).read(), maxsplit=1, flags=re.M)
    except OSError:
        return False
    first = next((l.split() for l in log[-1].splitlines() if l.strip()), []) if len(log) == 2 else []
    return first[1:2] == [sid8]


def find_item(env, items, sid8):
    """(id, how): how is claimed, minted or touched; (None, None) when none."""
    held = []
    for row in work_item(env, "list", "--all").splitlines():
        f = row.split("\t")
        if len(f) >= 5 and f[3] == sid8:
            held.append((f[4], f[0]))
    if held:
        return max(held)[1], "claimed"
    minted, touched = [], []
    if os.path.isdir(items):
        for name in sorted(os.listdir(items)):
            path = os.path.join(items, name)
            if name.endswith(".md") and stop_lines(path, sid8):
                (minted if made_by(path, sid8) else touched).append(name[:-3])
    if minted:
        return minted[-1], "minted"
    if touched:
        return touched[-1], "touched"
    return None, None


def step(a):
    sid8 = a.session.replace("-", "")[:8].lower()
    if not re.fullmatch(r"[0-9a-f]{8}", sid8):
        return f"skipped: session id {a.session} does not start with eight hex"
    env = dict(os.environ, CLAUDE_CODE_SESSION_ID=a.session, WORK_ITEM_DIR=a.items)
    pr = a.pr if pr_home(a.pr) else ""
    home = pr_home(pr) or handoff_home(a.handoff)
    if home and not pr:
        pr = home_url(home)
    item, how = find_item(env, a.items, sid8)

    if how is None and home:
        homed = homed_item(env, home)
        if homed:
            hid, status = homed
            if status in FINISHED:  # one item per PR, never a second
                return f"{hid} (homed, {status}): unchanged"
            work_item(env, "log", hid, "stop")
            return f"{hid} (homed): stop"
    if how is None:
        if not home and not continues(a.handoff):
            return "no item: no PR, and the session states no work continues"
        item = ids.new_item_id(time.time())
        handoff = a.handoff.strip() if continues(a.handoff) else ""
        first = first_line(handoff) or first_line(a.prompt)
        text = handoff or first
        until = a.until.strip() or handoff_until(handoff)
        if len(until.split()) > 1 and handoff_until(text) != until:
            text += f"\nuntil: {until}"
        brief = brief_for(text, pr, checkpoint_link(a.checkpoint, a.items))
        if len(first) > 72:
            first = first[:71].rstrip() + "…"
        title = f"{a.repo or 'session'}: {first}" if first else f"{a.repo or 'session'} session {sid8}"
        model = short_model(handoff_fact(handoff, "model"))
        work_item(env, "create", "--id", item, "--owner", "agent",
                  "--repo", github_repo(a.work_root) or "-",
                  "--model", model if model != "-" else short_model(a.model),
                  "--effort", effort_of(handoff), "--brief", "-", title, stdin=brief)
        # The `stop` line is how later Stops find the mint (find_item).
        facts = ([f"home={home}"] if home else []) + ([f"until={until}"] if len(until.split()) == 1 else [])
        work_item(env, "log", item, "stop", *facts)
        return f"{item}: minted" + "".join(f", {w}" for w in facts)

    path = os.path.join(a.items, f"{item}.md")
    facts = dict(l.split("=", 1) for l in work_item(env, "fold", item).splitlines() if "=" in l)
    had = facts.get("home", "")
    done, due = [], False
    if how == "minted":
        words = [f"home={home}"] if home and home != had else []
    else:
        words = [f"home={home}"] if home and had in ("", "-") else []
        # A claimed item gets a `stop` line at the first Stop, then again once
        # this session's newest line is a quarter of the lapse old (pencil;
        # how often to write is open in the spec): a reader on another machine
        # sees only these lines, so the claim lapses 45 to 60 minutes after
        # the last Stop. how == "claimed" means the holder is this session.
        last = epoch(facts.get("holder_last", ""))
        lapse = int(os.environ.get("WORK_ITEM_STALE_SECS") or 3600)
        due = how == "claimed" and (not stop_lines(path, sid8)
                                    or (last is not None and time.time() - last >= lapse / 4))
    if words or due:
        work_item(env, "log", item, "stop", *words)
        done += words or ["stop"]
    return f"{item} ({how}): " + (", ".join(done) if done else "unchanged")


def main(argv):
    p = argparse.ArgumentParser(description="Write the session's work item.")
    for name in ("session", "items", "prompt", "pr", "checkpoint", "work-root",
                 "repo", "model", "handoff", "until"):
        p.add_argument(f"--{name}", default="")
    try:
        a = p.parse_args(argv)
        print(step(a))
    except SystemExit:
        print("failed: bad arguments")
    except Failed as e:
        print(f"failed: {e}")
    except Exception as e:  # noqa: BLE001 -- a crash here never fails the Stop
        print(f"failed: {type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
