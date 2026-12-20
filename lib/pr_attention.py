"""Whether each pull request needed the owner: the rows, and the audit page
built from them. Imported by bin/pr-attention, which scores, and by
lib/board_page.py, which serves the page at /attention. Stdlib only.

Rows are JSON lines under <state>/metrics/pr-attention/<host>/<yyyy-mm>.jsonl.
A machine appends only to its own folder, so two machines never write one
file. Nothing is rewritten: a later row of the same kind supersedes.

  score    one head's score, by the scorer or by rule (a release, a bump)
  outcome  what became of that head: merged or closed, when, by whom
  mark     the owner's word on one score, with what it was a mark on

Nothing here holds or merges a PR.
"""
import base64
import collections
import hashlib
import html
import os
import re
import socket
import subprocess
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import config
import jsonl
import lock
import state
import when

LABELS = {"money": "Money", "risk": "Risk", "legal": "Legal", "people": "People", "meets": "What people meet",
          "reversal": "Against your words", "rule": "Rule", "guard": "Guard", "release": "Release", "none": "Nothing for you"}
MARKS = {"right": "Right", "not-needed": "Did not need me", "needed": "Needed me", "wrong-label": "Wrong label", "clear": ""}
BANDS = ((0, 49), (50, 64), (65, 79), (80, 100))
SAME_CHANGE = 0.8  # share of changed lines two repos' PRs hold in common to be one change
PICTURE_BYTES = 3_500_000
MAGIC = ((b"\x89PNG", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"))


def limits():
    return config.get("limits.pr_attention")


def store_dir():
    """PR_ATTENTION_DIR for a trial run or a test, else the state repo's folder;
    None where no state repo is checked out."""
    d = os.environ.get("PR_ATTENTION_DIR")
    root = d or state.state_dir_or_none()
    return d or (root and f"{root}/metrics/pr-attention")


# ------------------------------------------------------------------ the rows
def append(row, store=None):
    d = Path(store or store_dir()) / re.sub(r"[^\w-]", "-", socket.gethostname().split(".")[0].lower())
    d.mkdir(parents=True, exist_ok=True)
    row = {"ts": when.stamp(), **row}
    with lock.locked(d / f"{row['ts'][:7]}.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND) as fd:
        data = (jsonl.dumps(row) + "\n").encode()
        while data:
            data = data[os.write(fd, data):]
    return row


def rows_of(store=None):
    rows = [r for p in sorted(Path(store or store_dir()).glob("*/*.jsonl"))
            for r in jsonl.read(p) if isinstance(r, dict) and r.get("ref")]
    return sorted(rows, key=lambda r: r.get("ts") or "")


def marks(rows):
    """The mark that stands on each score ever marked, oldest first. A mark
    names its score by when that was made, so a new score starts unmarked."""
    last = {}
    for r in rows:
        if r.get("kind_of_row") == "mark":
            last.pop((r["ref"], r.get("scored_at")), None)
            last[r["ref"], r.get("scored_at")] = r
    return [r for r in last.values() if r["mark"] != "clear" and r.get("scored_at")]


def load(store=None):
    """{ref: its newest score, with "outcome" and "mark" joined on}."""
    rows, prs = rows_of(store), {}
    for r in rows:
        if r.get("kind_of_row") == "score" and "label" in r:  # a row from before labels is scored again
            prs[r["ref"]] = {"scored_at": r["ts"], **r, "outcome": None, "mark": None}
    for r in rows:
        pr = prs.get(r["ref"])
        if pr and r.get("kind_of_row") == "outcome" and r.get("head") == pr["head"]:
            pr["outcome"] = r
    for r in marks(rows):
        pr = prs.get(r["ref"])
        if pr and r.get("scored_at") == pr["scored_at"]:
            pr["mark"] = r
    return prs


def mark(ref, word, scored_at=None, store=None):
    """Record the owner's word on a PR's current score. ValueError says why not."""
    prs = load(store)
    pr = prs.get(ref)
    if word not in MARKS:
        raise ValueError(f"{word} is not one of " + ", ".join(MARKS))
    if not pr:
        raise ValueError(f"{ref} has no score")
    if scored_at and scored_at != pr["scored_at"]:
        raise ValueError(f"{ref} was scored again since this page was built; reload it")
    shown = next((k for k, gs in audit(prs, limits()).items() for g in gs if pr in g), None)
    if shown == "marked":  # a changed mind keeps where the score was first judged
        shown = pr["mark"].get("shown") if pr["mark"] else None
    return append({"kind_of_row": "mark", "ref": ref, "mark": word, "shown": shown, **{k: pr.get(k) for k in (
        "scored_at", "head", "title", "label", "why", "question", "attention", "confidence", "unlowered")}}, store)


def lowering(given, lim):
    """{label: its marks that would lower a score, how many more agreeing PRs
    they need before the scorer sees them, and whether a mark speaks against}.
    Merging is the default, so a click that makes the scorer quieter waits."""
    out = {}
    for label in {r["label"] for r in given}:
        rows = [r for r in given if r["label"] == label and r["mark"] == "not-needed"]
        out[label] = {"rows": rows, "more": max(0, lim["lowering_marks"] - len({r["ref"] for r in rows})),
                      # On a score the marks lowered, it speaks against the label they lowered it from.
                      "against": any(label in (r["label"], (r.get("unlowered") or {}).get("label")) and raises(r, lim) for r in given)}
    return out


def raises(r, lim):
    """A mark that says a PR did need the owner. A right on a low score says
    neither: it counts in the hit rate and teaches nothing."""
    return r["mark"] in ("needed", "wrong-label") or r["mark"] == "right" and r["attention"] >= lim["high"]


def note(r, given, lim):
    """What became of a mark that would lower scores, for its row; "" for any other."""
    if not r or r["mark"] != "not-needed":
        return ""
    got, name = lowering(given, lim)[r["label"]], LABELS.get(r["label"])
    return (f"Lowers nothing yet: another mark under {name} says one did need you." if got["against"] else
            f"Lowers nothing yet: it takes {got['more']} more like it under {name}." if got["more"] else
            "Lowers nothing now: the marks that say a PR needed you fill the room." if r["label"] not in lessons(given, lim)[2] else
            f"In use: {name} scores can now be lowered by marks like it.")


def lessons(given, lim):
    """(the marks every scorer is shown, how many of those did not fit, {label:
    the marks shown for a PR scored under that label}): worked examples, newest
    first within examples_chars. Those that lower a score take only the room
    left by those that raise one."""
    def told(rows, room):
        out = []
        for r in rows:
            said = {"right": "right", "not-needed": "WRONG, it did not need me", "needed": "WRONG, it needed me",
                    "wrong-label": "it needed me, but the label was WRONG"}[r["mark"]]
            text = (f"- {r['ref']} \"{r['title']}\": scored {r['attention']}, {LABELS.get(r['label'])}: {r['why']}"
                    f"{' Asked: ' + r['question'] if r.get('question') else ''}\n  The owner: {said}.")
            room -= len(text) + 1
            if room < 0:
                break
            out.append(text)
        return out

    up = sorted((r for r in reversed(given) if raises(r, lim)), key=lambda r: r["mark"] == "right")
    shown = told(up, lim["examples_chars"])
    room = lim["examples_chars"] - sum(len(t) + 1 for t in shown)
    down = {k: told(reversed(v["rows"]), room) for k, v in lowering(given, lim).items()
            if v["rows"] and not v["more"] and not v["against"]}
    return "\n".join(shown), len(up) - len(shown), {k: "\n".join([*shown, *rows]) for k, rows in down.items() if rows}


# ------------------------------------------------------------------ the audit
def unmet(pr):
    return [c for c in pr.get("conditions") or [] if c.get("met") != "yes"]


def hedged(pr):
    return (pr.get("claim") or {}).get("verdict") == "hedge"


def same_change(a, b):
    """Two repos' PRs that make one change: most changed lines in common."""
    x, y = set(a.get("lines") or ()), set(b.get("lines") or ())
    return (a["ref"].split("#")[0] != b["ref"].split("#")[0] and bool(x and y)
            and len(x & y) / len(x | y) >= SAME_CHANGE)


def grouped(prs):
    """[[the copy that needs the owner most, the other copies...]]"""
    out = []
    for pr in sorted(prs, key=lambda p: (-bool(unmet(p)), -p["attention"], p["ref"])):
        home = next((g for g in out if any(same_change(pr, o) for o in g)), None)
        home.append(pr) if home else out.append([pr])
    return out


def state_of(pr):
    return (pr["outcome"] or {}).get("state") or "open"


def audit(prs, lim, now=None):
    """{section: [group, ...]}, each group in the first section that fits it."""
    now = now or time.time()
    fresh = [p for p in prs.values()
             if now - when.epoch((p["outcome"] or p)["ts"]) < lim["page_days"] * 86400 or state_of(p) == "open"]
    out = collections.OrderedDict((k, []) for k in ("broken", "missed", "lowered", "worried", "hedged", "overheld", "unsure", "waiting", "sample",
                                                   "marked", "rest"))
    calm = []
    for g in grouped(p for p in fresh if state_of(p) != "closed"):
        top = g[0]
        merged = [p for p in g if state_of(p) == "merged"]
        if any(p["mark"] for p in g):
            out["marked"].append(g)
        elif any(unmet(p) for p in merged):
            out["broken"].append(g)
        elif any(p["attention"] >= lim["high"] for p in merged):
            out["missed"].append(g)
        elif any((p.get("unlowered") or {}).get("attention", 0) >= lim["high"] for p in merged):
            out["lowered"].append(g)
        elif any(hedged(p) or p.get("worry") for p in merged):
            out["worried"].append(g)
        elif unmet(top):
            out["waiting"].append(g)
        elif any(map(hedged, g)):
            out["hedged"].append(g)
        elif not merged and top["attention"] < lim["low"]:
            out["overheld"].append(g)
        elif top["confidence"] < lim["low_confidence"] and top["attention"] >= lim["low"]:
            out["unsure"].append(g)
        elif merged and top["attention"] < lim["low"]:
            calm.append(g)
        else:
            out["rest"].append(g)
    # A fixed draw: the hash of the head picks, so a reload shows the same ones.
    calm.sort(key=lambda g: hashlib.sha256(g[0]["head"].encode()).hexdigest())
    scored = [g for g in calm if g[0].get("by") != "rule"]
    out["sample"], out["rest"] = scored[:lim["sample"]], out["rest"] + scored[lim["sample"]:] + [
        g for g in calm if g[0].get("by") == "rule"]
    # Yours on record sinks below what nobody's yes covers.
    out["missed"].sort(key=lambda g: (any((p["outcome"] or {}).get("yes") for p in g), -g[0]["attention"]))
    for k in ("worried", "hedged", "overheld"):
        out[k].sort(key=lambda g: g[0]["attention"])
    return out


def hit_rate(got):
    """[(band, marked, right, mean confidence given)]. Confidence is about the
    number, so a score whose only fault is its label counts as right here."""
    out = []
    for lo, hi in BANDS:
        rows = [r for r in got if lo <= r["confidence"] <= hi]
        out.append((f"{lo}–{hi}", len(rows), sum(r["mark"] in ("right", "wrong-label") for r in rows),
                    round(sum(r["confidence"] for r in rows) / len(rows)) if rows else None))
    return out


def label_rate(got):
    """[(label, marked, right)] for the labels marked so far, most marked first."""
    n = collections.Counter(r["label"] for r in got)
    return [(k, c, sum(r["label"] == k and r["mark"] == "right" for r in got)) for k, c in n.most_common()]


# ------------------------------------------------------------------ pictures
def picture(src):
    """(media type, bytes) of a picture source, or None: "owner/repo:ref:path"
    through gh, or a github.com/user-attachments URL. Kept in a local cache."""
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "pr-attention"
    f = cache / hashlib.sha256(src.encode()).hexdigest()[:32]
    if f.is_file():
        data = f.read_bytes()
    else:
        try:
            if src.startswith("https://github.com/user-attachments/assets/"):
                with urllib.request.urlopen(src, timeout=15) as r:
                    data = r.read(PICTURE_BYTES + 1)
            else:
                repo, ref, path = src.split(":", 2)
                data = subprocess.run(["gh", "api", "-H", "Accept: application/vnd.github.raw", "--method", "GET",
                                       f"repos/{repo}/contents/{urllib.request.quote(path)}", "-f", f"ref={ref}"],
                                      capture_output=True, timeout=30, check=True).stdout
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    kind = next((k for m, k in MAGIC if data.startswith(m)),
                "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None)
    if not kind or len(data) > PICTURE_BYTES:
        return None
    if not f.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
    return kind, data


# ------------------------------------------------------------------ the page
SECTIONS = {
    "broken": ("Merged before your condition was met", "You set it in your own comment; nothing on the PR shows it done."),
    "missed": ("Merged, but scored as needing you", "Should these have come to you first?"),
    "lowered": ("Merged after your marks lowered it", "Without them it scored as needing you. Should it have come to you?"),
    "worried": ("Merged with a worry nobody explained", "It should have stayed with the agent until it knew what would happen, and to whom."),
    "hedged": ("Reached you on a hedge", "It says it needs you, and never says what would happen, or to whom. The agent was not finished."),
    "overheld": ("Waiting, but scored as not needing you", "Could these have merged without you?"),
    "unsure": ("The scorer was not sure", "It could be argued either way, or something could not be read."),
    "waiting": ("Open, with a condition you set", "Held for a reason of yours, whatever the score."),
    "sample": ("Spot check: merged, scored low", "Drawn at random, to catch what the scorer misses quietly."),
    "marked": ("Marked", ""),
    "rest": ("Everything else", "Score and outcome agree."),
}
FOLDED = ("marked", "rest")

STYLE = """
:root{--bg:#fbfbfa;--fg:#1d1f22;--mute:#6b7078;--line:#e4e4e0;--card:#fff;--acc:#2f6fc0;--warn:#a65a00;--ok:#2f7a45;--tint:#f2f2ef}
@media (prefers-color-scheme:dark){:root{--bg:#15171a;--fg:#e2e4e8;--mute:#8b9099;--line:#2a2e34;--card:#1c1f23;--acc:#7cb7ff;--warn:#e0a050;--ok:#6cc48a;--tint:#23272c}}
*{box-sizing:border-box}body{margin:0 auto;max-width:66rem;padding:1.8rem 2rem 5rem;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
h1{font-size:22px;margin:0}h2{font-size:17px;margin:2.4rem 0 .1rem}h2 .n,summary .n{color:var(--mute);font-weight:400}
a{color:var(--acc);text-decoration:none}.m{color:var(--mute);font-size:13.5px}.sub{margin:0 0 .9rem}
.card{display:grid;grid-template-columns:5.2rem 1fr auto;gap:0 1.2rem;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:.9rem 1.1rem;margin:0 0 .7rem}
.att{font-size:27px;font-weight:600;line-height:1.1;font-variant-numeric:tabular-nums}.att+.m{font-size:12px;line-height:1.35}
.q{margin:0 0 .15rem}.said{border-left:3px solid var(--ok);padding-left:.7rem;margin:.5rem 0}
.cond{border-left:3px solid var(--warn);padding-left:.7rem;margin:.5rem 0}.warn{color:var(--warn)}
img{display:block;max-width:100%;max-height:260px;border:1px solid var(--line);border-radius:6px;margin:.6rem 0 .2rem}
.lab{font-size:16px;margin:0 0 .15rem}.claim{border-left:3px solid var(--line);padding-left:.7rem;margin:.5rem 0}
.btn{display:flex;flex-direction:column;gap:.4rem}button{font:inherit;font-size:13.5px;min-width:8.6rem;padding:.25rem .8rem;border:1px solid var(--line);border-radius:6px;background:var(--tint);color:var(--fg);cursor:pointer}
button:hover{border-color:var(--acc)}button.on{background:var(--acc);border-color:var(--acc);color:var(--bg)}
table{border-collapse:collapse;margin:.6rem 0}td,th{text-align:left;padding:.3rem 1.8rem .3rem 0;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}th{font-weight:500;color:var(--mute);font-size:13px}
details{margin-top:2rem}summary{cursor:pointer;font-size:17px;font-weight:600}details .card{margin-top:.7rem}
@media (max-width:640px){body{padding:1rem}.card{grid-template-columns:4rem 1fr}.btn{grid-column:2;flex-flow:row wrap;margin-top:.6rem}}
"""
SCRIPT = """
document.addEventListener("click",async e=>{const b=e.target.closest("button[data-w]");if(!b)return;
 const c=b.closest(".card"),w=b.classList.contains("on")?"clear":b.dataset.w;
 let r;try{r=await fetch("/attention/mark",{method:"POST",headers:{"Content-Type":"application/json"},
  body:JSON.stringify({ref:c.dataset.ref,scored_at:c.dataset.at,mark:w})})}catch(_){}
 const err=c.querySelector(".err"),said=r?await r.text():"the board page server is not answering";
 if(!r||!r.ok){err.textContent="Not saved: "+said;return}
 err.textContent="";c.querySelector(".note").textContent=said;for(const x of c.querySelectorAll("button"))x.classList.toggle("on",x===b&&w!=="clear")});
"""
esc = html.escape


def link(ref):
    repo, n = ref.split("#")
    return f'<a href="https://github.com/{esc(repo)}/pull/{esc(n)}" target="_blank" rel="noopener">{esc(repo.split("/")[-1])}#{esc(n)}</a>'


def outcome_text(pr):
    o = pr["outcome"]
    if not o:
        return "open at the last pass"
    by, mine = o.get("by") or "?", pr["ref"].split("/")[0]
    return f"{o['state']} {(o.get('at') or '')[:10]} " + (
        "on your approval or label" if o.get("yes") else
        "from your login, by you or an agent using it" if by == mine else f"by {by}, with no yes of yours")


def card(g, pics, lim, given):
    pr, rest = g[0], g[1:]
    marked = next((p["mark"]["mark"] for p in g if p["mark"]), "")
    b = [f'<p class="lab"><b>{LABELS[pr["label"]]}:</b> {esc(pr["why"])}</p>',
         f'<p class="q">{esc(pr["question"])}</p>' if pr.get("question") else "",
         f'<div>{link(pr["ref"])} {esc(pr["title"])}</div>']
    claim = pr.get("claim") or {}
    if claim and claim["verdict"] != "right":
        b.insert(1, f'<div class="claim">The PR says: <b>{LABELS[claim["label"]]}:</b> {esc(claim["why"])}<br><span class="warn">'
                    + {"hedge": "A hedge", "wrong-label": "The scorer does not agree"}.get(claim["verdict"], "Not checked")
                    + (f': {esc(claim["because"])}' if claim.get("because") else "") + "</span></div>")
    if pr.get("unlowered"):
        u = pr["unlowered"]
        b.append(f'<div class="claim">Your marks were counted here. Without them: <b>{u["attention"]}, {LABELS[u["label"]]}:</b> {esc(u["why"])}</div>')
    if pr.get("marks_left_out"):
        b.append(f'<div class="m warn">{pr["marks_left_out"]} of your older marks did not fit, and were not shown to the scorer.</div>')
    if pr.get("worry"):
        b.append(f'<div class="cond">Left unexplained: “{esc(pr["worry"])}”</div>')
    if rest:
        b.append(f'<div class="m">The same change in {len(rest)} more: {", ".join(link(p["ref"]) for p in rest)}</div>')
    for c in {c["quote"]: c for p in g for c in unmet(p)}.values():
        b.append(f'<div class="cond">Your condition: “{esc(c["quote"])}”<br><span class="m">'
                 f'{"Not met" if c.get("met") == "no" else "Nothing shows it met"}. {esc(c.get("evidence") or "")}</span></div>')
    if pr.get("settled") and pr["settled"] not in [c["quote"] for c in unmet(pr)]:
        b.append(f'<div class="said">“{esc(pr["settled"])}”<br><span class="m">' + (
            esc(pr["settled_in"]) if pr.get("settled_in") else
            '<span class="warn">the scorer’s quote is not in anything it was given</span>') + "</span></div>")
    if pr.get("picture") in pics:
        kind, data = pics[pr["picture"]]
        b.append(f'<img alt="Picture from the PR" src="data:{kind};base64,{base64.b64encode(data).decode()}">')
    facts = [esc(pr.get("where") or ""), outcome_text(pr),
             "the PR does not say so itself" if state_of(pr) == "open" and not claim and pr["label"] not in ("none", "release") else ""]
    b.append(f'<div class="m">{" · ".join(f for f in facts if f)}</div>')
    if pr.get("unread"):
        b.append(f'<div class="m warn">Not read: {esc("; ".join(pr["unread"]))}</div>')
    b.append(f'<div class="m note">{esc(note(next((p["mark"] for p in g if p["mark"]), None), given, lim))}</div>')
    # Only what could be wrong with this score: a high one cannot have missed that it needed the owner.
    words = [w for w, show in (("right", True), ("not-needed", pr["attention"] >= lim["low"]),
                               ("needed", pr["attention"] < lim["high"]), ("wrong-label", pr["label"] != "none"))
             if show or marked == w]
    buttons = "".join(f'<button data-w="{w}"{" class=on" if marked == w else ""}>{MARKS[w]}</button>' for w in words)
    return (f'<div class="card" data-ref="{esc(pr["ref"])}" data-at="{esc(pr["scored_at"])}">'
            f'<div><div class="att">{pr["attention"]}</div><div class="m">needs you<br>{pr["confidence"]} sure</div></div>'
            f'<div>{"".join(b)}<div class="warn err"></div></div><div class="btn">{buttons}</div></div>')


def page(store=None, lim=None, now=None):
    lim = lim or limits()
    d = store or store_dir()
    prs = load(d) if d else {}
    got = audit(prs, lim, now)
    shown = [g[0].get("picture") for k, gs in got.items() if k not in FOLDED for g in gs]
    with ThreadPoolExecutor(8) as pool:
        srcs = sorted({s for s in shown if s})
        pics = {s: p for s, p in zip(srcs, pool.map(picture, srcs)) if p}
    last = max((p["ts"] for p in prs.values()), default="")
    out = [f"<h1>Did these pull requests need you?</h1><p class=m>{len(prs)} scored"
           + (f", the last {esc(last[:16].replace('T', ' '))} UTC" if last else "; no scores yet") + ". Each number runs 0 to 100. "
           "Your marks teach later scores and change none already given. Needed me and Wrong label count at once; "
           f"Did not need me waits for {lim['lowering_marks']} that agree under one label, with none against. "
           + ("No cutoff is set: no score holds or merges anything." if lim["cutoff"] is None else f"Cutoff {lim['cutoff']}.")
           + "</p>"]
    given = marks(rows_of(d)) if d else []
    for k, (title, sub) in SECTIONS.items():
        gs = got[k]
        if not gs:
            continue
        cards = "".join(card(g, pics, lim, given) for g in gs)
        n = f'<span class="n">· {len(gs)}</span>'
        out.append(f"<details><summary>{title} {n}</summary>{cards}</details>" if k in FOLDED else
                   f'<h2>{title} {n}</h2><p class="m sub">{sub}</p>{cards}')

    def rate(n, right):
        return f"{round(100 * right / n)}%" if n >= lim["min_marks"] else "–"

    def waits(k):
        got = low[k]
        n = len({r["ref"] for r in got["rows"]})
        return "–" if not n else f"{n}, " + ("held by a mark against" if got["against"] else
                                            f"{got['more']} more to lower a score" if got["more"] else "in use" if k in usable else "no room left")

    low, usable = lowering(given, lim), lessons(given, lim)[2]
    out.append(f"<h2>How often is it right?</h2><p class='m sub'>A rate needs {lim['min_marks']} marks. Yours lean to the mismatches "
               "above; the spot check is the fair sample: ")
    spot = [r["mark"] == "right" for r in given if r.get("shown") == "sample"]
    out.append(f"{len(spot)} marked, {sum(spot)} right.</p>")
    out.append("<table><tr><th>Its label</th><th>You marked</th><th>Right</th><th>Did not need me</th></tr>" + ("".join(
        f"<tr><td>{LABELS.get(k, k)}</td><td>{n}</td><td>{rate(n, r)}</td><td>{waits(k)}</td></tr>" for k, n, r in label_rate(given))
        or "<tr><td colspan=4>Nothing marked yet</td></tr>") + "</table>")
    out.append("<table><tr><th>Its confidence</th><th>You marked</th><th>Right about needing you</th><th>It claimed</th></tr>" + "".join(
        f"<tr><td>{b}</td><td>{n}</td><td>{rate(n, r)}</td><td>{'–' if c is None else f'{c}%'}</td></tr>"
        for b, n, r, c in hit_rate(given)) + "</table>")
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,'
            f'initial-scale=1"><title>PR attention</title><style>{STYLE}</style></head><body>{"".join(out)}'
            f"<script>{SCRIPT}</script></body></html>")
