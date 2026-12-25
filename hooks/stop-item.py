#!/usr/bin/env python3
"""Stop hook step: write the session's work item (stop-continuity-requirements.md, 14).

Called by stop-continuity.py after the hand-off step and before the state
commit, so the same Stop commits what this writes. Every write goes through
bin/work-item; this step only decides which item and what changed. A
hand-off is written elsewhere (lib/handoff.py), never here.

Which item, in order:
  1. one this session holds a live claim on; the newest if several. A
     session that mints and then claims another writes onto the claimed one
     (pencil).
  2. the one its hand-off went to, while unfinished.
  3. the one this step minted: its create line is this session's and so is a
     `stop` line, which every mint writes.
  4. one this session's Stop already wrote onto (a `stop` line from it): a
     claim since released, or its PR's item, so the session still has one id
     per life.
  5. its PR's one item: the newest item whose `home=` is the session's PR.
     Unfinished, it gets this session's `stop` line; done or closed, nothing
     is written; none there, mint it with that home.
  6. no PR: no item. A session record is not a work item, and a session
     whose work continues says so by writing a hand-off.
A mint is `open`, owner `agent`. Never `ready`, no status line ever.

What it writes (pencil):
  - a minted item's brief is written once, at the mint: the first line of the
    prompt that Stop sees, then the PR's link. Never rewritten here. Later
    Stops log only `stop`, with `home=` when the PR changed.
  - a hand-off's item gets `home=` the PR once there is one, if it has no
    home and the PR has no item of its own.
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
import sys
import time

import lib_state  # noqa: F401  (puts lib/ on sys.path)
import handoff as ho
import ids
import when


def epoch(iso):
    try:
        return when.unstamp(iso[:19] + "Z")
    except (ValueError, TypeError):
        return None


def stopped(f, sid8):
    """Whether this session's Stop already wrote a line onto the item."""
    return any(r[1] == sid8 and r[2] == "stop" for r in f["log"])


def find_item(items, sid8):
    """(item, how): how is claimed, handed off, minted or touched; (None, None) when none."""
    mine = ho.touched(items, sid8)
    last = ho.handed_of(mine, sid8)
    for how, found in (("claimed", ho.held_of(mine, sid8)),
                       ("handed off", [last] if last and last["status"] not in ho.FINISHED else []),
                       ("minted", ho.created_by_stop(mine, sid8)),
                       ("touched", [f for f in mine if stopped(f, sid8)])):
        if found:
            return found[-1], how
    return None, None


def step(a):
    sid8 = ho.sid8_of(a.session)
    if not sid8:
        return f"skipped: session id {a.session} does not start with eight hex"
    env = ho.env_for(a.session, a.items)
    home = ho.pr_home(a.pr)
    f, how = find_item(a.items, sid8)

    if f is None:
        if not home:
            return "no item: no PR, and the session wrote no hand-off"
        f = ho.homed(a.items, home)
        if f:
            if f["status"] in ho.FINISHED:  # one item per PR, never a second
                return f"{f['id']} (homed, {f['status']}): unchanged"
            ho.work_item(env, "log", f["id"], "stop")
            return f"{f['id']} (homed): stop"
        item, first = ids.new_item_id(time.time(), sid8), ho.first_line(a.prompt)
        brief = "\n\n".join(x for x in (ho.brief_lines(first), f"PR: {a.pr}") if x)
        if len(first) > ho.TITLE_MAX:
            first = first[:ho.TITLE_MAX - 1].rstrip() + "…"
        title = f"{a.repo or 'session'}: {first}" if first else f"{a.repo or 'session'} session {sid8}"
        ho.work_item(env, "create", "--id", item, "--owner", "agent",
                     "--repo", ho.github_repo(a.work_root) or "-",
                     "--model", ho.short_model(a.model) or "-", "--brief", "-", "--", title, stdin=brief)
        # `made=stop` is how later Stops and a hand-off find the mint (lib/handoff.py created_by_stop).
        ho.work_item(env, "log", item, "stop", "made=stop", f"home={home}")
        return f"{item}: minted, home={home}"

    item, had, words, due = f["id"], f["home"], [], False
    if how == "minted":
        words = [f"home={home}"] if home and home != had else []
    elif home and had in ("", "-") and ho.holder(f) in ("", sid8):
        # a hand-off beside its PR's own item stays unhomed: one item per PR
        if how != "handed off" or ho.homed(a.items, home) is None:
            words = [f"home={home}"]
    if how == "claimed":
        # A claimed item gets a `stop` line at the first Stop, then again once
        # this session's newest line is a quarter of the lapse old (pencil;
        # how often to write is open in the spec): a reader on another machine
        # sees only these lines, so the claim lapses 45 to 60 minutes after
        # the last Stop.
        last = epoch(f["holder_last"])
        due = not stopped(f, sid8) or (last is not None and time.time() - last >= ho.WI.stale_secs() / 4)
    if words or due:
        ho.work_item(env, "log", item, "stop", *words)
    return f"{item} ({how}): " + (", ".join(words or ["stop"]) if words or due else "unchanged")


def main(argv):
    p = argparse.ArgumentParser(description="Write the session's work item.")
    for name in ("session", "items", "prompt", "pr", "checkpoint", "work-root", "repo", "model"):
        p.add_argument(f"--{name}", default="")
    try:
        a = p.parse_args(argv)
        print(step(a))
    except SystemExit:
        print("failed: bad arguments")
    except ho.Failed as e:
        print(f"failed: {e}")
    except Exception as e:  # noqa: BLE001 -- a crash here never fails the Stop
        print(f"failed: {type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
