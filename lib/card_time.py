"""How long the user's own cards took against what they were estimated at.

A card owned human-click or human-ruling carries `est: <n> min|h` in its
brief: the user's time, not an agent's (skills/card-write). This module turns
a finished card into one row of estimate against actual, and the rows into one
overall bias. Imported by metrics-db (which finds the rows) and
metrics-dashboard (which measures and draws them); stdlib only.

Actual time, cheapest honest signal first:
  1. `took=<n>min|h` on the card's done line: the user's own word, wins.
  2. The closing session's window, from the first transcript line naming the
     card (its id, or its title) to the done line, counted only in the
     minutes ActivityWatch saw the user present on any host.
  3. That window whole, when ActivityWatch has no minute in it.
What it gets wrong: work done away from Claude reads short (the window opens
only when the card comes up in the closing session), and a session busy with
other work reads long (presence is not attention to this card).
"""
import datetime as dt
import json
import math
import re

EST_RE = re.compile(r"\best:\s*~?([0-9]+(?:\.[0-9]+)?)\s*(min|mins|minutes?|m|h|hrs?|hours?)\b", re.I)
TOOK_RE = re.compile(r"\btook=([0-9]+(?:\.[0-9]+)?)(min|m|h)\b", re.I)
HUMAN_OWNERS = ("human-click", "human-ruling")
MIN_TITLE = 12  # a title shorter than this is too likely to match by chance


def _minutes(n, unit):
    return float(n) * (60.0 if unit.lower().startswith("h") else 1.0)


def parse_est(text):
    """Minutes from the first `est: <n> min|h` in text; None when there is
    none or it has no unit (an old `est: 18` says nothing about time)."""
    m = EST_RE.search(text or "")
    return _minutes(*m.groups()) if m else None


def parse_took(text):
    """Minutes from `took=<n>min|h`, the user's own measure; None if absent."""
    m = TOOK_RE.search(text or "")
    return _minutes(*m.groups()) if m else None


def parse_ts(iso):
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))


def epoch_min(iso):
    return int(parse_ts(iso).timestamp() // 60)


def first_mention(paths, item_id, title, before=None):
    """The earliest transcript timestamp, across paths, of a line naming the
    card by id or by title (titles under MIN_TITLE characters are not
    trusted), at or before `before` when given; None when no line does."""
    needles = [item_id] + ([title] if title and len(title) >= MIN_TITLE else [])
    cut = parse_ts(before) if before else None
    best = None
    for p in paths:
        try:
            f = open(p, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with f:
            for line in f:
                if not any(n in line for n in needles):
                    continue
                try:
                    ts = json.loads(line).get("timestamp")
                except ValueError:
                    continue
                if not ts:
                    continue
                t = parse_ts(ts)
                if (cut is None or t <= cut) and (best is None or t < parse_ts(best)):
                    best = ts
    return best


def measure(card, present):
    """One card's actual minutes and how they were found.

    card: dict with est_min, took_min, first_ts, done_ts.
    present: {epoch minute: seconds present}, the most any host saw.
    Returns (minutes or None, how)."""
    if card.get("took_min") is not None:
        return card["took_min"], "you said"
    a, b = card.get("first_ts"), card.get("done_ts")
    if not a or not b:
        return None, "not timed: card not named in its closing session"
    lo, hi = epoch_min(a), epoch_min(b)
    span = (parse_ts(b) - parse_ts(a)).total_seconds() / 60.0
    covered = [present[m] for m in range(lo, hi + 1) if m in present]
    if not covered:
        return span, "session window, no input data"
    return min(sum(covered) / 60.0, span) if span > 0 else 0.0, "session, present"


def bias(ratios):
    """Geometric mean of actual/estimate, the right mean for ratios: 2x over
    and 2x under cancel. None for no ratios."""
    rs = [r for r in ratios if r and r > 0]
    return math.exp(sum(math.log(r) for r in rs) / len(rs)) if rs else None


def bias_words(b):
    """The bias as a sentence: actual over estimate above 1 means the
    estimates ran low."""
    if b is None:
        return "no timed cards yet"
    if 0.9 <= b <= 1.1:
        return "estimates on target"
    return f"estimates run {b:.1f}× low" if b > 1 else f"estimates run {1 / b:.1f}× high"
