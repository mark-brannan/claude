"""The grades a backlog survey gave, kept so a page can price the backlog
without running one.

One file per survey, <state>/backlog/<time>.jsonl, one line per unit of work:

    {"grade": "green", "items": ["1797338044381718c7"], "sessions": 1, "what": "land the portraits PR"}

grade is green, amber, red or dead, as skills/grind §4 defines them. sessions
is the whole unit's size in worker sessions, left out where nobody sized it.
what is the work, the question to answer (amber) or the reason (red, dead).
An item is a card's id or owner/repo#n. A unit naming both is one piece of
work, and its size sits on the cards.

The latest survey that names an item wins; inside one survey, the first line.
Stdlib only."""
import datetime as dt
import json
import os
import re

import atomic

GRADES = ("green", "amber", "red", "dead")
CARD = re.compile(r"\d{10}[0-9a-f]{8,16}")
GITHUB = re.compile(r"[\w.-]+/[\w.-]+#\d+")
STAMP = "%Y-%m-%dT%H-%M-%SZ"


def parse(lines, where=""):
    """(units, problems) from a survey's lines; a bad line is a problem naming
    its place, never a guess."""
    units, problems = [], []
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        at = f"{where}:{n}"
        try:
            u = json.loads(line)
        except ValueError:
            problems.append(f"{at}: not JSON")
            continue
        if not isinstance(u, dict) or u.get("grade") not in GRADES:
            problems.append(f"{at}: grade is one of {', '.join(GRADES)}")
            continue
        items = u.get("items")
        if not isinstance(items, list) or not items or not all(
                isinstance(i, str) and (CARD.fullmatch(i) or GITHUB.fullmatch(i)) for i in items):
            problems.append(f"{at}: items is a list of card ids and owner/repo#n")
            continue
        s = u.get("sessions")
        if s is not None and (isinstance(s, bool) or not isinstance(s, (int, float)) or not 0 <= s < 1000):
            problems.append(f"{at}: sessions is a number of worker sessions")
            continue
        units.append({"grade": u["grade"], "items": list(dict.fromkeys(items)), "sessions": s,
                      "what": str(u.get("what") or "")})
    return units, problems


def folder():
    import state  # lazily: state.py pulls in git helpers a parser does not need
    sd = state.state_dir_or_none()
    return os.path.join(sd, "backlog") if sd else None


def save(src, at=None, dest=None):
    """Join a survey folder's *.jsonl into one stored survey. (path, units,
    problems); nothing is written while there is a problem. at defaults to the
    oldest file in src: a card touched after that was perhaps not seen."""
    names = sorted(n for n in os.listdir(src) if n.endswith(".jsonl"))
    units, problems = [], [] if names else [f"{src}: no .jsonl file"]
    for n in names:
        with open(os.path.join(src, n), encoding="utf-8") as f:
            u, p = parse(f, n)
        units += u
        problems += p
    if names and not units and not problems:
        problems.append(f"{src}: no graded item")
    dest = dest or folder()
    if not dest:
        problems.append("state repo not found")
    if problems:
        return None, units, problems
    at = at or dt.datetime.fromtimestamp(min(os.path.getmtime(os.path.join(src, n)) for n in os.listdir(src)), dt.timezone.utc)
    os.makedirs(dest, exist_ok=True)
    path = os.path.join(dest, at.astimezone(dt.timezone.utc).strftime(STAMP) + ".jsonl")
    if os.path.exists(path):
        return None, units, [f"{path}: already saved"]
    atomic.write(path, "".join(json.dumps(u, ensure_ascii=False) + "\n" for u in units))
    return path, units, []


def load(src=None):
    """{item: {grade, sessions (its share of the unit's), what, at}}, newest
    survey first. A line that no longer parses is skipped."""
    src, out = src or folder(), {}
    for name in sorted(os.listdir(src), reverse=True) if src and os.path.isdir(src) else []:
        try:
            at = dt.datetime.strptime(name, STAMP + ".jsonl").strftime("%Y-%m-%dT%H:%M:%SZ")
            with open(os.path.join(src, name), encoding="utf-8") as f:
                units, _ = parse(f, name)
        except (ValueError, OSError):
            continue
        for u in units:
            cards = [i for i in u["items"] if CARD.fullmatch(i)]
            sized = cards or u["items"]
            for i in u["items"]:
                share = None if u["sessions"] is None or i not in sized else u["sessions"] / len(sized)
                out.setdefault(i, {"grade": u["grade"], "sessions": share, "what": u["what"], "at": at,
                                   "carried": bool(cards) and i not in sized})
    return out
