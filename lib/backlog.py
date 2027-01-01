"""The backlog as HTML and as text: the board's cards, read through work-item
list each time, against the grades the last survey saved (lib/grades.py) and
what each item is about (lib/topics.py).
Nothing here starts an agent. One renderer for every page that shows them:
metrics-dashboard's tab, bin/backlog, and any local server that shells out to
it.

The page (backlog_page.html) is one screen that narrows: what grind can run and
what is blocked on the user first, then a list to filter, sort and group, then
the item itself. page_items() is all it draws from: the cards, and every open
issue and pull request no card on the page links, each in one lane named for
who acts next (_fold says which of a linked pair is shown). A link is never the
title: each one is listed under its item with what it points at (a pull request,
an issue, a named document, a session checkpoint), in the words the card's
writer gave it.

A price is a range because a worker session's cost is measured two ways that
disagree: spend per merged PR, and what finished agent cards cost. A card
nobody sized is priced by its own dollar estimate, or counted as unpriced."""
import datetime as dt
import html
import json
import os
import re
import sqlite3
import statistics
import subprocess
import sys
from dataclasses import dataclass, field

import agent_est
import grades as grade_store
import topics as topic_store

OWNERS = {"human-ruling", "human-click", "agent"}
ASK_CAP = 900      # characters of a card's question shown
RATE_DAYS = 28     # the window a worker session's cost is measured over
# (grade, label, whether an agent's dollars would go there)
GRADES = (("green", "Ready for an agent", True), ("amber", "Needs one answer first", True),
          ("red", "Yours, not an agent's", False), ("dead", "Dead, to sweep", False), ("", "Not graded", True))

# Labels a brief's writer puts before a field (skills/card-write). Matched at
# a word start; a field runs to the next label.
_FIELDS = ("default", "undo", "until", "risk", "judgment", "why you", "why this", "est", "id", "repo",
           "model", "effort", "kind", "read_at", "settle", "decide", "recommend", "gates", "checkpoint",
           "link", "shared brief", "read")
_LABEL = re.compile(r"(?:(?<=\s)|^)\*{0,2}(" + "|".join(_FIELDS) + r")\*{0,2}:\*{0,2}(?=\s|$)", re.I)
_MD = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")
_URL = re.compile(r"https?://[^\s)>\]]+")
_GH = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/(issues|pull)/(\d+)")
_BLOB = re.compile(r"https://github\.com/[\w.-]+/([\w.-]+)/(?:blob|tree)/[^/]+/([^#?]+)")
_EST = re.compile(r"~?\s*([0-9]+(?:\.[0-9]+)?)\s*(min|h|hr|hours?)\b")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_PICKUP = re.compile(r"\bsession [0-9a-f]{8}\b")

def _plain(s, cap=None):
    """Brief text without its markdown: link text for a link, no bold, no
    heading marks, table rows dropped; cut at a sentence end near cap."""
    s = re.sub(r"\(\s*\[[^\]]*\]\([^)]*\)\s*\)", "", s)  # "(…[evidence](url))": the link is listed below
    s = _MD.sub(lambda m: m.group(1), s)
    s = _URL.sub(lambda m: re.sub(r"^https?://(www\.)?", "", m.group(0)).split("/", 1)[0], s)  # the host stands in the sentence
    s = re.sub(r"^\s*needs-a-hand:\w+:\s*", "", s)
    s = re.split(r"\s\|\s", s, maxsplit=1)[0]
    s = re.sub(r"\*\*|(?:^|\s)#+\s", " ", s)
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s+", " ", s).strip(" \t—–-:;,(")
    if cap and len(s) > cap:
        cut = max(s.rfind(". ", 0, cap), s.rfind("? ", 0, cap))
        s = s[:cut + 1] if cut > cap // 2 else s[:cap].rsplit(" ", 1)[0] + "…"
    return s


def _link(url, text="", label=""):
    """(kind, name, url): what the link points at, named by the writer's own
    words where they gave some. kind says why a reader would follow it."""
    url = url.rstrip(".,;:")
    text = re.sub(r"\s+", " ", text).strip()
    m = _GH.match(url)
    if m:
        ref = f"{m.group(2)}#{m.group(4)}"
        kind = "pull request" if m.group(3) == "pull" else "issue"
        bare = not text or text.endswith("#" + m.group(4)) or text.lower() in ("pr", "issue", "link", "thread")
        return kind, ref if bare else f"{ref}: {text}", url
    if label.lower() == "checkpoint" or "/log/" in url:
        return "where the session left off", text or "checkpoint", url
    m = _BLOB.match(url)
    if m:
        name = m.group(2).rstrip("/").rsplit("/", 1)[-1]
        kind = {"shared brief": "brief", "read": "read first"}.get(label.lower(), "document")
        return kind, f"{text} ({name})" if text and text != name else name, url
    host = re.sub(r"^https?://(www\.)?", "", url).split("/", 1)[0]
    if host == "github.com":
        tail = "/".join(url.split("#")[0].split("?")[0].rstrip("/").split("/")[4:]) or url.rsplit("/", 1)[-1]
        return "on GitHub", f"{text} ({tail})" if text else tail, url
    where = re.sub(r"^https?://(www\.)?", "", url).split("?")[0].rstrip("/")
    where = where if len(where) <= 48 else where[:47] + "…"
    return "web", f"{text} ({host})" if text and host not in text else where, url


def _links(brief):
    """Every link in the brief, once each, in the order written."""
    marks = [(m.start(), m.group(1)) for m in _LABEL.finditer(brief)]
    spans = [(m.start(), m.end()) for m in _MD.finditer(brief)]
    found = [(m.start(), m.group(2), m.group(1)) for m in _MD.finditer(brief)]
    found += [(m.start(), m.group(0), "") for m in _URL.finditer(brief)
              if not any(a <= m.start() < b for a, b in spans)]
    out, seen = [], set()
    for pos, url, text in sorted(found):
        label = next((lb for p, lb in reversed(marks) if p < pos and pos - p < 40), "")
        kind, name, url = _link(url, text, label)
        if url not in seen:
            seen.add(url)
            out.append({"kind": kind, "name": name, "url": url})
    return out


def _waiting(brief):
    """True when the card's `until:` has not come: lib/state.py's
    ruling_readiness, the rule worklist counts by, from its cache alone so a
    page render never calls GitHub."""
    import os
    try:
        import state
    except ImportError:
        return False
    old = os.environ.get("RULING_REF_CACHE_ONLY")
    os.environ["RULING_REF_CACHE_ONLY"] = "1"
    try:
        return state.ruling_readiness(brief) == "waiting"
    finally:
        if old is None:
            del os.environ["RULING_REF_CACHE_ONLY"]
        else:
            os.environ["RULING_REF_CACHE_ONLY"] = old


def _minutes(est):
    m = _EST.search(est or "")
    return float(m.group(1)) * (1 if m.group(2) == "min" else 60) if m else None


def parse(rows):
    """work-item list rows (split on tabs) -> cards as dicts. `title` and the
    fields a brief labels; `ask` is the question or the action, `links` every
    link with what it points at, `link` the first of them."""
    out = []
    for f in rows:
        if len(f) < 7 or f[1] not in OWNERS:
            continue
        brief = f[6]
        t = re.search(r"\*\*(.+?)\*\*", brief)
        title = (t.group(1) if t else brief[:100]).rstrip(":")
        body = brief[t.end():] if t else ""
        marks = list(_LABEL.finditer(body))
        fields = {}
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
            fields.setdefault(m.group(1).lower(), body[m.end():end])
        lead = _plain(body[:marks[0].start()] if marks else body)
        if lead.lower().startswith(title.lower()):  # a brief that opens by repeating its title
            lead = lead[len(title):].strip(" :—-")
        links = _links(brief)
        est = _EST.search(fields.get("est", ""))
        usd = agent_est.BRIEF_RE.search(brief)
        until = _plain(fields.get("until", ""), 80)
        due = _DATE.search(until)
        try:
            made = dt.datetime.fromtimestamp(int(f[0][:10]), dt.timezone.utc).isoformat()
        except (ValueError, OverflowError, OSError):
            made = ""
        if not "2020" < made[:4] < "2100":  # an id that is not a timestamp
            made = f[4]
        out.append({
            "id": f[0], "owner": f[1], "status": f[2], "updated": f[4], "made": made,
            "repo": f[5] if f[5] not in ("", "-") else "",
            "title": title, "ask": _plain(fields.get("decide", ""), ASK_CAP) or _plain(lead, ASK_CAP),
            "links": links, "link": links[0]["url"] if links else "",
            "est": f"{est.group(1)} {est.group(2)}" if est else "",
            "usd": float(usd.group(1)) if usd else None,
            "until": until, "due": due.group(0) if due else "", "waiting": f[1] != "agent" and _waiting(brief),
            "recommend": _plain(fields.get("recommend", ""), 300), "default": _plain(fields.get("default", ""), 300),
            "undo": _plain(fields.get("undo", ""), 200), "risk": _plain(fields.get("risk", ""), 200),
            "judgment": _plain(fields.get("judgment", ""), 80), "gates": _plain(fields.get("gates", ""), 200),
            "why_you": _plain(fields.get("why you", ""), 240), "why_this": _plain(fields.get("why this", ""), 240),
            "model": _plain(fields.get("model", "")).split(" ")[0].strip(".,").lower(),
            "effort": _plain(fields.get("effort", "")).split(" ")[0].strip(".,").lower(),
            "pickup": f[1] == "agent" and bool(_PICKUP.search(title)),
            "grade": "", "sessions": None, "what": "", "touched": False, "parent": "", "parent_title": "",
        })
    return out


@dataclass
class Board:
    """What a page is drawn from. rate: a worker session's (low, high) dollars,
    None when unmeasured. github: each open issue and PR no card here links, with
    the last survey's grade, "" when it has none. topics: what each item is about,
    by id; families: the family each area of the mapped project is in."""
    cards: list
    err: str | None = None
    rate: tuple | None = None
    github: list = field(default_factory=list)
    topics: dict = field(default_factory=dict)
    families: dict = field(default_factory=dict)
    titles: dict = field(default_factory=dict)  # every open item's title by id, before any repo filter


def grade(cards, known):
    """Set each agent card's grade, its share of the unit's size, and whether
    the card was touched after it was graded."""
    for c in cards:
        g = known.get(c["id"]) if c["owner"] == "agent" else None
        if g:
            c.update(grade=g["grade"], sessions=g["sessions"], what=g["what"], touched=c["updated"] > g["at"], graded=g["at"])


def _read_items(cards):
    """Each agent card's parent and logged estimate, from its item file. A
    parent with open children keeps no price of its own: theirs is its price."""
    import state
    d = state.items_dir()
    def text(i):
        try:
            with open(os.path.join(d, i + ".md"), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""
    titles = {}
    for c in cards:
        if c["owner"] != "agent":
            continue
        log = text(c["id"]).partition("\n## Log\n")[2]
        up = re.findall(r"\bparent=([0-9a-f]+)", log)
        if up:
            c["parent"] = up[-1]
            if up[-1] not in titles:
                head = next((ln[2:] for ln in text(up[-1]).splitlines() if ln.startswith("# ")), "")
                titles[up[-1]] = _plain(head, 100) or up[-1]
            c["parent_title"] = titles[up[-1]]
        est = agent_est.ESTIMATE_RE.findall(log)
        if est:
            c["usd"] = float(est[-1])
    for c in cards:
        if c["id"] in titles:
            c["usd"] = None


def session_rate():
    """A worker session's (low, high) dollars over RATE_DAYS: spend per merged
    PR, and the mean of the finished agent cards with a measured cost. Either
    alone when the other is unmeasured; None with neither."""
    out = []
    try:
        tool = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "bin", "spend")
        r = subprocess.run([sys.executable, tool, "--since", f"{RATE_DAYS}d", "--by", "pr", "--json"],
                           capture_output=True, text=True, timeout=30)
        merged = [v["cost"] for v in json.loads(r.stdout)["pr"].values() if v["state"] == "MERGED"]
        out += [statistics.mean(merged)] if merged else []
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        pass
    db = agent_est.default_db()
    if db and os.path.exists(db):
        cx = sqlite3.connect(db)
        try:
            done = [c["actual_usd"] for c in agent_est.measured(cx, RATE_DAYS) if c["kind"] == "child" and agent_est.counts(c)]
            out += [statistics.mean(done)] if len(done) >= agent_est.TRUST_N else []
        except sqlite3.Error:
            pass
        finally:
            cx.close()
    return (min(out), max(out)) if out else None


def _open_github(known):
    """The issues and PRs open as of the metrics db's last refresh, less those a
    card carries; one opened since the survey has no grade."""
    out, db = [], agent_est.default_db()
    if not (db and os.path.exists(db)):
        return out
    cx = sqlite3.connect(db)
    try:
        rows = cx.execute("select repo, number, kind, title, created_at, draft from gh_items where state = 'OPEN'").fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        cx.close()
    for repo, n, kind, title, made, draft in rows:
        g = known.get(f"{repo}#{n}") or {"grade": "", "sessions": None, "what": "", "carried": False}
        if not g["carried"]:
            out.append({**g, "id": f"{repo}#{n}", "repo": repo, "number": n, "kind": kind, "title": title or "",
                        "made": made or "", "draft": bool(draft)})
    return out


def _linked(cards, gh):
    """{issue or PR id: {card id: card}}, by the links in each brief; a link
    the brief gave no words to is named by the issue's title."""
    by_id, out = {g["id"].lower(): g for g in gh}, {}
    for c in cards:
        for link in c["links"]:
            m = _GH.match(link["url"])
            g = by_id.get(f"{m.group(1)}/{m.group(2)}#{m.group(4)}".lower()) if m else None
            if g:
                out.setdefault(g["id"], {})[c["id"]] = c
                if link["name"].endswith(f"#{g['number']}") and g["title"]:
                    link["name"] += f": {g['title']}"
    return out


def _fold(cards, gh):
    """(cards, gh) with each piece of work in one of them: an issue or PR a
    card links is that card's, by its brief's links. Two exceptions keep live
    work and its price on the page: an issue only dead cards link stays, and
    they go; and where no card for it has a price, the first takes the
    issue's size. A parent is priced by its children."""
    linking = _linked(cards, gh)
    parents, gone, folded = {c["parent"] for c in cards}, set(), set()
    for g in gh:
        cs = linking.get(g["id"], {})
        if g["grade"] != "dead" and all(c["grade"] == "dead" for c in cs.values()):
            gone.update(cs)  # dead work has no price, but a card left here would link a listed issue
    for g in gh:
        cs = [c for i, c in linking.get(g["id"], {}).items() if i not in gone]
        if not cs:
            continue
        folded.add(g["id"])
        live = [c for c in cs if c["owner"] == "agent" and LANES[c["grade"]] in PRICED]
        if live and LANES[g["grade"]] in PRICED and not any(
                c["sessions"] is not None or c["usd"] or c["id"] in parents for c in live):
            live[0]["sessions"] = g["sessions"]
    return [c for c in cards if c["id"] not in gone], [g for g in gh if g["id"] not in folded]


def load(repo=None):
    """The live board, graded and priced; repo keeps only what is homed there."""
    import state
    rows, err = state.item_rows()
    cards, known = parse(rows), grade_store.load()
    grade(cards, known)
    _read_items(cards)
    gh = _open_github(known)
    titles = {x["id"]: x["title"] for x in (*cards, *gh)}
    if repo:
        want = repo.rsplit("/", 1)[-1].lower()
        cards = [c for c in cards if _group(c).lower() == want]
        gh = [g for g in gh if g["id"].partition("#")[0].rsplit("/", 1)[-1].lower() == want]
    cards, gh = _fold(cards, gh)  # after the filter: a page folds only into cards it shows
    m = topic_store.load_map()
    return Board(cards, err, session_rate(), gh, topic_store.on_map(topic_store.load(), m), topic_store.family(m), titles)


def _group(c):
    # Last segment, so "symphony" and "mark-brannan/symphony" are one group.
    return c["repo"].rsplit("/", 1)[-1] or "global"


def _days(ts, now):
    try:
        return (now - dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))).days
    except ValueError:
        return None


def _cost(cs, rate):
    """(low, high, cards with no price)."""
    lo = hi = none = 0
    for c in cs:
        if c["sessions"] is not None and rate:
            lo, hi = lo + c["sessions"] * rate[0], hi + c["sessions"] * rate[1]
        elif c["usd"]:
            lo, hi = lo + c["usd"], hi + c["usd"]
        else:
            none += 1
    return lo, hi, none


def _usd(lo, hi):
    if not hi:
        return "–"
    lo, hi = (f"${v:,.2f}" if hi < 20 else f"${v:,.0f}" for v in (lo, hi))
    return lo if lo == hi else f"{lo}–{hi}"


def summary(b):
    """One row per grade over the agent's cards: (grade, label, cards,
    sessions, cost, unpriced, touched since graded). The page and the terminal
    show the same rows."""
    agent, out = [c for c in b.cards if c["owner"] == "agent"], []
    for g, label, priced in GRADES:
        cs = [c for c in agent if c["grade"] == g]
        lo, hi, none = _cost(cs, b.rate) if priced else (0, 0, 0)
        out.append((g, label, len(cs), sum(c["sessions"] or 0 for c in cs), _usd(lo, hi), none, sum(c["touched"] for c in cs)))
    return out


def _basis(b):
    """How the prices were made, one sentence each."""
    ats = sorted({c["graded"][:10] for c in b.cards if c.get("graded")})
    when_ = f"Graded {ats[0]}." if len(ats) == 1 else f"Graded {ats[0]} to {ats[-1]}." if ats else "No survey has been saved."
    price = (f"A worker session is priced at {_usd(*b.rate)}, measured over {RATE_DAYS} days: spend per merged PR, "
             "and the mean cost of a finished agent card." if b.rate else "No price per session could be measured.")
    return f"{when_} {price} Session sizes are the survey's guesses; a card nobody sized counts at its own estimate, if it has one."


def _github_line(b):
    if not b.github:
        return ""
    n = {g: [i for i in b.github if i["grade"] == g] for g, _, _ in GRADES}
    s = sum(i["sessions"] or 0 for i in n["green"])
    cost = f", {_usd(s * b.rate[0], s * b.rate[1])}" if b.rate else ""
    return (f"GitHub issues and PRs that no card above links, not in the table: {len(n['green'])} ready "
            f"(~{s:.0f} sessions{cost}), {len(n['amber'])} need an answer, {len(n['red'])} yours, {len(n['dead'])} dead, {len(n[''])} not graded.")


def text(b):
    """The summary for a terminal."""
    rows = [("", "cards", "sessions", "cost", "no price", "changed since")]
    for g, label, n, s, cost, none, touched in summary(b):
        rows.append((label, str(n), f"~{s:.0f}" if s else "–", cost, str(none or "–"), str(touched or "–")))
    w = [max(len(r[i]) for r in rows) for i in range(6)]
    out = ["  ".join([r[0].ljust(w[0])] + [r[i].rjust(w[i]) for i in range(1, 6)]) for r in rows]
    return "\n".join(out + ["", _basis(b)] + ([_github_line(b)] if b.github else []))


LANES = {"green": "ready", "amber": "answer", "red": "yours", "dead": "dead", "": "ungraded"}
PRICED = ("ready", "answer", "ungraded")
UNLABELLED = "Not labelled yet"
_SHOWN = ("recommend", "default", "until", "why_you", "why_this", "risk", "undo", "gates")


def _topic(b, item, updated=None, titles=None):
    """The page's fields for what an item is about. Every one has words, so a
    group of the unlabelled can be named and clicked. left is why it is not work
    of its own, dropped once the item has changed since it was read, and never
    shown where updated is not known: a GitHub item's is not kept. A duplicate's
    also goes when its twin is no longer in titles, the open items by id."""
    t = b.topics.get(item) or {}
    twin = t.get("twin") or ""
    keep = updated is not None and updated <= t.get("at", "") and (not twin or twin in (titles or {}))
    area = t.get("area") or "No area given"
    return {"proj": t.get("project") or UNLABELLED, "area": area, "fn": t.get("function") or "No function given",
            "fam": b.families.get(area, ""), "job": topic_store.KINDS.get(t.get("kind"), UNLABELLED),
            "waits": topic_store.WAITS.get(t.get("waits"), UNLABELLED), "subj": t.get("subject") or "",
            "left": t.get("leftover") or "" if keep else "", "twin": titles[twin] if keep and twin else ""}


def page_items(b, now):
    """What the page draws, one dict per card, issue and PR. lane is who acts
    next: decide or hands (the user, now), waiting (the user, later), or the
    survey's grade of the agent's work."""
    today, rate, out = now.strftime("%Y-%m-%d"), b.rate or (0, 0), []
    titles = b.titles or {x["id"]: x["title"] for x in (*b.cards, *b.github)}
    for c in b.cards:
        human = c["owner"] != "agent"
        lane = (LANES[c["grade"]] if not human else "waiting" if c["waiting"] or c["status"] == "blocked"
                else "decide" if c["owner"] == "human-ruling" else "hands")
        lo, hi, _ = _cost([c], b.rate) if lane in PRICED else (0, 0, 0)
        out.append({"id": c["id"], "kind": "Card", "lane": lane, "status": c["status"], "repo": _group(c), "title": c["title"],
                    "ask": c["ask"], "what": c["what"], "ses": c["sessions"] or 0, "lo": lo, "hi": hi, "d": _days(c["made"], now) or 0,
                    "min": _minutes(c["est"]) if human else None, "due": c["due"],
                    "late": bool(c["due"]) and c["due"] <= today and lane in ("decide", "hands"),
                    "parent": c["parent_title"], "links": c["links"], "model": " ".join(x for x in (c["model"], c["effort"]) if x),
                    "touched": c["touched"], "pickup": c["pickup"], **_topic(b, c["id"], c["updated"], titles), **{k: c[k] for k in _SHOWN}})
    for g in b.github:
        lane, ses, pr = LANES[g["grade"]], g["sessions"] or 0, g["kind"] == "pr"
        lo, hi = (ses * rate[0], ses * rate[1]) if lane in PRICED else (0, 0)
        name = g["repo"].rsplit("/", 1)[-1]
        out.append({"id": g["id"], "kind": "Pull request" if pr else "Issue", "lane": lane, "status": "draft" if g["draft"] else "",
                    "repo": name, "title": g["title"], "ask": "", "what": g["what"], "ses": ses, "lo": lo, "hi": hi,
                    "d": _days(g["made"], now) or 0, "min": None, "due": "", "late": False, "parent": "", **_topic(b, g["id"]),
                    "links": [{"kind": "pull request" if pr else "issue", "name": f"{name}#{g['number']}",
                               "url": f"https://github.com/{g['repo']}/{'pull' if pr else 'issues'}/{g['number']}"}]})
    return out


def fragment(b, now=None):
    """The backlog as one block for any page to hold: its styles, ids and keys
    stay inside #backlog. The data is JSON with every < escaped, so no title can
    close the script that carries it."""
    now = now or dt.datetime.now(dt.timezone.utc)
    data = json.dumps({"at": now.astimezone().strftime("%a %-d %b, %-I:%M %p"), "basis": _basis(b), "items": page_items(b, now)},
                      ensure_ascii=False).replace("<", "\\u003c")
    with open(os.path.join(os.path.dirname(os.path.realpath(__file__)), "backlog_page.html"), encoding="utf-8") as f:
        return f.read().replace("__DATA__", data)


def page(b, title="Backlog", refresh=None):
    """A whole page around fragment(); refresh in seconds adds a reload."""
    meta = f'<meta http-equiv="refresh" content="{int(refresh)}">' if refresh else ""
    note = f'<p style="color:#d95926">Board not read: {html.escape(b.err)}</p>' if b.err else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">{meta}'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>'
            '<style>:root{color-scheme:light dark}body{background:#f9f9f7;margin:16px;font:14px/1.4 system-ui}'
            '@media(prefers-color-scheme:dark){body{background:#0d0d0d;color:#f4f4f2}}h1{font-size:20px;margin:0 0 8px}</style></head><body>'
            f'<h1>{html.escape(title)}</h1>{note}{fragment(b)}</body></html>')
