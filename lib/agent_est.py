"""How close the dollar estimates on agent cards and batch plans came.

A batch parent carries `allocation=<n>usd` on a log line; a child carries
`estimate=<n>usd` on one, or `Estimate ~$<n>` in its brief. Either may carry
the same guess scaled by the measured ratio beside it (`allocation_scaled=`,
`scaled=`), so the walks can see which column was closer.

Actual, the larger of two floors:
  - sessions: card_cost.subtree_usd in metrics.db, the priced sessions whose
    first claim was this card or one under it (no Workflow agents, no CI).
  - logged: the latest `actual=<n>usd` on its log, unless marked a guess or
    partial (self-reported, workers only, so far).
Imported by metrics-db (which loads the rows) and metrics-dashboard (which
draws them); stdlib only.

CLI:
  agent_est.py actual <item-id> [--db FILE]   `<n>usd` measured, or `unmeasured` (why on stderr)
  agent_est.py ratio [--db FILE]              geometric mean actual/est over the last 30 days, and n
"""
import datetime as dt
import math
import os
import re
import sqlite3
import statistics
import sys

import card_time

NUM = r"(\d+(?:\.\d+)?)"
LOG_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T[\d:]+Z)\s+(\S+)\s+(.*)$")
# A value followed by a guess marker (`actual=3usd (guess)`) is not a measure.
MONEY_RE = re.compile(rf"\b(allocation|actual)={NUM}(?:usd)?(?=\s|$)(?!\s*\(?\s*guess)")
ESTIMATE_RE = re.compile(rf"\bestimate={NUM}usd\b")
SCALED_RE = re.compile(rf"\bscaled={NUM}usd\b")
ALLOC_SCALED_RE = re.compile(rf"\ballocation_scaled={NUM}usd\b")
BRIEF_RE = re.compile(rf"\bestimate:?\s*~?\$\s*{NUM}", re.I)
PARTIAL_RE = re.compile(r"self-reported|workers_only|so-far", re.I)
DONE_RE = re.compile(r"\bstatus=done\b")
WINDOW_DAYS = 30
MIN_RATIO_N = 5
TRUST_N = 10


def parse_item(text):
    """One card's estimate and logged actual. Returns a dict (title, kind,
    est_usd, scaled_usd, logged_usd, done_ts) or None when it carries no
    dollar estimate or is neither done nor carries a logged actual."""
    head, _, log = (text or "").partition("\n## Log\n")
    title = next((l[2:].strip() for l in head.splitlines() if l.startswith("# ")), "")
    alloc = est = alloc_scaled = scaled = None
    actual_ts, actual, done_ts = None, [], None
    for line in log.splitlines():
        m = LOG_RE.match(line)
        if not m:
            continue
        ts, rest = m.group(1), m.group(3)
        for mm in MONEY_RE.finditer(rest):
            if mm.group(1).lower() == "allocation":
                alloc = float(mm.group(2))
            elif not PARTIAL_RE.search(rest):
                if ts != actual_ts:
                    actual_ts, actual = ts, []
                actual.append(float(mm.group(2)))  # lines at one stamp are one close, summed
        if (e := ESTIMATE_RE.search(rest)):
            est = float(e.group(1))
        if (s := SCALED_RE.search(rest)):
            scaled = float(s.group(1))
        if (s := ALLOC_SCALED_RE.search(rest)):
            alloc_scaled = float(s.group(1))
        if DONE_RE.search(rest):
            done_ts = ts
    if alloc is not None:
        kind, usd, sc = "batch", alloc, alloc_scaled
    elif est is not None:
        kind, usd, sc = "child", est, scaled
    elif (b := BRIEF_RE.search(head)):
        kind, usd, sc = "child", float(b.group(1)), scaled
    else:
        return None
    logged = sum(actual) if actual else None
    when = done_ts or (actual_ts if logged is not None else None)
    if not when or not usd:
        return None
    return {"title": title, "kind": kind, "est_usd": usd, "scaled_usd": sc, "logged_usd": logged, "done_ts": when}


def load_rows(items_dir):
    """(item_id, title, kind, est_usd, scaled_usd, logged_usd, done_ts) per card, for metrics-db."""
    rows = []
    for name in sorted(os.listdir(items_dir)) if os.path.isdir(items_dir) else []:
        if not name.endswith(".md"):
            continue
        try:
            with open(os.path.join(items_dir, name), encoding="utf-8") as f:
                c = parse_item(f.read())
        except OSError:
            continue
        if c:
            rows.append((name[:-3], c["title"], c["kind"], c["est_usd"], c["scaled_usd"], c["logged_usd"], c["done_ts"]))
    return rows


def measure(card, subtree_usd):
    """(actual usd or None, how): the larger of priced sessions and a logged
    actual. Each is a floor: sessions miss Workflow agents and CI, which a
    batch's logged actual counts; a child's logged actual is often low."""
    s = subtree_usd if subtree_usd and subtree_usd > 0 else None
    lg = card.get("logged_usd")
    if s is None and lg is None:
        return None, "unmeasured"
    if lg is None and card.get("kind") == "batch":
        return s, FLOOR  # a driver's Workflow agents and CI are missing: shown, never counted
    if lg is None or (s is not None and s >= lg):
        return s, "sessions"
    return lg, "logged"


FLOOR = "sessions, floor"


def counts(c):
    """Whether a measured card counts toward bias and miss."""
    return bool(c.get("actual_usd")) and c.get("how") != FLOOR


def typical_miss(ratios):
    """2 ** median |log2 ratio|: how far off a typical estimate is, either way."""
    rs = [abs(math.log2(r)) for r in ratios if r and r > 0]
    return 2 ** statistics.median(rs) if rs else None


def stats(ratios):
    rs = [r for r in ratios if r and r > 0]
    return {"n": len(rs), "bias": card_time.bias(rs), "miss": typical_miss(rs),
            "within2": sum(1 for r in rs if 0.5 <= r <= 2)}


def measured(cx, days=WINDOW_DAYS, now=None):
    """Each card in agent_est done in the last `days`, measured, newest first:
    dicts with the table's columns plus actual_usd and how."""
    if not cx.execute("select 1 from sqlite_master where name='agent_est'").fetchone():
        return []
    since = ((now or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cols = ("item_id", "title", "kind", "est_usd", "scaled_usd", "logged_usd", "done_ts", "subtree_usd")
    out = []
    for r in cx.execute("select a.item_id, a.title, a.kind, a.est_usd, a.scaled_usd, a.logged_usd, a.done_ts, k.subtree_usd "
                        "from agent_est a left join card_cost k on k.card = a.item_id where a.done_ts >= ? "
                        "order by a.done_ts desc", (since,)):
        c = dict(zip(cols, r))
        c["actual_usd"], c["how"] = measure(c, c["subtree_usd"])
        out.append(c)
    return out


def default_db():
    import state  # lazily: state.py pulls in git helpers metrics-db does not need
    sd = state.state_dir_or_none()
    return os.path.join(sd, "metrics", "dashboard", "metrics.db") if sd else None


def cli_actual(db, item_id):
    """`<n>usd` from the metrics db's card_cost, else `unmeasured` and why."""
    if not db or not os.path.exists(db):
        return None, f"no metrics db at {db}; run metrics-db"
    cx = sqlite3.connect(db)
    try:
        r = cx.execute("select subtree_usd from card_cost where card = ?", (item_id,)).fetchone()
        batch = cx.execute("select 1 from item_events where parent = ? limit 1", (item_id,)).fetchone()
    except sqlite3.Error as e:
        return None, f"metrics db unreadable: {e}"
    if r is None:
        return None, "card not in the metrics db; run metrics-db"
    if not r[0]:
        return None, "no priced session claimed this card or one under it (the closing session is priced at its Stop)"
    if batch:  # logged as actual=, a batch's floor would count toward bias (measure())
        return None, f"sessions alone are a floor for a batch ({r[0]:.2f}usd): add its Workflow agents and CI (skills/grind/driver.md)"
    return r[0], "claiming sessions only; add Workflow agents and CI (skills/grind/driver.md)"


def cli_ratio(db):
    if not db or not os.path.exists(db):
        return None, 0
    cx = sqlite3.connect(db)
    rs = [c["actual_usd"] / c["est_usd"] for c in measured(cx) if counts(c)]
    return (card_time.bias(rs) if len(rs) >= MIN_RATIO_N else None), len(rs)


def main(argv):
    args = list(argv)
    db = None
    if "--db" in args:
        i = args.index("--db")
        db = args[i + 1] if i + 1 < len(args) else None
        del args[i:i + 2]
    db = db or default_db()
    if args[:1] == ["actual"] and len(args) == 2:
        usd, why = cli_actual(db, args[1])
        if usd is None:
            print("unmeasured")
            print(f"agent_est: {why}", file=sys.stderr)
        else:
            print(f"{usd:.2f}usd")
            print(f"agent_est: {why}", file=sys.stderr)
        return 0
    if args == ["ratio"]:
        b, n = cli_ratio(db)
        print(f"{b:.2f} n={n}" if b is not None else f"none n={n}")
        return 0
    print("usage: agent_est.py actual <item-id> | ratio  [--db FILE]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
